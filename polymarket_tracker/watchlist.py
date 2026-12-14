"""Watchlist: кошельки, которые уже угадывали на AI-рынках.

Источник — результаты бэктеста (backtest_results.csv): если кошелёк купил победивший исход
дёшево (≤ 0.35) и заранее (за 1 ч – 7 дн до новости) хотя бы в min_hits разных рынках —
он попадает в список. Плюс адреса из config.yaml → watchlist.manual.

    python watchlist.py                       # из backtest_results.csv → watchlist.json
    python watchlist.py --csv a.csv --csv b.csv --min-hits 1
"""
import argparse
import csv
import json
import os
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "watchlist.json")


def early_cheap_win(r):
    return (int(float(r["won"])) == 1 and 1 <= float(r["hours_before_news"]) <= 7 * 24
            and float(r["vwap"]) <= 0.35)


def build(csv_paths, min_hits):
    hits = defaultdict(set)
    for p in csv_paths:
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if early_cheap_win(r):
                    hits[r["wallet"].lower()].add(r["market"])
    return {w: {"hits": len(m), "markets": sorted(m)} for w, m in hits.items() if len(m) >= min_hits}


def load(cfg):
    """{wallet: hits} — из watchlist.json и ручного списка в конфиге."""
    out = {}
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as f:
            out = {w: v["hits"] for w, v in json.load(f).items()}
    for w in (cfg.get("watchlist") or {}).get("manual") or []:
        out.setdefault(w.lower(), 1)
    return out


def main():
    import yaml
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", action="append", default=[])
    ap.add_argument("--min-hits", type=int)
    args = ap.parse_args()
    cfg = yaml.safe_load(open(os.path.join(HERE, "config.yaml"), encoding="utf-8"))
    min_hits = args.min_hits or cfg["watchlist"]["min_hits"]
    paths = args.csv or [os.path.join(HERE, "backtest_results.csv")]
    wl = build(paths, min_hits)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(wl, f, ensure_ascii=False, indent=1)
    print(f"в watchlist {len(wl)} кошельков (≥ {min_hits} ранних дешёвых попаданий) → {PATH}")
    for w, v in sorted(wl.items(), key=lambda kv: -kv[1]["hits"])[:20]:
        print(f"  {v['hits']}  {w}  {'; '.join(x[:40] for x in v['markets'][:3])}")


if __name__ == "__main__":
    main()
