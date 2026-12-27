# -*- coding: utf-8 -*-
"""Локальный перевыпуск YouTube OAuth token.json без отправки секретов в чат.
Запуск: python tools/youtube_auth.py client_secret.json token_facts.json
В браузере нужно выбрать Google-аккаунт соответствующего канала."""
import argparse
import json
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube"]


def main():
    parser = argparse.ArgumentParser(description="Перевыпуск refresh token для YouTube-канала")
    parser.add_argument("client_secret", help="Путь к client_secret.json OAuth Desktop Client")
    parser.add_argument("output", help="Куда сохранить новый token.json")
    parser.add_argument("--port", type=int, default=0, help="Локальный порт; 0 — свободный автоматически")
    args = parser.parse_args()

    flow = InstalledAppFlow.from_client_secrets_file(args.client_secret, SCOPES)
    credentials = flow.run_local_server(
        host="127.0.0.1",
        port=args.port,
        open_browser=True,
        access_type="offline",
        prompt="consent",
    )
    payload = json.loads(credentials.to_json())
    if not payload.get("refresh_token"):
        raise RuntimeError("Google не выдал refresh_token. Повторите авторизацию с prompt=consent.")

    output = Path(args.output)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(output)
    print(f"Готово: {output}")
    print("В браузере был выбран один канал. Не отправляйте файл в чат и не коммитьте его.")
    print("Обновите соответствующий секрет YT_TOKEN_* всем содержимым этого файла.")


if __name__ == "__main__":
    main()
