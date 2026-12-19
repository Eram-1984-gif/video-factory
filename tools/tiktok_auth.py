# -*- coding: utf-8 -*-
"""OAuth TikTok: токен для отправки черновиков (scope video.upload).
Запуск: python tools/tiktok_auth.py <client_key> <client_secret>"""
import http.server
import json
import os
import secrets
import sys
import base64
import hashlib
import urllib.parse
import webbrowser

import requests

PORT = 8094
REDIRECT = f"http://localhost:{PORT}/"

ENV = sys.argv[3] if len(sys.argv) > 3 else "sandbox"
if ENV == "sandbox":
    AUTH_URL = "https://sandbox.tiktok.com/v2/auth/authorize/"
    TOKEN_URL = "https://open-sandbox.tiktokapis.com/v2/oauth/token/"
else:
    AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
    TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"


def main():
    client_key, client_secret = sys.argv[1], sys.argv[2]
    state = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_key": client_key, "response_type": "code",
        "scope": "user.info.basic,video.upload",
        "redirect_uri": REDIRECT, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    print("Если браузер сам не открылся — перейди по ссылке:\n" + url)
    webbrowser.open(url)

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            print("Получен ответ:", dict(q), flush=True)
            self.server.hit = q
            self.send_response(200)
            self.end_headers()
            msg = "Ошибка: " + str(q) if "error" in q else \
                "Готово, вкладку можно закрыть."
            self.wfile.write(msg.encode("utf-8"))

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", PORT), H)
    srv.hit = None
    while srv.hit is None or ("code" not in srv.hit
                              and "error" not in srv.hit):
        srv.handle_request()
    if "error" in srv.hit:
        sys.exit(f"ТикТок вернул ошибку: {srv.hit}")
    code = srv.hit["code"][0]

    d = requests.post(TOKEN_URL, data={
        "client_key": client_key, "client_secret": client_secret,
        "code": code, "grant_type": "authorization_code",
        "redirect_uri": REDIRECT, "code_verifier": verifier},
        timeout=30).json()
    if "access_token" not in d:
        sys.exit(f"Ошибка обмена кода: {d}")

    token = {
        "access_token": d["access_token"],
        "refresh_token": d["refresh_token"],
        "client_key": client_key, "client_secret": client_secret,
        "env": ENV,
    }
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "tiktok_token.json")
    json.dump(token, open(out, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(f"Токен сохранён: {out}")


main()
