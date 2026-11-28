"""Standalone checks for pricing_insights.py (Build 61).

Run:  b60-venv/bin/python check_pricing_insights.py
Exits 0 when every check passes, 1 otherwise. Pure stdlib;
imports only the module under test. Each section maps to a
deliverable in the Build 61 spec:

    1. interval monotonicity + containment on a grid
    2. shrinkage endpoints + cap on adversarial inputs
    3. live win probability sanity + refusal paths
    4. stale-line detection on synthetic pull series
"""

import sys

import pricing_insights as pi

FAILURES = []


def check(label, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {label}" + (f" — {detail}" if detail and not cond
                                   else ""))
    if not cond:
        FAILURES.append(label)


# ------------------------------------------------------------------
# 1. uncertainty interval: containment + monotonicity on a grid
# ------------------------------------------------------------------

print("== 1. probability_interval ==")
PS = [0.01, 0.05, 0.2, 0.35, 0.5, 0.65, 0.8, 0.95, 0.99]
NS = [0, 1, 2, 3, 5, 10, 25, 50, 100, 400, 2000]

for p in PS:
    prev_width = None
    for n in NS:
        iv = pi.probability_interval(p, {"league_fit_n": n})
        check(f"interval contains p (p={p}, n={n})",
              iv["low"] <= p <= iv["high"]
              and 0.0 <= iv["low"] and iv["high"] <= 1.0)
        width = iv["high"] - iv["low"]
        if prev_width is not None:
            check(f"interval never widens as n grows (p={p}, n={n})",
                  width <= prev_width + 1e-12)
        prev_width = width

iv0 = pi.probability_interval(0.6, {})
check("no counts -> full [0, 1] interval",
      iv0["low"] == 0.0 and iv0["high"] == 1.0 and iv0["n_eff"] == 0)
iv_min = pi.probability_interval(
    0.6, {"league_fit_n": 1235, "form_n": 10, "venue_n": 8,
          "h2h_n": 4})
check("n_eff is the thinnest input", iv_min["n_eff"] == 4)
iv_bare = pi.probability_interval(0.6, 30)
check("bare number depth accepted", iv_bare["n_eff"] == 30)
w90 = pi.probability_interval(0.5, 100, confidence=0.90)
w99 = pi.probability_interval(0.5, 100, confidence=0.99)
check("higher confidence -> wider interval",
      (w99["high"] - w99["low"]) > (w90["high"] - w90["low"]))
# Monotone in EACH depth key independently.
base = {"league_fit_n": 500, "form_n": 20, "venue_n": 20,
        "h2h_n": 20}
for key in pi.DEPTH_KEYS:
    prev = None
    for n in (1, 3, 9, 27, 81):
        depth = dict(base)
        depth[key] = n
        iv = pi.probability_interval(0.55, depth)
        width = iv["high"] - iv["low"]
        if prev is not None:
            check(f"widening {key} never widens interval (n={n})",
                  width <= prev + 1e-12)
        prev = width

# ------------------------------------------------------------------
# 2. shrinkage: endpoints, cap, no amplification
# ------------------------------------------------------------------

print("== 2. shrink_weights / shrunk_history_shift ==")

def comps(n_form, n_venue, n_h2h, d_form=0.4, d_venue=0.2,
          d_h2h=-0.5):
    return [
        {"name": "form", "weight": 0.5, "delta": d_form,
         "n": n_form, "min_n": 3},
        {"name": "venue", "weight": 0.3, "delta": d_venue,
         "n": n_venue, "min_n": 3},
        {"name": "h2h", "weight": 0.2, "delta": d_h2h,
         "n": n_h2h, "min_n": 2},
    ]

r0 = pi.shrink_weights(comps(0, 0, 0))
check("zero samples -> no shift, nothing qualified",
      r0["shift_pts"] is None
      and not any(r0["qualified"].values()))
r_thin = pi.shrink_weights(comps(3, 3, 2))
check("minimum samples -> shift strictly inside flat shift",
      r_thin["shift_pts"] is not None
      and abs(r_thin["shift_pts"]) < abs(r_thin["flat_shift_pts"]))
r_huge = pi.shrink_weights(comps(10 ** 9, 10 ** 9, 10 ** 9))
check("huge samples -> flat Build 60 weights exactly",
      abs(r_huge["shift_pts"] - r_huge["flat_shift_pts"]) < 1e-6
      and all(abs(r_huge["effective_weights"][k]
                  - pi.LEAN_WEIGHTS[k]) < 1e-6
              for k in pi.LEAN_WEIGHTS))
check("shrink factor endpoints",
      pi.shrink_factor(0) == 0.0
      and abs(pi.shrink_factor(pi.SHRINK_PRIOR_GAMES) - 0.5) < 1e-12
      and pi.shrink_factor(10 ** 12) > 0.999999)

# Adversarial: max deltas, mixed signs, wild counts — the cap
# and the never-amplify guard must hold everywhere.
import itertools
for ds in itertools.product((-1.0, -0.37, 0.0, 0.62, 1.0), repeat=3):
    for ns in ((3, 3, 2), (3, 10 ** 6, 2), (10 ** 6, 3, 10 ** 6),
               (100, 7, 4)):
        r = pi.shrink_weights(comps(ns[0], ns[1], ns[2],
                                    ds[0], ds[1], ds[2]))
        if r["shift_pts"] is None:
            continue
        check("cap respected on adversarial inputs",
              abs(r["shift_pts"]) <= pi.LEAN_CAP_PTS + 1e-12)
        check("shrunk never exceeds flat magnitude",
              abs(r["shift_pts"]) <= abs(r["flat_shift_pts"]) + 1e-12)
        check("effective weights never exceed flat weights",
              all(r["effective_weights"][k] <= pi.LEAN_WEIGHTS[k]
                  + 1e-12 for k in pi.LEAN_WEIGHTS))

# Monotone trust: one component's shift grows (in magnitude,
# never past flat) as ITS sample grows, others held fixed.
prev = 0.0
for n in (3, 4, 6, 10, 20, 50, 200, 5000):
    r = pi.shrink_weights(comps(n, 3, 2, d_form=0.8,
                                d_venue=0.0, d_h2h=0.0))
    check("shift magnitude non-decreasing in n",
          abs(r["shift_pts"]) >= prev - 1e-12)
    prev = abs(r["shift_pts"])

# The funnel-level mirror: real history_for-shaped input.
hist = {
    "home": {"played": 12, "won": 8, "lost": 4,
             "win_pct": 8 / 12, "home_played": 6, "home_won": 5,
             "away_played": 6, "away_won": 3},
    "away": {"played": 12, "won": 5, "lost": 7,
             "win_pct": 5 / 12, "home_played": 6, "home_won": 4,
             "away_played": 6, "away_won": 2},
    "h2h": {"played": 5, "a_won": 4, "b_won": 1},
}
shift_home, detail = pi.shrunk_history_shift(hist, "home")
shift_away, _ = pi.shrunk_history_shift(hist, "away")
check("funnel shift is a bounded number",
      shift_home is not None and abs(shift_home) <= 3.0)
check("away side negates the home shift",
      abs(shift_away + shift_home) < 1e-12)
check("funnel detail carries shrink factors",
      set(detail["shrink_factors"]) == {"form", "venue", "h2h"})
thin = {"home": {"played": 2, "won": 2, "lost": 0,
                 "win_pct": 1.0, "home_played": 1, "home_won": 1,
                 "away_played": 1, "away_won": 0},
        "away": {"played": 2, "won": 0, "lost": 2,
                 "win_pct": 0.0, "home_played": 1, "home_won": 0,
                 "away_played": 1, "away_won": 1},
        "h2h": {"played": 1, "a_won": 1, "b_won": 0}}
shift_thin, _ = pi.shrunk_history_shift(thin, "home")
check("below Build 60 gates -> None (no lean)", shift_thin is None)

# ------------------------------------------------------------------
# 3. live win probability
# ------------------------------------------------------------------

print("== 3. live_win_probability ==")
NBA = {"sport": "nba", "margin_sd": 14.63,
       "pregame_margin_mu": 4.0}
r = pi.live_win_probability(NBA, 55, 55, 48.0)
pregame_from_mu = pi.live_win_probability(
    NBA, 0, 0, 48.0)["p_home"]
check("tied + full time recovers pregame anchor",
      abs(r["p_home"] - pregame_from_mu) < 1e-9)
from statistics import NormalDist
check("pregame anchor equals Phi(mu/sd) up to tie split",
      abs(pregame_from_mu - NormalDist().cdf(4.0 / 14.63)) < 0.01)
NBA_P = {"sport": "nba", "margin_sd": 14.63,
         "pregame_p_home": 0.65}
r = pi.live_win_probability(NBA_P, 40, 40, 48.0)
check("tied + full time ~ pregame probability anchor",
      abs(r["p_home"] - 0.65) < 0.015,
      f"got {r['p_home']}")
r = pi.live_win_probability(NBA, 100, 80, 2.0)
check("big lead late -> near 1", r["p_home"] > 0.97,
      f"got {r['p_home']}")
r = pi.live_win_probability(NBA, 80, 100, 2.0)
check("big deficit late -> near 0", r["p_home"] < 0.03,
      f"got {r['p_home']}")
r = pi.live_win_probability(NBA, 101, 99, 0.0)
check("final score decides at 0 remaining",
      r["p_home"] == 1.0 and r["p_away"] == 0.0)
r = pi.live_win_probability(NBA, 99, 99, 0.0)
check("level at the whistle, no-tie sport -> decided split",
      r["p_tie"] == 0.0 and abs(r["p_home"] + r["p_away"] - 1.0) < 1e-9
      and 0.5 < r["p_home"] < 0.65)
NFL = {"sport": "nfl", "margin_sd": 13.9,
       "pregame_margin_mu": 0.0}
r = pi.live_win_probability(NFL, 21, 21, 0.0)
check("level NFL final -> p_tie 1", r["p_tie"] == 1.0)
r = pi.live_win_probability(NFL, 24, 21, 5.0)
check("probabilities sum to 1 (NFL, tie mass kept)",
      abs(r["p_home"] + r["p_away"] + r["p_tie"] - 1.0) < 1e-9
      and r["p_tie"] > 0.0)
# Monotone in the lead: more points ahead never hurts.
prev = -1.0
for lead in range(-20, 21, 5):
    r = pi.live_win_probability(NBA, 60 + lead, 60, 12.0)
    check("p_home monotone in current lead",
          r["p_home"] >= prev - 1e-12)
    prev = r["p_home"]
# Monotone in time for a leader: less time left, safer lead.
prev = -1.0
for left in (48.0, 36.0, 24.0, 12.0, 6.0, 1.0):
    r = pi.live_win_probability(NBA, 70, 60, left)
    check("leader safer as clock drains", r["p_home"] >= prev - 1e-12)
    prev = r["p_home"]

# Refusals: unsupported league, missing SD, missing anchor,
# impossible state.
out = pi.live_win_probability(
    {"sport": "epl", "margin_sd": 2.0, "pregame_margin_mu": 0.3},
    1, 0, 30.0)
check("unsupported league refuses",
      out == (None, "unsupported_sport"))
out = pi.live_win_probability(
    {"sport": "mlb", "pregame_margin_mu": 0.4}, 3, 2, 3.0)
check("MLB without a margin SD refuses (no invented number)",
      out == (None, "missing_margin_sd"))
out = pi.live_win_probability(
    {"sport": "nhl", "margin_sd": 2.6}, 2, 1, 20.0)
check("no pregame anchor refuses",
      out == (None, "missing_pregame_anchor"))
out = pi.live_win_probability(NBA, 10, 10, 99.0)
check("time beyond the game refuses",
      out == (None, "invalid_state"))
# MLB / NHL price fine once the caller supplies the SD.
MLB = {"sport": "mlb", "margin_sd": 3.1,
       "pregame_margin_mu": 0.3}
r = pi.live_win_probability(MLB, 5, 2, 2.0)
check("MLB prices with a supplied SD (innings units)",
      isinstance(r, dict) and r["p_home"] > 0.8
      and abs(r["fraction_remaining"] - 2.0 / 9.0) < 1e-9)
NHL = {"sport": "nhl", "margin_sd": 2.6,
       "pregame_margin_mu": 0.2}
r = pi.live_win_probability(NHL, 3, 3, 60.0)
check("NHL tied at puck drop ~ its anchor",
      isinstance(r, dict) and abs(r["p_home"] - 0.53) < 0.02)

# ------------------------------------------------------------------
# 4. stale-line detection on synthetic pull series
# ------------------------------------------------------------------

print("== 4. detect_stale_line ==")
T0 = 1_700_000_000.0
MIN = 60.0


def series(prices, step_min=15.0, start=T0):
    return [{"ts": start + i * step_min * MIN, "price": p}
            for i, p in enumerate(prices)]


def peers(implieds, step_min=15.0, start=T0):
    return [{"ts": start + i * step_min * MIN, "implied": q}
            for i, q in enumerate(implieds)]


# A market that moved recently amid moving peers: not stale.
r = pi.detect_stale_line(
    series([-110, -110, -120, -120, -130]),
    peers([0.52, 0.52, 0.54, 0.54, 0.56]))
check("moved market not flagged",
      not r["stale"] and r["reason"] == "market_moved_recently")

# A market frozen for 6 pulls over 90 minutes while peers
# moved 5 implied points: stale, with full evidence.
r = pi.detect_stale_line(
    series([-110] * 7),
    peers([0.50, 0.51, 0.52, 0.53, 0.54, 0.55, 0.55]))
check("frozen market amid moving peers flagged", r["stale"])
check("flag carries its evidence",
      r["last_move_at"] == T0 and r["pulls_since_move"] == 6
      and r["pulls_total"] == 7
      and abs(r["frozen_minutes"] - 90.0) < 1e-9
      and abs(r["peer_move_pts"] - 5.0) < 1e-9
      and r["market_move_pts"] == 0.0)

# Frozen market, quiet peers: not stale (nothing to react to).
r = pi.detect_stale_line(
    series([-110] * 7),
    peers([0.50, 0.505, 0.50, 0.505, 0.50, 0.505, 0.50]))
check("frozen market with quiet peers not flagged",
      not r["stale"] and r["reason"] == "peers_quiet")

# Frozen across many pulls but only 12 minutes (a re-pull
# burst): peers jumped, still not stale — span too short.
r = pi.detect_stale_line(
    series([-110] * 7, step_min=2.0),
    peers([0.50, 0.51, 0.52, 0.53, 0.54, 0.55, 0.55],
          step_min=2.0))
check("burst-frozen market not flagged (span too short)",
      not r["stale"] and r["reason"] == "frozen_span_too_short")

# Market that moved once, long ago, then froze: last_move_at
# must point at the move, and the peer move is measured from
# the move, not from the series start.
r = pi.detect_stale_line(
    series([-110, -110, -140, -140, -140, -140, -140, -140]),
    peers([0.50, 0.50, 0.56, 0.57, 0.58, 0.59, 0.60, 0.60]))
check("stale measured from the last real move",
      r["stale"] and r["last_move_at"] == T0 + 2 * 15 * MIN
      and r["pulls_since_move"] == 5
      and abs(r["peer_move_pts"] - 4.0) < 1e-9)

# ISO stamps (the pull history's pulled_at shape) work too.
iso_pulls = [{"pulled_at": f"2026-11-28T12:{15 * i:02d}:00-05:00",
              "price": -110} for i in range(5)]
iso_peers = [{"pulled_at": f"2026-11-28T12:{15 * i:02d}:00-05:00",
              "implied": 0.50 + 0.01 * i} for i in range(5)]
r = pi.detect_stale_line(iso_pulls, iso_peers)
check("ISO pulled_at stamps accepted", r["stale"])

# Insufficient data never flags.
r = pi.detect_stale_line(series([-110]), peers([0.5, 0.6]))
check("single pull -> insufficient_data, no flag",
      not r["stale"] and r["reason"] == "insufficient_data")
r = pi.detect_stale_line(series([-110] * 6), [])
check("no peer series -> insufficient_data, no flag",
      not r["stale"] and r["reason"] == "insufficient_data")

print()
if FAILURES:
    print(f"{len(FAILURES)} CHECK(S) FAILED")
    sys.exit(1)
print("ALL CHECKS PASSED")
