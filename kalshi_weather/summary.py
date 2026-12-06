"""Daily Telegram summary: live (real money) on top, paper (fake money) below.

Each section has three lines: last 24 hours, all time, progress.
Run: python -m kalshi_weather.summary   (needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone

LIVE_TRIAL_TRADES = 100      # first review point for the real-money trial
PAPER_TARGET = 600           # v2 base: about a month of trades (~20 brackets a day)


def live_lines(s: dict | None, start: float | None, error: str | None = None) -> list[str]:
    head = "LIVE (real money)"
    if error:
        return [head, f"Unavailable: {error}"]
    if s is None:
        return [head, "Off (dry run, no orders)"]
    if s["mode"] == "demo":
        head = "DEMO (fake exchange)"
    r = s.get("results")
    out = [head]
    if s.get("stopped"):
        out.append("STOPPED: loss limit reached, no new orders")
    if r is None:
        out.append("Trade results unavailable right now")
    else:
        d, a = r["day"], r["all"]
        out.append(f"Last 24h: {d['new']} new trades, {d['settled']} settled, {d['losses']} losses, "
                   f"P&L ${d['pnl']:+.2f}")
        out.append(f"All time: {a['settled']} settled ({s['open_positions']} open), {a['losses']} losses, "
                   f"P&L ${a['pnl']:+.2f}")
        out.append(f"Progress: {a['settled']} of {LIVE_TRIAL_TRADES} trial trades "
                   f"({a['settled'] / LIVE_TRIAL_TRADES:.0%})")
    acct = f"Weather equity: ${s['equity']:.2f}"
    if start is not None:
        acct += f" (start ${start:.2f}, {s['pnl']:+.2f})"
    out.append(acct)
    if s.get("other_pnl"):
        out.append(f"Crypto/other P&L since Dec 6: ${s['other_pnl']:+.2f} (not in the weather stop)")
    return out


def paper_lines(db_path: str, now=None) -> list[str]:
    out = ["PAPER (fake money)"]
    if not os.path.exists(db_path):
        return out + ["No trades recorded yet."]
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=1)).isoformat()
    db = sqlite3.connect(db_path)
    q = lambda sql, *a: db.execute(sql, a).fetchone()
    opened = q("SELECT COUNT(*) FROM trades WHERE opened_at >= ?", since)[0]
    n24, l24, p24 = q("SELECT COUNT(*), COALESCE(SUM(result != side), 0), COALESCE(SUM(pnl), 0) "
                      "FROM trades WHERE status='settled' AND settled_at >= ?", since)
    n, l, p = q("SELECT COUNT(*), COALESCE(SUM(result != side), 0), COALESCE(SUM(pnl), 0) "
                "FROM trades WHERE status='settled'")
    open_n = q("SELECT COUNT(*) FROM trades WHERE status='open'")[0]
    main = q("SELECT COUNT(*) FROM trades WHERE status='settled' AND strategy='v2_taker'")[0]
    out.append(f"Last 24h: {opened} new trades, {n24} settled, {l24} losses, P&L ${p24:+.2f}")
    out.append(f"All time: {n:,} settled ({open_n} open), {l} losses, P&L ${p:+.2f}")
    out.append(f"Progress: v2 base {main:,} of {PAPER_TARGET:,} trades ({main / PAPER_TARGET:.0%})")
    out += v2_lines(db)
    return out


V2_LABELS = {"v2_taker": "base", "v2_maker": "maker", "v2_early": "early", "v2_guard": "fcst guard"}


def v2_lines(db) -> list[str]:
    """One line per v2 test: settled trades, losses, P&L per contract, open/resting."""
    rows = []
    for name, label in V2_LABELS.items():
        n, l, p, c = db.execute("SELECT COUNT(*), COALESCE(SUM(result != side), 0), COALESCE(SUM(pnl), 0), "
                                "COALESCE(SUM(contracts), 0) FROM trades WHERE status='settled' AND strategy=?",
                                (name,)).fetchone()
        w = db.execute("SELECT COUNT(*) FROM trades WHERE status IN ('open','resting') AND strategy=?",
                       (name,)).fetchone()[0]
        if n or w:
            cents = f", {100 * p / c:+.2f}c/contract" if c else ""
            rows.append(f"  {label}: {n} settled, {l} losses, ${p:+.2f}{cents} ({w} open)")
    return ["V2 tests:"] + rows if rows else []


def build_parts(db_path: str = "ledger/paper.db", dashboard: str = "", now=None) -> tuple[str, str]:
    """(live message, paper message)."""
    from .live import from_env, status
    s = start = err = None
    try:
        mode, auth, start = from_env()
        if auth is not None:
            s = status(mode, auth, start)
    except Exception as e:
        err = type(e).__name__
    now = now or datetime.now(timezone.utc)
    live = [f"Kalshi weather - {now:%b %d}", ""] + live_lines(s, start, err)
    paper = [f"Kalshi weather PAPER - {now:%b %d}", ""] + paper_lines(db_path, now)
    if dashboard:
        live += ["", dashboard]
        paper += ["", dashboard]
    return "\n".join(live), "\n".join(paper)


def build(db_path: str = "ledger/paper.db", dashboard: str = "", now=None) -> str:
    """Everything in one message: live on top, paper below (used when there's no updates bot)."""
    live, paper = build_parts(db_path, "", now)
    lines = [live, ""] + paper.split("\n")[2:]
    if dashboard:
        lines += ["", dashboard]
    return "\n".join(lines)


def _post(token: str, chat: str, text: str, tries: int = 4) -> None:
    """Send one Telegram message, retrying network hiccups (e.g. 'connection reset')."""
    import time
    import requests
    for i in range(tries):
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=20)
            print(r.status_code)
            if r.status_code < 500 and r.status_code != 429:
                r.raise_for_status()
                return
        except requests.ConnectionError as e:
            print(f"telegram connection error (try {i + 1}/{tries}): {e}")
            if i == tries - 1:
                raise
        except requests.Timeout:
            if i == tries - 1:
                raise
        time.sleep(3 * (i + 1))
    raise RuntimeError("telegram: gave up after retries")


def main() -> None:
    """Live results -> the weather bot (TELEGRAM_*). Paper results -> the 'updates' bot
    (UPDATES_TELEGRAM_*) when those secrets exist; otherwise one combined message as before."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise SystemExit("Add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID as repository secrets.")
    utok, uchat = os.environ.get("UPDATES_TELEGRAM_BOT_TOKEN"), os.environ.get("UPDATES_TELEGRAM_CHAT_ID")
    dash = os.environ.get("DASHBOARD_URL", "")
    if utok and uchat:
        live, paper = build_parts(dashboard=dash)
        failed = []
        for tok, ch, text, name in ((token, chat, live, "live"), (utok, uchat, paper, "paper")):
            try:
                _post(tok, ch, text)
            except Exception as e:          # one bot failing must not stop the other
                failed.append(f"{name}: {e}")
        if failed:
            raise SystemExit("Telegram send failed -> " + "; ".join(failed))
    else:
        _post(token, chat, build(dashboard=dash))


if __name__ == "__main__":
    main()
