"""Local, opt-in counters for the pinned Voice Support 0.3.1 run observer.

This replaces the optional wake recorder. The model and arbitration code
are unchanged. Nothing reaches the filesystem or leaves the app.
"""
import http.client
import json
from threading import Lock, Timer
import time


def model_available():
    """Read the same fixed local capability endpoint Home Assistant uses."""
    conn = http.client.HTTPConnection("127.0.0.1", 10900, timeout=1)
    try:
        conn.request("GET", "/info")
        response = conn.getresponse()
        if response.status != 200:
            return None
        body = response.read(16385)
        if len(body) > 16384:
            return None
        info = json.loads(body)
        words = info.get("wake_words")
        if type(info.get("api_version")) is not int or info["api_version"] != 1 or not isinstance(words, list):
            return None
        return any(isinstance(w, dict) and w.get("id") == "hey_belle" for w in words)
    except (OSError, http.client.HTTPException, ValueError, AttributeError, RecursionError):
        return None
    finally:
        conn.close()


class _Attempt:
    """Accept only the small parts of a verdict needed to count an outcome."""

    def __init__(self, generation, accepted_type, rejected_type):
        self.generation = generation
        self.accepted_type = accepted_type
        self.rejected_type = rejected_type
        self.started = time.monotonic()
        self.decision = "unchecked"
        self.result = "interrupted"
        self.unchecked = None

    def heard(self, *_):
        pass

    @property
    def verdict(self):
        return None

    @verdict.setter
    def verdict(self, value):
        # An upstream fail-open response must never be a verified wake.
        if value is None:
            return
        if value.accepted is False:
            self.decision = "rejected"
        elif value.accepted is True and value.reason in (
            None, "overturned_prefix", "overturned_last"
        ):
            self.decision = "accepted"

    def answered(self, event):
        if isinstance(event, self.accepted_type):
            self.result = "accepted" if self.decision == "accepted" and not self.unchecked else "unchecked"
        elif isinstance(event, self.rejected_type):
            # Another satellite can win, even after a local accept.
            self.result = "rejected" if self.decision == "rejected" else "other"


class WakeCheck:
    """One two-minute test across the home, with no satellite identifiers."""

    def __init__(self, accepted_type, rejected_type):
        self.accepted_type = accepted_type
        self.rejected_type = rejected_type
        self.lock = Lock()
        self.generation = 0
        self.expires = 0
        self.timer = None
        self.counts = {}
        self.about = None

    def observer(self, _folder, *, about, config_files):
        # Interface used by the pinned app in voice.__main__._run.
        self.about = about
        return self

    def load(self):
        pass

    async def stop(self):
        self.clear()
        self.about = None

    def start(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.generation += 1
            self.expires = time.monotonic() + 120
            self.counts = dict(accepted=0, rejected=0, unchecked=0, interrupted=0, other=0, longest=0)
            self.timer = Timer(120, self.clear, args=(self.generation,))
            self.timer.daemon = True
            self.timer.start()

    def clear(self, generation=None):
        with self.lock:
            if generation is not None and generation != self.generation:
                return
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self.expires = 0
            self.counts = {}

    def begin(self, start, verifier):
        with self.lock:
            if time.monotonic() >= self.expires:
                return None
            try:
                word = verifier.wake_word_id(start.wake_word_phrase)
            except (AttributeError, TypeError, ValueError):
                return None
            if word != "hey_belle":
                return None
            return _Attempt(self.generation, self.accepted_type, self.rejected_type)

    def keep(self, attempt, _audio):
        # The observer API passes a stream. Never open, read or retain it.
        now = time.monotonic()
        with self.lock:
            if self.generation != attempt.generation or now >= self.expires:
                return
            self.counts[attempt.result] += 1
            if attempt.result in ("accepted", "rejected"):
                self.counts["longest"] = max(self.counts["longest"], round((now - attempt.started) * 1000))

    def panel(self, nonce):
        ready = model_available()
        if ready is None:
            status = "Voice Support has not answered yet. Refresh after start-up."
        elif not ready:
            status = "Voice Support is running without Hey Belle. Check the Belmelo Voice app version."
        else:
            status = "Voice Support offers Hey Belle."
            try:
                extra = self.about()["verifier"].get("second_opinion") is True
            except (TypeError, KeyError, AttributeError):
                extra = False
            status += (" The extra speech model is loaded." if extra else
                       " The extra speech model is still loading or unavailable.")
        content = '<section><h2>Check Hey Belle</h2><p>' + status + '</p>'
        with self.lock:
            remaining = self.expires - time.monotonic()
            active = remaining > 0
            totals = self.counts.copy()
        if active:
            content += (
                '<p><strong>Check running</strong> · ' + str(int(remaining)) + ' seconds left at last refresh.</p>'
                '<p>Try “Hey Belle, what time is it?” twice, then refresh. '
                'Check that you hear both replies.</p>'
                '<p class="status">Verified {accepted} · Rejected {rejected} · '
                'Passed without a confirmed check {unchecked} · Interrupted {interrupted} · '
                'Other microphone decisions {other}</p>'
            ).format(**totals)
            if totals["accepted"] + totals["rejected"]:
                content += '<p>Longest local check ' + str(totals["longest"]) + ' ms. This excludes the reply.</p>'
            else:
                content += ('<p>No completed check yet. Check the selected Voice Support service, '
                            'the microphone firmware and whether it sends the start of the wake phrase.</p>')
        content += ('<p>For two minutes this counts wake checks across all connected microphones. '
                    'The check saves no audio or words. Counts clear automatically when it ends.</p>')
        if active or ready:
            operation, label = ("clear_check", "End and clear") if active else ("begin_check", "Start two-minute check")
            content += ('<form method="post"><input type="hidden" name="nonce" value="' + nonce +
                        '"><input type="hidden" name="operation" value="' + operation +
                        '"><button>' + label + '</button></form>')
        return content + '<p><a href="./">Refresh results</a></p></section>'
