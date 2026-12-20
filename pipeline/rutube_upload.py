# -*- coding: utf-8 -*-
"""Загрузка на RuTube. Rutube сам забирает файл по публичной ссылке
(мы отдаём ссылку на ассет в нашем GitHub-релизе).
Креды — секрет RUTUBE_TOKEN: JSON {"access_token":..., "refresh_token":...}
(веб-сессия studio.rutube.ru). access живёт ~14 дней, поэтому перед
загрузкой токен обновляется и секрет перезаписывается."""
import json
import os
import time

import requests

from . import gh_secret

API = "https://rutube.ru/api/video/"
REFRESH_URL = "https://studio.rutube.ru/multipass/api/v3/accounts/token/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0")


def _load_creds():
    raw = os.environ.get("RUTUBE_TOKEN")
    if not raw:
        raise RuntimeError("Не задан секрет RUTUBE_TOKEN")
    raw = raw.strip()
    if raw.startswith("{"):
        d = json.loads(raw)
        return d["access_token"], d["refresh_token"]
    return raw, None  # обратная совместимость: просто access_token


def _refresh(access, refresh, log):
    """Обновляет пару токенов. Возвращает (access, refresh)."""
    if not refresh:
        return access, refresh
    h = {"User-Agent": UA, "Referer": "https://studio.rutube.ru/",
         "Origin": "https://studio.rutube.ru",
         "Cookie": f"jwt={access}; refreshToken={refresh}"}
    r = requests.post(REFRESH_URL, headers=h, timeout=30)
    if r.status_code not in (200, 201):
        log(f"RuTube: refresh не удался ({r.status_code}), "
            "работаю со старым токеном")
        return access, refresh
    d = r.json()
    pair = {"access_token": d["access_token"],
            "refresh_token": d["refresh_token"]}
    try:
        gh_secret.set_secret("RUTUBE_TOKEN", json.dumps(pair), log=log)
    except Exception as e:
        log(f"RuTube: секрет не обновился ({e}) — не критично")
    return pair["access_token"], pair["refresh_token"]


def upload(video_url, meta, max_attempts=4, log=print):
    """Ставит видео в очередь на обработку. Возвращает id видео."""
    access, refresh = _load_creds()
    access, refresh = _refresh(access, refresh, log)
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
                              headers={"Authorization": f"Bearer {access}",
                                       "User-Agent": UA})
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
