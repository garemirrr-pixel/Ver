"""Собирает из API всё нужное для оценки позиции и вызывает scoring.score().
Используется и живым трекером, и бэктестом (во втором случае — «как будто сейчас момент t»)."""
import time

import pm_api
from scoring import Position, WalletProfile, history_from_closed, score, skill_from_closed

HOUR = 3600


class Cache:
    """Простой кэш в памяти, чтобы не дёргать API по одному кошельку много раз."""

    def __init__(self, ttl=3600):
        self.ttl, self.data = ttl, {}

    def get(self, key, fn):
        hit = self.data.get(key)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        val = fn()
        self.data[key] = (time.time(), val)
        return val


cache = Cache()


def daily_volume(market, live=True):
    """Живой режим — объём за 24 ч из Gamma. Бэктест — средний дневной объём рынка."""
    if live and market.get("volume24hr"):
        return market["volume24hr"]
    start = _iso_to_ts(market.get("start_date"))
    end = _iso_to_ts(market.get("closed_time")) or time.time()
    days = max(1.0, (end - start) / 86400) if start else 30.0
    return market.get("volume", 0) / days


def _iso_to_ts(s):
    if not s:
        return None
    from datetime import datetime
    s = s.replace(" ", "T").replace("Z", "+00:00")
    if "+" in s[10:] and len(s.split("+")[-1]) == 2:   # "+00" -> "+00:00"
        s += ":00"
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return None


def build(cfg, market, wallet, token_id, t, live=True):
    """Позиция кошелька в токене на момент t + профиль кошелька на момент t."""
    window = cfg["position_window_hours"] * HOUR
    cid = market["condition_id"]
    recent = pm_api.user_trades_before(wallet, t)          # до 500 последних сделок до t

    buys = [r for r in recent if r["token_id"] == token_id and r["side"] == "BUY"
            and t - window <= r["timestamp"] <= t]
    if not buys:
        return None, None
    sold = any(r["token_id"] == token_id and r["side"] == "SELL"
               and t - window <= r["timestamp"] <= t for r in recent)
    opposite = sum(r.get("usdc_size") or 0 for r in recent
                   if r["condition_id"] == cid and r["token_id"] != token_id and r["side"] == "BUY")
    pos = Position(
        wallet=wallet, condition_id=cid, token_id=token_id, t=t,
        usd=sum(r.get("usdc_size") or 0 for r in buys),
        shares=sum(r.get("size") or 0 for r in buys),
        n_buys=len(buys), sold_in_window=sold, opposite_usd=opposite,
        first_buy_t=min(r["timestamp"] for r in buys),
    )

    buy_total = sum(r.get("usdc_size") or 0 for r in recent if r["side"] == "BUY")
    sell_total = sum(r.get("usdc_size") or 0 for r in recent if r["side"] == "SELL")
    buy_here = sum(r.get("usdc_size") or 0 for r in recent if r["side"] == "BUY" and r["condition_id"] == cid)

    stats = cache.get(("stats", wallet), lambda: pm_api.user_stats(wallet))
    join_ts = stats.get("join_date")
    if live:
        n_markets = stats.get("trades") or 0                 # в user-stats это число разных рынков
    else:
        # в бэктесте не подглядываем в будущее: считаем рынки только до момента t
        n_markets = len({r["condition_id"] for r in recent})
    if len(recent) < 500 and recent:                         # видим всю историю — первая сделка известна
        first = min(r["timestamp"] for r in recent)
        join_ts = min(join_ts or first, first)

    closed = cache.get(("closed", wallet), lambda: pm_api.closed_positions(wallet))
    hist_n, hist_wins = history_from_closed(closed, t, cid)
    skill_n, skill_z = skill_from_closed(closed, t, cid)

    prof = WalletProfile(
        join_ts=join_ts, n_markets=n_markets, buy_usd_total=buy_total, buy_usd_here=buy_here,
        sell_share=sell_total / (buy_total + sell_total) if buy_total + sell_total else 0.0,
        hist_n=hist_n, hist_wins=hist_wins, skill_n=skill_n, skill_z=skill_z,
    )
    return pos, prof


def count_new_wallets(wallets, t, max_check=10):
    """Сколько из других покупателей того же исхода — новые кошельки (< 14 дней)."""
    n = 0
    for w in list(wallets)[:max_check]:
        stats = cache.get(("stats", w), lambda w=w: pm_api.user_stats(w))
        j = stats.get("join_date")
        if j and t - j < 14 * 86400:
            n += 1
    return n


def price_move_before(token_id, first_buy_t):
    """На сколько выросла цена за час ДО первой покупки (None — нет данных)."""
    pts = pm_api.price_history(token_id, first_buy_t - 2 * HOUR, first_buy_t)
    if not pts:
        return None

    def price_at(ts):
        before = [p for p in pts if p["timestamp"] <= ts]
        return before[-1]["price"] if before else None

    a, b = price_at(first_buy_t - HOUR), price_at(first_buy_t - 1)
    return None if a is None or b is None else b - a


def analyze(cfg, market, wallet, token_id, t, other_buyers=(), live=True, watch_hits=0):
    """Главная функция: возвращает (Position, WalletProfile, Result) или None."""
    pos, prof = build(cfg, market, wallet, token_id, t, live=live)
    min_usd = cfg["watchlist"]["min_usd"] if watch_hits else cfg["min_trade_usd"]
    if pos is None or pos.usd < min_usd:
        return None
    vol = daily_volume(market, live=live)
    n_cluster = count_new_wallets([w for w in other_buyers if w != wallet], t)
    res = score(cfg, pos, prof, vol, n_cluster, watch_hits=watch_hits)
    # проверка «не реакция ли это на уже идущий рост» — только для кандидатов (экономим запросы)
    if res.score >= 0.8 * cfg["alert_threshold"]:
        move = price_move_before(token_id, pos.first_buy_t)
        res = score(cfg, pos, prof, vol, n_cluster, price_move_1h=move, watch_hits=watch_hits)
        res.signals["price_move_1h"] = move
    return pos, prof, res
