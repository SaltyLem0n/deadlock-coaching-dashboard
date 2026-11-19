"""Build matched ICT 336 checkpoint data from the public Deadlock metadata API."""

import argparse
import csv
import gzip
import hashlib
import json
import time
from collections import Counter
from datetime import UTC, date, datetime, time as clock_time, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API = "https://api.deadlock-api.com/v1/matches/metadata"
BANGKOK = timezone(timedelta(hours=7))
TEAMS = ("Team0", "Team1")
FRAME_TIMES = (360, 540, 720, 900)
MATCHES_PER_WINDOW = 10
CANDIDATES_PER_WINDOW = 15
MAX_BYTES = 25_000_000
PROJECT_DIR = Path(__file__).resolve().parents[1]


def nonnegative_integer(value):
    return type(value) is int and value >= 0


def utc_start(match):
    value = datetime.fromisoformat(match["start_time"])
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def request_records(url, limit):
    request = Request(url, headers={
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "User-Agent": "ICT336-Deadlock-Pilot/1.0",
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                if response.headers.get("Content-Encoding") == "gzip":
                    with gzip.GzipFile(fileobj=response) as decoded:
                        payload = decoded.read(MAX_BYTES + 1)
                else:
                    payload = response.read(MAX_BYTES + 1)
            if len(payload) > MAX_BYTES:
                raise ValueError("API response exceeded the pilot byte limit.")
            records = json.loads(payload)
            if not isinstance(records, list) or len(records) > limit:
                raise ValueError("Expected a list within the requested batch size.")
            return records, hashlib.sha256(payload).hexdigest()
        except HTTPError as error:
            if attempt == 2 or error.code not in (429, 500, 502, 503, 504):
                raise
            retry_after = error.headers.get("Retry-After", "")
            delay = int(retry_after) if retry_after.isdigit() else 3 * (attempt + 1)
            print(f"API returned {error.code}; retrying in {delay} seconds.", flush=True)
            time.sleep(delay)
        except (URLError, TimeoutError, EOFError, HTTPException) as error:
            if attempt == 2:
                raise
            delay = 3 * (attempt + 1)
            print(f"{type(error).__name__} while reading API response; retrying in {delay} seconds.", flush=True)
            time.sleep(delay)


def sanitize(match):
    """Preserve only the source values needed for this audit and export."""
    players = match.get("players") or []
    accounts = [player.get("account_id") for player in players]
    distinct_accounts = (
        len(accounts) == 12
        and all(nonnegative_integer(account) and account > 0 for account in accounts)
        and len(set(accounts)) == 12
    )
    return {
        "match_id": match["match_id"],
        "start_time_utc": utc_start(match).isoformat(),
        "duration_s": match.get("duration_s"),
        "game_mode": match.get("game_mode"),
        "match_mode": match.get("match_mode"),
        "match_outcome": match.get("match_outcome"),
        "winning_team": match.get("winning_team"),
        "average_badge": match.get("average_badge"),
        "distinct_accounts": distinct_accounts,
        "players": [
            {
                "team": player.get("team"),
                "slot": player.get("player_slot"),
                "stats": [
                    {"seconds": frame["time_stamp_s"], "souls": frame.get("net_worth")}
                    for frame in (player.get("stats") or [])
                    if frame.get("time_stamp_s") in FRAME_TIMES
                ],
            }
            for player in players
        ],
    }


def source_window(start, end, limit, folder, offline):
    params = {
        "include_info": "true",
        "include_more_info": "true",
        "include_player_info": "true",
        "include_player_stats": "true",
        "game_mode": "normal",
        "match_mode": "ranked",
        "order_by": "start_time",
        "order_direction": "desc",
        "limit": limit,
        "min_unix_timestamp": int(start.timestamp()),
        "max_unix_timestamp": int(end.timestamp()) - 1,
    }
    url = f"{API}?{urlencode(params)}"
    cache = folder / f"{start:%Y-%m-%d-%H}.json"
    if cache.exists():
        capture = json.loads(cache.read_text(encoding="utf-8"))
        if capture["url"] != url:
            raise ValueError(f"Saved request does not match window {cache.name}.")
        return capture
    if offline:
        raise FileNotFoundError(cache)

    records, raw_hash = request_records(url, limit)
    capture = {
        "url": url,
        "start_bangkok": start.isoformat(),
        "end_bangkok_exclusive": end.isoformat(),
        "retrieved_at_utc": datetime.now(UTC).isoformat(),
        "raw_response_sha256": raw_hash,
        "matches": [sanitize(match) for match in records],
    }
    temp = cache.with_suffix(".tmp")
    temp.write_text(json.dumps(capture, separators=(",", ":")) + "\n", encoding="utf-8")
    temp.replace(cache)
    return capture


def check_match(match):
    if (match["game_mode"], match["match_mode"]) != ("Normal", "Ranked"):
        return "not_standard_ranked", None
    if match["match_outcome"] != "TeamWin" or match["winning_team"] not in TEAMS:
        return "invalid_winner", None
    if not nonnegative_integer(match["duration_s"]) or match["duration_s"] <= FRAME_TIMES[-1]:
        return "ended_at_or_before_15m", None
    players = match["players"]
    if Counter(player["team"] for player in players) != dict.fromkeys(TEAMS, 6):
        return "invalid_roster", None
    slots = {(player["team"], player["slot"]) for player in players}
    if len(slots) != 12 or not all(nonnegative_integer(slot) for _, slot in slots) or not match["distinct_accounts"]:
        return "invalid_roster", None

    totals = {seconds: dict.fromkeys(TEAMS, 0) for seconds in FRAME_TIMES}
    for player in players:
        frames = {}
        for frame in player["stats"]:
            seconds, souls = frame["seconds"], frame["souls"]
            if not nonnegative_integer(souls) or (seconds in frames and frames[seconds] != souls):
                return "invalid_snapshot_value", None
            frames[seconds] = souls
        if frames.keys() != set(FRAME_TIMES):
            return "missing_exact_snapshot", None
        for seconds, souls in frames.items():
            totals[seconds][player["team"]] += souls

    if any(totals[seconds][TEAMS[0]] == totals[seconds][TEAMS[1]] for seconds in FRAME_TIMES[1:]):
        return "tied_at_prediction_checkpoint", None
    return None, totals


def checkpoint_rows(match, totals):
    for seconds in FRAME_TIMES[1:]:
        previous = seconds - 180
        trailing, leading = sorted(TEAMS, key=totals[seconds].get)
        deficit = totals[seconds][leading] - totals[seconds][trailing]
        previous_deficit = totals[previous][leading] - totals[previous][trailing]
        badge = match["average_badge"]
        yield {
            "match_id": match["match_id"],
            "start_time_utc": match["start_time_utc"],
            "average_badge": badge if nonnegative_integer(badge) and badge > 0 else None,
            "checkpoint_seconds": seconds,
            "previous_seconds": previous,
            "trailing_team": trailing,
            "trailing_team_souls": totals[seconds][trailing],
            "leading_team_souls": totals[seconds][leading],
            "soul_deficit": deficit,
            "previous_deficit_same_team": previous_deficit,
            "deficit_change_3min": deficit - previous_deficit,
            "trailing_team_won": int(trailing == match["winning_team"]),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end-date", type=date.fromisoformat, default=date(2026, 11, 11))
    parser.add_argument("--days", type=int, default=5)
    parser.add_argument("--matches-per-window", type=int, default=MATCHES_PER_WINDOW)
    parser.add_argument("--candidates-per-window", type=int, default=CANDIDATES_PER_WINDOW)
    parser.add_argument("--window-hours", type=int, choices=(6, 12), default=12)
    parser.add_argument("--output-dir", type=Path, default=PROJECT_DIR / "data" / "ranked-pilot-100")
    parser.add_argument("--offline", action="store_true", help="Rebuild from the saved, reduced source captures.")
    parser.add_argument("--exclude-captures", type=Path, help="Exclude all matches seen in a previous capture directory.")
    parser.add_argument("--reserve", action="store_true", help="Save test labels for later evaluation without reporting class counts.")
    args = parser.parse_args()
    if args.days <= 0 or not 0 < args.matches_per_window <= args.candidates_per_window:
        parser.error("Choose a positive date count and a candidate limit that covers the per-window target.")
    source_dir = args.output_dir / "source"
    source_dir.mkdir(parents=True, exist_ok=True)

    excluded_ids = set()
    if args.exclude_captures is not None:
        paths = sorted(args.exclude_captures.glob("*.json"))
        if not paths:
            raise ValueError(f"No prior source captures found in {args.exclude_captures}.")
        for path in paths:
            previous_capture = json.loads(path.read_text(encoding="utf-8"))
            excluded_ids.update(match["match_id"] for match in previous_capture["matches"])

    seen = set()
    rows, windows = [], []
    for days_before in range(args.days - 1, -1, -1):
        day = args.end_date - timedelta(days=days_before)
        for hour in (0, 12):
            start = datetime.combine(day, clock_time(hour), BANGKOK)
            end = start + timedelta(hours=args.window_hours)
            capture = source_window(start, end, args.candidates_per_window, source_dir, args.offline)
            records = sorted(capture["matches"], key=lambda match: (match["start_time_utc"], match["match_id"]), reverse=True)
            exclusions = Counter()
            eligible = []
            for match in records:
                match_id = match["match_id"]
                started = datetime.fromisoformat(match["start_time_utc"])
                if not start <= started < end:
                    exclusions["outside_requested_window"] += 1
                elif match_id in excluded_ids:
                    exclusions["seen_in_previous_pilot"] += 1
                elif match_id in seen:
                    exclusions["duplicate"] += 1
                else:
                    seen.add(match_id)
                    issue, totals = check_match(match)
                    if issue:
                        exclusions[issue] += 1
                    else:
                        eligible.append((match, totals))
            selected = eligible[:args.matches_per_window]
            for match, totals in selected:
                rows.extend(checkpoint_rows(match, totals))
            windows.append({
                "start_bangkok": start.isoformat(),
                "candidates": len(records),
                "eligible": len(eligible),
                "selected": len(selected),
                "eligible_reserves": len(eligible) - len(selected),
                "exclusions": dict(exclusions),
            })
            print(f"{day} {hour:02}:00 ICT  {len(selected)} selected / {len(eligible)} eligible / {len(records)} returned", flush=True)

    target = args.days * 2 * args.matches_per_window
    if len(rows) != target * len(FRAME_TIMES[1:]):
        raise ValueError(f"Matched coverage is short of the {target}-match target: {len(rows)} checkpoint rows.")
    rows.sort(key=lambda row: (row["start_time_utc"], row["match_id"], row["checkpoint_seconds"]))
    output = args.output_dir / "checkpoint-data.csv"
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    summaries = {}
    for seconds in FRAME_TIMES[1:]:
        sample = [row for row in rows if row["checkpoint_seconds"] == seconds]
        summary = {"matches": len(sample)}
        if not args.reserve:
            wins = sum(row["trailing_team_won"] for row in sample)
            summary.update(comebacks=wins, losses=len(sample) - wins)
        summaries[seconds] = summary
    coverage = {
        "source": API,
        "timezone": "Asia/Bangkok",
        "selected_matches": len({row["match_id"] for row in rows}),
        "selected_matches_with_rank_badge": len({row["match_id"] for row in rows if row["average_badge"] is not None}),
        "rows": len(rows),
        "source_frames_seconds": list(FRAME_TIMES),
        "by_checkpoint_seconds": summaries,
        "windows": windows,
        "csv_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }
    (args.output_dir / "coverage.json").write_text(json.dumps(coverage, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summaries), flush=True)


if __name__ == "__main__":
    main()
