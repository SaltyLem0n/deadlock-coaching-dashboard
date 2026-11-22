"""Task-owned loopback HTTP server simulating the GitHub Pages project subpath /deadlock-coaching-dashboard/."""

import argparse
from http.server import HTTPServer, SimpleHTTPRequestHandler
import mimetypes
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public-site"
SUBPATH = "/deadlock-coaching-dashboard"

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/svg+xml", ".php")  # 4e54216b61c8-load.php is an extracted SVG icon


class SubpathHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        parsed = urlsplit(path).path
        if not parsed.startswith(SUBPATH + "/"):
            return str(PUBLIC / "__nonexistent_outside_subpath__")
        rel = unquote(parsed[len(SUBPATH) + 1 :])
        if not rel or rel.endswith("/"):
            rel = rel + "index.html"
        candidate = (PUBLIC / rel).resolve()
        try:
            candidate.relative_to(PUBLIC.resolve())
        except ValueError:
            return str(PUBLIC / "__nonexistent_outside_subpath__")
        return str(candidate)

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path in ("/", SUBPATH):
            target = SUBPATH + "/"
            if parsed.query:
                target += "?" + parsed.query
            self.send_response(302)
            self.send_header("Location", target)
            self.end_headers()
            return
        super().do_GET()

    def do_HEAD(self):
        parsed = urlsplit(self.path)
        if parsed.path in ("/", SUBPATH):
            target = SUBPATH + "/"
            if parsed.query:
                target += "?" + parsed.query
            self.send_response(302)
            self.send_header("Location", target)
            self.end_headers()
            return
        super().do_HEAD()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    args = parser.parse_args()
    server = HTTPServer((args.host, args.port), SubpathHandler)
    print(f"Serving {PUBLIC} at http://{args.host}:{args.port}{SUBPATH}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
