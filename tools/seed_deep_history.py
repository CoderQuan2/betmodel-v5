"""Seed (or top up) BetFi's deep-history store from ESPN.

    python tools/seed_deep_history.py [--out DIR]
        [--leagues nba,nfl,...] [--start 2024-01-01]
        [--end YYYY-MM-DD]

Walks every season day (results_feed.season_days — dead
offseason months are never queried) from --start to --end
for each league, fetches that day's settled results, and
records them through deep_history.record_results. Fetches
run on a 4-wide thread pool with the feed's per-call
throttle; recording happens on the main thread as futures
land, so the store's month files are only ever written from
one place.

Resumable by construction: record_results dedupes by ESPN
event id within the month file, so re-running the same
range records nothing twice — a failed day (logged, counted,
and left behind) is healed by simply running again.

--out is the store ROOT: deep_history appends its own
"deep-history" folder under it (the module's convention),
so the default --out <clone>/data lands the bundled seed at
<clone>/data/deep-history/{YYYY-MM.jsonl, teams.json} —
exactly the layout the app reads.
"""

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import deep_history
import results_feed

DETROIT = ZoneInfo("America/Detroit")
CLONE_ROOT = os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(CLONE_ROOT, "data")
DEFAULT_START = "2024-01-01"
WORKERS = 4
THROTTLE_S = 0.15
PROGRESS_EVERY = 100


def _fetch_job(job):
    """One (league, day) fetch on a pool thread. Returns
    (league, day, results, error) — a failed day carries its
    ResultsFeedError back instead of raising, so one bad day
    never sinks the range."""
    league, day = job
    try:
        results = results_feed.fetch_day(league, day)
        error = None
    except results_feed.ResultsFeedError as exc:
        results, error = [], exc
    if THROTTLE_S:
        time.sleep(THROTTLE_S)
    return league, day, results, error


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Seed BetFi's deep-history store from "
                    "ESPN settled results.")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help="store root (deep-history/ is "
                         "appended under it; default: "
                         "%(default)s)")
    ap.add_argument("--leagues",
                    default=",".join(sorted(
                        results_feed.LEAGUES)),
                    help="comma-separated league keys "
                         "(default: all)")
    ap.add_argument("--start", default=DEFAULT_START,
                    help="first day, YYYY-MM-DD "
                         "(default: %(default)s)")
    ap.add_argument("--end", default=None,
                    help="last day, YYYY-MM-DD (default: "
                         "today, America/Detroit)")
    args = ap.parse_args(argv)

    leagues = [s.strip() for s in args.leagues.split(",")
               if s.strip()]
    unknown = [lg for lg in leagues
               if lg not in results_feed.LEAGUES]
    if unknown:
        ap.error("unknown leagues: {} (want one of {})".format(
            ", ".join(unknown),
            ", ".join(sorted(results_feed.LEAGUES))))
    start = date.fromisoformat(args.start)
    if args.end:
        end = date.fromisoformat(args.end)
    else:
        # "today" is the Detroit day — the feed's day grain.
        end = datetime.now(DETROIT).date()

    jobs = []
    for league in leagues:
        days = list(results_feed.season_days(league, start, end))
        print("{}: {} season days ({} .. {})".format(
            league, len(days), start, end))
        jobs.extend((league, day) for day in days)
    print("total: {} day fetches, {} workers, out={}".format(
        len(jobs), WORKERS, args.out))

    recorded = duplicates = failed = done = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_fetch_job, job) for job in jobs]
        for fut in as_completed(futures):
            league, day, results, error = fut.result()
            done += 1
            if error is not None:
                failed += 1
                print("  FAILED {} {}: {}".format(
                    league, day, error))
                continue
            if results:
                stats = deep_history.record_results(
                    args.out, results)
                recorded += stats["recorded"]
                duplicates += stats["duplicates"]
            if done % PROGRESS_EVERY == 0 or done == len(jobs):
                print("  {}/{} days, {} recorded, {} "
                      "duplicates, {} failed, {:.0f}s".format(
                          done, len(jobs), recorded, duplicates,
                          failed, time.time() - t0))

    cov = deep_history.coverage(args.out)
    print("done in {:.0f}s: {} recorded, {} duplicates, "
          "{} failed days".format(time.time() - t0, recorded,
                                  duplicates, failed))
    print("coverage under {}:".format(
        os.path.join(args.out, deep_history.DEEP_DIRNAME)))
    for league in sorted(cov):
        slot = cov[league]
        print("  {:6s} {:6d} games  {} .. {}".format(
            league, slot["games"], slot["from"], slot["to"]))
    return 1 if failed and not recorded else 0


if __name__ == "__main__":
    sys.exit(main())
