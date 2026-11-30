"""Host-neutral Render entrypoint for Service 2: Full ICT 336 Deadlock Coaching Dashboard.

Runs the full coaching dashboard (/ and /coaching) with public_hosted=True hardening
(disabling /api/shutdown and /api/key so public visitors cannot terminate the server
or overwrite keys), while preserving the live-model parity gate (production_approved=False).
"""
import errno
import os
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

portable_candidate = ROOT / 'models' / 'browser-bulk-v1-balanced8000' / 'candidate.joblib'
if portable_candidate.is_file() and 'DEADLOCK_SHARED_ROOT' not in os.environ:
    os.environ['DEADLOCK_SHARED_ROOT'] = str(ROOT)

from deadlock_live.coaching import ComebackModel
from deadlock_live.research import ResearchModels
from deadlock_live.runner import MatchRunner
from deadlock_live.server import create_server, inspect_occupied_port


def main():
    host = os.environ.get('HOST', '127.0.0.1')
    raw_port = os.environ.get('PORT', '8765')
    try:
        port = int(raw_port)
    except ValueError:
        print(f"Invalid PORT environment variable: '{raw_port}', falling back to 8765", file=sys.stderr)
        port = 8765

    # On Render / host-neutral environments, bind ResearchModels and ComebackModel directly
    # to the repository's local models/ and model/ folders so shared-export directories on D:\
    # are not required at boot.
    runner = MatchRunner(
        models=ResearchModels(ROOT / 'models'),
        comeback_model=ComebackModel(ROOT / 'model'),
    )

    try:
        server = create_server(port=port, runner=runner, host=host, course_only=False, public_hosted=True)
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, 10048, 98):
            _kind, guidance = inspect_occupied_port(port)
            print(guidance, file=sys.stderr, flush=True)
            return 1
        raise

    actual_port = server.server_address[1]
    url = f"http://{server.server_address[0]}:{actual_port}/"
    print(f"ICT 336 Deadlock Coaching Dashboard (public_hosted) listening at: {url}", flush=True)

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
