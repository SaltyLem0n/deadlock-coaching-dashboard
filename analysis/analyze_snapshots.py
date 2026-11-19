"""Summarize the timestamped souls and outcomes in the saved Deadlock API pilot."""

import argparse
import json
import runpy
from collections import Counter
from pathlib import Path
from statistics import median


EARLY_TIMES = (180, 360, 540, 720, 900)
EXAMPLE_ID = 119719696
TEAMS = ("Team0", "Team1")


def match_frames(match, pilot):
    histories = [
        (player["team"], pilot["read_player_history"](player, match["duration_s"]))
        for player in match["players"]
    ]
    times = set.intersection(*(
        {
            time for time, frame in history.items()
            if 0 < time < match["duration_s"] and pilot["is_count"](frame["souls"])
        }
        for _, history in histories
    ))
    return {
        time: tuple(
            sum(history[time]["souls"] for team, history in histories if team == side)
            for side in TEAMS
        )
        for time in sorted(times)
    }


def summarize(time, cohort):
    observed = [(frames[time], winner) for frames, winner in cohort if time in frames]
    leaders = [((TEAMS[0] if a > b else TEAMS[1]), winner)
               for (a, b), winner in observed if a != b]
    wins = sum(leader == winner for leader, winner in leaders)
    return {
        "seconds": time,
        "matches": len(observed),
        "leaderWins": wins,
        "ties": len(observed) - len(leaders),
        "medianGap": median(abs(a - b) for (a, b), _ in observed),
    }


def build_report(pilot_dir):
    pilot = runpy.run_path(str(pilot_dir / "clean_pilot.py"))
    _, matches, conflicts, _ = pilot["load_matches"]()
    cohort = []
    exclusions = Counter()
    modes = Counter()
    example = None

    for match_id, (match, _) in matches.items():
        issue = "Conflicting source records" if match_id in conflicts else pilot["check_match"](match)
        if issue:
            exclusions[issue] += 1
            continue
        frames = match_frames(match, pilot)
        if not all(time in frames for time in EARLY_TIMES):
            exclusions["Missing exact common frame from 3:00 to 15:00"] += 1
            continue
        winner = match["winning_team"]
        cohort.append((frames, winner))
        modes[match["match_mode"]] += 1
        if match_id == EXAMPLE_ID:
            example = {
                "matchId": match_id,
                "winner": "A" if winner == TEAMS[0] else "B",
                "frames": [
                    {"seconds": time, "teamA": a, "teamB": b}
                    for time, (a, b) in frames.items()
                ],
            }

    if not cohort or example is None:
        raise ValueError("The verified pilot cohort and the selected replay must be available.")
    times = sorted({time for frames, _ in cohort for time in frames})
    return {
        "sourceMatches": len(matches),
        "earlyCohort": len(cohort),
        "modes": dict(modes),
        "exclusions": dict(exclusions),
        "snapshots": [summarize(time, cohort) for time in times],
        "replay": example,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "dashboard" / "snapshots.js")
    args = parser.parse_args()
    report = build_report(args.pilot_dir.resolve())
    args.output.write_text(
        "const snapshotStudy = " + json.dumps(report, indent=2) + ";\n",
        encoding="utf-8",
    )
    for row in report["snapshots"]:
        total = row["matches"] - row["ties"]
        rate = f"{row['leaderWins'] / total:.1%}" if total else "undefined"
        print(f"{row['seconds'] // 60:02}:00  {row['leaderWins']}/{total}  {rate}")


if __name__ == "__main__":
    main()
