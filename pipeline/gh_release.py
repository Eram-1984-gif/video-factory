# -*- coding: utf-8 -*-
"""Архив готовых роликов в GitHub Release (тег videos).
Нужен для синхронизации на домашний диск в обход блокировок YouTube.
Работает в GitHub Actions: GITHUB_TOKEN и GITHUB_REPOSITORY там уже есть."""
import json, os, urllib.parse, urllib.request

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
    try:
        return _req("GET", f"{API}/repos/{repo}/releases/tags/videos", token)
    except Exception:
        body = json.dumps({"tag_name": "videos", "name": "Видеоархив",
                           "body": "Копии всех выпущенных роликов обоих каналов."
                           }).encode("utf-8")
        return _req("POST", f"{API}/repos/{repo}/releases", token, data=body)


def daily_success_exists(channel, day):
    """Проверяет финальный маркер публикации: один успешный выпуск канала в день."""
    repo, token = _repo_token()
    rel = _get_release(repo, token)
    marker = f"{day}_{channel}_success.json"
    return any(a.get("name") == marker for a in rel.get("assets", []))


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


def mark_daily_success(channel, day, topic_id, urls, platforms=None, errors=None, log=print):
    """Фиксирует обработанный выпуск и фактический результат каждой площадки."""
    failures = errors or {}
    payload = {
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
