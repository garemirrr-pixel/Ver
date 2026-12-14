"""Подбор весов скоринга по данным бэктеста (numpy, без лишних библиотек).

    python calibrate.py                    # показать подобранные веса и сравнение со старыми
    python calibrate.py --write            # записать веса в config.yaml
    python calibrate.py --csv a.csv --csv b.csv

Что считаем «хорошим» входом: преимущество = исход (1/0) − цена входа.
Купил по 0.20 и выиграл → +0.80; купил по 0.20 и проиграл → −0.20. Если рынок честно оценивал
вероятность, среднее преимущество ≈ 0; у инсайдера оно заметно больше нуля. Это же и прибыль
на 1 share при копировании. Смотрим только входы за 1 ч – 7 дн до новости.

Веса подбираются гребневой регрессией сигналов на преимущество; каждый рынок весит одинаково.
Честная проверка: учим на половине рынков, меряем на другой половине.
"""
import argparse
import csv
import os
import re
import zlib

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FEATS = ["age", "size", "price", "concentration", "history", "accumulation", "cluster", "skill"]
COPY_USD, SLIPPAGE = 20, 0.01


def load(paths):
    rows = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            rows += [r for r in csv.DictReader(f) if 1 <= float(r["hours_before_news"]) <= 168]
    X = np.array([[float(r.get(f"s_{k}") or 0) for k in FEATS] for r in rows])
    won = np.array([float(r["won"]) for r in rows])
    price = np.array([float(r["vwap"]) for r in rows])
    mult = np.array([float(r.get("multiplier") or 1) for r in rows])
    market = np.array([r["condition_id"] for r in rows])
    _, inv, cnt = np.unique(market, return_inverse=True, return_counts=True)
    rw = len(rows) / len(cnt) / cnt[inv]          # каждый рынок в сумме весит одинаково
    return X, won, price, mult, market, rw


def fit(X, edge, rw, l2=1.0):
    """Взвешенная гребневая регрессия: edge ≈ b + X·c. Возвращает c."""
    Xc = np.hstack([X, np.ones((len(X), 1))])
    W = rw[:, None]
    A = Xc.T @ (Xc * W) + l2 * np.diag([1] * X.shape[1] + [0])
    return np.linalg.solve(A, Xc.T @ (edge * rw))[:-1]


def to_weights(coef):
    """Коэффициенты → веса конфига: отрицательные обнуляем, сумма = 1."""
    c = np.clip(coef, 0, None)
    return c / c.sum() if c.sum() > 0 else np.ones_like(c) / len(c)


def copy_roi(sel, won, price):
    """Доходность, если ставить $20 на каждый выбранный вход."""
    if not sel.any():
        return float("nan"), 0
    p = np.minimum(0.99, price[sel] + SLIPPAGE)
    pnl = np.where(won[sel] == 1, COPY_USD / p - COPY_USD, -COPY_USD).sum()
    return pnl / (COPY_USD * sel.sum()), int(sel.sum())


def top(scores, frac=0.15):
    k = max(1, int(round(len(scores) * frac)))
    sel = np.zeros(len(scores), bool)
    sel[np.argsort(-scores)[:k]] = True
    return sel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", action="append", default=[])
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    cfg_path = os.path.join(HERE, "config.yaml")
    cfg = yaml.safe_load(open(cfg_path, encoding="utf-8"))
    X, won, price, mult, market, rw = load(args.csv or [os.path.join(HERE, "backtest_results.csv")])
    edge = won - price
    old = np.array([cfg["weights"].get(k, 0) for k in FEATS])
    print(f"входов за 1 ч – 7 дн до новости: {len(won)}, рынков: {len(set(market))}, "
          f"среднее преимущество: {edge.mean():+.3f}")
    if len(set(market)) < 10:
        print("⚠ рынков меньше 10 — веса будут шумными. Прогоните бэктест на большем числе рынков.")

    print("\nпроверка на рынках, которых модель не видела (копируем топ-15% по score, $20 на вход):")
    half = np.array([zlib.crc32(m.encode()) % 2 for m in market])
    for test in (0, 1):
        tr, te = half != test, half == test
        if tr.sum() < 20 or te.sum() < 20:
            continue
        w_new = to_weights(fit(X[tr], edge[tr], rw[tr]))
        r_all, n_all = copy_roi(np.ones(te.sum(), bool), won[te], price[te])
        sel_new = top(100 * (X[te] @ w_new) * mult[te])
        r_old, n = copy_roi(top(100 * (X[te] @ old) * mult[te]), won[te], price[te])
        r_new, _ = copy_roi(sel_new, won[te], price[te])
        # контроль: столько же самых дешёвых входов, без всяких сигналов о кошельке
        r_cheap, _ = copy_roi(top(-price[te]), won[te], price[te])
        win_mk = len(set(market[te][sel_new & (won[te] == 1)]))
        print(f"  половина {test}: копировать всех {r_all:+.0%} ({n_all}) | просто самые дешёвые {r_cheap:+.0%} | "
              f"топ по старым весам {r_old:+.0%} | по новым {r_new:+.0%}  ({n} входов, "
              f"прибыль из {win_mk} рынков)")

    print("  → сигналы о кошельке полезны, только если «по новым» стабильно лучше «просто самых дешёвых»"
          " в ОБЕИХ половинах. Прибыль из 1–3 рынков — скорее везение.")

    w_all = to_weights(fit(X, edge, rw))
    print("\nвеса:        старые → новые (обучены на всех данных)")
    for k, a, b in zip(FEATS, old, w_all):
        print(f"  {k:14s} {a:.2f} → {b:.2f}")

    s_new = 100 * (X @ w_all) * mult
    print("\nс новыми весами: алерты и доходность копирования при разных порогах (на всех данных):")
    for thr in (20, 30, 40, 50, 60):
        r, n = copy_roi(s_new >= thr, won, price)
        print(f"  порог {thr}: алертов {n:3d}, доходность {r:+.0%}" if n else f"  порог {thr}: алертов   0")

    if args.write:
        text = open(cfg_path, encoding="utf-8").read()
        for k, v in zip(FEATS, w_all):
            text = re.sub(rf"(\n  {k}: )[0-9.]+", rf"\g<1>{v:.2f}", text, count=1)
        open(cfg_path, "w", encoding="utf-8").write(text)
        print(f"\nвеса записаны в {cfg_path}")


if __name__ == "__main__":
    main()
