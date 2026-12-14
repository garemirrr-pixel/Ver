"""Бэктест на закрытых рынках с известным исходом.

    python backtest.py                        # закрытые рынки из config.yaml (топ по объёму)
    python backtest.py --max-markets 5
    python backtest.py --event-slug next-claude-opus-released-byptptpt-20260923144500000

Для каждого рынка:
  1. победивший исход = тот, чья финальная цена 1;
  2. «момент новости» t_news = первый раз, когда цена победителя поднялась до ≥0.8,
     до этого побывав ниже 0.5 (если сюрприза не было — рынок пропускаем);
  3. все крупные покупки за N дней до t_news оцениваем так, как трекер оценил бы их
     в тот момент (без подглядывания в будущее, насколько позволяет API);
  4. считаем precision / recall / P&L «копирования» и пишем всё в CSV.
"""
import argparse
import csv
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import yaml

import analyzer
import pm_api
from tracker import HERE, load_config

DAY, HOUR = 86400, 3600
COPY_USD = 20          # сколько «вкладываем» в каждый алерт при подсчёте P&L
SLIPPAGE = 0.01        # входим чуть хуже инсайдера


def find_t_news(token_id, closed_time=None):
    """Возвращает (t_news, surprise). surprise=True — победитель был < 0.5 и потом вырос до ≥ 0.8.
    Без сюрприза (победил фаворит) моментом новости считаем первый подъём до ≥ 0.95, иначе — закрытие.
    Рынки без сюрприза ОБЯЗАТЕЛЬНО участвуют: иначе в выборке только рынки, где победил андердог,
    и «покупай дёшево» выглядит прибыльным просто из-за отбора."""
    pts = pm_api.full_price_history(token_id)
    t = _surprise_time(token_id, pts)
    if t:
        return t, True
    for p in pts:
        if p["price"] >= 0.95 and (p.get("resolution_seconds") or 1) > 0:
            return p["timestamp"], False
    return (analyzer._iso_to_ts(closed_time), False) if closed_time else (None, False)


def _surprise_time(token_id, pts):
    seen_low, coarse = False, None
    for p in pts:
        if p["price"] < 0.5:
            seen_low = True
        elif seen_low and p["price"] >= 0.8 and (p.get("resolution_seconds") or 1) > 0:
            coarse = p["timestamp"]
            break
    if coarse is None:
        return None
    # уточняем по более мелким свечам в окне перед грубой точкой
    fine = pm_api.price_history(token_id, coarse - DAY, coarse + 1)
    for p in fine:
        if p["price"] >= 0.8:
            return p["timestamp"]
    return coarse


def fmt(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")


def load_news_times():
    """news_times.yaml: точное время новости, если вы его знаете (ключ — slug рынка, slug события
    или condition_id; значение — "2026-05-28T15:00Z"). Точнее, чем время по свечам цены."""
    path = os.path.join(HERE, "news_times.yaml")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    out = {}
    for k, v in raw.items():
        ts = analyzer._iso_to_ts(str(v).replace("Z", "+00:00"))
        if ts:
            out[str(k)] = ts
    return out


NEWS = {}


def backtest_market(cfg, m, args, rows):
    prices = m["outcome_prices"]
    if 1.0 not in prices:
        print(f"  пропуск (исход не определён): {m['question'][:70]}")
        return
    win_token = m["token_ids"][prices.index(1.0)]
    manual = NEWS.get(m["slug"]) or NEWS.get(m["condition_id"]) or NEWS.get(m["event_slug"])
    t_news, surprise = find_t_news(win_token, m.get("closed_time"))
    if manual:
        t_news = manual
    if not t_news:
        print(f"  пропуск (нет истории цены): {m['question'][:70]}")
        return
    src = ("из news_times.yaml" if manual else "по цене") + (", сюрприз" if surprise else ", победил фаворит")
    print(f"\n▶ {m['question']}\n  победил: {m['outcomes'][prices.index(1.0)]}, новость ≈ {fmt(t_news)} UTC ({src})")

    start = t_news - args.days_before * DAY
    buys = []
    for t in pm_api.market_trades(m["condition_id"], cfg["min_trade_usd"], since_ts=0, max_pages=40):
        if (t["side"] == "BUY" and start <= t["timestamp"] < t_news
                and t["price"] <= cfg["max_entry_price"]):
            buys.append(t)
    groups = defaultdict(list)
    for t in buys:
        groups[(t["proxy_wallet"], t["token_id"])].append(t)
    # оцениваем самые крупные позиции первыми
    cands = sorted(groups.items(), key=lambda kv: -sum(x["size"] * x["price"] for x in kv[1]))
    cands = cands[:args.max_candidates]
    print(f"  крупных покупок до новости: {len(buys)}, позиций к оценке: {len(cands)}")

    def one(item):
        (wallet, token), trades = item
        t = max(x["timestamp"] for x in trades)
        others = {x["proxy_wallet"] for x in buys if x["token_id"] == token and t - DAY <= x["timestamp"] <= t}
        try:
            return wallet, token, t, analyzer.analyze(cfg, m, wallet, token, t, others, live=False)
        except pm_api.ApiError as e:
            print(f"  [ошибка] {wallet}: {e}")
            return wallet, token, t, None

    # кошельки оцениваем параллельно — API это позволяет (≈200 запросов / 10 с на эндпоинт)
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(one, cands))

    for wallet, token, t, out in results:
        if not out:
            continue
        pos, prof, res = out
        won = token == win_token
        lead_h = (t_news - t) / HOUR
        rows.append({
            "market": m["question"], "market_slug": m["slug"], "condition_id": m["condition_id"], "wallet": wallet,
            "outcome": m["outcomes"][m["token_ids"].index(token)], "won": int(won), "surprise": int(surprise),
            "entry_time_utc": fmt(t), "hours_before_news": round(lead_h, 1),
            "usd": round(pos.usd), "vwap": round(pos.vwap, 4), "score": res.score,
            "multiplier": res.multiplier,
            **{f"s_{k}": round(v, 2) for k, v in res.signals.items() if v is not None},
            "skill_n": prof.skill_n, "skill_z": round(prof.skill_z, 2),
            "hist_n": prof.hist_n, "hist_wins": prof.hist_wins,
            "flags": "; ".join(res.flags),
        })
        mark = "✔" if won else "✘"
        if res.score >= cfg["alert_threshold"]:
            print(f"  {mark} score {res.score:3d}  ${pos.usd:,.0f} @ {pos.vwap:.3f}  за {lead_h:.0f} ч  {wallet}")


def summary(cfg, rows):
    thr = cfg["alert_threshold"]
    alerts = [r for r in rows if r["score"] >= thr]
    early = lambda r: 1 <= r["hours_before_news"] <= 7 * 24
    # «похоже на инсайдера» задним числом: дёшево купил победителя незадолго до новости
    insiders = [r for r in rows if r["won"] and early(r) and r["vwap"] <= 0.35]
    caught = [r for r in insiders if r["score"] >= thr]
    print("\n================ ИТОГ ================")
    print(f"позиций оценено: {len(rows)}, алертов (score ≥ {thr}): {len(alerts)}")
    if alerts:
        good = [r for r in alerts if r["won"]]
        good_early = [r for r in good if early(r)]
        print(f"precision (алерт на победителя): {len(good)}/{len(alerts)} = {len(good)/len(alerts):.0%}")
        print(f"  из них за 1 ч – 7 дн до новости: {len(good_early)}")
        pnl = 0.0
        for r in alerts:
            p = min(0.99, r["vwap"] + SLIPPAGE)
            pnl += COPY_USD / p - COPY_USD if r["won"] else -COPY_USD
        print(f"P&L копирования (${COPY_USD} на алерт): {pnl:+,.0f}$ на {len(alerts) * COPY_USD}$ вложений")
    if insiders:
        print(f"recall (поймано «инсайдероподобных» входов): {len(caught)}/{len(insiders)} = {len(caught)/len(insiders):.0%}")
    print("Выборка маленькая — это грубая проверка, а не статистика.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--event-slug", action="append", default=[])
    ap.add_argument("--max-markets", type=int, default=10)
    ap.add_argument("--max-candidates", type=int, default=60, help="позиций на рынок (самые крупные)")
    ap.add_argument("--days-before", type=int, default=30)
    ap.add_argument("--out", default=os.path.join(HERE, "backtest_results.csv"))
    args = ap.parse_args()
    cfg = load_config(args.config)
    NEWS.update(load_news_times())

    if args.event_slug:
        cfg["markets"] = {**cfg["markets"], "tag_slugs": [], "search_queries": [],
                          "extra_event_slugs": args.event_slug}
    markets = pm_api.find_markets(cfg, closed=True)
    markets.sort(key=lambda m: -m["volume"])
    print(f"закрытых рынков найдено: {len(markets)}, берём до {args.max_markets} с сюрпризом")

    rows, done = [], 0
    for m in markets:
        if done >= args.max_markets:
            break
        before = len(rows)
        backtest_market(cfg, m, args, rows)
        if len(rows) > before:
            done += 1

    if rows:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with open(args.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
        print(f"\nвсе оценки сохранены в {args.out}")
    summary(cfg, rows)


if __name__ == "__main__":
    main()
