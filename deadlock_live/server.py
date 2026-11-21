"""Local-only HTTP interface for the integrated ICT 336 coaching dashboard."""
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

from .api import DeadlockApi, PROJECT
from .runner import APP_ID, ConflictError, MatchRunner

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "font-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'"
)

ASSET_MIME_TYPES = {
    '.woff2': 'font/woff2',
    '.woff': 'font/woff',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.svg': 'image/svg+xml',
    '.webp': 'image/webp',
}


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    """Prevent silent double-binding on occupied Windows ports."""
    allow_reuse_address = False


def resolve_static_asset(assets_root, raw_path):
    """Safely resolve a flat /assets/<file> path inside web/assets with strict MIME allowlisting."""
    if not raw_path or not raw_path.startswith('/assets/'):
        return None
    raw_tail = raw_path[len('/assets/'):]
    lowered = raw_tail.lower()
    if any(token in lowered for token in ('..', '\\', '%2e', '%2f', '%5c', '\x00')):
        return None
    rel = unquote(raw_tail)
    if not rel or rel.startswith('.') or '/' in rel or '\\' in rel or '..' in rel or '\x00' in rel:
        return None
    if Path(rel).name != rel:
        return None
    mime = ASSET_MIME_TYPES.get(Path(rel).suffix.lower())
    if not mime:
        return None
    root = Path(assets_root).resolve()
    direct = root / rel
    if direct.is_symlink():
        return None
    try:
        candidate = direct.resolve()
    except OSError:
        return None
    if candidate.parent != root or not candidate.is_relative_to(root) or not candidate.is_file():
        return None
    return candidate, mime


def classify_port_occupant(port, payload):
    """Distinguish this integrated dashboard from the older standalone predictor or an unknown service."""
    next_port = port + 1
    if isinstance(payload, dict) and payload.get('app_id') == APP_ID:
        root_note = f" ({payload['project_root']})" if payload.get('project_root') else ''
        return (
            'this_app',
            f'ICT 336 Deadlock Coaching Dashboard is already running on http://127.0.0.1:{port}/{root_note}. '
            f'Open that existing URL directly, or start another instance on a different port '
            f'(for example: .\\Start.ps1 -Port {next_port}).',
        )
    if (isinstance(payload, dict)
            and 'model_verification' in payload
            and 'checkpoints' in payload
            and payload.get('app_id') != APP_ID):
        return (
            'legacy_standalone',
            f'Port {port} is currently occupied by the older standalone Deadlock Live Predictor, '
            f'NOT this integrated ICT 336 Coaching Dashboard. Do not use http://127.0.0.1:{port}/ '
            f'for this dashboard. Stop the older server yourself or start this app on another port '
            f'(for example: .\\Start.ps1 -Port {next_port}).',
        )
    return (
        'unknown',
        f'Port {port} is already occupied by another local process. '
        f'Free port {port} manually or start this dashboard on another port '
        f'(for example: .\\Start.ps1 -Port {next_port}).',
    )


def inspect_occupied_port(port, timeout=1.5):
    """Probe an already-bound local port without killing or launching anything."""
    payload = None
    try:
        response = requests.get(f'http://127.0.0.1:{port}/api/state', timeout=timeout)
        if response.status_code == 200:
            payload = response.json()
    except (requests.RequestException, ValueError):
        payload = None
    return classify_port_occupant(port, payload)


def create_server(port=8765, runner=None):
    runner = runner or MatchRunner()
    web = PROJECT / 'web'
    assets_root = web / 'assets'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # No query strings, credentials, request bodies, or player identifiers in console logs.
            return

        def send(self, status, payload, content_type='application/json; charset=utf-8', cache_control='no-store'):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, allow_nan=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', cache_control)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', CSP_POLICY)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == '/api/state':
                return self.send(200, runner.snapshot())
            if path == '/api/recordings':
                return self.send(200, runner.recorded_library.snapshot())
            if path == '/api/catalog':
                catalog = PROJECT / 'models' / 'heroes.json'
                return self.send(200, json.loads(catalog.read_bytes()) if catalog.exists() else {})
            if path == '/api/item-catalog':
                return self.send(200, runner.item_catalog.payload())
            pages = {
                '/': ('index.html', 'text/html; charset=utf-8'),
                '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                '/style.css': ('style.css', 'text/css; charset=utf-8'),
            }
            if path in pages:
                name, mime = pages[path]
                return self.send(200, (web / name).read_bytes(), mime)
            if path.startswith('/assets/'):
                resolved = resolve_static_asset(assets_root, path)
                if resolved:
                    asset_path, mime = resolved
                    return self.send(200, asset_path.read_bytes(), mime, cache_control='public, max-age=3600')
                return self.send(404, {'error': 'Asset not found'})
            self.send(404, {'error': 'Not found'})

        def do_POST(self):
            # Reject cross-origin form submissions to this local control interface.
            origin = self.headers.get('Origin')
            host = self.headers.get('Host')
            if origin and urlparse(origin).netloc != host:
                return self.send(403, {'error': 'Use the local coaching desk page to control a match'})
            try:
                length = int(self.headers.get('Content-Length', 0))
                if length > 16384:
                    return self.send(413, {'error': 'Request too large'})
                body = json.loads(self.rfile.read(length) or b'{}')
                if not isinstance(body, dict):
                    raise ValueError('Request body must be a JSON object')
                path = urlparse(self.path).path
                if path == '/api/connect':
                    match_id = body.get('match_id')
                    if type(match_id) is not int or match_id <= 0:
                        raise ValueError('Enter a positive numeric match ID')
                    runner.start_live(match_id, body.get('broadcast_url') or None)
                elif path == '/api/stop':
                    runner.stop()
                elif path == '/api/playback/control':
                    runner.playback_control(body.get('session_id'), body.get('action'))
                elif path == '/api/result/check':
                    runner.check_result(body.get('session_id'))
                elif path == '/api/playback':
                    fixture_key = body.get('fixture')
                    if fixture_key in (None, 'research'):
                        runner.start_recorded()
                    elif fixture_key == 'pilot':
                        pilot_path = PROJECT / 'live-v2' / 'pilot-demo-match.json'
                        if not pilot_path.is_file():
                            raise ValueError('Pilot recorded demo match is not available yet.')
                        runner.start_recorded(fixture=pilot_path, delay=0.05)
                    elif fixture_key == 'random':
                        runner.start_random_recorded()
                    else:
                        raise ValueError('Invalid recorded playback fixture selection.')
                elif path == '/api/experimental':
                    with runner.lock:
                        runner.preview_enabled = bool(body.get('enabled'))
                        if not runner.preview_enabled:
                            runner.preview = None
                        elif runner.state and runner.state.latest:
                            runner._score()
                elif path == '/api/coaching':
                    focus_side = body.get('focus_side')
                    if focus_side is not None and focus_side not in ('auto', 'team_a', 'team_b'):
                        raise ValueError('Invalid focus team selection')
                    runner.configure_coaching(
                        focus_side=focus_side,
                        roles=body.get('roles'),
                        core_items=body.get('core_items'),
                        match_id=body.get('match_id'),
                        mode=body.get('mode'),
                        hero_ids=body.get('hero_ids'),
                        expected_revision=body.get('expected_revision', body.get('role_revision')),
                    )
                    snap = runner.snapshot()
                    return self.send(200, {
                        'ok': True,
                        'role_revision': snap['role_revision'],
                        'team_display': snap['team_display'],
                        'coaching': snap['coaching'],
                        'live_prediction': snap['live_prediction'],
                    })
                elif path == '/api/key':
                    key = str(body.get('api_key', '')).strip()
                    if len(key) > 512:
                        raise ValueError('Invalid API key')
                    runner.stop()
                    runner.api = DeadlockApi(api_key=key)
                    # Never echo, write, or log the supplied key.
                else:
                    return self.send(404, {'error': 'Not found'})
                self.send(200, {'ok': True})
            except ConflictError as error:
                self.send(409, {'error': str(error), 'conflict': True})
            except (ValueError, KeyError, OSError) as error:
                self.send(400, {'error': str(error)})

    server = LocalThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.runner = runner
    server.daemon_threads = True
    return server


def serve(port=8765, match_id=None, open_browser=False):
    try:
        server = create_server(port)
    except OSError:
        _kind, guidance = inspect_occupied_port(port)
        print(guidance, file=sys.stderr, flush=True)
        raise SystemExit(1)
    if match_id:
        server.runner.start_live(match_id)
    url = f'http://127.0.0.1:{server.server_address[1]}/'
    print(f'ICT 336 Deadlock Coaching Dashboard: {url}', flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.runner.stop()
        server.server_close()
