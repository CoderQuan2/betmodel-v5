"""Golden-property check for the Build 61 player layer.

    python tools/check_player_golden.py [--hash]

THE PROPERTY: with an empty player store, verdicts are
byte-identical to Build 60. The player layer reaches the
engine only through mkt["player_history"], which the
integrator's funnel fills from deep_history
.player_history_for() — and that funnel returns None on an
empty store, so no market ever carries the key.

This script proves it three ways on a fixture slate:
  1. HASH: it prices the fixture slate (an NFL moneyline, an
     NFL total, a priced player prop from the on-file
     gamelog cache, and an unresolvable player prop) and
     prints the sha256 of the canonical verdict JSON. Run
     against a Build 60 checkout (copy this script in), the
     hash must match the Build 61 hash exactly.
  2. EMPTY STORE: player_history_for() against a fresh
     empty directory returns None for every fixture player,
     and pricing the slate with the funnel's result (None —
     i.e. the key never set, and also explicitly set to
     None) yields verdicts identical to pricing it bare.
  3. LIVE SEAM: with a synthetic populated baseline the same
     prop's note gains the "player form:" provenance and its
     probability moves by at most the +/-3.0 pt cap — so the
     seam is proven live, not just inert.

Exit code 0 iff every check passes.
"""

import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import betmodel5
import deep_history

CTX = {"verified": True, "source": "golden-fixture",
       "pulled_at": "2026-11-28T00:00:00-05:00"}

FIXTURE_SLATE = [
    {"market": "moneyline", "sport": "nfl",
     "home": "Green Bay Packers", "away": "Dallas Cowboys",
     "side": "home", "price": -150, "other_price": 130},
    {"market": "totals", "sport": "nfl",
     "home": "Green Bay Packers", "away": "Dallas Cowboys",
     "side": "over", "line": 47.5, "price": -110,
     "other_price": -110},
    {"market": "player-props", "sport": "ncaaf",
     "home": "Tennessee Volunteers",
     "away": "Alabama Crimson Tide",
     "player": "DeSean Bishop", "stat": "rushingYards",
     "side": "over", "line": 94.5, "price": -110},
    {"market": "player-props", "sport": "nfl",
     "home": "Green Bay Packers", "away": "Dallas Cowboys",
     "player": "No Such Player", "stat": "passingYards",
     "side": "over", "line": 250.5, "price": -110},
]


def _canonical(verdicts):
    return json.dumps(verdicts, sort_keys=True,
                      separators=(",", ":"), default=str)


def _price(slate):
    return [betmodel5.run_checker(dict(mkt), dict(CTX))
            for mkt in slate]


def main(argv=None):
    bare = _price(FIXTURE_SLATE)
    blob = _canonical(bare)
    digest = hashlib.sha256(blob.encode()).hexdigest()
    print("fixture verdict sha256: {}".format(digest))
    if argv and "--hash" in argv:
        return 0

    ok = True

    # 2. Empty store: the funnel resolves nothing, and a
    # market carrying player_history=None prices identically
    # to the bare market.
    with tempfile.TemporaryDirectory() as td:
        for mkt in FIXTURE_SLATE:
            if mkt.get("player"):
                hist = deep_history.player_history_for(
                    td, "nfl", mkt["player"], mkt["stat"],
                    "2026-11-28")
                if hist is not None:
                    print("FAIL: empty store resolved {!r}".format(
                        mkt["player"]))
                    ok = False
        with_none = _price([dict(m, player_history=None)
                            for m in FIXTURE_SLATE])
        if _canonical(with_none) != blob:
            print("FAIL: player_history=None changed a verdict")
            ok = False
        else:
            print("empty store: funnel returns None; "
                  "player_history=None verdicts identical")

    # 3. Live seam: a populated baseline moves the priced
    # prop within the cap and stamps provenance.
    baseline = {"stat": "rushingYards", "games": 12,
                "season_mean": 80.0, "recent_mean": 110.0,
                "recent_games": 10, "home_mean": 105.0,
                "home_games": 6, "away_mean": 60.0,
                "away_games": 6, "league": "ncaaf",
                "athlete_id": "4921108", "name": "DeSean Bishop"}
    enriched = _price([dict(FIXTURE_SLATE[2],
                            player_history=baseline)])
    v0, v1 = bare[2], enriched[0]
    if "player form (rushingYards):" not in (v1.get("note") or ""):
        print("FAIL: enriched prop lacks player-form provenance")
        ok = False
    elif v1.get("p") is None or v0.get("p") is None \
            or abs(v1["p"] - v0["p"]) > 0.030001 \
            or v1["p"] == v0["p"]:
        print("FAIL: enriched prop shift out of bounds: "
              "{} -> {}".format(v0.get("p"), v1.get("p")))
        ok = False
    else:
        print("live seam: p {:.4f} -> {:.4f} (cap 3.0 pts), "
              "provenance stamped".format(v0["p"], v1["p"]))

    print("GOLDEN CHECK:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
