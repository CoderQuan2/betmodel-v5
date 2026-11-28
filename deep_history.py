"""Deep-history store for BetFi "Scare Bets" (app module).

The settled-results archive the engine's deep-history lean
reads: every final score the ESPN results feed
(results_feed.py) has landed, kept per game, forever. Where
history_store.py remembers what the app SAW (pulls), this
store remembers what HAPPENED (outcomes) — back to 2024 —
so a team's recent form, its venue splits, and its meetings
with tonight's opponent can be computed from settled games
strictly before the game being priced.

Design law mirrors history_store.py / verdict_ledger.py:
stdlib only, deliberately STANDALONE (no import of the app
engine), pure shaping separated from I/O, monthly JSONL with
one compact JSON object per line, malformed lines skipped
on read, and dedupe probes that read only the relevant
month file. A recorded game is never rewritten: the first
record of an ESPN event id wins, re-recording counts a
duplicate and changes nothing (a final score is a fact).

Store layout under `store_dir` (the caller passes a ROOT;
this module appends DEEP_DIRNAME itself, the same
convention history_store uses with "pull-history"):
    deep-history/YYYY-MM.jsonl   one record per game, the
                                 file named by the game's
                                 own date month
    deep-history/teams.json      the alias table:
                                 espn_id -> {"league",
                                 "abbr", "name", "short",
                                 "location"} ("name" is
                                 ESPN's displayName)

Game record:
    {"date", "league", "espn_id", "home_id", "away_id",
     "home_abbr", "away_abbr", "home_name", "away_name",
     "home_score", "away_score", "winner"}
winner is "home" / "away" / None (a tie). Team ids are ESPN
team ids — the stable join key across seasons.
"""

import json
import os
from datetime import date
from zoneinfo import ZoneInfo

DETROIT = ZoneInfo("America/Detroit")
DEEP_DIRNAME = "deep-history"
TEAMS_FILENAME = "teams.json"


# ------------------------------------------------------------------
# primitives
# ------------------------------------------------------------------

def _as_day(day):
    """A 'YYYY-MM-DD' string for a date / datetime / stamp.
    Form and head-to-head windows compare ISO date strings
    lexicographically, which is chronological for this
    format — before_date may ride as either type."""
    if isinstance(day, str):
        return day[:10]
    return day.isoformat()[:10]


def _norm(name):
    """Name normalization for team resolution: case-folded,
    periods dropped (St. -> st), whitespace collapsed."""
    if not name:
        return ""
    return " ".join(str(name).lower().replace(".", "").split())


# ------------------------------------------------------------------
# store I/O
# ------------------------------------------------------------------

def _deep_dir(store_dir):
    return os.path.join(store_dir, DEEP_DIRNAME)


def _month_name(day):
    return _as_day(day)[:7]


def _month_files(store_dir):
    d = _deep_dir(store_dir)
    if not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, f)
                  for f in os.listdir(d)
                  if f.endswith(".jsonl"))


def _read_month(path):
    """One month file's records. Malformed lines are skipped
    (a torn final write must not poison the archive), as are
    lines that are not game records."""
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("espn_id") \
                        and rec.get("date"):
                    out.append(rec)
    except OSError:
        pass
    return out


def _load_aliases(store_dir):
    """The teams.json alias table: {espn_id: entry}. A
    missing or malformed table reads as empty — resolution
    then honestly resolves nothing."""
    path = os.path.join(_deep_dir(store_dir), TEAMS_FILENAME)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_aliases(store_dir, aliases):
    d = _deep_dir(store_dir)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, TEAMS_FILENAME)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(aliases, fh, separators=(",", ":"),
                  sort_keys=True)
        fh.write("\n")


def _record_from_result(result):
    """One results_feed result dict -> one stored game
    record. PURE. Fields are picked explicitly so feed-side
    extras (e.g. team location) never leak into the record;
    location lives only in the alias table."""
    home = result.get("home") or {}
    away = result.get("away") or {}
    return {
        "date": result.get("date"),
        "league": result.get("league"),
        "espn_id": result.get("espn_id"),
        "home_id": home.get("espn_id"),
        "away_id": away.get("espn_id"),
        "home_abbr": home.get("abbr"),
        "away_abbr": away.get("abbr"),
        "home_name": home.get("name"),
        "away_name": away.get("name"),
        "home_score": result.get("home_score"),
        "away_score": result.get("away_score"),
        "winner": result.get("winner"),
    }


def _alias_from_team(league, team):
    return {"league": league,
            "abbr": team.get("abbr"),
            "name": team.get("name"),
            "short": team.get("short"),
            "location": team.get("location")}


def record_results(store_dir, results):
    """Append new settled results to the store. Dedupe is by
    espn_id WITHIN the target month file (the game's own
    date month — the only file read per month touched, the
    cheap probe the sibling stores use). A game already on
    file counts as a duplicate and is never rewritten.
    teams.json gains/refreshes an alias entry for every team
    in a RECORDED game. Returns {"recorded": n,
    "duplicates": n}."""
    by_month = {}
    for result in results or []:
        if not result or not result.get("espn_id") \
                or not result.get("date"):
            continue
        by_month.setdefault(_month_name(result["date"]),
                            []).append(result)
    recorded = duplicates = 0
    aliases = None  # loaded lazily, only if a game records
    for month, month_results in sorted(by_month.items()):
        path = os.path.join(_deep_dir(store_dir),
                            month + ".jsonl")
        seen = {str(rec.get("espn_id"))
                for rec in _read_month(path)}
        rows = []
        for result in month_results:
            key = str(result["espn_id"])
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            rows.append(_record_from_result(result))
            if aliases is None:
                aliases = _load_aliases(store_dir)
            for side in ("home", "away"):
                team = result.get(side) or {}
                if team.get("espn_id") is not None:
                    aliases[str(team["espn_id"])] = \
                        _alias_from_team(result.get("league"),
                                         team)
            recorded += 1
        if rows:
            os.makedirs(_deep_dir(store_dir), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                for rec in rows:
                    fh.write(json.dumps(rec,
                                        separators=(",", ":")))
                    fh.write("\n")
    if aliases is not None:
        _save_aliases(store_dir, aliases)
    return {"recorded": recorded, "duplicates": duplicates}


def load_results(store_dir, league=None):
    """Every game record on file (one league, or all),
    sorted by date. Malformed lines are skipped on read."""
    out = []
    for path in _month_files(store_dir):
        for rec in _read_month(path):
            if league is not None and rec.get("league") != league:
                continue
            out.append(rec)
    out.sort(key=lambda r: (r.get("date") or "",
                            str(r.get("espn_id"))))
    return out


def coverage(store_dir):
    """What the archive holds: {league: {"games", "from",
    "to"}} per league plus a "total" entry of the same
    shape. Dates are the games' own dates."""
    out = {}
    total = {"games": 0, "from": None, "to": None}
    for rec in load_results(store_dir):
        slot = out.setdefault(
            rec.get("league"),
            {"games": 0, "from": None, "to": None})
        for agg in (slot, total):
            agg["games"] += 1
            day = rec.get("date")
            if day and (agg["from"] is None or day < agg["from"]):
                agg["from"] = day
            if day and (agg["to"] is None or day > agg["to"]):
                agg["to"] = day
    out["total"] = total
    return out


# ------------------------------------------------------------------
# index + team resolution (pure over loaded data)
# ------------------------------------------------------------------

def build_index(results):
    """{league: {team_id: [records involving that team,
    date-sorted]}} — the lookup form() and head_to_head()
    read. PURE."""
    index = {}
    for rec in results or []:
        league = index.setdefault(rec.get("league"), {})
        for team_id in (rec.get("home_id"), rec.get("away_id")):
            if team_id is None:
                continue
            league.setdefault(team_id, []).append(rec)
    for league in index.values():
        for games in league.values():
            games.sort(key=lambda r: (r.get("date") or "",
                                      str(r.get("espn_id"))))
    return index


def _alias_entries(aliases, league):
    return [(espn_id, entry)
            for espn_id, entry in (aliases or {}).items()
            if isinstance(entry, dict)
            and entry.get("league") == league]


def resolve_team(store_dir_or_aliases, league, market_name):
    """Market (FanDuel) team name -> ESPN team id, or None.

    `store_dir_or_aliases` is either the store root (the
    alias table is loaded from it) or an alias dict already
    in hand. Market names are full names for the pros;
    colleges may be school-only while ESPN's displayName
    carries the mascot too. Strategies, in order — the first
    strategy with exactly ONE match wins; an ambiguous or
    empty field falls through, and None is returned honestly
    when nothing resolves:
      1. exact displayName match (normalized)
      2. name-parts match: the market name's token set equals
         the displayName's (reordered / repunctuated parts)
      3. shortDisplayName match
      4. abbreviation match (case-insensitive)
      5. normalized containment: the market name equals the
         team's location part, or the displayName starts
         with the market name (word-boundary)
    """
    if isinstance(store_dir_or_aliases, dict):
        aliases = store_dir_or_aliases
    else:
        aliases = _load_aliases(store_dir_or_aliases)
    target = _norm(market_name)
    if not target:
        return None
    entries = _alias_entries(aliases, league)

    def single(matches):
        return matches[0] if len(matches) == 1 else None

    hit = single([eid for eid, e in entries
                  if _norm(e.get("name")) == target])
    if hit is not None:
        return hit
    target_tokens = set(target.split())
    hit = single([eid for eid, e in entries
                  if set(_norm(e.get("name")).split())
                  == target_tokens])
    if hit is not None:
        return hit
    hit = single([eid for eid, e in entries
                  if _norm(e.get("short")) == target])
    if hit is not None:
        return hit
    hit = single([eid for eid, e in entries
                  if (e.get("abbr") or "").lower()
                  == target.replace(" ", "")])
    if hit is not None:
        return hit
    matches = []
    for eid, e in entries:
        location = _norm(e.get("location"))
        display = _norm(e.get("name"))
        if location and target == location:
            matches.append(eid)
        elif display and (display == target
                          or display.startswith(target + " ")):
            matches.append(eid)
    return single(matches)


# ------------------------------------------------------------------
# form / head-to-head (pure)
# ------------------------------------------------------------------

def _team_games(index, league, team_id):
    games = (index.get(league) or {}).get(team_id)
    if games is None and team_id is not None:
        games = (index.get(league) or {}).get(str(team_id))
    return games or []


def form(index, league, team_id, before_date, n=10):
    """A team's recent form: its last n settled games
    STRICTLY BEFORE before_date. Venue splits are read from
    the same window. Returns {"played", "won", "lost",
    "win_pct", "home_played", "home_won", "away_played",
    "away_won", "avg_margin"} — avg_margin is the team's
    mean scoring margin over the window — or None when the
    team has no games in the window. A tie counts as played
    but neither won nor lost. PURE."""
    before = _as_day(before_date)
    games = [rec for rec in _team_games(index, league, team_id)
             if (rec.get("date") or "") < before]
    games = games[-n:] if n else games
    if not games:
        return None
    played = won = lost = 0
    home_played = home_won = away_played = away_won = 0
    margin = 0
    for rec in games:
        is_home = rec.get("home_id") == team_id \
            or str(rec.get("home_id")) == str(team_id)
        played += 1
        if is_home:
            home_played += 1
            diff = (rec.get("home_score") or 0) \
                - (rec.get("away_score") or 0)
        else:
            away_played += 1
            diff = (rec.get("away_score") or 0) \
                - (rec.get("home_score") or 0)
        margin += diff
        if rec.get("winner") is None:
            continue
        team_won = (rec["winner"] == "home") == is_home
        if team_won:
            won += 1
            if is_home:
                home_won += 1
            else:
                away_won += 1
        else:
            lost += 1
    return {"played": played,
            "won": won,
            "lost": lost,
            "win_pct": round(won / played, 4) if played else None,
            "home_played": home_played,
            "home_won": home_won,
            "away_played": away_played,
            "away_won": away_won,
            "avg_margin": round(margin / played, 3)
            if played else None}


def head_to_head(index, league, team_a, team_b, before_date,
                 n=6):
    """The last n meetings of two teams STRICTLY BEFORE
    before_date: {"played", "a_won", "b_won"} (a tie counts
    as played, won by neither). An empty history reads as
    played 0 — history_for() is the layer that turns an
    empty sample into None. PURE."""
    before = _as_day(before_date)
    meetings = []
    for rec in _team_games(index, league, team_a):
        if (rec.get("date") or "") >= before:
            continue
        pair = {str(rec.get("home_id")), str(rec.get("away_id"))}
        if pair == {str(team_a), str(team_b)}:
            meetings.append(rec)
    meetings = meetings[-n:] if n else meetings
    a_won = b_won = 0
    for rec in meetings:
        if rec.get("winner") is None:
            continue
        winner_id = rec.get("home_id") \
            if rec["winner"] == "home" else rec.get("away_id")
        if str(winner_id) == str(team_a):
            a_won += 1
        elif str(winner_id) == str(team_b):
            b_won += 1
    return {"played": len(meetings), "a_won": a_won,
            "b_won": b_won}


def history_for(store_dir, league, home_name, away_name,
                before_date):
    """The funnel: everything the engine's deep-history lean
    needs for one matchup, or None when either team does not
    resolve against the alias table. Returns {"league",
    "home_id", "away_id", "home": form(...), "away":
    form(...), "h2h": head_to_head(...)} — home/away are the
    teams FanDuel calls home/away (the caller passes the
    names in that order); h2h's a-side is the home team.
    Form and h2h entries are None when their samples are
    empty."""
    aliases = _load_aliases(store_dir)
    home_id = resolve_team(aliases, league, home_name)
    away_id = resolve_team(aliases, league, away_name)
    if home_id is None or away_id is None:
        return None
    index = build_index(load_results(store_dir, league))
    h2h = head_to_head(index, league, home_id, away_id,
                       before_date)
    if not h2h["played"]:
        h2h = None
    return {"league": league,
            "home_id": home_id,
            "away_id": away_id,
            "home": form(index, league, home_id, before_date),
            "away": form(index, league, away_id, before_date),
            "h2h": h2h}


# ==================================================================
# Player game logs (Build 61) — the player layer of the same
# store. Records come from player_feed.py (ESPN athlete
# gamelogs). Same discipline as the team store: monthly JSONL,
# malformed lines skipped, first record wins, dedupe probed
# only in the relevant month file. Layout:
#     deep-history/players/YYYY-MM.jsonl  one record per
#                                         player-game
#     deep-history/players.json           athlete alias table:
#                                         athlete_id ->
#                                         {"league", "name",
#                                          "team_id"}
# Player record (player_feed.parse_gamelog's shape):
#     {"date", "league", "espn_event_id", "athlete_id",
#      "name", "opp_id", "opp_abbr", "home", "stats"}
# `stats` values are the raw wire strings; _stat_num() is the
# one numeric reader (plain numbers only — a composite like
# "6-17" reads as None, never guessed).
# ==================================================================

PLAYERS_DIRNAME = "players"
PLAYERS_FILENAME = "players.json"


def _players_dir(store_dir):
    return os.path.join(_deep_dir(store_dir), PLAYERS_DIRNAME)


def _load_player_aliases(store_dir):
    path = os.path.join(_deep_dir(store_dir), PLAYERS_FILENAME)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_player_aliases(store_dir, aliases):
    d = _deep_dir(store_dir)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, PLAYERS_FILENAME)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(aliases, fh, separators=(",", ":"), sort_keys=True)
        fh.write("\n")


def _read_player_month(path):
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("athlete_id") \
                        and rec.get("espn_event_id") \
                        and rec.get("date"):
                    out.append(rec)
    except OSError:
        pass
    return out


def _player_month_files(store_dir):
    d = _players_dir(store_dir)
    if not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, f) for f in os.listdir(d)
                  if f.endswith(".jsonl"))


def record_player_logs(store_dir, records, team_ids=None):
    """Append new player game-log records. Dedupe is by
    (athlete_id, espn_event_id) WITHIN the record's own date
    month file; the first record wins and is never rewritten.
    players.json gains/refreshes an alias per recorded
    athlete (`team_ids` optionally maps athlete_id -> the
    team id discovery saw, for the alias entry). Returns
    {"recorded": n, "duplicates": n}."""
    by_month = {}
    for rec in records or []:
        if not rec or not rec.get("athlete_id") \
                or not rec.get("espn_event_id") \
                or not rec.get("date"):
            continue
        by_month.setdefault(_month_name(rec["date"]), []).append(rec)
    recorded = duplicates = 0
    aliases = None
    for month, month_records in sorted(by_month.items()):
        path = os.path.join(_players_dir(store_dir),
                            month + ".jsonl")
        seen = {(str(r.get("athlete_id")),
                 str(r.get("espn_event_id")))
                for r in _read_player_month(path)}
        rows = []
        for rec in month_records:
            key = (str(rec["athlete_id"]),
                   str(rec["espn_event_id"]))
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            rows.append(rec)
            if aliases is None:
                aliases = _load_player_aliases(store_dir)
            aliases[str(rec["athlete_id"])] = {
                "league": rec.get("league"),
                "name": rec.get("name"),
                "team_id": (team_ids or {}).get(
                    str(rec["athlete_id"]))}
            recorded += 1
        if rows:
            os.makedirs(_players_dir(store_dir), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                for rec in rows:
                    fh.write(json.dumps(rec, separators=(",", ":")))
                    fh.write("\n")
    if aliases is not None:
        _save_player_aliases(store_dir, aliases)
    return {"recorded": recorded, "duplicates": duplicates}


def load_player_logs(store_dir, league=None):
    """Every player game-log record on file (one league, or
    all), sorted by date. Malformed lines are skipped."""
    out = []
    for path in _player_month_files(store_dir):
        for rec in _read_player_month(path):
            if league is not None and rec.get("league") != league:
                continue
            out.append(rec)
    out.sort(key=lambda r: (r.get("date") or "",
                            str(r.get("athlete_id")),
                            str(r.get("espn_event_id"))))
    return out


def player_coverage(store_dir):
    """What the player archive holds: {league: {"records",
    "players", "from", "to"}} plus a "total" entry."""
    out = {}
    total = {"records": 0, "players": 0, "from": None, "to": None}
    players_seen = {}
    for rec in load_player_logs(store_dir):
        slot = out.setdefault(
            rec.get("league"),
            {"records": 0, "players": 0, "from": None, "to": None})
        players_seen.setdefault(rec.get("league"), set()).add(
            str(rec.get("athlete_id")))
        for agg in (slot, total):
            agg["records"] += 1
            day = rec.get("date")
            if day and (agg["from"] is None or day < agg["from"]):
                agg["from"] = day
            if day and (agg["to"] is None or day > agg["to"]):
                agg["to"] = day
    all_ids = set()
    for league, ids in players_seen.items():
        out[league]["players"] = len(ids)
        all_ids |= ids
    total["players"] = len(all_ids)
    out["total"] = total
    return out


def build_player_index(records):
    """{league: {athlete_id: [records, date-sorted]}} — the
    lookup player_baseline() reads. PURE."""
    index = {}
    for rec in records or []:
        league = index.setdefault(rec.get("league"), {})
        league.setdefault(str(rec.get("athlete_id")), []).append(rec)
    for league in index.values():
        for games in league.values():
            games.sort(key=lambda r: (r.get("date") or "",
                                      str(r.get("espn_event_id"))))
    return index


def resolve_player(store_dir_or_aliases, league, player_name):
    """Market (FanDuel) player name -> ESPN athlete id, or
    None. Exact normalized display-name match first, then a
    unique normalized containment (market "Last, First"
    forms are reordered to "First Last" and retried). An
    ambiguous or empty field returns None honestly."""
    if isinstance(store_dir_or_aliases, dict):
        aliases = store_dir_or_aliases
    else:
        aliases = _load_player_aliases(store_dir_or_aliases)
    target = _norm(player_name)
    if not target:
        return None
    if "," in str(player_name):
        parts = [p.strip() for p in str(player_name).split(",", 1)]
        if len(parts) == 2 and all(parts):
            target = _norm(parts[1] + " " + parts[0])
    entries = [(eid, e) for eid, e in (aliases or {}).items()
               if isinstance(e, dict)
               and e.get("league") == league]
    exact = [eid for eid, e in entries
             if _norm(e.get("name")) == target]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    contains = [eid for eid, e in entries
                if _norm(e.get("name"))
                and (target in _norm(e.get("name"))
                     or _norm(e.get("name")) in target)]
    return contains[0] if len(contains) == 1 else None


def _stat_num(value):
    """One raw stat string -> float, or None. Plain numbers
    only: composites ("6-17", "13/17") and clock strings
    ("14:34") read as None — never guessed."""
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _mean(values):
    return round(sum(values) / len(values), 3) if values else None


def player_baseline(index, league, athlete_id, stat,
                    before_date, recent_n=10):
    """Per-player baselines for one stat, computed from
    games STRICTLY BEFORE before_date. PURE over the index.

    Returns {"stat", "games", "season_mean",
    "recent_mean", "recent_games", "home_mean",
    "home_games", "away_mean", "away_games"} — season_* is
    the mean over every game on file before the date,
    recent_* over the last `recent_n`, home/away splits over
    all games with a known venue. Games whose stat does not
    read as a plain number are excluded from that stat's
    means. None when the player has no usable games."""
    before = _as_day(before_date)
    games = [rec for rec in
             ((index.get(league) or {}).get(str(athlete_id)) or [])
             if (rec.get("date") or "") < before]
    rows = []
    for rec in games:
        val = _stat_num((rec.get("stats") or {}).get(stat))
        if val is not None:
            rows.append((rec, val))
    if not rows:
        return None
    recent = rows[-recent_n:] if recent_n else rows
    home_vals = [v for rec, v in rows if rec.get("home") is True]
    away_vals = [v for rec, v in rows if rec.get("home") is False]
    return {"stat": stat,
            "games": len(rows),
            "season_mean": _mean([v for _, v in rows]),
            "recent_mean": _mean([v for _, v in recent]),
            "recent_games": len(recent),
            "home_mean": _mean(home_vals),
            "home_games": len(home_vals),
            "away_mean": _mean(away_vals),
            "away_games": len(away_vals)}


def player_history_for(store_dir, league, player_name, stat,
                       before_date, recent_n=10):
    """The funnel the engine's player layer consumes: resolve
    the market name against players.json, then the baseline
    for `stat`, or None when the player does not resolve or
    has no usable games. Returns the baseline dict plus
    {"league", "athlete_id", "name"}."""
    aliases = _load_player_aliases(store_dir)
    athlete_id = resolve_player(aliases, league, player_name)
    if athlete_id is None:
        return None
    index = build_player_index(load_player_logs(store_dir, league))
    base = player_baseline(index, league, athlete_id, stat,
                           before_date, recent_n=recent_n)
    if base is None:
        return None
    entry = aliases.get(str(athlete_id)) or {}
    base = dict(base)
    base.update({"league": league,
                 "athlete_id": str(athlete_id),
                 "name": entry.get("name") or player_name})
    return base
