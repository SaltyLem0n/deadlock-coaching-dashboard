"""9/12/15/20 comeback timing comparison on matched eligible LDO development cohort.

Uses fixed 180s lookback (6/9/12/17m) with <=5.0s as-of lag bound, purged
expanding chronological folds, own-dummy skill, trailing-side switch counts,
and compares economy-only vs economy + death/objective/interaction.
Never touches the final_test holdout.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from deadlock_live.ldo.features import assemble_ldo_sample_features
from deadlock_live.ldo.objectives import parse_objective_events

CHECKPOINTS_S: tuple[int, ...] = (540, 720, 900, 1200)
LOOKBACK_S: int = 180
MAX_LAG_S: float = 5.0
PURGE_BUFFER_S: float = 120.0


def _find_asof_sample(samples: Sequence[Mapping[str, Any]], target_s: float) -> Mapping[str, Any] | None:
    best: Mapping[str, Any] | None = None
    for s in samples:
        obs = float(s.get("observed_seconds", -1.0))
        if obs > target_s:
            break
        if (s.get("feature_coverage") or {}).get("valid_for_ml") is True:
            best = s
    if best is None:
        return None
    if target_s - float(best["observed_seconds"]) > MAX_LAG_S:
        return None
    return best


def run_9_12_15_20_comparison(
    dev_match_ids: Sequence[int],
    *,
    match_dirs: Sequence[Path],
    obj_meta_dir: Path,
) -> dict[str, Any]:
    file_map: dict[int, Path] = {}
    for d in match_dirs:
        if d.exists():
            for p in d.glob("*.json"):
                if p.stem.isdigit():
                    file_map.setdefault(int(p.stem), p)

    eligible_matches: list[dict[str, Any]] = []
    excluded_reasons: dict[str, int] = {"missing_file": 0, "short_or_le_20m": 0, "missing_checkpoint_lag_gt_5s": 0, "missing_objectives": 0}

    for mid in dev_match_ids:
        fpath = file_map.get(int(mid))
        if fpath is None:
            excluded_reasons["missing_file"] += 1
            continue
        mdata = json.loads(fpath.read_text(encoding="utf-8"))
        meta = mdata.get("metadata") or {}
        dur_s = float(meta.get("duration_s") or 0.0)
        team_a_win = meta.get("team_a_win")
        if dur_s <= 1200.0 or team_a_win not in (0, 1):
            excluded_reasons["short_or_le_20m"] += 1
            continue
        obj_path = obj_meta_dir / f"{int(mid)}.json"
        obj_meta = json.loads(obj_path.read_text(encoding="utf-8")) if obj_path.exists() else None
        obj_events = parse_objective_events(obj_meta)
        if obj_events is None:
            excluded_reasons["missing_objectives"] += 1
            continue

        samples = mdata.get("samples") or []
        ckpt_rows: dict[int, dict[str, Any]] = {}
        ok = True
        max_pause_offset = 0.0
        for s in samples:
            eng = s.get("engine_time_seconds")
            obs = s.get("observed_seconds")
            if eng is not None and obs is not None:
                max_pause_offset = max(max_pause_offset, float(eng) - float(obs))

        for cp in CHECKPOINTS_S:
            s_now = _find_asof_sample(samples, float(cp))
            s_prev = _find_asof_sample(samples, float(cp - LOOKBACK_S))
            if s_now is None or s_prev is None:
                ok = False
                break
            f_now = assemble_ldo_sample_features(s_now, obj_events)
            f_prev = assemble_ldo_sample_features(s_prev, obj_events)
            sd_now = f_now.get("souls_difference")
            sd_prev = f_prev.get("souls_difference")
            if sd_now is None or sd_prev is None:
                ok = False
                break
            dt_min = max(1e-6, (float(s_now["observed_seconds"]) - float(s_prev["observed_seconds"])) / 60.0)
            # Perspective of the currently trailing side (tie -> team_a)
            trailing_sign = 1.0 if float(sd_now) <= 0.0 else -1.0
            trailing_side = "team_a" if trailing_sign > 0 else "team_b"
            comeback_win = 1 if (trailing_side == "team_a" and team_a_win == 1) or (trailing_side == "team_b" and team_a_win == 0) else 0
            deficit = abs(float(sd_now))
            trend_per_min = (float(sd_now) - float(sd_prev)) * trailing_sign / dt_min
            # Trailing-side perspective on respawn & base exposure
            own_max_resp = float(f_now.get(f"{trailing_side}_max_respawn_s") or 0.0)
            opp_side = "team_b" if trailing_side == "team_a" else "team_a"
            own_base_exp = float(f_now.get(f"{trailing_side}_base_exposed") or 0.0)
            opp_base_exp = float(f_now.get(f"{opp_side}_base_exposed") or 0.0)
            own_walk_lost = float(f_now.get(f"{trailing_side}_walkers_lost") or 0.0)
            opp_walk_lost = float(f_now.get(f"{opp_side}_walkers_lost") or 0.0)
            ckpt_rows[cp] = {
                "trailing_side": trailing_side,
                "comeback_win": comeback_win,
                "deficit": deficit,
                "trend_per_min": trend_per_min,
                "own_max_respawn_s": own_max_resp,
                "own_base_exposed": own_base_exp,
                "walker_deficit": own_walk_lost - opp_walk_lost,
                "own_resp_x_base_exp": own_max_resp * own_base_exp,
                "base_exp_diff": own_base_exp - opp_base_exp,
            }
        if not ok:
            excluded_reasons["missing_checkpoint_lag_gt_5s"] += 1
            continue

        start_dt = datetime.datetime.fromisoformat(str(meta["start_time_utc"]))
        end_bound_ts = start_dt.timestamp() + dur_s + max_pause_offset + PURGE_BUFFER_S
        eligible_matches.append({
            "match_id": int(mid),
            "start_ts": start_dt.timestamp(),
            "end_bound_ts": end_bound_ts,
            "checkpoints": ckpt_rows,
        })

    eligible_matches.sort(key=lambda r: (r["start_ts"], r["match_id"]))
    n_elig = len(eligible_matches)
    if n_elig < 40:
        return {"eligible_matches": n_elig, "excluded_reasons": excluded_reasons, "error": "insufficient_matched_cohort"}

    init_n = n_elig // 2
    val_pool = eligible_matches[init_n:]
    n_folds = 5
    fold_sizes = [len(val_pool) // n_folds + (1 if i < len(val_pool) % n_folds else 0) for i in range(n_folds)]
    folds: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
    pos = 0
    for fsz in fold_sizes:
        val_slice = val_pool[pos : pos + fsz]
        val_min_start = val_slice[0]["start_ts"]
        train_slice = [m for m in eligible_matches[: init_n + pos] if m["end_bound_ts"] < val_min_start]
        folds.append((train_slice, val_slice))
        pos += fsz

    # Count trailing-side switches between 12m (720) and 20m (1200) on validation pool
    switches_12_to_20 = sum(
        1 for m in val_pool if m["checkpoints"][720]["trailing_side"] != m["checkpoints"][1200]["trailing_side"]
    )

    cp_results: dict[str, Any] = {}
    for cp in CHECKPOINTS_S:
        y_true_all: list[int] = []
        p_dummy_all: list[float] = []
        p_econ_all: list[float] = []
        p_ldo_all: list[float] = []

        for tr, va in folds:
            if len(tr) < 10 or len(va) == 0:
                continue
            y_tr = np.asarray([m["checkpoints"][cp]["comeback_win"] for m in tr], dtype=np.int64)
            y_va = np.asarray([m["checkpoints"][cp]["comeback_win"] for m in va], dtype=np.int64)
            prior = float(np.mean(y_tr))
            p_dummy = np.full(len(y_va), prior, dtype=np.float64)

            X_tr_econ = np.asarray([[m["checkpoints"][cp]["deficit"], m["checkpoints"][cp]["trend_per_min"]] for m in tr], dtype=np.float64)
            X_va_econ = np.asarray([[m["checkpoints"][cp]["deficit"], m["checkpoints"][cp]["trend_per_min"]] for m in va], dtype=np.float64)
            sc1 = StandardScaler().fit(X_tr_econ)
            lr1 = LogisticRegression(C=1.0, max_iter=1000, random_state=336).fit(sc1.transform(X_tr_econ), y_tr)
            p_econ = lr1.predict_proba(sc1.transform(X_va_econ))[:, 1]

            cols_ldo = ["deficit", "trend_per_min", "own_max_respawn_s", "own_base_exposed", "walker_deficit", "own_resp_x_base_exp", "base_exp_diff"]
            X_tr_ldo = np.asarray([[m["checkpoints"][cp][c] for c in cols_ldo] for m in tr], dtype=np.float64)
            X_va_ldo = np.asarray([[m["checkpoints"][cp][c] for c in cols_ldo] for m in va], dtype=np.float64)
            sc2 = StandardScaler().fit(X_tr_ldo)
            lr2 = LogisticRegression(C=1.0, max_iter=1000, random_state=336).fit(sc2.transform(X_tr_ldo), y_tr)
            p_ldo = lr2.predict_proba(sc2.transform(X_va_ldo))[:, 1]

            y_true_all.extend(y_va.tolist())
            p_dummy_all.extend(p_dummy.tolist())
            p_econ_all.extend(p_econ.tolist())
            p_ldo_all.extend(p_ldo.tolist())

        yt = np.asarray(y_true_all, dtype=np.float64)
        pd = np.asarray(p_dummy_all, dtype=np.float64)
        pe = np.asarray(p_econ_all, dtype=np.float64)
        pl = np.asarray(p_ldo_all, dtype=np.float64)
        b_dum = float(np.mean((pd - yt) ** 2))
        b_eco = float(np.mean((pe - yt) ** 2))
        b_ldo = float(np.mean((pl - yt) ** 2))
        cp_results[f"{cp // 60}m"] = {
            "val_matches": int(len(yt)),
            "comebacks": int(np.sum(yt)),
            "comeback_rate": round(float(np.mean(yt)), 4),
            "dummy_brier": round(b_dum, 4),
            "economy_trend_brier": round(b_eco, 4),
            "economy_skill_vs_dummy_pct": round(100.0 * (b_dum - b_eco) / b_dum, 2),
            "economy_auroc": round(float(roc_auc_score(yt, pe)), 4),
            "ldo_brier": round(b_ldo, 4),
            "ldo_skill_vs_dummy_pct": round(100.0 * (b_dum - b_ldo) / b_dum, 2),
            "ldo_auroc": round(float(roc_auc_score(yt, pl)), 4),
        }

    return {
        "eligible_matches_total": n_elig,
        "validation_matches": len(val_pool),
        "excluded_reasons": excluded_reasons,
        "trailing_side_switches_12m_to_20m": switches_12_to_20,
        "coach_intervention_time_loss_note": "20m checkpoint occurs 8 minutes later than 12m, reducing coach intervention window.",
        "checkpoints": cp_results,
    }
