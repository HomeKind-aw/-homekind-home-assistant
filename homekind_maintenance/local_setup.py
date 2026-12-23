"""Explicit local Ingress choices. No caller supplies an app, option, URL or release."""
from datetime import datetime
import re
from .maintenance import MaintenanceError

ACTIONS = {'watchdogs', 'voice', 'managed', 'care_auto', 'home_auto'}


def choices(csrf):
    buttons = [
        ('watchdogs', 'Enable recovery for Home and Care',
         'Allow Home Assistant to restart either app if its local work stalls. A Care restart closes the support connection.'),
        ('voice', 'Enable recovery for Voice', 'Only if you use Belmelo Voice 0.5.1 or later.'),
        ('care_auto', 'Enable Auto update for Care',
         'Home Assistant can update Care independently. A restart interrupts active support. '
         'Releases marked for manual installation still need your attention.'),
        ('managed', 'Use Belmelo approvals for Home',
         'First enable connector updates in Belmelo and confirm the saved schedule. '
         'This switches off Auto update for Home only. Home will wait for Belmelo release approval.'),
        ('home_auto', 'Use Home Assistant Auto update for Home',
         'Choose this instead of managed Home updates if the household wants Home Assistant to install '
         'compatible releases without Belmelo’s schedule or release approval. Care will leave Home updates to Home Assistant.')]
    return ('<details><summary>Set up automatic recovery and updates</summary>'
            '<p>Use these settings with the household’s agreement. They leave remote support and device choices unchanged.</p>'
            + ''.join('<form method="post" action="local-choice"><input type="hidden" name="csrf" value="'
                      + csrf + '"><input type="hidden" name="choice" value="' + key
                      + '"><p>' + hint + '</p><button type="submit">' + label + '</button></form>'
                      for key, label, hint in buttons)
            + '<p>Check or change any setting in Home Assistant under Settings → Apps → the app’s Info tab.</p></details>')


def configure(c, action):
    if action not in ACTIONS or not c.lock.acquire(timeout=.25):
        raise MaintenanceError('Wait for maintenance to finish, then reopen Care.')
    try:
        _apply(c, action)
    finally:
        c.lock.release()


def _apply(c, action):
    from .system_updates import SystemUpdater
    record = c.data.get('records', {}).get(c.data.get('active'))
    job = SystemUpdater(c, None).job
    if (not c.setup_status()['paired'] or
            c.data.get('active') and (not record or record['phase'] not in ('healthy', 'failed', 'recovered')) or
            job and job['phase'] not in ('healthy', 'failed', 'cancelled')):
        raise MaintenanceError('Check pairing and any unfinished maintenance operation first.')
    own = c.supervisor('/addons/self/info', timeout=4)
    repo = own.get('repository')
    if not isinstance(repo, str) or not re.fullmatch('[a-f0-9]{8}', repo) or own.get('slug') != repo+'_homekind_maintenance':
        raise MaintenanceError('Check your Belmelo installation.')
    targets = {'watchdogs': [('homekind_bridge', (0, 27, 0)), ('homekind_maintenance', (0, 3, 1))],
               'voice': [('belmelo_voice_setup', (0, 5, 1))],
               'managed': [('homekind_bridge', (0, 27, 0))],
               'home_auto': [('homekind_bridge', (0, 27, 0))],
               'care_auto': [('homekind_maintenance', (0, 3, 1))]}[action]
    flag = 'watchdog' if action in ('watchdogs', 'voice') else 'auto_update'
    desired = action != 'managed'

    def check_reservation():
        # A restart may have left a reserved or uncertain window without a
        # corresponding job. Never switch updater while this is unresolved.
        runtime = getattr(c, 'window_runtime', None)
        if flag == 'auto_update':
            if not runtime or not runtime.journal:
                raise MaintenanceError('Wait for Care to check the saved update status first.')
            saved = runtime.journal.read()
            if saved and saved.get('inflight') is not None:
                raise MaintenanceError('Check the unfinished maintenance operation first.')

    def read(slug, minimum):
        info = c.supervisor('/addons/'+slug+'/info', timeout=4)
        version = info.get('version')
        if (info.get('slug') != slug or info.get('repository') != repo or
                info.get('state') != 'started' or info.get('version_pending') or
                type(info.get(flag)) is not bool or not isinstance(version, str) or
                not re.fullmatch(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}', version) or
                tuple(map(int, version.split('.'))) < minimum):
            raise MaintenanceError('Check the installed app versions and start each selected app first.')
        return info[flag]

    def approved_schedule():
        runtime = getattr(c, 'window_runtime', None)
        if not runtime or not runtime.journal:
            raise MaintenanceError('Check the saved update window first.')
        identity = runtime.local()
        window = runtime.journal.read()
        opts = c.options()
        if (not c.setup_status()['connected'] or opts.get('allow_updates') is not True or
                opts.get('allow_system_updates') is not True or not window or
                not identity.get('enabled') or window.get('inflight') is not None or
                window.get('paused') is not False or window['policy']['enabled'] is not True or
                window.get('defer_until') and datetime.fromisoformat(window['defer_until']).timestamp() > c.clock()):
            raise MaintenanceError('Confirm your maintenance choices and active update window in Belmelo first.')
        return identity, window

    check_reservation()
    schedule = approved_schedule() if action == 'managed' else None
    # Verify all apps before the first change, then verify each write. No
    # automatic replay or rollback if a Supervisor reply is lost.
    plan = [(repo+'_'+name, minimum) for name, minimum in targets]
    for slug, minimum in plan:
        read(slug, minimum)
    for slug, minimum in plan:
        if read(slug, minimum) is not desired:
            check_reservation()
            if action == 'managed' and schedule != approved_schedule():
                raise MaintenanceError('Your saved update window changed. Check it again in Belmelo.')
            c.supervisor('/addons/'+slug+'/options', {flag: desired}, timeout=5)
            if read(slug, minimum) is not desired:
                raise MaintenanceError('Check each app in Home Assistant. Some settings could not be confirmed.')
