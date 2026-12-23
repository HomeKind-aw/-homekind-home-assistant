"""Paired, bounded window choices and real local component inventory.

Saving/acknowledging a window never authorises an update by itself. Transport
failure is optional; the existing connector maintenance lane keeps running.
"""
from datetime import datetime, timezone
import hashlib
import re
import secrets
from .maintenance import atomic, CLOUD, MaintenanceError, managed_home_available
from .windows import WindowJournal, WindowError, evaluate
from .window_sync import report, reconcile
from .update_diagnostics import observe

VERSION = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.+-]{0,79}')


class WindowRuntime:
    def __init__(self, companion):
        self.companion = companion
        self.path = companion.directory / 'window-enrolment.json'
        self.journal = None

    def local(self):
        c = self.companion
        credential = c.data.get('credential')
        if not isinstance(credential, dict) or set(credential) != {'id', 'token'}:
            raise WindowError('Pair maintenance before exchanging windows.')
        scope = hashlib.sha256((credential['id'] + ':' + credential['token']).encode()).hexdigest()
        enabled = c.options().get('allow_updates') is True
        old = None
        if self.path.exists():
            import json
            try:
                old = json.loads(self.path.read_text())
                if not isinstance(old, dict) or set(old) != {'schema', 'scope', 'enabled', 'management_id'} or type(old['schema']) is not int or old['schema'] != 1 or type(old['enabled']) is not bool or not isinstance(old['scope'], str) or not re.fullmatch(r'[0-9a-f]{64}', old['scope']) or not isinstance(old['management_id'], str) or not re.fullmatch(r'(?:[0-9a-f]{32})?', old['management_id']) or old['enabled'] != bool(old['management_id']):
                    raise ValueError()
            except (OSError, ValueError, TypeError):
                raise WindowError('Retain the unverified local enrolment.') from None
        if old is None or old['scope'] != scope or old['enabled'] != enabled:
            old = dict(schema=1, scope=scope, enabled=enabled,
                       management_id=secrets.token_hex(16) if enabled else '')
            atomic(self.path, old)
        # Opt-out/re-enrolment cannot acknowledge a previous installation's file.
        self.journal = WindowJournal(c.directory / ('window-' + scope[:24] + '-' + (old['management_id'] or 'off') + '.json'))
        return old

    def inventory(self, executor_ready=False):
        c = self.companion
        rows = []
        paths = [('core', 'core', 'Home Assistant Core', '/core/info'),
                 ('os', 'os', 'Home Assistant OS', '/os/info'),
                 ('supervisor', 'supervisor', 'Home Assistant Supervisor', '/supervisor/info'),
                 ('companion', 'companion', 'Belmelo Care', '/addons/self/info')]
        if c.target and re.fullmatch(r'[0-9a-f]{8}_homekind_bridge', c.target):
            paths.append(('connector', 'connector', 'Belmelo Home', '/addons/' + c.target + '/info'))
        for ident, kind, name, path in paths:
            try:
                info = c.supervisor(path, timeout=2)
                installed, available = info.get('version'), info.get('version_latest')
                installed = installed if isinstance(installed, str) and VERSION.fullmatch(installed) else None
                available = available if isinstance(available, str) and VERSION.fullmatch(available) else None
                if installed is None:
                    continue
                # can_install describes Care's executor only. Supervisor owns
                # Care updates and any Home installation with Auto update on.
                connector = (kind == 'connector' and info.get('slug') == c.target
                             and info.get('repository') == c.target.split('_', 1)[0]
                             and info.get('state') == 'started' and managed_home_available(info))
                rows.append(dict(id=ident, kind=kind, name=name, installed=installed,
                                 available=available, can_install=executor_ready and (kind in ('core','os') or connector),
                                 vendor_managed=False))
            except (MaintenanceError, OSError, ValueError):
                continue
        return rows

    def exchange(self, local, inventory, executor_ready=False, execution=None, readiness=None):
        c = self.companion
        payload = report(self.journal, management_id=local['management_id'],
                         locally_enabled=local['enabled'], inventory=inventory,
                         now=datetime.fromtimestamp(c.clock(), timezone.utc),
                         executor_ready=executor_ready, execution=execution, readiness=readiness)
        credential = dict(c.data['credential'])
        response = c.call(CLOUD + '/maintenance-windows', credential['token'],
                          {'bridge_id': credential['id'], 'report': payload}, timeout=2)
        # Re-read choices/credential after transport, before writing any receipt.
        current = self.local()
        if current != local or c.data.get('credential') != credential:
            raise WindowError('The local maintenance choice changed.')
        return response

    def busy(self):
        from .system_updates import SystemUpdater
        try:
            executor = SystemUpdater(self.companion, self.journal)
            return executor.job is not None and executor.job['phase'] not in ('healthy', 'cancelled', 'failed')
        except Exception:
            return True  # Retain an unverified operation fence.

    def connector_window(self, record, *, reserve=False):
        """Confirm a central connector rollout on the separate, journalled lane."""
        from .system_updates import SystemUpdater
        c = self.companion
        local = self.local()
        journal = self.journal
        saved = journal.read()
        if (not local['enabled'] or c.options().get('allow_system_updates') is not True
                or not saved or record['window_revision'] != saved['policy']['revision']
                or not reserve and record.get('window_management') != local['management_id']
                or self.busy()):
            raise MaintenanceError('Check the saved maintenance choices.')
        executor = SystemUpdater(c, journal)
        if not executor.ready():
            raise MaintenanceError('Wait until the home is ready for maintenance.')
        response = self.exchange(local, self.inventory(True), True, executor.status(), 'ready')
        snapshot = {k: saved[k] for k in ('policy', 'paused', 'defer_until')}
        if (not isinstance(response, dict) or type(response.get('protocol')) is not int
                or response['protocol'] != 1 or response.get('desired') != snapshot
                or response.get('authority_current') is not True or response.get('executor_ready') is not True
                or not executor.ready() or self.local() != local or self.busy()
                or c.options().get('allow_system_updates') is not True or journal.read() != saved):
            raise MaintenanceError('The maintenance choice could not be verified.')
        now = datetime.fromtimestamp(c.clock(), timezone.utc)
        checks = dict(estimate_seconds=1800 if reserve else 900, locally_enabled=True,
                      authority_current=True, service_ready=True, active_use=False)
        if reserve:
            verdict = journal.reserve(record['id'], now, expected_revision=record['window_revision'], **checks)
            if verdict['eligible']:
                record['window_management'] = local['management_id']
                return
        else:
            verdict = evaluate(saved['policy'], now, paused=saved['paused'],
                defer_until=datetime.fromisoformat(saved['defer_until']) if saved['defer_until'] else None,
                last_started_at=datetime.fromisoformat(saved['last_started_at']) if saved['last_started_at'] else None,
                last_occurrence=saved['last_occurrence'], **checks)
            if verdict['eligible'] and saved['inflight'] == dict(
                    operation_id=record['id'], phase='reserved', occurrence=verdict['occurrence']['id']):
                return
        raise MaintenanceError('The saved update window does not cover this operation.')

    def step(self, allow_start=True):
        local = self.local()
        from .system_updates import SystemUpdater
        enabled = local['enabled'] and self.companion.options().get('allow_system_updates') is True
        executor = SystemUpdater(self.companion,self.journal)
        reason = 'updates_disabled' if not enabled else 'connector_busy' if not allow_start else executor.readiness()
        ready = reason == 'ready'
        inventory = self.inventory(enabled)
        try:
            response = self.exchange(local, inventory, ready, executor.status(), reason)
        except Exception:
            if executor.job and executor.job['phase'] not in ('healthy', 'cancelled', 'failed'):
                executor.step()  # Observe an already dispatched operation during cloud outages.
            raise
        if reconcile(self.journal, response, locally_enabled=local['enabled']):
            # A distinct report acknowledges the actual durable file, not a
            # desired revision that has merely arrived over the network.
            response = self.exchange(local, inventory, ready, executor.status(), reason)
        approved = {}
        def accept_approvals(response):
            value = response.get('approved', {}) if isinstance(response, dict) else {}
            approved.clear()
            if isinstance(value,dict) and not set(value) - {'core','os'} and all(isinstance(v,str) and VERSION.fullmatch(v) for v in value.values()):
                approved.update(value)
        accept_approvals(response)
        def current_authority():
            current = self.local()
            if current != local or self.companion.options().get('allow_system_updates') is not True:
                return False
            checked = executor.readiness()
            r = self.exchange(local,self.inventory(True),checked == 'ready',executor.status(),checked)
            accept_approvals(r)
            data = self.journal.read()
            snapshot = None if data is None else {k:data[k] for k in ('policy','paused','defer_until')}
            return isinstance(r,dict) and not set(r)-{'protocol','authority_current','executor_ready','desired','approved'} and type(r['protocol']) is int and r['protocol']==1 and r['authority_current'] is True and r['executor_ready'] is True and r['desired']==snapshot and snapshot is not None
        executor.authorise = current_authority
        executor.approved = lambda component, version: approved.get(component) == version
        if ready and response.get('executor_ready') is True or executor.job and executor.job['phase'] not in ('healthy','cancelled','failed'):
            executor.step()
            # Recheck after a step; the operation may have taken Core offline.
            checked = 'updates_disabled' if not enabled else 'connector_busy' if not allow_start else executor.readiness()
            self.exchange(local,inventory,checked == 'ready',executor.status(),checked)
            reason = checked
        observe(self.companion, self.journal, executor, reason, response)
        return response
