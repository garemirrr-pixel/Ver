"""Собирает страницу для телефона: report.html (все данные внутри, интернет для просмотра не нужен).

    python report.py                                  # сигналы за 7 дней + бэктест из backtest_results.csv
    python report.py --days 3 --max 100
    python report.py --backtest-csv путь/к/backtest_results.csv

Вкладка «Сейчас» — крупные покупки последних дней на открытых рынках, с оценкой и текущей ценой.
Вкладка «Раньше» — как скоринг сработал бы на закрытых рынках (результаты backtest.py).
"""
import argparse
import csv
import json
import os
import time

import analyzer
import db
import pm_api
import tracker
import watchlist
from tracker import HERE, load_config


def scan_now(cfg, days, max_n, min_score):
    cfg = {**cfg, "first_run_lookback_hours": days * 24, "max_analyses_per_cycle": max_n}
    now = int(time.time())
    markets = pm_api.find_markets(cfg, closed=False)
    by_cid = {m["condition_id"]: m for m in markets}
    con = db.connect(":memory:")
    db.save_markets(con, markets, now)
    wl = watchlist.load(cfg)
    touched = tracker.poll_trades(cfg, con, now)
    todo = sorted(touched.items(), key=lambda kv: -kv[1][2])[:max_n]
    watched = tracker.poll_watchlist(cfg, con, now, wl)
    todo += [kv for kv in watched.items() if kv[0] not in dict(todo)]
    print(f"рынков: {len(markets)}, крупных покупок за {days} дн.: {len(touched)}, "
          f"от watchlist ({len(wl)} кошельков): {len(watched)}, оцениваем: {len(todo)}")

    items = []
    for i, ((wallet, token), (market, t, _)) in enumerate(todo, 1):
        others = db.other_buyers(con, token, t, 24 * 3600, cfg["min_trade_usd"])
        try:
            out = analyzer.analyze(cfg, market, wallet, token, t, others, live=True,
                                   watch_hits=wl.get(wallet.lower(), 0))
        except pm_api.ApiError as e:
            print(f"  [ошибка] {wallet}: {e}")
            continue
        if not out:
            continue
        pos, prof, res = out
        m = by_cid.get(market["condition_id"], market)
        idx = m["token_ids"].index(token)
        prices = m.get("outcome_prices") or []
        items.append({
            "question": m["question"], "event_slug": m["event_slug"],
            "outcome": m["outcomes"][idx] if idx < len(m["outcomes"]) else "?",
            "end_date": m.get("end_date"), "score": res.score,
            "usd": round(pos.usd), "vwap": round(pos.vwap, 4), "n_buys": pos.n_buys,
            "now_price": prices[idx] if idx < len(prices) else None,
            "t": pos.t, "wallet": wallet, "reasons": res.reasons, "flags": res.flags,
            "watch": wl.get(wallet.lower(), 0),
        })
        if i % 20 == 0:
            print(f"  оценено {i}/{len(todo)}")
    items = [x for x in items if x["score"] >= min_score]
    items.sort(key=lambda x: -x["score"])
    return items, len(markets), len(todo), len(wl)


def load_backtest(path):
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    keep = ("market", "outcome", "won", "score", "usd", "vwap", "hours_before_news", "entry_time_utc", "flags", "wallet")
    out = []
    for r in rows:
        x = {k: r.get(k) for k in keep}
        for k in ("won", "score", "usd"):
            x[k] = int(float(x[k] or 0))
        for k in ("vwap", "hours_before_news"):
            x[k] = float(x[k] or 0)
        out.append(x)
    out.sort(key=lambda x: -x["score"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--max", type=int, default=150, help="сколько самых крупных позиций оценить")
    ap.add_argument("--min-score", type=int, default=15, help="ниже — не показывать")
    ap.add_argument("--backtest-csv", default=os.path.join(HERE, "backtest_results.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "report.html"))
    ap.add_argument("--note", default="", help="вывод по бэктесту — показывается во вкладке «Раньше»")
    args = ap.parse_args()
    cfg = load_config(args.config)

    now_items, n_markets, n_scored, n_watch = scan_now(cfg, args.days, args.max, args.min_score)
    data = {
        "generated": int(time.time()), "days": args.days, "markets": n_markets, "scored": n_scored,
        "threshold": cfg["alert_threshold"], "urgent": cfg["urgent_threshold"],
        "now": now_items, "past": load_backtest(args.backtest_csv), "watchlist": n_watch, "note": args.note,
    }
    with open(os.path.join(HERE, "report_template.html"), encoding="utf-8") as f:
        page = f.read()
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(page.replace("__DATA__", blob))
    print(f"готово: {args.out} (сейчас: {len(now_items)}, раньше: {len(data['past'])})")


if __name__ == "__main__":
    main()
