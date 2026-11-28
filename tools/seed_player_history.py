"""Seed (or top up) BetFi's player game-log store from ESPN.

    python tools/seed_player_history.py [--out DIR]
        [--leagues nba,nfl,mlb,nhl] [--start-year 2024]
        [--end-year 2026] [--max-athletes 60]
        [--sample-games 8]

Two phases, mirroring tools/seed_deep_history.py's discipline
(resumable by construction — record_player_logs dedupes by
(athlete_id, event id) within the month file):

  1. DISCOVERY. Athlete ids cannot be enumerated from the
     gamelog endpoint, so they are harvested from box scores:
     for each league and calendar year, `sample_games` settled
     games are spread across that year's team-store records
     (data/deep-history/*.jsonl — the build-60 seed) and each
     game's ESPN summary is fetched for its box-score
     athletes. Athletes are ranked by appearances across the
     sampled games and capped at `max_athletes` per league —
     the cap keeps the bundled seed to the players a slate
     actually props, and the ranking is by sampled
     appearances, never by name.
  2. GAMELOGS. For each discovered athlete, the ESPN gamelog
     is fetched for every season touching [start-year,
     end-year] (player_feed.seasons_for_year) and recorded
     through deep_history.record_player_logs.

--out is the store ROOT (deep_history appends deep-history/,
and the player layer lives under deep-history/players/), so
the default --out <clone>/data lands the bundled seed at
<clone>/data/deep-history/players/{YYYY-MM.jsonl} +
<clone>/data/deep-history/players.json — beside the team
seed, in the layout the app reads.

NCAA leagues are accepted but discovery depends on the team
store carrying their games and on ESPN gamelogs existing
for their athletes; where a gamelog comes back empty the
athlete simply records nothing (honest zero, logged).
"""

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import deep_history
import player_feed

DETROIT = ZoneInfo("America/Detroit")
CLONE_ROOT = os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(CLONE_ROOT, "data")
WORKERS = 4
THROTTLE_S = 0.1


def _sample_events(store_root, league, year, n):
    """Up to `n` settled team-store games for `league` in
    calendar `year`, spread evenly across the year."""
    games = [g for g in deep_history.load_results(store_root, league)
             if (g.get("date") or "").startswith(str(year))]
    if len(games) <= n:
        return games
    step = len(games) / float(n)
    return [games[int(i * step)] for i in range(n)]


def _discover_job(job):
    league, event_id = job
    try:
        athletes = player_feed.fetch_summary_athletes(league, event_id)
        error = None
    except player_feed.PlayerFeedError as exc:
        athletes, error = [], exc
    if THROTTLE_S:
        time.sleep(THROTTLE_S)
    return league, athletes, error


def _gamelog_job(job):
    league, athlete, seasons = job
    try:
        records = player_feed.fetch_player_history(
            league, athlete["athlete_id"], athlete["name"], seasons)
        error = None
    except player_feed.PlayerFeedError as exc:
        records, error = [], exc
    if THROTTLE_S:
        time.sleep(THROTTLE_S)
    return league, athlete, records, error


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Seed BetFi's player game-log store from "
                    "ESPN athlete gamelogs.")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help="store root (deep-history/players/ is "
                         "appended under it; default: %(default)s)")
    ap.add_argument("--leagues", default="nba,nfl,mlb,nhl",
                    help="comma-separated league keys "
                         "(default: %(default)s)")
    ap.add_argument("--start-year", type=int, default=2024)
    ap.add_argument("--end-year", type=int, default=None,
                    help="default: current Detroit year")
    ap.add_argument("--max-athletes", type=int, default=60,
                    help="per-league athlete cap, ranked by "
                         "sampled box-score appearances")
    ap.add_argument("--sample-games", type=int, default=8,
                    help="discovery games per league per year")
    args = ap.parse_args(argv)

    leagues = [s.strip() for s in args.leagues.split(",") if s.strip()]
    unknown = [lg for lg in leagues if lg not in player_feed.LEAGUES]
    if unknown:
        ap.error("unknown leagues: {}".format(", ".join(unknown)))
    end_year = args.end_year or datetime.now(DETROIT).year
    years = list(range(args.start_year, end_year + 1))

    # Phase 1: discovery
    jobs = []
    for league in leagues:
        for year in years:
            for game in _sample_events(args.out, league, year,
                                       args.sample_games):
                jobs.append((league, game["espn_id"]))
    print("discovery: {} summary fetches".format(len(jobs)))
    appearances = {}  # (league, athlete_id) -> [count, athlete]
    failed = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_discover_job, j) for j in jobs]
        for fut in as_completed(futures):
            league, athletes, error = fut.result()
            if error is not None:
                failed += 1
                print("  FAILED summary {}: {}".format(league, error))
                continue
            for ath in athletes:
                key = (league, ath["athlete_id"])
                slot = appearances.setdefault(key, [0, ath])
                slot[0] += 1
    athletes_by_league = {}
    for league in leagues:
        ranked = sorted(
            (slot for (lg, _), slot in appearances.items()
             if lg == league),
            key=lambda s: (-s[0], s[1]["name"] or ""))
        athletes_by_league[league] = [s[1] for s in
                                      ranked[:args.max_athletes]]
        print("{}: {} athletes discovered, keeping {}".format(
            league, len(ranked), len(athletes_by_league[league])))

    # Phase 2: gamelogs
    jobs = []
    for league in leagues:
        seasons = sorted({s for y in years
                          for s in player_feed.seasons_for_year(
                              league, y)})
        for ath in athletes_by_league[league]:
            jobs.append((league, ath, seasons))
    print("gamelogs: {} athlete-season fetches ({} athletes)".format(
        sum(len(j[2]) for j in jobs), len(jobs)))
    recorded = duplicates = failed2 = empty = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_gamelog_job, j) for j in jobs]
        for fut in as_completed(futures):
            league, ath, records, error = fut.result()
            if error is not None:
                failed2 += 1
                print("  FAILED gamelog {} {}: {}".format(
                    league, ath["name"], error))
                continue
            if not records:
                empty += 1
                continue
            stats = deep_history.record_player_logs(
                args.out, records,
                {ath["athlete_id"]: ath.get("team_id")})
            recorded += stats["recorded"]
            duplicates += stats["duplicates"]
    print("done in {:.0f}s: {} recorded, {} duplicates, "
          "{} failed athletes, {} empty logs".format(
              time.time() - t0, recorded, duplicates, failed2, empty))
    cov = deep_history.player_coverage(args.out)
    for league in sorted(cov):
        slot = cov[league]
        print("  {:6s} {:6d} records  {:4d} players  {} .. {}".format(
            league, slot["records"], slot["players"],
            slot["from"], slot["to"]))
    return 1 if (failed or failed2) and not recorded else 0


if __name__ == "__main__":
    sys.exit(main())
