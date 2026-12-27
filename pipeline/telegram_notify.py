# -*- coding: utf-8 -*-
"""Отправка готового ролика и подписи в Telegram. Подпись можно использовать
для ручной публикации черновиков TikTok. Креды — TG_BOT_TOKEN и TG_CHAT_ID."""
import os

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def _caption(kind, meta, limit):
    label = "Шортс" if kind == "shorts" else "Длинная версия"
    return (f"🎬 {label}\n\n{meta['title']}\n\n{meta['description']}\n\n"
            f"{meta.get('hashtags', '')}")[:limit]


def send_video(kind, video_path, meta, log=print):
    """Отправляет сам mp4 с подписью. Ошибку возвращает оркестратору для отчёта."""
    token = os.environ.get("TG_BOT_TOKEN")
    chat_id = os.environ.get("TG_CHAT_ID")
    if not token or not chat_id:
        return None
    with open(video_path, "rb") as video:
        r = requests.post(API.format(token=token, method="sendVideo"),
                          data={
                              "chat_id": chat_id,
                              "caption": _caption(kind, meta, 1000),
                              "supports_streaming": "true",
                          },
                          files={"video": (os.path.basename(video_path), video,
                                           "video/mp4")}, timeout=180)
    if r.status_code != 200:
        raise RuntimeError(f"Telegram HTTP {r.status_code}: {r.text[:300]}")
    result = r.json().get("result", {})
    message_id = result.get("message_id")
    log(f"Telegram: ролик и подпись отправлены (message_id {message_id})")
    return message_id or "ok"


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
        r = requests.post(API.format(token=token, method="sendMessage"), json={
            "chat_id": chat_id, "text": text[:4000],
        }, timeout=30)
        if r.status_code == 200:
            log("Telegram: подпись отправлена")
        else:
            log(f"Telegram: HTTP {r.status_code}: {r.text[:200]}")
    except Exception as e:
        log(f"Telegram: {e}")
