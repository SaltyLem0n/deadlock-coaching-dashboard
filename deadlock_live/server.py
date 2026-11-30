"""Local-only HTTP interface for the integrated ICT 336 coaching dashboard."""
import json
import math
import os
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

from .api import DeadlockApi, PROJECT
from .asset_prep import load_verified_asset_manifest
from .main_model import ARM, PRESETS, VERSION, MainModelRuntime, build_manual_feature_row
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


class CourseRunner:
    """Lightweight stateless runner for course-only prediction mode."""
    def __init__(self, main_runtime=None):
        self.main_runtime = main_runtime or MainModelRuntime()
        self.mode = 'course_only'

    def stop(self):
        pass


def create_server(port=8765, runner=None, host='127.0.0.1', course_only=False, public_hosted=False):
    if runner is None:
        runner = CourseRunner() if course_only else MatchRunner()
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
            if course_only:
                denied_state_paths = {'/api/state', '/api/recordings', '/api/item-catalog', '/coaching', '/coaching/', '/coaching.js'}
                if path in denied_state_paths:
                    return self.send(403, {'error': f'Endpoint {path} is disabled in course-only prediction mode', 'course_only': True})

            if path == '/api/health':
                return self.send(200, {
                    'status': 'ok',
                    'app_id': APP_ID,
                    'app_name': 'ICT 336 Deadlock Coaching Dashboard',
                    'main_model': VERSION,
                    'mode': 'course_only' if course_only else runner.mode,
                    'course_only': course_only,
                    'portable': True,
                })
            if path == '/api/presets':
                return self.send(200, PRESETS)
            if path == '/api/model-info':
                return self.send(200, {
                    'model_version': VERSION,
                    'arm': ARM,
                    'algorithm': 'Additive Calibrated HistGradientBoostingClassifier',
                    'pipeline_stages': [
                        'Frozen fit-only preprocessing (42 ordered features)',
                        'HistGradientBoostingClassifier (additive arm)',
                        'Sigmoid (Platt-style) probability calibration',
                    ],
                    'pipeline_note': 'The frozen binary stores the preprocessor, estimator and calibrator as separate fitted stages; it is not itself a single scikit-learn Pipeline object.',
                    'calibration': 'sigmoid',
                    'feature_count': 42,
                    'evaluation': runner.main_runtime.evaluation,
                    'data_source': 'Community Deadlock API public Normal-mode match metadata (8,000 development / 1,200 final games, 79,720 continuous observation rows)',
                    'limitations': [
                        'Trained on 6v6 Normal-mode Deadlock match metadata (elapsed 180s to 4,200s).',
                        'Manual feature input is separate from live-feed inference.',
                        'UI input validation ranges serve as safety guardrails; manual inputs represent user-specified scenarios, not empirical cohort observations.',
                        'Live objective history completeness and event-class mappings remain gated.',
                    ],
                    'privacy': 'Zero user-input persistence. In-memory processing only; no disk or browser storage.',
                })
            if path == '/api/state':
                return self.send(200, runner.snapshot())
            if path == '/api/recordings':
                return self.send(200, runner.recorded_library.snapshot())
            if path == '/api/catalog':
                catalog = PROJECT / 'models' / 'heroes.json'
                return self.send(200, json.loads(catalog.read_bytes()) if catalog.exists() else {})
            if path == '/api/item-catalog':
                return self.send(200, runner.item_catalog.payload())
            if path == '/api/asset-manifest':
                return self.send(200, load_verified_asset_manifest(assets_root, resolve_fn=resolve_static_asset))
            pages = {
                '/': ('course.html' if course_only else 'index.html', 'text/html; charset=utf-8'),
                '/course.html': ('course.html', 'text/html; charset=utf-8'),
                '/coaching': ('coaching.html', 'text/html; charset=utf-8'),
                '/coaching/': ('coaching.html', 'text/html; charset=utf-8'),
                '/desk_shared.js': ('desk_shared.js', 'text/javascript; charset=utf-8'),
                '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                '/course_predictor.js': ('course_predictor.js', 'text/javascript; charset=utf-8'),
                '/coaching.js': ('coaching.js', 'text/javascript; charset=utf-8'),
                '/style.css': ('style.css', 'text/css; charset=utf-8'),
            }
            if path == '/favicon.ico':
                return self.send(204, b'', 'image/x-icon')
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
            path = urlparse(self.path).path
            # R5: In course_only mode, deny every shared state/control endpoint before any runner action, including requests with no Origin
            if course_only and path != '/api/predict':
                return self.send(403, {'error': f'Control endpoint {path} is disabled in course-only prediction mode', 'course_only': True})
            # In public_hosted mode (e.g., Render Service 2), block server shutdown and API-key mutation from public visitors.
            if public_hosted and path in ('/api/shutdown', '/api/key'):
                return self.send(403, {'error': f'Endpoint {path} is disabled on public hosted deployments', 'public_hosted': True})

            # Reject cross-origin form submissions to this local control interface.
            origin = self.headers.get('Origin')
            host = self.headers.get('Host')
            if origin and urlparse(origin).netloc != host:
                return self.send(403, {'error': 'Use the local coaching desk page to control a match'})
            try:
                try:
                    length = int(self.headers.get('Content-Length', 0))
                except (TypeError, ValueError):
                    return self.send(400, {'error': 'Invalid Content-Length header'})
                if length < 0:
                    # Never call rfile.read() with a negative size: it would block until EOF.
                    return self.send(400, {'error': 'Invalid Content-Length header'})
                if length > 16384:
                    return self.send(413, {'error': 'Request too large'})
                body = json.loads(self.rfile.read(length) or b'{}')
                if not isinstance(body, dict):
                    raise ValueError('Request body must be a JSON object')
                path = urlparse(self.path).path
                if path == '/api/predict':
                    row = build_manual_feature_row(body)
                    coached = body.get('coached_team', 'team_a')
                    if coached not in ('team_a', 'team_b'):
                        coached = 'team_a'
                    pred = runner.main_runtime.predict(
                        row,
                        mode='manual',
                        source='manual_feature_input',
                        coached_team=coached,
                    )
                    if not pred.get('available'):
                        # Honest unavailable response; never expose local paths or internal errors.
                        return self.send(503, {
                            'ok': False,
                            'error': 'The frozen main model is unavailable on this server, so no prediction was produced. '
                                     'Check the model package files and restart the app.',
                            'model_unavailable': True,
                        })
                    try:
                        baselines = runner.main_runtime.predict_baselines(row['net_worth_diff'])
                    except (ValueError, OSError, KeyError):
                        return self.send(503, {
                            'ok': False,
                            'error': 'Serialized comparison baselines are unavailable on this server.',
                            'model_unavailable': True,
                        })
                    return self.send(200, {
                        'ok': True,
                        'prediction': pred,
                        'features_used': row,
                        'baselines': baselines,
                        'evaluation': runner.main_runtime.evaluation,
                        'privacy_note': 'Ephemeral prediction only; no user inputs were saved, logged, or retained.',
                    })
                elif path == '/api/shutdown':
                    def _do_shutdown():
                        time.sleep(0.1)
                        server.shutdown()
                    threading.Thread(target=_do_shutdown, daemon=True).start()
                    return self.send(200, {'ok': True, 'message': 'ICT 336 server shutting down gracefully.'})
                elif path == '/api/connect':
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
                    elif fixture_key == 'main-model':
                        runner.start_recorded(fixture='main-model', delay=2)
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
                        session_id=body.get('session_id'),
                    )
                    snap = runner.snapshot()
                    return self.send(200, {
                        'ok': True,
                        'session_id': snap['session_id'],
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
            except (ValueError, KeyError, OSError, TypeError) as error:
                self.send(400, {'error': str(error)})

    server = LocalThreadingHTTPServer((host, port), Handler)
    server.runner = runner
    server.course_only = course_only
    server.daemon_threads = True
    return server


def serve(port=8765, match_id=None, open_browser=False, host=None):
    host = host or os.environ.get('HOST', '127.0.0.1')
    try:
        port = int(os.environ.get('PORT', port))
    except (TypeError, ValueError):
        port = 8765
    try:
        server = create_server(port, host=host)
    except OSError:
        _kind, guidance = inspect_occupied_port(port)
        print(guidance, file=sys.stderr, flush=True)
        raise SystemExit(1)
    if match_id:
        server.runner.start_live(match_id)
    url = f'http://{server.server_address[0]}:{server.server_address[1]}/'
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
