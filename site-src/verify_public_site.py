"""Static link, asset, privacy, metric reconciliation, and preservation verifier for public-site/."""

from html.parser import HTMLParser
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public-site"
HANDOFF_DIR = ROOT / "handoffs" / "ict336-public-homepage"

SECRET_RE = re.compile(
    rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"
)
LOCAL_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\|file:///|/Users/Sutee|SCHOOL DOCs)",
    re.IGNORECASE,
)
ACCOUNT_ID_RE = re.compile(r'"(?:account_id|steam_id|accountId)"\s*:\s*\d+')


class HTMLInspector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.links = []  # (tag, attr, value)

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if "id" in attr_map and attr_map["id"]:
            self.ids.add(attr_map["id"])
        for attr in ("href", "src", "action"):
            if attr in attr_map and attr_map[attr] is not None:
                self.links.append((tag, attr, attr_map[attr]))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    html_files = sorted(PUBLIC.glob("*.html"))
    if not html_files:
        raise RuntimeError("No HTML files found in public-site/")

    # 1. Parse all HTML files for IDs and links
    inspectors = {}
    for html_file in html_files:
        parser = HTMLInspector()
        parser.feed(html_file.read_text(encoding="utf-8"))
        inspectors[html_file.name] = parser

    broken_links = []
    broken_fragments = []
    forbidden_active_links = []
    checked_internal_links = 0
    checked_external_links = 0

    for page_name, parser in inspectors.items():
        for tag, attr, raw_val in parser.links:
            if raw_val.startswith(("mailto:", "javascript:", "data:")):
                continue
            parts = urlsplit(raw_val)
            if parts.scheme in ("http", "https"):
                checked_external_links += 1
                if "127.0.0.1" in parts.netloc or "localhost" in parts.netloc:
                    forbidden_active_links.append({"page": page_name, "tag": tag, "attr": attr, "url": raw_val})
                continue
            if parts.scheme:
                forbidden_active_links.append({"page": page_name, "tag": tag, "attr": attr, "url": raw_val})
                continue

            # Relative link
            if raw_val.startswith("/"):
                broken_links.append({"page": page_name, "url": raw_val, "reason": "root-absolute path breaks GitHub Pages subpath"})
                continue

            target_rel = unquote(parts.path) if parts.path else page_name
            target_path = (PUBLIC / target_rel).resolve()
            checked_internal_links += 1
            if not target_path.exists():
                broken_links.append({"page": page_name, "url": raw_val, "reason": "target file missing"})
                continue

            if parts.fragment and target_path.suffix == ".html":
                target_inspector = inspectors.get(target_path.name)
                if target_inspector and parts.fragment not in target_inspector.ids:
                    broken_fragments.append({
                        "page": page_name,
                        "url": raw_val,
                        "target_page": target_path.name,
                        "missing_id": parts.fragment,
                    })

    # 2. Verify all CSS url(...) references
    css_files = sorted((PUBLIC / "styles").glob("*.css"))
    broken_css_urls = []
    checked_css_urls = 0
    for css_file in css_files:
        text = css_file.read_text(encoding="utf-8")
        for u in re.findall(r"url\(([^)]+)\)", text):
            u = u.strip("\"' ")
            if u.startswith("data:"):
                continue
            checked_css_urls += 1
            clean_u = urlsplit(u).path
            resolved = (css_file.parent / clean_u).resolve()
            if not resolved.exists():
                broken_css_urls.append({"css": css_file.name, "url": u})

    # 3. Scan every file in public-site/ for secrets, account IDs, and absolute local paths
    privacy_findings = []
    all_public_files = sorted(p for p in PUBLIC.rglob("*") if p.is_file())
    total_public_bytes = 0
    for f in all_public_files:
        rel = f.relative_to(PUBLIC).as_posix()
        raw = f.read_bytes()
        total_public_bytes += len(raw)
        if SECRET_RE.search(raw):
            privacy_findings.append({"file": rel, "reason": "secret pattern match"})
        if f.suffix.lower() in {".html", ".css", ".js", ".json", ".md", ".csv", ".svg", ".txt", ".php"}:
            txt = raw.decode("utf-8", errors="ignore")
            m_path = LOCAL_PATH_RE.search(txt)
            if m_path:
                privacy_findings.append({"file": rel, "reason": f"local path leak: {m_path.group(0)}"})
            m_acct = ACCOUNT_ID_RE.search(txt)
            if m_acct:
                privacy_findings.append({"file": rel, "reason": f"account ID pattern: {m_acct.group(0)}"})

    # 4. Reconcile displayed research metrics against authoritative saved artifacts
    model_info = json.loads((ROOT / "model/model_info.json").read_text(encoding="utf-8"))
    selection_12m = json.loads((ROOT / "model/selection.json").read_text(encoding="utf-8"))
    ict324_man = json.loads((ROOT / "models/manifest.json").read_text(encoding="utf-8"))
    active_ptr = json.loads((ROOT / "live-v2/active-model.json").read_text(encoding="utf-8"))
    v2_man = json.loads((ROOT / "live-v2/models/live-v2-20261119-ranked500/model_manifest.json").read_text(encoding="utf-8"))
    v2_audit = json.loads((ROOT / "live-v2/audit/independent-real-model-verification.json").read_text(encoding="utf-8"))
    comeback_20m = json.loads((ROOT / "experiments/comeback-20m/results.json").read_text(encoding="utf-8"))
    ldo_audit = json.loads((ROOT / "experiments/late-game-death-objectives/ldo-v1/codex-review/audit.json").read_text(encoding="utf-8"))
    bulk_eval = json.loads((ROOT / "experiments/browser-bulk/browser-bulk-v1-balanced8000/final-evaluation.json").read_text(encoding="utf-8"))
    ext_sum = json.loads((ROOT / "experiments/ict324-cached-extension-v1/summary.json").read_text(encoding="utf-8"))
    public_sum = json.loads((PUBLIC / "files/ict336-research-summary.json").read_text(encoding="utf-8"))

    reconciliation_checks = [
        ("active_model_version", active_ptr["version"], public_sum["active_local_model_pointer"]["version"]),
        ("active_model_production_approved", active_ptr["production_approved"], public_sum["active_local_model_pointer"]["production_approved"]),
        ("comeback_12m_test_brier", round(model_info["model"]["brier"], 6), round(public_sum["studies"]["ict336_comeback_12m_released"]["final_test"]["model_brier"], 6)),
        ("comeback_12m_dummy_brier", round(model_info["dummy"]["brier"], 6), round(public_sum["studies"]["ict336_comeback_12m_released"]["final_test"]["dummy_brier"], 6)),
        ("comeback_12m_val_brier", round(selection_12m["candidates"]["logistic_regression"]["validation_brier"], 6), round(public_sum["studies"]["ict336_comeback_12m_released"]["validation_brier"]["logistic_regression_c10"], 6)),
        ("ict324_9m_correct", ict324_man["verification"][0]["correct"], public_sum["studies"]["ict324_frozen_checkpoints_639fit"]["checkpoints"][0]["test_correct"]),
        ("ict324_15m_correct", ict324_man["verification"][1]["correct"], public_sum["studies"]["ict324_frozen_checkpoints_639fit"]["checkpoints"][1]["test_correct"]),
        ("ict324_20m_correct", ict324_man["verification"][2]["correct"], public_sum["studies"]["ict324_frozen_checkpoints_639fit"]["checkpoints"][2]["test_correct"]),
        ("live_v2_full_cal_brier", round(v2_man["measured_test_summary"]["full_calibrated_overall"]["match_balanced"]["brier"], 6), round(public_sum["studies"]["continuous_live_v2_ranked500"]["test_metrics_match_balanced"]["full_calibrated"]["brier"], 6)),
        ("live_v2_soul_lead_brier", round(v2_audit["metrics"]["soul_lead_logistic"]["brier_match_balanced"], 6), round(public_sum["studies"]["continuous_live_v2_ranked500"]["test_metrics_match_balanced"]["soul_lead_logistic"]["brier"], 6)),
        ("comeback_20m_paired_delta", round(comeback_20m["paired20minus12_brier"], 6), round(public_sum["studies"]["exploratory_comeback_timing_20m"]["paired_20m_minus_12m_brier"], 6)),
        ("ldo_v1_step4_overall_brier", round(ldo_audit["metrics"]["overall"]["models"]["step4_additive"]["brier"], 5), round(public_sum["studies"]["ldo_v1_late_game_death_objectives"]["overall_brier_202_games"]["step4_additive"], 5)),
        ("ldo_v1_soul_lead_overall_brier", round(ldo_audit["metrics"]["overall"]["models"]["soul_lead_logistic"]["brier"], 5), round(public_sum["studies"]["ldo_v1_late_game_death_objectives"]["overall_brier_202_games"]["soul_lead_logistic"], 5)),
        ("browser_bulk_predictions_sha256", bulk_eval["predictions_sha256"], public_sum["studies"]["browser_bulk_v1_balanced8000_and_cached_extension"]["predictions_sha256"]),
        ("cached_extension_common_final_games", ext_sum["final_cutoff_analysis"]["common_intersection_games"], public_sum["studies"]["browser_bulk_v1_balanced8000_and_cached_extension"]["final_cohort"]["common_9_15_20_games"]),
    ]
    reconciliation_failures = [
        {"check": name, "expected": exp, "actual": act}
        for name, exp, act in reconciliation_checks
        if exp != act
    ]

    # 5. Check all 30 protected files (separating immutable frozen model/research/v2 artifacts from concurrent sibling app runtime edits)
    protected_ref = json.loads((ROOT / "validation/ui-usability/protected-before.json").read_text(encoding="utf-8"))["files"]
    concurrent_runtime_paths = {
        str(ROOT / "deadlock_live" / "runner.py"),
        str(ROOT / "deadlock_live" / "server.py"),
    }
    protected_mismatches = []
    concurrent_runtime_diffs = []
    for path_str, expected_hash in protected_ref.items():
        actual_hash = sha256_file(Path(path_str))
        if actual_hash != expected_hash:
            entry = {"path": path_str, "expected": expected_hash, "actual": actual_hash}
            if path_str in concurrent_runtime_paths:
                concurrent_runtime_diffs.append(entry)
            else:
                protected_mismatches.append(entry)

    passed = not (
        broken_links
        or broken_fragments
        or forbidden_active_links
        or broken_css_urls
        or privacy_findings
        or reconciliation_failures
        or protected_mismatches
    )

    report = {
        "passed": passed,
        "html_pages_checked": [f.name for f in html_files],
        "total_public_files": len(all_public_files),
        "total_public_bytes": total_public_bytes,
        "checked_internal_links": checked_internal_links,
        "checked_external_links": checked_external_links,
        "checked_css_urls": checked_css_urls,
        "broken_links": broken_links,
        "broken_fragments": broken_fragments,
        "forbidden_active_links": forbidden_active_links,
        "broken_css_urls": broken_css_urls,
        "privacy_findings": privacy_findings,
        "reconciliation_checks_count": len(reconciliation_checks),
        "reconciliation_failures": reconciliation_failures,
        "protected_files_checked": len(protected_ref),
        "frozen_model_and_research_mismatches": protected_mismatches,
        "concurrent_sibling_task_runtime_diffs": concurrent_runtime_diffs,
    }

    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    (HANDOFF_DIR / "static-verification-receipt.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(report, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    verify()
