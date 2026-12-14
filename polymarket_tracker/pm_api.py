"""Обёртка над публичными API Polymarket (только чтение, без ключей).

Проверено вживую 14.12.2026:
  Gamma API  : https://gamma-api.polymarket.com   (/events, /public-search)
  Data API v2: https://data-api.polymarket.com/v2 (/trades, /activity, /positions,
               /user-stats, /prices-history). Data API v1 отключён.
Документация: https://docs.polymarket.com/api-reference/data-api/overview
"""
import json
import time

import requests

GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com/v2"

_session = requests.Session()
_session.headers["User-Agent"] = "pm-insider-tracker/0.1"


class ApiError(Exception):
    pass


def get_json(url, params=None, retries=5):
    """GET с повторами. 429/5xx — ждём и пробуем снова (Retry-After из ответа)."""
    last = None
    for attempt in range(retries):
        try:
            r = _session.get(url, params=params, timeout=30)
        except requests.RequestException as e:
            last = e
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            last = f"HTTP {r.status_code}"
            time.sleep(float(r.headers.get("Retry-After") or 2 ** attempt))
            continue
        if r.status_code >= 400:
            raise ApiError(f"HTTP {r.status_code} {url} {params}: {r.text[:300]}")
        return r.json()
    raise ApiError(f"{url} {params}: не удалось после {retries} попыток ({last})")


def _paged(path, params, max_pages=20):
    """Data API v2 листается курсором: pagination.next_cursor, пока он не null.
    Фильтры повторяем на каждой странице (так требует документация)."""
    cursor = None
    for _ in range(max_pages):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        body = get_json(DATA + path, p)
        for row in body.get("data") or []:
            yield row
        cursor = (body.get("pagination") or {}).get("next_cursor")
        if not cursor:
            return


# ---------------------------------------------------------------- Gamma API

def _parse_market(m, event):
    """Достаём из рынка Gamma только нужные поля. Некоторые поля — JSON-строки."""
    def js(v):
        return json.loads(v) if isinstance(v, str) else (v or [])
    tokens = js(m.get("clobTokenIds"))
    if not m.get("conditionId") or len(tokens) < 2:
        return None
    return {
        "condition_id": m["conditionId"],
        "question": m.get("question") or "",
        "slug": m.get("slug") or "",
        "event_slug": event.get("slug") or "",
        "token_ids": tokens,
        "outcomes": js(m.get("outcomes")),
        "outcome_prices": [float(x) for x in js(m.get("outcomePrices"))],
        "closed": bool(m.get("closed")),
        "closed_time": m.get("closedTime"),
        "start_date": m.get("startDate") or event.get("startDate"),
        "end_date": m.get("endDate") or event.get("endDate"),
        "accepting_orders_at": m.get("acceptingOrdersTimestamp"),   # когда открылась торговля
        "neg_risk": bool(m.get("negRisk")),
        "volume": float(m.get("volumeNum") or m.get("volume") or 0),
        "volume24hr": float(m.get("volume24hr") or 0),
    }


def _markets_of(events):
    for e in events:
        for m in e.get("markets") or []:
            parsed = _parse_market(m, e)
            if parsed:
                yield parsed


def events_by_tag(tag_slug, closed=False, max_pages=10):
    out = []
    for page in range(max_pages):
        rows = get_json(f"{GAMMA}/events", {
            "tag_slug": tag_slug, "closed": str(closed).lower(),
            "limit": 100, "offset": page * 100,
        })
        out.extend(rows)
        if len(rows) < 100:
            break
    return out


def search_events(query):
    # [проверить] у /public-search есть пагинация (hasMore), берём только 1-ю страницу.
    return get_json(f"{GAMMA}/public-search", {"q": query}).get("events") or []


def event_by_slug(slug):
    return get_json(f"{GAMMA}/events", {"slug": slug})


def find_markets(cfg, closed=False):
    """Собираем рынки по тегам, поиску и slug из конфига. closed=True — для бэктеста.
    Внутри открытого события отдельные рынки могут быть уже закрыты — фильтруем по рынку."""
    mc = cfg["markets"]
    events = []
    for tag in mc.get("tag_slugs") or []:
        events += events_by_tag(tag, closed=closed)
    for q in mc.get("search_queries") or []:
        events += search_events(q)
    for slug in mc.get("extra_event_slugs") or []:
        events += event_by_slug(slug)
    if closed:  # закрытые рынки часто живут в ещё открытых событиях
        for tag in mc.get("tag_slugs") or []:
            events += events_by_tag(tag, closed=False)

    kws = [k.lower() for k in mc.get("keywords") or []]
    excl = [k.lower() for k in mc.get("exclude_keywords") or []]
    result = {}
    for m in _markets_of(events):
        if m["closed"] != closed:
            continue
        if any(k in m["question"].lower() for k in excl):
            continue
        if m["volume"] < mc.get("min_market_volume_usd", 0):
            continue
        if kws and not any(k in m["question"].lower() for k in kws):
            continue
        result[m["condition_id"]] = m
    return list(result.values())


# ---------------------------------------------------------------- Data API v2

MAX_CONDITIONS = 20   # столько рынков можно передать в одном запросе (через запятую)


def market_trades(condition_ids, min_usd, since_ts=0, max_pages=50):
    """Сделки одного рынка или списка рынков (до 20), новые сначала.
    Останавливаемся, дойдя до since_ts. filter_type=CASH + filter_amount — минимум в долларах."""
    if not isinstance(condition_ids, str):
        condition_ids = ",".join(condition_ids)
    params = {"condition": condition_ids, "limit": 500,
              "filter_type": "CASH", "filter_amount": min_usd}
    for t in _paged("/trades", params, max_pages=max_pages):
        if t["timestamp"] <= since_ts:
            return
        yield t


def user_stats(wallet):
    """join_date (дата регистрации) и trades (= число разных рынков)."""
    return get_json(f"{DATA}/user-stats", {"user": wallet}).get("data") or {}


def user_trades_before(wallet, end_ts, limit=500):
    """Последние сделки кошелька до момента end_ts (одна страница, новые сначала)."""
    body = get_json(f"{DATA}/activity", {
        "user": wallet, "type": "TRADE", "end": int(end_ts), "start": 1,
        "limit": limit, "sort_direction": "DESC",
    })
    return body.get("data") or []


def user_buys_since(wallet, since_ts, limit=100):
    """Покупки кошелька после since_ts (для watchlist), новые сначала."""
    body = get_json(f"{DATA}/activity", {
        "user": wallet, "type": "TRADE", "side": "BUY", "start": int(since_ts) + 1,
        "limit": limit, "sort_direction": "DESC",
    })
    return body.get("data") or []


def closed_positions(wallet, max_pages=3):
    """Все завершённые позиции: CLOSED (продано/погашено) + REDEEMABLE (рынок разрешился, но
    позиция не погашена — так часто остаются проигрыши: гасить ноль никто не идёт).
    Без REDEEMABLE история выглядела бы удачнее, чем есть. Поля: avg_price, total_size,
    current_price (1 — исход сбылся, 0 — нет), last_event_at. Досрочные продажи отсеивает scoring."""
    seen = {}
    for status in ("CLOSED", "REDEEMABLE"):
        for p in _paged("/positions", {"user": wallet, "status": status, "limit": 500}, max_pages=max_pages):
            seen.setdefault(p["token_id"], p)
    return list(seen.values())


def price_history(token_id, start_ts, end_ts):
    """Цены токена за окно. Мелкие интервалы хранятся недолго (1 мин — 7 дней,
    5 мин — 60 дней, 30 мин — 90 дней), поэтому пробуем от мелкого к крупному.
    Окно start/end ограничено 15 днями."""
    for bucket in (60, 300, 1800, 10800):
        try:
            body = get_json(f"{DATA}/prices-history", {
                "token_id": token_id, "start": int(start_ts), "end": int(end_ts),
                "bucket_seconds": bucket,
            }, retries=2)
        except ApiError:
            continue
        pts = body.get("data") or []
        if pts:
            return pts
    return []


def full_price_history(token_id):
    """Вся история с шагом 12 ч (interval=max) — для поиска момента новости."""
    return get_json(f"{DATA}/prices-history", {"token_id": token_id, "interval": "max"}).get("data") or []
