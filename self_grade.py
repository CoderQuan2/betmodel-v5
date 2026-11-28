"""Self-grading loop for Scare Bets (app module, BUILD 61).

The verdict ledger (verdict_ledger.py) remembers every
verdict the app issued and, since Build 60, the settled
result that joined it. This module is the loop that LEARNS
from that book — measurably, inside sealed bounds, and
with every move on the record:

  1. CALIBRATION MEASUREMENT — per league (the ledger's
     sport field) and per market type, the model's stated
     probabilities are bucketed against realized win
     frequency over graded (settled, decisive) outcomes.
     Every bucket carries its sample count n; a bucket
     under THIN_BUCKET_N is flagged "thin", never hidden,
     and empty buckets are returned with n=0. Each group
     also carries one overall calibration error figure
     (the n-weighted mean |stated - realized| over its
     non-empty buckets), the signed bias, and a Brier
     score.

  2. CLOSING-LINE VALUE — settle time already wrote
     our_price / closing_price / clv_pts onto each outcome
     record (see verdict_ledger._closing_fields). Here the
     graded book is aggregated per league / market: mean
     CLV in implied points, the share of verdicts that
     beat the close (clv_pts > 0), and n — plus the count
     of settled verdicts with NO closing price, so missing
     CLV is counted, never silently zero.

  3. SEALED-BOUNDS TUNING — the deep-history lean's
     weights (form / venue / head-to-head, build-60 values
     0.5 / 0.3 / 0.2, cap +/-3.0 pts, in
     betmodel5._history_shift) may be adjusted per league
     from graded outcomes ONLY, and only inside the bounds
     sealed below as constants. A league needs at least
     MIN_GRADED_SAMPLE graded decisive verdicts before ANY
     adjustment; below that the decision is "no adjustment"
     and the reason is returned in words (and, when a tune
     run is requested, that reason is what the caller gets
     — never silence).

  4. AUDITABILITY — every adjustment is written into the
     verdict ledger as its own record (kind "adjustment":
     date, league, old/new weights, old/new cap, sample
     size, calibration error before/after, reason). One
     switch — FORCE_BUILD60_WEIGHTS below, or
     set_force_build60(True) at runtime — restores the
     exact build-60 weights for every league, and
     current_weights() says which mode is active.

What the tuning rule is, honestly: the ledger does not
record which lean components fired on a given verdict, so
no per-component counterfactual exists in the graded book.
The rule below therefore tunes on the league's overall
calibration bias, in small sealed steps:

  * overconfident (bias > +BIAS_TOLERANCE: stated
    probabilities run hot against realized frequency):
    the cap shrinks one CAP_STEP (it may only ever stay
    or shrink — it NEVER grows, and never below
    CAP_FLOOR), and one WEIGHT_STEP transfers from the
    largest weight to the smallest (damping the dominant
    component toward an even mix);
  * underconfident (bias < -BIAS_TOLERANCE): one
    WEIGHT_STEP transfers from the smallest weight to the
    largest (sharpening the mix the record supports);
    the cap does not move;
  * within tolerance: no adjustment, reason stated.

The calibration error "after" an adjustment is a labelled
simulation, not a measurement: stored probabilities are
shrunk toward their market-implied probabilities by the
cap ratio when the cap moved (the lean's contribution
scales with the cap), and equal the "before" figure when
only weights moved (a weights-only change does not move
any stored probability). The basis rides in the decision
dict; the NEXT adjustment for the league is computed from
freshly graded outcomes, so a bad step is corrected by
the record, not compounded blindly.

Design law mirrors verdict_ledger.py: stdlib only,
standalone, pure functions over plain dicts wherever the
math lives (the *_table / compute_* functions take graded
entry lists — verdict_ledger.graded_outcomes() shape —
and never touch the filesystem), so the whole loop is
checkable on synthetic books (check_self_grade.py).
"""

import verdict_ledger

# ------------------------------------------------------------------
# sealed bounds — defined up front, changed only by a build
# ------------------------------------------------------------------

BUILD60_WEIGHTS = {"form": 0.5, "venue": 0.3, "h2h": 0.2}
BUILD60_CAP = 3.0

# Each weight stays within +/-0.15 of its build-60 value:
# wide enough for the record to actually move the mix,
# narrow enough that no component can be zeroed out or
# take over — every floor stays well above 0, so form,
# venue and head-to-head all keep a voice in the lean.
WEIGHT_BOUNDS = {"form": (0.35, 0.65),
                 "venue": (0.15, 0.45),
                 "h2h": (0.05, 0.35)}

# The cap may only stay or shrink, and by at most 1.0 pt
# total: a floor of 2.0 keeps the lean meaningful even
# after repeated overconfidence corrections.
CAP_FLOOR = 2.0
CAP_STEP = 0.25

# One tuning step moves exactly this much weight. Small on
# purpose: the loop re-reads the graded book each run, so
# correction is iterative, never a leap.
WEIGHT_STEP = 0.02

# A league needs at least this many graded DECISIVE
# verdicts (won/lost; pushes and voids settle without
# judging the call) before any adjustment. At 200, a
# bucket-level frequency carries a standard error under
# ~3.5 points — below that, calibration "signal" is mostly
# noise and the loop must say so instead of tuning on it.
MIN_GRADED_SAMPLE = 200

# Buckets (and CLV groups) under this n are flagged thin.
THIN_BUCKET_N = 30

# Signed-bias tolerance: |mean stated - realized| at or
# below this is treated as calibrated for tuning purposes.
BIAS_TOLERANCE = 0.02

# The one restore switch. Flip this constant (or call
# set_force_build60(True)) and current_weights() returns
# the exact build-60 weights for every league, mode
# "build60-restored", whatever the adjustment records say.
FORCE_BUILD60_WEIGHTS = False
_FORCE_BUILD60 = {"enabled": bool(FORCE_BUILD60_WEIGHTS)}

COMPONENTS = ("form", "venue", "h2h")
DECISIVE = ("won", "lost")


def set_force_build60(enabled):
    """The runtime restore switch: True pins every league
    to the exact build-60 weights (0.5 / 0.3 / 0.2, cap
    3.0); False returns to the tuned book. Returns the
    state now in force."""
    _FORCE_BUILD60["enabled"] = bool(enabled)
    return _FORCE_BUILD60["enabled"]


def force_build60_enabled():
    return bool(_FORCE_BUILD60["enabled"])


# ------------------------------------------------------------------
# primitives
# ------------------------------------------------------------------

def _decided(entries):
    return [e for e in entries or []
            if e.get("outcome") in DECISIVE
            and e.get("p") is not None]


def _group_key(e):
    return (e.get("league"), e.get("market"))


def calibration_error(buckets):
    """One figure from a bucket list: the n-weighted mean
    |mean_p - realized| over non-empty buckets. None when
    every bucket is empty."""
    num = den = 0.0
    for b in buckets or []:
        if b.get("n") and b.get("mean_p") is not None \
                and b.get("realized") is not None:
            num += b["n"] * abs(b["mean_p"] - b["realized"])
            den += b["n"]
    return round(num / den, 4) if den else None


def _buckets_for(decided):
    """Tenth-wide stated-probability buckets. EVERY bucket
    is returned, empty ones included, each with its n and
    its thin flag — no bucket without its sample count."""
    buckets = []
    for i in range(10):
        lo, hi = i / 10.0, (i + 1) / 10.0
        cell = [e for e in decided
                if lo <= e["p"] < hi or (i == 9 and e["p"] == 1.0)]
        if not cell:
            buckets.append({"lo": lo, "hi": hi, "n": 0,
                            "mean_p": None, "realized": None,
                            "thin": True})
            continue
        won = sum(1 for e in cell if e["outcome"] == "won")
        buckets.append({
            "lo": lo, "hi": hi, "n": len(cell),
            "mean_p": round(sum(e["p"] for e in cell)
                            / len(cell), 4),
            "realized": round(won / len(cell), 4),
            "thin": len(cell) < THIN_BUCKET_N,
        })
    return buckets


# ------------------------------------------------------------------
# 1. calibration measurement (pure)
# ------------------------------------------------------------------

def calibration_table(entries, league=None, market=None):
    """Stated-vs-realized calibration per league / market
    over graded entries (verdict_ledger.graded_outcomes()
    shape). Optional league / market filters narrow the
    book first. Returns:
      {"groups": [{"league", "market",
                   "n": decisive graded count,
                   "n_push", "n_void",
                   "mean_p", "realized", "bias" (mean_p -
                   realized, signed), "brier",
                   "calibration_error",
                   "thin" (n < THIN_BUCKET_N),
                   "buckets": [{lo, hi, n, mean_p, realized,
                                thin} x10]}],
       "n": total decisive graded entries in scope}
    Groups appear only for (league, market) pairs present
    in the book; inside a group no bucket is ever omitted
    or stripped of its n."""
    scoped = [e for e in entries or []
              if (league is None or e.get("league") == league)
              and (market is None or e.get("market") == market)]
    groups = {}
    for e in scoped:
        groups.setdefault(_group_key(e),
                          {"decided": [], "push": 0, "void": 0})
        g = groups[_group_key(e)]
        if e.get("outcome") in DECISIVE:
            if e.get("p") is not None:
                g["decided"].append(e)
        elif e.get("outcome") == "push":
            g["push"] += 1
        elif e.get("outcome") == "void":
            g["void"] += 1
    out = []
    total = 0
    for (lg, mk), g in sorted(groups.items(),
                              key=lambda kv: (str(kv[0][0]),
                                              str(kv[0][1]))):
        decided = g["decided"]
        total += len(decided)
        buckets = _buckets_for(decided)
        if decided:
            mean_p = sum(e["p"] for e in decided) / len(decided)
            realized = sum(1 for e in decided
                           if e["outcome"] == "won") / len(decided)
            brier = round(sum(
                (e["p"] - (1.0 if e["outcome"] == "won" else 0.0))
                ** 2 for e in decided) / len(decided), 4)
        else:
            mean_p = realized = brier = None
        out.append({
            "league": lg, "market": mk,
            "n": len(decided),
            "n_push": g["push"], "n_void": g["void"],
            "mean_p": (round(mean_p, 4)
                       if mean_p is not None else None),
            "realized": (round(realized, 4)
                         if realized is not None else None),
            "bias": (round(mean_p - realized, 4)
                     if mean_p is not None else None),
            "brier": brier,
            "calibration_error": calibration_error(buckets),
            "thin": len(decided) < THIN_BUCKET_N,
            "buckets": buckets,
        })
    return {"groups": out, "n": total}


def league_calibration(entries, league):
    """One league pooled across its markets — the figures
    the tuning rule reads. Same group shape as
    calibration_table's groups (market: None), computed
    over the league's decisive graded entries."""
    scoped = [e for e in entries or []
              if e.get("league") == league]
    decided = _decided(scoped)
    buckets = _buckets_for(decided)
    if decided:
        mean_p = sum(e["p"] for e in decided) / len(decided)
        realized = sum(1 for e in decided
                       if e["outcome"] == "won") / len(decided)
        bias = round(mean_p - realized, 4)
    else:
        mean_p = realized = bias = None
    return {"league": league, "market": None,
            "n": len(decided),
            "n_push": sum(1 for e in scoped
                          if e.get("outcome") == "push"),
            "n_void": sum(1 for e in scoped
                          if e.get("outcome") == "void"),
            "mean_p": (round(mean_p, 4)
                       if mean_p is not None else None),
            "realized": (round(realized, 4)
                         if realized is not None else None),
            "bias": bias,
            "calibration_error": calibration_error(buckets),
            "thin": len(decided) < THIN_BUCKET_N,
            "buckets": buckets}


# ------------------------------------------------------------------
# 2. closing-line value (pure)
# ------------------------------------------------------------------

def clv_points(our_price, closing_price):
    """CLV of one bet in implied points — delegates to the
    ledger's own function so the convention can never
    drift between the writer and the aggregator."""
    return verdict_ledger.clv_points(our_price, closing_price)


def clv_table(entries, league=None, market=None):
    """CLV aggregation per league / market over graded
    entries. A settled verdict counts toward n only when
    its outcome record carries a clv_pts (a closing price
    was recorded); settled verdicts without one are
    counted in "n_without_clv" — named, never folded into
    the mean as zero. Returns:
      {"groups": [{"league", "market", "n",
                   "n_without_clv", "mean_clv_pts",
                   "beat_close_share" (share with
                   clv_pts > 0), "thin"}],
       "n": total settled verdicts carrying a CLV}"""
    scoped = [e for e in entries or []
              if (league is None or e.get("league") == league)
              and (market is None or e.get("market") == market)]
    groups = {}
    for e in scoped:
        g = groups.setdefault(_group_key(e),
                              {"clvs": [], "without": 0})
        if e.get("clv_pts") is not None:
            g["clvs"].append(e["clv_pts"])
        else:
            g["without"] += 1
    out = []
    total = 0
    for (lg, mk), g in sorted(groups.items(),
                              key=lambda kv: (str(kv[0][0]),
                                              str(kv[0][1]))):
        clvs = g["clvs"]
        total += len(clvs)
        out.append({
            "league": lg, "market": mk,
            "n": len(clvs),
            "n_without_clv": g["without"],
            "mean_clv_pts": (round(sum(clvs) / len(clvs), 4)
                             if clvs else None),
            "beat_close_share": (
                round(sum(1 for c in clvs if c > 0) / len(clvs), 4)
                if clvs else None),
            "thin": len(clvs) < THIN_BUCKET_N,
        })
    return {"groups": out, "n": total}


def clv_coverage(entries):
    """Which market types the ledger's stored data can and
    cannot supply a closing price for, from the graded
    book itself: per market type, settled verdicts with /
    without a recorded close, and the sources seen.
    Markets whose verdicts were never priced (no price on
    any issuance) can never carry a ledger-sighting close —
    they appear here with n_with_clv 0 and are named in
    "unavailable_markets" rather than passed over."""
    per_market = {}
    for e in entries or []:
        slot = per_market.setdefault(
            e.get("market"),
            {"market": e.get("market"), "n_settled": 0,
             "n_with_clv": 0, "sources": {}})
        slot["n_settled"] += 1
        if e.get("clv_pts") is not None:
            slot["n_with_clv"] += 1
            src = e.get("closing_source") or "unknown"
            slot["sources"][src] = slot["sources"].get(src, 0) + 1
    markets = [per_market[k] for k in sorted(
        per_market, key=lambda k: str(k))]
    return {"markets": markets,
            "unavailable_markets": [m["market"] for m in markets
                                    if m["n_with_clv"] == 0]}


# ------------------------------------------------------------------
# 3. sealed-bounds tuning (pure decision + ledger write)
# ------------------------------------------------------------------

def _clamp_weights(weights):
    out = {}
    for c in COMPONENTS:
        lo, hi = WEIGHT_BOUNDS[c]
        out[c] = round(max(lo, min(hi, float(weights[c]))), 4)
    return out


def _transfer(weights, src, dst, step):
    """Move `step` of weight src -> dst, each side clamped
    to its sealed bound (a side already at its bound gives
    / takes only what the bound allows)."""
    out = dict(weights)
    give = min(step, out[src] - WEIGHT_BOUNDS[src][0])
    take_room = WEIGHT_BOUNDS[dst][1] - out[dst]
    move = max(0.0, min(give, take_room))
    out[src] = round(out[src] - move, 4)
    out[dst] = round(out[dst] + move, 4)
    return out, move


def _simulated_error_after(decided, old_cap, new_cap):
    """The labelled 'after' figure: when the cap shrank,
    each stored p is shrunk toward its market-implied
    probability (from its recorded price) by the cap
    ratio — the lean's contribution scales with the cap —
    and the bucket error is recomputed. Weights-only
    changes move no stored probability, so the figure
    equals the 'before' error. Returns (error, basis)."""
    if not decided:
        return None, "no graded entries to simulate on"
    if new_cap == old_cap:
        return (calibration_error(_buckets_for(decided)),
                "weights-only change: stored probabilities "
                "do not move, so the simulated error equals "
                "the before figure")
    ratio = new_cap / old_cap if old_cap else 1.0
    sim = []
    for e in decided:
        q = verdict_ledger.implied_prob(e.get("price"))
        p = e["p"] if q is None else q + (e["p"] - q) * ratio
        sim.append({**e, "p": max(0.0, min(1.0, p))})
    return (calibration_error(_buckets_for(sim)),
            "cap-shrink simulation: stored probabilities "
            "shrunk toward market-implied by the cap ratio "
            f"{ratio:.3f}")


def compute_adjustment(league, entries, current):
    """The pure tuning decision for one league. `entries`
    is the graded book (any league — filtered here);
    `current` is {"weights": {...}, "cap": float} as
    current_weights() returns it. Returns a decision dict:
      {"league", "action": "adjust" | "none", "reason",
       "old_weights", "new_weights", "old_cap", "new_cap",
       "sample_size" (the league's decisive graded n),
       "calibration_error_before",
       "calibration_error_after",
       "calibration_error_after_basis", "bias"}
    "none" decisions ALWAYS carry their reason in words —
    thin sample, within tolerance, or bounds reached —
    and new == old in that case. Nothing here writes."""
    weights = _clamp_weights(current.get("weights")
                             or BUILD60_WEIGHTS)
    cap = max(CAP_FLOOR, min(BUILD60_CAP,
                             float(current.get("cap",
                                               BUILD60_CAP))))
    cal = league_calibration(entries, league)
    decided = _decided([e for e in entries or []
                        if e.get("league") == league])
    base = {"league": league,
            "old_weights": dict(weights),
            "new_weights": dict(weights),
            "old_cap": cap, "new_cap": cap,
            "sample_size": cal["n"],
            "calibration_error_before": cal["calibration_error"],
            "calibration_error_after": cal["calibration_error"],
            "calibration_error_after_basis":
                "no adjustment: after equals before",
            "bias": cal["bias"]}
    if cal["n"] < MIN_GRADED_SAMPLE:
        return {**base, "action": "none",
                "reason": (f"sample too thin: {cal['n']} graded "
                           f"decisive verdicts for {league}, "
                           f"below the minimum "
                           f"{MIN_GRADED_SAMPLE} required "
                           f"before any adjustment")}
    bias = cal["bias"]
    if bias is None or abs(bias) <= BIAS_TOLERANCE:
        return {**base, "action": "none",
                "reason": (f"calibration within tolerance: "
                           f"signed bias {bias} inside "
                           f"+/-{BIAS_TOLERANCE} over "
                           f"{cal['n']} graded verdicts")}
    largest = max(COMPONENTS, key=lambda c: weights[c])
    smallest = min(COMPONENTS, key=lambda c: weights[c])
    if bias > 0:
        new_weights, moved = _transfer(weights, largest,
                                       smallest, WEIGHT_STEP)
        new_cap = max(CAP_FLOOR, round(cap - CAP_STEP, 4))
        direction = (f"overconfident (bias {bias:+}): cap "
                     f"{cap} -> {new_cap}, weight "
                     f"{largest} -> {smallest} by {moved}")
    else:
        new_weights, moved = _transfer(weights, smallest,
                                       largest, WEIGHT_STEP)
        new_cap = cap
        direction = (f"underconfident (bias {bias:+}): "
                     f"weight {smallest} -> {largest} "
                     f"by {moved}, cap unchanged at {cap}")
    if new_weights == weights and new_cap == cap:
        return {**base, "action": "none",
                "reason": (f"bounds reached: {direction} "
                           f"requested but every weight and "
                           f"the cap already sit at their "
                           f"sealed bounds")}
    after, basis = _simulated_error_after(decided, cap, new_cap)
    return {**base, "action": "adjust",
            "reason": direction,
            "new_weights": new_weights, "new_cap": new_cap,
            "calibration_error_after": after,
            "calibration_error_after_basis": basis}


# ------------------------------------------------------------------
# 4. read API for the UI integrator (store-backed)
# ------------------------------------------------------------------

def current_weights(store_dir, league):
    """The weights in force for one league:
      {"league", "weights": {"form","venue","h2h"},
       "cap": float,
       "mode": "build60" | "tuned" | "build60-restored",
       "source": "build-60 constants" | the "at" stamp of
       the adjustment record in force | "restore switch"}
    The latest adjustment record for the league wins; the
    restore switch overrides the whole book."""
    if force_build60_enabled():
        return {"league": league,
                "weights": dict(BUILD60_WEIGHTS),
                "cap": BUILD60_CAP,
                "mode": "build60-restored",
                "source": "restore switch"}
    records = verdict_ledger.read_adjustments(store_dir, league)
    if not records:
        return {"league": league,
                "weights": dict(BUILD60_WEIGHTS),
                "cap": BUILD60_CAP,
                "mode": "build60",
                "source": "build-60 constants"}
    last = records[-1]
    weights = _clamp_weights(last.get("new_weights")
                             or BUILD60_WEIGHTS)
    cap = max(CAP_FLOOR, min(BUILD60_CAP,
                             float(last.get("new_cap",
                                            BUILD60_CAP))))
    restored = (weights == BUILD60_WEIGHTS
                and cap == BUILD60_CAP
                and last.get("mode") == "restore")
    return {"league": league,
            "weights": weights,
            "cap": cap,
            "mode": "build60-restored" if restored else "tuned",
            "source": last.get("at")}


def restore_build60_weights(store_dir, at, league=None):
    """Restore the exact build-60 weights, on the record:
    writes an adjustment record per affected league
    carrying new_weights == BUILD60_WEIGHTS and
    new_cap == BUILD60_CAP, reason "restore". (The instant
    switch is set_force_build60 / FORCE_BUILD60_WEIGHTS;
    this is the durable, audited route — the records it
    writes are ordinary adjustment records, so the book
    shows exactly when the restore happened.) Leagues
    touched: the named league, or every league holding an
    adjustment record. Returns the records written."""
    if league is not None:
        leagues = [league]
    else:
        leagues = sorted({r.get("league") for r in
                          verdict_ledger.read_adjustments(
                              store_dir)
                          if r.get("league") is not None})
    written = []
    for lg in leagues:
        cur = current_weights(store_dir, lg)
        if cur["weights"] == BUILD60_WEIGHTS \
                and cur["cap"] == BUILD60_CAP \
                and not force_build60_enabled():
            continue
        rec = {"at": at, "league": lg,
               "old_weights": cur["weights"],
               "new_weights": dict(BUILD60_WEIGHTS),
               "old_cap": cur["cap"], "new_cap": BUILD60_CAP,
               "sample_size": len(_decided(
                   [e for e in
                    verdict_ledger.graded_outcomes(store_dir)
                    if e.get("league") == lg])),
               "calibration_error_before": None,
               "calibration_error_after": None,
               "reason": "restore: build-60 weights restored "
                         "by operator switch",
               "mode": "restore"}
        verdict_ledger.append_adjustment(store_dir, rec)
        written.append(rec)
    return written


def tune_league(store_dir, league, at):
    """One tuning pass for one league: compute the decision
    from the graded book and, on "adjust", write the audit
    record into the ledger. Returns the decision dict (on
    "adjust" it also carries "record": the record written;
    on "none" the surfaced "reason" is the whole answer —
    thin samples are reported, never silent)."""
    entries = verdict_ledger.graded_outcomes(store_dir)
    decision = compute_adjustment(
        league, entries, current_weights(store_dir, league))
    if decision["action"] == "adjust":
        rec = {"at": at, "league": league,
               "old_weights": decision["old_weights"],
               "new_weights": decision["new_weights"],
               "old_cap": decision["old_cap"],
               "new_cap": decision["new_cap"],
               "sample_size": decision["sample_size"],
               "calibration_error_before":
                   decision["calibration_error_before"],
               "calibration_error_after":
                   decision["calibration_error_after"],
               "reason": decision["reason"]}
        verdict_ledger.append_adjustment(store_dir, rec)
        decision = {**decision, "record": rec}
    return decision


def tune_all(store_dir, at):
    """Tune every league present in the graded book.
    Returns {league: decision} — including the "none"
    decisions and their reasons."""
    entries = verdict_ledger.graded_outcomes(store_dir)
    leagues = sorted({e.get("league") for e in entries
                      if e.get("league") is not None},
                     key=lambda s: str(s))
    return {lg: tune_league(store_dir, lg, at) for lg in leagues}


def last_adjustments(store_dir, league=None, limit=10):
    """The most recent adjustment records (newest last),
    optionally for one league. [] when none exist."""
    records = verdict_ledger.read_adjustments(store_dir, league)
    return records[-limit:] if limit else records


def league_summary(store_dir, league):
    """One plain-words summary string for a league: mode,
    weights in force, graded sample, calibration, CLV —
    every figure with its n, and the no-adjustment /
    no-data states said in words."""
    entries = verdict_ledger.graded_outcomes(store_dir)
    cur = current_weights(store_dir, league)
    cal = league_calibration(entries, league)
    clvs = [e["clv_pts"] for e in entries
            if e.get("league") == league
            and e.get("clv_pts") is not None]
    w = cur["weights"]
    parts = [f"{league}: weights form {w['form']}, venue "
             f"{w['venue']}, head-to-head {w['h2h']}, cap "
             f"+/-{cur['cap']} pts ({cur['mode']})"]
    if cal["n"] == 0:
        parts.append("no graded verdicts yet — nothing to "
                     "grade, weights stand at build 60")
        return "; ".join(parts) + "."
    parts.append(f"{cal['n']} graded decisive verdicts")
    if cal["calibration_error"] is not None:
        parts.append(f"calibration error "
                     f"{cal['calibration_error']} "
                     f"(bias {cal['bias']:+})")
    if cal["n"] < MIN_GRADED_SAMPLE:
        parts.append(f"sample below the "
                     f"{MIN_GRADED_SAMPLE}-verdict minimum — "
                     f"no tuning until it is reached")
    if clvs:
        mean_clv = round(sum(clvs) / len(clvs), 4)
        beat = round(sum(1 for c in clvs if c > 0)
                     / len(clvs), 4)
        parts.append(f"closing-line value {mean_clv:+} pts "
                     f"on {len(clvs)} settled verdicts, "
                     f"beat the close {beat:.0%} of the time")
    else:
        parts.append("no closing prices recorded yet — "
                     "closing-line value not measurable")
    return "; ".join(parts) + "."


def self_grade_report(store_dir):
    """The integrator's one-call bundle:
      {"leagues": sorted league names in the graded book,
       "weights": {league: current_weights(...)},
       "calibration": calibration_table(...) over all,
       "clv": clv_table(...) over all,
       "clv_coverage": clv_coverage(...),
       "adjustments": {league: last_adjustments(...)},
       "summaries": {league: league_summary(...)},
       "mode": "build60-restored" if the restore switch is
       on, else "book"}"""
    entries = verdict_ledger.graded_outcomes(store_dir)
    leagues = sorted({e.get("league") for e in entries
                      if e.get("league") is not None},
                     key=lambda s: str(s))
    return {
        "leagues": leagues,
        "weights": {lg: current_weights(store_dir, lg)
                    for lg in leagues},
        "calibration": calibration_table(entries),
        "clv": clv_table(entries),
        "clv_coverage": clv_coverage(entries),
        "adjustments": {lg: last_adjustments(store_dir, lg)
                        for lg in leagues},
        "summaries": {lg: league_summary(store_dir, lg)
                      for lg in leagues},
        "mode": ("build60-restored" if force_build60_enabled()
                 else "book"),
    }
