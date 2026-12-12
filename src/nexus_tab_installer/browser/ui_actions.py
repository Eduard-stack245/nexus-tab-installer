"""Explicit user-initiated UI handoffs to a paired browser profile."""
import secrets
import threading
import time
import re


class BrowserActions:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.pending = None

    def request(self, sources, kind='bookmarks', mode='replace'):
        profiles = {s.split(':', 1)[1] for s in sources if ':' in s
                    and re.fullmatch(r'[0-9a-f]{32}', s.split(':', 1)[1])}
        if kind != 'bookmarks' or mode not in ('append', 'replace') or len(profiles) != 1:
            return None
        with self.lock:
            self.pending = {'id': secrets.token_hex(16), 'kind': kind,
                            'source': profiles.pop(), 'until': self.clock() + 35,
                            'state': 'waiting', 'mode': mode}
            return self.pending['id']

    def claim(self, source):
        with self.lock:
            p = self.pending
            if (not p or p['state'] != 'waiting' or p['source'] != source
                    or self.clock() >= p['until']):
                return None
            p['state'] = 'sent'
            action = {'id': p['id'], 'kind': p['kind']}
            if p['mode'] == 'append':
                action['mode'] = 'append'
            return action

    def complete(self, source, action_id, ok):
        with self.lock:
            p = self.pending
            if (not p or p['state'] != 'sent' or p['source'] != source
                    or p['id'] != action_id or self.clock() >= p['until'] or type(ok) is not bool):
                return False
            p['state'] = 'opened' if ok else 'failed'
            return True

    def status(self, action_id):
        with self.lock:
            p = self.pending
            if not p or p['id'] != action_id:
                return 'expired'
            if p['state'] in ('opened', 'failed'):
                return p['state']
            return 'expired' if self.clock() >= p['until'] else p['state']

    def cancel(self):
        with self.lock:
            self.pending = None
