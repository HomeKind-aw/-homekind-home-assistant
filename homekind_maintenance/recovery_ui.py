"""Local Home Assistant Ingress view of recorded recovery keys.

No cloud credentials, generic filesystem routes or restore operations are exposed.
Only the authenticated Supervisor Ingress peer may read this page.
"""
import html
import json
import re
import threading
import secrets
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs


def update_check_details(directory):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    from .update_diagnostics import LABELS, read_observation
    observation = read_observation(directory)
    if observation is None:
        return '<details><summary>Update check</summary><p>Waiting for the first local update check.</p></details>'
    escape = lambda value: html.escape(str(value), quote=True)
    try:
        zone = ZoneInfo(observation['zone'])
    except (ValueError, ZoneInfoNotFoundError):
        zone = timezone.utc
    stamp = lambda value: datetime.fromtimestamp(value, zone).strftime('%d %b at %I:%M %p')
    body = '<p>' + escape(LABELS[observation['reason']]) + '</p><p class="hint">Last checked ' + escape(stamp(observation['at'])) + '.</p>'
    if observation['blockers']:
        body += '<p>Waiting for:</p><ul>' + ''.join('<li>' + escape(s) + '</li>' for s in observation['blockers']) + '</ul>'
    body += '<p class="hint">Audio playback does not delay updates. Home Assistant audio may pause while the system restarts.</p>'
    history = observation['history'][-8:]
    if history:
        body += '<details><summary>Recent checks</summary><ul>' + ''.join('<li>' + escape(stamp(h['at'])) + ' · ' + escape(LABELS[h['reason']]) + '</li>' for h in reversed(history)) + '</ul></details>'
    return '<details><summary>Update check</summary>' + body + '</details>'


def recovery_page(directory, selected=None):
    entries = []
    folder = directory / 'system-backups'
    for path in sorted(folder.glob('*.json'), reverse=True)[:50]:
        try:
            if path.stat().st_size > 16384:
                continue
            value = json.loads(path.read_text())
            if not re.fullmatch(r'[0-9a-f-]{36}', value.get('id', '')) or path.stem != value['id'] or not re.fullmatch(r'[a-z0-9]{8,64}', value.get('backup_id', '')) or not re.fullmatch(r'[0-9a-f]{64}', value.get('password', '')):
                continue
            entries.append(value)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    escape = lambda value: html.escape(str(value), quote=True)
    rows = []
    for value in entries:
        key = ('<label>Backup password <input readonly autocomplete="off" value="' + escape(value['password']) + '"></label>') if selected == value['id'] else ('<a href="?backup=' + escape(value['id']) + '">Show recovery key</a>')
        rows.append('<article><h2>' + escape(value.get('component', 'Home Assistant')) + ' · ' + escape(value.get('before', '')) + '</h2><p>Backup reference: <code>' + escape(value['backup_id']) + '</code></p>' + key + '</article>')
    return '''<!doctype html><html lang="en-AU"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Belmelo backup recovery</title><style>body{font:18px system-ui;background:#f8f6ef;color:#183b63;max-width:48rem;margin:2rem auto;padding:1rem}article{background:white;border-radius:1rem;padding:1rem;margin:1rem 0}input{box-sizing:border-box;width:100%;font:16px monospace;padding:.8rem}h1{font-size:1.8rem}p{line-height:1.5}a{color:#183b63}</style><h1>Belmelo backup recovery</h1><p>Each scheduled system update keeps an encrypted full backup, including the Home Assistant database. Keep its password somewhere safe with a downloaded copy of the backup.</p><p>For recovery, open Home Assistant → Settings → System → Backups, select the matching backup and use its password. An installer should review a restore because it returns the whole home to that saved point.</p>''' + (''.join(rows) or '<p>No system-update backup has been recorded yet.</p>') + '</html>'


def checks_page(companion):
    from .care_health import inspect
    checks = inspect(companion)
    rows = ''.join(
        '<article' + (' class="review"' if check.attention else '') + '><h2>'
        + html.escape(check.title) + (' &middot; Review' if check.attention else '')
        + '</h2><p>' + html.escape(check.detail) + '</p></article>' for check in checks)
    return '''<!doctype html><html lang="en-AU"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Belmelo Care | Local checks</title>
<style>
body{font:16px/1.55 system-ui,sans-serif;color:#293747;background:#fffcf6;max-width:42rem;margin:auto;padding:20px 16px}
h1,h2,a{color:#183b63}h1{font-size:26px}h2{font-size:18px;margin:0}p{margin:.4rem 0}
article,details{background:white;border:1px solid #e2e7eb;border-radius:16px;padding:16px;margin:12px 0}
article.review{background:#fff4e5;border-color:#edcfaa}.review h2{color:#80541a}
a,summary{display:inline-block;padding:10px 0;min-height:24px;margin-right:16px;font-weight:600;cursor:pointer}
summary{display:list-item}li{margin-bottom:10px}:focus-visible{outline:3px solid #ec6b50;outline-offset:3px}
</style></head><body><a href="./">Back to Care</a><a href="./checks">Check again</a>
<h1>Local checks</h1><p>This snapshot stays on the Green. Checks leave your settings unchanged.</p>
<nav aria-label="Home Assistant settings">
<a href="https://my.home-assistant.io/redirect/backup/" target="_blank" rel="noopener noreferrer">Backups</a>
<a href="https://my.home-assistant.io/redirect/repairs/" target="_blank" rel="noopener noreferrer">Repairs</a>
<a href="https://my.home-assistant.io/redirect/storage/" target="_blank" rel="noopener noreferrer">Storage</a>
</nav>
<details><summary>Set up a second backup</summary><ol>
<li>In Home Assistant, open Settings → System → Backups. Save the emergency kit privately, away from the Green and your backups.</li>
<li>Under Automatic backup, choose a daily time outside the update window. Include history and all apps. Keep a local copy and select a separate destination the household approves.</li>
<li>Check encryption for each destination. Create a full backup now, wait for the upload to finish and check again here.</li>
<li>Test recovery on a spare, isolated system with a technician. Never overwrite the working home for a test.</li>
</ol></details>''' + rows + '''
<p>For individual integrations, open Settings → Devices &amp; services, then use the entry’s menu → Health.
Review failed setup, unavailable devices and open repairs there.</p>
</body></html>'''


def maintenance_page(companion, csrf, selected=None, error=None):
    from .pairing import waiting, FINISH
    status = companion.setup_status()
    paired, connected = status['paired'], status['connected']
    escape = lambda value: html.escape(str(value), quote=True)
    form = '<form method="post" action="pair"><input type="hidden" name="csrf" value="' + escape(csrf) + '"><label for="pairing-code">Home and Care code or maintenance code</label><textarea id="pairing-code" name="pairing_code" rows="3" required maxlength="300" autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="Paste your code here"></textarea><label class="choice"><input type="checkbox" name="allow_maintenance" value="yes" required><span>Allow managed updates and backups<small>Belmelo can back up and update Home Assistant and its connector. System updates still need your chosen times and approval of a release in Belmelo.</small></span></label><button type="submit">Connect to Belmelo</button></form>'
    pending = waiting(companion)
    if pending:
        form = ('<p>Start <b>Belmelo Home</b>, open its Web UI and confirm the devices to share. '
                'Come back here within ten minutes to finish. Remote support stays off.</p>'
                '<form method="post" action="pair"><input type="hidden" name="csrf" value="' + escape(csrf) + '">'
                '<input type="hidden" name="pairing_code" value="' + FINISH + '">'
                '<input type="hidden" name="allow_maintenance" value="yes">'
                '<button type="submit">Finish setup</button></form>')
    backup = recovery_page(companion.directory, selected)
    update_check = update_check_details(companion.directory) if paired else ''
    update_check += '<p><a href="./checks">Check backups, updates and system health</a></p>'
    if paired:
        from .local_setup import choices
        update_check += choices(escape(csrf))
    backup = backup[backup.index('<h1>'):].removesuffix('</html>').replace('<h1>Belmelo backup recovery</h1>', '<h2>Backup recovery</h2>', 1)
    return '''<!doctype html><html lang="en-AU"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Belmelo Care</title><style>
body{box-sizing:border-box;font:16px/1.55 system-ui,sans-serif;background:#fffcf6;color:#293747;max-width:42rem;margin:0 auto;padding:24px 18px}*{box-sizing:border-box}h1,h2{color:#183b63;line-height:1.25}h1{font-size:26px;margin:10px 0 16px}h2{font-size:19px}p{margin:10px 0 18px}.brand{font-weight:700;color:#183b63}.card{background:white;border:1px solid #e2e7eb;border-radius:18px;padding:22px;margin:16px 0}label{display:block;font-weight:600;margin:14px 0 8px}textarea,input:not([type=checkbox]){display:block;width:100%;min-width:0;border:1px solid #b7c6d2;border-radius:10px;padding:12px;font:16px/1.5 ui-monospace,monospace;color:#183b63}textarea{resize:vertical}.choice{display:flex;align-items:flex-start;gap:11px;font-size:15px}.choice input{width:21px;height:21px;margin:3px 0;flex-shrink:0}.choice small{display:block;font-size:13px;font-weight:400;color:#5c6b7a;margin-top:4px}button{width:100%;min-height:48px;margin-top:18px;border:0;border-radius:10px;padding:12px 16px;background:#183b63;color:white;font:600 16px system-ui;cursor:pointer}.state{display:inline-block;font-size:13px;color:#28634e;background:#eaf4ee;border-radius:20px;padding:5px 10px}.hint{font-size:13px;color:#5c6b7a}.error{padding:12px;border-radius:10px;background:#fff3e3;color:#795018}details{border-top:1px solid #e2e7eb;margin-top:20px;padding-top:12px}summary{min-height:44px;cursor:pointer;color:#183b63;font-weight:600}article{border-top:1px solid #e2e7eb;padding:12px 0}a{color:#183b63}:focus-visible{outline:3px solid #ec6b50;outline-offset:3px}@media(max-width:360px){body{padding:16px 12px}.card{padding:17px}}
</style></head><body><div class="brand">Belmelo Care</div>''' + ('<p class="error" role="alert">' + escape(error) + '</p>' if error else '') + ('<section class="card"><span class="state">Connected to Belmelo</span><h1>You’re connected</h1><p>Your saved update window is managed in Belmelo. Staff review releases under <b>Support → Releases</b>.</p><p class="hint">System updates follow the window and release you approve in Belmelo.</p></section>' if connected else '<section class="card"><h1>' + ('Check your Belmelo connection' if paired else 'Connect to Belmelo') + '</h1><p>' + ('A connection has been saved. Belmelo has not confirmed a recent check yet. Use a fresh code below to reconnect.' if paired else 'Your Home code is ready.' if pending else 'For a new home, leave Belmelo Home stopped and paste its Home and Care code. If Home is already paired, use a separate maintenance code.') + '</p>' + form + '</section>') + ('<details><summary>Reconnect maintenance</summary>' + form + '</details>' if connected else '') + update_check + '<details' + (' open' if selected else '') + '><summary>Backup recovery</summary>' + backup + '</details></body></html>'


class RecoveryServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, directory, ingress_ip='172.30.32.2', companion=None):
        self.directory, self.ingress_ip = directory, ingress_ip
        self.companion, self.csrf = companion, secrets.token_urlsafe(32)
        self.setup_lock = threading.Lock()
        self.checks_lock = threading.Lock()
        super().__init__(address, RecoveryHandler)


class RecoveryHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == '/watchdog':
            return self.reply(200 if self.server.companion and self.server.companion.watchdog_ok() else 503, b'')
        parsed = urlsplit(self.path)
        allowed = self.client_address[0] == self.server.ingress_ip
        if allowed and self.path == '/checks' and self.server.companion is not None:
            if not self.server.checks_lock.acquire(blocking=False):
                return self.reply(409, b'A local check is already running. Try again in a moment.')
            try:
                body, code = checks_page(self.server.companion).encode(), 200
            except Exception:
                body, code = b'Local checks are unavailable. Open Settings in Home Assistant.', 503
            finally:
                self.server.checks_lock.release()
            return self.reply(code, body)
        if not allowed or parsed.path != '/':
            body, code = b'Open this page inside Home Assistant.', 403
        else:
            selected = parse_qs(parsed.query).get('backup', [None])[0]
            body, code = (maintenance_page(self.server.companion, self.server.csrf, selected) if self.server.companion else recovery_page(self.server.directory, selected)).encode(), 200
        self.reply(code, body)

    def do_POST(self):
        from .maintenance import MaintenanceError
        from .local_setup import ACTIONS, configure
        choice = self.path == '/local-choice'
        if self.client_address[0] != self.server.ingress_ip or self.path not in ('/pair', '/local-choice') or self.server.companion is None:
            self.reply(403, b'Open this page inside Home Assistant.')
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2048 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type', '').split(';')[0] != 'application/x-www-form-urlencoded':
                raise ValueError()
            fields = parse_qs(self.rfile.read(length).decode('utf-8'), keep_blank_values=True, strict_parsing=True, max_num_fields=3)
            expected = {'csrf', 'choice'} if choice else {'csrf', 'pairing_code', 'allow_maintenance'}
            if set(fields) != expected or any(len(v) != 1 for v in fields.values()) or not hmac.compare_digest(fields['csrf'][0], self.server.csrf):
                raise ValueError()
        except (ValueError, UnicodeError, TypeError):
            self.reply(403, b'Reopen the maintenance page and try again.')
            return
        if not self.server.setup_lock.acquire(blocking=False):
            self.reply(409, b'A connection is already being checked. Wait a moment.')
            return
        try:
            if not hmac.compare_digest(fields['csrf'][0], self.server.csrf):
                self.reply(403, b'Reopen the maintenance page and try again.')
                return
            if choice:
                if fields['choice'][0] not in ACTIONS:
                    return self.reply(403, b'Reopen Care.')
                self.server.csrf = secrets.token_urlsafe(32)
                try:
                    configure(self.server.companion, fields['choice'][0])
                except Exception:
                    return self.reply(409, maintenance_page(self.server.companion, self.server.csrf,
                        error='Check the version and Info tab for each app. Some choices may have been applied. '
                              'Check the saved maintenance window and any unfinished update before trying again.').encode())
                return self.reply(200, b'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
                    b'<p role="status">Home Assistant confirmed the selected setting. No update was requested.</p>'
                    b'<a href="./">Back to Care</a>')
            self.server.companion.connect_setup(fields['pairing_code'][0], fields['allow_maintenance'][0] == 'yes')
            self.server.csrf = secrets.token_urlsafe(32)
        except MaintenanceError as error:
            self.reply(400, maintenance_page(self.server.companion, self.server.csrf, error=str(error)).encode())
            return
        except Exception:
            self.reply(400, maintenance_page(self.server.companion, self.server.csrf, error='The connection could not be confirmed. Create a fresh code in Belmelo and try again.').encode())
            return
        finally:
            self.server.setup_lock.release()
        self.reply(303, b'', './')

    def reply(self, code, body, location=None):
        self.send_response(code)
        if location:
            self.send_header('Location', location)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)


def start_recovery_ui(companion):
    server = RecoveryServer(('0.0.0.0', 8101), companion.directory, companion=companion)
    threading.Thread(target=server.serve_forever, name='homekind-local-recovery', daemon=True).start()
    return server
