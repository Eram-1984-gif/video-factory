# -*- coding: utf-8 -*-
"""Текстовая информация для публикации в Telegram.
Сам MP4 сюда не отправляется: название, описание и теги нужны для ручной
публикации черновиков TikTok. Креды — TG_BOT_TOKEN и TG_CHAT_ID."""
import os

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def _caption(kind, meta, limit):
    label = "Шортс" if kind == "shorts" else "Длинная версия"
    return (f"📝 Подпись для публикации ({label}):\n\n"
            f"{meta['title']}\n\n{meta['description']}\n\n"
            f"{meta.get('hashtags', '')}")[:limit]


def send_info(kind, meta, log=print):
    """Отправляет только текст через sendMessage, без открытия файла ролика."""
    token = os.environ.get("TG_BOT_TOKEN")
    chat_id = os.environ.get("TG_CHAT_ID")
    if not token or not chat_id:
        return None
    r = requests.post(API.format(token=token, method="sendMessage"), json={
        "chat_id": chat_id,
        "text": _caption(kind, meta, 4000),
    }, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Telegram HTTP {r.status_code}: {r.text[:300]}")
    result = r.json().get("result", {})
    message_id = result.get("message_id")
    log(f"Telegram: информация для публикации отправлена (message_id {message_id})")
    return message_id or "ok"
