"""Host-neutral entrypoint for ICT 336 Deadlock Coaching & Course Prediction App.

Compatible with Render, Hugging Face Spaces, and standard Python environments.
Respects environment variables PORT and HOST with secure localhost defaults.
Runs exclusively in course_only=True mode: stateless manual prediction form only;
all shared match controls and background match-runner workers are disabled.
"""
import os
import signal
import sys
import threading
from pathlib import Path

# Ensure project root is in python path
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# R6: Do not force DEADLOCK_SHARED_ROOT=ROOT unless portable exports actually exist.
# Preserve existing shared config resolution in source checkout.
portable_candidate = ROOT / 'models' / 'browser-bulk-v1-balanced8000' / 'candidate.joblib'
if portable_candidate.is_file() and 'DEADLOCK_SHARED_ROOT' not in os.environ:
    os.environ['DEADLOCK_SHARED_ROOT'] = str(ROOT)

from deadlock_live.server import create_server, inspect_occupied_port


def main():
    host = os.environ.get('HOST', '127.0.0.1')
    raw_port = os.environ.get('PORT', '8765')
    try:
        port = int(raw_port)
    except ValueError:
        print(f"Invalid PORT environment variable: '{raw_port}', falling back to 8765", file=sys.stderr)
        port = 8765

    try:
        # R5: app.py must run in course_only=True mode
        server = create_server(port=port, host=host, course_only=True)
    except OSError:
        _kind, guidance = inspect_occupied_port(port)
        print(guidance, file=sys.stderr, flush=True)
        return 1

    actual_port = server.server_address[1]
    url = f"http://{server.server_address[0]}:{actual_port}/"
    print(f"ICT 336 Deadlock Course Predictor listening at: {url}", flush=True)
    print("Mode: course_only (Stateless manual prediction enabled; shared controls disabled)", flush=True)

    # R6: Fix signal.shutdown deadlock by invoking shutdown from another thread, cleanup in finally.
    # Do not exit from signal handler before cleanup.
    def _shutdown_handler(signum, frame):
        print(f"\nReceived signal {signum}, initiating graceful shutdown...", flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown_handler)
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, _shutdown_handler)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.runner.stop()
        server.server_close()
        print("Server shutdown and cleanup complete.", flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
