"""Тесты скоринга без интернета:  python -m pytest tests  (или python tests/test_scoring.py)"""
import os
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from scoring import Position, WalletProfile, history_from_closed, score  # noqa: E402

CFG = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "config.yaml"), encoding="utf-8"))
T = 1_800_000_000
DAY = 86400


def pos(**kw):
    base = dict(wallet="0xabc", condition_id="0xc", token_id="1", t=T, usd=3000, shares=20000,
                n_buys=3, sold_in_window=False, opposite_usd=0, first_buy_t=T - 3600)
    base.update(kw)
    return Position(**base)


def prof(**kw):
    base = dict(join_ts=T - 2 * DAY, n_markets=1, buy_usd_total=3000, buy_usd_here=3000,
                sell_share=0.0, hist_n=2, hist_wins=2)
    base.update(kw)
    return WalletProfile(**base)


def test_insider_like_scores_high():
    r = score(CFG, pos(), prof(), daily_volume=10000, n_cluster=2)
    assert r.score >= CFG["urgent_threshold"], r


def test_old_diversified_wallet_scores_low():
    p = prof(join_ts=T - 400 * DAY, n_markets=80, buy_usd_total=100000, hist_n=0, hist_wins=0)
    r = score(CFG, pos(usd=600, shares=1000, n_buys=1), p, daily_volume=50000)
    assert r.score < CFG["alert_threshold"], r


def test_hedge_and_reaction_penalties():
    base = score(CFG, pos(), prof(), 10000).score
    hedged = score(CFG, pos(opposite_usd=2000), prof(), 10000)
    reacted = score(CFG, pos(), prof(), 10000, price_move_1h=0.2)
    assert hedged.score < base and hedged.flags
    assert reacted.score < base and reacted.flags


def test_market_maker_penalty():
    r = score(CFG, pos(), prof(n_markets=1000, sell_share=0.5), 10000)
    assert r.multiplier <= 0.2


def test_history_ignores_future_and_same_market():
    closed = [
        {"condition_id": "0xa", "avg_price": 0.2, "total_size": 1000, "realized_pnl": 500, "last_event_at": T - DAY},
        {"condition_id": "0xb", "avg_price": 0.1, "total_size": 1000, "realized_pnl": -100, "last_event_at": T - DAY},
        {"condition_id": "0xd", "avg_price": 0.2, "total_size": 1000, "realized_pnl": 500, "last_event_at": T + DAY},  # будущее
        {"condition_id": "0xc", "avg_price": 0.2, "total_size": 1000, "realized_pnl": 500, "last_event_at": T - DAY},  # этот рынок
        {"condition_id": "0xe", "avg_price": 0.8, "total_size": 1000, "realized_pnl": 50, "last_event_at": T - DAY},   # не дешёвый
    ]
    assert history_from_closed(closed, T, "0xc") == (2, 1)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
