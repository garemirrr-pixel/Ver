"""Проверка идеи «покупать сразу после открытия рынка, пока цена не устоялась».

Без денег и без бота: берём уже разрешившиеся рынки и восстанавливаем их цену с момента
открытия торговли. Отвечаем на три вопроса:

  1. Насколько первые цены хуже поздних? (Brier score: средний квадрат ошибки цены
     относительно итога; 0 — идеально, 0.25 — как монетка.)
  2. Зарабатывают ли простые правила покупки сразу после открытия?
     (фаворит, андердог, «всегда NO», «NO, если стартовая цена ≈ 0.5»)
  3. Потолок идеи: сколько заработал бы тот, кто в момент открытия знает, где будет цена
     через 24 часа («оракул»). Если даже оракул почти не зарабатывает — идея мертва.

    python new_markets_study.py                  # AI-рынки из config.yaml
    python new_markets_study.py --max-age-days 90 --out study.csv

ВАЖНО (проверено): цена в истории до первой реальной сделки — заглушка пустого стакана
(обычно 0.5), купить по ней нельзя. Поэтому разделы 1–3 сами по себе ВВОДЯТ В ЗАБЛУЖДЕНИЕ
(«NO при цене ≈0.5» показывает +40%), и раздел 4 проверяет то же по ценам реальных первых
сделок. На AI-рынках (декабрь 2026): первая сделка в среднем через ~7 ч, NO уже ≈0.9,
объём первого часа ≈$30, доходность ≈0 или минус — то есть преимущества нет.

Ограничения данных: мелкие свечи хранятся недолго (5 мин — 60 дней, 30 мин — 90 дней,
дальше только 3 ч), поэтому «первые минуты» видны только у свежих рынков. Глубину стакана
в прошлом API не отдаёт — сколько реально можно было купить по первой цене, неизвестно.
"""
import argparse
import csv
import os
import time
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from datetime import datetime

import yaml

import pm_api

# Только pm_api.py и config.yaml — остальной код трекера этому скрипту не нужен.
HERE = os.path.dirname(os.path.abspath(__file__))


def load_config(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _iso_to_ts(s):
    """'2026-10-08T13:27:22Z' / '2026-10-13 18:16:33+00' → unix-время (или None)."""
    if not s:
        return None
    s = s.replace(" ", "T").replace("Z", "+00:00")
    if "+" in s[10:] and len(s.split("+")[-1]) == 2:   # "+00" -> "+00:00"
        s += ":00"
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return None

H = 3600
HORIZONS = [("15м", 0.25 * H), ("1ч", H), ("3ч", 3 * H), ("6ч", 6 * H), ("24ч", 24 * H), ("3д", 72 * H), ("7д", 168 * H)]
SLIPPAGE = 0.01


def bucket_for(age_days):
    return 300 if age_days < 58 else 1800 if age_days < 88 else 10800


def price_at(pts, t):
    """Последняя известная цена на момент t (или None, если точек ещё не было)."""
    best = None
    for p in pts:
        if p["timestamp"] <= t:
            best = p["price"]
        else:
            break
    return best


def study_market(m, now):
    t0 = _iso_to_ts(m.get("accepting_orders_at")) or _iso_to_ts(m.get("start_date"))
    t_end = _iso_to_ts(m.get("closed_time"))
    if not t0 or 1.0 not in m["outcome_prices"] or len(m["token_ids"]) != 2:
        return None
    age = (now - t0) / 86400
    bucket = bucket_for(age)
    end = min(t0 + 15 * 86400, t_end or now, now)
    try:
        pts = pm_api.get_json(f"{pm_api.DATA}/prices-history", {
            "token_id": m["token_ids"][0], "start": int(t0), "end": int(end), "bucket_seconds": bucket,
        }, retries=2).get("data") or []
    except pm_api.ApiError:
        return None
    pts = [p for p in pts if (p.get("resolution_seconds") or 1) > 0]   # без финальной точки-разрешения
    if not pts:
        return None
    y = 1 if m["outcome_prices"][0] == 1.0 else 0        # сбылся ли первый исход (обычно YES)
    row = {
        "question": m["question"], "event_slug": m["event_slug"], "condition_id": m["condition_id"],
        "outcome0": m["outcomes"][0] if m["outcomes"] else "Yes", "y": y,
        "opened_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t0)), "bucket_min": bucket // 60,
        "first_price": pts[0]["price"], "first_after_h": round((pts[0]["timestamp"] - t0) / H, 2),
        "lifetime_h": round(((t_end or now) - t0) / H, 1), "volume": round(m.get("volume") or 0),
    }
    for name, dt in HORIZONS:
        t = t0 + dt
        ok = dt >= bucket and (not t_end or t < t_end - H)   # свеча должна успеть появиться; рынок ещё жив
        row[f"p_{name}"] = price_at(pts, t) if ok else None
    return row


def roi(price, won):
    p = min(0.99, price + SLIPPAGE)
    return (1 / p - 1) if won else -1.0


def brier(rows, key):
    xs = [(r[key] - r["y"]) ** 2 for r in rows if r.get(key) is not None]
    return (sum(xs) / len(xs), len(xs)) if xs else (None, 0)


def strategies(rows, key):
    """Доходность на $1 в каждый рынок при покупке по цене на горизонте key."""
    out = defaultdict(list)
    for r in rows:
        p = r.get(key)
        if p is None or not 0.02 <= p <= 0.98:
            continue
        y = r["y"]
        # фаворит / андердог
        fav_yes = p >= 0.5
        out["фаворит"].append(roi(p if fav_yes else 1 - p, y == 1 if fav_yes else y == 0))
        out["андердог"].append(roi(1 - p if fav_yes else p, y == 0 if fav_yes else y == 1))
        out["всегда NO"].append(roi(1 - p, y == 0))
        if 0.45 <= p <= 0.55:
            out["NO при цене ≈0.5"].append(roi(1 - p, y == 0))
        # оракул: знает цену через 24 ч и покупает в её сторону, держит до итога
        p24 = r.get("p_24ч")
        if p24 is not None and key != "p_24ч" and abs(p24 - p) >= 0.05:
            out["оракул 24ч (до итога)"].append(roi(p, y == 1) if p24 > p else roi(1 - p, y == 0))
            # …или продаёт через 24 ч: доход только от движения цены
            out["оракул 24ч (продать через 24ч)"].append(
                (p24 - p - SLIPPAGE) / (p + SLIPPAGE) if p24 > p else ((1 - p24) - (1 - p) - SLIPPAGE) / (1 - p + SLIPPAGE))
    return out


def fmt_roi(xs):
    if not xs:
        return "   —"
    return f"{sum(xs) / len(xs):+5.0%} (n={len(xs)})"


def first_trades_check(rows, n, seed=7):
    """Раздел 4: по каким ценам прошли ПЕРВЫЕ РЕАЛЬНЫЕ сделки у рынков со стартовой ценой ≈0.5
    и заработала бы покупка NO по ним. Это и есть честная проверка идеи."""
    import random
    import statistics as st
    seeded = [r for r in rows if 0.45 <= r["first_price"] <= 0.55]
    random.seed(seed)
    sample = random.sample(seeded, min(n, len(seeded)))

    def no_price(t):
        return t["price"] if t["outcome_index"] == 1 else 1 - t["price"]

    def one(r):
        try:
            tr = [t for t in pm_api.market_trades(r["condition_id"], 0.01, since_ts=0, max_pages=20)
                  if t["outcome_index"] in (0, 1)]
        except pm_api.ApiError:
            return None
        if not tr:
            return None
        tr.sort(key=lambda t: t["timestamp"])
        t1 = tr[0]["timestamp"]
        hour = [t for t in tr if t["timestamp"] <= t1 + H]
        size = sum(t["size"] for t in hour)
        return {"y": r["y"], "ev": r["event_slug"],
                "delay_h": (t1 - _iso_to_ts(r["opened_utc"].replace(" ", "T") + ":00Z")) / H,
                "first_no": no_price(tr[0]),
                "hour_no": sum(no_price(t) * t["size"] for t in hour) / size if size else no_price(tr[0]),
                "hour_usd": sum(t["size"] * t["price"] for t in hour)}

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = [x for x in ex.map(one, sample) if x]
    if not res:
        return
    print(f"\n4) ЧЕСТНАЯ ПРОВЕРКА по реальным первым сделкам ({len(res)} рынков со стартом ≈0.5, "
          f"{len({x['ev'] for x in res})} событий; YES сбылось {sum(x['y'] for x in res) / len(res):.0%})")
    print(f"   первая сделка через (медиана): {st.median(x['delay_h'] for x in res):.1f} ч")
    print(f"   цена NO в первой сделке (медиана): {st.median(x['first_no'] for x in res):.2f}")
    print(f"   объём первого часа торгов (медиана): ${st.median(x['hour_usd'] for x in res):,.0f}")
    for key, label in (("first_no", "по цене первой сделки"), ("hour_no", "по средней цене 1-го часа")):
        parts = []
        for h in (0, 1):
            xs = [roi(x[key], x["y"] == 0) for x in res
                  if zlib.crc32(x["ev"].encode()) % 2 == h and 0.02 <= x[key] <= 0.98]
            parts.append(fmt_roi(xs))
        print(f"   купить NO {label:26s} половина 0: {parts[0]} | половина 1: {parts[1]}")
    print("   калибровка (цена NO в 1-й час → как часто NO реально выигрывал):")
    for lo, hi in ((0, 0.5), (0.5, 0.7), (0.7, 0.85), (0.85, 0.99)):
        part = [x for x in res if lo <= x["hour_no"] < hi]
        if part:
            print(f"      [{lo:.2f}, {hi:.2f}): n={len(part):3d}  средняя цена {sum(x['hour_no'] for x in part) / len(part):.2f}"
                  f"  NO выиграл {sum(1 - x['y'] for x in part) / len(part):.0%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--max-age-days", type=int, default=365, help="рынки, открывшиеся не раньше, чем N дней назад")
    ap.add_argument("--out", default=os.path.join(HERE, "new_markets_study.csv"))
    ap.add_argument("--check-trades", type=int, default=300, help="сколько рынков проверить по реальным сделкам")
    args = ap.parse_args()
    cfg = load_config(args.config)
    now = time.time()

    markets = pm_api.find_markets(cfg, closed=True)
    markets = [m for m in markets
               if (t := _iso_to_ts(m.get("accepting_orders_at")) or _iso_to_ts(m.get("start_date")))
               and now - t < args.max_age_days * 86400]
    print(f"разрешившихся рынков за {args.max_age_days} дн.: {len(markets)} — восстанавливаю цены…")
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = [r for r in ex.map(lambda m: study_market(m, now), markets) if r]
    print(f"с историей цены: {len(rows)} рынков из {len({r['event_slug'] for r in rows})} событий")

    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    print("\n1) Точность цены по времени с открытия (Brier: меньше — лучше; 0.25 = монетка)")
    for name, _ in HORIZONS:
        b, n = brier(rows, f"p_{name}")
        print(f"   {name:>4}: {b:.3f} (n={n})" if b is not None else f"   {name:>4}: —")
    # честное сравнение на одних и тех же рынках
    for early in ("15м", "1ч", "3ч"):
        same = [r for r in rows if r.get(f"p_{early}") is not None and r.get("p_24ч") is not None]
        if same:
            be, bl = brier(same, f"p_{early}")[0], brier(same, "p_24ч")[0]
            print(f"   те же {len(same)} рынков: {early} → {be:.3f}, 24ч → {bl:.3f}  (разница {be - bl:+.3f})")

    seeded = [r for r in rows if 0.45 <= r["first_price"] <= 0.55]
    if seeded:
        print(f"\n   стартовая цена ≈0.5 у {len(seeded)} из {len(rows)} рынков; "
              f"из них сбылось (YES) {sum(r['y'] for r in seeded)} = {sum(r['y'] for r in seeded) / len(seeded):.0%}")

    print("\n2–3) Доход на $1 в каждый рынок (проскальзывание 1 цент, держим до итога, если не сказано иное)")
    for entry in ("15м", "1ч", "3ч", "6ч"):
        st = strategies(rows, f"p_{entry}")
        if not st:
            continue
        print(f"   вход через {entry}:")
        for k in ("фаворит", "андердог", "всегда NO", "NO при цене ≈0.5",
                  "оракул 24ч (до итога)", "оракул 24ч (продать через 24ч)"):
            print(f"      {k:32s} {fmt_roi(st.get(k))}")

    # устойчивость: делим СОБЫТИЯ на две половины (рынки-«лесенки» дат одного события сильно связаны)
    print("\n   Устойчивость (вход через 1ч), две половины событий:")
    for half in (0, 1):
        part = [r for r in rows if zlib.crc32(r["event_slug"].encode()) % 2 == half]
        st = strategies(part, "p_1ч")
        print(f"      половина {half}: " + " | ".join(f"{k} {fmt_roi(st.get(k))}"
              for k in ("всегда NO", "NO при цене ≈0.5", "оракул 24ч (до итога)")))
    first_trades_check(rows, args.check_trades)
    print(f"\nвсе рынки сохранены в {args.out}")
    print("Глубину стакана API не отдаёт: реальный объём по первой цене мог быть маленьким.")


if __name__ == "__main__":
    main()
