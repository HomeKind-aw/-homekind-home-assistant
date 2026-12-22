"""Run the original maintenance loop even if independent support is unavailable."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

from .. import maintenance


def start_broker():
    # Legacy and opted-out homes do not start any support processes.
    settings = json.loads(Path("/data/options.json").read_text())
    if settings.get("support", {}).get("enabled") is not True:
        return None
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "homekind_maintenance.support.broker"],
        env={"SUPERVISOR_TOKEN": os.environ["SUPERVISOR_TOKEN"]},
        cwd="/opt/homekind", start_new_session=True, close_fds=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def supervise(stop):
    while not stop.is_set():
        try:
            child = start_broker()
            if child is not None:
                try:
                    while child.poll() is None and not stop.wait(1):
                        pass
                finally:
                    # Reap the entire support group, including any orphaned
                    # tunnel or ingress process after a broker failure.
                    for sig in (signal.SIGTERM, signal.SIGKILL):
                        try:
                            os.killpg(child.pid, sig)
                        except ProcessLookupError:
                            break
                        try:
                            child.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            pass
        except Exception:
            pass  # Missing or invalid support settings never stop maintenance.
        stop.wait(30)


def main():
    def halt(*args):
        raise SystemExit()

    signal.signal(signal.SIGTERM, halt)
    stop = threading.Event()
    thread = threading.Thread(target=supervise, args=(stop,), daemon=True)
    try:
        thread.start()
    except RuntimeError:
        thread = None
    try:
        maintenance.main()
    finally:
        stop.set()
        if thread is not None:
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
