import argparse
import json
import time

from .api import ApiError, DeadlockApi
from .asset_prep import GameAssetPreparer
from .coaching import ComebackModel
from .research import DEFAULT_RESEARCH, ResearchModels, export_models
from .runner import MatchRunner
from .server import serve


def main():
    parser = argparse.ArgumentParser(description='ICT 336 live prediction with the refined ICT 324 models')
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export-models', help='Rebuild and verify the three frozen research models')
    export.add_argument('--research-path', default=str(DEFAULT_RESEARCH))
    web = commands.add_parser('serve', help='Start the local dashboard')
    web.add_argument('--port', type=int, default=8765)
    web.add_argument('--match', type=int)
    web.add_argument('--open', action='store_true')
    watch = commands.add_parser('watch', help='Collect one live match and print prediction updates')
    watch.add_argument('match_id', type=int)
    watch.add_argument('--broadcast-url')
    watch.add_argument('--experimental', action='store_true', help='Also score current stats with the 15-minute model; outside-cutoff results are experimental')
    watch.add_argument('--seconds', type=int, default=5400)
    commands.add_parser('verify-models', help='Show the model bundle integrity and research parity evidence')
    prep = commands.add_parser('prepare-assets', help='Download and cache Deadlock hero portraits and shop-item icons locally')
    prep.add_argument('--force', action='store_true', help='Re-download assets even if already cached')
    prep.add_argument('--timeout', type=float, default=15.0, help='Per-request timeout in seconds')
    prep.add_argument('--workers', type=int, default=6, help='Bounded concurrent download workers (1-8)')
    arguments = parser.parse_args()
    if arguments.command == 'export-models':
        manifest = export_models(arguments.research_path)
        print(json.dumps(manifest['verification'], indent=2))
    elif arguments.command == 'verify-models':
        models = ResearchModels()
        ComebackModel().verify()
        print(json.dumps(models.manifest['verification'], indent=2))
    elif arguments.command == 'prepare-assets':
        preparer = GameAssetPreparer(timeout=arguments.timeout, max_workers=arguments.workers)
        manifest = preparer.run(force=arguments.force)
        print(json.dumps(manifest['summary'], indent=2))
    elif arguments.command == 'serve':
        serve(arguments.port, arguments.match, arguments.open)
    elif arguments.command == 'watch':
        runner = MatchRunner()
        runner.preview_enabled = arguments.experimental
        runner.start_live(arguments.match_id, arguments.broadcast_url)
        deadline, last = time.monotonic() + arguments.seconds, None
        try:
            while time.monotonic() < deadline:
                state = runner.snapshot()
                summary = {'status': state['status'], 'message': state['message'],
                           'observed_seconds': state['snapshot']['observed_seconds'] if state['snapshot'] else None,
                           'checkpoints': [c for c in state['checkpoints'] if c['prediction']],
                           'experimental': state['experimental']}
                encoded = json.dumps(summary, sort_keys=True)
                if encoded != last:
                    print(encoded, flush=True)
                    last = encoded
                if state['status'] in ('ended', 'error', 'rate_limited'):
                    break
                time.sleep(2)
        except KeyboardInterrupt:
            pass
        finally:
            runner.stop()


if __name__ == '__main__':
    main()
