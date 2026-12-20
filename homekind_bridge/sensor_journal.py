"""Pairing-scoped, history-only delivery. Never dispatches HA or Belmelo actions."""
import datetime as dt
import hashlib
import json
import logging
import os
import sqlite3
import threading

CAP = 50000
TTL = 7 * 86400
BATCH = 50


class Journal:
    def __init__(self, connector):
        self.c = connector
        self.lock = threading.RLock()
        self.confirmed = None
        self.worker = None
        path = connector.directory / 'sensor_history.sqlite'
        os.close(os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600))
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=1)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS changes (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, saved REAL, entity TEXT,
                device TEXT, at TEXT, state TEXT, request TEXT NOT NULL,
                UNIQUE(entity,device,at,state,request)
            );
            CREATE INDEX IF NOT EXISTS age ON changes(saved);
            CREATE INDEX IF NOT EXISTS requests ON changes(request);
        """)
        scope = hashlib.sha256(json.dumps([connector.credentials[k] for k in
                               ('installation_id', 'bridge_id', 'token')]).encode()).hexdigest()
        with self.db:
            if self.get('scope') != scope:
                self.db.execute('DELETE FROM changes')
                self.db.execute('DELETE FROM meta')
                self.set('scope', scope)
            self.allowed = self.get('allowed', {})
            allowed = {k:v for k,v in self.allowed.items() if k in connector.allowlist}
            self._policy(allowed)
            self.allowed = allowed
            self.expire()

    def get(self, key, default=None):
        value = self.db.execute('SELECT v FROM meta WHERE k=?', (key,)).fetchone()
        return json.loads(value[0]) if value else default

    def set(self, key, value):
        self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key,json.dumps(value)))

    def _policy(self, allowed):
        for entity, device in self.allowed.items():
            if allowed.get(entity) != device:
                if self.get('request'):
                    self.set('interrupted', True)
                self.db.execute('DELETE FROM changes WHERE entity=?', (entity,))
        if self.allowed != allowed:
            self.set('allowed', allowed)

    def expire(self):
        count = self.db.execute('DELETE FROM changes WHERE saved<?',
                                (self.c.clock() - TTL,)).rowcount
        if count:
            self.set('dropped', self.get('dropped', 0) + count)
            if self.get('request'):
                self.set('interrupted', True)

    def add(self, row, request_id=None):
        with self.lock, self.db:
            if (self.c.stopping() or self.allowed.get(row['entity_id']) != [row['device_id'],row['key']]
                    or (request_id and (request_id != self.get('request') or self.get('interrupted')))):
                return False
            self.expire()
            at = dt.datetime.fromisoformat(row['at'].replace('Z','+00:00')).timestamp()
            if not 0 <= self.c.clock() - at <= TTL:
                return False
            key = (row['entity_id'], row['device_id'], row['at'], row['state'], request_id or '')
            if self.db.execute('SELECT count(*) FROM changes').fetchone()[0] >= CAP:
                if self.db.execute('SELECT 1 FROM changes WHERE entity=? AND device=? AND at=? AND state=? AND request=?', key).fetchone():
                    return True
                self.set('dropped', self.get('dropped', 0) + 1)
                return False
            self.db.execute('INSERT OR IGNORE INTO changes(saved,entity,device,at,state,request) VALUES (?,?,?,?,?,?)',
                            (at, *key))
            return True

    def prepare(self, live=None, since=""):
        with self.lock, self.db:
            self.expire()
            info = dict(protocol=1, dropped=self.get('dropped', 0), rows=[])
            ids = []
            # Refresh authorisation before sharing any retained readings.
            if self.confirmed is None or not 0 <= self.c.clock() - self.confirmed < 30:
                return info, ids
            # saved is the observation time in epoch seconds, independent of ISO offset.
            floor = dt.datetime.fromisoformat(since.replace('Z', '+00:00')).timestamp() if since else float('-inf')
            done = self.get('done')
            # Wait for the recorder to finish gathering eligible rows. Unsendable
            # request rows must not hold completion open until the journal expires.
            if done and since:
                excluded = self.db.execute('DELETE FROM changes WHERE request=? AND saved<?',
                                           (self.get('request'), floor)).rowcount
                if excluded:
                    self.set('interrupted', True)
            for seq, entity, device, at, state, request in self.db.execute(
                    'SELECT seq,entity,device,at,state,request FROM changes WHERE saved >= ? ORDER BY seq LIMIT ?', (floor, BATCH)):
                ids.append(seq)
                # A quick open/close can end at the cloud's previous state.
                # Send both edges even if the latest live state looks unchanged.
                if (not request and live and (entity,at,state) in live and
                        not self.db.execute('SELECT 1 FROM changes WHERE entity=? AND seq<>? LIMIT 1',
                                            (entity,seq)).fetchone()):
                    continue
                row = dict(entity_id=entity,device_id=device,at=at,state=state,key=self.allowed[entity][1])
                if request:
                    row['request_id'] = request
                info['rows'].append(row)
            if done and not self.db.execute('SELECT 1 FROM changes WHERE request=? LIMIT 1', (self.get('request'),)).fetchone():
                status = 'partial' if self.get('interrupted') else done
                info['completed'] = {'id': self.get('request'), 'status': status}
            return info, ids

    def confirm(self, result, ids):
        reply = result.get('history')
        if not isinstance(reply, dict) or reply.get('protocol') != 1 or reply.get('accepted') is not True:
            self.confirmed = None
            return
        request = reply.get('request')
        ident = request.get('id') if isinstance(request, dict) else None
        with self.lock, self.db:
            self.db.executemany('DELETE FROM changes WHERE seq=?', ((seq,) for seq in ids))
            allowed = {d['entity_id']: [d['id'], d['history_key']] for d in self.c.tracked
                       if d.get('history_enabled') is True and d.get('kind') != 'health'
                       and isinstance(d.get('history_key'), str) and 0 < len(d['history_key']) <= 256
                       and isinstance(d.get('id'), str) and d['id']
                       and d['entity_id'] in self.c.allowlist
                       and d['entity_id'].startswith(('sensor.', 'binary_sensor.'))}
            self._policy(allowed)
            if ident != self.get('request'):
                self.db.execute("DELETE FROM changes WHERE request<>''")
                self.set('request', ident)
                self.set('done', None)
                self.set('interrupted', False)
            self.db.commit()
            self.allowed = allowed
            self.confirmed = self.c.clock()
            start = ident and self.c.stream_connected and not self.get('done')
        if start and (not self.worker or not self.worker.is_alive()):
            self.worker = threading.Thread(target=self._recover, args=(request,), daemon=True)
            self.worker.start()

    def _recover(self, request):
        from recorder_recovery import recover
        try:
            status = recover(self.c, request, self.c.recorder_row)
        except Exception:
            logging.warning("Local history recovery could not finish.")
            status = 'partial'
        with self.lock, self.db:
            if not self.c.stopping() and self.get('request') == request['id']:
                self.set('done', status)

    def close(self):
        if self.worker:
            self.worker.join(timeout=12)
        with self.lock:
            self.db.close()
