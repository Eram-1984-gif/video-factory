# -*- coding: utf-8 -*-
"""Отправка подписи с тегами в Telegram (для ручной публикации черновиков
TikTok). Креды — секреты TG_BOT_TOKEN (токен от BotFather) и TG_CHAT_ID."""
import os

import requests

API = "https://api.telegram.org/bot{token}/sendMessage"


def send_caption(kind, meta, log=print):
    """Шлёт готовый текст для вставки в TikTok. Мягкие ошибки."""
    token = os.environ.get("TG_BOT_TOKEN")
    chat_id = os.environ.get("TG_CHAT_ID")
    if not token or not chat_id:
        return
    label = "Шортс" if kind == "shorts" else "Длинная версия"
    text = (f"📝 Подпись для TikTok ({label}):\n\n"
            f"{meta['title']}\n\n{meta['description']}\n\n"
            f"{meta.get('hashtags', '')}")
    try:
        r = requests.post(API.format(token=token), json={
            "chat_id": chat_id, "text": text[:4000],
        }, timeout=30)
        if r.status_code == 200:
            log("Telegram: подпись отправлена")
        else:
            log(f"Telegram: HTTP {r.status_code}: {r.text[:200]}")
    except Exception as e:
        log(f"Telegram: {e}")
