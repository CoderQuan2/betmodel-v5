"""ESPN settled-results feed for BetFi's deep history (app module).

The source of settled game results the deep-history store
(deep_history.py) is built from: ESPN's public scoreboard
API, one day at a time. Facts verified live 2026-11-27:

  * Endpoint: https://site.api.espn.com/apis/site/v2/sports/
    {path}/scoreboard?dates=YYYYMMDD&limit=200, plus the
    league's own params. Per-day dates= queries ONLY — date
    ranges return HTTP 400. limit=200 on every call
    (limit=1000 is buggy for NCAAF).
  * NCAAB needs groups=50 and NCAAF groups=80 — without the
    groups param only ~10% of a day's games return.
  * Finals are filtered on events[].status.type.completed
    (a bool) — never on status strings.
  * Scores arrive as STRINGS and are int()-ed here.
  * The game date is the QUERY date (the US/Eastern day the
    caller asked for): events[].date is UTC and evening
    games roll a day forward, so results are stamped with
    the query date, never the event's own stamp.
  * Team identity: team.id is the stable join key;
    team.abbreviation / displayName / shortDisplayName /
    location ride along for the alias table. Competitors
    carry homeAway and winner.

Stdlib only, and deliberately STANDALONE: no import of the
app engine (betmodel5) or of the store — this module only
fetches and shapes. Network/HTTP/parse failures raise
ResultsFeedError; callers decide the policy (the seed tool
logs a failed day and moves on; a re-run heals it, because
the store dedupes).
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

API_ROOT = "https://site.api.espn.com/apis/site/v2/sports"
USER_AGENT = "BetFi deep-history seed (results_feed.py)"

LEAGUES = {
    "nba": {"path": "basketball/nba", "params": {}},
    "nfl": {"path": "football/nfl", "params": {}},
    "mlb": {"path": "baseball/mlb", "params": {}},
    "nhl": {"path": "hockey/nhl", "params": {}},
    "ncaaf": {"path": "football/college-football",
              "params": {"groups": "80"}},
    "ncaab": {"path": "basketball/mens-college-basketball",
              "params": {"groups": "50"}},
}

# Dead offseason months per league (never queried): the
# season windows cover 2024-01-01..today while skipping the
# months a league plays no games that count.
DEAD_MONTHS = {
    "nba": (7, 8, 9),
    "nfl": (3, 4, 5, 6, 7),
    "mlb": (12, 1),
    "nhl": (7, 8, 9),
    "ncaaf": (2, 3, 4, 5, 6, 7),
    "ncaab": (5, 6, 7, 8, 9),
}


class ResultsFeedError(Exception):
    """A day's scoreboard could not be fetched or parsed.
    Callers decide the policy; this module never swallows a
    failed day into an empty result (an empty list means the
    day genuinely had no finals)."""


# ------------------------------------------------------------------
# primitives
# ------------------------------------------------------------------

def _as_date(day):
    """date in, date out; an ISO 'YYYY-MM-DD' string is also
    accepted so callers can pass stamps around loosely."""
    if isinstance(day, str):
        return date.fromisoformat(day)
    return day


def scoreboard_url(league, day):
    """The one URL shape this feed uses: per-day dates=,
    limit=200, plus the league's params. Raises
    ResultsFeedError for an unknown league."""
    cfg = LEAGUES.get(league)
    if cfg is None:
        raise ResultsFeedError(
            "unknown league: {!r} (want one of {})".format(
                league, ", ".join(sorted(LEAGUES))))
    day = _as_date(day)
    params = {"dates": day.strftime("%Y%m%d"), "limit": "200"}
    params.update(cfg["params"])
    return "{}/{}/scoreboard?{}".format(
        API_ROOT, cfg["path"], urllib.parse.urlencode(params))


def season_days(league, start, end):
    """Yield the dates in [start, end] worth querying for
    `league`: every day except the league's dead offseason
    months (see DEAD_MONTHS)."""
    if league not in LEAGUES:
        raise ResultsFeedError(
            "unknown league: {!r} (want one of {})".format(
                league, ", ".join(sorted(LEAGUES))))
    dead = set(DEAD_MONTHS.get(league, ()))
    day = _as_date(start)
    end = _as_date(end)
    while day <= end:
        if day.month not in dead:
            yield day
        day += timedelta(days=1)


# ------------------------------------------------------------------
# shaping (pure)
# ------------------------------------------------------------------

def _shape_team(competitor):
    """One competitor's team block -> the result's team
    shape. `name` is ESPN's displayName (location + mascot);
    `location` rides along beyond the result contract
    because the store's alias table (teams.json) is built
    from these dicts and resolve_team leans on it."""
    team = (competitor or {}).get("team") or {}
    return {"espn_id": team.get("id"),
            "abbr": team.get("abbreviation"),
            "name": team.get("displayName"),
            "short": team.get("shortDisplayName"),
            "location": team.get("location")}


def parse_scoreboard(league, day, payload):
    """One day's scoreboard payload -> settled result dicts.
    PURE: payload in, results out.

    Only completed events (status.type.completed is true)
    become results; the result's "date" is the QUERY date —
    events[].date is UTC and evening games roll forward a
    day, so it is never read here. Scores are strings on the
    wire and are int()-ed; an event whose scores do not parse
    or that lacks a home/away pair is skipped, not guessed.
    A tie (neither competitor flagged winner) carries
    winner None.
    """
    day = _as_date(day)
    stamp = day.isoformat()
    out = []
    for event in (payload or {}).get("events") or []:
        status = ((event.get("status") or {}).get("type") or {})
        if not status.get("completed"):
            continue
        competitions = event.get("competitions") or []
        if not competitions:
            continue
        competitors = competitions[0].get("competitors") or []
        home_c = next((c for c in competitors
                       if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors
                       if c.get("homeAway") == "away"), None)
        if home_c is None or away_c is None:
            continue
        try:
            home_score = int(home_c.get("score"))
            away_score = int(away_c.get("score"))
        except (TypeError, ValueError):
            continue
        if home_c.get("winner"):
            winner = "home"
        elif away_c.get("winner"):
            winner = "away"
        else:
            winner = None
        out.append({
            "league": league,
            "espn_id": event.get("id"),
            "date": stamp,
            "home": _shape_team(home_c),
            "away": _shape_team(away_c),
            "home_score": home_score,
            "away_score": away_score,
            "winner": winner,
        })
    return out


# ------------------------------------------------------------------
# BUILD 61 (additive): live (in-progress) state. The completed
# parser above is untouched; this section parses events whose
# status.type.state is "in" into live-state dicts carrying the
# score, period and clock, plus units_remaining expressed in
# the sport's own clock (minutes of regulation for NBA / NFL /
# NHL, innings for MLB) — the unit pricing_insights
# .live_win_probability consumes.
# ------------------------------------------------------------------

#: Regulation shape per league for the live clock: periods
#: and minutes per period (MLB is innings-shaped instead).
LIVE_SHAPE = {
    "nba": {"periods": 4, "period_minutes": 12.0,
            "ot_minutes": 5.0},
    "nfl": {"periods": 4, "period_minutes": 15.0,
            "ot_minutes": 10.0},
    "nhl": {"periods": 3, "period_minutes": 20.0,
            "ot_minutes": 5.0},
    "mlb": {"periods": 9, "period_minutes": None,
            "ot_minutes": None},
    "ncaaf": {"periods": 4, "period_minutes": 15.0,
              "ot_minutes": 15.0},
    "ncaab": {"periods": 2, "period_minutes": 20.0,
              "ot_minutes": 5.0},
}


def _clock_minutes(status):
    """Minutes remaining in the current period from an ESPN
    status block: status.clock is seconds remaining in the
    period on the wire; displayClock ("M:SS") is the fallback.
    None when neither reads."""
    clock = status.get("clock")
    if isinstance(clock, (int, float)):
        return float(clock) / 60.0
    disp = status.get("displayClock")
    if isinstance(disp, str) and ":" in disp:
        try:
            mm, ss = disp.split(":", 1)
            return int(mm) + float(ss) / 60.0
        except ValueError:
            return None
    return None


def _units_remaining(league, period, status):
    """Time left in the sport's own units (see LIVE_SHAPE).
    Clock sports: full periods after this one plus the clock
    left in this one; overtime collapses to the OT clock.
    MLB: innings — the rest of the current inning counts as
    half an inning on average; past the ninth a tied game
    carries one inning of runway. None when the period does
    not read (the caller then shows no live number)."""
    shape = LIVE_SHAPE.get(league)
    if shape is None or not isinstance(period, int) or period < 1:
        return None
    if league == "mlb":
        if period < 9:
            return float(9 - period) + 0.5
        if period == 9:
            return 0.5
        return 1.0
    clock = _clock_minutes(status)
    if clock is None:
        return None
    if period <= shape["periods"]:
        return (float((shape["periods"] - period)
                      * shape["period_minutes"])
                + min(clock, shape["period_minutes"]))
    return min(clock, shape["ot_minutes"])


def parse_live_scoreboard(league, day, payload):
    """One day's scoreboard payload -> in-progress game dicts.
    PURE. Only events with status.type.state == "in" are
    shaped (finals stay parse_scoreboard's job, pre-games are
    neither). Each dict: {"league", "espn_id", "date" (the
    QUERY date, same convention as the settled parser),
    "home"/"away" (_shape_team blocks), "home_score",
    "away_score", "period", "clock" (the raw displayClock),
    "units_remaining"}. An event whose scores or period do
    not parse is skipped, not guessed."""
    day = _as_date(day)
    stamp = day.isoformat()
    out = []
    for event in (payload or {}).get("events") or []:
        status = (event.get("status") or {})
        stype = status.get("type") or {}
        if stype.get("state") != "in":
            continue
        competitions = event.get("competitions") or []
        if not competitions:
            continue
        competitors = competitions[0].get("competitors") or []
        home_c = next((c for c in competitors
                       if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors
                       if c.get("homeAway") == "away"), None)
        if home_c is None or away_c is None:
            continue
        try:
            home_score = int(home_c.get("score"))
            away_score = int(away_c.get("score"))
            period = int(status.get("period"))
        except (TypeError, ValueError):
            continue
        out.append({
            "league": league,
            "espn_id": event.get("id"),
            "date": stamp,
            "home": _shape_team(home_c),
            "away": _shape_team(away_c),
            "home_score": home_score,
            "away_score": away_score,
            "period": period,
            "clock": status.get("displayClock"),
            "units_remaining": _units_remaining(
                league, period, status),
        })
    return out


def fetch_live_day(league, day, timeout=20):
    """Fetch and shape one day's IN-PROGRESS games for
    `league` (same endpoint as fetch_day). Raises
    ResultsFeedError on any failure, exactly as fetch_day."""
    url = scoreboard_url(league, day)
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ResultsFeedError(
            "live fetch failed for {} {}: {}".format(
                league, day, exc))
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ResultsFeedError(
            "unparseable live scoreboard for {} {}: {}".format(
                league, day, exc))
    return parse_live_scoreboard(league, day, payload)


# ------------------------------------------------------------------
# fetching (I/O)
# ------------------------------------------------------------------

def fetch_day(league, day, timeout=20):
    """Fetch and shape one day's settled results for
    `league`. Returns a list of result dicts (possibly empty
    — a day with no finals). Raises ResultsFeedError on any
    network, HTTP, or parse failure."""
    url = scoreboard_url(league, day)
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ResultsFeedError(
            "fetch failed for {} {}: {}".format(league, day, exc))
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ResultsFeedError(
            "unparseable scoreboard for {} {}: {}".format(
                league, day, exc))
    return parse_scoreboard(league, day, payload)


def fetch_range(league, start, end, sleep_s=0.15):
    """All settled results for `league` over [start, end],
    querying season days only (see season_days) and sleeping
    sleep_s between calls — the feed is a guest on ESPN's
    API and behaves like one. A failed day raises
    ResultsFeedError (the caller's policy decides whether
    the range survives it)."""
    out = []
    first = True
    for day in season_days(league, start, end):
        if not first and sleep_s:
            time.sleep(sleep_s)
        first = False
        out.extend(fetch_day(league, day))
    return out
