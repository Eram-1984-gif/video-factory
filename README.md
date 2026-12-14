# Video Factory — облачный конвейер шортсов

Два YouTube-канала на автопилоте через GitHub Actions. Компьютер может быть выключен.

## Каналы

| Канал | Workflow | Расписание (МСК) | Что выходит |
|---|---|---|---|
| Весёлая Полянка | `daily_funny.yml` | 14:00 | Shorts про смешных животных |
| Интересно Знать! | `daily_facts.yml` | 15:00 | Shorts + длинная версия 16:9 |

## Как работает один запуск

1. Берёт неиспользованную тему из `channels/*_topics.json` (у Полянки перед этим скаут смотрит тренды YouTube)
2. Gemini пишет текст озвучки + SEO (название, описание, хештеги)
3. edge-tts озвучивает и делает субтитры слово-за-словом
4. Pixabay: клипы с проверкой тегов и яркости (тёмные отбраковываются)
5. ffmpeg склеивает, жжёт субтитры, нормализует звук
6. Загрузка на YouTube (public), ролик в артефактах 7 дней
7. Обновлённый банк тем коммитится обратно в репозиторий

## Настройка секретов (один раз)

Репозиторий → **Settings → Secrets and variables → Actions → New repository secret**:

| Секрет | Что вставить |
|---|---|
| `GEMINI_KEY` | ключ Google AI Studio |
| `PIXABAY_KEY` | ключ Pixabay API |
| `YT_CLIENT_SECRET` | всё содержимое `client_secret.json` |
| `YT_TOKEN_FUNNY` | всё содержимое `token.json` (канал Полянки) |
| `YT_TOKEN_FACTS` | всё содержимое `token_facts.json` (канал фактов) |

## Ручной запуск

Actions → выбрать workflow → **Run workflow**.

## Банк тем

Темы в `channels/funny_topics.json` и `channels/facts_topics.json`. Когда кончатся — добавить новые прямо через веб-интерфейс GitHub.
