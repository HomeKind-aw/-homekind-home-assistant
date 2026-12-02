"""Bounded, read-only Home Assistant History import into the delayed journal."""
from datetime import datetime, timedelta, timezone
import re
import time
from urllib.parse import urlencode
from uuid import UUID

MAX_CALLS = 96
MAX_ROWS = 20000
MAX_SECONDS = 120
SENSOR = re.compile(r"(?:binary_sensor|sensor)\.[a-z0-9_]{1,150}")


def _time(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError()
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError()
    return stamp.astimezone(timezone.utc)


def _uuid(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError()
    return value


def _eligible(c, ids):
    with c.lock:
        return {d["entity_id"]: (d["id"], d["history_key"]) for d in c.tracked
                if d.get("history_enabled") is True and d.get("id") in ids
                and isinstance(d.get("history_key"), str) and 0 < len(d["history_key"]) <= 256
                and d.get("kind") != "health" and d.get("entity_id") in c.allowlist
                and SENSOR.fullmatch(d["entity_id"]) and c.collectable(d)}


def recover(c, request, sanitise):
    """'complete' means query finished. Recorder cannot prove continuous coverage."""
    try:
        request_id = _uuid(request["id"])
        start, end = _time(request["start"]), _time(request["end"])
        now = datetime.fromtimestamp(c.clock(), timezone.utc)
        if not (now - timedelta(days=7) <= start < end <= now
                and end - start <= timedelta(days=1)):
            return "failed"
        ids = request["device_ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 250:
            return "failed"
        ids = {_uuid(value) for value in ids}
    except (KeyError, ValueError, TypeError, OverflowError):
        return "failed"

    selected = _eligible(c, ids)
    entities = sorted(selected)
    if not entities:
        return "failed"
    partial = {d for d, _ in selected.values()} != ids
    deadline = time.monotonic() + MAX_SECONDS
    work = [(entities[i:i+8], start, end) for i in range(0, len(entities), 8)]
    calls = rows = responses = 0
    while work:
        if c.stopping() or calls >= MAX_CALLS or time.monotonic() >= deadline:
            return "partial" if responses else "failed"
        batch, left, right = work.pop(0)
        allowed = _eligible(c, ids)
        if any(allowed.get(e) != selected[e] for e in batch):
            partial = True
            batch = [e for e in batch if allowed.get(e) == selected[e]]
        if not batch:
            continue  # Never make an unfiltered history query.

        # HA may exclude the left edge or synthesize a baseline there. Query
        # one microsecond earlier, skip that baseline and enforce [left,right).
        after = (left - timedelta(microseconds=1)).isoformat().replace("+00:00", "Z")
        path = "history/period/" + after + "?" + urlencode({
            "end_time": right.isoformat(), "filter_entity_id": ",".join(batch),
            "skip_initial_state": "1", "significant_changes_only": "0"})
        calls += 1
        try:
            groups = c.ha(path, timeout=8)
        except Exception as error:
            # The connector caps HA replies at 2 MB. Split oversized queries
            # without increasing that limit. Never log responses or URLs.
            if str(error) != "Response is too large.":
                return "partial" if responses else "failed"
            if len(batch) > 1:
                half = len(batch) // 2
                work.extend([(batch[:half], left, right), (batch[half:], left, right)])
            elif right - left > timedelta(minutes=5):
                middle = left + (right-left)/2
                work.extend([(batch, left, middle), (batch, middle, right)])
            else:
                partial = True
            continue
        if not isinstance(groups, list) or len(groups) > len(batch):
            partial = True
            continue
        responses += 1
        for group in groups:
            if not isinstance(group, list):
                partial = True
                continue
            for raw in group:
                rows += 1
                if c.stopping() or rows > MAX_ROWS or time.monotonic() >= deadline:
                    return "partial"
                try:
                    entity = raw["entity_id"]
                    changed = _time(raw["last_changed"])
                    updated = _time(raw["last_updated"])
                    if entity not in batch or changed > updated:
                        partial = True
                        continue
                    if changed != updated or not left <= changed < right:
                        continue  # Attribute-only update, carry-in or next slice.
                    row = sanitise(raw)  # Same current permissions and filters as live journal.
                    if (not row or (row["device_id"], row["key"]) != selected[entity]
                            or row["entity_id"] != entity or _time(row["at"]) != changed):
                        partial = True
                        continue
                except (KeyError, ValueError, TypeError, OverflowError):
                    partial = True
                    continue
                if not c.journal.add(row, request_id):
                    return "partial"
    if not responses:
        return "failed"
    return "partial" if partial else "complete"
