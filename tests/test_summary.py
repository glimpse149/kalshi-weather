"""Daily summary: live per-trade results and the message layout."""
from datetime import datetime, timezone

from kalshi_weather import live, summary

NOW = datetime(2026, 11, 6, 13, 0, tzinfo=timezone.utc)


def test_trade_results_wins_losses_and_24h_window():
    fills = [
        {"ticker": "A", "action": "buy", "side": "no", "count": 10, "no_price": 98, "created_time": "2026-11-04T22:01:00Z"},
        {"ticker": "B", "action": "buy", "side": "no", "count": 10, "no_price": 97, "created_time": "2026-11-05T22:01:00Z"},
        {"ticker": "C", "action": "buy", "side": "no", "count": 10, "no_price": 99, "created_time": "2026-11-05T22:02:00Z"},
    ]
    settlements = [
        {"ticker": "A", "market_result": "no", "revenue": 1000, "settled_time": "2026-11-05T12:00:00Z"},   # old win
        {"ticker": "B", "market_result": "yes", "revenue": 0, "settled_time": "2026-11-06T12:00:00Z"},    # recent loss
        {"ticker": "X", "market_result": "no", "revenue": 500, "settled_time": "2026-11-06T12:00:00Z"},   # not ours
    ]
    r = live.trade_results(fills, settlements, now=NOW)
    # A: 10 - 9.80 - fee 0.02 = +0.18 ; B: 0 - 9.70 - fee 0.03 = -9.73
    assert r["all"] == {"settled": 2, "losses": 1, "pnl": -9.55}
    assert r["day"] == {"settled": 1, "losses": 1, "pnl": -9.73, "new": 2}


def test_message_order_live_on_top_paper_below(tmp_path):
    s = {"mode": "live", "equity": 150.18, "pnl": 0.18, "open_positions": 2, "stopped": False,
         "results": {"day": {"new": 3, "settled": 1, "losses": 0, "pnl": 0.18},
                     "all": {"settled": 1, "losses": 0, "pnl": 0.18}}}
    text = "\n".join(summary.live_lines(s, 150.0) + [""] + summary.paper_lines(str(tmp_path / "none.db"), NOW))
    assert text.startswith("🌤️ Weather\n") and "LIVE" not in text
    assert text.index("🌤️ Weather") < text.index("PAPER (fake money)")
    assert "Last 24h: 3 new trades, 1 settled, 0 losses, P&L $+0.18" in text
    assert "Progress" not in text.split("PAPER")[0]
    assert "Weather equity: $150.18 (start $150.00, +0.18)" in text


def test_live_off_and_errors():
    assert summary.live_lines(None, None) == ["🌤️ Weather", "Off (dry run, no orders)"]
    assert summary.live_lines(None, None, "LiveError")[1] == "Unavailable: LiveError"


def test_manual_bets_are_not_counted_as_bot_trades():
    fills = [
        {"ticker": "KXHIGHNY-26NOV05-B74.5", "book_side": "ask", "count_fp": "10", "no_price_dollars": "0.98",
         "fee_cost": "0.02", "created_time": "2026-11-05T01:00:00Z"},
        {"ticker": "KXNFLGAME-26OCT05-BAL", "side": "no", "count": 20, "no_price": 13,
         "created_time": "2026-10-05T17:00:00Z"},                              # manual bet, lost
    ]
    st = [{"ticker": "KXHIGHNY-26NOV05-B74.5", "market_result": "no", "revenue": 1000, "settled_time": "2026-11-06T12:00:00Z"},
          {"ticker": "KXNFLGAME-26OCT05-BAL", "market_result": "yes", "revenue": 0, "settled_time": "2026-10-06T03:00:00Z"}]
    r = live.trade_results(fills, st, now=NOW, only=live.bot_series())
    assert r["all"] == {"settled": 1, "losses": 0, "pnl": 0.18}


def test_paper_goes_to_updates_bot_when_set(monkeypatch, tmp_path):
    from kalshi_weather import summary
    posts = []
    monkeypatch.setattr(summary, "_post", lambda tok, chat, text: posts.append((tok, text.split("\n")[0])))
    monkeypatch.setattr(summary, "build_parts", lambda **kw: ("Kalshi weather - LIVE", "Kalshi weather PAPER"))
    monkeypatch.setattr(summary, "build", lambda **kw: "combined")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "WX"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.delenv("UPDATES_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("UPDATES_TELEGRAM_CHAT_ID", raising=False)
    summary.main()
    assert posts == [("WX", "combined")]                      # no updates bot: one message as before
    posts.clear()
    monkeypatch.setenv("UPDATES_TELEGRAM_BOT_TOKEN", "UPD"); monkeypatch.setenv("UPDATES_TELEGRAM_CHAT_ID", "2")
    summary.main()
    assert posts == [("WX", "Kalshi weather - LIVE"), ("UPD", "Kalshi weather PAPER")]


def test_post_retries_connection_reset(monkeypatch):
    import requests
    from kalshi_weather import summary
    calls = []

    class Ok:
        status_code = 200
        def raise_for_status(self): pass

    def flaky(url, data, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise requests.ConnectionError("Connection reset by peer")
        return Ok()
    monkeypatch.setattr(requests, "post", flaky)
    monkeypatch.setattr("time.sleep", lambda s: None)
    summary._post("T", "1", "hi")
    assert len(calls) == 3


def test_crypto_share_comes_out_of_weather_equity(monkeypatch):
    from kalshi_weather import live

    class A:
        def balance(self): return 1380.87
        def settlements(self): return []
    pos = [{"ticker": "KXHIGHNY-26DEC07-B60.5", "position": -30, "market_exposure_dollars": "219.13"}]
    monkeypatch.delenv("CRYPTO_START_EQUITY", raising=False)
    assert live.accounts(A(), pos)[2] == 1600.00
    monkeypatch.setenv("CRYPTO_START_EQUITY", "450")
    assert live.accounts(A(), pos)[2] == 1150.00
