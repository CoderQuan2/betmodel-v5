"""ESPN player-statistics feed for BetFi's deep history (app module).

The player-level companion to results_feed.py. The build-60
scoreboard source carries no player stats; this feed closes
that gap. Facts verified live 2026-11-28 from this machine:

  * Per-athlete game log: https://site.api.espn.com/apis/
    common/v3/sports/{path}/athletes/{athlete_id}/gamelog
    ?season={season} returns, for NBA / NFL / MLB / NHL (and
    the NCAA paths), a payload with:
      - "names": the stat names, in order (e.g. NBA:
        minutes, ..., totalRebounds, assists, ..., points;
        NFL: completions, passingAttempts, passingYards,
        ...; MLB: atBats, runs, hits, ..., homeRuns, RBIs,
        ...; NHL: goals, assists, points, ...),
      - "events": {event_id: {gameDate (ISO, UTC),
        opponent {id, abbreviation}, atVs ("@" or "vs"),
        homeTeamId / awayTeamId, score, gameResult}},
      - "seasonTypes": [{displayName, categories: [{type:
        "event", events: [{eventId, stats: [...]}]}]}] —
        each event's stats list aligns positionally with
        "names".
    An athlete/season with no log returns a payload with
    only "filters" (no "names") — parse_gamelog reads that
    as an empty log, honestly.
  * Box-score discovery: the v2 summary endpoint
    (site.api.espn.com/apis/site/v2/sports/{path}/summary
    ?event={event_id}) carries boxscore.players[].statistics
    [].athletes[] with athlete.id + displayName for every
    player who appeared — the enumeration source the seed
    tool uses to discover athlete ids from games already in
    the team store. Verified live for NBA, NFL, MLB, NHL,
    NCAAB and NCAAF summaries.

  * Season numbering differs by league (ESPN's own):
    NBA / NHL / NCAAB seasons are named by their ENDING
    year (the 2024-25 NBA season is season=2025, so a game
    in Nov 2024 and a game in Apr 2025 are the same season);
    NFL / NCAAF / MLB seasons are the calendar year the
    season starts in. seasons_for_year() encodes exactly
    that, returning the season(s) a calendar year touches.
  * Game dates: gamelog gameDate is UTC; the stored date
    is the America/Detroit calendar day of that instant —
    the same Eastern date stamping discipline the team
    store uses (an evening US game never rolls a day).

Stdlib only, deliberately STANDALONE (same law as
results_feed.py): no import of the engine or the store.
Network/HTTP/parse failures raise PlayerFeedError; callers
decide the policy.
"""

import json
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

API_V3 = "https://site.api.espn.com/apis/common/v3/sports"
API_V2 = "https://site.api.espn.com/apis/site/v2/sports"
USER_AGENT = "BetFi deep-history seed (player_feed.py)"
DETROIT = ZoneInfo("America/Detroit")

LEAGUES = {
    "nba": {"path": "basketball/nba", "season_style": "ending"},
    "nfl": {"path": "football/nfl", "season_style": "starting"},
    "mlb": {"path": "baseball/mlb", "season_style": "starting"},
    "nhl": {"path": "hockey/nhl", "season_style": "ending"},
    "ncaaf": {"path": "football/college-football",
              "season_style": "starting"},
    "ncaab": {"path": "basketball/mens-college-basketball",
              "season_style": "ending"},
}


class PlayerFeedError(Exception):
    """A gamelog / summary could not be fetched or parsed.
    Callers decide the policy; a payload that parses but
    carries no log is NOT an error (it is an empty log)."""


def _cfg(league):
    cfg = LEAGUES.get(league)
    if cfg is None:
        raise PlayerFeedError(
            "unknown league: {!r} (want one of {})".format(
                league, ", ".join(sorted(LEAGUES))))
    return cfg


def seasons_for_year(league, year):
    """The ESPN season number(s) whose games fall in
    calendar `year`. 'ending' leagues straddle two seasons
    in one calendar year (Jan-Jun closes season `year`,
    Oct-Dec opens season `year + 1`); 'starting' leagues
    have exactly one."""
    cfg = _cfg(league)
    if cfg["season_style"] == "ending":
        return [year, year + 1]
    return [year]


def gamelog_url(league, athlete_id, season):
    cfg = _cfg(league)
    return "{}/{}/athletes/{}/gamelog?season={}".format(
        API_V3, cfg["path"], athlete_id, season)


def summary_url(league, event_id):
    cfg = _cfg(league)
    return "{}/{}/summary?event={}".format(
        API_V2, cfg["path"], event_id)


def _eastern_date(iso_stamp):
    """An ISO timestamp -> its America/Detroit calendar
    date ('YYYY-MM-DD'). A bare date passes through."""
    if not iso_stamp:
        return None
    try:
        dt = datetime.fromisoformat(
            str(iso_stamp).replace("Z", "+00:00"))
    except ValueError:
        return str(iso_stamp)[:10]
    if dt.tzinfo is None:
        return dt.date().isoformat()
    return dt.astimezone(DETROIT).date().isoformat()


# ------------------------------------------------------------------
# shaping (pure)
# ------------------------------------------------------------------

def parse_gamelog(league, athlete_id, athlete_name, payload):
    """One athlete's gamelog payload -> player game-log
    records. PURE.

    Record shape (the player store's contract):
        {"date", "league", "espn_event_id", "athlete_id",
         "name", "opp_id", "opp_abbr", "home", "stats"}
    `home` is True/False from the event's atVs marker
    ("vs" = home, "@" = away), None when absent. `stats`
    maps the payload's stat names to the RAW wire strings;
    numeric reading is the store/baseline layer's job, so
    composite strings (e.g. "6-17") survive untouched.
    Events named in seasonTypes but missing from the
    payload's events dict (no date) are skipped, not
    guessed. A payload with no "names" is an empty log.
    """
    _cfg(league)
    names = (payload or {}).get("names") or []
    if not names:
        return []
    events = (payload or {}).get("events") or {}
    out = []
    seen = set()
    for st in (payload or {}).get("seasonTypes") or []:
        for cat in st.get("categories") or []:
            if cat.get("type") != "event":
                continue
            for ev in cat.get("events") or []:
                eid = str(ev.get("eventId") or "")
                if not eid or eid in seen:
                    continue
                meta = events.get(eid) or {}
                day = _eastern_date(meta.get("gameDate"))
                if day is None:
                    continue
                seen.add(eid)
                raw = ev.get("stats") or []
                stats = {}
                for i, name in enumerate(names):
                    if i < len(raw):
                        stats[name] = raw[i]
                opp = meta.get("opponent") or {}
                at_vs = meta.get("atVs")
                out.append({
                    "date": day,
                    "league": league,
                    "espn_event_id": eid,
                    "athlete_id": str(athlete_id),
                    "name": athlete_name,
                    "opp_id": opp.get("id"),
                    "opp_abbr": opp.get("abbreviation"),
                    "home": True if at_vs == "vs"
                            else (False if at_vs == "@" else None),
                    "stats": stats,
                })
    out.sort(key=lambda r: (r["date"], r["espn_event_id"]))
    return out


def parse_summary_athletes(league, payload):
    """One summary payload -> the athletes who appeared in
    its box score: [{"athlete_id", "name", "team_id"}],
    deduped by athlete id. PURE. This is the seed tool's
    discovery surface (athlete ids cannot be enumerated
    from the gamelog endpoint itself)."""
    _cfg(league)
    box = (payload or {}).get("boxscore") or {}
    out = []
    seen = set()
    for group in box.get("players") or []:
        team_id = str((group.get("team") or {}).get("id") or "")
        for stat_group in group.get("statistics") or []:
            for entry in stat_group.get("athletes") or []:
                ath = entry.get("athlete") or {}
                aid = ath.get("id")
                if aid is None or str(aid) in seen:
                    continue
                seen.add(str(aid))
                out.append({"athlete_id": str(aid),
                            "name": ath.get("displayName"),
                            "team_id": team_id or None})
    return out


# ------------------------------------------------------------------
# fetching (I/O)
# ------------------------------------------------------------------

def _fetch_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise PlayerFeedError("fetch failed {}: {}".format(url, exc))
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PlayerFeedError(
            "unparseable payload {}: {}".format(url, exc))


def fetch_gamelog(league, athlete_id, athlete_name, season):
    """Fetch + shape one athlete's game log for one ESPN
    season. Returns a list of records (possibly empty — the
    athlete has no log that season). Raises PlayerFeedError
    on any network/HTTP/parse failure."""
    payload = _fetch_json(gamelog_url(league, athlete_id, season))
    return parse_gamelog(league, athlete_id, athlete_name, payload)


def fetch_summary_athletes(league, event_id):
    """Fetch + shape one game's box-score athletes (the
    discovery call). Raises PlayerFeedError on failure."""
    payload = _fetch_json(summary_url(league, event_id))
    return parse_summary_athletes(league, payload)


def fetch_player_history(league, athlete_id, athlete_name,
                         seasons):
    """One athlete's records across several ESPN seasons,
    concatenated and date-sorted. A single failed season is
    SKIPPED, not fatal: ESPN 404s a season the athlete has
    no log for (a pre-debut year, or the newest 'ending'
    season before its log publishes), and that must not
    sink the seasons that do exist — verified live
    2026-11-28 (five NHL athletes each lost a whole history
    to one 404 season under the old all-or-nothing rule).
    PlayerFeedError is raised only when EVERY season
    failed, so a genuinely unreachable athlete still names
    itself."""
    out = []
    failures = 0
    for season in seasons:
        try:
            out.extend(fetch_gamelog(league, athlete_id,
                                     athlete_name, season))
        except PlayerFeedError:
            failures += 1
    if seasons and failures == len(seasons):
        raise PlayerFeedError(
            "all {} seasons failed for {} {}".format(
                len(seasons), league, athlete_name))
    out.sort(key=lambda r: (r["date"], r["espn_event_id"]))
    return out
