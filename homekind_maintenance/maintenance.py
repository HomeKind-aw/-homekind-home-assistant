"""A separate Supervisor caller, fixed to the connector in this repository.

There is deliberately no general Supervisor proxy, shell, URL or slug input.
Every destructive dispatch is journalled before it is sent and never replayed.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

CLOUD = "https://saixlksmjzbakopvbsqv.supabase.co/functions/v1/homekind-home-bridge"
VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")
BACKUP = re.compile(r"[a-z0-9]{8,64}")
PAIR = re.compile(r"([0-9a-f-]{36})\.([0-9a-f]{64})")
HEALTH_URL = CLOUD.removesuffix('/homekind-home-bridge') + '/homekind-system-health'


class MaintenanceError(Exception):
    pass


def needs_home_setup(info):
    """A direct Supervisor update must also respect Home's manual pilot boundary."""
    before, offered = info.get('version'), info.get('version_latest')
    if not all(isinstance(v, str) and VERSION.fullmatch(v) for v in (before, offered)):
        return False
    return tuple(map(int, before.split('.'))) < (0, 27, 0) <= tuple(map(int, offered.split('.')))


def managed_home_available(info):
    return (info.get('auto_update') is False and not info.get('version_pending')
            and all(isinstance(v, str) and VERSION.fullmatch(v)
                    for v in (info.get('version'), info.get('version_latest')))
            and not needs_home_setup(info))


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix('.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(value, stream, separators=(',', ':'))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def request(url, token, payload=None, timeout=25):
    data = None if payload is None else json.dumps(payload, separators=(',', ':')).encode()
    req = urllib.request.Request(url, data=data, headers={'Authorization': 'Bearer '+token, 'Content-Type': 'application/json'})
    # Reject redirects: neither the Supervisor token nor the cloud credential may follow them.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise MaintenanceError('Response exceeds the maintenance limit.')
            return json.loads(raw)
    except (OSError, ValueError, urllib.error.HTTPError) as error:
        raise MaintenanceError('Maintenance request could not be confirmed.') from error


def job_finished(job):
    if not isinstance(job, dict) or job.get('errors'):
        raise MaintenanceError('The Supervisor job reported a failure.')
    children = job.get('child_jobs', [])
    if not isinstance(children, list):
        raise MaintenanceError('The Supervisor job could not be verified.')
    ready = job.get('done') is True
    for child in children:
        ready = job_finished(child) and ready
    return ready


class Companion:
    def __init__(self, directory='/data/homekind-maintenance', call=request, clock=time.time, options_path='/data/options.json'):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.directory, 0o700)
        self.path = self.directory / 'maintenance.json'
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {'records': {}}
        self.call, self.clock, self.options_path = call, clock, Path(options_path)
        self.token = os.environ.get('SUPERVISOR_TOKEN', '')
        self.target = None
        self.lock = threading.RLock()
        self.last_report_at, self.last_report_id = 0, None
        self.loop_at = time.monotonic()

    def watchdog_ok(self):
        # Allow for a five-minute Core configuration check and bounded I/O.
        # A failed check, an offline home and a deliberately paused app are healthy.
        return time.monotonic() - self.loop_at <= 900

    def save(self):
        atomic(self.path, self.data)

    def options(self):
        value = json.loads(self.options_path.read_text())
        if not isinstance(value, dict):
            raise MaintenanceError('Check local maintenance choices.')
        return value

    def supervisor(self, path, payload=None, timeout=25):
        result = self.call('http://supervisor'+path, self.token, payload, timeout=timeout)
        if not isinstance(result, dict) or result.get('result') != 'ok' or not isinstance(result.get('data'), dict):
            raise MaintenanceError('Supervisor did not confirm this maintenance request.')
        return result['data']

    def cloud(self, operation, payload):
        credential = self.data['credential']
        result = self.call(CLOUD+'/maintenance', credential['token'], {'bridge_id': credential['id'], 'operation': operation, 'payload': payload})
        if not isinstance(result, dict):
            raise MaintenanceError('The Belmelo response could not be confirmed.')
        if operation == 'report':
            self.last_report_at, self.last_report_id = self.clock(), credential['id']
        return result

    def setup_status(self):
        credential = self.data.get('credential', {})
        return {'paired': bool(credential),
                'connected': bool(credential) and self.last_report_id == credential.get('id') and 0 <= self.clock() - self.last_report_at < 90}

    def connect_setup(self, code, allow_maintenance):
        """An explicit, local Ingress action. Never dispatch an update here."""
        code = str(code).strip()
        from . import pairing
        combined = code.startswith('BC1.') or code == pairing.FINISH
        match = PAIR.fullmatch(code)
        if not combined and (not match or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', match[1])):
            raise MaintenanceError('Paste the complete maintenance code from Belmelo.')
        if allow_maintenance is not True:
            raise MaintenanceError('Choose Allow managed updates and backups to connect.')
        if not self.lock.acquire(timeout=0.25):
            raise MaintenanceError('Maintenance is checking the home. Try again in a moment.')
        try:
            current = self.data['records'].get(self.data.get('active'))
            if current and current.get('phase') not in ('healthy', 'recovered', 'failed'):
                raise MaintenanceError('Finish or review the current maintenance operation before reconnecting.')
            from .system_updates import SystemUpdater
            system_job = SystemUpdater(self, None).job
            if system_job and system_job['phase'] not in ('healthy', 'failed', 'cancelled'):
                raise MaintenanceError('Finish or review the current system update before reconnecting.')
            info = self.discover()
            if combined:
                if code != pairing.FINISH:
                    return pairing.stage(self, code, info)
                code = pairing.finish(self, info)
                match = PAIR.fullmatch(code)
                if not match:
                    raise MaintenanceError('Check your connection in Belmelo.')
            # Validate the expiring code without replacing a working local credential.
            # ready=false prevents this handshake from offering an update executor.
            report = self.report(info, False)
            report.pop('result', None)
            response = self.call(CLOUD+'/maintenance', match[2],
                {'bridge_id': match[1], 'operation': 'report', 'payload': report}, timeout=8)
            if not isinstance(response, dict):
                raise MaintenanceError('The connection was not confirmed. Create a fresh code in Belmelo.')
            if combined:
                pairing.fresh(self)
                if not pairing.waiting(self):
                    raise MaintenanceError('Check the current connection in Belmelo.')
            choices = {**self.options(), 'pairing_code': code,
                       'allow_updates': True, 'allow_system_updates': True}
            # Save the same choices in Supervisor so they survive a restart and
            # remain accurately visible in Home Assistant's Configuration tab.
            self.supervisor('/addons/self/options', {'options': choices, 'boot': 'auto'}, timeout=8)
            atomic(self.options_path, choices)
            self.enrol(choices)
            self._combined = None
            self.last_report_at, self.last_report_id = self.clock(), match[1]
        finally:
            self.lock.release()

    def enrol(self, options):
        code = str(options.get('pairing_code', '')).strip()
        if code and hashlib.sha256(code.encode()).hexdigest() != self.data.get('pairing_hash'):
            match = PAIR.fullmatch(code)
            if not match or str(uuid.UUID(match[1])) != match[1]:
                raise MaintenanceError('Use the maintenance code from Belmelo.')
            if self.data.get('active') and self.data['records'][self.data['active']]['phase'] not in ('healthy', 'recovered', 'failed', 'unknown'):
                raise MaintenanceError('Finish the current maintenance request before pairing again.')
            self.data['credential'] = {'id': match[1], 'token': match[2]}
            self.data['pairing_hash'] = hashlib.sha256(code.encode()).hexdigest()
            self.save()
        if not self.data.get('credential'):
            raise MaintenanceError('Pair the maintenance companion in Belmelo.')

    def discover(self, *, optional=False):
        self.target = None
        own = self.supervisor('/addons/self/info')
        match = re.fullmatch(r'([0-9a-f]{8})_homekind_maintenance', own.get('slug', ''))
        if not match or not own.get('repository'):
            raise MaintenanceError('Install the companion from the same Belmelo repository.')
        target = match[1]+'_homekind_bridge'
        try:
            info = self.supervisor('/addons/'+target+'/info')
            if info.get('slug') != target or info.get('repository') != own['repository']:
                raise MaintenanceError('The connector must belong to this Belmelo repository.')
        except (MaintenanceError, OSError):
            if optional:
                return None
            raise
        self.target = target
        return info

    def check_info(self, info, before=None, latest=None, require_running=True):
        if latest is not None and (needs_home_setup(info) or info.get('version_pending')):
            raise MaintenanceError('Finish the local Home update in Home Assistant first.')
        if info.get('auto_update') is not False or require_running and info.get('state') != 'started':
            raise MaintenanceError('Use managed updates and start the connector before maintenance.')
        if before is not None and info.get('version') != before:
            raise MaintenanceError('The installed connector version changed.')
        if latest is not None and info.get('version_latest') != latest:
            raise MaintenanceError('The available release changed. Review it in Belmelo.')

    def valid_backup(self, slug, record):
        if not BACKUP.fullmatch(str(slug)):
            raise MaintenanceError('The local backup reference is invalid.')
        info = self.supervisor('/backups/'+slug+'/info')
        addons = info.get('addons', [])
        if info.get('type') != 'partial' or info.get('homeassistant') is not None or info.get('folders', []) != [] or len(addons) != 1 or addons[0].get('slug') != self.target or addons[0].get('version') != record['before_version'] or info.get('extra', {}).get('homekind_operation') != record['id'] or info.get('extra', {}).get('homekind_target') != self.target or info.get('protected') is not True or not (any(value in (None, '.local') for value in info.get('locations', [info.get('location')])) or '.local' in info.get('location_attributes', {})):
            raise MaintenanceError('This backup is not the recorded connector recovery point.')
        return info

    def post_once(self, record, phase, path, payload):
        record.update(phase=phase+'_dispatch', dispatch_at=self.clock())
        self.save()
        # A lost response leaves *_dispatch in durable storage. Never resend it.
        result = self.supervisor(path, payload)
        job = result.get('job_id')
        if not isinstance(job, str) or not re.fullmatch(r'[0-9a-f-]{32,36}', job):
            raise MaintenanceError('The Supervisor job reference was not confirmed.')
        record.update(phase=phase, job_id=job)
        self.save()

    def result(self):
        record = self.data['records'].get(self.data.get('active'))
        if not record:
            return None
        phase = record['phase']
        states = {'backup': 'backing_up', 'backup_done': 'backing_up', 'update': 'updating', 'restore': 'restoring', 'verify': 'verifying'}
        return {'id': record['id'], 'state': states.get(phase, phase if phase in ('healthy', 'recovered', 'failed', 'unknown') else 'unknown'), **({'backup_id': record['backup_id']} if record.get('backup_id') else {})}

    def scheduled_check(self, record, *, reserve=False):
        if 'window_revision' not in record:
            return
        try:
            if not reserve:
                self.window_runtime.connector_window(record)
            current = self.discover()
            self.check_info(current, record['before_version'], record['target_version'])
            options = self.options()
            if (current.get('version_pending') or options.get('allow_updates') is not True
                    or options.get('allow_system_updates') is not True):
                raise MaintenanceError('Check the local maintenance status.')
            if reserve:
                self.window_runtime.connector_window(record, reserve=True)
        except (AttributeError, KeyError, ValueError, OSError, TypeError) as error:
            raise MaintenanceError('The approved window could not be checked.') from error

    def settle_window(self, record):
        if not record or 'window_management' not in record or record['phase'] not in ('healthy','failed','unknown'):
            return
        runtime = self.window_runtime
        if runtime.local()['management_id'] != record['window_management']:
            return
        journal = runtime.journal
        current = journal.read()
        inflight = current.get('inflight') if current else None
        if not inflight or inflight['operation_id'] != record['id'] or inflight['phase'] != 'reserved':
            return
        if record['phase'] == 'failed':
            journal.cancel_before_update(record['id'])
        else:
            journal.finish(record['id'], verified=record['phase'] == 'healthy')

    def clearance(self, record, operation):
        proof = {'id': record['id']}
        if 'window_revision' in record:
            proof['window_revision'] = record['window_revision']
        response = self.cloud(operation, proof)
        if 'window_revision' in record and any(response.get(k) != record[k] for k in
                ('id', 'operation', 'before_version', 'target_version', 'window_revision')):
            return False
        return response.get('authorised') is True

    def accept(self, command, info):
        if not isinstance(command, dict) or set(command) - {'id', 'operation', 'target_version', 'before_version', 'backup_id', 'recovery_of', 'authorised', 'window_revision'}:
            raise MaintenanceError('Unsupported maintenance command.')
        ident = command.get('id')
        if not isinstance(ident, str) or str(uuid.UUID(ident)) != ident or command.get('operation') not in ('update', 'recover') or not VERSION.fullmatch(str(command.get('target_version'))) or not VERSION.fullmatch(str(command.get('before_version'))):
            raise MaintenanceError('Unsupported maintenance command.')
        if ident in self.data['records']:
            return
        self.check_info(info, command['before_version'], command['target_version'] if command['operation'] == 'update' else None, require_running=command['operation'] == 'update')
        previous = None
        if command['operation'] == 'recover':
            previous = self.data['records'].get(command.get('recovery_of'))
            if not previous or previous.get('backup_id') != command.get('backup_id') or previous['before_version'] != command['target_version'] or self.clock()-previous['created_at'] > 7*86400:
                raise MaintenanceError('Recovery is limited to a recent locally recorded connector backup.')
            self.valid_backup(previous['backup_id'], previous)
        record = {key: command[key] for key in ('id', 'operation', 'target_version', 'before_version')}
        record.update(phase='authorizing', created_at=self.clock())
        if 'window_revision' in command:
            if (previous or type(command['window_revision']) is not int or not 1 <= command['window_revision'] <= 2147483647
                    or any(command.get(k) is not None for k in ('backup_id','recovery_of'))
                    or tuple(map(int, record['target_version'].split('.'))) <= tuple(map(int, record['before_version'].split('.')))):
                raise MaintenanceError('Use a new, approved connector version.')
            record['window_revision'] = command['window_revision']
            self.scheduled_check(record, reserve=True)
        if previous:
            record.update(backup_id=previous['backup_id'], backup_operation=previous['id'], password=previous['password'])
        else:
            record['password'] = secrets.token_hex(32)
        self.data['records'][ident] = record
        self.data['active'] = ident
        self.save()
        if not self.clearance(record, 'authorize'):
            record['phase'] = 'failed'
            self.save()
            return
        if previous:
            record['phase'] = 'backup_done'
            self.save()
        else:
            try:
                self.scheduled_check(record)
            except MaintenanceError:
                record['phase'] = 'failed'
                self.save()
                return
            self.post_once(record, 'backup', '/backups/new/partial', {'name': 'Belmelo connector '+command['before_version'], 'addons': [self.target], 'folders': [], 'homeassistant': False, 'location': '.local', 'password': record['password'], 'background': True, 'extra': {'homekind_operation': ident, 'homekind_target': self.target}})

    def advance(self, info, locally_enabled):
        record = self.data['records'].get(self.data.get('active'))
        if not record or record['phase'] in ('healthy', 'recovered', 'failed', 'unknown'):
            return
        phase = record['phase']
        if phase.endswith('_dispatch') or phase == 'authorizing':
            # Reconcile by observation only after an ambiguous dispatch.
            record['phase'] = 'unknown'
            self.save()
            return
        if self.clock()-record['created_at'] > 3600:
            record['phase'] = 'unknown'
            self.save()
            return
        if phase in ('backup', 'update', 'restore'):
            job = self.supervisor('/jobs/'+record['job_id'])
            if not job_finished(job):
                return
            if phase == 'backup':
                slug = job.get('reference')
                self.valid_backup(slug, record)
                record.update(phase='backup_done', backup_id=slug)
            else:
                record.update(phase='verify', verification_started=self.clock(), healthy_started=None)
            self.save()
            return
        if phase == 'backup_done':
            if not locally_enabled:
                record['phase'] = 'failed'
                self.save()
                return
            current = self.discover()
            self.check_info(current, record['before_version'], record['target_version'] if record['operation'] == 'update' else None, require_running=record['operation'] == 'update')
            source = self.data['records'].get(record.get('backup_operation'), record)
            self.valid_backup(record['backup_id'], source)
            self.cloud('report', self.report(current, True))
            self.scheduled_check(record)
            if not self.clearance(record, 'commit'):
                record['phase'] = 'failed'
                self.save()
                return
            # Check the repository latest again just before the fixed update endpoint.
            self.check_info(self.discover(), record['before_version'], record['target_version'] if record['operation'] == 'update' else None, require_running=record['operation'] == 'update')
            if self.options().get('allow_updates') is not True:
                record['phase'] = 'failed'
                self.save()
                return
            if record['operation'] == 'update':
                self.scheduled_check(record)
                self.post_once(record, 'update', '/store/addons/'+self.target+'/update', {'backup': False, 'background': True})
            else:
                self.post_once(record, 'restore', '/backups/'+record['backup_id']+'/restore/partial', {'addons': [self.target], 'folders': [], 'homeassistant': False, 'location': '.local', 'password': record['password'], 'background': True})
        elif phase == 'verify':
            healthy = info.get('state') == 'started' and info.get('version') == record['target_version']
            if healthy:
                if not 0 <= self.clock() - record.get('healthy_last', self.clock()) <= 90:
                    record['healthy_started'] = None
                record['healthy_last'] = self.clock()
                record['healthy_started'] = record.get('healthy_started') or self.clock()
                if self.clock()-record['healthy_started'] >= 60:
                    record['phase'] = 'healthy' if record['operation'] == 'update' else 'recovered'
            else:
                record['healthy_started'] = None
            self.save()

    def report(self, info, enabled):
        version, latest = info.get('version', ''), info.get('version_latest', '')
        if not VERSION.fullmatch(version) or not VERSION.fullmatch(latest):
            raise MaintenanceError('Check the installed connector version.')
        return {'protocol': 1, 'ready': enabled and managed_home_available(info),
                'auto_update': info.get('auto_update') is not False,
                'connector_running': info.get('state') == 'started',
                'connector_version': version, 'latest_version': latest,
                **({'result': self.result()} if self.result() else {})}

    def step(self):
        with self.lock:
            self._step()

    def _step(self):
        options = self.options()
        self.enrol(options)
        # Core and OS have their own permissions and readiness checks. Missing
        # Home must not suppress those checks or leave a cached target behind.
        info = self.discover(optional=True)
        enabled = options.get('allow_updates') is True
        system_busy = (self.directory / 'system-update.json').exists()
        try:
            from .window_runtime import WindowRuntime
            if not hasattr(self, 'window_runtime'):
                self.window_runtime = WindowRuntime(self)
            connector_job = self.data['records'].get(self.data.get('active'))
            self.settle_window(connector_job)
            connector_busy = self.data.get('active') and (
                not connector_job or connector_job['phase'] not in ('healthy', 'recovered', 'failed'))
            self.window_runtime.step(allow_start=not connector_busy)
            system_busy = self.window_runtime.busy()
        except Exception:
            if hasattr(self, 'window_runtime'):
                system_busy = self.window_runtime.busy()
            # The optional system lane must not interrupt connector recovery.
        if info is None:
            return
        try:
            self.advance(info, enabled)
        except MaintenanceError:
            record = self.data['records'].get(self.data.get('active'))
            if record and record['phase'] not in ('healthy', 'recovered', 'failed', 'unknown'):
                record['phase'] = 'unknown' if record['phase'].endswith('_dispatch') or record['phase'] in ('update', 'restore','verify') else 'failed'
                self.save()
        response = self.cloud('report', self.report(info, enabled))
        command = response.get('command')
        active_id = self.data.get('active')
        active = self.data['records'].get(active_id)
        # An unknown result permits only the separate, explicitly authorised
        # recovery of that exact operation. A dangling pointer needs review.
        idle = active_id is None or active and active['phase'] in ('healthy', 'recovered', 'failed')
        recovery = (active and active['phase'] == 'unknown' and isinstance(command, dict)
                    and command.get('operation') == 'recover' and command.get('recovery_of') == active_id)
        if command and enabled and not system_busy and (idle or recovery):
            self.accept(command, info)


def inventory_component(key, kind, info):
    def clean(value):
        return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+() /:-]{0,79}', value) else None
    installed, latest = clean(info.get('version')), clean(info.get('version_latest'))
    result = {'key': key, 'kind': kind, 'installed': installed, 'latest': latest,
            'pending': bool(installed and latest and installed != latest), 'updating': False}
    if isinstance(info.get('slug'), str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', info['slug']):
        result['product'] = info['slug']
    return result


def backup_projection(info, details):
    # A partial connector backup is not a full system recovery point.
    if not isinstance(details, dict) or details.get('type') != 'full' or not details.get('homeassistant') or details.get('homeassistant_exclude_database') is True:
        return {'last_at': None, 'off_device': None, 'protected': None, 'full': False}
    locations = details.get('locations')
    if not isinstance(locations, list):
        locations = [details['location']] if 'location' in details else []
    off_device = any(isinstance(x, str) and x not in ('', '.local') for x in locations) if locations else None
    remote = [x for x in locations if isinstance(x, str) and x not in ('', '.local')]
    attributes = details.get('location_attributes', {})
    protected = (all(isinstance(attributes.get(x), dict) and attributes[x].get('protected') is True for x in remote) if remote and isinstance(attributes, dict) and attributes else details.get('protected') if not any(x in (None, '.local') for x in locations) else None)
    date = details.get('date')
    return {'last_at': date if isinstance(date, str) and re.fullmatch(r'[0-9T:.+Z-]{10,40}', date) else None,
            'off_device': off_device, 'protected': protected if type(protected) is bool else None, 'full': True}


class InventoryReporter(threading.Thread):
    """Fixed GET-only Supervisor observations; never an update/restore executor."""
    def __init__(self, companion):
        super().__init__(name='homekind-maintenance-inventory', daemon=True)
        self.companion = companion
        self.session, self.sequence = str(uuid.uuid4()), 0

    def get(self, path):
        result = self.companion.call('http://supervisor' + path, self.companion.token, timeout=5)
        if not isinstance(result, dict) or result.get('result') != 'ok' or not isinstance(result.get('data'), dict):
            raise MaintenanceError('System inventory could not be verified.')
        return result['data']

    def snapshot(self):
        components, complete = [], True
        for key, kind, path in [('home_assistant_core', 'core', '/core/info'), ('home_assistant_os', 'os', '/os/info'), ('home_assistant_supervisor', 'supervisor', '/supervisor/info')]:
            try:
                components.append(inventory_component(key, kind, self.get(path)))
            except Exception:
                complete = False
        try:
            addons = self.get('/addons').get('addons', [])
            if not isinstance(addons, list) or len(addons) > 200:
                raise MaintenanceError('Invalid app inventory.')
            for addon in addons[:120]:
                if isinstance(addon, dict) and isinstance(addon.get('slug'), str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', addon['slug']):
                    components.append(inventory_component('addon_' + hashlib.sha256(addon['slug'].encode()).hexdigest()[:24], 'addon', addon))
        except Exception:
            complete = False
        backup = {'last_at': None, 'off_device': None, 'protected': None, 'full': False}
        try:
            info = self.get('/backups/info')
            backups = info.get('backups', [])
            if isinstance(backups, list):
                full = [b for b in backups if isinstance(b, dict) and b.get('type') == 'full' and BACKUP.fullmatch(str(b.get('slug', '')))]
                if full:
                    latest = max(full, key=lambda b: str(b.get('date', '')))
                    backup = backup_projection(info, self.get('/backups/' + latest['slug'] + '/info'))
        except Exception:
            pass  # Unverified is never represented as a successful backup.
        self.sequence += 1
        return {'schema': 1, 'session': self.session, 'sequence': self.sequence,
                'observed_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'components': components, 'inventory_complete': complete, 'backup': backup}

    def once(self):
        # Read an atomic credential snapshot. Do not touch the updater's journal.
        saved = json.loads(self.companion.path.read_text())
        credential = saved.get('credential', {})
        if not PAIR.fullmatch(str(credential.get('id', '')) + '.' + str(credential.get('token', ''))):
            return
        self.companion.call(HEALTH_URL, credential['token'], {'source': 'companion', 'bridge_id': credential['id'], 'report': self.snapshot()}, timeout=8)

    def run(self):
        while True:
            try:
                self.once()
            except Exception:
                pass  # Diagnostics cannot stop the updater or ordinary sensors.
            time.sleep(300)


def main():
    companion = Companion()
    InventoryReporter(companion).start()
    from .recovery_ui import start_recovery_ui
    start_recovery_ui(companion)
    while True:
        try:
            companion.loop_at = time.monotonic()
            companion.step()
        except Exception:
            # Avoid logging credentials, raw Supervisor responses or sensor data.
            print('Maintenance waiting. Check Belmelo connection health or local setup.', flush=True)
        time.sleep(15)


if __name__ == '__main__':
    main()
