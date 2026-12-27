# Video Factory — облачный конвейер шортсов

Три YouTube-канала на автопилоте через GitHub Actions. Компьютер может быть выключен.

## Каналы

| Канал | Workflow | Расписание (МСК) | Что выходит |
|---|---|---|---|
| Весёлая Полянка | `daily_funny.yml` | 14:00 | Shorts + длинная версия 16:9 |
| Интересно Знать! | `daily_facts.yml` | 15:00 | Shorts + длинная версия 16:9 |
| Фильм за минуту | `daily_movies.yml` | 16:00 | Shorts + длинная версия 16:9 |

## Как работает один запуск

1. Берёт неиспользованную тему из `channels/*_topics.json` (у Полянки перед этим скаут смотрит тренды YouTube)
2. Gemini пишет текст озвучки + SEO (название, описание, хештеги)
3. edge-tts озвучивает и делает субтитры слово-за-словом
4. Визуал ищется по очереди: видео Pixabay → фотографии Pixabay, Pexels и Unsplash (при наличии ключей) → Openverse → Wikimedia Commons → WordPress Photo Directory. Теги сцены и главного объекта проверяются для каждого источника; тёмные материалы отбраковываются
5. Фотографии автоматически превращаются в короткие MP4-фрагменты; их авторы и ссылки на источники добавляются в описание публикации
6. ffmpeg склеивает, жжёт субтитры, нормализует звук
7. Загрузка на YouTube (public), ролик в артефактах 7 дней
8. Обновлённый банк тем коммитится обратно в репозиторий

## Настройка секретов (один раз)

Репозиторий → **Settings → Secrets and variables → Actions → New repository secret**:

| Секрет | Что вставить |
|---|---|
| `GEMINI_KEY` | ключ Google AI Studio |
| `PIXABAY_KEY` | ключ Pixabay API |
| `YT_CLIENT_SECRET` | всё содержимое `client_secret.json` |
| `YT_TOKEN_FUNNY` | всё содержимое `token.json` (канал Полянки) |
| `YT_TOKEN_FACTS` | всё содержимое `token_facts.json` (канал фактов) |
| `YT_TOKEN_MOVIES` | всё содержимое `token_movies.json` (кино-канал) |
| `PEXELS_KEY` | необязательный ключ Pexels API — добавляет фотографии Pexels |
| `UNSPLASH_ACCESS_KEY` | необязательный Access Key Unsplash — добавляет фотографии Unsplash |
| `OPENVERSE_TOKEN` | необязательный токен Openverse — повышает лимиты запросов |

Openverse, Wikimedia Commons и WordPress Photo Directory доступны без новых секретов. Необязательные ключи должны быть также переданы в `env` нужных workflow; без этого соответствующий источник просто пропускается.

## Ручной запуск

Actions → выбрать workflow → **Run workflow**.

## Банк тем

Темы в `channels/funny_topics.json`, `channels/facts_topics.json` и `channels/movies_topics.json`. Когда кончатся — добавить новые прямо через веб-интерфейс GitHub.
