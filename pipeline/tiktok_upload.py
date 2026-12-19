# -*- coding: utf-8 -*-
"""Отправка ролика в черновики TikTok (inbox, scope video.upload).
Креды — секрет TIKTOK_TOKEN (JSON: access_token, refresh_token,
client_key, client_secret).
Токен живёт сутки, refresh — год и РОТИРУЕТСЯ: новую пару сохраняем
обратно в GitHub Secret через pipeline.gh_secret (нужен секрет GH_PAT).
ВАЖНО: черновики inbox не принимают текст/теги — только видеофайл.
Подпись с тегами автор вставляет в приложении при публикации."""
import json
import os
import time

import requests

INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
CHUNK = 64 * 1024 * 1024  # 64 МБ: файлы ≤64 МБ идут одним куском,
# больше — чанками по 64 МБ (требование TikTok)


def _token(log=print):
    from pipeline import gh_secret
    raw = os.environ.get("TIKTOK_TOKEN")
    if not raw:
        raise RuntimeError("Не задан секрет TIKTOK_TOKEN")
    t = json.loads(raw)
    r = requests.post(TOKEN_URL, data={
        "grant_type": "refresh_token",
        "client_key": t["client_key"],
        "client_secret": t["client_secret"],
        "refresh_token": t["refresh_token"],
    }, timeout=30)
    d = r.json()
    if "access_token" not in d:
        raise RuntimeError(f"TikTok: не удалось обновить токен: {d}")
    t["access_token"] = d["access_token"]
    t["refresh_token"] = d["refresh_token"]
    os.environ["TIKTOK_TOKEN"] = json.dumps(t, ensure_ascii=False)
    try:
        gh_secret.set_secret("TIKTOK_TOKEN", json.dumps(t, ensure_ascii=False),
                             log=log)
    except Exception as e:
        log(f"TikTok: ротированный токен не сохранился в секреты ({e})")
    return t["access_token"]


def upload_draft(video_path, max_attempts=3, log=print):
    """Кладёт видео в инбокс-черновики. Возвращает publish_id."""
    token = _token(log)
    size = os.path.getsize(video_path)
    # Файлы ≤64 МБ — одним куском, больше — чанками по 64 МБ.
    chunks = 1 if size <= CHUNK else -(-size // CHUNK)
    last = None
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.post(INIT_URL, json={
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": size,
                    "chunk_size": CHUNK if chunks > 1 else size,
                    "total_chunk_count": chunks,
                }}, headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=UTF-8",
            }, timeout=30)
            d = r.json()
            err = d.get("error") or {}
            if err.get("code") not in (None, "ok"):
                raise RuntimeError(f"init: {err}")
            up_url = d["data"]["upload_url"]
            publish_id = d["data"]["publish_id"]
            with open(video_path, "rb") as f:
                for i in range(chunks):
                    part = f.read(CHUNK if chunks > 1 else size)
                    start = i * CHUNK
                    end = start + len(part) - 1
                    u = requests.put(up_url, data=part, headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(len(part)),
                        "Content-Range": f"bytes {start}-{end}/{size}",
                    }, timeout=300)
                    if u.status_code not in (200, 201, 206):
                        raise RuntimeError(
                            f"chunk {i + 1}/{chunks}: HTTP {u.status_code} "
                            f"{u.text[:200]}")
            log(f"TikTok: черновик отправлен в инбокс (publish_id {publish_id})")
            return publish_id
        except Exception as e:
            last = e
            log(f"TikTok: попытка {attempt}/{max_attempts} упала ({e}), "
                "пауза 20с...")
            time.sleep(20)
    raise RuntimeError(f"TikTok: не удалось после "
                       f"{max_attempts} попыток: {last}")
