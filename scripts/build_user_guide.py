"""Build self-contained offline HTML (docs/user-guide/index.html) from wiki/user-guide.md.

OOP Markdown-to-HTML compiler tailored for the ICT 336 Deadlock Coaching Dashboard
User Guide: zero external dependencies, valid anchor IDs, verified relative links,
responsive mobile layout, and print-ready @page / @media print CSS.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_MD = ROOT / "wiki" / "user-guide.md"
OUT_DIR = ROOT / "docs" / "user-guide"
OUT_HTML = OUT_DIR / "index.html"


class GuideMarkdownRenderer:
    """Convert wiki/user-guide.md into semantic, print-friendly HTML."""

    def __init__(self, root: Path, out_dir: Path) -> None:
        self.root = root
        self.out_dir = out_dir

    @staticmethod
    def slugify(text: str) -> str:
        plain = re.sub(r"`([^`]+)`", r"\1", text)
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
        plain = re.sub(r"[*_~]", "", plain).strip().lower()
        slug = re.sub(r"[^a-z0-9\s-]", "", plain)
        slug = re.sub(r"\s+", "-", slug)
        return slug

    def rewrite_href(self, href: str) -> str:
        if href.startswith(("#", "http://", "https://", "mailto:")):
            return href
        if href.startswith("../docs/user-guide/"):
            return href[len("../docs/user-guide/"):]
        if href.startswith("../"):
            return "../" + href
        # Bare wiki-relative link like Home.md
        return "../../wiki/" + href

    def render_inline(self, text: str) -> str:
        # Protect code spans first
        tokens: list[str] = []

        def _stash(val: str) -> str:
            idx = len(tokens)
            tokens.append(val)
            return f"\x00T{idx}\x00"

        def _code_repl(m: re.Match[str]) -> str:
            return _stash(f"<code>{html.escape(m.group(1))}</code>")

        out = re.sub(r"`([^`]+)`", _code_repl, text)
        out = html.escape(out, quote=False)

        # Links [label](href)
        def _link_repl(m: re.Match[str]) -> str:
            label = m.group(1)
            href = self.rewrite_href(m.group(2))
            ext = ' target="_blank" rel="noopener noreferrer"' if href.startswith(("http://", "https://")) else ""
            return _stash(f'<a href="{html.escape(href, quote=True)}"{ext}>{label}</a>')

        out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _link_repl, out)
        # Bold + italic
        out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
        out = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", out)

        for idx, val in enumerate(tokens):
            out = out.replace(f"\x00T{idx}\x00", val)
        return out

    def compile(self, markdown_text: str) -> str:
        lines = markdown_text.splitlines()
        out: list[str] = []
        i = 0
        n = len(lines)

        while i < n:
            line = lines[i]
            stripped = line.strip()

            if not stripped:
                i += 1
                continue

            if stripped == "---":
                out.append("<hr />")
                i += 1
                continue

            # Fenced code block
            if stripped.startswith("```"):
                lang = stripped[3:].strip()
                code_lines: list[str] = []
                i += 1
                while i < n and not lines[i].strip().startswith("```"):
                    code_lines.append(lines[i])
                    i += 1
                i += 1  # closing fence
                cls = f' class="lang-{html.escape(lang)}"' if lang else ""
                out.append(f"<pre><code{cls}>{html.escape(chr(10).join(code_lines))}</code></pre>")
                continue

            # Headings
            h_match = re.match(r"^(#{1,4})\s+(.*)$", stripped)
            if h_match:
                level = len(h_match.group(1))
                raw_title = h_match.group(2).strip()
                slug = self.slugify(raw_title)
                out.append(f'<h{level} id="{slug}">{self.render_inline(raw_title)}</h{level}>')
                i += 1
                continue

            # Figure: ![alt](src) optionally followed by *caption*
            img_match = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
            if img_match:
                alt = html.escape(img_match.group(1), quote=True)
                src = html.escape(self.rewrite_href(img_match.group(2)), quote=True)
                caption_html = ""
                if i + 1 < n and lines[i + 1].strip().startswith("*") and lines[i + 1].strip().endswith("*"):
                    cap_raw = lines[i + 1].strip()[1:-1].strip()
                    caption_html = f"<figcaption>{self.render_inline(cap_raw)}</figcaption>"
                    i += 2
                else:
                    i += 1
                is_mobile = "mobile" in src.lower()
                fig_cls = "guide-figure is-mobile-shot" if is_mobile else "guide-figure"
                out.append(
                    f'<figure class="{fig_cls}">'
                    f'<img src="{src}" alt="{alt}" loading="eager" />'
                    f"{caption_html}</figure>"
                )
                continue

            # Blockquote
            if stripped.startswith(">"):
                q_lines: list[str] = []
                while i < n and lines[i].strip().startswith(">"):
                    raw_q = re.sub(r"^\s*>\s?", "", lines[i])
                    q_lines.append(raw_q)
                    i += 1
                inner_html = self.compile("\n".join(q_lines))
                out.append(f'<blockquote class="callout">{inner_html}</blockquote>')
                continue

            # Markdown table
            if stripped.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
                headers = [c.strip() for c in stripped.strip("|").split("|")]
                i += 2
                rows: list[list[str]] = []
                while i < n and lines[i].strip().startswith("|"):
                    rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                    i += 1
                thead = "".join(f"<th>{self.render_inline(h)}</th>" for h in headers)
                tbody_rows = []
                for r in rows:
                    tds = "".join(f"<td>{self.render_inline(c)}</td>" for c in r)
                    tbody_rows.append(f"<tr>{tds}</tr>")
                out.append(
                    '<div class="table-wrap" role="region" tabindex="0">'
                    f"<table><thead><tr>{thead}</tr></thead><tbody>{''.join(tbody_rows)}</tbody></table>"
                    "</div>"
                )
                continue

            # Ordered list (supports indented sub-bullets & fenced code inside items)
            if re.match(r"^\d+\.\s+", stripped):
                is_toc = bool(out and 'id="table-of-contents"' in out[-1])
                out.append('<ol class="toc-list">' if is_toc else "<ol>")
                while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                    item_lines = [re.sub(r"^\d+\.\s+", "", lines[i].strip(), count=1)]
                    i += 1
                    while i < n:
                        nxt = lines[i]
                        if not nxt.strip():
                            break
                        if nxt.startswith(("   ", "\t")) or nxt.strip().startswith("```"):
                            if nxt.strip().startswith("```"):
                                item_lines.append(nxt.strip())
                                i += 1
                                while i < n and not lines[i].strip().startswith("```"):
                                    item_lines.append(lines[i].lstrip(" "))
                                    i += 1
                                if i < n:
                                    item_lines.append("```")
                                    i += 1
                                continue
                            item_lines.append(nxt.strip())
                            i += 1
                        else:
                            break
                    out.append(f"<li>{self._render_list_item(item_lines)}</li>")
                out.append("</ol>")
                continue

            # Unordered list / task checklist
            if stripped.startswith("- "):
                is_checklist = stripped.startswith(("- [ ] ", "- [x] "))
                ul_cls = ' class="checklist"' if is_checklist else ""
                out.append(f"<ul{ul_cls}>")
                while i < n and lines[i].strip().startswith("- "):
                    raw_item = lines[i].strip()[2:]
                    sub_lines: list[str] = []
                    i += 1
                    while i < n and lines[i].startswith(("  ", "\t")) and lines[i].strip():
                        sub_lines.append(lines[i].strip())
                        i += 1
                    if raw_item.startswith("[ ] "):
                        lead = '<span class="chk" aria-hidden="true">&#9744;</span> ' + self.render_inline(raw_item[4:])
                    elif raw_item.startswith("[x] "):
                        lead = '<span class="chk" aria-hidden="true">&#9745;</span> ' + self.render_inline(raw_item[4:])
                    else:
                        lead = self.render_inline(raw_item)
                    if sub_lines:
                        lead += self.compile("\n".join(sub_lines))
                    out.append(f"<li>{lead}</li>")
                out.append("</ul>")
                continue

            # Paragraph (preserve markdown hard line breaks ending in 2+ spaces)
            p_raw = [line]
            i += 1
            while i < n and lines[i].strip() and not re.match(
                r"^(#{1,4}\s+|---$|```|>|\||!\[|\d+\.\s+|- )", lines[i].strip()
            ):
                p_raw.append(lines[i])
                i += 1
            rendered_parts: list[str] = []
            for idx_p, raw_ln in enumerate(p_raw):
                hard_br = raw_ln.endswith("  ") and idx_p < len(p_raw) - 1
                rendered_parts.append(self.render_inline(raw_ln.strip()))
                if hard_br:
                    rendered_parts.append("<br />")
                elif idx_p < len(p_raw) - 1:
                    rendered_parts.append(" ")
            out.append(f"<p>{''.join(rendered_parts)}</p>")

        return "\n".join(out)

    def _render_list_item(self, item_lines: list[str]) -> str:
        if len(item_lines) == 1:
            return self.render_inline(item_lines[0])
        lead = self.render_inline(item_lines[0])
        rest = self.compile("\n".join(item_lines[1:]))
        return f"<p>{lead}</p>{rest}"


HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ICT 336 Deadlock Coaching Dashboard — User Guide</title>
  <style>
    :root {
      --bg: #f8f4ee;
      --paper: #ffffff;
      --ink: #1f1a16;
      --muted: #5b4f45;
      --border: #ddd3c5;
      --accent: #1d6f4e;
      --accent-soft: #eaf5ef;
      --warn-bg: #fdf5e4;
      --warn-border: #c58b2a;
      --code-bg: #241c16;
      --code-ink: #f7eddf;
    }
    * { box-sizing: border-box; }
    html { scroll-behavior: smooth; }
    body {
      margin: 0;
      padding: 24px 16px 56px;
      background: var(--bg);
      color: var(--ink);
      font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Arial, sans-serif;
      font-size: 15.5px;
      line-height: 1.62;
    }
    .guide-shell {
      width: 100%;
      max-width: 960px;
      margin: 0 auto;
      background: var(--paper);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 36px 44px 48px;
      box-shadow: 0 6px 24px rgba(31, 26, 22, 0.06);
      overflow-wrap: break-word;
    }
    .topbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding-bottom: 14px;
      margin-bottom: 20px;
      border-bottom: 2px solid #241c16;
      font-size: 13px;
      color: var(--muted);
    }
    .topbar-brand {
      font-weight: 700;
      color: #241c16;
      letter-spacing: 0.02em;
    }
    .topbar-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }
    .pill-link {
      display: inline-block;
      padding: 4px 10px;
      border: 1px solid var(--border);
      border-radius: 999px;
      background: var(--bg);
      color: var(--accent);
      font-weight: 600;
      text-decoration: none;
    }
    .pill-link:hover { background: var(--accent-soft); }
    h1 {
      font-family: Georgia, "Bookman Old Style", serif;
      font-size: 28px;
      line-height: 1.25;
      margin: 0 0 14px;
      color: #241c16;
    }
    h2 {
      font-family: Georgia, "Bookman Old Style", serif;
      font-size: 21px;
      line-height: 1.3;
      margin: 30px 0 12px;
      padding-bottom: 5px;
      border-bottom: 1px solid var(--border);
      color: #241c16;
      break-after: avoid;
      page-break-after: avoid;
    }
    h3 {
      font-size: 16.5px;
      margin: 20px 0 8px;
      color: #2c221b;
      break-after: avoid;
      page-break-after: avoid;
    }
    p { margin: 0 0 12px; }
    a { color: var(--accent); text-decoration: underline; }
    a:hover { color: #124b34; }
    hr { border: 0; border-top: 1px solid var(--border); margin: 22px 0; }
    ul, ol { margin: 0 0 14px; padding-left: 24px; }
    ol.toc-list { columns: 2; column-gap: 28px; }
    ol.toc-list li { break-inside: avoid; page-break-inside: avoid; }
    li { margin-bottom: 6px; }
    li > p { margin-bottom: 6px; }
    ul.checklist { list-style: none; padding-left: 4px; }
    ul.checklist li { padding-left: 4px; }
    .chk { font-size: 16px; color: var(--accent); margin-right: 4px; }
    code {
      font-family: Consolas, "Courier New", monospace;
      font-size: 0.9em;
      background: #f1ebe2;
      color: #241c16;
      padding: 1px 5px;
      border-radius: 4px;
    }
    pre {
      background: var(--code-bg);
      color: var(--code-ink);
      padding: 12px 15px;
      border-radius: 7px;
      max-width: 100%;
      overflow-x: auto;
      margin: 8px 0 14px;
      font-size: 13.5px;
      line-height: 1.48;
      break-inside: avoid;
      page-break-inside: avoid;
    }
    pre code { background: transparent; color: inherit; padding: 0; overflow-wrap: normal; }
    blockquote.callout {
      margin: 14px 0 18px;
      padding: 12px 16px;
      background: var(--warn-bg);
      border-left: 4px solid var(--warn-border);
      border-radius: 0 6px 6px 0;
      break-inside: avoid;
      page-break-inside: avoid;
    }
    blockquote.callout p:last-child { margin-bottom: 0; }
    .table-wrap {
      width: 100%;
      overflow-x: auto;
      margin: 12px 0 18px;
      border: 1px solid var(--border);
      border-radius: 7px;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13.8px;
      min-width: 520px;
    }
    th, td {
      text-align: left;
      vertical-align: top;
      padding: 8px 10px;
      border-bottom: 1px solid var(--border);
    }
    th {
      background: #241c16;
      color: #f7eddf;
      font-weight: 600;
    }
    tr:nth-child(even) td { background: #fbf8f4; }
    tr { break-inside: avoid; page-break-inside: avoid; }
    figure.guide-figure {
      margin: 16px 0 20px;
      padding: 10px;
      background: #241c16;
      border: 1px solid #4a3c30;
      border-radius: 8px;
      break-inside: avoid;
      page-break-inside: avoid;
    }
    figure.guide-figure img {
      display: block;
      width: 100%;
      height: auto;
      border-radius: 4px;
    }
    figure.guide-figure.is-mobile-shot {
      max-width: 340px;
      margin-left: auto;
      margin-right: auto;
    }
    figure.guide-figure figcaption {
      margin-top: 8px;
      font-size: 12.8px;
      line-height: 1.45;
      color: #e9dccb;
    }
    figure.guide-figure figcaption code {
      background: #3b3027;
      color: #8de7b0;
    }
    .doc-footer {
      margin-top: 32px;
      padding-top: 14px;
      border-top: 1px solid var(--border);
      font-size: 12.5px;
      color: var(--muted);
    }
    @media (max-width: 640px) {
      body { padding: 10px 8px 32px; font-size: 15px; }
      .guide-shell { padding: 20px 16px 28px; border-radius: 6px; }
      h1 { font-size: 23px; }
      h2 { font-size: 18.5px; }
      ol.toc-list { columns: 1; }
      code { overflow-wrap: anywhere; }
      table { font-size: 13px; }
    }
    @page {
      size: A4 portrait;
      margin: 14mm 13mm 15mm 13mm;
    }
    @media print {
      body {
        background: #ffffff;
        padding: 0;
        font-size: 10.2pt;
        line-height: 1.46;
      }
      .guide-shell {
        max-width: none;
        border: 0;
        border-radius: 0;
        box-shadow: none;
        padding: 0;
      }
      .topbar-actions { display: none; }
      h1 { font-size: 18pt; margin-bottom: 8pt; }
      h2 { font-size: 13.5pt; margin: 16pt 0 6pt; }
      h3 { font-size: 11.2pt; margin: 11pt 0 4pt; }
      pre { font-size: 8.8pt; padding: 7pt 9pt; }
      .table-wrap { overflow: visible; border-radius: 3px; }
      table { min-width: 0; font-size: 8.6pt; }
      th, td { padding: 5pt 6pt; }
      figure.guide-figure {
        padding: 6pt;
        margin: 10pt 0 12pt;
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
      }
      figure.guide-figure img { max-height: 92mm; width: auto; max-width: 100%; margin: 0 auto; }
      figure.guide-figure.is-mobile-shot { max-width: 50mm; }
      figure.guide-figure.is-mobile-shot img { max-height: 76mm; }
      figure.guide-figure figcaption { font-size: 8.4pt; }
      .doc-footer { margin-top: 10pt; padding-top: 6pt; font-size: 8.4pt; }
      th, blockquote.callout, pre {
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
      }
      a { color: #16593e; text-decoration: none; }
    }
  </style>
</head>
<body>
  <article class="guide-shell">
    <header class="topbar">
      <span class="topbar-brand">ICT 336 · Deadlock Coaching Dashboard · Offline User Guide</span>
      <nav class="topbar-actions" aria-label="Quick links">
        <a class="pill-link" href="#5-minute-quick-start-no-live-match-required">Quick Start</a>
        <a class="pill-link" href="#table-of-contents">Contents</a>
        <a class="pill-link" href="#11-troubleshooting-guide">Troubleshooting</a>
        <a class="pill-link" href="#12-ict-324-classroom-presentation-checklist">Class Demo</a>
        <a class="pill-link" href="Deadlock%20Coaching%20Dashboard%20User%20Guide.pdf">Printable PDF</a>
      </nav>
    </header>
    __BODY__
    <footer class="doc-footer">
      Local offline user guide for <strong>ICT 336 · Predicting Comebacks in Ranked Deadlock</strong>. Generated directly from <code>wiki/user-guide.md</code>. Model status: experimental (<code>production_approved: false</code>). <em>Deadlock</em> and related assets belong to Valve Corporation; independent academic project.
    </footer>
  </article>
</body>
</html>
"""


def main() -> None:
    md_text = SRC_MD.read_text(encoding="utf-8")
    renderer = GuideMarkdownRenderer(ROOT, OUT_DIR)
    body_html = renderer.compile(md_text)
    full_html = HTML_TEMPLATE.replace("__BODY__", body_html)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_HTML.write_text(full_html, encoding="utf-8")
    print(f"Built {OUT_HTML} ({len(full_html):,} chars)")


if __name__ == "__main__":
    main()
