"""Pricing insights — the Build 61 buff-mathematics core for
BetFi "Scare Bets" (app module).

Four pure, deterministic, side-effect-free computations the
integrator wires into the engine / UI. This module computes
numbers; it reads nothing, writes nothing, imports nothing
from the app (stdlib only, deliberately STANDALONE in the
house style of deep_history.py / history_store.py), and every
function takes all of its data as parameters.

WHAT LIVES HERE
    1. probability_interval() — an uncertainty interval
       around a model probability, driven by the sample
       sizes behind the inputs that produced it.
    2. shrink_weights() / shrunk_history_shift() —
       principled (empirical-Bayes style) shrinkage of the
       Build 60 deep-history lean: thin samples pull the
       lean toward the league baseline (no lean), deep
       samples let it stand at its flat Build 60 weight.
    3. live_win_probability() — win probability for a game
       in progress, from league fit parameters passed in,
       the current score, and the time remaining.
    4. detect_stale_line() — stale-line detection over the
       pull history (history_store.py records), with the
       evidence for the flag carried in the result.

METHOD — THE INTERVAL (1)
    The interval is a Wilson score interval for a binomial
    proportion, evaluated at an EFFECTIVE sample size. The
    Wilson construction is used because it behaves at the
    edges (a probability of 0.01 or 0.99 still gets a sane,
    in-range interval, where the plain normal approximation
    walks off [0, 1]) and because it only needs the normal
    quantile, which the standard library supplies
    (statistics.NormalDist). The effective sample size is
    the SMALLEST of the sample counts that actually fed the
    price — the league fit's depth and each history
    component's settled-game count. Plain-words reason: a
    chain of estimates is only as certain as its thinnest
    link; a price fitted on 1,200 league games but leaned
    on 4 head-to-head meetings does not deserve a 1,200-game
    interval. Taking the minimum also gives the monotonicity
    the caller relies on for free: raising any one count can
    never widen the interval, and the interval always
    contains the point estimate and stays inside [0, 1].
    With no counts at all the honest interval is [0, 1].

METHOD — THE SHRINKAGE (2)
    Build 60's lean (_history_shift in betmodel5.py) weights
    its three components flat — recent form 0.5, venue form
    0.3, head-to-head 0.2, renormalized over whichever
    components clear their minimum samples (form >= 3 games
    each side, venue >= 3 each side, meetings >= 2) — scales
    by 8 points and caps at +/-3.0 points. Flat weights
    trust a 3-game form sample exactly as much as a 30-game
    one. The shrinkage here multiplies each component's flat
    weight by n / (n + SHRINK_PRIOR_GAMES): the classic
    empirical-Bayes / James-Stein-flavoured factor for "n
    observations against a prior worth SHRINK_PRIOR_GAMES
    games". Zero games -> factor 0 (no lean at all); the
    factor climbs smoothly and reaches 1 only in the limit,
    so with very deep samples the result IS Build 60's,
    exactly. The shrunk shift is computed against the FLAT
    weight sum (not renormalized over the shrunk weights —
    renormalizing would hand the lost trust straight back),
    and a final guard caps its size at the flat Build 60
    shift's size, so shrinkage can only ever pull toward the
    baseline, never push past the flat answer through a
    sign-cancellation accident. The +/-3.0 cap binds last,
    exactly as in Build 60.

METHOD — LIVE WIN PROBABILITY (3)
    The engine already prices a game as a final margin: the
    basketball lanes carry a fitted margin map (expected
    margin and a full-game margin standard deviation), and
    the NFL lane carries NFL_MARGIN_SD in betmodel5.py. The
    live model extends that same object in time. Treat the
    margin as accumulating in independent increments (a
    diffusion): with a fraction f of the game remaining, the
    remaining margin is normal with mean = the pregame
    expected margin scaled by f and standard deviation =
    the full-game margin SD scaled by sqrt(f). Add the
    current margin and read the win probability off the
    normal CDF, with the final margin treated as an integer
    (a win needs margin >= 1, i.e. the continuous margin
    above +0.5; the mass between -0.5 and +0.5 is the tie
    mass — returned separately where the sport can end tied,
    split between the sides in proportion to their win
    shares where it cannot). Pregame is the special case
    f = 1 with the score tied, and it returns the pregame
    anchor (exactly when the anchor is given as an expected
    margin, to within the tie-mass split when it is given
    as a probability). The diffusion assumption is stated,
    not hidden: real late-game margins are not independent
    increments (fouling, garbage time, pulled goalies), so
    this is a defensible first number, not a fitted live
    model — and where the caller cannot supply a full-game
    margin SD for the league, the function REFUSES (returns
    None plus a reason code) rather than inventing one. No
    margin SD is hard-coded here for any league: the NBA's
    fitted margin_map sd and the NFL's NFL_MARGIN_SD live in
    the fit files / engine, and the integrator passes them
    in; for MLB and NHL no shipped fit exposes a final-margin
    SD today, so those leagues refuse until the integrator
    supplies one (it is computable from the deep-history
    store's settled scores).

METHOD — STALE LINES (4)
    A line is stale when the book has stopped moving it
    while the comparable market moved around it. The caller
    passes this market's pull series (timestamps + American
    prices, the history_store record shape) and the
    comparable set's implied probability at the same pulls
    (the caller's aggregate — median implied across peer
    markets is the natural choice). Everything is compared
    in implied-probability points. A flag is raised only
    with its evidence attached: when the price last moved,
    how many pulls have passed since, and how far the peers
    moved in the same span. Thresholds are the named
    constants below, each with its rationale.
"""

import math
from datetime import datetime, timezone
from statistics import NormalDist

_NORM = NormalDist()


# ------------------------------------------------------------------
# shared primitives
# ------------------------------------------------------------------

def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def implied_prob(price):
    """American odds -> implied probability (vig included).
    None for a missing or zero price. The same primitive
    history_store.py carries, duplicated so this module
    stands alone."""
    if price is None:
        return None
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    if price == 0:
        return None
    if price < 0:
        return -price / (-price + 100.0)
    return 100.0 / (price + 100.0)


def _as_epoch(stamp):
    """A timestamp -> epoch seconds (float), or None.
    Accepts epoch numbers and ISO stamps (the pull
    history's pulled_at shape); naive ISO stamps are read
    as UTC — only DIFFERENCES of stamps are ever used, so a
    consistent naive reading cancels out."""
    if stamp is None:
        return None
    if isinstance(stamp, (int, float)):
        return float(stamp)
    if isinstance(stamp, datetime):
        dt = stamp
    elif isinstance(stamp, str):
        try:
            dt = datetime.fromisoformat(stamp)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


# ------------------------------------------------------------------
# 1. uncertainty interval
# ------------------------------------------------------------------

#: Sample-depth keys probability_interval reads. Every key
#: is optional; a key that is absent or None means that
#: input did not feed the price and does not govern the
#: interval. league_fit_n: games behind the league fit
#: (a fit file's margin_map / backtest n). form_n /
#: venue_n / h2h_n: the settled-game counts behind the
#: deep-history lean's components (for the two-sided
#: components, the SMALLER side's count — the funnel dicts
#: from deep_history.history_for carry the raw counts:
#: min(home.played, away.played), min(home.home_played,
#: away.away_played), h2h.played).
DEPTH_KEYS = ("league_fit_n", "form_n", "venue_n", "h2h_n")

DEFAULT_CONFIDENCE = 0.90


def effective_sample_size(depth):
    """The governing sample size for a price: the smallest
    count among the inputs that fed it. `depth` is a dict
    over DEPTH_KEYS (or a bare number, read as the single
    count). Returns 0 when no usable count was supplied —
    the caller then owes the full [0, 1] interval. Counts
    are floored at 0; non-numeric counts are ignored."""
    if depth is None:
        return 0
    if isinstance(depth, (int, float)):
        return max(0, int(depth))
    counts = []
    for key in DEPTH_KEYS:
        n = depth.get(key)
        if isinstance(n, (int, float)) and n is not None:
            counts.append(max(0, int(n)))
    if not counts:
        return 0
    return min(counts)


def probability_interval(p, depth, confidence=DEFAULT_CONFIDENCE):
    """Wilson score interval around a model probability.

    p: the model probability (clamped into [0, 1]).
    depth: sample sizes behind the price — see DEPTH_KEYS /
        effective_sample_size. A bare number is accepted.
    confidence: interval level in (0, 1); default 0.90.

    Returns {"p", "low", "high", "n_eff", "confidence",
    "method": "wilson"}. Guarantees: 0 <= low <= p <= high
    <= 1; more data never widens the interval; n_eff == 0
    returns the full [0.0, 1.0]."""
    p = _clamp(float(p), 0.0, 1.0)
    conf = _clamp(float(confidence), 0.001, 0.999)
    n = effective_sample_size(depth)
    if n <= 0:
        return {"p": p, "low": 0.0, "high": 1.0, "n_eff": 0,
                "confidence": conf, "method": "wilson"}
    z = _NORM.inv_cdf(0.5 + conf / 2.0)
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n
                         + z2 / (4.0 * n * n)) / denom
    low = _clamp(centre - half, 0.0, 1.0)
    high = _clamp(centre + half, 0.0, 1.0)
    # The Wilson centre shifts toward 0.5, so at extreme p
    # the raw interval can sit entirely on one side of the
    # point estimate; the contract is containment, so pin
    # the nearer bound to p when that happens.
    if low > p:
        low = p
    if high < p:
        high = p
    return {"p": p, "low": low, "high": high, "n_eff": n,
            "confidence": conf, "method": "wilson"}


# ------------------------------------------------------------------
# 2. principled shrinkage of the deep-history lean
# ------------------------------------------------------------------

#: The Build 60 lean's flat weights and minimum samples,
#: mirrored from betmodel5._history_shift (the engine is the
#: source of truth; these are the values it ships today).
LEAN_WEIGHTS = {"form": 0.5, "venue": 0.3, "h2h": 0.2}
LEAN_MIN_SAMPLES = {"form": 3, "venue": 3, "h2h": 2}
#: Build 60's scale and cap: shift = clamp(8 * weighted
#: mean of component deltas, +/-3.0) percentage points.
LEAN_SCALE_PTS = 8.0
LEAN_CAP_PTS = 3.0

#: The shrinkage prior, in games: a component with this
#: many settled games behind it is trusted exactly halfway
#: (factor n/(n+k) = 0.5). Six games is roughly two weeks
#: of a team's schedule — enough for a form signal to be
#: more than one hot weekend, few enough that a month of
#: form (n ~ 12-15) already earns most of its weight.
SHRINK_PRIOR_GAMES = 6.0


def shrink_factor(n, prior_games=SHRINK_PRIOR_GAMES):
    """n / (n + prior_games): 0 at n = 0, 0.5 at
    n = prior_games, -> 1 as n grows. Non-positive or
    missing n reads as 0 (no evidence, no trust)."""
    if not isinstance(n, (int, float)) or n is None or n <= 0:
        return 0.0
    k = float(prior_games)
    if k <= 0:
        return 1.0
    return float(n) / (float(n) + k)


def shrink_weights(components, prior_games=SHRINK_PRIOR_GAMES):
    """Shrink the lean's flat weights by sample size.

    components: an iterable of dicts, one per lean
        component: {"name", "weight" (the flat weight),
        "delta" (the component's signal in [-1, 1], or None
        when the component has no signal), "n" (settled
        games behind it), "min_n" (its qualification
        minimum)}. A component QUALIFIES when delta is not
        None and n >= min_n — the same gates Build 60 uses.

    Returns {"shift_pts", "flat_shift_pts",
    "effective_weights", "shrink_factors", "qualified",
    "cap_pts"} where shift_pts is the shrunk shift in
    percentage points (the priced-side mapping is the
    caller's, exactly as in Build 60), flat_shift_pts is
    what Build 60 would have produced from the same inputs
    (None when nothing qualifies, matching _history_shift's
    None), and effective_weights / shrink_factors /
    qualified are per-component dicts keyed by name (an
    unqualified component's effective weight is 0.0).

    Guarantees: a component's effective weight never
    exceeds its flat weight; zero samples -> zero shift;
    as every n -> infinity the result equals flat_shift_pts
    exactly; |shift_pts| <= min(|flat_shift_pts|, cap)."""
    flat_num = 0.0
    flat_den = 0.0
    shrunk_num = 0.0
    eff_weights = {}
    factors = {}
    qualified = {}
    for comp in components or []:
        name = comp.get("name")
        weight = float(comp.get("weight") or 0.0)
        delta = comp.get("delta")
        n = comp.get("n")
        min_n = comp.get("min_n") or 0
        ok = (delta is not None
              and isinstance(n, (int, float))
              and n >= min_n and weight > 0)
        qualified[name] = bool(ok)
        factor = shrink_factor(n, prior_games) if ok else 0.0
        factors[name] = factor
        eff_weights[name] = weight * factor if ok else 0.0
        if ok:
            flat_num += weight * float(delta)
            flat_den += weight
            shrunk_num += weight * factor * float(delta)
    if flat_den <= 0:
        return {"shift_pts": None, "flat_shift_pts": None,
                "effective_weights": eff_weights,
                "shrink_factors": factors,
                "qualified": qualified, "cap_pts": LEAN_CAP_PTS}
    flat_shift = _clamp(LEAN_SCALE_PTS * flat_num / flat_den,
                        -LEAN_CAP_PTS, LEAN_CAP_PTS)
    shrunk = LEAN_SCALE_PTS * shrunk_num / flat_den
    # The guard: shrinkage pulls toward the baseline (0), so
    # it may never land farther from 0 than the flat shift,
    # even when components disagree in sign and shrink at
    # different rates.
    if abs(shrunk) > abs(flat_shift):
        shrunk = flat_shift
    shrunk = _clamp(shrunk, -LEAN_CAP_PTS, LEAN_CAP_PTS)
    return {"shift_pts": shrunk, "flat_shift_pts": flat_shift,
            "effective_weights": eff_weights,
            "shrink_factors": factors,
            "qualified": qualified, "cap_pts": LEAN_CAP_PTS}


def shrunk_history_shift(history, side="home",
                         prior_games=SHRINK_PRIOR_GAMES):
    """The Build 60 deep-history lean with shrinkage,
    consuming exactly the funnel dict deep_history
    .history_for returns (the same input contract as
    betmodel5._history_shift, which this mirrors component
    for component: same deltas, same gates, same 8-point
    scale, same +/-3.0 cap, shift computed for the home
    side and negated when the priced side is away).

    Returns (shift_pts, detail): shift_pts is None when no
    component qualifies (the caller then leaves p untouched,
    as in Build 60); detail is the shrink_weights result
    plus a "components" list naming what fed it, so the
    integrator can stamp provenance into the verdict note
    the way Build 60 does."""
    home_form = (history or {}).get("home") or {}
    away_form = (history or {}).get("away") or {}
    h2h = (history or {}).get("h2h") or {}

    form_delta = None
    if home_form.get("win_pct") is not None \
            and away_form.get("win_pct") is not None:
        form_delta = home_form["win_pct"] - away_form["win_pct"]
    form_n = min(home_form.get("played", 0) or 0,
                 away_form.get("played", 0) or 0)

    venue_delta = None
    if home_form.get("home_played") and away_form.get("away_played"):
        venue_delta = (home_form["home_won"] / home_form["home_played"]
                       - away_form["away_won"]
                       / away_form["away_played"])
    venue_n = min(home_form.get("home_played", 0) or 0,
                  away_form.get("away_played", 0) or 0)

    h2h_delta = None
    if h2h.get("played"):
        h2h_delta = (h2h["a_won"] - h2h["b_won"]) / h2h["played"]
    h2h_n = h2h.get("played", 0) or 0

    components = [
        {"name": "form", "weight": LEAN_WEIGHTS["form"],
         "delta": form_delta, "n": form_n,
         "min_n": LEAN_MIN_SAMPLES["form"]},
        {"name": "venue", "weight": LEAN_WEIGHTS["venue"],
         "delta": venue_delta, "n": venue_n,
         "min_n": LEAN_MIN_SAMPLES["venue"]},
        {"name": "h2h", "weight": LEAN_WEIGHTS["h2h"],
         "delta": h2h_delta, "n": h2h_n,
         "min_n": LEAN_MIN_SAMPLES["h2h"]},
    ]
    result = shrink_weights(components, prior_games)
    detail = dict(result)
    detail["components"] = [
        {"name": c["name"], "n": c["n"], "delta": c["delta"]}
        for c in components]
    if result["shift_pts"] is None:
        return None, detail
    shift = result["shift_pts"]
    if side == "away":
        shift = -shift
    return shift, detail


# ------------------------------------------------------------------
# 3. live win probability
# ------------------------------------------------------------------

#: Per-sport game shape for the live model. units are the
#: sport's own clock: minutes of regulation for NBA / NFL /
#: NHL, innings for MLB (the caller passes units_remaining
#: in the same unit — for baseball, innings remaining,
#: fractional innings welcome). can_end_tied: an NFL
#: regular-season game can finish level; the other three
#: play until someone wins.
LIVE_SPORTS = {
    "nba": {"units_total": 48.0, "can_end_tied": False},
    "nfl": {"units_total": 60.0, "can_end_tied": True},
    "mlb": {"units_total": 9.0, "can_end_tied": False},
    "nhl": {"units_total": 60.0, "can_end_tied": False},
}

#: Reason codes live_win_probability returns instead of a
#: number. The function refuses rather than invents.
LIVE_REFUSALS = ("unsupported_sport", "missing_margin_sd",
                 "missing_pregame_anchor", "invalid_state")


def live_win_probability(fit_params, home_score, away_score,
                         units_remaining):
    """Win probability for a game in progress.

    fit_params: the league's fit parameters, passed in:
        {"sport": one of LIVE_SPORTS,
         "margin_sd": the league's full-game final-margin
             standard deviation, in score units (REQUIRED —
             its absence is a refusal, never a default),
         "pregame_margin_mu": the pregame expected final
             margin (home - away), OR
         "pregame_p_home": the pregame P(home win) — one of
             the two anchors is required; the margin anchor
             wins when both ride along,
         "units_total": optional override of the sport's
             regulation length (e.g. a shortened game)}.
    home_score / away_score: the current score.
    units_remaining: time left, in the sport's units (see
        LIVE_SPORTS); 0 <= units_remaining <= units_total.

    Returns, on success, the dict {"p_home", "p_away",
    "p_tie", "sport", "fraction_remaining",
    "expected_final_margin", "remaining_sd"}. On refusal
    it returns the two-tuple (None, reason) with reason in
    LIVE_REFUSALS — so callers branch on
    `result is None or isinstance(result, tuple)`, or use
    the unpacking form `out, reason = ...` after checking
    for the tuple. p_home + p_away + p_tie == 1 always.

    Sanity property: score tied with the full game
    remaining returns the pregame anchor — exactly when the
    anchor is pregame_margin_mu."""
    params = fit_params or {}
    sport = str(params.get("sport") or "").lower()
    shape = LIVE_SPORTS.get(sport)
    if shape is None:
        return None, "unsupported_sport"
    margin_sd = params.get("margin_sd")
    if not isinstance(margin_sd, (int, float)) or margin_sd <= 0:
        return None, "missing_margin_sd"
    units_total = params.get("units_total") or shape["units_total"]
    try:
        units_total = float(units_total)
        remaining = float(units_remaining)
        hs = float(home_score)
        as_ = float(away_score)
    except (TypeError, ValueError):
        return None, "invalid_state"
    if units_total <= 0 or remaining < 0 or remaining > units_total \
            or hs < 0 or as_ < 0:
        return None, "invalid_state"

    if params.get("pregame_margin_mu") is not None:
        try:
            pregame_mu = float(params["pregame_margin_mu"])
        except (TypeError, ValueError):
            return None, "missing_pregame_anchor"
    elif params.get("pregame_p_home") is not None:
        try:
            p_pre = _clamp(float(params["pregame_p_home"]), 1e-9,
                           1.0 - 1e-9)
        except (TypeError, ValueError):
            return None, "missing_pregame_anchor"
        pregame_mu = float(margin_sd) * _NORM.inv_cdf(p_pre)
    else:
        return None, "missing_pregame_anchor"

    frac = remaining / units_total
    current_margin = hs - as_
    if remaining <= 0:
        # The game is over: the score IS the answer.
        if current_margin > 0:
            p_home, p_away, p_tie = 1.0, 0.0, 0.0
        elif current_margin < 0:
            p_home, p_away, p_tie = 0.0, 1.0, 0.0
        elif shape["can_end_tied"]:
            p_home, p_away, p_tie = 0.0, 0.0, 1.0
        else:
            # Level at the whistle in a sport that plays on:
            # overtime is a fresh short game between these
            # teams — price it off the pregame anchor shrunk
            # halfway to a coin flip (the anchor still knows
            # who is better; the short format knows less).
            p_home = 0.5 + 0.5 * (_NORM.cdf(pregame_mu
                                            / float(margin_sd)) - 0.5)
            p_home = _clamp(p_home, 0.0, 1.0)
            p_away, p_tie = 1.0 - p_home, 0.0
        return {"p_home": p_home, "p_away": p_away,
                "p_tie": p_tie, "sport": sport,
                "fraction_remaining": 0.0,
                "expected_final_margin": current_margin,
                "remaining_sd": 0.0}

    expected_final = current_margin + pregame_mu * frac
    remaining_sd = float(margin_sd) * math.sqrt(frac)
    # Integer final margin: home wins iff the continuous
    # margin lands above +0.5, ties inside +/-0.5.
    p_home = 1.0 - _NORM.cdf((0.5 - expected_final) / remaining_sd)
    p_tie = (_NORM.cdf((0.5 - expected_final) / remaining_sd)
             - _NORM.cdf((-0.5 - expected_final) / remaining_sd))
    p_away = _NORM.cdf((-0.5 - expected_final) / remaining_sd)
    if not shape["can_end_tied"]:
        # Overtime / extra innings dissolve the tie mass:
        # split it in proportion to the win shares.
        win_mass = p_home + p_away
        if win_mass > 0:
            p_home += p_tie * p_home / win_mass
            p_away += p_tie * p_away / win_mass
        else:
            p_home = p_away = 0.5
        p_tie = 0.0
    total = p_home + p_away + p_tie
    return {"p_home": p_home / total, "p_away": p_away / total,
            "p_tie": p_tie / total, "sport": sport,
            "fraction_remaining": frac,
            "expected_final_margin": expected_final,
            "remaining_sd": remaining_sd}


# ------------------------------------------------------------------
# 4. stale-line detection
# ------------------------------------------------------------------

#: A price "moved" when its implied probability changes by
#: more than this between pulls. Half a point is below the
#: smallest real odds step at most prices (a -110 -> -115
#: step is ~1.1 implied points) and above float noise.
STALE_PRICE_EPSILON_PTS = 0.5
#: Pulls the market must sit frozen before staleness is even
#: considered: books routinely hold a price across one or
#: two pulls; three consecutive frozen sightings is a
#: pattern, not a pause.
STALE_MIN_FROZEN_PULLS = 3
#: How far the comparable set must move (implied points)
#: over the frozen span before the frozen line is stale: a
#: full two points of peer movement is a real market event
#: (an injury report, a steam move), not drift.
STALE_PEER_MOVE_PTS = 2.0
#: ...and the frozen span must cover at least this many
#: minutes: a line frozen for ten busy minutes while peers
#: jump is a fast story the thresholds above already catch
#: only if the span is real time, not three pulls in a
#: minute during a re-pull burst.
STALE_MIN_FROZEN_MINUTES = 30.0


def _series_points(series):
    """Normalize a pull series to [(epoch, implied_prob)]
    sorted by time, dropping unusable rows. Rows are dicts
    {"ts" | "pulled_at", "price"} (American price) or
    {"ts" | "pulled_at", "implied"} (a probability the
    caller already computed — the comparable set's aggregate
    rides in this form)."""
    out = []
    for row in series or []:
        if not isinstance(row, dict):
            continue
        ts = _as_epoch(row.get("ts", row.get("pulled_at")))
        if ts is None:
            continue
        if row.get("implied") is not None:
            try:
                q = float(row["implied"])
            except (TypeError, ValueError):
                continue
        else:
            q = implied_prob(row.get("price"))
            if q is None:
                continue
        out.append((ts, q))
    out.sort(key=lambda pt: pt[0])
    return out


def _value_at_or_before(points, ts):
    """The series' value at the last observation at or
    before ts, or None when the series starts later."""
    value = None
    for t, q in points:
        if t > ts:
            break
        value = q
    return value


def detect_stale_line(pulls, peer_pulls):
    """Flag a market whose price stopped moving while its
    comparable market moved.

    pulls: this market's pull series — dicts {"ts" (epoch
        or ISO) or "pulled_at", "price" (American odds)},
        the history_store market-entry shape reduced to the
        two fields that matter.
    peer_pulls: the comparable set over the same window —
        dicts {"ts" / "pulled_at", "implied"} carrying the
        caller's aggregate implied probability per pull
        (e.g. the median across peer markets), or the same
        {"price"} shape for a single comparable market.

    Returns a dict, ALWAYS with the same keys:
        {"stale": bool, "reason": str,
         "last_move_at": epoch | None,
         "pulls_total": int, "pulls_since_move": int | None,
         "frozen_minutes": float | None,
         "peer_move_pts": float | None,
         "market_move_pts": float | None}
    reason is "stale" when flagged; otherwise the first
    test that acquitted the line ("insufficient_data",
    "market_moved_recently", "peers_quiet",
    "frozen_span_too_short"). A True flag only ever ships
    with every evidence field populated."""
    target = _series_points(pulls)
    peers = _series_points(peer_pulls)
    result = {"stale": False, "reason": "insufficient_data",
              "last_move_at": None, "pulls_total": len(target),
              "pulls_since_move": None, "frozen_minutes": None,
              "peer_move_pts": None, "market_move_pts": None}
    if len(target) < 2 or not peers:
        return result

    # The last pull at which the price actually moved (the
    # first pull is the baseline: a series that never moved
    # has been frozen since it was first seen).
    last_move_idx = 0
    for i in range(1, len(target)):
        move_pts = abs(target[i][1] - target[i - 1][1]) * 100.0
        if move_pts > STALE_PRICE_EPSILON_PTS:
            last_move_idx = i
    last_move_at = target[last_move_idx][0]
    last_ts, last_q = target[-1]
    pulls_since = len(target) - 1 - last_move_idx
    frozen_minutes = (last_ts - last_move_at) / 60.0
    market_move_pts = abs(last_q - target[last_move_idx][1]) * 100.0

    peer_then = _value_at_or_before(peers, last_move_at)
    peer_now = _value_at_or_before(peers, last_ts)
    peer_move_pts = None
    if peer_then is not None and peer_now is not None:
        peer_move_pts = abs(peer_now - peer_then) * 100.0

    result.update({
        "last_move_at": last_move_at,
        "pulls_since_move": pulls_since,
        "frozen_minutes": frozen_minutes,
        "peer_move_pts": peer_move_pts,
        "market_move_pts": market_move_pts})
    if peer_move_pts is None:
        result["reason"] = "insufficient_data"
        return result
    if pulls_since < STALE_MIN_FROZEN_PULLS:
        result["reason"] = "market_moved_recently"
        return result
    if peer_move_pts < STALE_PEER_MOVE_PTS:
        result["reason"] = "peers_quiet"
        return result
    if frozen_minutes < STALE_MIN_FROZEN_MINUTES:
        result["reason"] = "frozen_span_too_short"
        return result
    result["stale"] = True
    result["reason"] = "stale"
    return result
