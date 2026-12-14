"""Алерты в Telegram (Bot API, метод sendMessage). Нет токена — печатаем в консоль."""
import html
import os
from datetime import datetime, timezone

import requests


def format_alert(cfg, market, pos, prof, res):
    icon = "🚨" if res.score >= cfg["urgent_threshold"] else "⚠️"
    idx = market["token_ids"].index(pos.token_id) if pos.token_id in market["token_ids"] else 0
    outcome = market["outcomes"][idx] if idx < len(market["outcomes"]) else "?"
    when = datetime.fromtimestamp(pos.t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    w = pos.wallet
    lines = [
        f"{icon} <b>Score {res.score}/100</b> — {html.escape(market['question'])}",
        f"Кошелёк: <code>{w[:6]}…{w[-4:]}</code>",
        f"Купил <b>{html.escape(outcome)}</b>: {pos.shares:,.0f} shares @ {pos.vwap:.3f} = ${pos.usd:,.0f} "
        f"({pos.n_buys} сделк.), {when}",
    ]
    lines += [f"• {html.escape(r)}" for r in res.reasons]
    lines += [f"⚠ {html.escape(f)}" for f in res.flags]
    lines.append(
        f'🔗 <a href="https://polymarket.com/event/{market["event_slug"]}">рынок</a> | '
        f'<a href="https://polymarket.com/profile/{w}">профиль</a> | '
        f'<a href="https://polygonscan.com/address/{w}">polygonscan</a>')
    return "\n".join(lines)


def send(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("\n" + text + "\n")
        return
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={
        "chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true",
    }, timeout=30)
    if not r.ok:
        print(f"[telegram] ошибка {r.status_code}: {r.text[:200]}\n{text}")
