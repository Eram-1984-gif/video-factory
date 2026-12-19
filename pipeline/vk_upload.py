# -*- coding: utf-8 -*-
"""Загрузка на VK Видео (видео + клипы).
Креды — секрет VK_TOKEN (JSON: access_token, refresh_token, client_id,
client_secret, device_id, state).
Refresh-токен VK РОТИРУЕТСЯ при каждом обновлении — новую пару сохраняем
обратно в GitHub Secret через pipeline.gh_secret (нужен секрет GH_PAT)."""
import json
import os
import time

import requests

API = "https://api.vk.com/method"
VER = "5.199"


def _token(log=print):
    from pipeline import gh_secret
    raw = os.environ.get("VK_TOKEN")
    if not raw:
        raise RuntimeError("Не задан секрет VK_TOKEN")
    t = json.loads(raw)
    r = requests.post("https://id.vk.com/oauth2/auth", data={
        "grant_type": "refresh_token",
        "refresh_token": t["refresh_token"],
        "client_id": t["client_id"],
        "client_secret": t["client_secret"],
        "device_id": t["device_id"],
        "state": t["state"],
    }, timeout=30)
    d = r.json()
    if "access_token" not in d:
        raise RuntimeError(f"VK: не удалось обновить токен: {d}")
    t["access_token"] = d["access_token"]
    t["refresh_token"] = d["refresh_token"]
    try:
        gh_secret.set_secret("VK_TOKEN", json.dumps(t, ensure_ascii=False),
                             log=log)
    except Exception as e:
        log(f"VK: ротированный токен не сохранился в секреты ({e})")
    return t["access_token"]


def upload(video_path, meta, group_id, max_attempts=4, log=print):
    """Публикует видео на стену сообщества group_id. Возвращает ссылку."""
    token = _token(log)
    desc = (meta["description"] + "\n\n" + meta.get("hashtags", ""))[:5000]
    last = None
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.post(f"{API}/video.save", data={
                "access_token": token, "v": VER,
                "group_id": group_id, "wallpost": 1,
                "name": meta["title"][:128], "description": desc,
            }, timeout=30).json()
            if "error" in r:
                raise RuntimeError(f"video.save: {r['error']}")
            up = r["response"]["upload_url"]
            with open(video_path, "rb") as f:
                u = requests.post(up, files={
                    "video_file": (os.path.basename(video_path), f,
                                   "video/mp4")}, timeout=900)
            u.raise_for_status()
            resp = u.json()
            owner = resp.get("owner_id") or r["response"].get("owner_id")
            vid = resp.get("video_id") or r["response"].get("video_id")
            url = f"https://vk.com/video{owner}_{vid}"
            log(f"VK: опубликовано {url}")
            return url
        except Exception as e:
            last = e
            log(f"VK: попытка {attempt}/{max_attempts} упала ({e}), "
                "пауза 20с...")
            time.sleep(20)
    raise RuntimeError(f"VK: загрузка не удалась после "
                       f"{max_attempts} попыток: {last}")
