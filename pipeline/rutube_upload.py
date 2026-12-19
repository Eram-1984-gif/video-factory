# -*- coding: utf-8 -*-
"""Загрузка на RuTube. Rutube сам забирает файл по публичной ссылке
(мы отдаём ссылку на ассет в нашем GitHub-релизе).
Креды — секрет RUTUBE_TOKEN (токен из token_auth, не протухает)."""
import os
import time

import requests

API = "https://rutube.ru/api/video/"


def upload(video_url, meta, max_attempts=4, log=print):
    """Ставит видео в очередь на обработку. Возвращает id видео."""
    token = os.environ.get("RUTUBE_TOKEN")
    if not token:
        raise RuntimeError("Не задан секрет RUTUBE_TOKEN")
    desc = (meta["description"] + "\n\n" + meta.get("hashtags", ""))[:5000]
    data = {
        "url": video_url,
        "title": meta["title"][:100],
        "description": desc,
        "is_hidden": "false",
        "quality_report": "false",
    }
    last = None
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.post(API, data=data, timeout=60,
                              headers={"Authorization": f"Token {token}"})
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            d = r.json()
            vid = d.get("video_id")
            log(f"RuTube: в очереди на обработку, id {vid}")
            return vid
        except Exception as e:
            last = e
            log(f"RuTube: попытка {attempt}/{max_attempts} упала ({e}), "
                "пауза 20с...")
            time.sleep(20)
    raise RuntimeError(f"RuTube: загрузка не удалась после "
                       f"{max_attempts} попыток: {last}")
