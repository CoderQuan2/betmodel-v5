#!/usr/bin/env python3
"""Scare Bets harness — headless checks for the shell (main.py)
against the shipped engine + evidence pack.

Fresh for v11 (the 10.4.1 harness was builder-ephemeral and is
not on disk; this file replaces it, it does not extend it).
Covers: module import + version strings, F1 bet naming (unit +
rendered card order), F2 ledger structure on the shipped pack,
F3 switcher/skeleton/animate wiring, F4 in-place toggles, the
Room Rule states (populated + not-bundled), F5 engine fixtures
(golden boundary is asserted in the engine's own ADDENDUM
v5.3; here: threshold constant, CLV/Kelly spot values), parse
and parlay math, solver math, finds distillation, navigation
to all five destinations, and the golden panel's honesty on a
slate with no golden bet.

Run:  python harness.py            (exit 0 = all checks pass)
"""
import asyncio
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

from PIL import Image as _PIL_Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

STORAGE = tempfile.mkdtemp(prefix="betfixii-harness-")
os.environ["FLET_APP_STORAGE_DATA"] = STORAGE
MENU = os.path.join(HERE, "data", "menu-fanduel-20261019-1232.json")
with open(MENU) as f:
    _rec = json.load(f)
with open(os.path.join(STORAGE, "Bet_Finder-last-pull.json"),
          "w") as f:
    json.dump(_rec, f)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}"
          + (f" — {detail}" if detail and not ok else ""))


class FakePage:
    """The probe-page convention: run_thread inline (workers
    complete synchronously), run_task EXECUTES coroutines to
    completion (build 31 — the board/finds renders are
    dispatched as coroutines; a fake that merely closes them
    would test nothing)."""

    def __init__(self):
        self.controls = []
        self.overlay = []
        self.navigation_bar = None
        self.services = []
        # BUILD 62: the viewport the app reads — main()
        # seeds its card-width tracker from page.width and
        # registers page.on_resized; tests drive both.
        self.width = 390
        self.on_resized = None
        self.title = None
        self.bgcolor = None
        self.theme_mode = None
        self.padding = None
        self.spacing = None
        self.scroll = None
        self.updates = 0
        self.task_errors = []
        self.scroll_calls = []

    def scroll_to(self, offset=None, duration=None, **kwargs):
        self.scroll_calls.append(
            {"offset": offset, "duration": duration})

    def add(self, *controls):
        self.controls.extend(controls)

    def update(self, *args, **kwargs):
        self.updates += 1

    def run_thread(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def run_task(self, fn, *args, **kwargs):
        # Execute the coroutine to completion on a fresh
        # loop. Exceptions inside a driven coroutine are
        # recorded in task_errors, never raised at the call
        # site — a real run_task schedules the task; the
        # scheduler never sees the task's exception.
        out = fn(*args, **kwargs)
        if asyncio.iscoroutine(out):
            errs = self.__dict__.setdefault("task_errors", [])
            try:
                asyncio.get_running_loop()
                nested = True
            except RuntimeError:
                nested = False
            if nested:
                # A loop is already running on this thread
                # (a driven coroutine dispatched again):
                # drive this one on a helper thread's loop
                # and wait — still completion-before-return.
                def _drive():
                    lp = asyncio.new_event_loop()
                    try:
                        lp.run_until_complete(out)
                    except Exception as ex:  # noqa: BLE001
                        errs.append(ex)
                    finally:
                        lp.close()
                _t = threading.Thread(target=_drive)
                _t.start()
                _t.join()
            else:
                lp = asyncio.new_event_loop()
                try:
                    lp.run_until_complete(out)
                except Exception as ex:  # noqa: BLE001
                    errs.append(ex)
                finally:
                    lp.close()
        return None


def walk(ctrl, depth=0):
    yield ctrl
    if depth > 14:
        return
    for attr in ("controls", "content"):
        v = getattr(ctrl, attr, None)
        if isinstance(v, (list, tuple)):
            for c in v:
                yield from walk(c, depth + 1)
        elif v is not None and not isinstance(
                v, (str, int, float, bool)):
            yield from walk(v, depth + 1)


def _span_text(span):
    """A span's full text: its own text plus every nested
    span's, in order (spans can nest)."""
    t = getattr(span, "text", None) or ""
    for sub in getattr(span, "spans", None) or []:
        t += _span_text(sub)
    return t


def texts(ctrl):
    """Visible text of a subtree. For an ft.Text, ONE string
    is yielded — its value plus the concatenation of all its
    span texts in order (span-awareness added in v12.7 for
    the typographic card, kept in v12.8: it is purely
    additive — value-only Texts, including every row of
    BetFi 11's card, yield exactly their value)."""
    out = []
    for c in walk(ctrl):
        if type(c).__name__ == "Text":
            s = getattr(c, "value", None) or ""
            for span in getattr(c, "spans", None) or []:
                s += _span_text(span)
            if s:
                out.append(s)
            continue
        v = getattr(c, "value", None)
        if isinstance(v, str) and v:
            out.append(v)
    return out


def main():
    import flet as ft
    import main as app
    import betmodel5 as b5

    # ---------- identity ----------
    # build 62 re-pin (was 13.6.0 / build 61): the build-62
    # release unification intentionally moved the release
    # identity to 13.7.0 / build 62 — the checks still pin
    # the EXACT strings, only the pinned values moved.
    check("APP_VERSION is 13.7.0", app.APP_VERSION == "13.7.0")
    check("BUILD_NUMBER is 62", app.BUILD_NUMBER == 62)
    check("DISPLAY_NAME is Scare Bets",
          app.DISPLAY_NAME == "Scare Bets")
    check("PUBLIC_NAME is Scare_Bets",
          app.PUBLIC_NAME == "Scare_Bets")
    check("INTERNAL_ID unchanged (storage carries over)",
          app.INTERNAL_ID == "Bet_Finder")
    check("engine is v5.4", b5.ENGINE_VERSION == "5.4")
    check("GOLDEN threshold constant is +2.0 (F5a)",
          b5.GOLDEN_THRESHOLD_PTS == 2.0)
    lab_engine = os.path.join(HERE, "..", "..", "scripts",
                              "betmodel5.py")
    if os.path.exists(lab_engine):
        h = lambda p: hashlib.md5(open(p, "rb").read()).hexdigest()
        check("one-engine law: clone engine == lab engine",
              h(os.path.join(HERE, "betmodel5.py")) == h(lab_engine))

    # ---------- F1 naming (unit) ----------
    ml = {"sport": "nfl", "market": "moneyline", "side": "home",
          "home": "DET", "away": "GB", "price": -150}
    check("fd name: NFL moneyline is 'Moneyline'",
          app.fd_market_name(ml) == "Moneyline")
    check("fd name: NFL spread is 'Point Spread'",
          app.fd_market_name({**ml, "market": "spread"})
          == "Point Spread")
    check("fd name: NFL total is 'Total Points'",
          app.fd_market_name({**ml, "market": "totals"})
          == "Total Points")
    soc = {"sport": "soccer", "market": "moneyline",
           "side": "draw", "home": "Arsenal", "away": "Chelsea",
           "price": 240}
    check("fd name: soccer moneyline is 'Moneyline (3-way)'",
          app.fd_market_name(soc) == "Moneyline (3-way)")
    check("selection: soccer draw reads 'Draw'",
          app.selection_words(soc) == "Draw")
    tot = {"sport": "nfl", "market": "totals", "side": "over",
           "line": 47.5, "home": "DET", "away": "GB",
           "price": -110}
    check("selection: total reads 'Over 47.5 total points'",
          app.selection_words(tot) == "Over 47.5 total points")
    spr = {"sport": "nfl", "market": "spread", "side": "home",
           "line": -3.5, "home": "DET", "away": "GB",
           "price": -110}
    check("selection: spread names the full team + signed line",
          app.selection_words(spr) == "Detroit Lions −3.5")
    prop = {"sport": "nfl", "market": "player-props",
            "player": "Jared Goff", "stat": "passingYards",
            "side": "over", "line": 249.5, "home": "DET",
            "away": "GB", "price": -114}
    nm = app.bet_name(prop)
    check("F1: a prop leads with the player",
          nm["headline"] == "Jared Goff")
    check("F1: prop selection is plain words",
          nm["selection"] == "Over 249.5 passing yards")
    check("F1: slip label carries selection + price + market",
          nm["slip_label"].startswith("Over 249.5 passing yards")
          and "(-114)" in nm["slip_label"])
    check("F1: FanDuel path is a navigation path",
          nm["fd_path"].startswith("FanDuel → American football")
          and "Player Props" in nm["fd_path"])
    nm_ml = app.bet_name(ml)
    check("F1: a moneyline leads with the market name",
          nm_ml["headline"] == "Moneyline"
          and nm_ml["selection"] == "Detroit Lions")
    check("skeletons render (F3)", len(app.skeleton_cards()) == 3)

    # clipboard copy must never raise (F1)
    try:
        app.bind_clipboard(None)
        ev = SimpleNamespace(
            page=FakePage(),
            control=SimpleNamespace(icon=None, update=lambda: None))
        app._copy_label(ev, "Detroit Lions (-150) · Moneyline")
        clip_ok = True
    except Exception:
        clip_ok = False
    check("copy-label handler is safe without a service", clip_ok)

    # ---------- F5 engine spot fixtures ----------
    check("CLV fixture: -110 into -130 close = +4.14 pts",
          abs(b5.clv_points(-110, -130) - 4.14) < 0.01)
    k = b5.kelly_advice(0.60, -110, bankroll=1000)
    check("Kelly fixture: p .60 @ -110 advises 2.0u / $20",
          k["state"] == "ADVISORY"
          and abs(k["stake_units"] - 2.0) < 1e-6
          and abs(k["stake_dollars"] - 20.0) < 1e-6)
    rep = b5.clv_report([_rec])
    check("CLV on the shipped pull: insufficient snapshots, "
          "honestly", rep["drift"]["markets_tracked"] == 0
          and rep["drift"]["markets_seen"] > 300)

    # ---------- parse / parlay / solver math ----------
    p1 = app.parse_slip_text("Lions -3.5 (-110)")
    check("parse: spread line reads",
          p1 and p1["market"] == "spread" and p1["line"] == -3.5)
    p2 = app.parse_slip_text("garbage text with no bet")
    check("parse: garbage is refused, not guessed", p2 is None)
    leg_a = ({"sport": "nfl", "market": "moneyline",
              "side": "home", "home": "DET", "away": "GB",
              "price": -110},
             {"state": "PRICED", "p": 0.6, "grade": "B"})
    leg_b = ({"sport": "nfl", "market": "moneyline",
              "side": "home", "home": "KC", "away": "BUF",
              "price": -110},
             {"state": "PRICED", "p": 0.6, "grade": "A"})
    comb = app.parlay_combine([leg_a, leg_b])
    check("parlay: two -110 legs combine to +264",
          comb["american"] == 264
          and abs(comb["model_p"] - 0.36) < 1e-9)
    check("parlay: combined grade caps at the weakest leg",
          comb["grade"] == "B")
    comb_sg = app.parlay_combine([leg_a, leg_a])
    check("parlay: same-game is stamped, not priced",
          comb_sg["same_game"] is True)
    check("solver: profit target sizes the stake",
          abs(app.solver_stake_for_profit(100, -110) - 110.0)
          < 1e-6)
    hg = app.solver_hedge(100, -110, 120)
    check("solver: hedge math returns the other side",
          abs(hg["hedge_stake"] - 86.78) < 0.01
          and "guaranteed" in hg)

    # ---------- boot the app on the shipped pull ----------
    page = FakePage()
    app.main(page)
    check("app boots headless", len(page.controls) >= 2)
    check("a clipboard service is registered (F1)",
          any(type(s).__name__ == "Clipboard"
              for s in page.services))
    switcher = page.controls[1]
    check("top-level view host is an AnimatedSwitcher (F3)",
          type(switcher).__name__ == "AnimatedSwitcher"
          and switcher.duration == 260)
    board = switcher.content
    board_sw = [c for c in walk(board)
                if type(c).__name__ == "AnimatedSwitcher"]
    check("board segment host is an AnimatedSwitcher (F3)",
          len(board_sw) == 1)
    cards_view = board_sw[0].content
    # startup state, asserted BEFORE anything drives it:
    # Show opens on All markets (v12.12 — v12.4–v12.11 opened
    # on Golden bets), the sport view on All sports, the pull
    # chooser on the persisted sport — and the board carries
    # NO switches at all (the switch wall is gone).
    _dds0 = [c for c in walk(cards_view)
             if type(c).__name__ == "Dropdown"]
    _show_dd0 = next(
        d for d in _dds0
        if [o.key for o in d.options]
        == [k for k, _t in app.SHOW_MODES])
    _sv_dd0 = next(
        d for d in _dds0
        if [o.key for o in d.options]
        == ["all", "nfl", "ncaaf"])
    check("v12.12 re-pin (was v12.4): startup state — Show = "
          "All markets, Board shows = All sports, nothing "
          "toggled on",
          _show_dd0.value == "all"
          and _sv_dd0.value == "all")
    check("v12.4: the board renders zero switches (the switch "
          "wall is gone)",
          not any(type(c).__name__ == "Switch"
                  for c in walk(board)))
    # The card assertions below were written against the
    # Golden-bets startup view (v12.4): they drive Show to
    # All markets through the dropdown. Under the v12.12
    # default the board already opens there — the drive is
    # now a no-op safeguard; the dropdown IS the filter.
    _show_dd0.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))
    all_texts = texts(cards_view)
    # v12.11 re-home: cards are drawn images now — the board
    # renders market cards when its list holds
    # GestureDetectors whose images decode at the ImageBoard
    # row geometry.
    _dets0 = [c for c in walk(cards_view)
              if type(c).__name__ == "GestureDetector"]
    check("board renders market cards",
          bool(_dets0) and all(
              _PIL_Image.open(io.BytesIO(
                  c.content.src)).size == (1170, 177)
              for c in _dets0))
    card = _dets0[0]
    # F1 order is measured on the card's line plan (the
    # readable form of the expanded drawing): the market /
    # selection headline prints above the FanDuel path, and
    # the path itself is carried. The plan's market is
    # identified by byte-matching the collapsed draw.
    _m0 = _v0 = None
    for _mm, _vv in zip(_rec["markets"], b5.run_slate(_rec)):
        if app._card_png_collapsed(
                _mm, _vv, app.market_edge_pts(_mm, _vv)
                ) == card.content.src:
            _m0, _v0 = _mm, _vv
            break
    _plan0 = app._card_line_plan(
        _m0, _v0, _rec, app.game_quotes(_rec["markets"]),
        edge_pts=app.market_edge_pts(_m0, _v0),
        lane_ctx=app.lane_contexts(_rec["markets"]))
    _i_path = next(i for i, t in enumerate(_plan0)
                   if t.startswith("Find it:"))
    check("F1 order: market/selection print above the FD path",
          _i_path > 0 and any(
              h in _plan0[i]
              for i in range(_i_path)
              for h in ("Moneyline", "Point Spread",
                        "Total Points")))
    check("F1: card carries a FanDuel navigation path",
          any("FanDuel \u2192 " in t for t in _plan0))
    check("v12.4 re-pin (was F3 first-render animation): a "
          "filter re-render does not replay entrances \u2014 cards "
          "arrive static; the animated first render is pinned "
          "on the fresh-boot Price Slate path in v12.1 below",
          getattr(card, "opacity", 1) == 1
          and getattr(card, "animate_opacity", None) is None)

    # v12.11 re-home (the v12.8 widget-construction pins are
    # retired with the widget card system): the card's
    # structure is the drawing itself, and its depth is the
    # four sections in order, whose anatomy leads with the
    # verdict line and carries state + calibration tag.
    _secs0 = app._depth_sections(
        _m0, _v0, _rec, app.game_quotes(_rec["markets"]),
        edge_pts=app.market_edge_pts(_m0, _v0),
        lane_ctx=app.lane_contexts(_rec["markets"]))
    check("v12.31: card depth is the five sections "
          "(PRICE ANATOMY / THE MATHEMATICS / SCALE / "
          "COHERENCE / PROVENANCE)",
          [t for t, _ls in _secs0]
          == ["PRICE ANATOMY", "THE MATHEMATICS", "SCALE",
              "COHERENCE", "PROVENANCE"],
          f"sections={[t for t, _ls in _secs0]}")
    # v12.31 (build 52): the mathematics section carries the
    # engine's stamped projection — fair odds, the ladder-basis
    # pessimistic edge, and the proof chain — and the BET NOW
    # predicate keys on the engine's ladder-basis stamp
    _math_secs = dict(_secs0).get("THE MATHEMATICS", [])
    check("v12.31 mathematics: stamped projection prints "
          "(fair odds + ladder-basis pessimistic edge + proof)",
          any("true odds" in ln for ln in _math_secs)
          and any("proof:" in ln for ln in _math_secs)
          and (_v0.get("pess_edge_pts") is None
               or any("pessimistic" in ln for ln in _math_secs)))
    check("v12.31 bet-now: verdict stamps agree with the "
          "ladder basis and the app predicate follows them",
          all((v.get("bet_now") is None
               or v["bet_now"] == (v.get("pess_edge_pts") is not None
                                   and v["pess_edge_pts"] > 0))
              for v in b5.run_slate(_rec))
          and app.bet_now(_v0) == bool(_v0.get("bet_now")))
    # ---------- v13.0 stocks + options (WATCH-only) ----------
    import math as _math
    _S, _T, _SIG = 100.0, 30 / 365, 0.35
    _synth = []
    _k = 70.0
    while _k <= 130.0:
        _px = b5.bs_price(_S, _k, _T, 0.04, _SIG, "call", 0.0)
        _synth.append({"strike": _k,
                       "call": {"bid": _px * 0.995,
                                "ask": _px * 1.005},
                       "put": {"bid": 0.0, "ask": 0.0}})
        _k += 2.5
    check("v13 engine: IV round-trips and the implied "
          "distribution is a clean survival curve",
          abs(b5.implied_vol(
              b5.bs_price(_S, 100.0, _T, 0.04, _SIG, "call", 0.0),
              _S, 100.0, _T)[0] - _SIG) < 0.02
          and (lambda d: (
              list(d["prob_above"].values())
              == sorted(d["prob_above"].values(), reverse=True)
              and all(0.0 <= p <= 1.0
                      for p in d["prob_above"].values())
              and 0.35 < d["prob_above"][100.0] < 0.60
              and d["expected_move"] > 0))(
              b5.implied_distribution(
                  _synth, _S, expiry="2026-11-29",
                  asof="2026-10-30")))
    check("v13 lanes: registry truth in the engine — S1/S5 "
          "FAILED-EXAM, S2/S3/S4 NOT-BUILT",
          {k: v["status"] for k, v in b5.STOCK_LANES.items()}
          == {"S1": "FAILED-EXAM", "S2": "NOT-BUILT",
              "S3": "NOT-BUILT", "S4": "NOT-BUILT",
              "S5": "FAILED-EXAM"})
    _qv = b5.stock_quote_view(
        {"quote": {"symbol": "TST", "primary": {"last": 100.0},
                   "source": "Nasdaq API"},
         "history": {"bars": [{"close": 100.0}] * 80},
         "chain": {}})
    _gv = b5.option_grid_view(
        {"expiry": "2026-11-29", "contracts": _synth}, _S,
        asof="2026-10-30")
    check("v13 views: WATCH-only — no model probability, no "
          "INVEST/SELL anywhere in the shaped output",
          _qv["action"] == "WATCH"
          and "INVEST" not in str(_qv) and "SELL" not in str(_qv)
          and "INVEST" not in str(_gv) and "SELL-" not in str(_gv)
          and all(a == "WATCH" for a in
                  [c.get("action") for c in _gv.get("cells", [])]
                  if a is not None))
    # ---------- v13.1 FanDuel one-tap link box ----------
    def _fd_runner(name, sid, price, handicap=None):
        r = {"runnerName": name, "selectionId": sid,
             "winRunnerOdds": {"americanDisplayOdds":
                               {"americanOddsInt": price}}}
        if handicap is not None:
            r["handicap"] = handicap
        return r
    _fd_page = {"attachments": {
        "events": {"36236119": {
            "eventId": 36236119,
            "name": "Buffalo Bills @ Kansas City Chiefs",
            "competitionId": 1}},
        "markets": {
            "a": {"eventId": 36236119, "marketName": "Moneyline",
                  "marketStatus": "OPEN", "marketId": "726.111",
                  "runners": [_fd_runner("Buffalo Bills", 101, 120),
                              _fd_runner("Kansas City Chiefs", 102,
                                         -140)]},
            "b": {"eventId": 36236119, "marketName": "Spread",
                  "marketStatus": "OPEN", "marketId": "726.112",
                  "runners": [_fd_runner("Buffalo Bills", 103, -110,
                                         2.5),
                              _fd_runner("Kansas City Chiefs", 104,
                                         -110, -2.5)]},
            "c": {"eventId": 36236119,
                  "marketName": "Total Points",
                  "marketStatus": "OPEN", "marketId": "726.113",
                  "runners": [_fd_runner("Over", 105, -110, 47.5),
                              _fd_runner("Under", 106, -110, 47.5)]}},
        "competitions": {}}}
    _fd_slate, _inv, _ng, _rt = b5.fd_parse_sport_page(
        _fd_page, "nfl")
    check("v13.1 fdlink parser: every runner-derived slate "
          "entry carries its runner's fd_selection_id",
          len(_fd_slate) >= 5
          and all(e.get("fd_selection_id") is not None
                  for e in _fd_slate)
          and next(e for e in _fd_slate
                   if e["market"] == "moneyline"
                   and e["side"] == "home")["fd_selection_id"] == 102
          and next(e for e in _fd_slate
                   if e["market"] == "totals")["fd_selection_id"]
          == 105)
    check("v13.1 fdlink url: the exact QuickSlip URL from both "
          "ids, None without either, link states distinguished",
          app.fanduel_bet_url({"fd_market_id": "726.111",
                               "fd_selection_id": 102})
          == "https://sportsbook.fanduel.com/addToBetslip"
             "?marketId=726.111&selectionId=102"
          and app.fanduel_bet_url({"fd_market_id": "726.111"})
          is None
          and app.fanduel_bet_url({"fd_selection_id": 102}) is None
          and app.fanduel_link_state({"fd_market_id": "726.111",
                                      "fd_selection_id": 102})
          == "armed"
          and app.fanduel_link_state({"fd_market_id": "726.111"})
          == "predates-link-ids")
    _fd_mkt = {"sport": "nfl", "home": "KC", "away": "BUF",
               "market": "moneyline", "side": "home", "price": -110,
               "fd_event_id": 36236119, "fd_market_id": "726.111",
               "fd_selection_id": 102}
    _fd_vrd = {"bet_now": True, "state": "PRICED", "p": 0.6,
               "verdict": "BET HERE", "grade": "B"}
    app._CARD_DETAILS_OPEN.add(app._card_key(_fd_mkt))
    _fd_chip = app.bet_now_chip_for(_fd_mkt, _fd_vrd)
    _fd_texts = [c.value for c in walk(_fd_chip)
                 if isinstance(c, ft.Text)]
    _fd_tap = next(c for c in walk(_fd_chip)
                   if getattr(c, "on_click", None) is not None)
    _fd_opened = []
    app.bind_card_hooks(open_url=_fd_opened.append)
    _fd_tap.on_click(None)
    _fd_mkt2 = {k: v for k, v in _fd_mkt.items()
                if k != "fd_selection_id"}
    app._CARD_DETAILS_OPEN.add(app._card_key(_fd_mkt2))
    _fd_chip2 = app.bet_now_chip_for(_fd_mkt2, _fd_vrd)
    _fd_texts2 = [c.value for c in walk(_fd_chip2)
                  if isinstance(c, ft.Text)]
    _fd_tap2 = next(c for c in walk(_fd_chip2)
                    if getattr(c, "on_click", None) is not None)
    _fd_tap2.on_click(None)
    app._CARD_DETAILS_OPEN.discard(app._card_key(_fd_mkt))
    app._CARD_DETAILS_OPEN.discard(app._card_key(_fd_mkt2))
    check("v13.1 fdlink box: expanded bet_now card returns the "
          "flashing link box — tap delivers the exact URL, the "
          "id-less market shows pull-again and launches nothing",
          _fd_chip is not None
          and any("OPEN THIS BET ON FANDUEL" in t
                  for t in _fd_texts)
          and _fd_opened
          == ["https://sportsbook.fanduel.com/addToBetslip"
              "?marketId=726.111&selectionId=102"]
          and any("pull the menu again" in t for t in _fd_texts2))
    _fd_vals = [app._pulse_value("betnow", t / 20.0)
                for t in range(65)]
    check("v13.1 fdlink pulse: betnow key breathes 0.45..1.0 "
          "on a 1.6 s period",
          app.PULSE_PERIODS.get("betnow") == 1.6
          and min(_fd_vals) >= 0.44 and max(_fd_vals) <= 1.01
          and max(_fd_vals) - min(_fd_vals) > 0.4)
    _fd_secs = app._depth_sections(_fd_mkt, _fd_vrd, _rec, {})
    check("v13.1 fdlink provenance: the depth PROVENANCE "
          "prints the FanDuel selection id the market carries",
          any("FanDuel selection id: 102" in ln
              for title, lines in _fd_secs
              if title == "PROVENANCE" for ln in lines))
    check("v12.8: 11's anatomy leads with the verdict line "
          "and carries state + calibration tag",
          any(ln.startswith("state:")
              for ln in _secs0[0][1])
          and any(ln.startswith("calibration tag:")
                  for ln in _secs0[0][1]))

    # finds segment: the golden panel is honest on this slate
    seg = next(c for c in walk(board)
               if type(c).__name__ == "SegmentedButton")
    seg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"finds"})))
    finds_texts = texts(board_sw[0].content)
    check("golden panel honest: no GOLDEN on this pull, "
          "printed as such",
          any("No golden bets on this pull" in t
              for t in finds_texts))
    seg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"all"})))

    # v12.4 re-pin (was F4: the toggle row survives
    # re-renders): there is no toggle row anymore — the two
    # filter dropdowns are static band controls that survive
    # re-renders as the same objects, and still no switch
    # appears anywhere on the board.
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=2)))   # Lab
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=0)))   # Board
    _dds0b = [c for c in walk(cards_view)
              if type(c).__name__ == "Dropdown"]
    _show_dd0b = next(
        d for d in _dds0b
        if [o.key for o in d.options]
        == [k for k, _t in app.SHOW_MODES])
    _sv_dd0b = next(
        d for d in _dds0b
        if [o.key for o in d.options]
        == ["all", "nfl", "ncaaf"])
    check("v12.4: filter dropdowns survive re-renders (same "
          "objects), board still switch-free",
          _show_dd0b is _show_dd0 and _sv_dd0b is _sv_dd0
          and not any(type(c).__name__ == "Switch"
                      for c in walk(board)))

    # ---------- Lab: ledger structure on the shipped pack ----
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=2)))
    lab = switcher.content
    lt = texts(lab)
    check("Lab is populated from the bundled pack (Room Rule)",
          any("LAB CARD" in t for t in lt)
          and not any("record not bundled" in t for t in lt))
    check("F2: ledger column header prints",
          all(any(t == h for t in lt)
              for h in ("DATE", "BET", "ODDS", "GRADE",
                        "RESULT", "P/L")))
    check("F2: Pilot Book header carries its own totals",
          any("PILOT BOOK" in t for t in lt)
          and any("Closed line" in t for t in lt))
    check("F2: books are never merged (the sentence stands)",
          any("never added together" in t for t in lt))
    check("F2: pilot tickets render as ledger rows",
          any("Florida" in t for t in lt)
          and any(t == "WON" for t in lt)
          and any(t == "PENDING" for t in lt))
    check("F2: Lab Card aggregate row is not pill-washed",
          any("Clean Saturday Slate" in t for t in lt)
          and any(t == "3-3" for t in lt))
    check("F2: result pills exist for settled states",
          any(type(c).__name__ == "Container"
              and getattr(c, "bgcolor", None) == "#065F46"
              for c in walk(lab)))
    check("F5b: CLV section prints its honest state",
          any("CLV & DRIFT" in t for t in lt)
          and any("insufficient snapshots" in t for t in lt))
    check("lane ledger renders zebra rows",
          any("nfl-ml" in t for t in lt))

    # ---------- Slip / Stage / More destinations ----------
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=1)))
    slip = switcher.content
    slip_sw = [c for c in walk(slip)
               if type(c).__name__ == "AnimatedSwitcher"]
    check("slip tool host is an AnimatedSwitcher (F3)",
          len(slip_sw) == 1)
    seg2 = next(c for c in walk(slip)
                if type(c).__name__ == "SegmentedButton")
    seg2.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"parlay"})))
    pt = texts(slip_sw[0].content)
    check("parlay face carries the bankroll field (F5b)",
          any("Bankroll" in t for t in pt)
          or any("Bankroll" in (getattr(c, "label", "") or "")
                 for c in walk(slip_sw[0].content)))
    check("parlay empty state is honest",
          any("No legs yet" in t for t in pt))
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=3)))
    stage_texts = texts(switcher.content)
    check("3D stage renders the instrument library",
          any("instrument" in t.lower() for t in stage_texts))
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=4)))
    more_texts = texts(switcher.content)
    check("More renders; the header carries Scare Bets / v5.4",
          len(switcher.content.controls) >= 5
          and any("Scare Bets" in t
                  for t in texts(page.controls[0]))
          and any("v5.4" in t
                  for t in texts(page.controls[0])))

    # Room Rule strings in the source (all three UI surfaces)
    src = open(os.path.join(HERE, "main.py")).read()
    check("Room Rule phrase present in source",
          src.count("record not bundled") >= 3,
          f"count={src.count('record not bundled')}")

    # ---------- the not-bundled state (Room Rule failure) ----
    import shutil
    empty_dir = tempfile.mkdtemp(prefix="betfi11-nopack-")
    # warm engine caches, but NO lab_export.json anywhere:
    # the Room Rule's failure state, reached honestly
    shutil.copytree(os.path.join(HERE, "data"), empty_dir,
                    dirs_exist_ok=True)
    os.remove(os.path.join(empty_dir, "lab_export.json"))
    saved = (app.BUNDLED_DATA_DIR, b5.DATA)
    app.BUNDLED_DATA_DIR = empty_dir
    b5.DATA = empty_dir
    try:
        page2 = FakePage()
        app.main(page2)
        sw2 = page2.controls[1]
        page2.navigation_bar.on_change(SimpleNamespace(
            control=SimpleNamespace(selected_index=2)))
        lt2 = texts(sw2.content)
        check("no pack anywhere: Lab prints 'record not "
              "bundled', never a 0-0",
              any("not bundled" in t.lower() for t in lt2)
              and not any("LAB CARD" in t for t in lt2))
    finally:
        app.BUNDLED_DATA_DIR, b5.DATA = saved

    # ---------- v12 / BetFi Xii ----------
    reg = b5.universal_registry()
    leagues = {(e["sport"], e["league"]) for e in reg}
    check("Xii registry: soccer/epl registered",
          ("soccer", "epl") in leagues)
    check("Xii registry: serie a registered (leagues file)",
          ("soccer", "serie-a") in leagues,
          f"leagues={sorted(leagues)}")
    check("Xii registry: backtest carried verbatim",
          any(e["league"] == "epl"
              and (e["backtest"] or {}).get("brier3") == 0.6302
              for e in reg))
    cov = b5.universal_coverage([
        {"sport": "soccer", "home": "Inter", "away": "Fiorentina",
         "market": "moneyline", "side": "home", "price": -145},
        {"sport": "soccer", "home": "Inter", "away": "FC Nowhere",
         "market": "moneyline", "side": "home", "price": -145},
        {"sport": "nfl", "home": "DET", "away": "GB",
         "market": "moneyline", "side": "home", "price": -150},
        {"sport": "nfl", "home": "DET", "away": "GB",
         "market": "totals", "side": "over", "line": 47.5,
         "price": -110},
        {"sport": "nhl", "home": "Boston Bruins",
         "away": "Toronto Maple Leafs", "market": "totals",
         "side": "over", "line": 5.5, "price": -110},
        {"sport": "mlb", "home": "DET", "away": "NYY",
         "market": "moneyline", "side": "home", "price": -110}])
    soc_cov = next(c for c in cov if c["sport"] == "soccer"
                   and c["bet_type"] == "moneyline")
    mlb_cov = next(c for c in cov if c["sport"] == "mlb")
    nfl_ml = next(c for c in cov if c["sport"] == "nfl"
                  and c["bet_type"] == "moneyline")
    nfl_tot = next(c for c in cov if c["sport"] == "nfl"
                   and c["bet_type"] == "totals")
    nhl_tot = next(c for c in cov if c["sport"] == "nhl"
                   and c["bet_type"] == "totals")
    check("Xii coverage: Serie A fixture is PRICED-capable",
          soc_cov["priced_capable"] == 1
          and soc_cov["league"] == "serie-a")
    check("Xii coverage: missing fit is named per bet type",
          any("team not in the soccer fit: FC Nowhere" in m
              for m in soc_cov["missing"]))
    check("R2 coverage: MLB moneyline is PRICED-capable off "
          "the fitted lane (v5-mlb.json, walk-forward passed)",
          mlb_cov["priced_capable"] == 1
          and ("mlb", "mlb") in leagues,
          f"mlb_cov={mlb_cov}")
    # R5 DISCLOSURE: this check asserted NFL totals stamps
    # "no totals distribution". R5 wired the totals lanes
    # (the fitted distributions, Glow's fits) into this tree
    # for straight AND alt totals, so the truth flipped:
    # NFL totals is now PRICED-capable in coverage too, and
    # the check asserts the new truth.
    check("R5 coverage: bet-type grain — NFL moneyline AND "
          "NFL totals both PRICED-capable (totals lane wired)",
          nfl_ml["priced_capable"] == 1
          and nfl_tot["priced_capable"] == 1,
          f"nfl_tot={nfl_tot}")
    # ---------- R2 (fix-guy): pull expansion + NFL spreads ----------
    inv = b5.sport_inventory()
    check("R2 inventory: all 17 tree sports pulled (NOT-PULLED "
          "bucket closed)",
          len(inv) == 17 and all(r["pulled"] for r in inv),
          f"unpulled={[r['name'] for r in inv if not r['pulled']]}")
    cov2 = b5.universal_coverage([
        {"sport": "golf", "home": "A Player", "away": "B Player",
         "market": "moneyline", "side": "home", "price": -110},
        {"sport": "boxing", "home": "Fighter A", "away": "Fighter B",
         "market": "moneyline", "side": "home", "price": -110}])
    # R5 DISCLOSURE: the R2 wording expected the bare
    # "no checker registered for" reason. R4 deliberately
    # replaced that bare reason for golf/boxing with NAMED
    # source terminals in both layers (BoxRec/DataGolf
    # gated), so the stale expectation failed on R4's own
    # design; the check now asserts the current truth —
    # named terminals, never NOT-PULLED rows.
    check("R2/R4 coverage: pulled-but-unchecked sports stamp "
          "their named source terminals, never NOT-PULLED rows",
          all(c["unpriced"] == 1 and any(
              "source" in m for m in c["missing"]) for c in cov2
              if c["bet_type"] == "moneyline")
          and not any(c.get("not_pulled") for c in cov2))
    # ---------- R3 (fix-guy): head-to-head lanes ----------
    check("R3 registry: tennis tours + mma registered",
          ("tennis", "atp") in leagues
          and ("tennis", "wta") in leagues
          and ("mma", "ufc") in leagues,
          f"leagues={sorted(leagues)}")
    _tp, _ti = b5.engine_price("tennis", "moneyline",
                               "Novak Djokovic", "Carlos Alcaraz",
                               side="home")
    check("R3 tennis: ATP moneyline prices off the fitted Elo",
          _tp is not None and 0 < _tp < 1
          and "Tennis Elo lane (ATP" in _ti.get("detail", ""),
          f"p={_tp} info={_ti}")
    _wp, _wi = b5.engine_price("tennis", "moneyline",
                               "Iga Swiatek", "Aryna Sabalenka",
                               side="home")
    check("R3 tennis: WTA moneyline prices (archive name form "
          "resolved)", _wp is not None and 0 < _wp < 1
          and "WTA" in _wi.get("detail", ""), f"p={_wp}")
    _np, _ni = b5.engine_price("tennis", "moneyline",
                               "A Player", "B Player", side="home")
    check("R3 tennis: unknown player names themselves",
          _np is None and "player not in the tennis fit" in _ni,
          f"{_np} {_ni}")
    _mp, _mi = b5.engine_price("mma", "moneyline",
                               "Charles Oliveira", "Diego Lopes",
                               side="home")
    check("R3 mma: lane prices off the passed refit "
          "(attempt 2: Brier 0.2438 vs naive 0.2441, n=9091; "
          "attempt 1's 0.2454 vs 0.2451 failure is history)",
          _mp is not None and 0 < _mp < 1
          and "0.2438" in _mi.get("detail", "")
          and "0.2441" in _mi.get("detail", ""),
          f"{_mp} {_mi}")
    cov3 = b5.universal_coverage([
        {"sport": "tennis", "home": "Novak Djokovic",
         "away": "Carlos Alcaraz", "market": "moneyline",
         "side": "home", "price": -110},
        {"sport": "mma", "home": "Charles Oliveira",
         "away": "Diego Lopes", "market": "moneyline",
         "side": "home", "price": -110},
        {"sport": "table-tennis", "home": "A B", "away": "C D",
         "market": "moneyline", "side": "home", "price": -110}])
    _tc = next(c for c in cov3 if c["sport"] == "tennis")
    _mc = next(c for c in cov3 if c["sport"] == "mma")
    _ttc = next(c for c in cov3 if c["sport"] == "table-tennis")
    check("R3 coverage: tennis capable, mma capable (refit "
          "passed), table tennis still named-unchecked "
          "(checker == coverage)",
          _tc["priced_capable"] == 1
          and _mc["priced_capable"] == 1
          and _mc["unpriced"] == 0
          and any("no checker registered for table-tennis" in m
                  for m in _ttc["missing"]),
          f"ten={_tc} mma={_mc} tt={_ttc}")
    check("R3 preservation: R1 CFB spread value byte-identical "
          "(Georgia -6.5 home)",
          abs(b5.engine_price("ncaaf", "spread", "Georgia",
                              "Alabama", side="home", line=-6.5)[0]
              - 0.5456033345497181) < 1e-12)
    check("R3 preservation: R2 MLB price byte-identical "
          "(Dodgers v Jays home)",
          abs(b5.engine_price("mlb", "moneyline",
                              "Los Angeles Dodgers",
                              "Toronto Blue Jays", side="home")[0]
              - 0.5215733330511455) < 1e-12)
    # ---------- R4 (fix-guy): team-sport remainder ----------
    check("R4 registry: cricket lanes + rugby + f1 registered",
          ("cricket", "t20i_m") in leagues
          and ("cricket", "test_m") in leagues
          and ("rugby-union", "npc") in leagues
          and ("rugby-league", "intl_m") in leagues
          and ("motorsport", "f1") in leagues,
          f"leagues={sorted(leagues)}")
    _cp, _ci = b5.engine_price(
        "cricket", "moneyline", "New Zealand", "India",
        side="home", competition="International Twenty20 Matches")
    check("R4 cricket: T20I moneyline prices off the fitted Elo",
          _cp is not None and 0 < _cp < 1
          and "t20i_m" in _ci.get("detail", ""), f"p={_cp}")
    _dp, _di = b5.engine_price(
        "cricket", "moneyline", "South Africa", "Australia",
        side="draw", competition="Test Matches")
    _test_blk = (b5.load_cricket().get("lanes") or {})["test_m"]
    check("R4 cricket: the Test Draw runner prices from the "
          "lane's fitted draw rate",
          _dp is not None
          and abs(_dp - _test_blk["draw_rate"]) < 1e-9,
          f"p={_dp} rate={_test_blk.get('draw_rate')}")
    _lp, _li = b5.engine_price(
        "cricket", "moneyline", "Denmark", "Papua New Guinea",
        side="home",
        competition="ICC Cricket World Cup Challenge League")
    _lista_blk = (b5.load_cricket().get("lanes") or {})["lista_m"]
    check("R4 cricket: Challenge League lane prices off the "
          "passed refit (attempt 2: Brier 0.1903 vs naive "
          "0.2253, n=127; the FAILED-EXAM stamp is retired)",
          _lp is not None and 0 < _lp < 1
          and _lista_blk["backtest"]["brier"] < _lista_blk[
              "backtest"]["naive_brier"], f"p={_lp}")
    _rp, _ri = b5.engine_price(
        "rugby-union", "spread", "Canterbury", "Northland",
        side="home", line=-6.5, competition="New Zealand - NPC")
    check("R4 rugby union: NPC spread prices off the margin map",
          _rp is not None and 0 < _rp < 1
          and "margin map" in _ri.get("detail", ""), f"p={_rp}")
    _gp, _gi = b5.engine_price(
        "rugby-league", "moneyline", "Australia", "Fiji",
        side="home", competition="World Cup - Men")
    check("R4 rugby league: international men's lane ships "
          "FAILED-EXAM with attempt 2's numbers (does not "
          "price)",
          _gp is None and "FAILED-EXAM" in _gi
          and "0.2332" in _gi and "192" in _gi, f"{_gi}")
    _fp, _fi = b5.engine_price(
        "rugby-league", "moneyline", "Australia", "New Zealand",
        side="home", competition="World Cup - Women")
    check("R4 rugby league: international women's lane prices "
          "off the passed refit (attempt 2: Brier 0.2327 vs "
          "naive 0.2363, n=111)",
          _fp is not None and 0 < _fp < 1
          and "intl_f" in _fi.get("detail", ""), f"p={_fp}")
    _bp, _bi = b5.engine_price("boxing", "moneyline", "Alvarez",
                               "Mbilli", side="home")
    check("R4 boxing: named source terminal (BoxRec gated), "
          "no toy-data Elo",
          _bp is None and "BoxRec" in _bi and "403" in _bi,
          f"{_bi}")
    # R4 competition truth: checker and coverage print the SAME
    # competition stamp for WNBA/NBL markets filed under "nba".
    _ctxv = {"verified": True}
    _wn = {"sport": "nba", "home": "Golden State Valkyries",
           "away": "Atlanta Dream", "market": "moneyline",
           "side": "home", "price": 120}
    _wn_chk = b5.run_checker(_wn, _ctxv)
    _wn_cov = next(c for c in b5.universal_coverage([_wn])
                   if c["sport"] == "nba")
    _wp_chk = b5.run_checker(
        {**_wn, "market": "player-props",
         "player": "Kayla Thornton", "stat": "points",
         "side": "over", "line": 12.5}, _ctxv)
    _nbl = {"sport": "nba", "home": "Cairns Taipans",
            "away": "New Zealand Breakers",
            "market": "team-props", "team": "home",
            "side": "over", "line": 85.5, "price": -110}
    _nbl_chk = b5.run_checker(_nbl, _ctxv)
    _nbl_cov = next(c for c in b5.universal_coverage([_nbl])
                    if c["sport"] == "nba")
    check("R4 competition truth: WNBA moneyline prices in "
          "BOTH layers (Build I lane), WNBA prop + NBL team "
          "total still name their real competitions",
          _wn_chk["state"] == "PRICED"
          and "WNBA" in _wn_chk["note"]
          and _wn_cov["priced_capable"] == 1
          and _wn_cov["missing"] == []
          and "WNBA" in _wp_chk["note"]
          and "NBL (Australia)" in _nbl_chk["note"]
          and any("NBL (Australia)" in m
                  for m in _nbl_cov["missing"]),
          f"{_wn_chk['note']} || {_nbl_chk['note']}")
    # Layer agreement on competition-scoped aliases (Build O
    # audit flag on Build D): the Fortaleza FC fixture prices in
    # the checker via SOCCER_SCOPED_NAME_ALIASES, so coverage
    # must count it capable too — not "teams split".
    _fz = {"sport": "soccer", "home": "Fortaleza FC",
           "away": "Deportivo Cali", "market": "moneyline",
           "side": "home", "price": -110,
           "competition": "Colombian Primera A"}
    _fz_chk = b5.run_checker(_fz, _ctxv)
    _fz_cov = next(c for c in b5.universal_coverage([_fz])
                   if c["sport"] == "soccer")
    check("R4 layer agreement: scoped-alias fixture (Fortaleza "
          "FC, Colombian Primera A) prices in BOTH layers",
          _fz_chk["state"] == "PRICED"
          and _fz_cov["priced_capable"] == 1
          and _fz_cov["missing"] == [],
          f"{_fz_chk['state']} || {_fz_cov['missing']}")
    # R4 MLB alignment: checker state == coverage priced_capable
    # on codes, full names, a spread, and an NPB fixture — the
    # shared mlb_lane_gate/mlb_membership make them agree.
    _mlb_cases = [
        {"sport": "mlb", "home": "DET", "away": "NYY",
         "market": "moneyline", "side": "home", "price": 120},
        {"sport": "mlb", "home": "Detroit Tigers",
         "away": "New York Yankees", "market": "moneyline",
         "side": "home", "price": 120},
        {"sport": "mlb", "home": "Detroit Tigers",
         "away": "New York Yankees", "market": "spread",
         "side": "home", "line": 1.5, "price": 120},
        {"sport": "mlb", "home": "Yokohama Dena Baystars",
         "away": "Fukuoka Hawks", "market": "moneyline",
         "side": "home", "price": 152}]
    _agree = True
    _npb_named = True
    for _m in _mlb_cases:
        _st = b5.run_checker(_m, _ctxv)["state"]
        _cell = next(c for c in b5.universal_coverage([_m])
                     if c["sport"] == "mlb")
        if (_st == "PRICED") != (_cell["priced_capable"] == 1):
            _agree = False
    _npb_chk = b5.run_checker(_mlb_cases[3], _ctxv)
    _npb_cov = next(c for c in b5.universal_coverage(
        [_mlb_cases[3]]) if c["sport"] == "mlb")
    _npb_named = ("NPB (Japan)" in _npb_chk["note"]
                  and any("NPB (Japan)" in m
                          for m in _npb_cov["missing"]))
    check("R4 MLB alignment: checker and coverage agree on "
          "every case (shared resolver), NPB named in both",
          _agree and _npb_named, f"agree={_agree}")
    # R4 athlete index: a non-legacy player resolves + prices
    # from the bundled cache layout (the pack the seeder ships).
    _old_cache = b5.CACHE
    b5.CACHE = os.path.join(HERE, "data", "cache")
    b5._FIT_CACHE.clear()
    try:
        _series = b5.gamelog_series_cached("Jalen Green",
                                           "points")
        _band = b5.prop_band("Jalen Green", "points", 19.5,
                             "over")
        _idx_ok = len(_series) >= 10 and _band is not None
    except Exception as _e:  # noqa: BLE001
        _idx_ok = False
        _series, _band = [], str(_e)
    finally:
        b5.CACHE = _old_cache
        b5._FIT_CACHE.clear()
    check("R4 props: non-legacy player (Jalen Green) resolves "
          "via the athlete index and prices from the cache",
          _idx_ok, f"series={len(_series) if isinstance(_series, list) else _series}")
    _fut = b5.run_checker(
        {"sport": "golf", "home": "Butterfield Bermuda "
         "Championship", "away": "Group A", "market": "futures",
         "side": "home", "price": None}, _ctxv)
    _f1f = b5.run_checker(
        {"sport": "motorsport", "home": "United States Grand "
         "Prix", "away": "Race Winner", "market": "futures",
         "side": "home", "price": None}, _ctxv)
    check("R4 futures terminals: golf names the gated source, "
          "F1 names its FAILED-EXAM",
          "DataGolf" in _fut["note"]
          and "FAILED-EXAM" in _f1f["note"]
          and "2.5036" in _f1f["note"],
          f"{_fut['note'][:60]} || {_f1f['note'][:60]}")
    # ---------- R5 (fix-guy): alt lines, segments, F1 refit,
    # soccer outrights ----------
    _alt_a = b5.run_checker(
        {"sport": "nfl", "home": "GB", "away": "DAL",
         "market": "spread", "side": "home", "line": -3.5,
         "price": -110}, _ctxv)
    _alt_b = b5.run_checker(
        {"sport": "nfl", "home": "GB", "away": "DAL",
         "market": "alt-spread", "side": "home", "line": -3.5,
         "price": -110}, _ctxv)
    _alt_c = b5.run_checker(
        {"sport": "nfl", "home": "GB", "away": "DAL",
         "market": "totals", "side": "over", "line": 47.5,
         "price": -110}, _ctxv)
    _alt_d = b5.run_checker(
        {"sport": "nfl", "home": "GB", "away": "DAL",
         "market": "alt-total", "side": "over", "line": 47.5,
         "price": -110}, _ctxv)
    check("R5 alt parity: at the main line the alt form's "
          "price equals the straight form's exactly (spread "
          "and total)",
          _alt_a["state"] == _alt_b["state"] == "PRICED"
          and abs(_alt_a["p"] - _alt_b["p"]) <= 1e-9
          and _alt_c["state"] == _alt_d["state"] == "PRICED"
          and abs(_alt_c["p"] - _alt_d["p"]) <= 1e-9,
          f"{_alt_a['p']} vs {_alt_b['p']}; "
          f"{_alt_c['p']} vs {_alt_d['p']}")
    _nhl_alt = b5.run_checker(
        {"sport": "nhl", "home": "EDM", "away": "COL",
         "market": "alt-total", "side": "over", "line": 6.5,
         "price": -110}, _ctxv)
    check("R5 totals: NHL alt-total stamps the lane's "
          "FAILED-EXAM with its numbers (never prices)",
          _nhl_alt["state"] == "UNPRICED"
          and "FAILED-EXAM" in _nhl_alt["note"]
          and "0.2626" in _nhl_alt["note"],
          f"{_nhl_alt['note'][:80]}")
    _seg_nfl = b5.run_checker(
        {"sport": "nfl", "home": "GB", "away": "DAL",
         "market": "segment", "segment": "1st half"}, _ctxv)
    _seg_ll = b5.run_checker(
        {"sport": "soccer", "home": "Real Madrid",
         "away": "Getafe", "market": "segment",
         "segment": "1st half", "side": "over", "line": 1.5,
         "price": -110}, _ctxv)
    _seg_epl = b5.run_checker(
        {"sport": "soccer", "home": "LIV", "away": "ARS",
         "market": "segment", "segment": "1st half",
         "side": "over", "line": 1.5, "price": -110}, _ctxv)
    check("R5 segments: NFL 1H stamps FAILED-EXAM with its "
          "numbers; La Liga 1H prices off the half-share "
          "grid; EPL 1H total stamps FAILED-EXAM",
          _seg_nfl["state"] == "UNPRICED"
          and "FAILED-EXAM" in _seg_nfl["note"]
          and "7.461" in _seg_nfl["note"]
          and _seg_ll["state"] == "PRICED"
          and _seg_epl["state"] == "UNPRICED"
          and "FAILED-EXAM" in _seg_epl["note"],
          f"{_seg_nfl['note'][:60]} || {_seg_ll['state']} || "
          f"{_seg_epl['note'][:60]}")
    _out = b5.run_checker(
        {"sport": "soccer", "home": "Arsenal", "away": "x",
         "market": "futures", "competition": "Premier League",
         "runner": "Arsenal", "price": 250}, _ctxv)
    _out_doc = b5.load_outrights() or {}
    _ars = ((_out_doc.get("leagues") or {}).get("epl")
            or {}).get("shares", {}).get("ARS")
    check("R5 futures: an EPL outright selection prices at "
          "the simulated title share on file",
          _out["state"] == "PRICED" and _ars is not None
          and abs(_out["p"] - _ars) < 1e-9,
          f"{_out['state']} p={_out['p']} file={_ars}")
    check("R5 futures: the F1 stamp chain carries BOTH "
          "attempts' numbers (terminal FAILED-EXAM)",
          "2.5036" in _f1f["note"] and "2.2126" in _f1f["note"]
          and "TERMINAL" in _f1f["note"],
          f"{_f1f['note'][:100]}")
    _epl_reg = next(e for e in reg if e["sport"] == "soccer"
                    and e["league"] == "epl")
    _nba_reg = next(e for e in reg if e["sport"] == "nba")
    check("R5 registry: EPL futures PRICED-capable (pilot "
          "PASS), NBA segment FAILED-EXAM with numbers",
          "PRICED-capable" in _epl_reg["bet_types"].get(
              "futures", "")
          and "FAILED-EXAM" in _nba_reg["bet_types"].get(
              "segment", ""),
          f"{_epl_reg['bet_types'].get('futures')}")
    # ---------- R6 (fix-guy): per-form soccer 1H, NCAAF +
    # quarter segment exams, per-league outrights, tennis
    # futures FORM TERMINAL ----------
    _seg_epl_res = b5.run_checker(
        {"sport": "soccer", "home": "LIV", "away": "ARS",
         "market": "segment", "segment": "1st half",
         "side": "home", "price": -110}, _ctxv)
    _seg_sa_res = b5.run_checker(
        {"sport": "soccer", "home": "Inter",
         "away": "Fiorentina", "market": "segment",
         "segment": "1st half", "side": "home",
         "price": -110}, _ctxv)
    check("R6 segments: soccer 1H prices PER FORM — EPL + "
          "Serie A 1H results price (their results passed), "
          "EPL 1H total still stamps FAILED-EXAM quoting "
          "both forms' numbers",
          _seg_epl_res["state"] == "PRICED"
          and _seg_sa_res["state"] == "PRICED"
          and _seg_epl["state"] == "UNPRICED"
          and "per-form" in _seg_epl["note"]
          and "0.2302" in _seg_epl["note"]
          and "0.6378" in _seg_epl["note"],
          f"{_seg_epl_res['state']} / {_seg_sa_res['state']} "
          f"|| {_seg_epl['note'][:80]}")
    _seg_q = {}
    for _sp, _sg, _nn in (("nba", "1st quarter", "n=2519"),
                          ("nfl", "1st quarter", "n=512")):
        _seg_q[_sp] = b5.run_checker(
            {"sport": _sp,
             "home": "GB" if _sp == "nfl" else "Boston Celtics",
             "away": "DAL" if _sp == "nfl" else "New York Knicks",
             "market": "segment", "segment": _sg,
             "side": "home", "price": -110}, _ctxv)
    _seg_cfb = b5.run_checker(
        {"sport": "ncaaf", "home": "Georgia", "away": "Alabama",
         "market": "segment", "segment": "1st half",
         "side": "home", "price": -110}, _ctxv)
    check("R6 segments: NBA/NFL 1Q + NCAAF 1H are EXAMINED "
          "cells (FAILED-EXAM with walk-forward numbers, "
          "never 'not fitted')",
          all(v["state"] == "UNPRICED"
              and "FAILED-EXAM" in v["note"]
              for v in _seg_q.values())
          and "n=2519" in _seg_q["nba"]["note"]
          and "n=512" in _seg_q["nfl"]["note"]
          and _seg_cfb["state"] == "UNPRICED"
          and "FAILED-EXAM" in _seg_cfb["note"]
          and "n=1778" in _seg_cfb["note"]
          and "1878" in _seg_cfb["note"],
          f"{_seg_q['nba']['note'][:60]} || "
          f"{_seg_cfb['note'][:60]}")
    _tf = b5.run_checker(
        {"sport": "tennis", "home": "ATP Finals 2026",
         "away": "Tournament Winner", "market": "futures",
         "price": None}, _ctxv)
    check("R6 futures: tennis tournament winners are FORM "
          "TERMINAL (draw-dependent; no raw-Elo shortcut)",
          _tf["state"] == "UNPRICED"
          and "FORM TERMINAL" in _tf["note"]
          and "draw-aware tournament simulator" in _tf["note"],
          f"{_tf['note'][:80]}")
    _out6 = b5.load_outrights() or {}
    _lg6 = _out6.get("leagues") or {}
    _ok6, _det6 = True, []
    for _key, _lg in sorted(_lg6.items()):
        _ex = _lg.get("exam") or {}
        _shares = _lg.get("shares") or {}
        if _ex.get("verdict") == "PASS" and _shares:
            _code = max(_shares, key=_shares.get)
            _nm = (_lg.get("names") or {}).get(_code, _code)
            _comp = {"epl": "Premier League",
                     "la-liga": "La Liga",
                     "bundesliga": "Bundesliga",
                     "serie-a": "Serie A",
                     "ligue-1": "Ligue 1",
                     "mls": "Major League Soccer",
                     "championship": "EFL Championship",
                     "serie-b": "Serie B",
                     "la-liga-2": "La Liga 2",
                     "bundesliga-2": "2. Bundesliga",
                     "ligue-2": "Ligue 2"}[_key]
            _v = b5.run_checker(
                {"sport": "soccer", "home": _nm, "away": "x",
                 "market": "futures", "competition": _comp,
                 "runner": _nm, "price": 500}, _ctxv)
            _good = (_v["state"] == "PRICED"
                     and abs(_v["p"] - _shares[_code]) < 1e-9)
            _det6.append(f"{_key}:{'P' if _good else 'X'}")
            _ok6 = _ok6 and _good
        elif _ex:
            _comp = {"epl": "Premier League",
                     "la-liga": "La Liga",
                     "bundesliga": "Bundesliga",
                     "serie-a": "Serie A",
                     "ligue-1": "Ligue 1",
                     "mls": "Major League Soccer",
                     "championship": "EFL Championship",
                     "serie-b": "Serie B",
                     "la-liga-2": "La Liga 2",
                     "bundesliga-2": "2. Bundesliga",
                     "ligue-2": "Ligue 2"}[_key]
            _v = b5.run_checker(
                {"sport": "soccer", "home": "x", "away": "x",
                 "market": "futures", "competition": _comp,
                 "runner": "x", "price": 500}, _ctxv)
            _good = (_v["state"] == "UNPRICED"
                     and "FAILED-EXAM" in _v["note"]
                     and str(_ex.get("mean_brier_model"))
                     in _v["note"])
            _det6.append(f"{_key}:{'F' if _good else 'X'}")
            _ok6 = _ok6 and _good
    check("R6 futures: per-league outright exams — every "
          "passing league prices its runners at the file "
          "shares, every failing league stamps its own "
          "numbers", _ok6 and len(_det6) >= 5,
          " ".join(_det6))
    _cfb_reg = next(e for e in reg if e["sport"] == "ncaaf")
    check("R6 registry: NCAAF segment reads its exam; EPL "
          "segment reads per-form",
          "FAILED-EXAM" in _cfb_reg["bet_types"].get(
              "segment", "")
          and "1H RESULT" in _epl_reg["bet_types"].get(
              "segment", ""),
          f"{_cfb_reg['bet_types'].get('segment')}")
    _p, _info = b5.engine_price("nfl", "spread", "MIN", "SF",
                                side="home", line=-3.5)
    check("R2 NFL spreads: an off-slate fixture prices from the "
          "ratings-derived fair (validated map)",
          _p is not None and "derived" in _info.get("detail", ""),
          f"p={_p} info={_info}")
    check("R2 menus: per-game menu refresh is wired into the "
          "pull (cap constant + engine harvester)",
          app.EVENT_MENU_CAP > 0 and hasattr(b5, "fd_event_menu"))
    _fams = {(e["sport"]) for e in reg}
    check("Xii registry: every lane family present with its "
          "specialized math + bet types",
          {"nfl", "ncaaf", "nba", "nhl", "soccer", "props",
           "live"} <= _fams
          and all(any(e.get("bet_types") for e in reg
                      if e["sport"] == s)
                  for s in ("nfl", "nba", "nhl", "soccer")))
    check("Xii copy mechanic: a name copies alone",
          app.copy_name("  Inter ") == "Inter"
          and app.copy_name("Josh Allen") == "Josh Allen")
    check("Xii auto-pull: interval constant is 4 minutes",
          app.AUTO_PULL_INTERVAL_S == 4 * 60)
    check("Xii charts: empty pull builds honest controls",
          len(app.build_xii_charts([])) >= 2
          and any("No pull yet" in t
                  for t in texts(app.build_xii_charts([])[-1])))
    _entries = [
        ({"sport": "nfl", "market": "moneyline", "side": "home",
          "home": "DET", "away": "GB", "price": -110},
         {"state": "PRICED", "p": 0.62, "grade": "A"}, 6.0),
        ({"sport": "soccer", "market": "moneyline", "side": "home",
          "home": "Inter", "away": "Fiorentina", "price": -145},
         {"state": "UNPRICED", "p": None, "grade": None}, None)]
    _charts = app.build_xii_charts(_entries, on_tap=lambda d: None,
                                   on_zoom=lambda f: None)
    _ct = []
    for _c in _charts:
        _ct += texts(_c)
    check("Xii charts: priced + unpriced render from a pull",
          any("EDGE DISTRIBUTION" in t for t in _ct)
          and any("PRICED vs UNPRICED" in t for t in _ct))
    # v12.30 3D hardening: the chart builders survive hostile
    # pulls at both zoom bounds without raising
    def _charts_survive(es, z):
        try:
            return bool(app.build_xii_charts(
                es, zoom=z, on_tap=lambda d: None,
                on_point=lambda p: None))
        except Exception:
            return False
    _hostile = [
        [],
        [(m, {"state": "UNPRICED", "p": None, "grade": None},
          None) for m, _v, _e in _entries],
        [({"sport": "soccer", "market": "moneyline",
           "side": "home", "home": "A", "away": "B",
           "price": 35000},
          {"state": "PRICED", "p": 0.47, "grade": "C"}, 46.7)],
        [({}, {"state": "PRICED", "p": None}, 1.0)]]
    check("3D charts: hostile pulls build at zoom 0.5 and 6.0",
          all(_charts_survive(es, z) for es in _hostile
              for z in (0.5, 6.0)))
    # v12.30: every bundled instrument carries the on-page
    # error guard, so a device-side script fault prints itself
    # instead of leaving a silent blank page
    check("3D instruments: all bundled, all carry the error "
          "guard",
          all(os.path.isfile(os.path.join(
                  app.INSTRUMENTS_DIR, i["file"]))
              and "__betfiShowError" in open(os.path.join(
                  app.INSTRUMENTS_DIR, i["file"])).read()
              for i in app.INSTRUMENTS))
    # v12.30: a cached instrument server on a dead port is
    # revived, not handed out forever
    import socket as _sock
    _probe = _sock.socket()
    _probe.bind(("127.0.0.1", 0))
    _dead_port = _probe.getsockname()[1]
    _probe.close()
    _saved_srv = dict(app._instrument_server)
    app._instrument_server["httpd"] = object()
    app._instrument_server["port"] = _dead_port
    _revived = app.ensure_instrument_server()
    _alive = False
    if _revived is not None:
        try:
            with _sock.create_connection(("127.0.0.1", _revived),
                                         timeout=1.0):
                _alive = True
        except OSError:
            _alive = False
    if app._instrument_server["httpd"] is not None:
        try:
            app._instrument_server["httpd"].shutdown()
        except Exception:
            pass
    app._instrument_server.update(_saved_srv)
    check("3D instruments: dead cached server port revives",
          _alive and _revived != _dead_port)
    check("Xii ICE: splash + pulse + button-weight constants",
          app.PULSE_PERIODS["dot"] == 2.0
          and app.PULSE_PERIODS["golden"] == 2.8
          and app.BTN_PRIMARY_HEIGHT == 52
          and callable(app.build_splash)
          and callable(app.ice_pulse_loop)
          and app.primary_button("x", lambda e: None).height == 52)
    _src = open(os.path.join(HERE, "main.py")).read()
    check("Xii law: no ft.Slider anywhere in main.py",
          "ft.Slider" not in _src and "Slider(" not in _src)
    check("Xii fit cache: load_soccer returns the cached object",
          b5.load_soccer() is b5.load_soccer())
    check("Xii: EPL spot price unchanged (LIV v ARS home)",
          abs(b5.engine_price("soccer", "moneyline", "LIV", "ARS",
                              side="home")[0]
              - 0.2538531567386233) < 1e-12)
    check("Xii: Serie A prices off the leagues fit",
          b5.engine_price("soccer", "moneyline", "Inter",
                          "Fiorentina", side="home")[0] is not None)
    # ---------- R7 (fix-guy): ESPN soccer 1H, NCAAF
    # quarters, NHL period forms, second-tier outrights —
    # the R6 remainder, closed ----------
    _seg_doc7 = b5.load_segments() or {}
    _soc7 = _seg_doc7.get("soccer-1h") or {}
    _espn7 = ("mls", "brasileirao", "liga-mx",
              "liga-profesional", "brasileirao-b", "nacional-b",
              "usl-championship", "usl-league-one", "peru-liga-1",
              "colombia-primera", "ecuador-ligapro",
              "uruguay-primera", "paraguay-primera",
              "bolivia-profesional", "venezuela-primera",
              "costa-rica-primera", "guatemala-liga",
              "chile-primera", "nwsl", "liga-mx-femenil",
              "wsl", "a-league-women", "a-league",
              "brasileirao-c", "primera-b-ar", "liga-expansion")
    check("R7 segments: every ESPN-sourced soccer league "
          "carries a terminal 1H block (examined per form "
          "or NO-DATA with evidence)",
          all(_soc7.get(k, {}).get("status") in
              ("FITTED", "FAILED-EXAM", "NO-DATA")
              for k in _espn7)
          and all(k in _soc7 for k in _espn7),
          ", ".join(f"{k}:{_soc7.get(k, {}).get('status')}"
                    for k in _espn7[:6]) + " ...")
    _seg_mls_res = b5.run_checker(
        {"sport": "soccer", "home": "Inter Miami CF",
         "away": "LA Galaxy", "market": "segment",
         "segment": "1st half", "side": "home",
         "price": -110}, _ctxv)
    _seg_mls_tot = b5.run_checker(
        {"sport": "soccer", "home": "Inter Miami CF",
         "away": "LA Galaxy", "market": "segment",
         "segment": "1st half", "side": "over", "line": 1.5,
         "price": -110}, _ctxv)
    _seg_bra_res = b5.run_checker(
        {"sport": "soccer", "home": "Flamengo",
         "away": "Botafogo", "market": "segment",
         "segment": "1st half", "side": "home",
         "price": -110}, _ctxv)
    _seg_bra_tot = b5.run_checker(
        {"sport": "soccer", "home": "Flamengo",
         "away": "Botafogo", "market": "segment",
         "segment": "1st half", "side": "over", "line": 1.5,
         "price": -110}, _ctxv)
    check("R7 segments: ESPN soccer 1H prices PER FORM — "
          "MLS result + total price (both passed), "
          "Brasileirao result prices while its total stamps "
          "FAILED-EXAM with its numbers",
          _seg_mls_res["state"] == "PRICED"
          and _seg_mls_tot["state"] == "PRICED"
          and "ESPN" in _seg_mls_res["note"]
          and _seg_bra_res["state"] == "PRICED"
          and _seg_bra_tot["state"] == "UNPRICED"
          and "FAILED-EXAM" in _seg_bra_tot["note"]
          and "0.2135" in _seg_bra_tot["note"],
          f"{_seg_mls_res['state']}/{_seg_mls_tot['state']}/"
          f"{_seg_bra_res['state']} || "
          f"{_seg_bra_tot['note'][:80]}")
    _nodata7 = [k for k in _espn7
                if _soc7.get(k, {}).get("status") == "NO-DATA"]
    check("R7 segments: NO-DATA leagues (if any) carry "
          "their evidence in the artifact",
          all((_soc7[k].get("evidence") and
               (_soc7[k].get("coverage") or {})
               .get("games_completed") is not None)
              for k in _nodata7),
          f"NO-DATA leagues: {_nodata7}")
    _seg_cfb_q = {}
    for _sg in ("1st quarter", "2nd quarter"):
        _seg_cfb_q[_sg] = b5.run_checker(
            {"sport": "ncaaf", "home": "Georgia",
             "away": "Alabama", "market": "segment",
             "segment": _sg, "side": "home", "price": -110},
            _ctxv)
    check("R7 segments: NCAAF 1Q + 2Q are EXAMINED cells "
          "(FAILED-EXAM with walk-forward numbers on the "
          "rebuilt linescore pull, n=1822 each)",
          all(v["state"] == "UNPRICED"
              and "FAILED-EXAM" in v["note"]
              and "n=1822" in v["note"]
              for v in _seg_cfb_q.values()),
          " || ".join(v["note"][:60]
                      for v in _seg_cfb_q.values()))
    _seg_nhl_2p_t = b5.run_checker(
        {"sport": "nhl", "home": "BOS", "away": "NYR",
         "market": "segment", "segment": "2nd period",
         "side": "over", "line": 1.5, "price": -110}, _ctxv)
    _seg_nhl_2p_m = b5.run_checker(
        {"sport": "nhl", "home": "BOS", "away": "NYR",
         "market": "segment", "segment": "2nd period",
         "side": "home", "price": -110}, _ctxv)
    _seg_nhl_1p_m = b5.run_checker(
        {"sport": "nhl", "home": "BOS", "away": "NYR",
         "market": "segment", "segment": "1st period",
         "side": "home", "price": -110}, _ctxv)
    _seg_nhl_3p_t = b5.run_checker(
        {"sport": "nhl", "home": "BOS", "away": "NYR",
         "market": "segment", "segment": "3rd period",
         "side": "over", "line": 1.5, "price": -110}, _ctxv)
    check("R7 segments: NHL period forms are EXAMINED per "
          "period per form (2P/3P totals + period moneylines "
          "stamp FAILED-EXAM with their own numbers)",
          _seg_nhl_2p_t["state"] == "UNPRICED"
          and "FAILED-EXAM" in _seg_nhl_2p_t["note"]
          and "0.2399" in _seg_nhl_2p_t["note"]
          and _seg_nhl_2p_m["state"] == "UNPRICED"
          and "FAILED-EXAM" in _seg_nhl_2p_m["note"]
          and "0.6686" in _seg_nhl_2p_m["note"]
          and _seg_nhl_1p_m["state"] == "UNPRICED"
          and "0.6759" in _seg_nhl_1p_m["note"]
          and _seg_nhl_3p_t["state"] == "UNPRICED"
          and "0.2309" in _seg_nhl_3p_t["note"],
          f"{_seg_nhl_2p_t['note'][:70]} || "
          f"{_seg_nhl_2p_m['note'][:70]}")
    _out7 = b5.load_outrights() or {}
    _lg7 = _out7.get("leagues") or {}
    _t2 = ("championship", "serie-b", "la-liga-2",
           "bundesliga-2", "ligue-2")
    check("R7 futures: second-tier title outrights are "
          "EXAMINED per league (Monte Carlo protocol, same "
          "bar — an exam block with a verdict for each)",
          all((_lg7.get(k, {}).get("exam") or {})
              .get("verdict") in ("PASS", "FAILED-EXAM")
              for k in _t2),
          ", ".join(f"{k}:"
                    f"{(_lg7.get(k, {}).get('exam') or {}).get('verdict')}"
                    for k in _t2))
    _nhl_reg7 = next(e for e in reg if e["sport"] == "nhl")
    _cfb_reg7 = next(e for e in reg if e["sport"] == "ncaaf")
    check("R7 registry: NHL segment line reads all three "
          "periods per form; NCAAF line reads 1Q + 2Q exams",
          "2P:" in _nhl_reg7["bet_types"].get("segment", "")
          and "3P:" in _nhl_reg7["bet_types"].get("segment", "")
          and "2Q:" in _cfb_reg7["bet_types"].get(
              "segment", ""),
          f"{_nhl_reg7['bet_types'].get('segment', '')[:90]} "
          f"|| {_cfb_reg7['bet_types'].get('segment', '')[:90]}")

    # ---------- v12 panel update: segments, Coverage,
    # Registry, Edge Landscape, slip correlation, viewer,
    # cross-nav ----------
    _panel_sample = [
        {"sport": "soccer", "home": "Inter", "away": "Fiorentina",
         "market": "moneyline", "side": "home", "price": -145},
        {"sport": "soccer", "home": "Inter", "away": "FC Nowhere",
         "market": "moneyline", "side": "home", "price": -145},
        {"sport": "nfl", "home": "DET", "away": "GB",
         "market": "moneyline", "side": "home", "price": -150}]
    _cov_rows = app.coverage_rows(_panel_sample)
    _serie = next((r for r in _cov_rows
                   if r["league"] == "serie-a"), None)
    check("panel coverage: per-league rows, priced share "
          "strictly between 0 and 1",
          _serie is not None and _serie["markets"] == 2
          and _serie["priced"] == 1
          and 0.0 < _serie["share"] < 1.0,
          f"rows={_cov_rows}")
    _cov_txt = texts(ft.Column(controls=app.build_coverage_section(
        _panel_sample, stamp="Pull: test · VERIFIED")))
    check("panel coverage: section renders share, pull stamp "
          "and the named gap",
          any("1/2 priced" in t for t in _cov_txt)
          and any("Pull: test" in t for t in _cov_txt)
          and any("FC Nowhere" in t for t in _cov_txt),
          f"texts={_cov_txt[:6]}")
    _tiles = app.registry_tiles()
    check("panel registry: tiles carry kind, covered count, "
          "backtest text, unified status",
          len(_tiles) >= 50
          and all(t["backtest_text"] for t in _tiles)
          and all(t["status"] for t in _tiles)
          and any("Brier" in t["backtest_text"] for t in _tiles),
          f"n={len(_tiles)}")
    _reg_txt = texts(ft.Column(
        controls=app.build_registry_section()))
    check("panel registry: tiles speak the purged language "
          "(no raw FAILED-EXAM, no fit file names)",
          any("Registry" in t for t in _reg_txt)
          and not any("FAILED-EXAM" in t for t in _reg_txt)
          and not any(".json" in t for t in _reg_txt))
    _mk_entries = []
    for i in range(80):
        _mk_entries.append((
            {"sport": "nfl", "home": f"H{i}", "away": f"A{i}",
             "market": "moneyline", "side": "home",
             "price": -110},
            {"state": "PRICED", "p": 0.40 + (i % 40) / 100.0,
             "grade": "—"},
            float(i % 17) - 8.0))
    _land = app.edge_landscape_data(_mk_entries)
    check("panel landscape: points capped at the stated budget; "
          "tap detail names the market + the value diagonal",
          len(_land["points"]) == app.EDGE_LANDSCAPE_CAP
          and _land["total"] == 80 and _land["capped"]
          and "diagonal" in _land["points"][0]["detail"],
          f"land={ {k: _land[k] for k in ('total', 'capped')} }")
    _land_txt = texts(ft.Column(
        controls=app.build_edge_landscape(_mk_entries)))
    check("panel landscape: plotting area + axis labels + the "
          "cap stated on the surface",
          any("EDGE LANDSCAPE" in t for t in _land_txt)
          and any("implied" in t for t in _land_txt)
          and any("largest" in t for t in _land_txt))
    _slip_legs = [
        {"sport": "nfl", "home": "DET", "away": "GB",
         "market": "moneyline", "side": "home", "price": -150},
        {"sport": "nfl", "home": "DET", "away": "GB",
         "market": "totals", "side": "over", "line": 47.5,
         "price": -110},
        {"sport": "nfl", "home": "KC", "away": "BUF",
         "market": "moneyline", "side": "home", "price": -120}]
    _corr = app.slip_correlation(_slip_legs)
    check("panel slip correlation: same-game legs cluster, the "
          "spread leg stands alone",
          _corr["n_clustered"] == 2
          and any(c["kind"] == "same game"
                  for c in _corr["clusters"])
          and len(_corr["singles"]) == 1,
          f"corr={_corr}")
    _corr_txt = texts(ft.Column(controls=app.build_slip_correlation(
        [(m, {}) for m in _slip_legs])))
    check("panel slip correlation: the warning is printed in "
          "plain words",
          any("one bet in costumes" in t for t in _corr_txt))
    check("panel viewer: zoom clamps to [1, 6]",
          app.viewer_zoom_clamp(0.2) == 1.0
          and app.viewer_zoom_clamp(9) == 6.0
          and app.viewer_zoom_clamp(2.5) == 2.5
          and app.viewer_zoom_clamp("x") == 1.0)
    _sheet = app.build_viewer_sheet(
        "T", "Pull: test", 2.0, [ft.Text("body")],
        on_zoom=lambda f: None, on_close=lambda e: None)
    _ivs = [c for c in walk(_sheet)
            if type(c).__name__ == "InteractiveViewer"]
    check("panel viewer: sheet carries a pinch/pan "
          "InteractiveViewer clamped to [1, 6]",
          len(_ivs) == 1 and _ivs[0].min_scale == 1.0
          and _ivs[0].max_scale == 6.0)

    # live drive: the panel segments on the real page
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=3)))
    stage = switcher.content
    pseg = next(c for c in walk(stage)
                if type(c).__name__ == "SegmentedButton")
    check("panel: segmented control carries Charts | Coverage "
          "| Instruments | Registry | Web (13.4.0)",
          {s.value for s in pseg.segments}
          == {"charts", "coverage", "instruments", "registry",
              "web"})
    pseg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"web"})))
    web_live = texts(switcher.content)
    check("panel: Web segment renders the Web of Everything "
          "door + the ledger's foundation line (13.4.0)",
          any("THE WEB OF EVERYTHING" in t for t in web_live)
          and any("verdict ledger" in t.lower()
                  for t in web_live))
    pseg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"coverage"})))
    cov_live = texts(switcher.content)
    check("panel: Coverage segment renders priced share + pull "
          "stamp on the live pull",
          any("Coverage" in t for t in cov_live)
          and any("priced" in t for t in cov_live)
          and any("Pull:" in t for t in cov_live))
    pseg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"registry"})))
    check("panel: Registry segment renders league tiles",
          any("Registry" in t for t in texts(switcher.content)))
    pseg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"instruments"})))
    inst_live = texts(switcher.content)
    check("panel: Instruments segment keeps the snapshot shelf "
          "and prints the current pull time beside it",
          any("SNAPSHOT INSTRUMENTS" in t for t in inst_live)
          and any("Current pull:" in t for t in inst_live))
    pseg.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"coverage"})))
    league_row = next(
        c for c in walk(switcher.content)
        if type(c).__name__ == "Container"
        and getattr(c, "on_click", None) is not None
        and (getattr(c, "tooltip", "") or "").startswith("Open "))
    league_row.on_click(SimpleNamespace())
    board_txt = texts(switcher.content)
    check("panel cross-nav: league tap lands on the Board with "
          "the league filter named",
          any("League:" in t for t in board_txt)
          and any(getattr(c, "content", "") == "Back to 3D panel"
                  for c in walk(switcher.content)),
          f"board={board_txt[:4]}")
    back_btn = next(
        c for c in walk(switcher.content)
        if type(c).__name__ == "TextButton"
        and getattr(c, "content", "") == "Back to 3D panel")
    back_btn.on_click(SimpleNamespace())
    check("panel cross-nav: back returns to the panel segment "
          "it came from",
          any("Coverage" in t for t in texts(switcher.content)))
    page.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=0)))
    # v12.11 re-home (was the v12.8 no-Chart-TextButton pin):
    # the drawn card's affordances ARE its action zones —
    # the exposed zone labels are the whole inventory, and
    # no Chart action is among them (on_chart is still
    # dropped at the build_card_safe adapter, as in 11).
    check("v12.8: cards carry no Chart affordance (11 had "
          "none \u2014 on_chart is dropped at the adapter)",
          list(app._CARD_ACTION_LABELS)
          == ["COPY LABEL", "SLIP", "COLLAPSE"]
          and not any(type(c).__name__ == "TextButton"
                      and "Chart" in str(
                          getattr(c, "content", ""))
                      for c in walk(switcher.content)))

    # ---------- v12.1 feel / QoL ----------
    import inspect as _inspect
    import wave as _wave
    _src = open(os.path.join(HERE, "main.py")).read()
    _readme = open(os.path.join(HERE, "README.md")).read()
    _wf = open(os.path.join(
        HERE, ".github", "workflows", "build-apk.yml")).read()
    _req = open(os.path.join(HERE, "requirements.txt")).read()
    # build 62 re-pin (was v13.6): the release line and the
    # workflow build args moved to 13.7.0 / build 62 with
    # the build-62 unification — same exact-match substance.
    check("v13.7 version unified: README release line",
          "13.7.0 (build 62)" in _readme)
    check("v13.7 version unified: workflow build args",
          '--build-version "13.7.0"' in _wf
          and '--build-number "62"' in _wf)

    # ---------- 13.4.1: the timezone fix ----------
    # The packaged Android Python ships no system timezone
    # database; history_store and verdict_ledger resolve
    # America/Detroit at import, so the zone data must ride
    # in the pinned set as the tzdata package (builds 55-58
    # died at import on device without it). Two pins: the
    # requirement itself, and a packaged-condition drive —
    # a child interpreter with the system tz path emptied,
    # where Detroit must FAIL without a tzdata package
    # (the shipped crash) and RESOLVE with one (a stand-in
    # package carrying the host's real Detroit zone file,
    # laid out exactly as the tzdata wheel lays it out),
    # with both bundled modules importing clean on top.
    import re as _re
    import subprocess as _sp
    import zoneinfo as _zoneinfo
    check("13.4.1 tz: requirements pin tzdata exactly",
          _re.search(r"(?m)^tzdata==\d+\.\d+$", _req) is not None)
    _tzchild = r'''
import sys, zoneinfo
zoneinfo.reset_tzpath([])
mode = sys.argv[1]
if mode == "without":
    class _Block:
        def find_spec(self, name, path=None, target=None):
            if name == "tzdata" or name.startswith("tzdata."):
                raise ImportError(
                    "tzdata blocked (packaged stand-in)")
            return None
    sys.meta_path.insert(0, _Block())
try:
    import history_store, verdict_ledger
except Exception as ex:
    print(f"{mode}: IMPORT-FAILED {type(ex).__name__}: {ex}")
    sys.exit(0)
from datetime import datetime
_jan = datetime(2026, 1, 15, 12, tzinfo=history_store.DETROIT)
_jul = datetime(2026, 7, 15, 12, tzinfo=history_store.DETROIT)
_s = int(_jan.utcoffset().total_seconds())
_u = int(_jul.utcoffset().total_seconds())
print(f"{mode}: IMPORTED jan={_s} jul={_u} "
      f"ledger_same={verdict_ledger.DETROIT is not None}")
'''
    _tzdir = tempfile.mkdtemp(prefix="betfixii-tzdata-")
    _zone_src = None
    for _cand in _zoneinfo.TZPATH:
        _p = os.path.join(_cand, "America", "Detroit")
        if os.path.isfile(_p):
            _zone_src = _p
            break
    _tz_ok = False
    _tz_detail = ""
    if _zone_src is None:
        _tz_detail = "no host America/Detroit zone file found"
    else:
        try:
            os.makedirs(os.path.join(
                _tzdir, "tzdata", "zoneinfo", "America"))
            for _pkg, _sub in (("tzdata", ""),
                               ("tzdata.zoneinfo", "zoneinfo")):
                with open(os.path.join(
                        _tzdir, "tzdata", _sub,
                        "__init__.py"), "w") as _fh:
                    _fh.write("")
            with open(_zone_src, "rb") as _fh:
                _zone_bytes = _fh.read()
            with open(os.path.join(
                    _tzdir, "tzdata", "zoneinfo", "America",
                    "Detroit"), "wb") as _fh:
                _fh.write(_zone_bytes)
            _env = dict(os.environ)
            _r_without = _sp.run(
                [sys.executable, "-c", _tzchild, "without"],
                env={**_env, "PYTHONPATH": HERE},
                capture_output=True, text=True, timeout=120)
            _r_with = _sp.run(
                [sys.executable, "-c", _tzchild, "with"],
                env={**_env, "PYTHONPATH":
                     _tzdir + os.pathsep + HERE},
                capture_output=True, text=True, timeout=120)
            _tz_ok = ("without: IMPORT-FAILED "
                      "ZoneInfoNotFoundError"
                      in _r_without.stdout
                      and "with: IMPORTED jan=-18000 jul=-14400"
                      in _r_with.stdout)
            _tz_detail = (_r_without.stdout.strip() + " || "
                          + _r_with.stdout.strip())
        except Exception as _ex:  # noqa: BLE001
            _tz_detail = f"{type(_ex).__name__}: {_ex}"
    check("13.4.1 tz: packaged condition — Detroit unresolvable "
          "without tzdata (the shipped crash), resolves with it "
          "and both bundled modules import",
          _tz_ok, _tz_detail)

    # ---------- 13.4.0: the Web + the verdict ledger ----------
    import verdict_ledger as _vl
    _lstore = tempfile.mkdtemp(prefix="betfixii-ledger-")
    _lm = [{"sport": "nfl", "fd_event_id": 1,
            "fd_market_id": "m1", "fd_selection_id": "s1",
            "market": "moneyline", "side": "home", "line": None,
            "price": -110, "market_time": "2026-11-15T18:00:00Z",
            "home": "Lions", "away": "Bears"},
           {"sport": "nfl", "fd_event_id": 2,
            "fd_market_id": "m2", "fd_selection_id": "s2",
            "market": "spread", "side": "away", "line": 3.5,
            "price": -110, "market_time": "2026-11-15T21:00:00Z",
            "home": "Bills", "away": "Jets"}]
    _lv = [{"p": 0.60, "verdict": "BET HERE", "grade": "A"},
           {"p": 0.40, "verdict": "DO NOT BET", "grade": "C"}]
    _ll = ["BET NOW", "DO NOT BET"]
    _r1 = _vl.log_verdicts(_lstore, "2026-11-12T10:00:00-05:00",
                           _lm, _lv, _ll)
    _r2 = _vl.log_verdicts(_lstore, "2026-11-12T10:00:00-05:00",
                           _lm, _lv, _ll)
    check("13.4.0 ledger: verdicts log once, dedupe on re-record",
          _r1 == {"logged": 2, "skipped": 0}
          and _r2 == {"logged": 0, "skipped": 2})
    _s1 = _vl.settle_outcomes(
        _lstore,
        [{"fd_event_id": 1, "fd_market_id": "m1",
          "fd_selection_id": "s1", "outcome": "won"},
         {"key": "nfl|2|spread|away|3.5", "outcome": "won"},
         {"key": "nope|9|x|y|", "outcome": "won"}],
        "2026-11-16T01:00:00-05:00")
    _s2 = _vl.settle_outcomes(
        _lstore, [{"key": "nfl|1|moneyline|home|",
                   "outcome": "lost"}],
        "2026-11-16T02:00:00-05:00")
    check("13.4.0 ledger: outcomes join by ids and by key; "
          "first outcome wins; unknown markets refused",
          _s1 == {"settled": 2, "duplicates": 0, "unknown": 1}
          and _s2 == {"settled": 0, "duplicates": 1,
                      "unknown": 0})
    _fnd = _vl.foundation(_lstore)
    check("13.4.0 ledger: foundation math is the book's own "
          "(BET NOW hit 1.0, DO NOT BET right 0.0)",
          _fnd["issued"] == 2 and _fnd["settled"] == 2
          and _fnd["open"] == 0
          and _fnd["by_layer"]["BET NOW"]["hit_rate"] == 1.0
          and _fnd["by_layer"]["DO NOT BET"]["hit_rate"] == 0.0
          and _fnd["by_layer"]["BET NOW"]["brier"] == 0.16)
    _payload = _vl.verdict_web_payload(_lstore)
    check("13.4.0 ledger: the web payload carries timelines "
          "and outcomes",
          len(_payload["picks"]) == 2
          and all(len(p["timeline"]) == 1
                  and p["outcome"] == "won"
                  for p in _payload["picks"]))
    check("13.4.0: the shell's BET NOW condition reads the "
          "ladder's own rungs",
          app.bet_now({"verdict": "BET HERE"}) is True
          and app.bet_now({"verdict": "GOLDEN BET"}) is True
          and app.bet_now({"verdict": "DO NOT BET"}) is False)
    _web_path = os.path.join(HERE, "instruments",
                             "web-of-everything.html")
    _web = (open(_web_path, encoding="utf-8").read()
            if os.path.isfile(_web_path) else "")
    check("13.4.0 web: the page is bundled with its canon "
          "stamp (34 / 42 / 10)",
          "WEB_CANON concepts=34 edges=42 implications=10"
          in _web)
    check("13.4.0 web: same design — the stage, the Praxis "
          "section, the Implications room, the time rail",
          all(s in _web for s in (
              'id="stage"', 'id="view-praxis"', 'id="view-imp"',
              'id="flypad"', 'id="w"',
              "THE RULINGS TIMELINE")))
    check("13.4.0 web: the 4D verdict layer reads the "
          "ledger's own feed",
          "/api/verdict-web.json" in _web
          and '"/api/verdict-web.json"' in _src
          and "verdict_ledger.log_verdicts" in _src)
    check("13.4.0 web: the panel carries the Web segment",
          '("web", "Web")' in _src and "render_panel_web" in _src
          and '"web": panel_web_col' in _src)
    check("13.3.1: board header badge is the mini ghost",
          'src="assets/ghost-mini.png"' in _src
          and os.path.exists(os.path.join(
              HERE, "assets", "ghost-mini.png")))
    check("13.3.1: chart sections are Scare Charts",
          "Scare Charts — this pull, live" in _src
          and "Scare Charts — full screen" in _src)
    check("v12.1: requirements pin the flet-audio extension",
          "flet-audio==1.0.4" in _req)
    for _nm, _lo, _hi in (("tick", 0.03, 0.08),
                          ("confirm", 0.09, 0.16),
                          ("golden", 0.20, 0.32)):
        _p = os.path.join(HERE, "assets", "sounds", f"{_nm}.wav")
        _ok = os.path.exists(_p) and os.path.getsize(_p) < 25000
        if _ok:
            try:
                with _wave.open(_p) as _w:
                    _dur = _w.getnframes() / _w.getframerate()
                _ok = _lo <= _dur <= _hi
            except Exception:
                _ok = False
        check(f"v12.1 sound asset: {_nm}.wav exists, <25KB, "
              f"valid WAV of the right length", _ok)
    check("v12.1: play_sound + tap_haptic never raise (wrapped)",
          "except" in _inspect.getsource(app.play_sound)
          and "except" in _inspect.getsource(app.tap_haptic))
    check("v12.1: sound volume is capped at 0.35",
          app.SOUND_VOLUME <= 0.35)
    _audios = [s for s in page.services
               if type(s).__name__ == "Audio"]
    check("v12.4 re-pin (was v12.1 three services): four "
          "Audio services registered, capped + autoplay off",
          len(_audios) == 4
          and all(a.volume <= 0.35 and a.autoplay is False
                  for a in _audios))
    check("v12.1: a HapticFeedback service is registered",
          any(type(s).__name__ == "HapticFeedback"
              for s in page.services))
    check("v12.1: sound play points wired (tick/confirm/golden)",
          'play_sound("tick")' in _src
          and 'play_sound("confirm")' in _src
          and 'play_sound("golden")' in _src)
    check("v12.4: the startup sound's play point is wired",
          'play_sound("startup")' in _src)
    check("v12.1: no new standing loops (pulse keys <= 6)",
          len(app.PULSE_PERIODS) <= 6)
    _pb = app.primary_button("Probe", lambda e: None)
    check("v12.1: primary buttons are pressified (110 ms scale "
          "animation)",
          _pb.animate_scale is not None
          and _pb.animate_scale.duration == 110)
    check("v12.1: protected slip carries the pinned summary "
          "line (source)",
          "combined odds" in _src and "max loss" in _src)

    # a fresh boot for the board-level QoL probes
    page3 = FakePage()
    app.main(page3)
    sw3 = page3.controls[1]
    board3 = sw3.content
    bsw3 = [c for c in walk(board3)
            if type(c).__name__ == "AnimatedSwitcher"]
    cards3 = bsw3[0].content
    check("v12.4 re-pin (was v12.1 pull-age): the pull-age "
          "line renders — under the soccer first-pull default "
          "the fixture slate has no soccer entry, so the "
          "truthful line is 'not pulled yet'",
          any(("pulled" in t and "ago" in t)
              or "not pulled yet" in t
              for t in texts(cards3)))
    # v12.12 re-pin (was v12.4): this fresh boot opened on
    # the All markets startup view — under the old Golden
    # bets default this fixture pull (no GOLDEN BETs on it)
    # rendered no cards at all. Drive Show to All markets
    # anyway (a no-op under the new default), then land a
    # fresh pricing pass through the band's own Price Slate
    # action — the path that used to set the entrance flag —
    # before measuring the board (v12.8: cards get NO
    # entrance; they are placed exactly as 11 built them).
    _show3 = next(c for c in walk(cards3)
                  if type(c).__name__ == "Dropdown"
                  and [o.key for o in c.options]
                  == [k for k, _t in app.SHOW_MODES])
    _show3.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))

    def _btn_label3(c):
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _price_btn = next(c for c in walk(cards3)
                      if type(c).__name__ == "Button"
                      and _btn_label3(c) == "Price Slate")
    _price_btn.on_click(SimpleNamespace())
    _lists = [c for c in walk(cards3)
              if type(c).__name__ == "Column"]
    cards_list3 = max(_lists, key=lambda c: sum(
        1 for x in getattr(c, "controls", [])
        if type(x).__name__ == "GestureDetector"))
    _cards3 = [x for x in cards_list3.controls
               if type(x).__name__ == "GestureDetector"]
    # v12.8 RETIRED: "v12.4.1 re-pin (was v12.1 entrance
    # gates): the first-8 entrance is OFFSET-ONLY..." — 11's
    # cards had no entrance at all, and the port gates
    # _animate_cards OFF for card children. The replacement
    # assertion is stronger: after the full Price Slate path,
    # NO card carries any entrance state at all.
    check("v12.8: cards are placed exactly as 11 built them "
          "— no entrance (no offset/scale animation, no "
          "staged opacity) on any card after a fresh render",
          len(_cards3) > 8
          and all(c.animate_offset is None for c in _cards3)
          and all(c.animate_scale is None for c in _cards3)
          and all(c.animate_opacity is None for c in _cards3)
          and all(getattr(c, "opacity", 1) == 1
                  for c in _cards3)
          and all(getattr(c, "offset", None) is None
                  for c in _cards3))
    # v12.7.1: the render receipt seated beside cards_count is
    # written by that very render — it must name exactly the
    # cards the drive appended (the GestureDetector children
    # of the board's card list; headers are Images, empties
    # are Rows).
    _receipt3 = next(
        (c for c in walk(cards3)
         if type(c).__name__ == "Text"
         and (getattr(c, "value", "") or "")
         .startswith("Rendered:")),
        None)
    check("v12.7.1: the board render receipt reports exactly "
          "the cards the drive appended",
          _receipt3 is not None
          and _receipt3.value
          == f"Rendered: {len(_cards3)} cards on this board",
          f"receipt={getattr(_receipt3, 'value', None)} "
          f"cards={len(_cards3)}")
    _ac = _src[_src.index("def _animate_cards"):
               _src.index("def render_cards")]
    check("v12.4.1: _animate_cards never touches opacity "
          "(source pin — the load-bearing-visibility rule)",
          ".opacity" not in _ac)
    _golden_exp = len(app.distill_finds(
        _rec["markets"],
        b5.run_slate(_rec, print_out=False))[0])
    _badge = page3.navigation_bar.destinations[1].badge
    check("v12.1: Slip badge shows the GOLDEN count (hidden "
          "at zero)",
          (_badge is not None) == (_golden_exp > 0)
          and (_golden_exp == 0
               or _badge.label == str(_golden_exp)),
          f"golden={_golden_exp} badge={_badge}")
    # back to the startup defaults before the chip flow, so
    # the chip's appearance is the search's doing alone
    # (v12.12: the startup Show default is All markets —
    # driving to "golden" here would itself be a non-default
    # filter and summon the chip on its own)
    _show3.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))
    _sf = next(c for c in walk(cards3)
               if type(c).__name__ == "TextField")
    _sf.on_change(SimpleNamespace(
        control=SimpleNamespace(value="Lions")))
    _chip = [c for c in walk(cards3)
             if type(c).__name__ == "TextButton"
             and getattr(c, "content", "") == "Clear filters"]
    check("v12.1: Clear filters chip appears when a filter is "
          "non-default", len(_chip) == 1)
    if _chip:
        _chip[0].on_click(SimpleNamespace())
    check("v12.1: one tap on Clear filters resets the search",
          _sf.value == ""
          and not any(
              getattr(c, "content", "") == "Clear filters"
              for c in walk(cards3)
              if type(c).__name__ == "TextButton"))
    # the sound toggle in More: default ON, flips + persists
    page3.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=4)))
    _snd = [c for c in walk(sw3.content)
            if type(c).__name__ == "Switch"
            and "Sound" in (getattr(c, "label", "") or "")]
    check("v12.1: More carries the Sound toggle, default ON",
          len(_snd) == 1 and _snd[0].value is True
          and app._SOUND["enabled"] is True)
    if _snd:
        _snd[0].on_change(SimpleNamespace(
            control=SimpleNamespace(value=False)))
    _setfile = os.path.join(STORAGE, "Bet_Finder-sound.json")
    check("v12.1: muting persists on-device and play_sound "
          "no-ops",
          app._SOUND["enabled"] is False
          and os.path.exists(_setfile)
          and app.play_sound("tick") is None)
    app.set_sound_enabled(True)

    # ---------- v12.2 performance ----------
    _norm_battery = ["San José", "Hawai'i", "  Ångström O’Neil ",
                     "Jannik Sinner", "Świątek", "FC Porto"]
    b5._norm_name_cached.cache_clear()
    _norm_out = [b5._norm_name(_n) for _n in _norm_battery]
    _norm_expected = [b5._norm_name_uncached(_n)
                      for _n in _norm_battery]
    b5._norm_name(_norm_battery[0])
    check("v12.2: _norm_name memoization is output-identical",
          _norm_out == _norm_expected
          and _norm_out[:3] == ["san jose", "hawaii",
                                "angstrom oneil"]
          and b5._norm_name_cached.cache_info().hits >= 1)

    _tennis_fit = b5.load_tennis()
    _atp_blk = _tennis_fit["tours"]["atp"]
    _wta_blk = _tennis_fit["tours"]["wta"]
    _atp_synth = {"elo": {"Smith John": 1500.0,
                          "Smith Jane": 1490.0}}
    _wta_synth = {"elo": {"Lee C.": 1500.0,
                          "Smith Jones A.": 1490.0,
                          "Jones A.": 1480.0}}
    check("v12.2: tennis indexed resolution matches known "
          "exact/token/surname outcomes",
          b5.resolve_tennis_player(
              "Jannik Sinner", _atp_blk, "atp") == "Jannik Sinner"
          and b5.resolve_tennis_player(
              "Sinner Jannik", _atp_blk, "atp") == "Jannik Sinner"
          and b5.resolve_tennis_player(
              "John Smith", _atp_synth, "atp") == "Smith John"
          and b5.resolve_tennis_player(
              "Iga Swiatek", _wta_blk, "wta") == "Swiatek I."
          and b5.resolve_tennis_player(
              "Carol Young Suh Lee", _wta_synth, "wta") == "Lee C.")
    check("v12.2: tennis indexed resolution keeps ambiguity "
          "ambiguous (never guesses)",
          b5.resolve_tennis_player(
              "J Smith", _atp_synth, "atp") is None
          and b5.resolve_tennis_player(
              "Alice Smith Jones", _wta_synth, "wta") is None)

    _sample = [dict(m) for m in _rec["markets"][:16]]
    _orig_run_checker = b5.run_checker
    _checker_calls = []

    def _counting_checker(mkt, ctx=None):
        _checker_calls.append(mkt)
        return _orig_run_checker(mkt, ctx)

    b5.run_checker = _counting_checker
    try:
        _first_v, _fp_cache = app._price_markets_cached(
            _sample, _rec, {})
        _first_calls = len(_checker_calls)
        _checker_calls.clear()
        _second_v, _fp_cache = app._price_markets_cached(
            _sample, _rec, _fp_cache)
        _second_calls = len(_checker_calls)
        _changed = [dict(m) for m in _sample]
        _price_idx = [i for i, m in enumerate(_changed)
                      if m.get("price") is not None][:2]
        for _i in _price_idx:
            _changed[_i]["price"] = -105 \
                if _changed[_i]["price"] >= 0 else 125
        _checker_calls.clear()
        _third_v, _fp_cache = app._price_markets_cached(
            _changed, _rec, _fp_cache)
        _changed_calls = len(_checker_calls)
    finally:
        b5.run_checker = _orig_run_checker
    _fresh_changed = b5.run_slate(
        {**_rec, "markets": _changed}, print_out=False)
    check("v12.2: fingerprint cache prices a sample slate once, "
          "then reuses every unchanged verdict",
          _first_calls == len(_sample)
          and _second_calls == 0
          and _second_v == _first_v)
    check("v12.2: fingerprint cache reprices only odds-changed "
          "markets and matches a full fresh pass",
          len(_price_idx) == 2
          and _changed_calls == 2
          and _third_v == _fresh_changed)

    # ---------- v12.3 scoped pull ----------
    # Stub the engine's fetch/parse seams and record every
    # call: the scoped pull must touch ONLY its own sport.
    _fetch_calls = []
    _menu_calls = []
    _orig_fd_get = b5.fd_get
    _orig_parse = b5.fd_parse_sport_page
    _orig_event_menu = b5.fd_event_menu
    _orig_tree = b5.build_menu_tree

    def _stub_get(endpoint, params):
        _fetch_calls.append((endpoint, dict(params or {})))
        return {"attachments": {}}

    def _stub_parse(page, sport):
        mkts = [
            {"sport": sport, "market": "moneyline",
             "side": "home", "home": "AAA", "away": "BBB",
             "price": -150, "fd_event_id": f"stub-{sport}-1",
             "market_time": "2026-10-26T17:00:00"},
            {"sport": sport, "market": "totals",
             "side": "over", "home": "AAA", "away": "BBB",
             "line": 44.5, "price": -110,
             "fd_event_id": f"stub-{sport}-1",
             "market_time": "2026-10-26T17:00:00"},
            {"sport": sport, "market": "moneyline",
             "side": "away", "home": "CCC", "away": "DDD",
             "price": 130, "fd_event_id": f"stub-{sport}-2",
             "market_time": "2026-10-26T20:00:00"}]
        return mkts, {"moneyline": 2, "totals": 1}, 2, {sport: 2}

    def _stub_event_menu(eid):
        _menu_calls.append(eid)
        return {"event_id": eid, "markets": []}

    b5.fd_get = _stub_get
    b5.fd_parse_sport_page = _stub_parse
    b5.fd_event_menu = _stub_event_menu
    b5.build_menu_tree = lambda ctx: {"event_types": {},
                                      "az_order": []}
    try:
        _partial = app.pull_menu_sport("nba")
        _sport_params = [p for _e, p in _fetch_calls]
        check("v12.3: scoped pull fetches only its sport's "
              "page (+ its custom page), never the tree",
              _partial["sport"] == "nba"
              and _partial["verified"] is True
              and len(_sport_params) == 2
              and all(p.get("eventTypeId")
                      == b5.FANDUEL_EVENT_TYPES["nba"]
                      or p.get("customPageId") == "nba"
                      for p in _sport_params)
              and not any("dataEntries" in p
                          for p in _sport_params)
              and all(m["sport"] == "nba"
                      for m in _partial["markets"])
              and list(_partial["sports"]) == ["nba"]
              and _partial["sports"]["nba"].get("pulled_at")
              == _partial["pulled_at"])
        check("v12.3: scoped pull makes NO menu fetches — "
              "its partial carries empty menus + a pending "
              "marker naming its own soonest games",
              _menu_calls == []
              and _partial["event_menus"] == {}
              and _partial["menus_pending"]
              == ["stub-nba-1", "stub-nba-2"]
              and _partial["sports"]["nba"].get(
                  "menus_pending")
              == ["stub-nba-1", "stub-nba-2"])
        _fetch_calls.clear()
        _menu_calls.clear()
        _golf = app.pull_menu_sport("golf")
        check("v12.3: a sport with no custom page makes "
              "exactly one fetch",
              len(_fetch_calls) == 1
              and _golf["verified"] is True)

        def _boom(endpoint, params):
            raise RuntimeError("stub offline")
        b5.fd_get = _boom
        _bad = app.pull_menu_sport("nba")
        check("v12.3: a failed scoped pull stamps its error "
              "and prices nothing",
              _bad["verified"] is False
              and "error" in _bad["sports"]["nba"]
              and _bad["markets"] == [])
        b5.fd_get = _stub_get
        _fetch_calls.clear()
        _full = app.pull_menu()
        check("v12.3: full pull unchanged in shape — tree, "
              "all 17 sports, per-sport pulled_at",
              "tree" in _full
              and set(_full["sports"])
              == set(b5.FANDUEL_EVENT_TYPES)
              and all(e.get("pulled_at") == _full["pulled_at"]
                      for e in _full["sports"].values())
              and len(_full["markets"])
              == 3 * len(b5.FANDUEL_EVENT_TYPES))
    finally:
        b5.fd_get = _orig_fd_get
        b5.fd_parse_sport_page = _orig_parse
        b5.fd_event_menu = _orig_event_menu
        b5.build_menu_tree = _orig_tree

    # merge semantics, on synthetic slates
    _t0 = "2026-10-25T10:00:00-04:00"
    _t1 = "2026-10-25T12:00:00-04:00"
    _nfl_m = {"sport": "nfl", "id": "nfl1",
              "fd_event_id": "ev-nfl"}
    _nba_o1 = {"sport": "nba", "id": "nba-old1",
               "fd_event_id": "ev-nba-old"}
    _nba_o2 = {"sport": "nba", "id": "nba-old2",
               "fd_event_id": "ev-nba-old"}
    _soc_m = {"sport": "soccer", "id": "soc1",
              "fd_event_id": "ev-soc"}
    _base_slate = {
        "pulled_at": _t0, "source": app.MENU_SOURCE,
        "verified": True,
        "markets": [_nfl_m, _nba_o1, _nba_o2, _soc_m],
        "sports": {"nfl": {"games": 5, "pulled_at": _t0},
                   "nba": {"games": 4, "pulled_at": _t0}},
        "event_menus": {"ev-nfl": {"event_id": "ev-nfl"},
                        "ev-nba-old": {"event_id": "ev-nba-old"}}}
    _nba_new = {"sport": "nba", "id": "nba-new1",
                "fd_event_id": "ev-nba-new"}
    _partial_nba = {
        "pulled_at": _t1, "source": app.MENU_SOURCE,
        "verified": True, "sport": "nba", "markets": [_nba_new],
        "sports": {"nba": {"games": 3, "pulled_at": _t1}},
        "event_menus": {"ev-nba-new": {"event_id": "ev-nba-new"}}}
    _merged = app.merge_sport_pull(_base_slate, _partial_nba)
    check("v12.3: merge replaces only the pulled sport's "
          "slice (identity + order of the rest untouched)",
          [m["id"] for m in _merged["markets"]]
          == ["nfl1", "nba-new1", "soc1"]
          and _merged["markets"][0] is _nfl_m
          and _merged["markets"][2] is _soc_m)
    check("v12.3: merge keeps each sport's own stamp — the "
          "unpulled sport is not freshened",
          _merged["sports"]["nfl"]["pulled_at"] == _t0
          and _merged["sports"]["nba"]["pulled_at"] == _t1
          and _merged["pulled_at"] == _t1
          and _merged["verified"] is True)
    check("v12.3: merge swaps event menus for the pulled "
          "sport's games only",
          set(_merged["event_menus"])
          == {"ev-nfl", "ev-nba-new"})
    _bad_partial = {
        "pulled_at": _t1, "source": app.MENU_SOURCE,
        "verified": False, "sport": "nba", "markets": [],
        "sports": {"nba": {"error": "RuntimeError: stub offline",
                           "attempted_at": _t1}},
        "event_menus": {}}
    _kept = app.merge_sport_pull(_base_slate, _bad_partial)
    check("v12.3: a failed scoped pull keeps the last-good "
          "slice, stamps untouched, error recorded",
          [m["id"] for m in _kept["markets"]]
          == ["nfl1", "nba-old1", "nba-old2", "soc1"]
          and _kept["sports"]["nba"].get("last_error")
          == "RuntimeError: stub offline"
          and _kept["sports"]["nba"]["pulled_at"] == _t0
          and _kept["pulled_at"] == _t0)
    _empty_partial = {
        "pulled_at": _t1, "source": app.MENU_SOURCE,
        "verified": True, "sport": "nba", "markets": [],
        "sports": {"nba": {"games": 0, "pulled_at": _t1}},
        "event_menus": {}}
    _emptied = app.merge_sport_pull(_base_slate, _empty_partial)
    check("v12.3: a landed pull with zero games truthfully "
          "empties the sport's slice",
          [m["id"] for m in _emptied["markets"]]
          == ["nfl1", "soc1"]
          and _emptied["sports"]["nba"]["games"] == 0)

    # the background menu harvest: menus only, token-guarded
    _pend_partial = {
        "pulled_at": _t1, "source": app.MENU_SOURCE,
        "verified": True, "sport": "nba", "markets": [_nba_new],
        "sports": {"nba": {"games": 3, "pulled_at": _t1,
                           "menus_pending": ["ev-nba-new"]}},
        "event_menus": {}}
    _pend = app.merge_sport_pull(_base_slate, _pend_partial)
    _harv = app.merge_menu_harvest(
        _pend, "nba",
        {"ev-nba-new": {"event_id": "ev-nba-new",
                         "markets": []},
         "ev-not-on-slate": {"event_id": "ev-not-on-slate"}},
        _t1)
    check("v12.3: background harvest merges only the pulled "
          "sport's on-slate menus, clears its pending marker, "
          "and freshens no stamp",
          _harv is not None
          and set(_harv["event_menus"])
          == {"ev-nfl", "ev-nba-new"}
          and "menus_pending" not in _harv["sports"]["nba"]
          and _harv["sports"]["nba"]["pulled_at"] == _t1
          and _harv["pulled_at"] == _t1
          and [m["id"] for m in _harv["markets"]]
          == ["nfl1", "nba-new1", "soc1"])
    _stale = app.merge_menu_harvest(
        _pend, "nba",
        {"ev-nba-new": {"event_id": "ev-nba-new"}}, _t0)
    check("v12.3: a stale-token harvest is dropped whole — "
          "it cannot overwrite a fresher pull's menus or "
          "clear its pending marker",
          _stale is None
          and _pend["sports"]["nba"].get("menus_pending")
          == ["ev-nba-new"]
          and set(_pend["event_menus"]) == {"ev-nfl"})

    # verdicts on an accumulated slate == fresh per-sport
    _nf = [dict(m) for m in _rec["markets"]
           if m.get("sport") == "nfl"][:3]
    _nb = [dict(m) for m in _rec["markets"]
           if m.get("sport") == "ncaaf"][:3]

    def _part(sport, mkts):
        return {"pulled_at": _rec["pulled_at"],
                "source": app.MENU_SOURCE, "verified": True,
                "sport": sport, "markets": mkts,
                "sports": {sport: {"games": 1,
                                   "pulled_at":
                                   _rec["pulled_at"]}},
                "event_menus": {}}
    _acc = app.merge_sport_pull(
        app.merge_sport_pull(None, _part("nfl", _nf)),
        _part("ncaaf", _nb))
    _acc_v, _acc_c = app._price_markets_cached(
        _acc["markets"], _acc, {})
    _fresh_v = []
    for _mm in (_nf, _nb):
        _v, _c = app._price_markets_cached(
            _mm, {**_acc, "markets": _mm}, {})
        _fresh_v += _v
    check("v12.3: verdicts on an accumulated slate equal "
          "fresh per-sport pricing",
          len(_nf) == 3 and len(_nb) == 3
          and _acc["markets"] == _nf + _nb
          and _acc_v == _fresh_v)

    # the chooser on a fresh boot + the auto-pull's target
    page4 = FakePage()
    app.main(page4)
    sw4 = page4.controls[1]
    board4 = sw4.content
    _dds = [c for c in walk(board4)
            if type(c).__name__ == "Dropdown"]
    _chooser = [d for d in _dds
                if len(getattr(d, "options", None) or []) == 17]
    check("v12.3: the board band carries a sport chooser "
          "listing all 17 event types, defaulting to the "
          "persisted sport",
          len(_chooser) == 1
          and [o.key for o in _chooser[0].options]
          == list(b5.FANDUEL_EVENT_TYPES)
          and _chooser[0].value == app.load_chosen_sport())
    check("v12.3: the auto-pull loop ticks the scoped "
          "worker, not the full pull",
          "run_thread(_sport_pull_worker, True)" in _src
          and "run_thread(_pull_worker, True)" not in _src)
    check("v12.28: an auto tick loads the viewed sport alone "
          "(auto_pull_sport truth table)",
          app.auto_pull_sport("nba", "soccer") == "nba"
          and app.auto_pull_sport("ncaaf", "soccer") == "nfl"
          and app.auto_pull_sport("all", "soccer") == "soccer"
          and app.auto_pull_sport(None, "soccer") == "soccer"
          and app.auto_pull_sport("all", None) == "nfl"
          and "auto_pull_sport(state.get(\"sport_view\")"
          in _src)
    # v12.29: the metal categories + sport category names.
    _gold_kw = dict(priced=True, grade="A", phi_edge_pts=5.0,
                    raw_edge_pts=7.0, pess_edge_pts=3.5,
                    cal_state="CALIBRATED", benched=False,
                    killed=False, fragile=False,
                    bias_favours=False, record_less=False,
                    coherence_flags=[], mechanism="soft-market")
    _gv, _gr = b5.verdict_ladder(**_gold_kw)
    _sv, _sr = b5.verdict_ladder(**{**_gold_kw,
                                    "record_less": True,
                                    "pess_edge_pts": 12.0})
    check("v12.29: GOLDEN is the ladder's GOLDEN BET exactly; "
          "a record-less lane at +12.0 is STEEL, never golden",
          _gv == "GOLDEN BET"
          and b5.metal_for_verdict(_gv) == "GOLDEN"
          and _sv == "RISK BET (BET)"
          and b5.metal_for_verdict(_sv) == "STEEL"
          and b5.metal_for_verdict("BET HERE") == "SILVER"
          and b5.metal_for_verdict("RISK BET (DO NOT BET)")
          is None
          and b5.metal_for_verdict("DO NOT BET") is None
          and b5.metal_for_verdict(None) is None)
    check("v12.29: every verdict dict carries its metal "
          "(stamped centrally in _verdict)",
          b5._verdict({}, "PRICED",
                      verdict="GOLDEN BET")["metal"] == "GOLDEN"
          and b5._verdict({}, "PRICED",
                          verdict="BET HERE")["metal"]
          == "SILVER"
          and b5._verdict({}, "UNPRICED")["metal"] is None)
    check("v12.29: categories are named for the sport, not "
          "the league (American football / Hockey / "
          "Basketball), on the board labels and the card's "
          "own label copy alike",
          app.SPORT_LABELS["nfl"] == "American football"
          and app.SPORT_LABELS["ncaaf"] == "College football"
          and app.SPORT_LABELS["nba"] == "Basketball"
          and app.SPORT_LABELS["nhl"] == "Hockey"
          and app.SPORT_LABELS["mlb"] == "Baseball"
          and app._v11_SPORT_LABELS["nfl"]
          == "American football"
          and app._v11_SPORT_LABELS["nhl"] == "Hockey")
    check("v12.29: Silver and Steel are board Show filters "
          "beside Golden, in ladder order",
          [k for k, _t in app.SHOW_MODES]
          == ["all", "priced", "golden", "silver", "steel",
              "quick", "nodnb"])

    # drive the chooser + Pull end to end on stubs: the
    # saved snapshot must show ONLY nba refreshed.
    _fetch_calls.clear()
    _menu_calls.clear()
    b5.fd_get = _stub_get
    b5.fd_parse_sport_page = _stub_parse
    b5.fd_event_menu = _stub_event_menu
    try:
        _chooser[0].on_select(SimpleNamespace(
            control=SimpleNamespace(value="nba")))

        def _btn_label(c):
            t = getattr(c, "text", None)
            if t:
                return t
            ct = getattr(c, "content", None)
            if isinstance(ct, str):
                return ct
            return getattr(ct, "value", None)
        _pull_btns = [c for c in walk(board4)
                      if type(c).__name__ == "Button"
                      and _btn_label(c) == "Pull"]
        check("v12.3: the band's Pull action is present",
              len(_pull_btns) == 1)
        if _pull_btns:
            _pull_btns[0].on_click(SimpleNamespace())
        _snap = json.load(open(os.path.join(
            STORAGE, "Bet_Finder-last-pull.json")))
        _snap_nba = [m for m in _snap["markets"]
                     if m.get("sport") == "nba"]
        # BUILD 60 re-pin (was: the manual Pull refreshed
        # ONLY the chosen sport): a manual Pull now FIRST
        # refreshes the chosen sport scoped, THEN the same
        # worker chains the remaining sports — each as its
        # own partial slice under its own stamp, skipping
        # routed duplicates (ncaaf rides nfl's page: the
        # stub parser stamps only nfl, so the fixture's
        # ncaaf slice is truthfully replaced by the nfl
        # pull and no ncaaf slice remains) — snapshot saved
        # with all sports at the end, one final render.
        # Under the stubs every sport yields 3 markets and
        # the fetch count is deterministic: nba 2 (page +
        # custom page) first, then the chain in
        # FANDUEL_EVENT_TYPES order — nfl 2, nhl 2, the
        # other 14 sports 1 each = 20 fetches, none of them
        # the app-context tree.
        _chain_sports = [s for s in b5.FANDUEL_EVENT_TYPES
                         if s != "nba"]
        _exp_fetch_sports = []
        for _cs in ["nba"] + _chain_sports:
            _exp_fetch_sports.append(_cs)
            if _cs in ("nfl", "nba", "nhl"):
                _exp_fetch_sports.append(_cs)
        _got_fetch_sports = []
        for _e, _p in _fetch_calls:
            if _p.get("customPageId"):
                _got_fetch_sports.append(_p["customPageId"])
            else:
                _got_fetch_sports.append(next(
                    _s for _s, _tid
                    in b5.FANDUEL_EVENT_TYPES.items()
                    if _tid == _p.get("eventTypeId")))
        check("build 60 re-pin (was v12.3: choosing + pulling "
              "a sport refreshes only that sport): a manual "
              "Pull refreshes the chosen sport FIRST (scoped), "
              "then chains the remaining sports in the same "
              "worker — every sport lands as its own partial "
              "slice under its own stamp in the saved slate",
              len(_pull_btns) == 1
              and len(_snap_nba) == 3
              and all(m.get("home") in ("AAA", "CCC")
                      for m in _snap_nba)
              and set(_snap["sports"])
              == set(b5.FANDUEL_EVENT_TYPES)
              and all(
                  _snap["sports"][_s].get("slate_markets") == 3
                  and "pulled_at" in _snap["sports"][_s]
                  for _s in b5.FANDUEL_EVENT_TYPES)
              and len(_snap["markets"])
              == 3 * len(b5.FANDUEL_EVENT_TYPES)
              and all(
                  sum(1 for m in _snap["markets"]
                      if m.get("sport") == _s) == 3
                  for _s in b5.FANDUEL_EVENT_TYPES)
              and "ncaaf" not in {m.get("sport")
                                  for m in _snap["markets"]}
              and _got_fetch_sports == _exp_fetch_sports
              and len(_fetch_calls) == 20
              and not any("dataEntries" in (p or {})
                          for _e, p in _fetch_calls)
              and app.load_chosen_sport() == "nba"
              and any("Pulled Basketball" in t
                      and "Then pulled the rest of the board "
                      "sport by sport (16 more)" in t
                      for t in texts(board4)))
        check("v12.3: the background harvest follows the "
              "scoped pull — the saved slate carries the "
              "sport's menus, its pending marker cleared",
              {"stub-nba-1", "stub-nba-2"}
              <= set(_snap["event_menus"])
              and "menus_pending" not in
              _snap["sports"]["nba"])
    finally:
        b5.fd_get = _orig_fd_get
        b5.fd_parse_sport_page = _orig_parse
        b5.fd_event_menu = _orig_event_menu
        app.set_chosen_sport("nfl")

    # BUILD 60 re-base for the downstream drives: the
    # chained pull above truthfully replaced the whole
    # board with stub slices (the fixture's priced NFL /
    # NCAAF markets are gone — that IS the new behavior,
    # pinned above). The v12.4+ drives below test board
    # rendering, armor, gold and expansion on a PRICED
    # fixture slate, so the standing snapshot is re-based
    # to the pre-chain accumulated shape — the fixture
    # record plus the stub NBA slice the scoped pull
    # landed (with its harvest menus) — exactly the slate
    # those drives were written against. The chained
    # snapshot itself was already asserted in full above;
    # nothing downstream reads it.
    _nba_entry_rb = dict(_snap["sports"]["nba"])
    _nba_entry_rb.pop("menus_pending", None)
    _stub_menus_rb = {k: v for k, v in
                      (_snap.get("event_menus") or {}).items()
                      if str(k).startswith("stub-nba")}
    _restore_rb = app.merge_sport_pull(
        json.loads(json.dumps(_rec)),
        {"pulled_at": _nba_entry_rb.get("pulled_at"),
         "source": app.MENU_SOURCE, "verified": True,
         "sport": "nba",
         "markets": [m for m in _snap["markets"]
                     if m.get("sport") == "nba"],
         "sports": {"nba": _nba_entry_rb},
         "event_menus": _stub_menus_rb})
    with open(os.path.join(
            STORAGE, "Bet_Finder-last-pull.json"), "w") as _fh:
        json.dump(_restore_rb, _fh)
    check("build 60 re-base: downstream drives start from "
          "the fixture slate + the stub NBA slice (the "
          "pre-chain accumulated shape)",
          len(_restore_rb["markets"])
          == len(_rec["markets"]) + 3
          and {m.get("sport") for m in _restore_rb["markets"]}
          == {"nfl", "ncaaf", "nba"}
          and set(_stub_menus_rb)
          == {"stub-nba-1", "stub-nba-2"})

    # ---------- v12.4 startup / dropdowns / diet ----------
    # startup.wav: exists, <25KB, valid WAV, ~700 ms
    _sp = os.path.join(HERE, "assets", "sounds", "startup.wav")
    _sok = os.path.exists(_sp) and os.path.getsize(_sp) < 25000
    if _sok:
        try:
            with _wave.open(_sp) as _w:
                _sdur = _w.getnframes() / _w.getframerate()
            _sok = 0.6 <= _sdur <= 0.8
        except Exception:
            _sok = False
    check("v12.4: startup.wav exists, <25KB, valid WAV of "
          "~700 ms", _sok)
    check("v12.4: the sound registry carries exactly the "
          "four sounds",
          set(app.SOUND_FILES)
          == {"tick", "confirm", "golden", "startup"})

    # the auto-pull gate: never before the first user pull,
    # never while busy, only on a full interval
    _now = 10000.0
    check("v12.4: auto-pull gate — unarmed never ticks, "
          "armed ticks only on a full quiet interval",
          app.auto_pull_should_tick(False, False, 0.0, _now)
          is False
          and app.auto_pull_should_tick(True, True, 0.0, _now)
          is False
          and app.auto_pull_should_tick(
              True, False, _now - 60, _now) is False
          and app.auto_pull_should_tick(
              True, False, _now - app.AUTO_PULL_INTERVAL_S,
              _now) is True
          and app.auto_pull_should_tick(
              True, False, _now - 10, _now, interval=5) is True)
    check("v12.4: the loop consults the gate, and exactly the "
          "three user pull actions arm it",
          "auto_pull_should_tick(" in _src
          and _src.count('state["pull_armed"] = True') == 3)

    # the chooser's cold default is soccer; a persisted pick
    # still wins; unknown values normalize to soccer
    _sport_file = os.path.join(STORAGE,
                               "Bet_Finder-sport.json")
    _prev_sport = app.load_chosen_sport()
    try:
        if os.path.exists(_sport_file):
            os.remove(_sport_file)
        _cold = app.load_chosen_sport()
        _norm = app.set_chosen_sport("not-a-sport")
    finally:
        app.set_chosen_sport(_prev_sport)
    check("v12.4: first-pull chooser default is soccer "
          "(persisted picks still win)",
          _cold == "soccer" and _norm == "soccer"
          and app.load_chosen_sport() == _prev_sport)

    # the startup sound fires exactly once per cold boot
    _played = []
    _orig_play = app.play_sound
    app.play_sound = lambda name: _played.append(name)
    try:
        page5 = FakePage()
        app.main(page5)
    finally:
        app.play_sound = _orig_play
    check("v12.4: play_sound('startup') is invoked exactly "
          "once on a cold boot",
          _played == ["startup"], f"played={_played}")
    # ...and it no-ops when muted (a fake control counts plays)
    _plays = {"n": 0}
    _real_ctrl = app._SOUND["controls"].get("startup")
    app._SOUND["controls"]["startup"] = SimpleNamespace(
        play=lambda: _plays.__setitem__("n", _plays["n"] + 1))
    try:
        app.set_sound_enabled(False)
        app.play_sound("startup")
        _muted_plays = _plays["n"]
        app.set_sound_enabled(True)
        app.play_sound("startup")
    finally:
        if _real_ctrl is not None:
            app._SOUND["controls"]["startup"] = _real_ctrl
        app.set_sound_enabled(True)
    check("v12.4: the startup sound no-ops when muted, "
          "plays when on",
          _muted_plays == 0 and _plays["n"] == 1)

    # the two board dropdowns on a fresh boot: exact option
    # sets, startup values, zero board switches; driving the
    # sport view filters the cards to that sport alone
    sw5 = page5.controls[1]
    board5 = sw5.content
    bsw5 = [c for c in walk(board5)
            if type(c).__name__ == "AnimatedSwitcher"]
    cards5 = bsw5[0].content
    # page5 restores the accumulated snapshot the v12.3 drive
    # left on disk (fixture sports + the stub NBA slice) — the
    # sport-view options must mirror THAT slate's sports.
    _snap5 = json.load(open(os.path.join(
        STORAGE, "Bet_Finder-last-pull.json")))
    _pres5 = []
    for _m5 in _snap5["markets"]:
        _s5 = _m5.get("sport")
        if _s5 is not None and _s5 not in _pres5:
            _pres5.append(_s5)
    _ord5 = ["nfl", "ncaaf", "nba", "nhl", "mlb", "soccer"]
    _pres5.sort(key=lambda s: _ord5.index(s)
                if s in _ord5 else 99)
    _exp5 = ["all"] + _pres5
    _dds5 = [c for c in walk(cards5)
             if type(c).__name__ == "Dropdown"]
    _show5 = next(d for d in _dds5
                  if [o.key for o in d.options]
                  == [k for k, _t in app.SHOW_MODES])
    _sv5 = next(d for d in _dds5
                if [o.key for o in d.options] == _exp5)
    check("v12.4: the board's Show dropdown carries exactly "
          "the seven views, in order, with their labels",
          [o.key for o in _show5.options]
          == ["all", "priced", "golden", "silver", "steel",
              "quick", "nodnb"]
          and [o.text for o in _show5.options]
          == [t for _k, t in app.SHOW_MODES])
    # build 61 re-pin (was v12.4: startup values are All/All):
    # §8a state restore intentionally restores the sport
    # view + Show filter across cold starts, so a fresh boot
    # over shared storage opens on the PERSISTED values, not
    # All/All — earlier drives in this same process set and
    # persisted them. The substance kept: exact option sets,
    # no Switch controls, and the dropdown values equal the
    # persisted ui-state (All/All when nothing is persisted).
    _ui5 = app.load_ui_state()
    check("v12.4: the Board shows dropdown is All sports + "
          "the slate's sports, at its startup values",
          [o.key for o in _sv5.options] == _exp5
          and _sv5.value == (_ui5.get("sport_view") or "all")
          and _show5.value == (_ui5.get("show") or "all")
          and not any(type(c).__name__ == "Switch"
                      for c in walk(board5)))
    _show5.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))
    _sv5.on_select(SimpleNamespace(
        control=SimpleNamespace(value="nfl")))
    _n_nfl = sum(1 for m in _snap5["markets"]
                 if m.get("sport") == "nfl")
    _find_ct = sum(1 for c in walk(cards5)
                   if type(c).__name__ == "GestureDetector")
    check("v12.4: sport-view drive shows only NFL cards",
          _find_ct == min(_n_nfl, app.CARD_PAGE),
          f"cards={_find_ct} nfl={_n_nfl}")
    # v12.4.3 armor: poison ONE sport's builds — the board
    # must keep the other sport's real cards AND land the
    # drawn fallback row for the poisoned sport (the device
    # blank-board failure mode, made impossible and
    # self-reporting). v12.11 re-home: the poison seam is
    # the internal builder (_card_control); the fallback is
    # asserted as a drawn image — a bare Image child of the
    # card list whose bytes equal a direct fallback draw
    # for some poisoned-sport market, decoding at row
    # geometry — and real detector cards survive beside it.
    _orig_bmc = app._card_control

    def _poison(mkt, verdict, rec, quotes, **kw):
        if mkt.get("sport") == "ncaaf":
            raise RuntimeError("probe-boom")
        return _orig_bmc(mkt, verdict, rec, quotes, **kw)
    app._card_control = _poison
    try:
        _sv5.on_select(SimpleNamespace(
            control=SimpleNamespace(value="all")))
    finally:
        app._card_control = _orig_bmc
    _lists5b = [c for c in walk(cards5)
                if type(c).__name__ == "Column"]
    _clist5b = max(_lists5b, key=lambda c: sum(
        1 for x in getattr(c, "controls", [])
        if type(x).__name__ == "GestureDetector"))
    _fb_expect = {
        app._card_fallback_png(_m, _v,
                               RuntimeError("probe-boom"))
        for _m, _v in zip(_snap5["markets"],
                          b5.run_slate(_snap5,
                                       print_out=False))
        if _m.get("sport") == "ncaaf"}
    _fb_landed = [x for x in _clist5b.controls
                  if type(x).__name__ == "Image"
                  and getattr(x, "src", None) in _fb_expect]
    check("v12.4.3 armor: a raising card build cannot empty "
          "the board — fallback card prints the error, real "
          "cards survive",
          bool(_fb_landed)
          and _PIL_Image.open(io.BytesIO(
              _fb_landed[0].src)).size == (1170, 177)
          and any(type(x).__name__ == "GestureDetector"
                  for x in _clist5b.controls))

    # the serialization smoke gate's coverage, kept: scan
    # THIS fully-driven board tree for set-valued control
    # fields — the 11.0.1 crash class. (The comment this
    # replaces credited the old golden startup view for the
    # small boot tree; the scan never depended on it.)
    import dataclasses as _dc

    def _set_hits(_v, _depth=0):
        if _depth > 12:
            return 0
        if isinstance(_v, (set, frozenset)):
            return 1
        if isinstance(_v, dict):
            return sum(_set_hits(x, _depth + 1)
                       for x in _v.values())
        if isinstance(_v, (list, tuple)):
            return sum(_set_hits(x, _depth + 1) for x in _v)
        if _dc.is_dataclass(_v) and not isinstance(_v, type):
            _n = 0
            for _f in _dc.fields(_v):
                try:
                    _n += _set_hits(getattr(_v, _f.name),
                                    _depth + 1)
                except Exception:
                    pass
            return _n
        return 0
    _hits5 = 0
    _seen5 = 0
    _roots5 = list(page5.controls)
    if page5.navigation_bar is not None:
        _roots5.append(page5.navigation_bar)
    for _r5 in _roots5:
        for _c5 in walk(_r5):
            _seen5 += 1
            if _dc.is_dataclass(_c5) \
                    and not isinstance(_c5, type):
                for _f5 in _dc.fields(_c5):
                    try:
                        _hits5 += _set_hits(getattr(_c5, _f5.name))
                    except Exception:
                        pass
    check("v12.11 re-pin (was v12.4, floor re-pinned in "
          "v12.7 and kept in v12.8): the full board tree "
          "carries no set-valued control fields (smoke-gate "
          "coverage, kept) — the seen floor is re-pinned "
          "to 80 in v12.11: an image card is two controls "
          "(detector + image) where 11's widget card was "
          "dozens, so the same fully-driven tree now walks "
          "at 95; the gate's substance (zero set-valued "
          "fields) is unchanged",
          _seen5 > 80 and _hits5 == 0,
          f"seen={_seen5} hits={_hits5}")

    # the splash builder: emblem + wordmark + gold sweep, and
    # the loop budget stands (splash pulse is the same key)
    _splash = app.build_splash()
    _imgs = [c for c in walk(_splash)
             if type(c).__name__ == "Image"]
    check("v12.4: the splash centers the new emblem, the "
          "Scare Bets wordmark and one gold sweep line",
          len(_imgs) == 1
          and _imgs[0].src == "assets/icon.png"
          and any(t == "SCARE " for t in texts(_splash))
          and any(t == "BETS" for t in texts(_splash))
          and any(getattr(c, "gradient", None)
                  is app.GOLD_GRADIENT
                  for c in walk(_splash))
          and len(app._PULSE_TARGETS.get("splash") or []) == 1
          and len(app.PULSE_PERIODS) <= 6)
    _glow1 = (app._PULSE_TARGETS.get("splash") or [None])[0]
    check("v12.4.1: the splash is BORN VIEWABLE — every "
          "element at its final opacity from the first frame "
          "(only the breathing glow layer starts dark)",
          all(getattr(c, "opacity", 1) in (None, 1, 1.0)
              for c in walk(_splash) if c is not _glow1))
    _stamp5 = next(
        (c for c in walk(page5)
         if type(c).__name__ == "Text"
         and str(getattr(c, "value", "")).startswith("Menu:")),
        None)
    check("v12.4.2: the header menu stamp ellipsizes inside "
          "its row — no Flutter overflow at phone width (the "
          "error stripe on the Pilot's 17:43 screenshot)",
          _stamp5 is not None
          and _stamp5.expand
          and str(_stamp5.overflow) == "TextOverflow.ELLIPSIS")

    # render diet: the harvest worker saves and renders
    # nothing (source-pinned — the worker is a closure, so
    # its body is sliced from the shell source)
    _hw = _src[_src.index("def _menu_harvest_worker"):
               _src.index("def _sport_pull_worker")]
    check("v12.4: harvest completion renders nothing — it "
          "merges menus and saves the snapshot only",
          "save_snapshot" in _hw and "render_" not in _hw
          and "page.update" not in _hw)

    # ---------- v12.6 motion (gold checks re-pinned in
    # v12.11: cards are drawn pictures — the gold lives in
    # the drawing (stripe + wash on Board rows, border +
    # wash on Finds tickets); view-level settles and the
    # glow-owned pulse key stand) ----------
    # Fabricate GOLDEN BET cards on page5's board: the first
    # two markets the patched builder sees get an injected
    # GOLDEN BET verdict (the fixture pull has none). The
    # board is at Show=all / sport=all from the v12.4 drives.
    _orig_bmc6 = app._card_control
    _orig_distill6 = app.distill_finds
    _gold_keys6 = []
    _gold_set6 = set()

    def _mkey6(mkt):
        return mkt.get("fd_market_id") or (
            mkt.get("sport"), mkt.get("away"),
            mkt.get("home"), mkt.get("name"))

    def _gold_bmc(mkt, verdict, rec, quotes, **kw):
        _k6 = _mkey6(mkt)
        if _k6 not in _gold_set6 and len(_gold_keys6) < 2:
            _gold_keys6.append(_k6)
            _gold_set6.add(_k6)
        if _k6 in _gold_set6:
            verdict = dict(verdict)
            verdict["verdict"] = "GOLDEN BET"
        return _orig_bmc6(mkt, verdict, rec, quotes, **kw)

    def _gold_distill(markets, verdicts):
        _g, _f, _fl, _c = _orig_distill6(markets, verdicts)
        _moved = [t for t in _f if _mkey6(t[0]) in _gold_set6]
        _rest = [t for t in _f if _mkey6(t[0]) not in _gold_set6]
        return _moved + _g, _rest, _fl, _c

    app._card_control = _gold_bmc
    try:
        # pull-order sort for this drive: the accumulated
        # slate prices to many real goldens and the verdict
        # sort would fill the whole first page with them —
        # pull order mixes the two injected goldens (the
        # first two built) with plain cards in the animated
        # first eight.
        _sort6 = next(c for c in walk(cards5)
                      if type(c).__name__ == "Dropdown"
                      and [o.key for o in c.options]
                      == [k for k, _t in app.SORT_MODES])
        _sort6.on_select(SimpleNamespace(
            control=SimpleNamespace(value="pull")))
        _price6 = next(c for c in walk(cards5)
                       if type(c).__name__ == "Button"
                       and getattr(c, "content", None)
                       == "Price Slate")
        _price6.on_click(SimpleNamespace())
    finally:
        app._card_control = _orig_bmc6
    _lists6 = [c for c in walk(cards5)
               if type(c).__name__ == "Column"]
    _clist6 = max(_lists6, key=lambda c: sum(
        1 for x in getattr(c, "controls", [])
        if type(x).__name__ == "GestureDetector"))
    _cards6 = [x for x in _clist6.controls
               if type(x).__name__ == "GestureDetector"]
    _gcard6 = _cards6[0] if _cards6 else None

    def _stripe6(c):
        return _PIL_Image.open(io.BytesIO(
            c.content.src)).getpixel((4, 88))
    _gold6 = next((c for c in _cards6
                   if _stripe6(c) == (245, 196, 81)), None)
    _gim6 = _PIL_Image.open(io.BytesIO(
        _gold6.content.src)) if _gold6 is not None else None
    _wash6 = _gim6.getpixel((600, 6)) if _gim6 else None
    check("v12.11: a golden card is a drawn row \u2014 gold "
          "stripe, gold wash across the top rows, no data "
          "tag, no entrance/bloom state (re-homes the "
          "v12.8 construction pin)",
          _gold6 is not None
          and _wash6 is not None
          and _wash6 != app._rgb(app.CARD_BG)
          and _wash6[0] > 30
          and getattr(_gold6, "data", None) is None
          and _gold6.animate_scale is None
          and _gold6.animate_offset is None
          and getattr(_gold6, "opacity", 1) == 1)
    _plain6 = next((c for c in _cards6
                    if _stripe6(c) != (245, 196, 81)), None)
    check("v12.8: non-golden cards carry no entrance state "
          "either (no scale, no offset animation)",
          _plain6 is not None
          and _plain6.animate_scale is None
          and _plain6.animate_offset is None)
    _tg6 = app._PULSE_TARGETS.get("golden") or []
    check("v12.7 re-pin (was v12.6 board gold bars): the "
          "board render publishes NO card bars to the golden "
          "pulse — the key stays empty or glow-only (no "
          "height-3 bar targets)",
          all(getattr(t, "height", None) != 3 for t in _tg6),
          f"targets={len(_tg6)}")

    # Finds: route the same two markets into the golden
    # loop — the pulse set must lead with the glow bar.
    app._card_control = _gold_bmc
    app.distill_finds = _gold_distill
    try:
        _seg6 = next(c for c in walk(board5)
                     if type(c).__name__ == "SegmentedButton")
        _seg6.on_change(SimpleNamespace(
            control=SimpleNamespace(selected={"finds"})))
    finally:
        app._card_control = _orig_bmc6
        app.distill_finds = _orig_distill6
    _betfi6 = bsw5[0].content
    _tg6f = app._PULSE_TARGETS.get("golden") or []
    check("v12.7 re-pin (was v12.6 Finds pulse set): the "
          "Finds golden pulse is the glow bar ALONE — no "
          "card bars ride it anymore",
          len(_tg6f) == 1
          and _tg6f[0].height == 6
          and _tg6f[0].bgcolor == app.GOLD,
          f"targets={len(_tg6f)}")
    def _gold_ticket6(c):
        _im = _PIL_Image.open(io.BytesIO(c.content.src))
        return _im.size == (1170, 408) \
            and _im.getpixel((2, 204)) == (245, 196, 81) \
            and _im.getpixel((600, 6)) != app._rgb(app.CARD_BG)
    _fcards6 = [c for c in walk(_betfi6)
                if type(c).__name__ == "GestureDetector"
                and _gold_ticket6(c)]
    check("v12.11: a Finds golden card is a drawn ticket "
          "\u2014 gold border + gold wash on the ticket "
          "(re-homes the v12.8 construction pin)",
          len(_fcards6) >= 1)
    check("v12.6: the board segment switch settles the "
          "incoming segment view (scale + offset animations "
          "armed, two-update)",
          _betfi6.animate_scale is not None
          and _betfi6.animate_offset is not None
          and _betfi6.scale is not None
          and _betfi6.scale.scale == 1.0)
    _seg6.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"all"})))

    # page transition: nav to Lab settles the incoming view
    page5.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=2)))
    _lab6 = sw5.content
    check("v12.6: show() settles the incoming view on a "
          "page transition",
          _lab6.animate_scale is not None
          and _lab6.animate_offset is not None
          and _lab6.scale is not None
          and _lab6.scale.scale == 1.0)
    page5.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=3)))
    _stage6 = sw5.content
    _pseg6 = next(c for c in walk(_stage6)
                  if type(c).__name__ == "SegmentedButton")
    _pseg6.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"coverage"})))
    _psw6 = next(c for c in walk(_stage6)
                 if type(c).__name__ == "AnimatedSwitcher")
    check("v12.6: the panel segment switch settles the "
          "incoming segment container",
          _psw6.content.animate_scale is not None
          and _psw6.content.animate_offset is not None
          and _psw6.content.scale is not None
          and _psw6.content.scale.scale == 1.0)
    _pseg6.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"charts"})))
    _vbtn6 = next(c for c in walk(_stage6)
                  if type(c).__name__ == "Button"
                  and getattr(c, "content", None)
                  == "Full screen — charts")
    _vbtn6.on_click(SimpleNamespace())
    _sheet6 = page5.overlay[-1] if page5.overlay else None
    check("v12.6: the full-screen viewer opens with a "
          "0.96 -> 1.0 settle (240 ms), ending at identity",
          _sheet6 is not None
          and _sheet6.animate_scale is not None
          and _sheet6.animate_scale.duration == 240
          and _sheet6.scale is not None
          and _sheet6.scale.scale == 1.0)

    # the settle helper obeys the same visibility law as
    # the card entrance: no opacity assignment anywhere in
    # its body (source pin)
    _si = _src[_src.index("def _settle_in"):
               _src.index("def build_card_safe")]
    check("v12.6: _settle_in never touches opacity "
          "(source pin — the load-bearing-visibility rule)",
          ".opacity" not in _si)

    # ---------- v12.7.1 one lock ----------
    # Every screen update is serialized through ONE module
    # RLock: the pulse ticks, every list-mutating render, the
    # nav swap, the workers' trailing updates — so a pulse
    # tick can never interleave with a render's bulk patch
    # (the on-device torn-patch / blank-board failure).
    import threading as _threading
    _lk = app._UPDATE_LOCK
    _lk_acq = _lk.acquire(timeout=2)
    _lk_re = _lk.acquire(timeout=2) if _lk_acq else False
    if _lk_re:
        _lk.release()
    if _lk_acq:
        _lk.release()
    check("v12.7.1: _UPDATE_LOCK is a module-level RLock "
          "(re-acquirable by its holder)",
          _lk_acq and _lk_re)

    def _fn_slice7(name):
        i = _src.index(f"def {name}")
        j = _src.index("\n    def ", i + 1)
        return _src[i:j]

    _pulse_src = _src[_src.index("def ice_pulse_loop"):
                      _src.index("def start_pulse")]
    check("v12.7.1: ice_pulse_loop wraps its tick in "
          "_UPDATE_LOCK (inside the while — never held "
          "across a wait)",
          "with _UPDATE_LOCK:" in _pulse_src
          and _pulse_src.index("with _UPDATE_LOCK:")
          > _pulse_src.index("while not stop.is_set():"))
    check("v12.7.1: render_cards runs inside _UPDATE_LOCK "
          "(source pin)",
          "_UPDATE_LOCK" in _fn_slice7("render_cards"))
    check("v12.7.1: render_betfi runs inside _UPDATE_LOCK "
          "(source pin)",
          "_UPDATE_LOCK" in _fn_slice7("render_betfi"))
    check("v12.7.1: render_protected runs inside "
          "_UPDATE_LOCK (source pin)",
          "_UPDATE_LOCK" in _fn_slice7("render_protected"))
    _rc_src = _fn_slice7("render_cards")
    check("v12.7.1: render_cards writes the render receipt "
          "(source pin — the one-pending 0.35s re-assert it "
          "once scheduled was retired by 12.10's batched "
          "applier and exists nowhere in the app anymore)",
          "cards_receipt" in _rc_src
          and "Rendered:" in _rc_src
          and "_reassert_board" not in _src
          and "_REASSERT_PENDING" not in _src)

    # Concurrency guard: hammer pulse-style locked updates
    # from several threads WHILE repeatedly re-rendering the
    # board through its own Price Slate path. This guards OUR
    # lock discipline / deadlock-freedom — it does not claim
    # to reproduce the client's dropped patch.
    page7 = FakePage()
    app.main(page7)
    sw7 = page7.controls[1]
    board7 = sw7.content
    bsw7 = [c for c in walk(board7)
            if type(c).__name__ == "AnimatedSwitcher"]
    cards7 = bsw7[0].content
    _show7 = next(c for c in walk(cards7)
                  if type(c).__name__ == "Dropdown"
                  and [o.key for o in c.options]
                  == [k for k, _t in app.SHOW_MODES])
    _show7.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))

    def _btn_label7(c):
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _price7 = next(c for c in walk(cards7)
                   if type(c).__name__ == "Button"
                   and _btn_label7(c) == "Price Slate")
    _price7.on_click(SimpleNamespace())
    _lists7 = [c for c in walk(cards7)
               if type(c).__name__ == "Column"]
    _clist7 = max(_lists7, key=lambda c: sum(
        1 for x in getattr(c, "controls", [])
        if type(x).__name__ == "GestureDetector"))

    def _card_count7():
        return sum(1 for x in _clist7.controls
                   if type(x).__name__ == "GestureDetector")
    _expected7 = _card_count7()

    class _HammerCtrl:
        """A pulse-style target: opacity writes + update(),
        the update a no-op counter (the FakePage convention)."""

        def __init__(self):
            self.opacity = 1.0
            self.updates = 0

        def update(self):
            self.updates += 1

    _hammer = _HammerCtrl()
    _saved_golden7 = app._PULSE_TARGETS.get("golden")
    app._PULSE_TARGETS["golden"] = [_hammer]
    _errors7 = []
    _stop7 = _threading.Event()

    def _pulse_hammer():
        try:
            while not _stop7.is_set():
                # the pulse tick's exact shape: the whole
                # tick inside the one lock
                with app._UPDATE_LOCK:
                    for ctrl in list(
                            app._PULSE_TARGETS.get("golden")
                            or [])[:3]:
                        ctrl.opacity = 0.4
                        ctrl.update()
        except Exception as e:  # noqa: BLE001 - recorded
            _errors7.append(e)

    def _render_hammer():
        try:
            for _ in range(6):
                _price7.on_click(SimpleNamespace())
        except Exception as e:  # noqa: BLE001 - recorded
            _errors7.append(e)

    _ths7 = [_threading.Thread(target=_pulse_hammer)
             for _ in range(3)]
    _ths7 += [_threading.Thread(target=_render_hammer)
              for _ in range(3)]
    for _t in _ths7:
        _t.start()
    for _t in _ths7[3:]:
        _t.join()
    _stop7.set()
    for _t in _ths7[:3]:
        _t.join()
    app._PULSE_TARGETS["golden"] = _saved_golden7 or []
    check("v12.7.1: pulse-style locked updates hammered "
          "during repeated board renders — no exception "
          "escapes, no deadlock, and the board still holds "
          "exactly the expected cards",
          not _errors7 and _expected7 > 0
          and _card_count7() == _expected7
          and _hammer.updates > 0,
          f"errors={_errors7!r} final={_card_count7()} "
          f"expected={_expected7}")

    # ---------- v12.10 event-loop batched applier ----------
    check("v12.10: batched applier present — _run_apply + "
          "_dispatch_apply exist, jobs are dispatched via "
          "page.run_task, and the deferred re-ship exists "
          "nowhere in the app (source pins)",
          "async def _run_apply(" in _src
          and "def _dispatch_apply(" in _src
          and "page.run_task(_run_apply" in _src
          and "def _chunk3(" in _src
          and "_reassert_board" not in _src
          and "_REASSERT_PENDING" not in _src)
    check("v12.10: render_cards and render_betfi both "
          "dispatch apply jobs (source pins)",
          "_dispatch_apply(" in _fn_slice7("render_cards")
          and "_dispatch_apply(" in _fn_slice7("render_betfi"))

    # Functional: a fresh boot + the standard Price Slate
    # drive. The fake's run_task now executes dispatched
    # coroutines to completion, so when the drive returns
    # the applier must have run to completion: the board
    # holds the full card count, the receipt names it, and
    # the render arrived as a stream of updates (reset +
    # batches + finish), not one bulk patch.
    page10 = FakePage()
    app.main(page10)
    sw10 = page10.controls[1]
    board10 = sw10.content
    bsw10 = [c for c in walk(board10)
             if type(c).__name__ == "AnimatedSwitcher"]
    cards10 = bsw10[0].content
    _show10 = next(c for c in walk(cards10)
                   if type(c).__name__ == "Dropdown"
                   and [o.key for o in c.options]
                   == [k for k, _t in app.SHOW_MODES])
    _show10.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))

    def _btn_label10(c):
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _price10 = next(c for c in walk(cards10)
                    if type(c).__name__ == "Button"
                    and _btn_label10(c) == "Price Slate")
    _lists10 = [c for c in walk(cards10)
                if type(c).__name__ == "Column"]
    _clist10 = max(_lists10, key=lambda c: sum(
        1 for x in getattr(c, "controls", [])
        if type(x).__name__ == "GestureDetector"))

    def _card_count10():
        return sum(1 for x in _clist10.controls
                   if type(x).__name__ == "GestureDetector")
    _before10 = page10.updates
    _price10.on_click(SimpleNamespace())
    _delta10 = page10.updates - _before10
    _n10 = _card_count10()
    _receipt10 = next(
        (c for c in walk(cards10)
         if type(c).__name__ == "Text"
         and (getattr(c, "value", "") or "")
         .startswith("Rendered:")), None)
    check("v12.10: the applier runs to completion under "
          "the fake — after the Price Slate drive the board "
          "holds the full expected card count and the "
          "receipt names it",
          _n10 >= 10
          and _receipt10 is not None
          and _receipt10.value
          == f"Rendered: {_n10} cards on this board",
          f"cards={_n10} receipt="
          f"{getattr(_receipt10, 'value', None)}")
    check("v12.10: a board apply streams — reset + batches "
          "of <=3 + finish produce at least 4 page updates "
          "for one render (never one bulk patch)",
          _n10 >= 10 and _delta10 >= 4,
          f"updates during one render={_delta10} "
          f"cards={_n10}")

    # Supersession, driven directly against the applier: a
    # job whose stamp is already stale lands nothing (its
    # reset never runs); the current job lands fully; a job
    # superseded mid-stream stops before its next batch.
    _fp10 = FakePage()
    _cell10 = {"n": 2}
    _landed10 = []
    _resets10 = []

    def _job10(seq, tag, batches):
        return {"page": _fp10,
                "reset": lambda t=tag: _resets10.append(t),
                "batches": batches,
                "extend": lambda b: _landed10.extend(b),
                "finish": None,
                "is_current":
                    lambda s=seq: _cell10["n"] == s,
                "status": None}
    _lp10 = asyncio.new_event_loop()
    try:
        _lp10.run_until_complete(
            app._run_apply(_job10(1, "stale", [["x"]])))
        _lp10.run_until_complete(app._run_apply(
            _job10(2, "fresh", [["y1"], ["y2"]])))
        _flip10 = {"n": 0}

        def _flaky10():
            _flip10["n"] += 1
            return _flip10["n"] <= 2
        _landed10b = []
        _job10b = {"page": _fp10,
                   "reset": lambda: None,
                   "batches": [[1], [2], [3]],
                   "extend": lambda b: _landed10b.extend(b),
                   "finish": None,
                   "is_current": _flaky10,
                   "status": None}
        _lp10.run_until_complete(app._run_apply(_job10b))
    finally:
        _lp10.close()
    check("v12.10: supersession — a stale job lands "
          "nothing, the current job lands fully, and a job "
          "superseded mid-stream stops before its next "
          "batch",
          _landed10 == ["y1", "y2"]
          and _resets10 == ["fresh"]
          and _landed10b == [1],
          f"landed={_landed10} resets={_resets10} "
          f"mid-stream={_landed10b}")

    # ---------- v12.11: the ImageBoard (the mix) ----------
    # Board = Design C rows; Finds + Parse = Design B
    # tickets. (f) armor is covered above by the re-homed
    # v12.4.3 check (poisoned _card_control -> drawn
    # fallback row, byte-matched, real cards survive).
    # (a) the widget card system is gone from the source,
    # pillow is pinned, the bundled fonts exist.
    check("v12.11: widget card system deleted from source "
          "(no card builder, no depth-tile helper, no "
          "diagnostic ladder)",
          "def build_market_card" not in _src
          and "def _tile(" not in _src
          and "DIAGNOSTIC_LADDER" not in _src
          and "def _diag_" not in _src)
    check("v12.11: pillow pinned in requirements and the "
          "bundled DejaVu faces exist in assets/fonts",
          "pillow==12.3.0" in _req
          and all(os.path.exists(os.path.join(
              HERE, "assets", "fonts", _ff)) for _ff in (
                  "DejaVuSans.ttf", "DejaVuSans-Bold.ttf",
                  "DejaVuSansMono.ttf",
                  "DejaVuSansMono-Bold.ttf")))

    # (b) renderer determinism + geometry + pixels, BOTH
    # drawers, on one fixture market/verdict.
    _pairs11 = [(m, v) for m, v in zip(
        _rec["markets"], b5.run_slate(_rec, print_out=False))
        if v.get("p") is not None
        and m.get("price") is not None]
    _m11, _v11 = _pairs11[0]
    _e11 = app.market_edge_pts(_m11, _v11)
    _c11a = app.draw_row_c(_m11, _v11, _e11)
    _c11b = app.draw_row_c(_m11, _v11, _e11)
    _cim11 = _PIL_Image.open(io.BytesIO(_c11a))
    _b11a = app.draw_ticket_b(_m11, _v11, _e11)
    _b11b = app.draw_ticket_b(_m11, _v11, _e11)
    _bim11 = _PIL_Image.open(io.BytesIO(_b11a))
    check("v12.11: Design C row is deterministic, exactly "
          "1170x177, stripe pixel is the verdict color, "
          "headline zone carries ink-bright pixels",
          _c11a == _c11b and _cim11.size == (1170, 177)
          and _cim11.getpixel((4, 88))
          == app._card_accent_rgb(_v11)
          and any(max(_px) > 200 for _px in
                  _cim11.crop((42, 24, 540, 66)).getdata()))
    check("v12.11: Design B ticket is deterministic, "
          "exactly 1170x408, selection zone carries "
          "ink-bright pixels",
          _b11a == _b11b and _bim11.size == (1170, 408)
          and any(max(_px) > 200 for _px in
                  _bim11.crop((51, 84, 750, 150)).getdata()))
    _gv11 = dict(_v11)
    _gv11.update(verdict="GOLDEN BET", state="PRICED",
                 p=0.62, grade="A")
    _gc11 = _PIL_Image.open(io.BytesIO(
        app.draw_row_c(_m11, _gv11, 5.0)))
    _gb11 = _PIL_Image.open(io.BytesIO(
        app.draw_ticket_b(_m11, _gv11, 5.0)))
    _bg_rgb11 = app._rgb(app.CARD_BG)
    check("v12.11: GOLDEN draws carry the gold — C: gold "
          "stripe + wash; B: gold border + wash",
          _gc11.getpixel((4, 88)) == (245, 196, 81)
          and _gc11.getpixel((600, 6)) != _bg_rgb11
          and _gc11.getpixel((600, 6))[0] > 30
          and _gb11.getpixel((2, 204)) == (245, 196, 81)
          and _gb11.getpixel((600, 6)) != _bg_rgb11
          and _gb11.getpixel((600, 6))[0] > 30)
    check("v12.11: skeletons draw in both silhouettes "
          "(C row 1170x177, B ticket block 1170x408)",
          _PIL_Image.open(io.BytesIO(
              app.skeleton_cards()[0].src)).size
          == (1170, 177)
          and _PIL_Image.open(io.BytesIO(
              app.skeleton_cards(2, "B")[0].src)).size
          == (1170, 408))

    # (c)+(d)+(e): one fresh boot drives the standard
    # Price Slate path; every card on the Board byte-matches
    # a direct Design C draw, every card on Finds a direct
    # Design B draw; taps expand (byte-equal to direct
    # expanded draws) and the SLIP zone routes to the
    # Protected Slip panel.
    app._CARD_DETAILS_OPEN.clear()
    page11 = FakePage()
    app.main(page11)
    sw11 = page11.controls[1]
    board11 = sw11.content
    bsw11 = [c for c in walk(board11)
             if type(c).__name__ == "AnimatedSwitcher"]
    cards11 = bsw11[0].content
    _show11 = next(c for c in walk(cards11)
                   if type(c).__name__ == "Dropdown"
                   and [o.key for o in c.options]
                   == [k for k, _t in app.SHOW_MODES])
    _show11.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))

    def _btn_label11(c):
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _price11 = next(c for c in walk(cards11)
                    if type(c).__name__ == "Button"
                    and _btn_label11(c) == "Price Slate")
    _price11.on_click(SimpleNamespace())
    # The app's slate at this point in the run is the
    # CURRENT last-pull file (earlier drives grow the
    # accumulated snapshot) — the integration maps are
    # built from the very record the app just priced.
    _fresh11 = json.load(open(os.path.join(
        STORAGE, "Bet_Finder-last-pull.json")))
    _mkts11 = _fresh11["markets"]
    _vrd11 = b5.run_slate(_fresh11, print_out=False)
    _q11 = app.game_quotes(_mkts11)
    _ctx11 = app.lane_contexts(_mkts11)
    _cmap11 = {}
    for _m, _v in zip(_mkts11, _vrd11):
        _cmap11[app.draw_row_c(
            _m, _v, app.market_edge_pts(_m, _v))] = (_m, _v)

    def _board_dets11():
        _ls = [c for c in walk(cards11)
               if type(c).__name__ == "Column"]
        _cl = max(_ls, key=lambda c: sum(
            1 for x in getattr(c, "controls", [])
            if type(x).__name__ == "GestureDetector"))
        return [x for x in _cl.controls
                if type(x).__name__ == "GestureDetector"]
    _dets11 = _board_dets11()
    _receipt11 = next(
        (c for c in walk(cards11)
         if type(c).__name__ == "Text"
         and (getattr(c, "value", "") or "")
         .startswith("Rendered:")), None)
    check("v12.11: board integration — every Board card is "
          "a GestureDetector whose image byte-matches a "
          "direct Design C draw of the same inputs, and "
          "the receipt names the count",
          bool(_dets11)
          and all(c.content.src in _cmap11 for c in _dets11)
          and all(_PIL_Image.open(io.BytesIO(
              c.content.src)).size == (1170, 177)
              for c in _dets11)
          and _receipt11 is not None
          and _receipt11.value
          == f"Rendered: {len(_dets11)} cards on this board",
          f"dets={len(_dets11)} receipt="
          f"{getattr(_receipt11, 'value', None)}")

    def _tap11(det, x, y):
        det.on_tap(SimpleNamespace(
            control=det,
            local_position=SimpleNamespace(x=x, y=y)))
    # (d) C expansion. BUILD 60 re-pin: the controls-depth
    # mode (DEPTH_CONTROLS, the shipped setting) replaces
    # the drawn expansion — an expanded card's bitmap is
    # the FACE ONLY (byte-identical to the collapsed draw,
    # same height) and the depth rides as REAL controls
    # beneath it in the same list column. The intent is
    # unchanged (a tap expands the card and shows its
    # depth); the medium is the new behavior, so the pin
    # asserts the face bytes + the controls column: every
    # _depth_sections title for this market and the
    # Add to slip affordance.
    _det11 = _dets11[0]
    _m11b, _v11b = _cmap11[_det11.content.src]
    _tap11(_det11, 100, 10)

    def _board_cols11():
        _ls = [c for c in walk(cards11)
               if type(c).__name__ == "Column"]
        _cl = max(_ls, key=lambda c: sum(
            1 for x in getattr(c, "controls", [])
            if type(x).__name__
            in ("GestureDetector", "Column")))
        return [x for x in _cl.controls
                if type(x).__name__ == "Column"]
    _xcols11 = _board_cols11()
    _xcol11 = _xcols11[0] if len(_xcols11) == 1 else None
    _xdet11 = (_xcol11.controls[0]
               if _xcol11 is not None
               and len(_xcol11.controls) == 2 else None)
    _xdepth11 = (_xcol11.controls[1]
                 if _xcol11 is not None
                 and len(_xcol11.controls) == 2 else None)
    _sect11 = app._depth_sections(
        _m11b, _v11b, _fresh11, _q11, lane_ctx=_ctx11,
        edge_pts=app.market_edge_pts(_m11b, _v11b))
    _xtexts11 = texts(_xdepth11) if _xdepth11 is not None \
        else []
    _xbtns11 = [_btn_label11(c) for c in walk(_xdepth11)
                if type(c).__name__ == "Button"] \
        if _xdepth11 is not None else []
    check("build 60 re-pin (was v12.11: tapping a Board "
          "row expands it to a taller drawn expansion): "
          "tapping a Board row expands it — the face bitmap "
          "byte-matches the collapsed draw and the depth "
          "controls column beneath it carries every "
          "_depth_sections title + the Add to slip "
          "affordance",
          _xcol11 is not None
          and _xdet11 is not None
          and _xdet11.content.src == _det11.content.src
          and _PIL_Image.open(io.BytesIO(
              _xdet11.content.src)).size == (1170, 177)
          and _xdepth11 is not None
          and all(_t in _xtexts11 for _t, _l in _sect11)
          and "Add to slip" in _xbtns11
          and app._card_key(_m11b) in app._CARD_DETAILS_OPEN)
    if _xdet11 is not None:
        _tap11(_xdet11, 100, 10)
    check("v12.11: tapping the expanded row's body "
          "collapses it back to the collapsed draw",
          app._card_key(_m11b) not in app._CARD_DETAILS_OPEN
          and any(c.content.src == _det11.content.src
                  for c in _board_dets11()))
    app._CARD_DETAILS_OPEN.clear()

    # Finds: segment over, then the same integration on B.
    _seg11 = next(c for c in walk(board11)
                  if type(c).__name__ == "SegmentedButton")
    _seg11.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"finds"})))
    _betfi11 = bsw11[0].content
    _g11, _f11, _fl11, _c11 = app.distill_finds(
        _mkts11, _vrd11)
    _bmap11 = {}
    for _m, _v, _e in _g11:
        _bmap11[app.draw_ticket_b(_m, _v, _e)] = (_m, _v, _e, None)
    for _i, (_m, _v, _e) in enumerate(_f11[:app.CARD_PAGE], start=1):
        _bmap11[app.draw_ticket_b(_m, _v, _e)] = (_m, _v, _e, _i)
    for _m, _v, _e in _fl11:
        _bmap11[app.draw_ticket_b(_m, _v, _e)] = (_m, _v, _e, None)

    def _finds_dets11():
        return [c for c in walk(_betfi11)
                if type(c).__name__ == "GestureDetector"]
    _fdets11 = _finds_dets11()
    check("v12.11: finds integration — every Finds card "
          "byte-matches a direct Design B draw and decodes "
          "at ticket geometry",
          bool(_fdets11)
          and all(c.content.src in _bmap11 for c in _fdets11)
          and all(_PIL_Image.open(io.BytesIO(
              c.content.src)).size == (1170, 408)
              for c in _fdets11),
          f"finds dets={len(_fdets11)}")
    # (d) B expansion. BUILD 60 re-pin, same controls-mode
    # behavior as the Board above: the expanded ticket's
    # bitmap is the face only (byte-identical, 1170x408)
    # and its depth is the controls column beneath it.
    _fdet11 = _fdets11[0]
    _fm11, _fv11, _fe11, _fr11 = _bmap11[_fdet11.content.src]
    _tap11(_fdet11, 100, 10)
    _fxcol11 = next(
        (c for c in walk(_betfi11)
         if type(c).__name__ == "Column"
         and len(getattr(c, "controls", []) or []) == 2
         and type(c.controls[0]).__name__ == "GestureDetector"
         and c.controls[0].content.src == _fdet11.content.src),
        None)
    _fxdet11 = (_fxcol11.controls[0] if _fxcol11 is not None
                else None)
    _fxdepth11 = (_fxcol11.controls[1]
                  if _fxcol11 is not None else None)
    _fsect11 = app._depth_sections(
        _fm11, _fv11, _fresh11, _q11, lane_ctx=_ctx11,
        edge_pts=_fe11)
    _fxtexts11 = texts(_fxdepth11) if _fxdepth11 is not None \
        else []

    def _btn_label11f(c):
        t = getattr(c, "text", None)
        if t:
            return t
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _fxbtns11 = [_btn_label11f(c) for c in walk(_fxdepth11)
                 if type(c).__name__ == "Button"] \
        if _fxdepth11 is not None else []
    check("build 60 re-pin (was v12.11: tapping a Finds "
          "ticket expands it to a taller drawn expansion): "
          "tapping a Finds ticket expands it — the face "
          "bitmap byte-matches the collapsed ticket draw "
          "and the depth controls column beneath it "
          "carries every _depth_sections title + the "
          "Add to slip affordance",
          _fxdet11 is not None
          and _PIL_Image.open(io.BytesIO(
              _fxdet11.content.src)).size == (1170, 408)
          and _fxdepth11 is not None
          and all(_t in _fxtexts11 for _t, _l in _fsect11)
          and "Add to slip" in _fxbtns11
          and app._card_key(_fm11) in app._CARD_DETAILS_OPEN)
    # (e) BUILD 60 re-pin (was: the expanded ticket's drawn
    # SLIP zone): in controls mode the slip route is the
    # depth column's real "Open slip" button — it routes
    # to the Slip view, whose Protected Slip panel
    # populates through the app's own path; the card
    # stays expanded.
    def _btn_label11x(c):
        t = getattr(c, "text", None)
        if t:
            return t
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _open_slip11 = next(
        (c for c in walk(_fxdepth11)
         if type(c).__name__ == "Button"
         and _btn_label11x(c) == "Open slip"),
        None) if _fxdepth11 is not None else None
    if _open_slip11 is not None:
        _open_slip11.on_click(SimpleNamespace())
    _all11 = []
    for _r in page11.controls:
        _all11 += texts(_r)
    check("build 60 re-pin (was v12.11: the expanded "
          "ticket's SLIP zone opens the Slip view): the "
          "expanded ticket's depth controls carry an "
          "Open slip button that opens the Slip view and "
          "the Protected Slip panel populates (its header "
          "prints); the card itself stays expanded",
          _open_slip11 is not None
          and any("PROTECTED SLIP — PLACEMENT-READY" in t
                  for t in _all11)
          and app._card_key(_fm11) in app._CARD_DETAILS_OPEN)
    app._CARD_DETAILS_OPEN.clear()
    page11.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=0)))

    # Parse surface: a pasted bet that matches the pull
    # lands as a Design B ticket.
    page11.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=1)))
    _slip11 = sw11.content
    _pf11 = next(c for c in walk(_slip11)
                 if type(c).__name__ == "TextField")
    _pb11 = next(c for c in walk(_slip11)
                 if type(c).__name__ == "Button"
                 and _btn_label11(c) == "Parse")
    _pdet11 = None
    for _m, _v in zip(_mkts11, _vrd11):
        if _m.get("sport") != "nfl" \
                or _m.get("market") != "spread" \
                or _m.get("line") is None \
                or float(_m["line"]) >= 0 \
                or _m.get("price") is None:
            continue
        _pf11.value = (
            f"{app.team_name(_m, _m.get('side') or 'home')} "
            f"{float(_m['line']):+g} "
            f"({int(_m['price']):+d})")
        _pb11.on_click(SimpleNamespace())
        _pd = [c for c in walk(_slip11)
               if type(c).__name__ == "GestureDetector"]
        if _pd:
            _pdet11 = _pd[0]
            break
    check("v12.11: the Parse match card is a Design B "
          "ticket (1170x408 draw)",
          _pdet11 is not None
          and _PIL_Image.open(io.BytesIO(
              _pdet11.content.src)).size == (1170, 408)
          and _pdet11.content.src in {
              app.draw_ticket_b(_m, _v,
                                app.market_edge_pts(_m, _v))
              for _m, _v in zip(_mkts11, _vrd11)},
          f"parse det={_pdet11 is not None}")

    # ---------- v12.12: the Show-default fix ----------
    # Diagnosis (SPORTS-DIAGNOSIS-2026-10-27): the board
    # booted on Show = Golden bets, and GOLDEN BET requires
    # zero soft conditions in the engine's verdict ladder —
    # a record-less lane IS a soft, the shipped scorecard
    # carries no soccer or nba-ml record, and NFL's lane
    # alone has one (3-8). So the boot filter passed NFL
    # and silently excluded every soccer/NBA market, and a
    # manual scoped pull (which pins Board shows to the
    # pulled sport but never touched Show) landed on the
    # empty board. The fix is the front door only:
    # DEFAULT_SHOW "golden" -> "all". The ladder, the
    # golden gate and the Show filter itself are untouched
    # — (b) below proves the filter still filters.
    from datetime import datetime as _dt12
    check("v12.12: DEFAULT_SHOW is All markets",
          app.DEFAULT_SHOW == "all")

    # (a) + (b): a fresh boot over a mixed REAL slate in a
    # fresh storage dir. Markets are real (the saga's saved
    # slate, mobile/perf-ab/slate.json), priced by the real
    # engine through the app's own cached pass. The record
    # is stamped FRESH: the engine degrades every grade on
    # a stale pull (betmodel5.menu_stamp, STALE_AFTER_H) —
    # that honesty is not what is on trial here. One NFL
    # moneyline is repriced (+300) so the engine mints a
    # genuine GOLDEN BET through its own checker, making
    # (b) non-vacuous; its untainted twin is excluded from
    # the NFL sample so no fixture appears twice.
    _perf12 = json.load(open(os.path.join(
        HERE, os.pardir, "perf-ab", "slate.json")))
    _gold_src12 = next(
        m for m in _perf12["markets"]
        if m.get("sport") == "nfl"
        and m.get("market") == "moneyline")
    _gold12 = dict(_gold_src12)
    _gold12["price"] = 300
    _nfl12 = [m for m in _perf12["markets"]
              if m.get("sport") == "nfl"
              and not (m.get("fd_market_id")
                       == _gold_src12.get("fd_market_id")
                       and m.get("side")
                       == _gold_src12.get("side"))][:6]
    _soc12 = [m for m in _perf12["markets"]
              if m.get("sport") == "soccer"][:6]
    _nba12 = [m for m in _perf12["markets"]
              if m.get("sport") == "nba"][:6]
    _mkts12 = _nfl12 + [_gold12] + _soc12 + _nba12
    _rec12 = {"pulled_at": _dt12.now().astimezone().isoformat(
                  timespec="seconds"),
              "source": _perf12.get("source"),
              "verified": True,
              "markets": _mkts12,
              "sports": {s: (_perf12.get("sports") or {}).get(
                             s, {})
                         for s in ("nfl", "soccer", "nba")},
              "tree": {}, "event_menus": {}}
    _vs12, _cache12 = app._price_markets_cached(
        _mkts12, _rec12, {})
    _png12 = {}
    for _m12, _v12 in zip(_mkts12, _vs12):
        _png12[app._card_png_collapsed(
            _m12, _v12, app.market_edge_pts(_m12, _v12))] = (
            _m12.get("sport"),
            app.card_verdict(_v12)[0] == "GOLDEN BET")
    _golden12 = {p for p, (_s12, _g12) in _png12.items()
                 if _g12}
    _gold_png12 = app._card_png_collapsed(
        _gold12, _vs12[_mkts12.index(_gold12)],
        app.market_edge_pts(
            _gold12, _vs12[_mkts12.index(_gold12)]))
    _dir12 = tempfile.mkdtemp(prefix="betfixii-v1212-")
    _env12 = os.environ.get("FLET_APP_STORAGE_DATA")
    try:
        os.environ["FLET_APP_STORAGE_DATA"] = _dir12
        with open(os.path.join(
                _dir12, "Bet_Finder-last-pull.json"),
                "w") as _f12:
            json.dump(_rec12, _f12)
        page12 = FakePage()
        app.main(page12)
        _board12 = page12.controls[1].content
        _bsw12 = [c for c in walk(_board12)
                  if type(c).__name__ == "AnimatedSwitcher"]
        _cards12 = _bsw12[0].content
        _show12 = next(
            c for c in walk(_cards12)
            if type(c).__name__ == "Dropdown"
            and [o.key for o in c.options]
            == [k for k, _t in app.SHOW_MODES])

        def _dets12():
            _lists = [c for c in walk(_cards12)
                      if type(c).__name__ == "Column"]
            _cl = max(_lists, key=lambda c: sum(
                1 for x in getattr(c, "controls", [])
                if type(x).__name__ == "GestureDetector"))
            return [x for x in _cl.controls
                    if type(x).__name__ == "GestureDetector"]

        def _per12(dets):
            _per = {}
            for _d in dets:
                _hit = _png12.get(_d.content.src)
                if _hit:
                    _per[_hit[0]] = _per.get(_hit[0], 0) + 1
            return _per

        _boot_dets12 = _dets12()
        _boot_per12 = _per12(_boot_dets12)
        check("v12.12 (a): a fresh boot over a mixed slate "
              "renders rows for NFL, soccer AND NBA under "
              "the boot-default view",
              _show12.value == "all"
              and len(_boot_dets12) == len(_mkts12)
              and _boot_per12.get("nfl", 0) > 0
              and _boot_per12.get("soccer", 0) > 0
              and _boot_per12.get("nba", 0) > 0,
              f"show={_show12.value} per-sport={_boot_per12} "
              f"dets={len(_boot_dets12)}/{len(_mkts12)}")
        _show12.on_select(SimpleNamespace(
            control=SimpleNamespace(value="golden")))
        _g_dets12 = _dets12()
        _g_srcs12 = {d.content.src for d in _g_dets12}
        check("v12.12 (b): Show = Golden bets still filters "
              "to GOLDEN BET verdicts only — every golden on "
              "this slate is NFL, the record lanes' privilege "
              "exactly as diagnosed",
              len(_golden12) >= 1
              and _gold_png12 in _golden12
              and _g_srcs12 == _golden12
              and all(_png12[p][0] == "nfl" for p in _golden12),
              f"golden={len(_golden12)} rendered="
              f"{len(_g_dets12)} per-sport="
              f"{_per12(_g_dets12)}")
    finally:
        os.environ["FLET_APP_STORAGE_DATA"] = _env12

    # (c): a MANUAL scoped soccer pull lands on its rows.
    # Same end-to-end machinery as the v12.3 drive (chooser
    # + the band's Pull button, engine fetch/parse seams
    # stubbed): the worker pins Board shows to soccer, and
    # under the v12.12 default the pulled sport's rows are
    # what the board shows — the receipt names them. Under
    # the old golden default this exact drive rendered 0.
    page13 = FakePage()
    app.main(page13)
    _board13 = page13.controls[1].content
    _bsw13 = [c for c in walk(_board13)
              if type(c).__name__ == "AnimatedSwitcher"]
    _cards13 = _bsw13[0].content
    _chooser13 = next(
        d for d in walk(_board13)
        if type(d).__name__ == "Dropdown"
        and len(getattr(d, "options", None) or []) == 17)
    _fetch_calls.clear()
    _menu_calls.clear()
    b5.fd_get = _stub_get
    b5.fd_parse_sport_page = _stub_parse
    b5.fd_event_menu = _stub_event_menu
    try:
        _chooser13.on_select(SimpleNamespace(
            control=SimpleNamespace(value="soccer")))

        def _btn_label13(c):
            t = getattr(c, "text", None)
            if t:
                return t
            ct = getattr(c, "content", None)
            if isinstance(ct, str):
                return ct
            return getattr(ct, "value", None)
        _pull13 = [c for c in walk(_board13)
                   if type(c).__name__ == "Button"
                   and _btn_label13(c) == "Pull"]
        if _pull13:
            _pull13[0].on_click(SimpleNamespace())
        _receipt13 = next(
            (c for c in walk(_cards13)
             if type(c).__name__ == "Text"
             and (getattr(c, "value", "") or "")
             .startswith("Rendered:")),
            None)
        _n13 = int(_receipt13.value.split()[1]) \
            if _receipt13 else -1
        _snap13 = json.load(open(os.path.join(
            STORAGE, "Bet_Finder-last-pull.json")))
        _soc13 = [m for m in _snap13["markets"]
                  if m.get("sport") == "soccer"]
        _vs13, _c13 = app._price_markets_cached(
            _snap13["markets"], _snap13, {})
        _soc_pngs13 = {
            app._card_png_collapsed(
                m, v, app.market_edge_pts(m, v))
            for m, v in zip(_snap13["markets"], _vs13)
            if m.get("sport") == "soccer"}
        _lists13 = [c for c in walk(_cards13)
                    if type(c).__name__ == "Column"]
        _cl13 = max(_lists13, key=lambda c: sum(
            1 for x in getattr(c, "controls", [])
            if type(x).__name__ == "GestureDetector"))
        _dets13 = [x for x in _cl13.controls
                   if type(x).__name__ == "GestureDetector"]
        _sv_cands13 = [
            d for d in walk(_cards13)
            if type(d).__name__ == "Dropdown"
            and [o.key for o in d.options]
            != [k for k, _t in app.SHOW_MODES]
            and len(d.options) != 17
            and [o.key for o in d.options][:1] == ["all"]
            and "soccer" in [o.key for o in d.options]]
        _sv13 = _sv_cands13[0] if _sv_cands13 else None
        check("v12.12 (c): a manual scoped soccer pull lands "
              "on a board showing the pulled sport's rows "
              "(receipt > 0, every row a soccer card)",
              len(_pull13) == 1
              and _n13 > 0
              and _n13 == len(_dets13)
              and len(_soc13) == 3
              and len(_dets13) == len(_soc13)
              and all(d.content.src in _soc_pngs13
                      for d in _dets13)
              and _sv13 is not None
              and _sv13.value == "soccer",
              f"receipt={getattr(_receipt13, 'value', None)} "
              f"dets={len(_dets13)} soccer={len(_soc13)} "
              f"sv={getattr(_sv13, 'value', None)} "
              f"sv-cands="
              f"{[getattr(d, 'value', None) for d in _sv_cands13]}")
    finally:
        b5.fd_get = _orig_fd_get
        b5.fd_parse_sport_page = _orig_parse
        b5.fd_event_menu = _orig_event_menu
        app.set_chosen_sport("nfl")

    # ---------- 3D fulfillment (13.2.0): recorder, windows,
    # shapes, server, panel ----------
    import tempfile as _tf3
    import urllib.request as _ur3
    import urllib.error as _ue3
    from datetime import datetime as _dt3
    from datetime import timedelta as _td3
    import history_store as _hs3

    _now3 = _dt3.now(_hs3.DETROIT)
    _stamps3 = [(_now3 - _td3(hours=h)).isoformat(
        timespec="seconds") for h in (5, 3, 0)]

    def _synth3(pull):
        base = [
            {"sport": "nfl", "fd_event_id": 111,
             "fd_market_id": "1.1", "fd_selection_id": 11,
             "market": "moneyline", "side": "home",
             "line": None, "price": -140 - pull * 10},
            {"sport": "nfl", "fd_event_id": 111,
             "fd_market_id": "1.2", "fd_selection_id": 12,
             "market": "moneyline", "side": "away",
             "line": None, "price": 120 + pull * 5},
            {"sport": "nba", "fd_event_id": 222,
             "fd_market_id": "2.1", "fd_selection_id": 21,
             "market": "spread", "side": "away",
             "line": -3.5, "price": -105 - pull * 5},
            {"sport": "nba", "fd_event_id": 222,
             "fd_market_id": "2.2", "fd_selection_id": 22,
             "market": "moneyline", "side": "home",
             "line": None, "price": None},
        ]
        vs = []
        for m in base:
            q = _hs3.implied_prob(m["price"])
            vs.append(None if q is None else
                      {"p": min(0.99, max(0.01, q + 0.02)),
                       "verdict": "BET HERE", "grade": "B",
                       "metal": "SILVER"})
        return _hs3.shape_record(
            {"pulled_at": _stamps3[pull], "markets": base,
             "sports": {}}, vs)

    _tmp3 = _tf3.mkdtemp(prefix="betfi-3d-")
    _store3 = os.path.join(_tmp3, "store")
    _recs3 = [_synth3(j) for j in range(3)]
    for _r in _recs3:
        _hs3.append_pull(_store3, _r)
    _live3 = _hs3.load_window(_store3, "live", _now3)
    _month3 = _hs3.load_window(_store3, "month", _now3)
    _season3 = _hs3.load_window(_store3, "season", _now3)
    check("3d: windows serve the recorded pulls (live/month/"
          "season)",
          len(_live3["records"]) == 3
          and len(_month3["records"]) == 3
          and len(_season3["records"]) == 3)
    check("3d: history_begins == oldest recorded stamp",
          _live3["history_begins"] == _stamps3[0]
          and _hs3.history_begins(_store3) == _stamps3[0]
          and _hs3.history_begins(
              os.path.join(_tmp3, "no-store")) is None)

    _store3b = os.path.join(_tmp3, "store_b")
    _mkts3 = [
        {"sport": "soccer", "fd_event_id": 333, "home": "ARS",
         "away": "CHE", "fd_market_id": "3.1",
         "fd_selection_id": 31, "market": "moneyline",
         "side": "home", "line": None, "price": -120},
        {"sport": "soccer", "fd_event_id": 333, "home": "ARS",
         "away": "CHE", "fd_market_id": "3.2",
         "fd_selection_id": 32, "market": "moneyline",
         "side": "away", "line": None, "price": 200},
        {"sport": "soccer", "fd_event_id": 333, "home": "ARS",
         "away": "CHE", "fd_market_id": "3.3",
         "fd_selection_id": 33, "market": "totals",
         "side": "over", "line": 2.5, "price": None},
    ]
    _vs3 = [{"p": 0.55, "verdict": "BET HERE", "grade": "B",
             "metal": "SILVER"},
            {"p": 0.31, "verdict": "WATCH", "grade": "C",
             "metal": "STEEL"}, None]
    _slate3 = {"pulled_at": _stamps3[2], "markets": _mkts3,
               "sports": {}}
    _r1 = _hs3.record_pull(_store3b, _slate3, _vs3)
    _r2 = _hs3.record_pull(_store3b, _slate3, _vs3)
    check("3d: record_pull records once, then dedupes",
          _r1["status"] == "recorded"
          and _r2["status"] == "duplicate")
    _slice3 = _hs3.load_window(_store3b, "live", _now3)
    check("3d: has_pull counts the slice; the slice holds only "
          "its own markets",
          _hs3.has_pull(_store3b, _stamps3[2]) == 3
          and _hs3.has_pull(_store3b, _stamps3[0]) is None
          and len(_slice3["records"]) == 1
          and all(e["sport"] == "soccer"
                  for e in _slice3["records"][0]["markets"]))

    # compaction: fold, last-pull-wins, idempotence, convergent
    # re-fold (an earlier same-day append cannot displace the
    # standing daily winner)
    _store3c = os.path.join(_tmp3, "store_c")
    _day3 = (_now3 - _td3(days=40)).date()
    _t1 = _dt3(_day3.year, _day3.month, _day3.day, 9, 0,
               tzinfo=_hs3.DETROIT).isoformat(timespec="seconds")
    _t2 = _dt3(_day3.year, _day3.month, _day3.day, 18, 0,
               tzinfo=_hs3.DETROIT).isoformat(timespec="seconds")
    _t0 = _dt3(_day3.year, _day3.month, _day3.day, 7, 0,
               tzinfo=_hs3.DETROIT).isoformat(timespec="seconds")

    def _mk3(stamp, k1_price, with_k2=True):
        mkts = [
            {"sport": "nfl", "fd_event_id": 111,
             "fd_market_id": "1.1", "fd_selection_id": 11,
             "market": "moneyline", "side": "home",
             "line": None, "price": k1_price},
            {"sport": "nfl", "fd_event_id": 111,
             "fd_market_id": "1.2", "fd_selection_id": 12,
             "market": "totals", "side": "over",
             "line": 44.5, "price": -110}]
        if with_k2:
            mkts.append(
                {"sport": "nba", "fd_event_id": 222,
                 "fd_market_id": "2.1", "fd_selection_id": 21,
                 "market": "spread", "side": "away",
                 "line": -3.5, "price": -105})
        return _hs3.shape_record(
            {"pulled_at": stamp, "markets": mkts, "sports": {}},
            [{"p": 0.6, "verdict": "BET HERE", "grade": "B",
              "metal": "SILVER"}] * len(mkts))

    _hs3.append_pull(_store3c, _mk3(_t1, -140))
    _hs3.append_pull(_store3c, _mk3(_t2, -150, with_k2=False))
    _hs3.append_pull(_store3c, _mk3(
        _now3.isoformat(timespec="seconds"), -160))
    _hs3.compact(_store3c, _now3)
    _seas3 = _hs3.load_window(_store3c, "season", _now3)
    _daily3 = [r for r in _seas3["records"]
               if r["grain"] == "day"]
    _pulls3 = [r for r in _seas3["records"]
               if r["grain"] == "pull"]
    _k1key3 = _hs3.market_key(
        {"sport": "nfl", "fd_event_id": 111,
         "market": "moneyline", "side": "home", "line": None})
    _bykey3 = {r["markets"][0]["key"]: r for r in _daily3}
    _k1 = _bykey3.get(_k1key3)
    check("3d: compaction folds an old day to one daily record "
          "per key; last pull wins (price + stamp)",
          len(_daily3) == 3 and len(_pulls3) == 1
          and _k1 is not None
          and _k1["markets"][0]["price"] == -150
          and _k1["pulled_at"] == _t2)

    def _bytes3(store):
        hdir = os.path.join(store, _hs3.HISTORY_DIRNAME)
        return {f: open(os.path.join(hdir, f), "rb").read()
                for f in sorted(os.listdir(hdir))}

    _before3 = _bytes3(_store3c)
    _hs3.compact(_store3c, _now3)
    _idem3 = _bytes3(_store3c) == _before3
    _hs3.append_pull(_store3c, _mk3(_t0, -120, with_k2=False))
    _hs3.compact(_store3c, _now3)
    _seas3b = _hs3.load_window(_store3c, "season", _now3)
    _k1b = {r["markets"][0]["key"]: r
            for r in _seas3b["records"]
            if r["grain"] == "day"}.get(_k1key3)
    check("3d: compaction idempotent + convergent re-fold "
          "(earlier append cannot displace the daily winner)",
          _idem3 and _k1b is not None
          and _k1b["markets"][0]["price"] == -150
          and _k1b["pulled_at"] == _t2)

    # shape purity + gates
    _terr3 = _hs3.shape_edge_terrain(_month3["records"])
    check("3d: G1 terrain paths sorted, >=2 points, probs in "
          "[0,1], fair diagonal present",
          len(_terr3["paths"]) >= 1
          and _terr3["diagonal"] is True
          and all(len(p["points"]) >= 2
                  and all(p["points"][i][0]
                          <= p["points"][i + 1][0]
                          for i in range(len(p["points"]) - 1))
                  and all(0.0 <= pt[1] <= 1.0
                          and 0.0 <= pt[2] <= 1.0
                          for pt in p["points"])
                  for p in _terr3["paths"]))
    _riv3 = _hs3.shape_price_rivers(_recs3, event_id=111)
    _riv3x = _hs3.shape_price_rivers(_recs3, event_id=999)
    check("3d: G2 rivers honour an explicit event; an unknown "
          "event draws nothing (never a substitute game)",
          _riv3["event"] is not None
          and _riv3["event"]["fd_event_id"] == 111
          and _riv3x["event"] is None
          and _riv3x["ribbons"] == [])
    _cov3 = _hs3.shape_coverage_topography(_recs3)
    check("3d: G6 coverage shares in [0,1] with the unpriced "
          "denominator counted",
          _cov3["cells_total"] == 6
          and all(0.0 <= c["share"] <= 1.0
                  for c in _cov3["cells"])
          and all(c["n"] == 2 and c["priced"] == 1
                  and abs(c["share"] - 0.5) < 1e-9
                  for c in _cov3["cells"]
                  if c["sport"] == "nba"))
    _clv3 = _hs3.shape_clv_surface(_recs3)
    _g4_3 = _hs3.shape_calibration_volume(_recs3)
    _g7_3 = _hs3.shape_team_trajectories(_recs3)
    check("3d: G8 settled side + G4 + G7 print UNBUILT-DATA "
          "gates, never a series",
          _clv3["settled"]["gate"] == "UNBUILT-DATA"
          and "results join" in _clv3["settled"]["missing"]
          and _g4_3["gate"] == "UNBUILT-DATA"
          and "series" not in _g4_3
          and _g7_3["gate"] == "UNBUILT-DATA"
          and "pool" in _g7_3["missing"])
    try:
        _hs3.shape_for("nope", _recs3)
        _unk3 = False
    except ValueError as _e3:
        _unk3 = str(_e3) == "unknown_graph"
    check("3d: shape_for rejects an unknown graph by name",
          _unk3)

    # server: the real handler over the fixture store
    _orig_dir3 = app.history_store_dir
    _orig_slate3 = app._CURRENT_SLATE.get("rec")
    app.history_store_dir = lambda: _store3
    app._CURRENT_SLATE["rec"] = _slate3
    try:
        _port3 = app.ensure_instrument_server()

        def _fetch3(path):
            try:
                with _ur3.urlopen(
                        f"http://127.0.0.1:{_port3}{path}",
                        timeout=15) as r:
                    return r.status, r.read()
            except _ue3.HTTPError as e:
                return e.code, e.read()

        _st3, _body3 = _fetch3("/g1-edge-terrain.html")
        _disk3 = open(os.path.join(
            app.INSTRUMENTS_DIR, "g1-edge-terrain.html"),
            "rb").read()
        check("3d: instrument server serves static pages "
              "byte-exact", _port3 is not None and _st3 == 200
              and _body3 == _disk3)
        _st3, _body3 = _fetch3("/api/slate.json")
        _slj3 = json.loads(_body3)
        check("3d: /api/slate.json serves the current pull",
              _st3 == 200 and _slj3["markets"] == 3
              and len(_slj3["events"]) >= 1)
        _st3, _body3 = _fetch3(
            "/api/history.json?window=live&graph=g1-edge-terrain")
        _hj3 = json.loads(_body3)
        check("3d: /api/history.json answers the contract shape "
              "with the history_begins stamp",
              _st3 == 200 and _hj3["window"] == "live"
              and _hj3["graph"] == "g1-edge-terrain"
              and _hj3["history_begins"] == _stamps3[0]
              and "grain" in _hj3 and "series" in _hj3)
        _e_g3 = _fetch3(
            "/api/history.json?window=live&graph=nope")
        _e_w3 = _fetch3(
            "/api/history.json?window=nope"
            "&graph=g1-edge-terrain")
        _e_a3 = _fetch3("/api/nope.json")
        check("3d: server errors are named JSON (400/400/404)",
              _e_g3[0] == 400 and b"unknown_graph" in _e_g3[1]
              and _e_w3[0] == 400
              and b"unknown_window" in _e_w3[1]
              and _e_a3[0] == 404
              and b"unknown_api_path" in _e_a3[1])
    finally:
        app.history_store_dir = _orig_dir3
        app._CURRENT_SLATE["rec"] = _orig_slate3

    # registry + panel wiring
    _hist3 = [i for i in app.INSTRUMENTS
              if i.get("shelf") == "history"]
    check("3d: registry — every entry stamped with its data "
          "kind; the 8 history instruments exist on disk",
          len(app.INSTRUMENTS) == 19
          and all(i.get("data") in ("live", "history",
                                    "static-sample")
                  and i.get("shelf") in ("history", "snapshot")
                  for i in app.INSTRUMENTS)
          and len(_hist3) == 8
          and all(os.path.exists(os.path.join(
              app.INSTRUMENTS_DIR, i["file"])) for i in _hist3))
    _src3 = open(os.path.join(HERE, "main.py")).read()
    _g4html3 = open(os.path.join(
        app.INSTRUMENTS_DIR, "g4-calibration-volume.html"),
        encoding="utf-8").read()
    _g7html3 = open(os.path.join(
        app.INSTRUMENTS_DIR, "g7-team-trajectories.html"),
        encoding="utf-8").read()
    check("3d: panel TIME control defaults to live, persists "
          "in panel state, and rides ?window= into history "
          "instruments only",
          '"panel_time": "live"' in _src3
          and "?window={state.get('panel_time')" in _src3
          and 'if inst.get("shelf") == "history":' in _src3)
    check("3d: gate pages draw only what the payload carries "
          "(gate text + the history API, no baked series)",
          "UNBUILT-DATA" in _g4html3
          and "UNBUILT-DATA" in _g7html3
          and "/api/history.json" in _g4html3
          and "/api/history.json" in _g7html3)

    # ---------- build 60 gate ----------
    # New-behavior checks for this build, in the harness's
    # own style: deterministic, no network (subprocess
    # children inherit this interpreter; the selection
    # server is loopback). ORDER MATTERS in one place: the
    # card-controls drive (i) boots a fresh page, whose
    # boot worker starts the deep-history update whenever
    # the on-file store is non-empty (it would fetch) — so
    # (i) runs BEFORE (g)/(h) seed the app-root deep store.
    import subprocess as _sp60
    import deep_history as _dh60
    import results_feed as _rf60
    import shutil as _sh60
    from datetime import date as _date60

    # (a) packaged-layout simulation: the app modules sit
    # in a subdir whose parent has NO data folder (the
    # engine's import-time data root is absent — the
    # packaged failure layout); storage is a fresh temp
    # dir. After import, every engine *_PATH global must
    # resolve under the storage engine-data dir (the
    # repoint sweep), and the boot fit report must read
    # 49/49 after the evidence pack seeds.
    _pkg_root60 = tempfile.mkdtemp(prefix="betfi60-pkg-")
    try:
        _pkg_sub60 = os.path.join(_pkg_root60, "sub")
        os.makedirs(os.path.join(_pkg_sub60, "data"))
        for _fn60 in os.listdir(HERE):
            if _fn60.endswith(".py"):
                _sh60.copy(os.path.join(HERE, _fn60),
                           os.path.join(_pkg_sub60, _fn60))
        for _fn60 in os.listdir(os.path.join(HERE, "data")):
            if _fn60 == "lab_export.json" or (
                    _fn60.startswith("v5-")
                    and _fn60.endswith(".json")):
                _sh60.copy(os.path.join(HERE, "data", _fn60),
                           os.path.join(_pkg_sub60, "data",
                                        _fn60))
        _pkg_storage60 = os.path.join(_pkg_root60, "storage")
        os.makedirs(_pkg_storage60)
        _pkg_child60 = r'''
import os, sys
import main as app
import betmodel5 as b5
sub = sys.argv[1]
eng = os.path.join(os.environ["FLET_APP_STORAGE_DATA"],
                   "Bet_Finder-engine-data")
bad = [a for a, v in vars(b5).items()
       if a.endswith("_PATH") and isinstance(v, str)
       and os.path.normpath(v) != eng
       and not os.path.normpath(v).startswith(eng + os.sep)]
fit = app.fit_inventory()
print("FILEOK", os.path.dirname(
    os.path.abspath(app.__file__)) == sub)
print("BAD", len(bad), bad[:3])
print("FIT", len(fit["expected"]), len(fit["present"]))
'''
        _pkg_r60 = _sp60.run(
            [sys.executable, "-c", _pkg_child60, _pkg_sub60],
            cwd=_pkg_sub60,
            env={**os.environ,
                 "FLET_APP_STORAGE_DATA": _pkg_storage60,
                 "PYTHONPATH": _pkg_sub60},
            capture_output=True, text=True, timeout=300)
        _pkg_out60 = _pkg_r60.stdout
        check("build 60 packaged layout: in a subdir layout "
              "with no sibling data folder, every engine "
              "*_PATH global resolves under the storage "
              "engine-data dir after import",
              "FILEOK True" in _pkg_out60
              and "BAD 0" in _pkg_out60,
              _pkg_out60.strip()[-200:]
              + _pkg_r60.stderr.strip()[-200:])
        check("build 60 packaged layout: fit_inventory "
              "reports 49/49 present after seeding in the "
              "packaged layout",
              "FIT 49 49" in _pkg_out60,
              _pkg_out60.strip()[-200:])
    finally:
        _sh60.rmtree(_pkg_root60, ignore_errors=True)

    # (b) timezone gate: PYTHONTZPATH restricted to ONLY
    # the tzdata package's zoneinfo directory (the
    # packaged condition, positively): Detroit resolves
    # and all three Detroit-carrying modules import with
    # working constants.
    import tzdata as _tzdata60
    _tzdir60 = os.path.join(
        os.path.dirname(_tzdata60.__file__), "zoneinfo")
    _tz_child60 = r'''
from zoneinfo import ZoneInfo
from datetime import datetime
import history_store, verdict_ledger, deep_history
_jan = datetime(2026, 1, 15, 12, tzinfo=ZoneInfo(
    "America/Detroit"))
_jul = datetime(2026, 7, 15, 12, tzinfo=ZoneInfo(
    "America/Detroit"))
print("OFFSETS", int(_jan.utcoffset().total_seconds()),
      int(_jul.utcoffset().total_seconds()))
print("KEYS", history_store.DETROIT.key,
      verdict_ledger.DETROIT.key, deep_history.DETROIT.key)
'''
    _tz_r60 = _sp60.run(
        [sys.executable, "-c", _tz_child60],
        env={**os.environ, "PYTHONTZPATH": _tzdir60,
             "PYTHONPATH": HERE},
        capture_output=True, text=True, timeout=120)
    check("build 60 tz gate: with PYTHONTZPATH restricted "
          "to the tzdata package alone, America/Detroit "
          "resolves and history_store / verdict_ledger / "
          "deep_history import with working Detroit "
          "constants",
          "OFFSETS -18000 -14400" in _tz_r60.stdout
          and "KEYS America/Detroit America/Detroit "
              "America/Detroit" in _tz_r60.stdout,
          _tz_r60.stdout.strip() + _tz_r60.stderr.strip()[-200:])

    # (c) deep-history store mechanics in a temp root.
    _c_root60 = tempfile.mkdtemp(prefix="betfi60-deep-")
    try:
        def _team60(eid, abbr, name, loc=None, short=None):
            return {"espn_id": eid, "abbr": abbr, "name": name,
                    "short": short or name,
                    "location": loc or name}
        _X60 = _team60("X", "X", "Xtown Xers")
        _Y60 = _team60("Y", "Y", "Yville Yaks")
        _Z60 = _team60("Z", "Z", "Zcity Zeps")
        _c_games60 = [
            {"league": "nba", "espn_id": "c1",
             "date": "2026-01-05", "home": _X60, "away": _Y60,
             "home_score": 100, "away_score": 80,
             "winner": "home"},
            {"league": "nba", "espn_id": "c2",
             "date": "2026-01-12", "home": _Z60, "away": _X60,
             "home_score": 90, "away_score": 70,
             "winner": "home"},
            {"league": "nba", "espn_id": "c3",
             "date": "2026-01-20", "home": _X60, "away": _Z60,
             "home_score": 110, "away_score": 90,
             "winner": "home"},
            {"league": "ncaab", "espn_id": "c4",
             "date": "2026-01-08",
             "home": _team60("P1", "PUR",
                             "Purdue Boilermakers",
                             loc="Purdue", short="Purdue"),
             "away": _team60("I1", "IND", "Indiana Hoosiers",
                             loc="Indiana", short="Indiana"),
             "home_score": 80, "away_score": 70,
             "winner": "home"}]
        _c_r1_60 = _dh60.record_results(_c_root60, _c_games60)
        _c_r2_60 = _dh60.record_results(_c_root60, _c_games60)
        check("build 60 deep store: record + dedupe — a "
              "second record of the same games is all "
              "duplicates and changes nothing",
              _c_r1_60 == {"recorded": 4, "duplicates": 0}
              and _c_r2_60 == {"recorded": 0, "duplicates": 4}
              and len(_dh60.load_results(_c_root60)) == 4)
        _c_cov60 = _dh60.coverage(_c_root60)
        check("build 60 deep store: coverage counts and "
              "span are the recorded games' own",
              _c_cov60["total"] == {"games": 4,
                                    "from": "2026-01-05",
                                    "to": "2026-01-20"}
              and _c_cov60["nba"]["games"] == 3
              and _c_cov60["ncaab"]["games"] == 1)
        _c_idx60 = _dh60.build_index(
            _dh60.load_results(_c_root60, "nba"))
        _c_form60 = _dh60.form(_c_idx60, "nba", "X",
                               "2026-02-01")
        check("build 60 deep store: form math on known "
              "records (3 played, 2-1, home 2-0, away 0-1, "
              "mean margin +6.667)",
              _c_form60 == {"played": 3, "won": 2, "lost": 1,
                            "win_pct": 0.6667,
                            "home_played": 2, "home_won": 2,
                            "away_played": 1, "away_won": 0,
                            "avg_margin": 6.667},
              f"form={_c_form60}")
        check("build 60 deep store: head-to-head math on "
              "known records (X vs Z split their two "
              "meetings)",
              _dh60.head_to_head(_c_idx60, "nba", "X", "Z",
                                 "2026-02-01")
              == {"played": 2, "a_won": 1, "b_won": 1})
        check("build 60 deep store: resolve_team resolves "
              "a college mascot case (ESPN 'Purdue "
              "Boilermakers' vs market 'Purdue')",
              _dh60.resolve_team(_c_root60, "ncaab",
                                 "Purdue") == "P1")
    finally:
        _sh60.rmtree(_c_root60, ignore_errors=True)

    # (d) results parsing offline, on ONE real ESPN
    # scoreboard response saved as a fixture (NBA,
    # 2024-11-15). results_feed.parse_scoreboard is the
    # pure parser fetch_day already delegates to — no
    # refactor was needed; the pin is on its real shape
    # (league, day, payload).
    _d_payload60 = json.load(open(os.path.join(
        HERE, "harness_fixtures", "espn_nba_20241115.json")))
    _d_res60 = _rf60.parse_scoreboard(
        "nba", _date60(2024, 11, 15), _d_payload60)
    check("build 60 results parsing: the saved ESPN NBA "
          "2024-11-15 scoreboard parses to 12 finals with "
          "int scores and the query-date stamp",
          len(_d_res60) == 12
          and all(isinstance(r["home_score"], int)
                  and isinstance(r["away_score"], int)
                  for r in _d_res60)
          and all(r["date"] == "2024-11-15"
                  and r["league"] == "nba" for r in _d_res60)
          and all((r["winner"] == "home")
                  == (r["home_score"] > r["away_score"])
                  for r in _d_res60))
    _d_payload60b = json.loads(json.dumps(_d_payload60))
    _d_payload60b["events"][0]["status"]["type"][
        "completed"] = False
    check("build 60 results parsing: a non-final event "
          "in the same payload is excluded, never shaped",
          len(_rf60.parse_scoreboard(
              "nba", _date60(2024, 11, 15),
              _d_payload60b)) == 11)

    # (e) progressive pricing through the session API.
    _e_mkts60 = _rec["markets"][:120]
    _e_sess60 = app._pricing_session(_e_mkts60, _rec, {})
    app._price_session_slice(_e_sess60, app.PRICING_CHUNK)
    _e_sv60 = app._session_verdicts(_e_sess60)
    _e_cache_ids60 = {id(v) for v in
                      _e_sess60["cache"].values()}
    check("build 60 progressive pricing: after the first "
          "slice, _session_verdicts shows the priced head "
          "+ a placeholder tail (placeholder note present, "
          "placeholders NOT in the cache)",
          _e_sess60["next"] == app.PRICING_CHUNK
          and len(_e_sess60["cache"]) == app.PRICING_CHUNK
          and _e_sv60[:app.PRICING_CHUNK]
          == _e_sess60["verdicts"][:app.PRICING_CHUNK]
          and all(v["state"] == "UNPRICED"
                  and v["note"] == app.UNPRICED_PENDING_NOTE
                  and id(v) not in _e_cache_ids60
                  for v in _e_sv60[app.PRICING_CHUNK:]))
    app._price_session_slice(_e_sess60)
    _e_full60, _e_c60 = app._price_markets_cached(
        _e_mkts60, _rec, {})
    check("build 60 progressive pricing: after the full "
          "pass, the session's verdicts equal "
          "_price_markets_cached's output for the same "
          "slate",
          _e_sess60["next"] == len(_e_mkts60)
          and list(_e_sess60["verdicts"]) == _e_full60)

    # (f) selection side door against the instrument
    # server (already running from the 3D drives).
    _f_port60 = app.ensure_instrument_server()
    _f_got60 = []
    app.bind_selection_hook(lambda sel: _f_got60.append(sel))
    try:
        def _f_req60(method, path, body=None):
            data = None
            headers = {}
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            req = _ur3.Request(
                f"http://127.0.0.1:{_f_port60}{path}",
                data=data, headers=headers, method=method)
            try:
                with _ur3.urlopen(req, timeout=15) as r:
                    return r.status, r.read()
            except _ue3.HTTPError as e:
                return e.code, e.read()
        _f_st60, _f_body60 = _f_req60(
            "POST", "/api/selection",
            {"market_key": "build60-probe"})
        _f_deadline60 = time.time() + 5
        while not _f_got60 and time.time() < _f_deadline60:
            time.sleep(0.1)
        time.sleep(1.3)  # a second poll cycle: no replay
        check("build 60 side door: POST /api/selection "
              "answers 200 {\"ok\": true} and the registered "
              "hook receives the selection exactly once "
              "(second poll = nothing)",
              _f_port60 is not None and _f_st60 == 200
              and json.loads(_f_body60) == {"ok": True}
              and _f_got60 == [{"market_key": "build60-probe"}]
              and app._take_pending_selection() is None,
              f"got={_f_got60}")
        _f_st60b, _f_body60b = _f_req60(
            "POST", "/api/nope", {"x": 1})
        check("build 60 side door: an unknown POST path "
              "answers 404 JSON",
              _f_st60b == 404
              and json.loads(_f_body60b).get("error")
              == "unknown_api_path")
        _f_st60c, _f_body60c = _f_req60(
            "GET", "/api/slate.json")
        check("build 60 side door: GET /api/slate.json "
              "still answers 200 JSON while the door is live",
              _f_st60c == 200
              and isinstance(json.loads(_f_body60c), dict))
    finally:
        app.bind_selection_hook(None)

    # (i) card controls + tap-to-slip guards, on a fresh
    # page over the fixture slate (deep store still empty
    # here — see the order note above). The standing
    # snapshot is re-based to the fixture + stub-NBA slate
    # first (the v12.3 re-base record): a later drive left
    # the all-stub chained slate on disk, whose identical
    # AAA/BBB rows collide in the image->market map and
    # whose markets are all UNPRICED — card controls are
    # pinned on priced, distinct cards.
    with open(os.path.join(
            STORAGE, "Bet_Finder-last-pull.json"),
            "w") as _fh60:
        json.dump(_restore_rb, _fh60)
    page60 = FakePage()
    app.main(page60)
    sw60 = page60.controls[1]
    board60 = sw60.content
    bsw60 = [c for c in walk(board60)
             if type(c).__name__ == "AnimatedSwitcher"]
    cards60 = bsw60[0].content
    _show60 = next(c for c in walk(cards60)
                   if type(c).__name__ == "Dropdown"
                   and [o.key for o in c.options]
                   == [k for k, _t in app.SHOW_MODES])
    _show60.on_select(SimpleNamespace(
        control=SimpleNamespace(value="all")))

    def _btn_label60(c):
        ct = getattr(c, "content", None)
        if isinstance(ct, str):
            return ct
        return getattr(ct, "value", None)
    _price60 = next(c for c in walk(cards60)
                    if type(c).__name__ == "Button"
                    and _btn_label60(c) == "Price Slate")
    _price60.on_click(SimpleNamespace())
    _rec60 = app._CURRENT_SLATE["rec"]
    _mkts60 = _rec60["markets"]
    _vrd60 = b5.run_slate(_rec60, print_out=False)
    _q60 = app.game_quotes(_mkts60)
    _ctx60 = app.lane_contexts(_mkts60)
    _cmap60 = {}
    for _m, _v in zip(_mkts60, _vrd60):
        _cmap60[app.draw_row_c(
            _m, _v, app.market_edge_pts(_m, _v))] = (_m, _v)

    def _clist60():
        _ls = [c for c in walk(cards60)
               if type(c).__name__ == "Column"]
        return max(_ls, key=lambda c: sum(
            1 for x in getattr(c, "controls", [])
            if type(x).__name__
            in ("GestureDetector", "Column")))

    def _xcol60():
        return next(
            (x for x in _clist60().controls
             if type(x).__name__ == "Column"
             and len(getattr(x, "controls", []) or []) == 2
             and type(x.controls[0]).__name__
             == "GestureDetector"),
            None)
    _dets60 = [x for x in _clist60().controls
               if type(x).__name__ == "GestureDetector"]
    _det60 = _dets60[0]
    _m60, _v60 = _cmap60[_det60.content.src]
    _det60.on_tap(SimpleNamespace(
        control=_det60,
        local_position=SimpleNamespace(x=100, y=10)))
    _xcol60v = _xcol60()
    _xdepth60 = (_xcol60v.controls[1]
                 if _xcol60v is not None else None)
    _sect60 = app._depth_sections(
        _m60, _v60, _rec60, _q60, lane_ctx=_ctx60,
        edge_pts=app.market_edge_pts(_m60, _v60))
    _xtexts60 = texts(_xdepth60) if _xdepth60 is not None \
        else []
    _xbtns60 = [_btn_label60(c) for c in walk(_xdepth60)
                if type(c).__name__ == "Button"] \
        if _xdepth60 is not None else []
    check("build 60 card controls: expanding a card "
          "mounts the controls column beneath the face — "
          "every _depth_sections title + an 'Add to slip' "
          "affordance",
          _xcol60v is not None
          and _xcol60v.controls[0].content.src
          == _det60.content.src
          and all(_t in _xtexts60 for _t, _l in _sect60)
          and "Add to slip" in _xbtns60
          and app._card_key(_m60) in app._CARD_DETAILS_OPEN)
    _add60 = next(
        (c for c in walk(_xdepth60)
         if type(c).__name__ == "Button"
         and _btn_label60(c) == "Add to slip"),
        None) if _xdepth60 is not None else None
    if _add60 is not None:
        _add60.on_click(SimpleNamespace())
    _is_leg60 = app._CARD_HOOKS.get("is_leg")
    _xcol60b = _xcol60()
    _xbtns60b = [_btn_label60(c)
                 for c in walk(_xcol60b.controls[1])
                 if type(c).__name__ == "Button"] \
        if _xcol60b is not None else []
    check("build 60 tap-to-slip: the depth column's Add "
          "to slip puts the card's own market on the "
          "parlay (is_leg hook reports it; the button "
          "flips to 'On the slip')",
          _add60 is not None
          and _is_leg60 is not None and _is_leg60(_m60)
          and "On the slip" in _xbtns60b)
    _add_leg60 = app._CARD_HOOKS.get("add_leg")

    def _leg_count60():
        return sum(1 for _mm in _mkts60 if _is_leg60(_mm))
    _add_leg60(_m60, _v60)  # duplicate: no-op
    _dup_ok60 = _leg_count60() == 1
    _others60 = [(_mm, _vv) for _mm, _vv
                 in zip(_mkts60, _vrd60)
                 if _mm is not _m60 and not _is_leg60(_mm)][:4]
    for _mm, _vv in _others60[:3]:
        _add_leg60(_mm, _vv)
    _fill_ok60 = _leg_count60() == 4
    _add_leg60(*_others60[3])  # 5th leg: refused
    check("build 60 tap-to-slip guards: a duplicate add "
          "is a no-op and a 5th leg is refused (the slip "
          "holds at most 4)",
          _dup_ok60 and _fill_ok60
          and _leg_count60() == 4
          and not _is_leg60(_others60[3][0]))
    app._CARD_DETAILS_OPEN.clear()

    # (j) G4 calibration: shaped records without outcomes
    # gate UNBUILT; the same records with outcomes joined
    # build buckets with stated-vs-realized numbers.
    _j_recs60 = [{
        "pulled_at": "2026-11-10T12:00:00-05:00",
        "markets": [
            {"key": "j1", "sport": "nfl",
             "market": "moneyline", "p": 0.62},
            {"key": "j2", "sport": "nfl",
             "market": "moneyline", "p": 0.68},
            {"key": "j3", "sport": "nfl",
             "market": "moneyline", "p": 0.65},
            {"key": "j4", "sport": "nfl",
             "market": "totals", "p": 0.55}]}]
    _j_gate60 = _hs3.shape_calibration_volume(_j_recs60)
    check("build 60 G4: shaped records WITHOUT outcomes "
          "return the UNBUILT-DATA gate, never a series",
          _j_gate60.get("gate") == "UNBUILT-DATA"
          and "buckets" not in _j_gate60)
    _j_recs60b = json.loads(json.dumps(_j_recs60))
    for _jm60, _oc60 in zip(
            _j_recs60b[0]["markets"],
            ("won", "lost", "won", "push")):
        _jm60["outcome"] = _oc60
    _j_vol60 = _hs3.shape_calibration_volume(_j_recs60b)
    _j_b60 = (_j_vol60.get("buckets") or [{}] * 10)[6]
    check("build 60 G4: the same records with outcomes "
          "joined build buckets — the 0.6 bucket states "
          "mean p 0.65 against realized 2/3, pushes "
          "counted beside",
          _j_vol60.get("decided") == 3
          and _j_vol60.get("won") == 2
          and _j_vol60.get("push") == 1
          and _j_b60.get("n") == 3
          and _j_b60.get("mean_p") == 0.65
          and _j_b60.get("realized") == 0.6667,
          f"vol={_j_vol60}")

    # (g) enrichment golden: a synthetic deep store with
    # a lopsided history for a fixture NFL game's teams,
    # driven through the pricing session.
    _g_vs60, _g_c60 = app._price_markets_cached(
        _rec["markets"], _rec, {})
    _g_m60, _g_v60 = next(
        (_m, _v) for _m, _v in zip(_rec["markets"], _g_vs60)
        if _m.get("sport") == "nfl"
        and _m.get("market") == "moneyline"
        and _m.get("side") == "home"
        and _v.get("state") == "PRICED"
        and _v.get("p") is not None)
    _g_engine60 = b5.run_slate(
        {**_rec, "markets": [_g_m60]}, print_out=False)[0]
    check("build 60 enrichment: with an EMPTY deep store "
          "the market's verdict is identical to the "
          "engine-only result",
          _g_v60 == _g_engine60
          and "deep history:" not in (
              (_g_v60.get("note") or "")
              + (_g_v60.get("detail") or "")))
    _g_home60 = app.team_name(_g_m60, "home")
    _g_away60 = app.team_name(_g_m60, "away")

    def _gt60(eid, abbr, name):
        return {"espn_id": eid, "abbr": abbr, "name": name,
                "short": name, "location": name}
    _g_H60 = _gt60("GH", "GH", _g_home60)
    _g_A60 = _gt60("GA", "GA", _g_away60)
    _g_results60 = []
    for _i60 in range(8):
        _opp60 = _gt60(f"GO{_i60}", f"O{_i60}",
                       f"Opponent Team {_i60}")
        _d60 = f"2026-09-{3 + _i60:02d}"
        _g_results60.append(
            {"league": "nfl", "espn_id": f"gg-h{_i60}",
             "date": _d60, "home": _g_H60, "away": _opp60,
             "home_score": 30, "away_score": 10,
             "winner": "home"})
        _g_results60.append(
            {"league": "nfl", "espn_id": f"gg-a{_i60}",
             "date": _d60, "home": _opp60, "away": _g_A60,
             "home_score": 28, "away_score": 7,
             "winner": "home"})
    for _i60 in range(3):
        _g_results60.append(
            {"league": "nfl", "espn_id": f"gg-x{_i60}",
             "date": f"2026-10-0{1 + _i60}",
             "home": _g_H60, "away": _g_A60,
             "home_score": 24, "away_score": 17,
             "winner": "home"})
    _dh60.record_results(app.deep_history_root(),
                         _g_results60)
    _g_sess60 = app._pricing_session([_g_m60], _rec, {})
    app._price_session_slice(_g_sess60)
    _g_ev60 = _g_sess60["verdicts"][0]
    check("build 60 enrichment golden: with a lopsided "
          "deep history loaded, the priced moneyline's "
          "note carries 'deep history:' and its p moved "
          "toward the loaded (home) side vs the "
          "unenriched price",
          "deep history:" in ((_g_ev60.get("note") or "")
                               + (_g_ev60.get("detail")
                                  or ""))
          and _g_ev60.get("p") is not None
          and _g_v60.get("p") is not None
          and _g_ev60["p"] > _g_v60["p"],
          f"p {_g_v60.get('p')} -> {_g_ev60.get('p')}")

    # (h) settling join: synthetic ledger verdicts +
    # synthetic deep results -> settle_ledger_from_deep_
    # history settles them; the fold shows the outcomes.
    _h_BOS60 = _gt60("HB", "BOS", "Boston Celtics")
    _h_MIA60 = _gt60("HM", "MIA", "Miami Heat")
    _dh60.record_results(
        app.deep_history_root(),
        [{"league": "nba", "espn_id": "hg-1",
          "date": "2026-11-20", "home": _h_BOS60,
          "away": _h_MIA60, "home_score": 110,
          "away_score": 100, "winner": "home"}])
    _h_base60 = {"sport": "nba", "fd_event_id": 9001,
                 "market_time": "2026-11-20T19:00:00-05:00",
                 "home": "Boston Celtics",
                 "away": "Miami Heat", "price": -110}
    _h_mkts60 = [
        dict(_h_base60, fd_market_id="hm1",
             fd_selection_id="hs1", market="moneyline",
             side="home", line=None),
        dict(_h_base60, fd_market_id="hm2",
             fd_selection_id="hs2", market="moneyline",
             side="away", line=None),
        dict(_h_base60, fd_market_id="hm3",
             fd_selection_id="hs3", market="spread",
             side="home", line=-5.5),
        dict(_h_base60, fd_market_id="hm4",
             fd_selection_id="hs4", market="totals",
             side="over", line=210.0)]
    _vl.log_verdicts(
        app.verdict_ledger_dir(),
        "2026-11-20T12:00:00-05:00", _h_mkts60,
        [{"p": 0.6, "verdict": "BET HERE"}] * 4,
        ["BET NOW", "DO NOT BET", "BET NOW", "DO NOT BET"])
    _h_res60 = app.settle_ledger_from_deep_history()
    _h_fold60 = _vl.read_ledger(app.verdict_ledger_dir())
    _h_out60 = [(_h_fold60.get(_vl.market_key(_m)) or {})
                .get("outcome") for _m in _h_mkts60]
    check("build 60 settling join: synthetic verdicts "
          "settle from the deep archive with the expected "
          "outcomes (moneyline won/lost, spread won, "
          "exact-tie totals push)",
          _h_out60 == ["won", "lost", "won", "push"]
          and _h_res60.get("settled", 0) >= 4,
          f"outcomes={_h_out60} res={_h_res60}")
    check("build 60 settling join: settled entries stay "
          "settled — a second settle pass settles none of "
          "them again",
          all((_h_fold60.get(_vl.market_key(_m)) or {})
              .get("outcome") is not None
              for _m in _h_mkts60)
          and app.settle_ledger_from_deep_history()
          .get("settled", 0) == 0)

    # ---------- build 61 gate ----------
    # Deterministic checks for the build-61 sections, in the
    # harness's own style: no network, synthetic stores in
    # temp dirs, hand-computed values where math is pinned.
    import pricing_insights as _pi61
    import self_grade as _sg61
    import results_feed as _rf61

    # (§1) boot report: structure + honest labeling. Every
    # timing is a real monotonic measurement or None; the
    # report persists to storage as JSON and reads back.
    _rep61 = app.collect_boot_report(
        {"first_paint": 1.25, "first_priced_board": 3.5})
    check("build 61 boot report: structure — kind, recorded_at, "
          "fit inventory, interpreter facts, storage paths, "
          "store mechanism all present",
          _rep61.get("kind") == "on-device boot report"
          and bool(_rep61.get("recorded_at"))
          and set(_rep61.get("fit_inventory") or {})
          == {"present", "expected", "missing"}
          and _rep61.get("python_version")
          == sys.version.split()[0]
          and "America/Detroit" in (
              _rep61.get("timezone_database") or "")
          and _rep61.get("storage_dir") == app.storage_dir()
          and bool(_rep61.get("history_store_dir"))
          and bool(_rep61.get("verdict_ledger_dir"))
          and bool(_rep61.get("deep_history_root"))
          and "JSONL" in (
              _rep61.get("history_store_mechanism") or ""),
          f"rep={_rep61}")
    check("build 61 boot report: measured values labelled "
          "measured, nothing simulated in the report",
          _rep61["timings_s"] == {
              "first_paint": 1.25,
              "time_to_first_priced_board": 3.5}
          and _rep61.get("timing_basis", "").startswith(
              "measured on this device")
          and "simulat" not in json.dumps(_rep61).lower())
    app.save_boot_report(_rep61)
    _rep61b = app.load_boot_report()
    _lines61 = app.boot_report_lines(_rep61b)
    check("build 61 boot report: persisted to storage as JSON "
          "and read back with its timestamp; the Dev lines "
          "label the timings measured",
          _rep61b == _rep61
          and any("measured" in ln for ln in _lines61)
          and any((_rep61.get("recorded_at") or "") in ln
                  for ln in _lines61)
          and any("1.25s (measured)" in ln for ln in _lines61))
    check("build 61 boot report: an unmeasured timing reads "
          "as not measured, never as a number",
          any("not measured" in ln for ln in
              app.boot_report_lines(
                  app.collect_boot_report({}))))

    # (§8a) state restore round-trip: sport view + Show
    # filter + segment + expanded cards persist and reload
    # exactly (scroll has no Flet 1.0.4 getter — the expanded
    # card is the restore anchor, per save_ui_state).
    app.save_ui_state({"sport_view": "nfl", "show": "golden",
                       "board_seg": "finds",
                       "expanded": [["nfl", "DET", "GB"]]})
    _ui61 = app.load_ui_state()
    check("build 61 state restore: ui-state round-trip — "
          "sport/filter/segment/expanded survive verbatim",
          _ui61.get("sport_view") == "nfl"
          and _ui61.get("show") == "golden"
          and _ui61.get("board_seg") == "finds"
          and _ui61.get("expanded") == [["nfl", "DET", "GB"]],
          f"ui={_ui61}")
    app.save_follows({"teams": ["Detroit Lions"],
                      "players": ["J. Goff"]})
    check("build 61 follows: follows round-trip through "
          "storage",
          app.load_follows() == {"teams": ["Detroit Lions"],
                                 "players": ["J. Goff"]})

    # (§8d) universal search resolves to the exact card: the
    # hit's key IS the selection resolver's market key, and
    # the pending-selection slot delivers it exactly once.
    _sm61 = {"sport": "nba", "home": "Los Angeles Lakers",
             "away": "Boston Celtics", "market": "moneyline",
             "side": "home", "price": -110, "player": None}
    _hits61 = app.search_universe("lakers", [_sm61])
    _key61 = app.history_store.market_key(_sm61)
    app._PENDING_SELECTION["sel"] = {
        "market_key": _hits61[0]["key"] if _hits61 else None}
    _taken61 = app._take_pending_selection()
    check("build 61 search: 'lakers' resolves to the exact "
          "card — hit key == the market's selection key, "
          "delivered through the pending slot exactly once",
          len(_hits61) == 1 and _hits61[0]["key"] == _key61
          and _taken61 == {"market_key": _key61}
          and app._take_pending_selection() is None,
          f"hits={_hits61} taken={_taken61}")

    # (§3) lean golden: with an EMPTY deep store and an EMPTY
    # ledger (fresh storage root), the pricing session's
    # verdicts are byte-identical to the verdicts the build
    # 60 gate computed for the same fixture slate (_g_vs60),
    # and the lean map reads exact build-60 weights, cap 3.0.
    _env61 = os.environ.get("FLET_APP_STORAGE_DATA")
    _fresh61 = tempfile.mkdtemp(prefix="betfi61-fresh-")
    try:
        os.environ["FLET_APP_STORAGE_DATA"] = _fresh61
        _lw61 = app.lean_weights_map()
        _vs61, _c61 = app._price_markets_cached(
            _rec["markets"], _rec, {})
        check("build 61 lean golden: empty store = build-60 "
              "verdicts on the fixture slate (full-list "
              "equality with the build 60 gate's own run)",
              _vs61 == _g_vs60,
              f"n={len(_vs61)} vs {len(_g_vs60)}")
        check("build 61 lean: empty ledger reads exact "
              "build-60 weights and the cap never exceeds 3.0",
              bool(_lw61) and all(
                  w.get("weights") == _sg61.BUILD60_WEIGHTS
                  and w.get("cap") == 3.0
                  and w.get("cap") <= 3.0
                  for w in _lw61.values()),
              f"lw={_lw61}")
        # (§5) interval presence on priced cards: every
        # PRICED verdict of the same session carries a
        # parallel interval containing its p; no counts at
        # all yields the honest full-width interval + wording.
        _ivs61 = app._LAST_SESSION.get("intervals") or []
        _priced61 = [(v, iv) for v, iv in zip(_vs61, _ivs61)
                     if v.get("state") == "PRICED"
                     and v.get("p") is not None]
        check("build 61 intervals: every priced verdict on "
              "the fixture session carries an interval with "
              "low <= p <= high",
              bool(_priced61) and len(_ivs61) == len(_vs61)
              and all(iv is not None
                      and iv["low"] <= v["p"] <= iv["high"]
                      for v, iv in _priced61),
              f"priced={len(_priced61)} ivs={len(_ivs61)}")
    finally:
        if _env61 is None:
            os.environ.pop("FLET_APP_STORAGE_DATA", None)
        else:
            os.environ["FLET_APP_STORAGE_DATA"] = _env61
    _iv061 = _pi61.probability_interval(0.6, {})
    check("build 61 intervals: no counts -> full-width "
          "interval and the honest no-history wording",
          _iv061["n_eff"] == 0 and _iv061["low"] == 0.0
          and _iv061["high"] == 1.0
          and "not enough history" in (
              app.interval_text(_iv061) or ""))

    # (§3/§4) loop bounds + CLV/coverage math on a synthetic
    # ledger: 240 graded verdicts stated 0.90, realized 0.50.
    _store61 = tempfile.mkdtemp(prefix="betfi61-grade-")
    _mk61, _vd61, _ly61, _rs61 = [], [], [], []
    for _i61 in range(240):
        _m61 = {"sport": "nfl", "fd_event_id": 5000 + _i61,
                "fd_market_id": f"bm{_i61}",
                "fd_selection_id": f"bs{_i61}",
                "market": "moneyline", "side": "home",
                "line": None, "price": -110,
                "market_time": "2026-11-15T18:00:00Z",
                "home": "Lions", "away": "Bears"}
        _mk61.append(_m61)
        _vd61.append({"p": 0.90, "verdict": "BET HERE"})
        _ly61.append("BET NOW")
        _rs61.append({"key": _vl.market_key(_m61),
                      "outcome": "won" if _i61 % 2 == 0
                      else "lost",
                      "closing_price": -130})
    _vl.log_verdicts(_store61, "2026-11-12T10:00:00-05:00",
                     _mk61, _vd61, _ly61)
    _vl.settle_outcomes(_store61, _rs61,
                        "2026-11-16T01:00:00-05:00")
    _gr61 = _vl.graded_outcomes(_store61)
    _cal61 = _sg61.calibration_table(_gr61)
    _clv61 = _sg61.clv_table(_gr61)
    _cov61 = _sg61.clv_coverage(_gr61)
    _cg61 = (_cal61.get("groups") or [{}])[0]
    _vg61 = (_clv61.get("groups") or [{}])[0]
    check("build 61 calibration math: 240 graded at p 0.90, "
          "half won — group n 240, mean_p 0.90, realized 0.50, "
          "every bucket carries n + thin flag",
          _cal61.get("n") == 240 and _cg61.get("n") == 240
          and abs(_cg61.get("mean_p", 0) - 0.90) < 1e-9
          and abs(_cg61.get("realized", 0) - 0.50) < 1e-9
          and all("n" in b and "thin" in b
                  for b in _cg61.get("buckets") or [])
          and _cg61.get("n") == sum(
              b["n"] for b in _cg61.get("buckets") or []),
          f"cal={_cg61}")
    check("build 61 CLV/coverage math: close -130 vs our "
          "-110 on all 240 — mean CLV +4.1408, beat share 1.0, "
          "coverage counts all 240 with a close",
          abs((_vg61.get("mean_clv_pts") or 0) - 4.1408) < 0.001
          and _vg61.get("beat_close_share") == 1.0
          and _vg61.get("n") == 240
          and _vg61.get("n_without_clv") == 0
          and (_cov61.get("markets") or [{}])[0].get(
              "n_with_clv") == 240,
          f"clv={_vg61} cov={_cov61}")
    _caps61 = []
    _bounds61 = True
    for _s61 in range(60):
        _d61 = _sg61.tune_league(
            _store61, "nfl",
            f"2026-11-17T{_s61:02d}:00:00-05:00")
        _w61 = _sg61.current_weights(_store61, "nfl")
        _caps61.append(_w61["cap"])
        for _comp61, (_lo61, _hi61) in \
                _sg61.WEIGHT_BOUNDS.items():
            _bounds61 = _bounds61 and (
                _lo61 <= _w61["weights"][_comp61] <= _hi61)
        _bounds61 = _bounds61 and (
            _sg61.CAP_FLOOR <= _w61["cap"] <= 3.0)
        if _d61["action"] == "none":
            break
    check("build 61 loop bounds: repeated tuning on the "
          "synthetic store — weights stay inside the sealed "
          "bounds and the cap never grows past 3.0",
          _bounds61 and all(
              b <= a for a, b in zip(_caps61, _caps61[1:])),
          f"caps={_caps61}")

    # (§6) live parser on the saved ESPN-shaped fixture: the
    # in-progress game parses with scores/period/clock and
    # units_remaining in NBA minutes ((4-3)*12 + 5 = 17);
    # the final in the same payload is NOT shaped live.
    with open(os.path.join(
            HERE, "harness_fixtures",
            "espn_nba_live.json")) as _lf61:
        _live61 = _rf61.parse_live_scoreboard(
            "nba", _date60(2024, 11, 15), json.load(_lf61))
    check("build 61 live parser: the saved fixture's "
          "in-progress game parses (80-74, Q3, 17.0 units "
          "remaining) and its final is excluded",
          len(_live61) == 1
          and _live61[0]["home_score"] == 80
          and _live61[0]["away_score"] == 74
          and _live61[0]["period"] == 3
          and _live61[0]["units_remaining"] == 17.0,
          f"live={_live61}")

    # (§7) stale badge evidence fields: a frozen market amid
    # moving peers is flagged and the flag carries every
    # evidence field the badge prints.
    _pulls61 = [{"ts": 1700000000 + 600 * i, "price": -110}
                for i in range(6)]
    _peers61 = [{"ts": 1700000000 + 600 * i,
                "implied": 0.50 + 0.02 * i} for i in range(6)]
    _det61 = _pi61.detect_stale_line(_pulls61, _peers61)
    check("build 61 stale badge: frozen line flagged with "
          "its evidence (pulls_since_move, frozen_minutes, "
          "peer_move_pts, last_move_at all populated)",
          _det61.get("stale") is True
          and _det61.get("pulls_since_move") == 5
          and (_det61.get("frozen_minutes") or 0) >= 30
          and (_det61.get("peer_move_pts") or 0) > 5
          and _det61.get("last_move_at") is not None,
          f"det={_det61}")

    # (§2/escb) payload completeness: every local module
    # main.py imports is in build_escb's payload list.
    import ast as _ast61
    _tree61 = _ast61.parse(_src)
    _mods61 = {n.names[0].name.split(".")[0]
               for n in _ast61.walk(_tree61)
               if isinstance(n, _ast61.Import)}
    _local61 = {m for m in _mods61
                if os.path.exists(os.path.join(HERE, m + ".py"))}
    _escb61 = open(os.path.join(HERE, "build_escb.py")).read()
    check("build 61 escb payload: every module main.py "
          "imports is carried by the bundle builder",
          bool(_local61) and all(
              f'"{m}.py"' in _escb61 for m in _local61),
          f"local={sorted(_local61)}")

    # ---------- build 62 gate (rendering integrity) ----------
    # The bitmap canvas stays at its 390 dp design size; the
    # CONTROLS scale to the live viewport (usable width is
    # page.width - 32 at the app's 16 dp page padding). These
    # checks drive a fresh boot through FakePage.width +
    # page.on_resized exactly as a device resize would.
    _vw62 = app._VIEWPORT["w"]
    _dp62 = {}
    for _w62 in (320, 360, 390, 430, 200, 2000):
        app._VIEWPORT["w"] = _w62
        _dp62[_w62] = app._card_dp_w()
    app._VIEWPORT["w"] = _vw62
    check("build 62 viewport tracker: _card_dp_w clamps the "
          "usable width (288@320, 328@360, 358@390, 390@430, "
          "280 floor, 390 cap)",
          _dp62 == {320: 288, 360: 328, 390: 358, 430: 390,
                    200: 280, 2000: 390},
          f"dp={_dp62}")

    app.save_follows({"teams": ["Georgia Tech"],
                      "players": []})
    page62 = FakePage()
    page62.width = 320
    # The gate boot must stay offline: the build-60 sections
    # above recorded synthetic results into the real
    # deep-history store, so a fresh boot's deep-history
    # worker would attempt its live incremental fetch (the
    # worker's documented harness-safe path is the empty
    # store — point the root at one for this boot only).
    _dh_root62 = app.deep_history_root
    app.deep_history_root = lambda: tempfile.mkdtemp(
        prefix="betfi62-empty-deep-")
    try:
        app.main(page62)
    finally:
        app.deep_history_root = _dh_root62
    check("build 62 FakePage: main() registers a resize "
          "handler on the page",
          callable(getattr(page62, "on_resized", None)))
    _sw62 = page62.controls[1]
    _board62 = _sw62.content
    # The §8a restore can boot this page on the finds
    # segment; drive the board segment to All cards so the
    # switcher hosts cards_view before measuring it.
    _bseg62 = next(c for c in walk(_board62)
                   if type(c).__name__ == "SegmentedButton")
    _bseg62.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"all"})))
    _bsw62 = [c for c in walk(_board62)
              if type(c).__name__ == "AnimatedSwitcher"]
    _cv62 = _bsw62[0].content
    _wrap62 = _cv62.controls[0].controls[1]
    _pane62 = _wrap62.controls[0]

    def _cards_list62():
        for c in walk(_cv62):
            if type(c).__name__ == "Column" and any(
                    type(x).__name__ == "GestureDetector"
                    for x in getattr(c, "controls", []) or []):
                return c
        return None

    def _num_widths62(root):
        out = []
        for c in walk(root):
            w = getattr(c, "width", None)
            if isinstance(w, (int, float)) \
                    and abs(w) != float("inf"):
                out.append(w)
        return out

    _exp62 = {320: 288, 360: 328, 390: 358, 430: 390}
    _fit62 = True
    _detw62 = {}
    for _w62, _e62 in _exp62.items():
        page62.width = _w62
        page62.on_resized(None)
        _cl62 = _cards_list62()
        _dets62 = [c for c in walk(_cl62)
                   if type(c).__name__ == "GestureDetector"]
        _detw62[_w62] = sorted({c.content.width
                                for c in _dets62})
        _fit62 = _fit62 and bool(_dets62) and all(
            c.content.width == _e62 for c in _dets62) and all(
            w <= _w62 - 32 for w in _num_widths62(_cl62))
    check("build 62 card widths fit the viewport at "
          "320/360/390/430: every card face sits at the "
          "effective width and no control in the list is "
          "wider than W-32",
          _fit62, f"widths={_detw62}")
    _cl62 = _cards_list62()
    check("build 62 FAB compensation: the cards list ends "
          "with a spacer at least 48 dp tall so the "
          "back-to-top button never covers the last card",
          type(_cl62.controls[-1]).__name__ == "Container"
          and (_cl62.controls[-1].height or 0) >= 48,
          f"last={type(_cl62.controls[-1]).__name__} "
          f"h={getattr(_cl62.controls[-1], 'height', None)}")

    # depth controls fit too, on the narrowest viewport.
    # The gate page inherits the §8a-restored board filters
    # (Show / sport view) — reset both to All through their
    # own dropdowns so the fixture's first market is on the
    # board to expand.
    for _d62 in [c for c in walk(_cv62)
                 if type(c).__name__ == "Dropdown"]:
        _keys62 = [o.key for o in (_d62.options or [])]
        if _keys62 == [k for k, _t in app.SHOW_MODES] \
                or (_keys62[:1] == ["all"]
                    and "golden" not in _keys62
                    and len(_keys62) <= 4):
            _d62.on_select(SimpleNamespace(
                control=SimpleNamespace(value="all")))
    page62.width = 320
    page62.on_resized(None)
    app._CARD_DETAILS_OPEN.add(app._card_key(_rec["markets"][0]))
    page62.on_resized(None)
    _cl62 = _cards_list62()
    _depth62 = [c for c in walk(_cl62)
                if type(c).__name__ == "Container"
                and isinstance(getattr(c, "width", None),
                               (int, float))]
    check("build 62 depth controls fit at 320: an expanded "
          "card's depth sections sit at the effective width "
          "and nothing in the list exceeds 288",
          bool(_depth62) and all(
              c.width == 288 for c in _depth62) and all(
              w <= 288 for w in _num_widths62(_cl62)),
          f"depth={[c.width for c in _depth62]}")
    check("build 62 two-pane allocation: the detail wrapper "
          "stays hidden at phone width even with a card "
          "expanded",
          _wrap62.visible is False and _pane62.visible is False)
    page62.width = 1300
    page62.on_resized(None)
    check("build 62 two-pane allocation: at >=1200 the "
          "wrapper allocates and the pane fills with the "
          "expanded card's depth — driven by on_resized "
          "alone, no manual render",
          _wrap62.visible is True and _pane62.visible is True
          and len(_pane62.controls) >= 2,
          f"wrap={_wrap62.visible} pane={_pane62.visible} "
          f"n={len(_pane62.controls)}")
    page62.width = 800
    page62.on_resized(None)
    check("build 62 resize breakpoint: dropping back below "
          "1200 through on_resized hides the wrapper again",
          _wrap62.visible is False and _pane62.visible is False)
    app._CARD_DETAILS_OPEN.discard(
        app._card_key(_rec["markets"][0]))

    # images regression guard: every card-family image
    # carries width + height + fit at the effective width
    page62.width = 320
    page62.on_resized(None)
    _imgs62 = [c for c in walk(_board62)
               if type(c).__name__ == "Image"]
    _sk62 = app.skeleton_card()
    _hi62 = app._header_image("NFL · 3 markets", app.INK)
    check("build 62 images regression guard: every image "
          "on the board carries width, height and fit; the "
          "skeleton and section-header images scale to the "
          "effective width with proportional heights",
          bool(_imgs62) and all(
              i.width and i.height and i.fit is not None
              for i in _imgs62)
          and _sk62.width == 288 and _sk62.fit is not None
          and abs(_sk62.height - 59 * 288 / 390) < 0.6
          and _hi62.width == 288
          and abs(_hi62.height - 29 * 288 / 390) < 0.6,
          f"sk={_sk62.width}x{_sk62.height} "
          f"hi={_hi62.width}x{_hi62.height}")

    # search results truncate (TextButton carrying an
    # ellipsizing single-line Text)
    _sf62 = next(c for c in walk(_cv62)
                 if type(c).__name__ == "TextField"
                 and "Search teams" in (
                     getattr(c, "hint_text", "") or ""))
    _sf62.on_change(SimpleNamespace(
        control=SimpleNamespace(value="green")))
    _uni62 = next(c for c in walk(_cv62)
                  if type(c).__name__ == "Column" and any(
                      type(x).__name__ == "TextButton"
                      for x in getattr(c, "controls", []) or []))
    check("build 62 search results truncate: each result "
          "is a TextButton whose content Text ellipsizes "
          "on one line",
          bool(_uni62.controls) and all(
              type(getattr(b, "content", None)).__name__
              == "Text"
              and b.content.overflow
              == ft.TextOverflow.ELLIPSIS
              and b.content.max_lines == 1
              for b in _uni62.controls),
          f"n={len(_uni62.controls)}")

    # parlay: picker expands (no infinite width), leg rows
    # ellipsize, money rows wrap
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=1)))
    _slip62 = _sw62.content
    _ssw62 = [c for c in walk(_slip62)
              if type(c).__name__ == "AnimatedSwitcher"]
    _seg62 = next(c for c in walk(_slip62)
                  if type(c).__name__ == "SegmentedButton")
    _seg62.on_change(SimpleNamespace(
        control=SimpleNamespace(selected={"parlay"})))
    _pv62 = _ssw62[0].content
    _dd62 = next(c for c in walk(_pv62)
                 if type(c).__name__ == "Dropdown"
                 and (c.options or []))
    check("build 62 parlay picker: the leg dropdown "
          "expands to its row instead of claiming infinite "
          "width",
          _dd62.expand is True
          and _dd62.width != float("inf"),
          f"expand={_dd62.expand} width={_dd62.width}")
    _opts62 = [(o.key, o.text or "") for o in _dd62.options]
    _opts62.sort(key=lambda t: (
        "Player Props" not in t[1], -len(t[1])))
    _dd62.value = _opts62[0][0]
    _dd62.on_select(SimpleNamespace(control=_dd62))
    _add62 = next(c for c in walk(_pv62)
                  if type(c).__name__ == "Button"
                  and getattr(c, "content", None) == "Add leg")
    _add62.on_click(SimpleNamespace())
    _legs62 = [c for c in walk(_pv62)
               if type(c).__name__ == "Row" and any(
                   type(x).__name__ == "IconButton"
                   for x in getattr(c, "controls", []) or [])]
    _legok62 = bool(_legs62)
    for _r62 in _legs62:
        _col62 = _r62.controls[0]
        _sel62, _meta62 = _col62.controls[0], _col62.controls[1]
        _legok62 = _legok62 and _col62.expand is True \
            and _sel62.overflow == ft.TextOverflow.ELLIPSIS \
            and _sel62.max_lines == 1 \
            and _meta62.overflow == ft.TextOverflow.ELLIPSIS
    check("build 62 parlay leg rows: the text column "
          "expands; the selection ellipsizes on one line "
          "and the meta line ellipsizes (longest label on "
          "the pull added as the leg)",
          _legok62, f"legs={len(_legs62)} pick={_opts62[0][1]!r}")
    _money62 = [c for c in walk(_pv62)
                if type(c).__name__ == "Row" and any(
                    type(x).__name__ == "TextField"
                    for x in getattr(c, "controls", []) or [])]
    check("build 62 parlay money rows: bankroll and stake "
          "rows wrap",
          len(_money62) >= 2 and all(
              r.wrap for r in _money62),
          f"wraps={[r.wrap for r in _money62]}")

    # _kv_row discipline, exercised in the Dev tree (every
    # identity row is a _kv_row; the Storage value is a
    # long unbroken path token)
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=4)))
    _tile62 = next(c for c in walk(_sw62.content)
                   if type(c).__name__ == "ListTile"
                   and getattr(getattr(c, "title", None),
                               "value", None) == "Dev")
    _tile62.on_click(SimpleNamespace())
    _kv62 = [c for c in walk(_sw62.content)
             if type(c).__name__ == "Row"
             and getattr(c, "controls", None)
             and type(c.controls[0]).__name__ == "Container"
             and getattr(c.controls[0], "width", None) == 110]
    check("build 62 _kv_row discipline: every Dev identity "
          "row's value Text expands and ellipsizes, so a "
          "long unbroken value can never push the row out",
          len(_kv62) >= 8 and all(
              c.controls[1].expand is True
              and c.controls[1].overflow
              == ft.TextOverflow.ELLIPSIS
              for c in _kv62),
          f"kv={len(_kv62)}")
    _cred62 = [c for c in walk(_sw62.content)
               if type(c).__name__ == "Text"
               and (c.value or "").startswith("Analysis only")]
    check("build 62 Dev credit row: the analysis-only line "
          "expands beside its icon",
          bool(_cred62) and all(
              c.expand is True for c in _cred62))

    # brief wrap bounds at 320 (followed-game labels and
    # strongest-edge lines carry max_lines=2 + ELLIPSIS)
    page62.width = 320
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=6)))
    _bt62 = [c for c in walk(_sw62.content)
             if type(c).__name__ == "Text"]
    _fol62 = [c for c in _bt62 if " at " in (c.value or "")
              and c.size == 12]
    _edge62 = [c for c in _bt62
               if "edge " in (c.value or "")
               and "pts" in (c.value or "")]
    check("build 62 brief bounds at 320: followed-game "
          "labels and strongest-edge lines cap at two "
          "ellipsized lines",
          bool(_fol62) and bool(_edge62) and all(
              c.max_lines == 2
              and c.overflow == ft.TextOverflow.ELLIPSIS
              for c in _fol62 + _edge62),
          f"fol={len(_fol62)} edge={len(_edge62)}")
    _ss62i = _src.index('"Followed sides"')
    _strip_src62 = _src[_ss62i:_src.index("[:6]]", _ss62i)]
    check("build 62 follow-alert strip: the strip's line "
          "Texts cap at two ellipsized lines (source-pinned "
          "— the strip only renders with live follow alerts "
          "on file)",
          "max_lines=2" in _strip_src62
          and "ELLIPSIS" in _strip_src62)
    _conf_src62 = _src[_src.index("Confirm: you placed "
                                  "exactly these legs"):]
    _conf_src62 = _conf_src62[:_conf_src62.index("secondary_button")]
    check("build 62 protected confirm row: the Yes / Not "
          "yet row wraps (source-pinned — the row only "
          "renders mid-confirmation)",
          "wrap=True" in _conf_src62)

    # generic row fixed-width budget over every
    # destination tree at 320 and 360: a non-wrapping,
    # non-scrolling row with no expanding or container
    # child may not claim more fixed width than W-32
    def _budget_bad62(root, budget):
        bad = []
        for c in walk(root):
            if type(c).__name__ != "Row":
                continue
            if getattr(c, "wrap", None):
                continue
            if getattr(c, "scroll", None) is not None:
                continue
            kids = getattr(c, "controls", []) or []
            if any(getattr(k, "expand", None) for k in kids):
                continue
            if any(type(k).__name__ in (
                    "Column", "Row", "Stack", "ResponsiveRow")
                    for k in kids):
                continue
            fixed = sum(
                w for k in kids
                for w in [getattr(k, "width", None)]
                if isinstance(w, (int, float))
                and abs(w) != float("inf"))
            fixed += (getattr(c, "spacing", 0) or 0) \
                * max(0, len(kids) - 1)
            if fixed > budget:
                bad.append(fixed)
        return bad

    _bad62 = []
    for _w62 in (320, 360):
        page62.width = _w62
        page62.on_resized(None)
        for _idx62 in range(7):
            page62.navigation_bar.on_change(SimpleNamespace(
                control=SimpleNamespace(
                    selected_index=_idx62)))
            _bad62 += [(_w62, _idx62, b) for b in
                       _budget_bad62(_sw62.content, _w62 - 32)]
            if _idx62 == 0:
                _bs62 = next(
                    c for c in walk(_sw62.content)
                    if type(c).__name__ == "SegmentedButton")
                _bs62.on_change(SimpleNamespace(
                    control=SimpleNamespace(
                        selected={"finds"})))
                _bad62 += [(_w62, "finds", b) for b in
                           _budget_bad62(_sw62.content,
                                         _w62 - 32)]
                _bs62.on_change(SimpleNamespace(
                    control=SimpleNamespace(
                        selected={"all"})))
            if _idx62 == 1:
                _ss62 = next(
                    c for c in walk(_sw62.content)
                    if type(c).__name__ == "SegmentedButton")
                for _tool62 in ("parse", "parlay", "solver"):
                    _ss62.on_change(SimpleNamespace(
                        control=SimpleNamespace(
                            selected={_tool62})))
                    _bad62 += [(_w62, _tool62, b) for b in
                               _budget_bad62(_sw62.content,
                                             _w62 - 32)]
            if _idx62 == 5:
                _st62 = next(
                    (c for c in walk(_sw62.content)
                     if type(c).__name__ == "SegmentedButton"),
                    None)
                if _st62 is not None:
                    for _opt62 in ("tape", "matrix", "chain",
                                   "holdings"):
                        _st62.on_change(SimpleNamespace(
                            control=SimpleNamespace(
                                selected={_opt62})))
                        _bad62 += [(_w62, _opt62, b) for b in
                                   _budget_bad62(
                                       _sw62.content, _w62 - 32)]
    check("build 62 row fixed-width budget: no destination "
          "tree carries a rigid row wider than the usable "
          "width at 320 or 360",
          not _bad62, f"bad={_bad62[:6]}")
    page62.width = 390
    page62.on_resized(None)

    # ---------- build 62 gate (animations + QoL) ----------
    # Toggle round-trip through the JSON store (temp storage).
    app.set_animations_enabled(False)
    _off62 = (app._ANIM["enabled"] is False
              and app.load_animations_enabled() is False)
    app.set_animations_enabled(True)
    check("build 62 animations toggle: set/get round-trips "
          "through the persisted JSON store (off persists, "
          "on persists, module flag follows)",
          _off62 and app._ANIM["enabled"] is True
          and app.load_animations_enabled() is True)

    # Gates with animations OFF (module-level probes).
    app.set_animations_enabled(False)
    _pb62 = app.secondary_button("Probe", lambda e: None)
    _pb62.on_click(SimpleNamespace())
    _probe62 = ft.Container()
    _up62 = page62.updates
    app._settle_in(page62, _probe62)
    check("build 62 gates off: pressify leaves the control "
          "with no animate_scale pulse and no click scale; "
          "_settle_in leaves a probe's scale/offset untouched "
          "and ships no update",
          _pb62.animate_scale is None
          and getattr(_pb62, "scale", None) in (None, 1.0)
          and getattr(_probe62, "scale", None) is None
          and getattr(_probe62, "offset", None) is None
          and page62.updates == _up62,
          f"anim={_pb62.animate_scale} scale={_pb62.scale} "
          f"probe={_probe62.scale}/{_probe62.offset}")
    app.set_animations_enabled(True)
    _pb62 = app.secondary_button("Probe", lambda e: None)
    _probe62 = ft.Container()
    _up62 = page62.updates
    app._settle_in(page62, _probe62)
    check("build 62 gates on: pressify arms the animate_scale "
          "pulse; _settle_in performs its two-state settle "
          "(two updates, identity scale/offset at rest)",
          _pb62.animate_scale is not None
          and _probe62.animate_scale is not None
          and float(_probe62.scale.scale) == 1.0
          and _probe62.offset.x == 0 and _probe62.offset.y == 0
          and page62.updates == _up62 + 2,
          f"updates={page62.updates - _up62}")

    # _switcher gate: a fresh boot with animations persisted
    # OFF builds every AnimatedSwitcher at duration 0.
    app.set_animations_enabled(False)
    page63 = FakePage()
    _dh_root63 = app.deep_history_root
    app.deep_history_root = lambda: tempfile.mkdtemp(
        prefix="betfi62-empty-deep-")
    try:
        app.main(page63)
    finally:
        app.deep_history_root = _dh_root63
    _sws63 = [c for c in walk(page63.controls[1])
              if type(c).__name__ == "AnimatedSwitcher"]
    check("build 62 switcher gate: with animations off, a "
          "fresh boot's AnimatedSwitchers all carry duration 0",
          bool(_sws63) and all(c.duration == 0 for c in _sws63),
          f"durs={[c.duration for c in _sws63]}")
    app.set_animations_enabled(True)

    # Scroll reset: show() only on a real destination change;
    # on_sport_view always resets as part of the handler.
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=0)))
    _n62 = len(page62.scroll_calls)
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=0)))
    _same62 = len(page62.scroll_calls) == _n62
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=1)))
    _diff62 = (len(page62.scroll_calls) == _n62 + 1
               and page62.scroll_calls[-1]["offset"] == 0)
    _bseg63 = next(c for c in walk(page62.controls[1].content)
                   if type(c).__name__ == "SegmentedButton")
    page62.navigation_bar.on_change(SimpleNamespace(
        control=SimpleNamespace(selected_index=0)))
    _sv62 = next(
        (c for c in walk(page62.controls[1].content)
         if type(c).__name__ == "Dropdown"
         and (c.options or [])
         and c.options[0].key == "all"
         and any(o.key == "nfl" for o in c.options)), None)
    _n62 = len(page62.scroll_calls)
    if _sv62 is not None:
        _sv62.on_select(SimpleNamespace(
            control=SimpleNamespace(value="nfl")))
    check("build 62 scroll reset: show() to the SAME "
          "destination records no scroll_to, to a DIFFERENT "
          "destination records one at offset 0, and "
          "on_sport_view records one as part of the handler",
          _same62 and _diff62 and _sv62 is not None
          and len(page62.scroll_calls) == _n62 + 1
          and page62.scroll_calls[-1]["offset"] == 0,
          f"same={_same62} diff={_diff62} sv={_sv62 is not None} "
          f"calls={page62.scroll_calls[-3:]}")
    if _sv62 is not None:
        _sv62.on_select(SimpleNamespace(
            control=SimpleNamespace(value="all")))

    # Touch targets, structural.
    _chip62 = next(c for c in walk(app.name_chip("Probe Name"))
                   if type(c).__name__ == "IconButton")
    _legbtn62 = [c for c in walk(_pv62)
                 if type(c).__name__ == "IconButton"
                 and getattr(c, "tooltip", None) == "Remove leg"]
    _tert62 = app.tertiary_button("Probe", lambda e: None)
    check("build 62 touch targets: name-chip copy button is "
          "44x44 (icon still 13), the parlay leg-remove button "
          "is 44x44, and tertiary buttons are 44 tall",
          _chip62.width == 44 and _chip62.height == 44
          and _chip62.icon_size == 13
          and bool(_legbtn62) and all(
              b.width == 44 and b.height == 44 for b in _legbtn62)
          and _tert62.height == 44,
          f"chip={_chip62.width}x{_chip62.height} "
          f"legs={[(b.width, b.height) for b in _legbtn62]} "
          f"tert={_tert62.height}")

    # Source pins for the two structural QoL fixes whose
    # surfaces need a live worker / empty slate to exercise.
    _spw62 = _src[_src.index("def _sport_pull_worker"):
                  _src.index("def _auto_pull_loop")]
    _exc62 = _spw62[_spw62.index("pull failed on this"):]
    _rs62 = _src[_src.index("def render_solver"):
                 _src.index("def _sub_header")]
    check("build 62 scoped-pull failure + solver guard: the "
          "scoped worker's except re-renders the board (no "
          "stranded skeletons), and render_solver carries the "
          "no-pull empty_full guard before its first block",
          "render_cards()" in _exc62
          and "empty_full(" in _rs62
          and _rs62.index("empty_full(")
          < _rs62.index("_solver_block("))

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks "
          f"passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
