"""Check only the public static artifact; no local models, cache or venv required."""

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public-site"
PAGES = ("index.html", "features.html", "results.html", "guide.html", "about.html")
ALLOWED = {".html", ".css", ".js", ".md", ".json", ".csv", ".woff2", ".png", ".svg", ".jpg", ".jpeg", ".webp"}
TEXT = {".html", ".css", ".js", ".md", ".json", ".csv", ".svg"}
PRIVATE = re.compile(r"file:///|[CD]:[\\/]|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]+|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|presentation-prep-|ICT324 Speaker Script|TEAM_PREPARATION_BRIEF|\b(?:steam_id|account_id)\b", re.I)


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids = set()
        self.links = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        for name in ("href", "src"):
            if attrs.get(name):
                self.links.append(attrs[name])


def check():
    errors = []
    if PUBLIC.is_symlink() or PUBLIC.resolve() != ROOT.resolve() / "public-site":
        return {"passed": False, "errors": ["Redirected public-site output"]}
    entries = sorted(PUBLIC.rglob("*"))
    files = [p for p in entries if p.is_file()]
    for entry in entries:
        if entry.is_symlink():
            errors.append(f"Symlink in artifact: {entry.relative_to(PUBLIC).as_posix()}")
    for name in (*PAGES, ".nojekyll"):
        if not (PUBLIC / name).is_file():
            errors.append(f"Missing required file: {name}")
    pages = {p: Page(p.read_text(encoding="utf-8-sig")) for p in files if p.suffix == ".html"}
    for path in files:
        rel = path.relative_to(PUBLIC).as_posix()
        if path.stat().st_nlink > 1:
            errors.append(f"Hard link in artifact: {rel}")
        if any(part.startswith(".") or part in {"handoffs", "runtime", "audit", "deadlock_live", "models", "model"} for part in path.relative_to(PUBLIC).parts) and rel != ".nojekyll":
            errors.append(f"Private or hidden artifact path: {rel}")
        allowed = path.suffix.lower() in ALLOWED or rel == ".nojekyll"
        # This exact inherited .php file is SVG source, never executable PHP.
        if rel == "assets/4e54216b61c8-load.php":
            allowed = "<svg" in path.read_text(encoding="utf-8")[:1000]
        if not allowed:
            errors.append(f"Unexpected artifact type: {rel}")
        if path.suffix.lower() in TEXT and PRIVATE.search(path.read_text(encoding="utf-8-sig")):
            errors.append(f"Private material pattern: {rel}")

    def target(source, raw):
        parts = urlsplit(raw)
        if parts.scheme in {"http", "https"}:
            if parts.hostname in {"localhost", "127.0.0.1", "::1"}:
                errors.append(f"Active loopback link in {source.name}")
            return
        if parts.scheme == "data":
            return
        if parts.scheme or parts.netloc or parts.path.startswith("/"):
            errors.append(f"Unsupported or root-absolute link in {source.name}: {raw}")
            return
        dest = (source.parent / unquote(parts.path)).resolve() if parts.path else source
        if not dest.is_relative_to(PUBLIC.resolve()):
            errors.append(f"Link leaves public-site in {source.name}: {raw}")
        elif not dest.is_file():
            errors.append(f"Broken link in {source.name}: {raw}")
        elif parts.fragment and dest in pages and unquote(parts.fragment) not in pages[dest].ids:
            errors.append(f"Broken fragment in {source.name}: {raw}")

    for page, parser in pages.items():
        for raw in parser.links:
            target(page, raw)
    for css in PUBLIC.rglob("*.css"):
        for raw in re.findall(r"url\(([^)]+)\)", css.read_text(encoding="utf-8")):
            target(css, raw.strip("\"' "))
    total = sum(p.stat().st_size for p in files)
    if total > 25_000_000:
        errors.append("Static artifact exceeds reviewed 25 MB release bound")
    return {"passed": not errors, "files": len(files), "bytes": total, "html_pages": len(pages), "errors": errors}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result = check()
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
