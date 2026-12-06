"""Command line: python -m kalshi_weather <command>"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from .config import CITIES, KALSHI_PROD, StrategyConfig


def _cities(arg: str):
    keys = list(CITIES) if arg == "all" else [k.strip() for k in arg.split(",")]
    bad = [k for k in keys if k not in CITIES]
    if bad:
        raise SystemExit(f"unknown city {bad}; choose from {list(CITIES)}")
    return [CITIES[k] for k in keys]


def _local_hour(city) -> int:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(city.tz)).hour


def _table(rows: list[dict]):
    if not rows:
        return
    cols = list(rows[0].keys())
    widths = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in cols}
    print("  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        print("  ".join(str(r[c]).ljust(widths[c]) for c in cols))


def _backtest_longshot(kalshi, cities, days, hour, data_dir):
    import csv
    import os
    from .longshot import LongshotConfig, backtest_longshot, collect_quotes, summarize
    cfg = LongshotConfig(hour=hour)
    end = date.today() - timedelta(days=2)
    start = end - timedelta(days=days)
    trades = []
    rows = []
    for c in cities:
        t = backtest_longshot(collect_quotes(kalshi, c, start, end, hour), cfg)
        trades += t
        rows.append({"city": c.key} | summarize(t))
    print()
    _table(rows)
    dates = sorted({t["date"] for t in trades})
    if dates:
        mid = dates[len(dates) // 2]
        print("\nFIRST HALF ", json.dumps(summarize([t for t in trades if t["date"] < mid])))
        print("SECOND HALF", json.dumps(summarize([t for t in trades if t["date"] >= mid])))
    print("TOTAL      ", json.dumps(summarize(trades)))
    if trades:
        os.makedirs(data_dir, exist_ok=True)
        with open(os.path.join(data_dir, "longshot_trades.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(trades[0]))
            w.writeheader()
            w.writerows(trades)
        print(f"\nSaved {data_dir}/longshot_trades.csv")


def _lab(kalshi, a):
    from .lab import judge, load, longshot_scan, register, windows
    from .markets import MARKETS, ORIGINAL
    if a.action == "list":
        reg = load()
        for e in reg:
            print(f"#{e['id']:<3} {'PASS' if e.get('passed') else 'fail'}  {e['name']:<36} "
                  f"{e.get('period', ''):<8} {e.get('result') or e.get('cents_per_contract', '')}")
        print(f"\n{len(reg)} experiments; {sum(1 for e in reg if e.get('passed'))} passed")
        return
    ms = [m for m in MARKETS.values() if (a.kind == "all" or m.kind == a.kind)
          and not (a.new_only and m.key in ORIGINAL)]
    start, end = windows(date.fromisoformat(a.end))["all"]
    trades, per = longshot_scan(kalshi, ms, start, end, a.hour)
    verdict = judge(trades)
    name = a.name or f"longshot_{a.hour}h_{a.kind}{'_new' if a.new_only else ''}"
    entry = register({"name": name, "period": "all", "markets": [m.key for m in ms],
                      "hour": a.hour, "passed": verdict["passed"],
                      "result": {k: verdict.get(k) for k in ("trades", "losses", "cents_per_contract",
                                                             "ci95_cents", "p_value", "halves_cents")},
                      "per_market_cents": {k: v.get("cents_per_contract") for k, v in per.items()}})
    print(json.dumps(entry["result"]))
    print(f"{'PASS' if verdict['passed'] else 'FAIL'} (experiment #{entry['id']}, "
          f"{len(load())} experiments on record)")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kalshi_weather")
    ap.add_argument("--data", default="data", help="folder for db, cache, outputs")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("discover", help="list Kalshi weather series to verify tickers")

    bt = sub.add_parser("backtest", help="walk-forward backtest on settled markets")
    bt.add_argument("--cities", default="all")
    bt.add_argument("--days", type=int, default=180)
    bt.add_argument("--min-edge", type=float, default=StrategyConfig.min_edge)
    bt.add_argument("--hour", type=int, default=15, help="local hour, day before, to decide")
    bt.add_argument("--strategy", choices=["model", "longshot"], default="model")
    bt.add_argument("--prob", choices=["model", "blend"], default="model",
                    help="probability to trade on: forecast model, or model blended with market")

    pp = sub.add_parser("paper", help="place paper trades for tomorrow's markets")
    pp.add_argument("--cities", default="all")
    pp.add_argument("--min-edge", type=float, default=StrategyConfig.min_edge)
    pp.add_argument("--prob", choices=["model", "blend"], default="model")
    pp.add_argument("--strategy", choices=["model", "longshot", "maker", "poly", "lip", "v2"], default="model")
    pp.add_argument("--contracts", type=int, default=10)
    pp.add_argument("--variant", default="all", help="longshot variant name, or 'all'")
    pp.add_argument("--scheduled", action="store_true",
                    help="longshot: each variant trades only cities currently at its local hour")
    pp.add_argument("--at-local-hour", type=int, default=None,
                    help="only trade cities where it is currently this hour locally (for an hourly cron)")

    sub.add_parser("settle", help="settle finished paper trades")
    sub.add_parser("report", help="paper trading results")
    lb = sub.add_parser("lab", help="test strategies across markets; see the experiment registry")
    lb.add_argument("action", choices=["scan", "list"])
    lb.add_argument("--kind", choices=["high", "low", "all"], default="all")
    lb.add_argument("--new-only", action="store_true", help="skip the 7 series the rule was built on")
    lb.add_argument("--hour", type=int, default=17)
    lb.add_argument("--end", default="2026-10-02", help="last event date (fixed so the cache is reused)")
    lb.add_argument("--name", default=None, help="experiment name for the registry")
    ef = sub.add_parser("etf", help="ETF trend-following: update the paper portfolio or backtest")
    ef.add_argument("--backtest", action="store_true")
    co = sub.add_parser("collect", help="snapshot every open daily temperature market")
    co.add_argument("--root", default="store", help="folder holding archive/")
    lp = sub.add_parser("lip", help="paper-track unclaimed Kalshi liquidity-incentive pools")
    lp.add_argument("--root", default="store", help="folder holding lip/")
    lp.add_argument("--report", action="store_true", help="summarize instead of snapshotting")
    br = sub.add_parser("brain", help="review strategies: edge estimates, status, sizing")
    br.add_argument("--alerts", default=None, help="write newly-stopped strategies to this file")
    br.add_argument("--revive", default=None, help="put a stopped strategy back into evaluation")
    lv = sub.add_parser("live", help="real-money longshot orders (LIVE_MODE=off|demo|live)")
    lv.add_argument("--scheduled", action="store_true", help="only cities inside the 5-9pm local window")
    lv.add_argument("--check", action="store_true", help="test the API keys and print account status")
    ex = sub.add_parser("exits", help="backtest selling early / buying again on hourly prices (no orders)")
    ex.add_argument("--days", type=int, default=120)
    ex.add_argument("--out", default="lab")
    ex.add_argument("--six", action="store_true", help="only the 6 live cities")
    db = sub.add_parser("dashboard", help="write an HTML dashboard of the paper ledger")
    db.add_argument("--out", default="site/index.html")
    db.add_argument("--repo-url", default="")
    db.add_argument("--store", default=None, help="data-branch checkout, for collector health")
    a = ap.parse_args(argv)

    from .kalshi import KalshiClient
    from .weather import WeatherClient
    kalshi = KalshiClient(KALSHI_PROD, cache_dir=f"{a.data}/cache")

    if a.cmd == "live":
        from .live import LIVE_CITIES, LIVE_HOUR, LIVE_LAST_HOUR, from_env, in_window, run, status
        try:
            mode, auth, start = from_env()
        except Exception as e:   # bad or missing keys: say so plainly, never print the key
            from .live import telegram
            msg = f"live: could not load Kalshi keys ({type(e).__name__}: {str(e)[:120]})"
            print(msg)
            from .live import title
            telegram(f"{title()}: " + msg)
            raise SystemExit(1)
        if a.check:
            if auth is None:
                print("LIVE_MODE is off: nothing to check")
                return
            s = status(mode, auth, start)
            print(f"{mode}: API keys OK, {s['open_positions']} open position(s)")
            from .live import telegram, title
            telegram(f"{title(mode)} check OK: cash ${s['cash']:.2f}, weather open ${s['open_cost']:.2f}, "
                     f"weather equity ${s['equity']:.2f}" + (f", P&L ${s['pnl']:+.2f}" if s["pnl"] is not None else ""))
            return
        market = KalshiClient(auth.base_url if auth else KALSHI_PROD)
        cities = [CITIES[k] for k in LIVE_CITIES]
        if not a.scheduled and mode == "live":
            print("live: real-money orders only run inside the 5-9pm window; use --scheduled")
            return
        if a.scheduled:
            if auth is not None:      # late sell / buy again on open positions, any hour
                from .live import manage
                m = manage(mode, market, auth, start_equity=start)
                print(f"live ({mode}) manage: {len(m['sold'])} sold, {len(m['added'])} bought again, "
                      f"{len(m['skipped'])} skipped")
            cities = in_window(cities)
            if not cities:
                print(f"live: no live city is between {LIVE_HOUR}:00 and {LIVE_LAST_HOUR}:59 local right now")
                return
        r = run(mode, market, auth, cities=cities, start_equity=start)
        print(f"live ({mode}): {r['planned']} planned, {len(r['placed'])} placed, "
              f"{len(r['skipped'])} skipped" + (" - STOPPED" if r["stopped"] else ""))
        return

    if a.cmd == "discover":
        for s in KalshiClient(KALSHI_PROD).series_list("Climate and Weather"):
            if "high" in (s.get("title") or "").lower() or "HIGH" in s.get("ticker", ""):
                print(f"{s.get('ticker'):<16} {s.get('title')}")
        return

    if a.cmd == "backtest" and a.strategy == "longshot":
        _backtest_longshot(kalshi, _cities(a.cities), a.days, a.hour, a.data)
        return

    if a.cmd == "backtest":
        from .backtest import run_backtest
        cfg = StrategyConfig(min_edge=a.min_edge, prob_source=a.prob)
        end = date.today() - timedelta(days=2)
        out = run_backtest(kalshi, WeatherClient(), _cities(a.cities), end - timedelta(days=a.days),
                           end, cfg, out_dir=a.data, decision_hour=a.hour)
        print()
        _table(out["per_city"])
        print("\nTOTAL", json.dumps(out["total"]))
        t = out["total"]
        if t["blend_brier"] is not None:
            print(f"Blend (model + market) Brier {t['blend_brier']} vs market {t['blend_mkt_brier']} "
                  f"on the same brackets; bracket-sum arbitrage in {t['arb_events']}/{t['arb_checked']} events.")
        print(f"\nSaved {a.data}/backtest_trades.csv and {a.data}/model_params.json")
        t = out["total"]
        if t["model_brier"] is not None and t["market_brier"] is not None:
            verdict = "BEATS" if t["model_brier"] < t["market_brier"] else "does NOT beat"
            print(f"Model {verdict} the market on accuracy (lower Brier is better).")
        return

    if a.cmd == "lab":
        _lab(kalshi, a)
        return

    if a.cmd == "collect":
        from .collector import snapshot, write
        rows = snapshot(KalshiClient(KALSHI_PROD))
        print(f"{len(rows)} markets -> {write(rows, a.root)}")
        return

    if a.cmd == "lip":
        from . import lip
        if a.report:
            print(json.dumps(lip.report(a.root), indent=1))
            return
        snap = lip.snapshot(KalshiClient(KALSHI_PROD))
        est = sum(r["est_hour"] for r in snap["thin"]) * 24
        print(f"{snap['programs']} programs, {len(snap['thin'])} thin, est ${est:,.0f}/day "
              f"-> {lip.write(snap, a.root)}")
        return

    if a.cmd == "dashboard":
        from .dashboard import build
        n = build(f"{a.data}/paper.db", a.out, a.repo_url, a.store)
        print(f"Wrote {a.out} ({n} trades)")
        return

    from .ledger import Ledger
    ledger = Ledger(f"{a.data}/paper.db")
    cities = _cities(a.cities) if a.cmd == "paper" else []
    if a.cmd == "paper" and a.at_local_hour is not None:
        cities = [c for c in cities if _local_hour(c) == a.at_local_hour]
        if not cities:
            print(f"no city is at local hour {a.at_local_hour} right now")
            return
    if a.cmd == "paper" and a.strategy == "maker":
        from .brain import Brain
        from .longshot import due_cities
        from .markets import MARKETS, ORIGINAL
        from .mm import MAKER_HOUR, MAKER_STRATEGY, check_fills, run_maker_paper
        print("fills:", check_fills(kalshi, ledger))
        from .longshot import VARIANTS
        size = 10 if Brain(ledger).contracts(MAKER_STRATEGY, 0.97) else 0   # flat size; 0 = stopped
        ms = [MARKETS[k] for k in ORIGINAL]
        todo = due_cities(ms, MAKER_HOUR) if a.scheduled else ms
        if size and todo:
            print(f"{len(run_maker_paper(kalshi, ledger, todo, size))} resting order(s) posted")
        elif not size:
            print(f"{MAKER_STRATEGY}: stopped by the brain")
        return

    if a.cmd == "exits":
        from .exits import main as exits_main
        from .exits import LIVE_SIX
        print(exits_main(a.days, a.out, cache_dir=f"{a.data}/cache", keys=LIVE_SIX if a.six else None))
        return

    if a.cmd == "paper" and a.strategy == "v2":
        from .brain import Brain
        from .mm import check_fills
        from .v2 import ACTIVE, STRATEGIES, run_v2
        print("fills:", check_fills(kalshi, ledger))      # resolve any maker orders still resting
        brain = Brain(ledger)
        sizes = {n: (10 if n in ACTIVE and brain.contracts(n, 0.97) else 0) for n in STRATEGIES}
        for n in ACTIVE:
            if not sizes[n]:
                print(f"{n}: stopped by the brain")
        print("v2 paper:", run_v2(kalshi, ledger, WeatherClient(), sizes))
        return

    if a.cmd == "paper" and a.strategy == "lip":
        from .lip import paper_summary, run_lip_paper
        r = run_lip_paper(kalshi, ledger)
        print(f"LIP paper: +${r['accrued']:.2f} rewards accrued, {r['fills']} fill(s), "
              f"{r['closed']} closed, {r['placed']} placed")
        for row in paper_summary(ledger.db):
            print(f"  {row['strategy']}: {row['resting']} resting, capital ${row['capital']:,.0f}, "
                  f"rewards ${row['rewards']:,.2f} (24h ${row['rewards_24h']:,.2f}), "
                  f"{row['fills']} fills, fill P&L ${row['fill_pnl']:+,.2f}")
        return

    if a.cmd == "paper" and a.strategy == "poly":
        from .brain import Brain
        from .polymarket import POLY_STRATEGY, clients, run_poly_paper
        size = 10 if Brain(ledger).contracts(POLY_STRATEGY, 0.97) else 0
        if not size:
            print(f"{POLY_STRATEGY}: stopped by the brain")
            return
        g, c = clients(cache_dir=None)
        print(f"{run_poly_paper(g, c, ledger, size)} Polymarket paper trade(s) placed.")
        return

    if a.cmd == "paper" and a.strategy == "longshot":
        from dataclasses import replace as _replace
        from .brain import Brain
        from .longshot import VARIANTS, due_cities, run_longshot_paper
        brain = Brain(ledger)
        names = list(VARIANTS) if a.variant == "all" else [a.variant]
        if any(n not in VARIANTS for n in names):
            raise SystemExit(f"unknown variant; choose from {list(VARIANTS)} or all")
        placed = []
        for n in names:
            size = 10 if brain.contracts(n, 0.97) else 0   # flat 10 (Kelly sizing magnified losses); 0 = stopped
            if size == 0:
                print(f"{n}: stopped by the brain ({brain.status(n)}); skipping")
                continue
            cfg = _replace(VARIANTS[n], contracts=size if a.contracts == 10 else a.contracts)
            todo = due_cities(cities, cfg.hour) if a.scheduled else cities
            if todo:
                placed += run_longshot_paper(kalshi, ledger, todo, cfg)
            else:
                print(f"{n}: no city is at {cfg.hour}:00 local right now")
        if a.variant == "all":
            from .longshot import FORWARD
            from .markets import MARKETS, ORIGINAL
            newer = [m for k, m in MARKETS.items() if k not in ORIGINAL]
            for n, cfg in FORWARD.items():
                size = 10 if brain.contracts(n, 0.97) else 0
                pool = [m for m in newer if not cfg.highs_only or m.key.startswith("high_")]
                todo = due_cities(pool, cfg.hour) if a.scheduled else pool
                if size and todo:
                    placed += run_longshot_paper(kalshi, ledger, todo, _replace(cfg, contracts=size))
                elif not size:
                    print(f"{n}: stopped by the brain")
        print(f"\n{len(placed)} longshot paper trade(s) placed.")
    elif a.cmd == "paper":
        from .paper import load_blend_weights, load_params, run_paper
        cfg = StrategyConfig(min_edge=a.min_edge, prob_source=a.prob)
        placed = run_paper(kalshi, WeatherClient(), ledger, cities, cfg,
                           load_params(f"{a.data}/model_params.json"),
                           blend_w=load_blend_weights(f"{a.data}/model_params.json"))
        print(f"\n{len(placed)} paper trade(s) placed.")
    elif a.cmd == "settle":
        from .paper import settle_open
        print(f"{settle_open(kalshi, ledger)} trade(s) settled.")
        try:
            from .polymarket import clients, settle_poly
            print(f"{settle_poly(clients(cache_dir=None)[0], ledger)} Polymarket trade(s) settled.")
        except Exception as e:      # a Polymarket outage must not stop the Kalshi run
            print("Polymarket settle failed:", repr(e)[:200])
    elif a.cmd == "etf":
        from .etf import backtest, fetch_all, stats, update_paper
        closes = fetch_all()
        if a.backtest:
            path = backtest(closes, "2008-01")
            print("trend   ", stats([p["ret"] for p in path]))
            print("buyhold ", stats([p["ret_buyhold"] for p in path]))
        else:
            for row in update_paper(ledger.db, closes):
                print(f"ETF paper {row['month']}: NAV ${row['nav']:,.2f}")
    elif a.cmd == "brain":
        from .brain import Brain
        from .longshot import VARIANTS
        brain = Brain(ledger)
        if a.revive:
            brain.revive(a.revive)
            print(f"{a.revive} revived")
        rows, alerts = [], []
        for n in sorted(set(VARIANTS) | set(ledger.strategies())):
            status, est, alert = brain.review(n)
            if alert:
                alerts.append(alert)
            rows.append({"strategy": n, "status": status, "settled": est.trades,
                         "c/contract": round(100 * est.mean, 3) if est.trades else None,
                         "post_c": round(100 * est.post_mean, 3), "post_sd_c": round(100 * est.post_sd, 3),
                         "P(edge>0)": round(est.p_positive, 3), "drawdown": round(est.drawdown, 2),
                         "size@97c": brain.contracts(n, 0.97)})
        _table(rows)
        if a.alerts:
            with open(a.alerts, "w") as f:
                f.write("\n".join(alerts))
        for x in alerts:
            print("ALERT:", x)
    elif a.cmd == "report":
        for strat in ledger.strategies() or ["model"]:
            s = ledger.summary(strat)
            print(f"== {strat} ==")
            for k, v in s.items():
                print(f"{k:>18}: {round(v, 4) if isinstance(v, float) else v}")
            if s["settled"] and s["settled"] < 100:
                print(f"Only {s['settled']} settled trades - need 100+ before trusting the result.")
            if strat.startswith("longshot") and s["settled"]:
                print(f"{'edge vs market':>18}: {round(s['pnl'] - s['expected_pnl'], 2)} "
                      "(realized P&L minus the market-implied baseline)")
