# -*- coding: utf-8 -*-
"""Обновление GitHub Actions-секрета репозитория.
Нужно для ротируемых токенов (VK меняет refresh_token при каждом обновлении).
Работает в CI: секрет GH_PAT + переменная GITHUB_REPOSITORY."""
import base64
import json
import os
import urllib.request

API = "https://api.github.com"


def _req(method, url, pat, data=None):
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {pat}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "video-factory",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
    return json.loads(body) if body else {}


def set_secret(name, value, log=print):
    pat = os.environ.get("GH_PAT")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not pat or not repo:
        raise RuntimeError("Нет GH_PAT/GITHUB_REPOSITORY — секрет не обновить")
    from nacl import encoding, public
    key = _req("GET", f"{API}/repos/{repo}/actions/secrets/public-key", pat)
    box = public.SealedBox(
        public.PublicKey(key["key"].encode(), encoding.Base64Encoder()))
    enc = base64.b64encode(box.encrypt(value.encode("utf-8"))).decode()
    body = json.dumps({"encrypted_value": enc,
                       "key_id": key["key_id"]}).encode("utf-8")
    _req("PUT", f"{API}/repos/{repo}/actions/secrets/{name}", pat, data=body)
    log(f"Секрет {name} обновлён")
