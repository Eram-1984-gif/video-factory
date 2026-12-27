# -*- coding: utf-8 -*-
"""Загрузка на YouTube. Креды — из переменных окружения (GitHub Secrets)."""
import json, os, time

SCOPES = ["https://www.googleapis.com/auth/youtube"]


def get_service(token_env):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    token_json = os.environ.get(token_env)
    if not token_json:
        raise RuntimeError(f"Не задан секрет {token_env}")
    creds = Credentials.from_authorized_user_info(json.loads(token_json), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            from google.auth.exceptions import RefreshError
            try:
                creds.refresh(Request())
            except RefreshError as e:
                if "invalid_grant" in str(e):
                    raise RuntimeError(
                        f"Токен {token_env} отозван или окончательно истёк (invalid_grant). "
                        "Повторный запуск не поможет: перевыпустите токен локально "
                        "и обновите одноимённый секрет GitHub") from e
                raise
        else:
            raise RuntimeError(f"Токен {token_env} протух и не обновляется — "
                               "нужно перевыпустить локально и обновить секрет")
    return build("youtube", "v3", credentials=creds)


def upload(video_path, meta, token_env, category_id, extra_tags=(),
           max_attempts=5, log=print):
    from googleapiclient.http import MediaFileUpload
    title = meta["title"][:100]
    desc = meta["description"] + "\n\n" + meta.get("hashtags", "")
    tags = list(dict.fromkeys(list(meta.get("tags", [])) + list(extra_tags)))
    body = {
        "snippet": {"title": title, "description": desc, "tags": tags,
                    "categoryId": category_id, "defaultLanguage": "ru"},
        "status": {"privacyStatus": "public",
                   "madeForKids": False,
                   "selfDeclaredMadeForKids": False},
    }
    yt = get_service(token_env)
    last = None
    for attempt in range(1, max_attempts + 1):
        try:
            media = MediaFileUpload(video_path, chunksize=8 * 1024 * 1024,
                                    resumable=True)
            req = yt.videos().insert(part="snippet,status", body=body,
                                     media_body=media)
            resp = None
            while resp is None:
                _, resp = req.next_chunk()
            log(f"ОПУБЛИКОВАНО: https://youtu.be/{resp['id']}")
            return resp["id"]
        except Exception as e:
            last = e
            log(f"Загрузка: попытка {attempt}/{max_attempts} упала "
                f"({type(e).__name__}), пауза 20с...")
            time.sleep(20)
    raise RuntimeError(f"Загрузка не удалась после {max_attempts} попыток: {last}")
