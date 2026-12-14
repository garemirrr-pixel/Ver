"""Тесты скоринга без интернета:  python -m pytest tests  (или python tests/test_scoring.py)"""
import os
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from scoring import Position, WalletProfile, history_from_closed, score, skill_from_closed  # noqa: E402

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
    assert r.score >= CFG["alert_threshold"], r
    skilled = score(CFG, pos(), prof(skill_n=40, skill_z=3.5), daily_volume=10000, n_cluster=2)
    assert skilled.score >= CFG["urgent_threshold"], skilled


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
    assert r.multiplier == CFG["traps"]["market_maker_mult"]


def test_history_counts_only_resolved_markets():
    def p(cid, avg, final, last=T - DAY):
        return {"condition_id": cid, "avg_price": avg, "total_size": 1000, "current_price": final, "last_event_at": last}
    closed = [
        p("0xa", 0.2, 1.0),             # дёшево, исход сбылся — победа
        p("0xb", 0.1, 0.0),             # дёшево, проиграл
        p("0xf", 0.2, 0.55),            # продал до разрешения — не считаем
        p("0xd", 0.2, 1.0, T + DAY),    # будущее — не считаем
        p("0xc", 0.2, 1.0),             # этот же рынок — не считаем
        p("0xe", 0.8, 1.0),             # не дешёвый вход — не считаем
    ]
    assert history_from_closed(closed, T, "0xc") == (2, 1)


def test_skill_z():
    def p(i, avg, final):
        return {"condition_id": f"0x{i}", "avg_price": avg, "total_size": 1000,
                "current_price": final, "last_event_at": T - DAY}
    lucky = [p(i, 0.2, 1.0) for i in range(6)] + [p(i + 10, 0.2, 0.0) for i in range(4)]   # 6/10 при цене 0.2
    fair = [p(i, 0.5, 1.0) for i in range(5)] + [p(i + 10, 0.5, 0.0) for i in range(5)]    # 5/10 при цене 0.5
    n, z = skill_from_closed(lucky, T, "0xc")
    assert n == 10 and z > 3
    assert abs(skill_from_closed(fair, T, "0xc")[1]) < 1e-9


def test_market_maker_needs_both_conditions():
    many_markets_no_sells = score(CFG, pos(), prof(n_markets=1000, sell_share=0.1), 10000)
    assert many_markets_no_sells.multiplier == 1.0


def test_watchlist_forces_alert():
    p = prof(join_ts=T - 400 * DAY, n_markets=80, buy_usd_total=100000, hist_n=0, hist_wins=0)
    r = score(CFG, pos(usd=200, shares=1000, n_buys=1), p, daily_volume=50000, watch_hits=2)
    assert r.score >= CFG["alert_threshold"] and "watchlist" in r.reasons[0]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
