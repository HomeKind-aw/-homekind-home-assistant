from datetime import datetime
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs

sys.path.insert(0, str(Path(__file__).parents[1] / "homekind_bridge"))
import recorder_recovery as recovery

DEVICE = "11111111-1111-1111-1111-111111111111"
JOB = "22222222-2222-2222-2222-222222222222"
ENTITY = "binary_sensor.door"
START = "2026-12-01T10:46:00.789281+00:00"
END = "2026-12-01T19:22:47.430254+00:00"


def reading(t=START, value="on", **kwargs):
    return dict({"entity_id": ENTITY, "state": value, "last_changed": t, "last_updated": t},
                **kwargs)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.c = Mock()
        self.c.lock = threading.RLock()
        self.c.clock.return_value = datetime.fromisoformat(END).timestamp() + 3600
        self.c.stopping.return_value = False
        self.c.collectable.return_value = True
        self.c.allowlist = {ENTITY}
        self.c.tracked = [{"entity_id": ENTITY, "id": DEVICE, "history_enabled": True, "history_key": "a"}]
        self.c.ha.return_value = []
        self.c.journal.add.return_value = True
        self.request = {"id": JOB, "start": START, "end": END, "device_ids": [DEVICE]}

    def recover(self, **kwargs):
        def sanitise(raw):
            if ENTITY not in self.c.allowlist:
                return None
            return {"at": raw["last_changed"], "device_id": DEVICE,
                    "entity_id": ENTITY, "key": self.c.tracked[0]["history_key"], "state": raw["state"]}
        return recovery.recover(self.c, dict(self.request, **kwargs), sanitise)

    def test_midnight_original_changes_only(self):
        stamp = "2026-12-02T03:01:23.123456+11:00"
        self.c.ha.return_value = [[reading("2026-12-01T10:46:00.789280Z"),
                                  reading(), reading(last_updated=stamp),
                                  reading(stamp, "off"), reading(END)]]
        self.assertEqual(self.recover(), "complete")
        calls = self.c.journal.add.call_args_list
        self.assertEqual([(c.args[0]["at"], c.args[0]["state"], c.args[1]) for c in calls],
                         [(START, "on", JOB), (stamp, "off", JOB)])
        path = urlsplit(self.c.ha.call_args.args[0])
        self.assertEqual(path.path, "history/period/2026-12-01T10:46:00.789280Z")
        self.assertEqual(parse_qs(path.query), {"skip_initial_state": ["1"],
            "end_time": [END], "filter_entity_id": [ENTITY], "significant_changes_only": ["0"]})
        self.c.accept_state.assert_not_called()

    def test_reject_unbounded_or_unauthorised_queries(self):
        for bad in ({"id": "bad"}, {"device_ids": []}, {"device_ids": [JOB]},
                    {"start": "2026-12-01T11:00:00"}, {"start": "2026-11-30T10:00:00Z"},
                    {"end": "2026-12-02T00:00:00Z"}, {"start": END},
                    {"start": "2026-11-15T12:00:00Z", "end": "2026-11-15T13:00:00Z"}):
            self.assertEqual(self.recover(**bad), "failed")
        self.c.tracked[0]["history_enabled"] = False
        self.assertEqual(self.recover(), "failed")
        self.c.tracked[0].update(history_enabled=True, kind="health")
        self.assertEqual(self.recover(), "failed")
        self.c.tracked[0].update(kind="door")
        self.c.allowlist.clear()
        self.assertEqual(self.recover(), "failed")
        self.c.ha.assert_not_called()

    def test_empty_history_reports_query_done_only(self):
        self.assertEqual(self.recover(), "complete")
        self.c.journal.add.assert_not_called()
        self.c.ha.side_effect = TimeoutError()
        self.assertEqual(self.recover(), "failed")

    def test_unexpected_rows_revocation_and_queue_full(self):
        self.c.ha.return_value = [[reading(entity_id="binary_sensor.other"), reading("no date")]]
        self.assertEqual(self.recover(), "partial")
        self.c.journal.add.assert_not_called()
        self.c.ha.side_effect = lambda *a, **kw: self.c.allowlist.clear() or [[reading()]]
        self.assertEqual(self.recover(), "partial")
        self.c.journal.add.assert_not_called()
        self.c.ha.side_effect = None
        self.c.allowlist.add(ENTITY)
        self.c.ha.return_value = [[reading()]]
        self.c.journal.add.return_value = False
        self.assertEqual(self.recover(), "partial")

    def test_reassignment_during_fetch(self):
        self.c.ha.side_effect = lambda *a, **kw: self.c.tracked[0].update(history_key="b") or [[reading()]]
        self.assertEqual(self.recover(), "partial")
        self.c.journal.add.assert_not_called()

    def test_oversize_split_and_caps(self):
        self.c.ha.side_effect = [ValueError("Response is too large."), [[reading()]], []]
        self.assertEqual(self.recover(), "complete")
        self.c.ha.side_effect = [ValueError("Response is too large."), [[reading()]], []]
        with patch.object(recovery, "MAX_CALLS", 2):
            self.assertEqual(self.recover(), "partial")
        self.c.ha.side_effect = None
        self.c.ha.return_value = [[reading(), reading()]]
        with patch.object(recovery, "MAX_ROWS", 1):
            self.assertEqual(self.recover(), "partial")
        self.c.stopping.return_value = True
        self.assertEqual(self.recover(), "failed")
