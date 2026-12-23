"""On-demand Ingress checks. Read-only, local, bounded and never an update gate.

Do not persist API bodies. They can include credentials and household metadata.
Only return fixed advice, validated versions, counts, ages and resource figures.
"""
from dataclasses import dataclass
from datetime import datetime
import math
import re
import time

from .maintenance import BACKUP, MaintenanceError, needs_home_setup
from .support.local_home import LocalHome, version

DAY_GRACE = 36 * 3600  # Daily pilot schedule plus a margin, not an update policy.


@dataclass(frozen=True)
class Check:
    title: str
    detail: str
    attention: bool = False


def _timestamp(value):
    try:
        if isinstance(value, str) and len(value) <= 48:
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if stamp.tzinfo:
                return stamp.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _age(seconds):
    hours = int(seconds // 3600)
    if hours < 1:
        return 'less than an hour ago'
    if hours < 48:
        return f'{hours} hour{"s" if hours != 1 else ""} ago'
    return f'{hours // 24} days ago'


def _sources(mounts):
    # A named USB disk, media share or failed mount is not a network backup.
    known = {'.cloud_backup'}
    for mount in mounts:
        if (isinstance(mount, dict) and mount.get('usage') == 'backup'
                and mount.get('type') in ('cifs', 'nfs') and mount.get('state') == 'active'
                and mount.get('read_only') is not True and isinstance(mount.get('name'), str)
                and re.fullmatch(r'[A-Za-z0-9_]{1,128}', mount['name'])):
            known.add(mount['name'])
    return known


def _archive_ok(row, detail, sources):
    """Never apply the main copy's password flag to a second destination."""
    if (detail.get('type') != 'full' or detail.get('slug') != row['slug']
            or _timestamp(detail.get('date')) != _timestamp(row['date'])
            or not version(detail.get('homeassistant'))
            or detail.get('homeassistant_exclude_database') is not False):
        return False
    attrs = detail.get('location_attributes')
    locations = detail.get('locations')
    if not isinstance(attrs, dict) or not isinstance(locations, list):
        return False
    for location in sources:
        copy = attrs.get(location)
        if (location in locations and isinstance(copy, dict) and copy.get('protected') is True
                and type(copy.get('size_bytes')) is int and copy['size_bytes'] > 0):
            return True
    return False


def _copy_warning(row):
    attrs, locations = row.get('location_attributes'), row.get('locations')
    if not isinstance(attrs, dict) or not isinstance(locations, list) or not locations:
        return ' Confirm encryption for each destination.'
    for name in locations:
        if name is None:
            name = '.local'
        entry = attrs.get(name) if isinstance(name, str) else None
        if not isinstance(entry, dict) or entry.get('protected') is not True:
            return ' Check encryption. Protection is unconfirmed for at least one destination.'
    return ''


def backup_checks(get, now):
    backups = get('/backups').get('backups')
    if not isinstance(backups, list):
        return [Check('Full backups', 'Open Backups to check the last full copy. The list is unavailable.', True)]
    full = []
    for row in backups:
        if not isinstance(row, dict) or row.get('type') != 'full':
            continue
        stamp = _timestamp(row.get('date'))
        if (stamp is not None and 0 < stamp <= now and isinstance(row.get('slug'), str)
                and BACKUP.fullmatch(row['slug'])):
            full.append((stamp, row))
    if not full:
        return [Check('Full backups', 'No dated full backup could be confirmed. Check the clock and create a full backup.', True)]
    full.sort(key=lambda item: item[0], reverse=True)
    age = now - full[0][0]
    warning = _copy_warning(full[0][1])
    rows = [Check('Latest full backup', 'Supervisor lists a full backup from ' + _age(age) + '.'
                  + (' Review the daily schedule.' if age > DAY_GRACE else '') + warning,
                  age > DAY_GRACE or bool(warning))]
    mounts = get('/mounts').get('mounts')
    sources = _sources(mounts if isinstance(mounts, list) else [])
    # A newer local maintenance backup must not obscure a daily network copy.
    # Bound lookups even with many historical backups on a slow Green.
    attempts = 0
    for stamp, row in full:
        locations = row.get('locations')
        if not isinstance(locations, list) or not any(s in locations for s in sources):
            continue
        attempts += 1
        if _archive_ok(row, get('/backups/' + row['slug'] + '/info'), sources):
            age = now - stamp
            rows.append(Check('Independent copy', 'Supervisor reports a protected full copy with history from '
                              + _age(age) + '. Confirm that you can restore it on a spare system.'
                              + (' A newer copy is due.' if age > DAY_GRACE else ''), age > DAY_GRACE))
            return rows
        if attempts == 2:
            break
    rows.append(Check('Independent copy', 'A protected full copy with history on active network storage or Link '
                      'could not be confirmed. Check the destination and its encryption in Backups. '
                      'Other providers may only report in Home Assistant.', True))
    return rows


def automatic_check(state, now):
    # Default Backup integration IDs can be renamed. Missing evidence stays unknown.
    event = state('event.backup_automatic_backup')
    attrs = event.get('attributes')
    # The event covers manual and pre-update backups as well as scheduled runs.
    if isinstance(attrs, dict) and attrs.get('event_type') == 'failed':
        detail = ('The last backup upload failed. Check the storage connection and free space.'
                  if attrs.get('failed_reason') == 'upload_failed' else
                  'The last backup failed. Check the backup event in Home Assistant.')
        return Check('Backup event', detail, True)
    last = _timestamp(state('sensor.backup_last_successful_automatic_backup').get('state'))
    due = _timestamp(state('sensor.backup_next_scheduled_automatic_backup').get('state'))
    if last is None or due is None or not 0 < last <= now < due:
        return Check('Automatic backups', 'Check the schedule and last success in Backups. '
                     'The standard backup sensors could not confirm both.', True)
    late = now - last > DAY_GRACE or due - now > DAY_GRACE
    hours = math.ceil((due - now) / 3600)
    return Check('Automatic backups', 'Last successful run ' + _age(now - last)
                 + (f'. Next run in about {hours} hours.' if hours > 1 else '. Next run within the hour.')
                 + (' Review the daily schedule.' if late else ' Check each destination separately.'), late)


def _repairs(data):
    issues, suggestions = data.get('issues'), data.get('suggestions')
    if not (isinstance(issues, list) and all(isinstance(i, dict) for i in issues)
            and isinstance(suggestions, list) and isinstance(data.get('unhealthy'), list)
            and isinstance(data.get('unsupported'), list)):
        return Check('Supervisor repairs', 'Open Repairs to check the system. The report is unavailable.', True)
    summary = f'Open issues {len(issues)} · Suggested fixes {len(suggestions)}.'
    if any(i.get('type') == 'update_rollback' for i in issues):
        summary += ' Core rolled back an update. Review the failed start before trying again.'
    if data['unhealthy'] or data['unsupported']:
        summary += ' Supervisor reports an unhealthy or unsupported installation.'
    attention = bool(issues or suggestions or data['unhealthy'] or data['unsupported'])
    if attention:
        summary += ' Open Repairs for the recommended steps.'
    return Check('Supervisor repairs', summary, attention)


def _startup(config):
    if config.get('recovery_mode') is True:
        return Check('Core startup', 'Recovery mode is active. Check startup logs and confirm local routines '
                     'after normal operation resumes.', True)
    if config.get('safe_mode') is True:
        return Check('Core startup', 'Safe mode is active. Check custom integrations before resuming normal use.', True)
    if (config.get('recovery_mode') is False and config.get('safe_mode') is False
            and config.get('state') == 'RUNNING'):
        return Check('Core startup', 'Core reports a normal start. Check each integration separately.')
    return Check('Core startup', 'Normal operation could not be confirmed. Review startup in Home Assistant.', True)


def _number(value, maximum):
    return type(value) in (float, int) and 0 <= value <= maximum and math.isfinite(value)


def _resources(host, core):
    free, total = host.get('disk_free'), host.get('disk_total')
    if _number(total, 1e9) and total and _number(free, total):
        low = free < 2 or free / total < .1
        yield Check('Green storage', f'{free:.1f} GiB free of {total:.1f} GiB.'
                    + (' Check Storage before backing up or updating.' if low else ''), low)
    else:
        yield Check('Green storage', 'Storage figures unavailable. Check Storage in Home Assistant.', True)
    cpu, memory = core.get('cpu_percent'), core.get('memory_percent')
    if _number(cpu, 10000) and _number(memory, 100):
        yield Check('Home Assistant Core', f'CPU {cpu:.1f}% · Memory {memory:.1f}% of the Core limit. '
                    'A single sample cannot establish sustained load.', memory >= 90)
    else:
        yield Check('Home Assistant Core', 'Resource sample unavailable. Try again when Core is running.', True)


def _release(value, title):
    if title == 'Operating system' and isinstance(value, str) and re.fullmatch(r'[0-9]{1,4}\.[0-9]{1,3}', value):
        return value
    return version(value)


def _versions(get):
    care = get('/addons/self/info')
    slug = care.get('slug')
    match = isinstance(slug, str) and re.fullmatch(r'([0-9a-f]{8})_homekind_maintenance', slug)
    home = {}
    if match and care.get('repository'):
        ident = match[1] + '_homekind_bridge'
        info = get('/addons/' + ident + '/info')
        if info.get('slug') == ident and info.get('repository') == care['repository']:
            home = info
    if needs_home_setup(home):
        yield Check('Belmelo Home updates', 'The upgrade to Home 0.27.0 or later needs a one-off manual update. '
                    'Verify a backup first, update in Settings → Apps, then check live readings.', True)
    elif home.get('version_pending'):
        yield Check('Belmelo Home updates', 'A Home update is pending. Check progress in Home Assistant.', True)
    elif home.get('auto_update') is True:
        yield Check('Belmelo Home updates', 'Home Assistant Auto update is on. Care leaves Home updates to '
                    'Home Assistant. For central approvals, confirm your connector choice and schedule in '
                    'Belmelo, then select Use Belmelo approvals for Home.')
    elif home.get('auto_update') is False:
        yield Check('Belmelo Home updates', 'Home Assistant Auto update is off. Check the saved window, '
                    'household choice and version approval in Belmelo.')
    else:
        yield Check('Belmelo Home updates', 'Automatic update settings could not be confirmed.', True)
    if care.get('auto_update') is True:
        yield Check('Belmelo Care updates', 'Home Assistant Auto update is on for Care. '
                    'Care updates independently of Home. Manual releases still need your attention.')
    elif care.get('auto_update') is False:
        yield Check('Belmelo Care updates', 'Auto update is off for Care. Update manually in Settings → Apps '
                    'or choose Enable Auto update for Care.', True)
    else:
        yield Check('Belmelo Care updates', 'Check Auto update on Care’s Info tab. Its setting is unconfirmed.', True)
    for title, info in (('Belmelo Home', home), ('Belmelo Care', care),
                        ('Core', get('/core/info')), ('Operating system', get('/os/info'))):
        installed, offered = _release(info.get('version'), title), _release(info.get('version_latest'), title)
        detail = f'Installed {installed or "unconfirmed"} · Offered {offered or "unconfirmed"}.'
        attention = not installed or not offered or installed != offered
        if info is home or info is care:
            if info.get('state') != 'started':
                detail += ' Running state unconfirmed.'
                attention = True
            if info.get('watchdog') is not True:
                detail += ' Check Watchdog on the app’s Info tab.'
                attention = True
        yield Check(title, detail, attention)


def _airtouch(companion, deadline):
    # Local admin request only. Never perform a reload or open a support session.
    try:
        settings = companion.options().get('support')
        if not isinstance(settings, dict) or settings.get('enabled') is not True:
            return None
        identity = settings.get('airtouch_entry_id')
        if not isinstance(identity, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', identity):
            return None
        if time.monotonic() >= deadline:
            raise TimeoutError()
        result = LocalHome(companion.token).snapshot(identity, deadline)
        total = len(result.zones)
        return Check('AirTouch 5', f'{result.available} of {total} zones show measured temperatures. '
                     'Compare the expected zones and reading times in Belmelo.', result.available != total)
    except Exception:
        return Check('AirTouch 5', 'Zone count unconfirmed. Check the integration in Devices & services.', True)


def inspect(companion):
    """Call only fixed local endpoints. A failure cannot trigger a retry or repair."""
    deadline = time.monotonic() + 8
    now = companion.clock()

    def get(path):
        budget = deadline - time.monotonic()
        if budget < .05:
            return {}
        try:
            if path.startswith('/core/api/'):
                result = companion.call('http://supervisor' + path, companion.token, timeout=min(1.5, budget))
                if path == '/core/api/config' and isinstance(result, dict):
                    return {k: result.get(k) for k in ('recovery_mode', 'safe_mode', 'state')}
                if isinstance(result, dict) and result.get('entity_id') == path.rsplit('/', 1)[1]:
                    return result
                return {}
            return companion.supervisor(path, timeout=min(1.5, budget))
        except (MaintenanceError, OSError, TypeError, ValueError):
            return {}

    checks = backup_checks(get, now)
    checks.append(automatic_check(lambda entity: get('/core/api/states/' + entity), now))
    checks.append(_repairs(get('/resolution/info')))
    checks.append(_startup(get('/core/api/config')))
    checks.extend(_versions(get))
    checks.extend(_resources(get('/host/info'), get('/core/stats')))
    link = support_link(companion, deadline)
    if link:
        checks.append(link)
    air = _airtouch(companion, min(deadline, time.monotonic() + 3))
    if air:
        checks.append(air)
    return checks


def support_link(companion, deadline):
    """Only a local observation. An approved, end-to-end check is separate."""
    from http.client import HTTPConnection, HTTPException
    try:
        settings = companion.options().get('support')
        if not isinstance(settings, dict) or settings.get('enabled') is not True:
            return None
        for port, path, expected in [(49312, '/ready', 200), (8099, '/v1/support', 501)]:
            budget = deadline - time.monotonic()
            if budget <= .05:
                raise TimeoutError()
            client = HTTPConnection('127.0.0.1', port, timeout=min(.65, budget))
            try:
                # GET is not a support operation. The local listener accepts
                # only an approved single-use POST and rejects GET with 501.
                client.request('GET', path)
                if client.getresponse().status != expected:
                    raise ValueError()
            finally:
                client.close()
        return Check('Support connection', 'The tunnel reports ready and the local listener is responding. '
                     'Verify one approved check, End support and automatic expiry separately.')
    except (ValueError, TypeError, AttributeError, OSError, HTTPException, MaintenanceError):
        return Check('Support connection', 'Connection unconfirmed. Check local enrolment and the internet. '
                     'Care can continue maintenance while remote support is unavailable.', True)
