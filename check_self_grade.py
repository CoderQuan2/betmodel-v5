"""Standalone proof for the Build 61 self-grading loop.

Run:  <venv python> check_self_grade.py
Builds synthetic ledgers in temp dirs through the real
verdict_ledger API and checks, with hand-computed values:

  1. calibration buckets always carry their n (and thin
     flags); group n is the sum of bucket n;
  2. CLV math on hand-computed cases (ledger-sighting
     close, supplied close, negative CLV) and the per
     league/market aggregation (mean, beat-close share, n);
  3. thin sample -> tuning returns "no adjustment" WITH
     its reason;
  4. a real adjustment respects the sealed bounds, the
     cap never grows (monotone across repeated passes,
     floor respected), and the simulated after-error
     improves on an overconfident book;
  5. the adjustment record is written into the ledger and
     readable back through both read APIs;
  6. the restore switch returns the exact build-60
     weights, and the audited restore route does too.

Exits 0 when every check passes, 1 otherwise.
"""

import sys
import tempfile

import self_grade as sg
import verdict_ledger as vl

FAILURES = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name
          + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def mkt(event_id, market="moneyline", price=-110, sport="nfl"):
    return {"sport": sport, "fd_event_id": event_id,
            "fd_market_id": f"m{event_id}",
            "fd_selection_id": f"s{event_id}",
            "market": market, "side": "home", "line": None,
            "price": price,
            "market_time": "2026-11-15T18:00:00Z",
            "home": "Lions", "away": "Bears"}


# ------------------------------------------------------------------
# Ledger A: CLV by hand + buckets carry n
# ------------------------------------------------------------------
store_a = tempfile.mkdtemp(prefix="b61-check-a-")
# market 1: two sightings, -110 then -130; no explicit close
#   -> our -110, closing -130 (ledger_last_sighting),
#      clv = implied(-130) - implied(-110)
#          = 130/230 - 110/210 = 0.565217 - 0.523810 = +4.1408
vl.log_verdicts(store_a, "2026-11-12T10:00:00-05:00",
                [mkt(1, price=-110)],
                [{"p": 0.60, "verdict": "BET HERE"}], ["BET NOW"])
vl.log_verdicts(store_a, "2026-11-14T10:00:00-05:00",
                [mkt(1, price=-130)],
                [{"p": 0.62, "verdict": "BET HERE"}], ["BET NOW"])
# market 2: single sighting +120, supplied close +100
#   -> clv = 0.5 - 100/220 = +4.5455
vl.log_verdicts(store_a, "2026-11-12T11:00:00-05:00",
                [mkt(2, price=120)],
                [{"p": 0.50, "verdict": "BET HERE"}], ["BET NOW"])
# market 3 (spread): single sighting -130, supplied close -110
#   -> clv = 110/210 - 130/230 = -4.1408
vl.log_verdicts(store_a, "2026-11-12T12:00:00-05:00",
                [mkt(3, market="spread", price=-130)],
                [{"p": 0.58, "verdict": "BET HERE"}], ["BET NOW"])
res = vl.settle_outcomes(store_a, [
    {"key": vl.market_key(mkt(1)), "outcome": "won"},
    {"key": vl.market_key(mkt(2)), "outcome": "lost",
     "closing_price": 100},
    {"key": vl.market_key(mkt(3, market="spread")),
     "outcome": "won", "close_price": -110},
], "2026-11-16T01:00:00-05:00")
check("ledger A settles 3", res == {"settled": 3, "duplicates": 0,
                                    "unknown": 0}, str(res))

graded_a = vl.graded_outcomes(store_a)
by_market = {g["market"]: g for g in graded_a}
g1, g2, g3 = (by_market["moneyline"], None, None)
rows = {(g["market"], g["side"]): g for g in graded_a}
ml = [g for g in graded_a if g["market"] == "moneyline"]
sp = [g for g in graded_a if g["market"] == "spread"]
check("CLV hand case 1: ledger-sighting close +4.1408",
      abs(ml[0]["clv_pts"] - 4.1408) < 0.001
      and ml[0]["our_price"] == -110
      and ml[0]["closing_price"] == -130
      and ml[0]["closing_source"] == "ledger_last_sighting",
      str(ml[0]))
check("CLV hand case 2: supplied close +4.5455",
      abs(ml[1]["clv_pts"] - 4.5455) < 0.001
      and ml[1]["closing_source"] == "supplied", str(ml[1]))
check("CLV hand case 3: negative CLV -4.1408",
      abs(sp[0]["clv_pts"] + 4.1408) < 0.001, str(sp[0]))
check("clv_points() pure: -110 -> -130 is +4.1408, "
      "missing close is None",
      abs(sg.clv_points(-110, -130) - 4.1408) < 0.001
      and sg.clv_points(-110, None) is None)

clv = sg.clv_table(graded_a)
ml_group = [g for g in clv["groups"]
            if g["market"] == "moneyline"][0]
check("CLV aggregation: moneyline mean 4.3432, beat 1.0, n 2",
      abs(ml_group["mean_clv_pts"] - 4.3432) < 0.001
      and ml_group["beat_close_share"] == 1.0
      and ml_group["n"] == 2
      and ml_group["n_without_clv"] == 0, str(ml_group))

cal = sg.calibration_table(graded_a)
check("calibration: every bucket in every group carries n "
      "and a thin flag; group n == sum of bucket n",
      all(len(g["buckets"]) == 10
          and all("n" in b and "thin" in b for b in g["buckets"])
          and g["n"] == sum(b["n"] for b in g["buckets"])
          for g in cal["groups"])
      and cal["n"] == 3, str(cal["groups"]))
check("calibration: thin flags raised on thin samples",
      all(g["thin"] for g in cal["groups"])
      and all(b["thin"] for g in cal["groups"]
              for b in g["buckets"] if b["n"] > 0))

thin = sg.tune_league(store_a, "nfl", "2026-11-16T02:00:00-05:00")
check("thin sample -> no adjustment, reason surfaced",
      thin["action"] == "none"
      and "sample too thin" in thin["reason"]
      and str(sg.MIN_GRADED_SAMPLE) in thin["reason"]
      and vl.read_adjustments(store_a) == [], str(thin))

# ------------------------------------------------------------------
# Ledger B: 240 graded verdicts, stated 0.90, realized 0.50
# (overconfident) -> a bounded adjustment on the record
# ------------------------------------------------------------------
store_b = tempfile.mkdtemp(prefix="b61-check-b-")
markets, verdicts, layers, results = [], [], [], []
for i in range(240):
    m = mkt(1000 + i, price=-110)
    markets.append(m)
    verdicts.append({"p": 0.90, "verdict": "BET HERE"})
    layers.append("BET NOW")
    results.append({"key": vl.market_key(m),
                    "outcome": "won" if i % 2 == 0 else "lost"})
vl.log_verdicts(store_b, "2026-11-12T10:00:00-05:00",
                markets, verdicts, layers)
vl.settle_outcomes(store_b, results, "2026-11-16T01:00:00-05:00")

before = sg.current_weights(store_b, "nfl")
check("fresh league reads exact build-60 weights",
      before["weights"] == sg.BUILD60_WEIGHTS
      and before["cap"] == 3.0 and before["mode"] == "build60",
      str(before))

dec = sg.tune_league(store_b, "nfl", "2026-11-16T03:00:00-05:00")
check("overconfident book -> adjustment, cap shrinks one "
      "step, dominant weight damped one step",
      dec["action"] == "adjust"
      and dec["old_cap"] == 3.0 and dec["new_cap"] == 2.75
      and abs(dec["new_weights"]["form"] - 0.48) < 1e-9
      and abs(dec["new_weights"]["h2h"] - 0.22) < 1e-9
      and dec["sample_size"] == 240, str(dec))
check("simulated after-error improves on the before figure",
      dec["calibration_error_after"]
      < dec["calibration_error_before"],
      f"{dec['calibration_error_before']} -> "
      f"{dec['calibration_error_after']}")

records = vl.read_adjustments(store_b, "nfl")
check("adjustment record written to the ledger and readable",
      len(records) == 1
      and records[0]["kind"] == "adjustment"
      and records[0]["league"] == "nfl"
      and records[0]["old_weights"] == sg.BUILD60_WEIGHTS
      and records[0]["new_cap"] == 2.75
      and records[0]["sample_size"] == 240
      and records[0]["calibration_error_before"] is not None
      and records[0]["calibration_error_after"] is not None,
      str(records))
check("last_adjustments read API returns the same record",
      sg.last_adjustments(store_b, "nfl") == records)
cur = sg.current_weights(store_b, "nfl")
check("current_weights exposes tuned mode + record stamp",
      cur["mode"] == "tuned" and cur["cap"] == 2.75
      and cur["source"] == "2026-11-16T03:00:00-05:00", str(cur))

# repeated passes: bounds hold every step, cap monotone
caps = [cur["cap"]]
ok_bounds = True
final = None
for step in range(60):
    d = sg.tune_league(store_b, "nfl",
                       f"2026-11-17T{step:02d}:00:00-05:00")
    final = d
    w = sg.current_weights(store_b, "nfl")
    caps.append(w["cap"])
    for c, (lo, hi) in sg.WEIGHT_BOUNDS.items():
        ok_bounds = ok_bounds and lo <= w["weights"][c] <= hi
    ok_bounds = ok_bounds and sg.CAP_FLOOR <= w["cap"] <= 3.0
    if d["action"] == "none":
        break
check("repeated tuning: weights/cap inside sealed bounds "
      "at every step, cap never grows",
      ok_bounds and all(b <= a for a, b in zip(caps, caps[1:])),
      f"caps={caps}")
check("tuning stops at the bounds with the reason stated",
      final is not None and final["action"] == "none"
      and "bounds reached" in final["reason"], str(final))

# ------------------------------------------------------------------
# restore: switch + audited route
# ------------------------------------------------------------------
sg.set_force_build60(True)
try:
    pinned = sg.current_weights(store_b, "nfl")
    check("restore switch pins EXACT build-60 weights + mode",
          pinned["weights"] == {"form": 0.5, "venue": 0.3,
                                "h2h": 0.2}
          and pinned["cap"] == 3.0
          and pinned["mode"] == "build60-restored", str(pinned))
finally:
    sg.set_force_build60(False)
written = sg.restore_build60_weights(
    store_b, "2026-11-18T00:00:00-05:00", league="nfl")
after = sg.current_weights(store_b, "nfl")
check("audited restore writes a record and returns the "
      "league to exact build-60 weights",
      len(written) == 1
      and written[0]["new_weights"] == sg.BUILD60_WEIGHTS
      and written[0]["new_cap"] == 3.0
      and after["weights"] == sg.BUILD60_WEIGHTS
      and after["cap"] == 3.0
      and after["mode"] == "build60-restored",
      f"{written} / {after}")

summary = sg.league_summary(store_b, "nfl")
check("plain-words summary carries weights, n, calibration",
      "nfl" in summary and "240 graded" in summary
      and "form 0.5" in summary, summary)
report = sg.self_grade_report(store_b)
check("report bundle: weights/calibration/clv/summaries "
      "for the league",
      report["leagues"] == ["nfl"]
      and report["weights"]["nfl"]["cap"] == 3.0
      and report["calibration"]["n"] == 240
      and report["clv"]["n"] == 240
      and "nfl" in report["summaries"], str(report["leagues"]))

print()
if FAILURES:
    print(f"{len(FAILURES)} CHECK(S) FAILED: {FAILURES}")
    sys.exit(1)
print("ALL CHECKS PASSED")
