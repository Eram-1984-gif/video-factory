# -*- coding: utf-8 -*-
"""Архив готовых роликов в GitHub Release (тег videos).
Нужен для синхронизации на домашний диск в обход блокировок YouTube.
Работает в GitHub Actions: GITHUB_TOKEN и GITHUB_REPOSITORY там уже есть."""
import json, os, time, urllib.error, urllib.parse, urllib.request

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"


def _req(method, url, token, data=None, headers=None):
    h = {"Authorization": f"Bearer {token}",
         "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28",
         "User-Agent": "video-factory"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
    return json.loads(body) if body else {}


def _repo_token():
    repo = os.environ.get("GITHUB_REPOSITORY")
    token = os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        raise RuntimeError("Нет GITHUB_REPOSITORY/GITHUB_TOKEN")
    return repo, token


def _get_release(repo, token):
    """Создаёт архив только после 404; GET безопасно повторяет при временном сбое."""
    url = f"{API}/repos/{repo}/releases/tags/videos"
    for attempt in range(4):
        try:
            return _req("GET", url, token)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                body = json.dumps({"tag_name": "videos", "name": "Видеоархив",
                                   "body": "Копии всех выпущенных роликов всех каналов."
                                   }).encode("utf-8")
                return _req("POST", f"{API}/repos/{repo}/releases", token, data=body)
            if e.code < 500 or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(min(2 ** attempt, 10))
    raise RuntimeError("Недостижимое состояние получения release")


def _daily_asset_exists(channel, day, kind):
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    marker = f"{day}_{channel}_{kind}.json"
    return any(a.get("name") == marker for a in rel.get("assets", []))


def daily_success_exists(channel, day):
    """Проверяет финальный маркер публикации: один успешный выпуск канала в день."""
    return _daily_asset_exists(channel, day, "success")


def daily_pending_exists(channel, day):
    """Незавершённый выпуск блокирует слепой повтор после возможной публикации."""
    return _daily_asset_exists(channel, day, "pending")


def read_daily_marker(channel, day, kind="success"):
    """Читает маркер без удаления или изменения исходного результата публикации."""
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    asset_name = f"{day}_{channel}_{kind}.json"
    for asset in rel.get("assets", []):
        if asset.get("name") == asset_name:
            payload = _req("GET", asset["browser_download_url"], token)
            if not isinstance(payload, dict):
                raise RuntimeError(f"Маркер {asset_name} не является JSON-объектом")
            return payload
    return None


def long_recovery_exists(channel, day, kind="success"):
    """Отдельный реестр восстановления не изменяет daily success/pending."""
    return _daily_asset_exists(channel, day, f"long_recovery_{kind}")


def upload_text_asset(text, asset_name, log=print):
    """Небольшой JSON/TXT-маркер в том же архиве, что и видео."""
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    for a in rel.get("assets", []):
        if a["name"] == asset_name:
            _req("DELETE", f"{API}/repos/{repo}/releases/assets/{a['id']}", token)
    url = (f"{UPLOADS}/repos/{repo}/releases/{rel['id']}/assets"
           f"?name={urllib.parse.quote(asset_name)}")
    _req("POST", url, token, data=text.encode("utf-8"),
         headers={"Content-Type": "application/json"})
    log(f"Архив GitHub: сохранён маркер {asset_name}")


def mark_daily_pending(channel, day, topic_id, log=print):
    """До первой публикации оставляет в release доказательство незавершённого выпуска."""
    payload = {
        "schema_version": 1,
        "content_id": f"{day}:{channel}:{topic_id}",
        "channel": channel,
        "day": day,
        "topic_id": topic_id,
        "status": "pending",
    }
    upload_text_asset(json.dumps(payload, ensure_ascii=False, indent=2),
                      f"{day}_{channel}_pending.json", log=log)


def clear_daily_pending(channel, day, log=print):
    """Снимает pending только после успешной записи финального маркера."""
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    asset_name = f"{day}_{channel}_pending.json"
    for asset in rel.get("assets", []):
        if asset.get("name") == asset_name:
            _req("DELETE", f"{API}/repos/{repo}/releases/assets/{asset['id']}", token)
            log(f"Архив GitHub: снят маркер {asset_name}")


def mark_long_recovery_pending(channel, day, topic_id, log=print):
    """Pending только для длинной версии; исходные маркеры Shorts не трогаются."""
    payload = {
        "schema_version": 1,
        "content_id": f"{day}:{channel}:{topic_id}",
        "channel": channel,
        "day": day,
        "topic_id": topic_id,
        "scope": "long_only",
        "status": "pending",
    }
    upload_text_asset(json.dumps(payload, ensure_ascii=False, indent=2),
                      f"{day}_{channel}_long_recovery_pending.json", log=log)


def clear_long_recovery_pending(channel, day, log=print):
    """Снимается только pending восстановления после записи его результата."""
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    asset_name = f"{day}_{channel}_long_recovery_pending.json"
    for asset in rel.get("assets", []):
        if asset.get("name") == asset_name:
            _req("DELETE", f"{API}/repos/{repo}/releases/assets/{asset['id']}", token)
            log(f"Архив GitHub: снят маркер {asset_name}")


def mark_long_recovery_success(channel, day, topic_id, urls, platforms=None,
                               errors=None, log=print):
    """Фиксирует отдельный результат long_only, сохраняя исходный partial-маркер."""
    failures = errors or {}
    payload = {
        "schema_version": 1,
        "content_id": f"{day}:{channel}:{topic_id}",
        "channel": channel,
        "day": day,
        "topic_id": topic_id,
        "scope": "long_only",
        "urls": urls,
        "platforms": platforms or {},
        "errors": failures,
        "status": "partial" if failures else "success",
    }
    upload_text_asset(json.dumps(payload, ensure_ascii=False, indent=2),
                      f"{day}_{channel}_long_recovery_success.json", log=log)


def mark_daily_success(channel, day, topic_id, urls, platforms=None, errors=None, log=print):
    """Фиксирует обработанный выпуск и фактический результат каждой площадки."""
    failures = errors or {}
    payload = {
        "schema_version": 1,
        "content_id": f"{day}:{channel}:{topic_id}",
        "channel": channel,
        "day": day,
        "topic_id": topic_id,
        "urls": urls,
        "platforms": platforms or {},
        "errors": failures,
        "status": "partial" if failures else "success",
    }
    upload_text_asset(json.dumps(payload, ensure_ascii=False, indent=2),
                      f"{day}_{channel}_success.json", log=log)


def upload_asset(mp4_path, asset_name, log=print):
    """Загружает mp4 в релиз 'videos' (одноимённый ассет заменяется)."""
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    for a in rel.get("assets", []):
        if a["name"] == asset_name:
            _req("DELETE", f"{API}/repos/{repo}/releases/assets/{a['id']}", token)
    url = (f"{UPLOADS}/repos/{repo}/releases/{rel['id']}/assets"
           f"?name={urllib.parse.quote(asset_name)}")
    with open(mp4_path, "rb") as f:
        data = f.read()
    _req("POST", url, token, data=data,
         headers={"Content-Type": "video/mp4"})
    log(f"Архив GitHub: загружен {asset_name}")
    return (f"https://github.com/{repo}/releases/download/videos/"
            f"{urllib.parse.quote(asset_name)}")
