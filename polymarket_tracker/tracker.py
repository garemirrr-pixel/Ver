"""Живой трекер: каждые N секунд забирает новые крупные сделки на AI-рынках,
оценивает кошельки и шлёт алерты.

    python tracker.py              # бесконечный цикл
    python tracker.py --once       # один проход (удобно для cron)
    python tracker.py --test-alert # проверить, что Telegram работает
"""
import argparse
import os
import time

import yaml

import alerts
import analyzer
import db
import pm_api
import watchlist

HERE = os.path.dirname(os.path.abspath(__file__))


def load_config(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def refresh_markets(cfg, con, now):
    last = float(db.get_meta(con, "markets_refreshed") or 0)
    if now - last < cfg["markets_refresh_minutes"] * 60:
        return
    markets = pm_api.find_markets(cfg, closed=False)
    db.save_markets(con, markets, now)
    db.set_meta(con, "markets_refreshed", now)
    print(f"[рынки] отслеживаем {len(markets)} открытых рынков")


def poll_trades(cfg, con, now):
    """Новые сделки по всем рынкам, пачками по 20 рынков на запрос.
    Возвращает {(wallet, token_id): (market, время последней покупки, $ покупок)}."""
    touched = {}
    max_age = 3 * cfg["markets_refresh_minutes"] * 60
    markets = db.open_markets(con, max_age, now)
    default_since = now - cfg["first_run_lookback_hours"] * 3600
    for i in range(0, len(markets), pm_api.MAX_CONDITIONS):
        batch = {m["condition_id"]: m for m in markets[i:i + pm_api.MAX_CONDITIONS]}
        since = {cid: db.get_last_ts(con, cid) or default_since for cid in batch}
        newest = dict(since)
        try:
            for t in pm_api.market_trades(list(batch), cfg["min_trade_usd"], since_ts=min(since.values())):
                cid = t["condition_id"]
                if cid not in batch or t["timestamp"] <= since[cid]:
                    continue
                newest[cid] = max(newest[cid], t["timestamp"])
                if not db.save_trade(con, t) or t["side"] != "BUY":
                    continue
                if t["price"] > cfg["max_entry_price"]:   # покупка почти по 1 — не наш случай
                    continue
                key = (t["proxy_wallet"], t["token_id"])
                _, ts, usd = touched.get(key, (None, 0, 0))
                touched[key] = (batch[cid], max(ts, t["timestamp"]), usd + t["size"] * t["price"])
        except pm_api.ApiError as e:
            print(f"[ошибка] пачка рынков: {e}")
            continue
        for cid, ts in newest.items():
            db.set_last_ts(con, cid, ts)
        con.commit()
    return touched


def should_alert(cfg, con, pos, res):
    if res.score < cfg["alert_threshold"]:
        return False
    last = db.last_alert(con, pos.wallet, pos.token_id)
    if not last:
        return True
    in_cooldown = pos.t - last["ts"] < cfg["alert_cooldown_hours"] * 3600
    grew = pos.usd >= last["usd"] * (1 + cfg["realert_growth"])
    return grew or not in_cooldown


def poll_watchlist(cfg, con, now, wl):
    """Покупки кошельков из watchlist на отслеживаемых рынках (любого размера от watchlist.min_usd)."""
    found = {}
    if not wl:
        return found
    by_cid = {m["condition_id"]: m for m in db.open_markets(con, 3 * cfg["markets_refresh_minutes"] * 60, now)}
    for w in wl:
        since = int(db.get_meta(con, "watch:" + w) or now - cfg["first_run_lookback_hours"] * 3600)
        try:
            buys = pm_api.user_buys_since(w, since)
        except pm_api.ApiError as e:
            print(f"[ошибка] watchlist {w}: {e}")
            continue
        newest = since
        for b in buys:
            newest = max(newest, b["timestamp"])
            m = by_cid.get(b["condition_id"])
            if not m or b["price"] > cfg["max_entry_price"]:
                continue
            key = (w, b["token_id"])
            _, ts, usd = found.get(key, (None, 0, 0))
            found[key] = (m, max(ts, b["timestamp"]), usd + (b.get("usdc_size") or 0))
        db.set_meta(con, "watch:" + w, newest)
    return found


def run_once(cfg, con):
    now = int(time.time())
    refresh_markets(cfg, con, now)
    wl = watchlist.load(cfg)
    touched = poll_trades(cfg, con, now)
    # самые крупные — первыми; лимит, чтобы проход не затягивался
    todo = sorted(touched.items(), key=lambda kv: -kv[1][2])[:cfg["max_analyses_per_cycle"]]
    watched = poll_watchlist(cfg, con, now, wl)
    todo += [kv for kv in watched.items() if kv[0] not in dict(todo)]   # watchlist — вне лимита
    if touched or watched:
        print(f"[сделки] крупных покупок: {len(touched)}, от watchlist: {len(watched)}, оцениваем: {len(todo)}")
    for (wallet, token), (market, t, _) in todo:
        others = db.other_buyers(con, token, t, 24 * 3600, cfg["min_trade_usd"])
        try:
            out = analyzer.analyze(cfg, market, wallet, token, t, others, live=True,
                                   watch_hits=wl.get(wallet.lower(), 0))
        except pm_api.ApiError as e:
            print(f"[ошибка] кошелёк {wallet}: {e}")
            continue
        if not out:
            continue
        pos, prof, res = out
        print(f"  {res.score:3d}  {wallet}  ${pos.usd:,.0f} @ {pos.vwap:.3f}  {market['question'][:60]}")
        if should_alert(cfg, con, pos, res):
            text = alerts.format_alert(cfg, market, pos, prof, res)
            alerts.send(text)
            db.save_alert(con, wallet, token, pos.t, res.score, pos.usd, text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--test-alert", action="store_true")
    args = ap.parse_args()
    cfg = load_config(args.config)

    if args.test_alert:
        alerts.send("✅ Трекер Polymarket: тестовое сообщение")
        return

    con = db.connect(os.path.join(HERE, cfg["db_path"]))
    while True:
        try:
            run_once(cfg, con)
        except pm_api.ApiError as e:
            print(f"[ошибка] {e}")
        if args.once:
            break
        time.sleep(cfg["poll_seconds"])


if __name__ == "__main__":
    main()
