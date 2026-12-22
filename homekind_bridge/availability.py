"""Local signal checks. A live bridge cannot vouch for a silent device."""
import datetime
import re
import time

DOMAINS = ('binary_sensor.', 'light.', 'switch.', 'sensor.', 'climate.')


def timestamp(value):
    try:
        if isinstance(value, str) and len(value) < 50:
            date = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
            if date.tzinfo:
                return date.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    return 0


def signal(state, now):
    if not state:
        return 'Missing'
    attrs = state.get('attributes') or {}
    if state.get('state') == 'unavailable' or attrs.get('restored') is True:
        return 'No signal'
    if state.get('state') in (None, '', 'unknown') or attrs.get('assumed_state') is True:
        return 'Unconfirmed'
    report = timestamp(state.get('last_reported'))
    changed = timestamp(state.get('last_updated'))
    if not 0 < changed <= report <= now + 2:
        return 'Report time unknown'
    if report > changed:
        return 'Reported again'
    return 'Report recorded'


def device_availability(data, unique):
    """Look for per-device discovery, not just Zigbee2MQTT bridge/state."""
    if not isinstance(unique, str) or not unique or not isinstance(data, dict):
        return False
    rows = data.get('entities')
    if isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list) or len(rows) > 500:
        return False
    for row in rows:
        discovery = row.get('discovery_data') if isinstance(row, dict) else None
        cfg = discovery.get('payload') if isinstance(discovery, dict) else None
        if not isinstance(cfg, dict) or cfg.get('unique_id') != unique:
            continue
        base = cfg.get('state_topic')
        if (not isinstance(base, str) or len(base) > 280 or '/' not in base
                or '/bridge/' in base or re.search(r'[\x00-\x1f+#]', base)):
            continue
        topics = [cfg.get('availability_topic')]
        availability = cfg.get('availability', [])
        if isinstance(availability, dict):
            availability = [availability]
        if isinstance(availability, list):
            topics.extend(v.get('topic') for v in availability if isinstance(v, dict))
        if base+'/availability' in topics and (len([x for x in topics if x]) == 1
                                               or cfg.get('availability_mode') == 'all'):
            return True
    return False


def selected_states(connector, states, selected):
    # No new sharing. Omit all personal sources and keep the inspection local.
    from bridge import reading_class
    personal = {d.get('entity_id') for d in getattr(connector, 'tracked', []) if d.get('kind') == 'health'}
    return {s['entity_id']: s for s in states if isinstance(s, dict)
            and s.get('entity_id') not in personal
            and isinstance(s.get('entity_id'), str) and s['entity_id'] in selected
            and s['entity_id'].startswith(DOMAINS) and isinstance(s.get('attributes'), dict)
            and not reading_class(s).startswith(('health_', 'unsupported_health'))}


def reconcile(c, states, registry):
    """Correct a missed offline transition only for the same registered entity.
    Never use an old snapshot to bring a device back online or invent history.
    """
    if not registry:
        return
    current_ids = {r.get('entity_id'):r for r in registry if isinstance(r, dict)}
    for key, state in selected_states(c, states, c.allowlist).items():
        if state['attributes'].get('restored') is True:
            state = {**state, 'state':'unavailable'}
        if state.get('state') != 'unavailable':
            continue
        with c.lock:
            old = c.current.get(key)
            meta, check = c.registry.get(key, {}), current_ids.get(key, {})
            if (not old or not c.stream_connected or c.stopping() or
                    not meta.get('ha_device_id') or not meta.get('ha_unique_id') or
                    meta['ha_device_id'] != check.get('device_id') or
                    meta['ha_unique_id'] != check.get('unique_id') or
                    check.get('disabled_by') is not None or not meta.get('ha_platform') or
                    meta.get('ha_platform') != check.get('platform') or
                    timestamp(old.get('last_reported')) >= timestamp(state.get('last_updated')) or
                    not 0 < timestamp(old.get('last_updated')) < timestamp(state.get('last_updated')) <= c.clock()+2):
                continue
            c.accept_state(state, snapshot=True)


def inspect(c, ids):
    from device_onboarding import LocalHome
    states = c.ha('states', timeout=5)
    if not isinstance(states, list) or len(states) > 20000:
        raise ValueError()
    from bridge import reading_class
    personal = {d.get('entity_id') for d in getattr(c, 'tracked', []) if d.get('kind') == 'health'}
    selected = {k for k in set(ids) & c.allowlist - personal
                if 'health_' not in k and not reading_class({'entity_id':k,'attributes':{}}).startswith(('health_', 'unsupported_health'))}
    rows = selected_states(c, states, selected)
    with c.lock:
        meta = {k:dict(c.registry.get(k, {})) for k in selected}
    # Resolve discovery locally, with one request per physical device at most.
    # Unconfirmed is distinct from disabled. Never subscribe or publish to MQTT.
    devices = sorted({m['ha_device_id'] for k,m in meta.items() if k in rows
                      and m.get('ha_platform') == 'mqtt' and
                      re.fullmatch('[a-f0-9]{32}', str(m.get('ha_device_id', '')))})
    coverage = set()
    if devices:
        try:
            local = LocalHome(c)
            deadline = time.monotonic() + 8
            with local.socket() as ws:
                local.auth(ws)
                for ident, device in enumerate(devices[:64], 1):
                    if time.monotonic() >= deadline or c.stopping():
                        break
                    data = local.query(ws, ident, 'mqtt/device/debug_info', device_id=device)
                    for key, m in meta.items():
                        if (m.get('ha_device_id') == device and key in rows
                                and device_availability(data, m.get('ha_unique_id'))):
                            coverage.add(key)
        except Exception:
            pass
    now = c.clock()
    result = []
    present = {s.get('entity_id') for s in states if isinstance(s, dict)}
    for key in sorted(selected):
        if (not key.startswith(DOMAINS) or key not in rows and
                (key in present or 'health_' in key)):
            continue
        row = rows.get(key)
        reported = timestamp((row or {}).get('last_reported'))
        mqtt = meta[key].get('ha_platform') == 'mqtt'
        result.append({'entity':key, 'status':signal(row, now),
                       'age':max(0,int(now-reported)) if 0 < reported <= now+2 else None,
                       'availability':('Detected' if key in coverage else 'Check locally') if mqtt else None})
    return result
