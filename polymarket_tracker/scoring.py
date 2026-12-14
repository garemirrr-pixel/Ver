"""Сигналы и скоринг «подозрительности» 0–100. Только чистые функции, без сети —
поэтому их легко проверять тестами (tests/test_scoring.py)."""
from dataclasses import dataclass, field

DAY = 86400
CHEAP_PRICE = 0.35       # «дешёвый» вход: исход, в который рынок почти не верил
MIN_HISTORY_COST = 50    # закрытые позиции дешевле $50 в историю не считаем


@dataclass
class Position:
    """Позиция кошелька в одном исходе за окно (несколько покупок складываются)."""
    wallet: str
    condition_id: str
    token_id: str
    t: int                      # момент оценки (последняя покупка), unix-время
    usd: float                  # сколько потрачено на покупки в окне
    shares: float
    n_buys: int
    sold_in_window: bool
    opposite_usd: float         # сколько куплено встречного исхода этого же рынка
    first_buy_t: int

    @property
    def vwap(self):
        return self.usd / self.shares if self.shares else 1.0


@dataclass
class WalletProfile:
    join_ts: int | None         # дата регистрации (user-stats.join_date) или первой сделки
    n_markets: int              # во скольких рынках торговал
    buy_usd_total: float        # покупки за недавнюю историю (до момента t)
    buy_usd_here: float         # из них — в этом рынке
    sell_share: float           # доля продаж в недавней истории (по $)
    hist_n: int = 0             # дешёвых входов в закрытых рынках
    hist_wins: int = 0          # из них выигравших
    skill_n: int = 0            # разрешившихся ставок всего
    skill_z: float = 0.0        # насколько чаще выигрывал, чем подразумевали цены входа (z-оценка)


@dataclass
class Result:
    score: int
    signals: dict
    multiplier: float
    reasons: list = field(default_factory=list)   # что сработало (для алерта)
    flags: list = field(default_factory=list)     # какие ловушки сработали


# ------------------------------------------------------------------ сигналы

def s_age(join_ts, t):
    if not join_ts:
        return 0.0
    days = (t - join_ts) / DAY
    return 1.0 if days < 3 else 0.5 if days < 14 else 0.2 if days < 30 else 0.0


def s_size(usd, daily_volume, big_bet_usd):
    rel = usd / (0.10 * daily_volume) if daily_volume > 0 else 0.0
    return min(1.0, max(rel, usd / big_bet_usd))


def s_price(vwap):
    return max(0.0, (0.5 - vwap) / 0.5)


def s_concentration(buy_here, buy_total):
    if buy_total <= 0:
        return 1.0
    return min(1.0, buy_here / buy_total)


def s_history(n, wins):
    if n < 2:              # 1 из 1 — ещё не система
        return 0.0
    return min(1.0, wins / 3) * (wins / n)


def s_accumulation(n_buys, sold):
    if sold:
        return 0.0
    return 1.0 if n_buys >= 3 else 0.5 if n_buys == 2 else 0.0


def s_cluster(n_new_wallets):
    return 1.0 if n_new_wallets >= 2 else 0.5 if n_new_wallets == 1 else 0.0


def history_from_closed(closed_positions, t, exclude_condition):
    """Сколько раз кошелёк входил дёшево в рынки, которые уже разрешились (до момента t), и сколько выиграл.
    Победа/поражение — по итогу рынка: current_price закрытой позиции = 1 (исход сбылся) или 0 (нет).
    Позиции, проданные до разрешения (цена между), не считаем — это трейдинг, а не угадывание."""
    n = wins = 0
    for p in closed_positions:
        last = p.get("last_event_at") or 0
        if not last or last >= t or p.get("condition_id") == exclude_condition:
            continue
        avg = p.get("avg_price") or 1
        cost = avg * (p.get("total_size") or 0)
        if avg > CHEAP_PRICE or cost < MIN_HISTORY_COST:
            continue
        final = p.get("current_price")
        if final is None or 0.02 < final < 0.98:
            continue
        n += 1
        if final >= 0.98:
            wins += 1
    return n, wins


def skill_from_closed(closed_positions, t, exclude_condition):
    """Навык кошелька по ВСЕМ разрешившимся до t ставкам (не только дешёвым).
    Цена входа = вероятность, которую давал рынок. Если кошелёк угадывает только «как рынок»,
    побед ≈ сумме цен входа. z = (побед − ожидалось) / стандартное отклонение.
    z ≥ 2–3 на десятках ставок — уже вряд ли случайность."""
    wins = expected = var = 0.0
    n = 0
    for p in closed_positions:
        last = p.get("last_event_at") or 0
        if not last or last >= t or p.get("condition_id") == exclude_condition:
            continue
        avg = p.get("avg_price") or 0
        if not 0.02 <= avg <= 0.98 or avg * (p.get("total_size") or 0) < MIN_HISTORY_COST:
            continue
        final = p.get("current_price")
        if final is None or 0.02 < final < 0.98:
            continue
        n += 1
        wins += 1.0 if final >= 0.98 else 0.0
        expected += avg
        var += avg * (1 - avg)
    z = (wins - expected) / var ** 0.5 if var > 0 else 0.0
    return n, z


def s_skill(n, z):
    return 0.0 if n < 5 else max(0.0, min(1.0, z / 3))


# ------------------------------------------------------------------ скоринг

def score(cfg, pos: Position, prof: WalletProfile, daily_volume, n_cluster=0, price_move_1h=None,
          watch_hits=0):
    w = cfg["weights"]
    sig = {
        "age": s_age(prof.join_ts, pos.t),
        "size": s_size(pos.usd, daily_volume, cfg["big_bet_usd"]),
        "price": s_price(pos.vwap),
        "concentration": s_concentration(prof.buy_usd_here, prof.buy_usd_total),
        "history": s_history(prof.hist_n, prof.hist_wins),
        "accumulation": s_accumulation(pos.n_buys, pos.sold_in_window),
        "cluster": s_cluster(n_cluster),
        "skill": s_skill(prof.skill_n, prof.skill_z),
    }
    raw = sum(w.get(k, 0) * v for k, v in sig.items())

    tr = cfg["traps"]
    mult, flags = 1.0, []
    # Маркет-мейкер = И много рынков, И много продаж. Раньше хватало одного из условий —
    # бэктест показал, что так режутся опытные трейдеры, которые как раз чаще угадывают.
    if (prof.n_markets > tr["market_maker_min_markets"]
            and prof.sell_share > tr["market_maker_sell_share"]):
        mult *= tr["market_maker_mult"]
        flags.append("похож на маркет-мейкера/бота")
    if (prof.n_markets >= tr["lottery_min_markets"] and prof.hist_n >= 5
            and prof.hist_wins / prof.hist_n < tr["lottery_max_hit_rate"]):
        mult *= tr["lottery_mult"]
        flags.append("лотерейщик: много дешёвых ставок, мало попаданий")
    if pos.opposite_usd >= tr["hedge_ratio"] * pos.usd:
        mult *= tr["hedge_mult"]
        flags.append(f"хедж: купил и встречный исход на ${pos.opposite_usd:,.0f}")
    if price_move_1h is not None and price_move_1h >= tr["reaction_price_move"]:
        mult *= tr["reaction_mult"]
        flags.append(f"реакция: цена уже выросла на {price_move_1h*100:.0f} п.п. за час до входа")

    reasons = []
    if sig["age"] >= 0.5 and prof.join_ts:
        reasons.append(f"новый кошелёк ({(pos.t - prof.join_ts) / DAY:.0f} дн.)")
    if sig["size"] >= 0.5:
        share = f" = {pos.usd / daily_volume * 100:.0f}% дневного объёма" if daily_volume > 0 else ""
        reasons.append(f"крупно: ${pos.usd:,.0f}{share}")
    if sig["price"] >= 0.3:
        reasons.append(f"дешёвый вход @ {pos.vwap:.3f}")
    if sig["concentration"] >= 0.8:
        reasons.append(f"концентрация {sig['concentration'] * 100:.0f}% в этом рынке")
    if prof.hist_n:
        reasons.append(f"история: {prof.hist_wins}/{prof.hist_n} дешёвых входов выиграли")
    if sig["skill"] > 0:
        reasons.append(f"навык: выигрывает чаще, чем давали цены (z = {prof.skill_z:.1f} на {prof.skill_n} ставках)")
    if sig["accumulation"] >= 0.5:
        reasons.append(f"набирает частями: {pos.n_buys} покупок без продаж")
    if n_cluster:
        reasons.append(f"ещё {n_cluster} новых кошельков купили то же")

    total = round(100 * raw * mult)
    # Кошелёк из watchlist (уже угадывал ранние дешёвые входы на AI-рынках) — алерт в любом случае
    if watch_hits:
        reasons.insert(0, f"👀 из watchlist: {watch_hits} ранних попаданий на AI-рынках")
        total = max(total, cfg["alert_threshold"])
    return Result(total, sig, mult, reasons, flags)
