"""First installation, local Ingress only. No shared long-lived credential."""
import datetime
import hashlib
import http.client
import json
import re
import secrets
import uuid
from urllib.parse import urlsplit

from .maintenance import CLOUD, MaintenanceError

BUNDLE = re.compile(r'BC1\.([a-f0-9]{64})\.([a-f0-9]{64})\.(sb_publishable_[A-Za-z0-9_-]{16,120})')
FINISH = 'finish-home-and-care'
EMPTY = {'pairing_code': '', 'read_only': True, 'entity_ids': [],
         'live_camera_entity_ids': [], 'media_control_entity_ids': []}


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def exchange(pending, finish):
    # Fixed project and RPC. The code never determines a URL or service.
    connection = http.client.HTTPSConnection(urlsplit(CLOUD).hostname, timeout=5)
    try:
        payload = {'p_home_hash': pending['home_hash'], 'p_proof': pending['proof'],
                   'p_installation_id': pending['installation'], 'p_care_hash': digest(pending['key']),
                   'p_finish': finish}
        connection.request('POST', '/rest/v1/rpc/hk_claim_home_care', json.dumps(payload),
                           {'Content-Type': 'application/json', 'apikey': pending['publishable']})
        response = connection.getresponse()
        if response.status == 200:
            data = response.read(1025)
            if len(data) <= 1024:
                result = json.loads(data)
                if isinstance(result, dict):
                    return result
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        connection.close()
    raise MaintenanceError('Check the owner’s setup approval and that the ten-minute code is still current.')


def fresh(companion):
    options = companion.options()
    support = options.get('support', {})
    if (companion.data.get('credential') or companion.data.get('records') or companion.data.get('pairing_hash')
            or companion.data.get('active') or (companion.directory / 'system-update.json').exists()
            or options.get('pairing_code') != '' or options.get('allow_updates') is not False
            or options.get('allow_system_updates') is not False or not isinstance(support, dict)
            or any(support.values())):
        raise MaintenanceError('Use separate connection settings for a home that is already set up.')


def waiting(companion):
    pending = getattr(companion, '_combined', None)
    return bool(pending and companion.clock() < pending['expires'] and not companion.data.get('credential'))


def stage(companion, code, info):
    match = BUNDLE.fullmatch(code)
    if not match or match[1] == match[2]:
        raise MaintenanceError('Paste the complete Home and Care code from Belmelo.')
    fresh(companion)
    if (not re.fullmatch(r'\d{1,3}\.\d{1,3}\.\d{1,3}', str(info.get('version', '')))
            or tuple(map(int, info['version'].split('.'))) < (0, 26, 8)
            or info.get('state') not in ('stopped', 'unknown', 'initialized')
            or info.get('options') != EMPTY or info['options']['read_only'] is not True):
        raise MaintenanceError('Install Belmelo Home 0.26.8 or later and leave it stopped with its original settings.')
    # Keep pending approval in RAM only. A restart requires a fresh setup
    # path. No pairing credential or maintenance choice is active yet.
    pending = {'home_hash': digest(match[1]), 'proof': match[2], 'publishable': match[3],
               'key': secrets.token_hex(32), 'installation': str(uuid.uuid4()), 'target': companion.target}
    result = exchange(pending, False)
    expiry = datetime.datetime.fromisoformat(str(result.get('expires_at')))
    if (result.get('reserved') is not True or expiry.tzinfo is None or
            not 0 < expiry.timestamp()-companion.clock() <= 601):
        raise MaintenanceError('Create a fresh Home and Care code to continue.')
    pending['expires'] = expiry.timestamp()
    fresh(companion)
    current = companion.discover()
    if (companion.target != pending['target'] or current.get('state') != info['state']
            or current.get('version') != info['version'] or current.get('options') != EMPTY
            or current['options']['read_only'] is not True):
        raise MaintenanceError('The local setup changed. Check Belmelo Home before continuing.')
    # Supervisor sends only a Home invitation to the verified same-repository
    # app. The Home admin chooses its scope separately before enrolment.
    options = dict(EMPTY, pairing_code='BC1.' + match[1] + '.' + pending['installation'])
    companion.supervisor('/addons/'+companion.target+'/options', {'options': options}, timeout=8)
    companion._combined = pending


def finish(companion, info):
    fresh(companion)
    if not waiting(companion):
        companion._combined = None
        raise MaintenanceError('This setup has expired. Check Home in Belmelo before continuing.')
    pending = companion._combined
    if companion.target != pending['target'] or info.get('state') != 'started':
        raise MaintenanceError('Start Belmelo Home and confirm your devices in its Web UI first.')
    result = exchange(pending, True)
    link_id = str(result.get('link_id', ''))
    if str(uuid.UUID(link_id)) != link_id or not waiting(companion):
        raise MaintenanceError('Check your connection in Belmelo.')
    fresh(companion)
    return link_id + '.' + pending['key']
