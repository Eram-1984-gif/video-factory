# -*- coding: utf-8 -*-
"""Оркестратор дневной публикации. Запуск:
   python -m pipeline.run_daily funny          — Полянка (Shorts + 16:9)
   python -m pipeline.run_daily facts          — Интересно Знать (Shorts + 16:9)
   флаги: --dry (тема), --test (рендер без загрузки и без отметки),
          --no-long (пропустить длинную версию), --force (разрешить повтор за день)"""
import argparse, datetime, json, os, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
MSK = datetime.timezone(datetime.timedelta(hours=3))

from pipeline import gemini, gh_release, render, stock_fetch, tts, trend_scout, youtube


def write_json_atomic(path, data):
    """Не оставляет повреждённый topics/metadata JSON при дисковом сбое."""
    directory = os.path.dirname(path)
    fd, temporary = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


CHANNELS = {
    "funny": {
        "name": "Весёлая Полянка",
        "topics": os.path.join(ROOT, "channels", "funny_topics.json"),
        "token_env": "YT_TOKEN_FUNNY",
        "category_id": "23",
        "long": True,
        "scout": True,
        "vk_group": None,      # id сообщества VK — заполним после создания
        "rutube": True,
        "strict_topic_visuals": True,
        "script_style": (
            "Ты — сценарист юмористического канала про животных. Пиши весело, "
            "с лёгкой иронией, факты подавай как забавные открытия."),
        "style_desc": "юмористического, про животных,",
        "fallback_tags": ["смешные животные", "приколы с животными",
                          "funny animals", "юмор", "животные", "питомцы",
                          "веселая полянка"],
        "fallback_meta": lambda s: {
            "title": s + " 😹",
            "description": (f"{s} — смотри до конца, будет смешно!\n\n"
                            "Подписывайся на «Весёлую Полянку» — новые приколы "
                            "про животных каждый день."),
            "hashtags": "#животные #приколы #смешныеживотные #коты #юмор #funnyanimals",
            "tags": []},
        "terms": {
            "cats": "funny cats, cats playing, cute kitten, cat jumping, cat sleeping",
            "dogs": "funny dogs, dog playing, cute puppy, husky dog, happy dog",
            "rodents": "hamster eating, cute hamster, guinea pig, ferret playing, pet rat",
            "birds": "funny parrot, parrot talking, owl close up, penguin, duck",
            "wild": "raccoon, otter playing, panda, red fox, capybara, squirrel, hedgehog, meerkat",
            "farm": "funny goat, pig farm, horse, cow meadow, chicken"},
        "tags": {
            "cats": ["cat", "kitten"],
            "dogs": ["dog", "puppy"],
            "rodents": ["hamster", "guinea pig", "ferret", "rat", "mouse"],
            "birds": ["parrot", "owl", "penguin", "duck", "crow", "bird"],
            "wild": ["raccoon", "otter", "panda", "fox", "capybara", "squirrel",
                     "hedgehog", "meerkat", "sloth", "koala", "seal", "octopus"],
            "farm": ["goat", "pig", "horse", "cow", "chicken"]},
    },
    "facts": {
        "name": "Интересно Знать!",
        "topics": os.path.join(ROOT, "channels", "facts_topics.json"),
        "token_env": "YT_TOKEN_FACTS",
        "category_id": "27",
        "long": True,
        "scout": False,
        "vk_group": None,
        "rutube": True,
        "strict_topic_visuals": True,
        "script_style": (
            "Ты — сценарист познавательного канала. Пиши увлекательно, "
            "факты точные, подача — как захватывающая история."),
        "style_desc": "познавательного, короткие интересные факты,",
        "fallback_tags": ["интересные факты", "факты", "познавательно",
                          "удивительные факты", "топ фактов", "наука",
                          "интересно знать"],
        "fallback_meta": lambda s: {
            "title": s + " 🤯",
            "description": (f"{s} — смотри до конца, последний факт удивит!\n\n"
                            "Подписывайся на «Интересно Знать!» — новые факты "
                            "каждый день."),
            "hashtags": "#факты #интересно #познавательно #топфакты #наука #удивительно",
            "tags": []},
        "terms": {
            "animals": "wildlife, wild animals, animal close up, nature, animal world",
            "space": "space, galaxy, nebula, planet earth from space, stars, astronaut",
            "science": "science laboratory, microscope, human brain, dna, physics experiment",
            "money": "money, coins, business, shopping, finance, city life",
            "history": "ancient history, old castle, museum artifacts, vintage, historical"},
        "tags": {
            "animals": ["animal", "wildlife", "insect", "bird", "fish", "mammal"],
            "space": ["space", "galaxy", "star", "planet", "nebula", "universe",
                      "astronaut", "moon"],
            "science": ["science", "laboratory", "microscope", "brain", "dna",
                        "research", "chemistry", "physics"],
            "money": ["money", "coin", "business", "finance", "shopping"],
            "history": ["history", "ancient", "castle", "museum", "vintage",
                        "historical", "monument"]},
    },
    "movies": {
        "name": "Фильм за минуту",
        "topics": os.path.join(ROOT, "channels", "movies_topics.json"),
        "token_env": "YT_TOKEN_MOVIES",
        "category_id": "1",
        "long": True,
        "scout": True,
        "vk_group": None,
        "rutube": True,
        "strict_topic_visuals": True,
        "script_style": (
            "Ты — сценарист кино-канала. Пиши динамично и живо. "
            "Первая фраза — сильный крючок, интрига с первых секунд. "
            "Удерживай внимание: каждый абзац заканчивай микро-интригой. "
            "Самый сильный факт оставь напоследок и пообещай его в начале."),
        "style_desc": "кино, факты о фильмах и подборки что посмотреть,",
        "fallback_tags": ["кино", "фильмы", "кинофакты", "что посмотреть",
                          "фильмы 2026", "фильм за минуту", "подборка фильмов"],
        "fallback_meta": lambda s: {
            "title": s + " 🎬",
            "description": (f"{s} — смотри до конца, последнее удивит!\n\n"
                            "Подписывайся на «Фильм за минуту» — кино-факты и "
                            "подборки каждый день."),
            "hashtags": "#кино #фильмы #кинофакты #чтопосмотреть #подборка #фильмзаминуту",
            "tags": []},
        "terms": {
            "facts": "film set, movie camera, clapperboard, cinema, film reel",
            "horror": "dark forest fog, abandoned house, candle dark, night scary, horror atmosphere",
            "scifi": "futuristic city, space station, neon lights, robot, cyberpunk",
            "classic": "vintage film, old cinema, retro projector, film noir, classic hollywood",
            "new": "movie theater, cinema seats, red carpet, film premiere, popcorn",
            "watchlist": "home cinema, watching tv cozy, popcorn movie night, sofa evening"},
        "tags": {
            "facts": ["film", "cinema", "movie", "camera", "clapperboard"],
            "horror": ["dark", "fog", "forest", "candle", "night", "horror"],
            "scifi": ["futuristic", "space", "neon", "robot", "cyberpunk", "sci-fi"],
            "classic": ["vintage", "cinema", "retro", "projector", "film"],
            "new": ["cinema", "theater", "premiere", "popcorn", "movie"],
            "watchlist": ["cinema", "tv", "popcorn", "sofa", "movie", "evening"]},
    },
}


def log(msg):
    print(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def _topic_pool(ch, topic, need, mats_dir, aspect, log, visual=None):
    """Тематический пул клипов для добора сцен и запасного монтажа.
    В strict-режиме запрещено добирать посторонние объекты из общей категории."""
    mats = []
    if visual is None:
        visual = gemini.make_visual_queries(topic["subject"], log=log)
    qs, must = visual
    if qs and must:
        log(f"Визуал по теме: {qs} | обязательные теги: {must}")
        try:
            mats = stock_fetch.fetch_clips(qs, must, need, mats_dir,
                                           aspect=aspect, log=log)
        except Exception as e:
            log(f"Строгий подбор не дал клипов: {e}")
            mats = []
    elif ch.get("strict_topic_visuals"):
        log("Главный объект не определён; продолжаю с посценовыми запросами, "
            "категорией и дополнительными источниками")
    if len(mats) < 4 and ch.get("strict_topic_visuals") and must:
        log(f"Клипов строго по теме мало ({len(mats)}); посторонние объекты не используются")
        return mats
    if len(mats) < 4:
        terms = ch["terms"].get(topic["category"], "")
        tag_words = ch["tags"].get(topic["category"], [])
        log(f"Тематических клипов мало ({len(mats)}), добираю категорией...")
        try:
            extra = stock_fetch.fetch_clips(
                [t.strip() for t in terms.split(",")], tag_words,
                need, mats_dir, aspect=aspect, log=log)
            seen = {os.path.basename(m) for m in mats}
            mats += [m for m in extra if os.path.basename(m) not in seen]
        except Exception as e:
            if not mats:
                raise
            log(f"Добор не удался, собираю из тематических: {e}")
    return mats


def make_video(ch, topic, kind, work_dir):
    """Сценарий → озвучка → клипы → рендер. Возвращает путь к mp4.
    Приоритет — посценовый визуал: клип совпадает с тем, что говорит диктор."""
    aspect = "9:16" if kind == "shorts" else "16:9"
    script = gemini.make_script(topic["subject"], ch["script_style"], kind)
    log(f"Сценарий {kind}: {len(script.split())} слов")
    audio = os.path.join(work_dir, f"voice_{kind}.mp3")
    srt = os.path.join(work_dir, f"subs_{kind}.srt")
    tts.synthesize(script, audio, srt, log=log)
    audio_dur = stock_fetch.clip_duration(audio)
    if audio_dur <= 1:
        raise RuntimeError(f"Не удалось определить длительность озвучки ({audio})")
    need = audio_dur + 3
    mats_dir = os.path.join(work_dir, f"mats_{kind}")
    out = os.path.join(work_dir, f"final_{kind}.mp4")

    # Если главный объект определён, он обязателен в каждой сцене. Если Gemini
    # не ответил, продолжаем по посценовым тегам и всем доступным источникам.
    visual = None
    if ch.get("strict_topic_visuals"):
        visual = gemini.make_visual_queries(topic["subject"], log=log)
        if not visual[0] or not visual[1]:
            log("Главный объект не зафиксирован; генерация продолжается "
                "по тегам сцен и через запасные сервисы")
            visual = ([], [])
        else:
            # Первый тег — конкретный главный объект. Общие movie/space/animal
            # не дают права подставлять произвольный кадр в каждую сцену.
            visual = (visual[0], stock_fetch.specific_subject_tags(visual[1][:1]))

    # Отсутствующий кадр становится короткой инфографикой, но большая часть
    # ролика обязана состоять из реальных подходящих клипов или фотографий.
    scene_plan = gemini.make_scene_plan(script, audio_dur, log=log)
    if not scene_plan:
        raise RuntimeError(
            "Визуальная проверка не пройдена: план сцен недоступен; "
            "ролик из одной общей текстовой карточки не создаётся")
    used_ids = set()
    # Сцены без точного совпадения получают второй шанс: повторный поиск
    # по главному объекту темы (visual), прежде чем место займёт инфографика.
    scene_clips = [stock_fetch.fetch_scene_clip(
        sc, mats_dir, used_ids, aspect=aspect, log=log,
        required_tags=visual[1] if visual and visual[1] else None,
        fallback=visual if visual and visual[0] else None)
        for sc in scene_plan]
    real = sum(1 for c in scene_clips if c)
    min_real = (len(scene_plan) + 1) // 2
    if real < min_real:
        raise RuntimeError(
            f"Визуальная проверка не пройдена: подходящих материалов {real}/"
            f"{len(scene_plan)}, минимально необходимо {min_real}; публикация остановлена")
    for i, (clip, sc) in enumerate(zip(scene_clips, scene_plan)):
        if not clip:
            scene_clips[i] = stock_fetch.make_scene_card(
                sc, mats_dir, aspect=aspect, index=i,
                total=len(scene_plan), infographic=True)
    log(f"Посценово: {real}/{len(scene_plan)} совпадений, "
        f"инфографических карточек: {len(scene_plan) - real}")
    plans = [([c], sc["duration"])
             for c, sc in zip(scene_clips, scene_plan)]
    render.render_scenes(plans, audio, srt, out, aspect=aspect,
                         audio_duration=audio_dur, log=log)
    return out


def publish_extra(path, meta, kind, ch, stamp, topic, log=print):
    """Независимая публикация в архив, VK, RuTube, TikTok и Telegram.
    Возвращает (результаты, ошибки): сбой одной площадки не мешает остальным."""
    platforms, errors = {}, {}
    asset_url = None
    if os.environ.get("GITHUB_TOKEN"):
        try:
            from pipeline import gh_release
            asset_url = gh_release.upload_asset(
                path, f"{stamp}_{topic['id']}_{kind}.mp4", log=log)
            platforms[f"github_{kind}"] = asset_url
            # Текст с тегами для ручной публикации черновика в TikTok —
            # домашняя синхронизация заберёт его вместе с видео
            caption = (meta["title"] + "\n\n" + meta["description"]
                       + "\n\n" + meta.get("hashtags", ""))
            cap = os.path.join(os.path.dirname(path),
                               f"caption_{kind}.txt")
            with open(cap, "w", encoding="utf-8") as f:
                f.write(caption)
            gh_release.upload_asset(
                cap, f"{stamp}_{topic['id']}_{kind}_caption.txt", log=log)
        except Exception as e:
            errors[f"github_{kind}"] = str(e)[:700]
            log(f"Архив GitHub ({kind}): {e}")
    if ch.get("vk_group") and os.environ.get("VK_TOKEN"):
        try:
            from pipeline import vk_upload
            result = vk_upload.upload(path, meta, ch["vk_group"], log=log)
            platforms[f"vk_{kind}"] = result or "ok"
        except Exception as e:
            errors[f"vk_{kind}"] = str(e)[:700]
            log(f"VK ({kind}): {e}")
    if ch.get("rutube") and os.environ.get("RUTUBE_TOKEN"):
        if asset_url:
            try:
                from pipeline import rutube_upload
                result = rutube_upload.upload(asset_url, meta, log=log)
                platforms[f"rutube_{kind}"] = result or "ok"
            except Exception as e:
                errors[f"rutube_{kind}"] = str(e)[:700]
                log(f"RuTube ({kind}): {e}")
        else:
            errors[f"rutube_{kind}"] = "Нет ссылки на архив GitHub для загрузки"
            log(f"RuTube ({kind}): пропущен, потому что архив GitHub недоступен")
    if kind == "shorts" and os.environ.get("TIKTOK_TOKEN"):
        try:
            from pipeline import tiktok_upload
            result = tiktok_upload.upload_draft(path, log=log)
            platforms["tiktok_shorts"] = result or "ok"
        except Exception as e:
            errors["tiktok_shorts"] = str(e)[:700]
            log(f"TikTok ({kind}): {e}")
    if os.environ.get("TG_BOT_TOKEN") and os.environ.get("TG_CHAT_ID"):
        try:
            from pipeline import telegram_notify
            result = telegram_notify.send_info(kind, meta, log=log)
            platforms[f"telegram_{kind}"] = result or "ok"
        except Exception as e:
            errors[f"telegram_{kind}"] = str(e)[:700]
            log(f"Telegram ({kind}): {e}")
    return platforms, errors


def _publish_version(path, version_meta, kind, ch, stamp, topic, work_dir, log=print):
    """Публикует одну версию и возвращает только её фактические результаты."""
    version_meta = dict(version_meta)
    credits_path = os.path.join(work_dir, f"mats_{kind}", "visual_credits.txt")
    if os.path.exists(credits_path):
        with open(credits_path, encoding="utf-8") as f:
            credits = f.read().strip()
        if credits:
            version_meta["description"] = (
                version_meta.get("description", "")
                + "\n\nИсточники визуальных материалов:\n" + credits[:3000])
    urls, errors = {}, {}
    video_id = None
    try:
        video_id = youtube.upload(
            path, version_meta, ch["token_env"], ch["category_id"],
            extra_tags=ch["fallback_tags"], log=log)
        urls[kind] = f"https://youtu.be/{video_id}"
    except Exception as e:
        errors[f"youtube_{kind}"] = str(e)[:700]
        log(f"YouTube ({kind}): {e}. Продолжаю остальные публикации")
    platforms, failed = publish_extra(
        path, version_meta, kind, ch, stamp, topic, log=log)
    errors.update(failed)
    return video_id, urls, platforms, errors


def is_stale_scheduled_run(now=None, event_name=None):
    """Запоздавший schedule после полуночи МСК не должен занимать новый день."""
    event = os.environ.get("GITHUB_EVENT_NAME") if event_name is None else event_name
    if event != "schedule":
        return False
    current = now or datetime.datetime.now(datetime.timezone.utc)
    return current.astimezone(MSK).date() != current.date()


def recover_missing_long(channel, day, no_long=False):
    """Восстанавливает только отсутствующий long; Shorts повторно не публикуется."""
    ch = CHANNELS[channel]
    if no_long or not ch.get("long"):
        return False
    marker = gh_release.read_daily_marker(channel, day, "success")
    if not marker:
        log(f"{channel}: исходный маркер за {day} не прочитан; восстановление остановлено")
        return False
    errors = marker.get("errors") or {}
    platforms = marker.get("platforms") or {}
    urls = marker.get("urls") or {}
    if "long" not in errors or platforms.get("github_long") or urls.get("long"):
        log(f"{channel}: отсутствующей длинной версии для восстановления нет; "
            "Shorts повторно не создаётся")
        return False
    topic_id = marker.get("topic_id")
    if (marker.get("channel") != channel or marker.get("day") != day
            or not isinstance(topic_id, str) or not topic_id):
        raise RuntimeError("Исходный partial-маркер имеет неверную идентичность выпуска")
    if gh_release.long_recovery_exists(channel, day, "pending"):
        log(f"{channel}: восстановление long за {day} уже осталось в pending; "
            "повтор остановлен до сверки площадок")
        return False
    if gh_release.long_recovery_exists(channel, day, "success"):
        log(f"{channel}: восстановление long за {day} уже выполнялось; "
            "повторная публикация пропущена")
        return False
    with open(ch["topics"], encoding="utf-8") as f:
        data = json.load(f)
    topic = next((item for item in data.get("topics", [])
                  if item.get("id") == topic_id), None)
    if not topic:
        raise RuntimeError(f"Тема {topic_id} из partial-маркера не найдена в банке тем")
    log(f"{channel}: режим long_only — восстанавливаю только длинную версию "
        f"темы {topic_id}; Shorts и его площадки не затрагиваются")
    stamp = f"{datetime.datetime.now():%Y%m%d_%H%M}_long_recovery"
    work_dir = os.path.join(ROOT, "output", f"{stamp}_{topic_id}")
    os.makedirs(work_dir, exist_ok=True)
    meta = gemini.make_metadata(topic["subject"], ch["name"], ch["style_desc"],
                                ch["fallback_meta"])
    meta["hashtags"] = " ".join(
        h for h in meta.get("hashtags", "").split() if h.lower() != "#shorts")
    write_json_atomic(os.path.join(work_dir, "metadata.json"),
                      {"meta": meta, "scope": "long_only", "source_marker": marker})
    full = make_video(ch, topic, "long", work_dir)
    # Повторная проверка после долгой генерации уменьшает риск параллельного дубля.
    if (gh_release.long_recovery_exists(channel, day, "pending")
            or gh_release.long_recovery_exists(channel, day, "success")):
        log(f"{channel}: параллельное восстановление уже отметило результат; "
            "новый long не публикуется")
        return False
    gh_release.mark_long_recovery_pending(channel, day, topic_id, log=log)
    _video_id, new_urls, new_platforms, new_errors = _publish_version(
        full, meta, "long", ch, stamp, topic, work_dir, log=log)
    gh_release.mark_long_recovery_success(
        channel, day, topic_id, new_urls,
        platforms=new_platforms, errors=new_errors, log=log)
    gh_release.clear_long_recovery_pending(channel, day, log=log)
    log(f"{channel}: восстановление long_only завершено; исходный маркер сохранён")
    return True


def run(channel, dry=False, test=False, no_long=False, force=False):
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    day = now_utc.astimezone(MSK).strftime("%Y%m%d")
    if is_stale_scheduled_run(now_utc):
        log(f"{channel}: запоздавший scheduled-запуск пришёл после полуночи МСК; "
            "сборка следующего дня пропущена, чтобы не блокировать точный внешний запуск")
        return
    if not dry and not test and not force:
        # Release — общий независимый реестр для ручного и scheduled-запуска.
        # Если API архива недоступен, лучше остановиться, чем опубликовать дубль.
        if gh_release.daily_success_exists(channel, day):
            if gh_release.daily_pending_exists(channel, day):
                log(f"{channel}: одновременно есть success и pending за {day}; "
                    "восстановление и повтор остановлены до сверки")
                return
            log(f"{channel}: выпуск за {day} уже отмечен; новый Shorts не создаётся, "
                "проверяю только необходимость восстановления long")
            recover_missing_long(channel, day, no_long=no_long)
            return
        if gh_release.daily_pending_exists(channel, day):
            log(f"{channel}: выпуск за {day} остался в pending после прошлого запуска; "
                "автоматический повтор остановлен до сверки площадок")
            return

    ch = CHANNELS[channel]
    with open(ch["topics"], encoding="utf-8") as f:
        data = json.load(f)

    yt = None
    if not dry and not test:
        # YouTube — только одна из площадок. Проверяем доступ заранее для
        # диагностики и подбора трендов, но не останавливаем остальные публикации.
        try:
            yt = youtube.get_service(ch["token_env"])
            log(f"YouTube: доступ {ch['token_env']} проверен до генерации")
        except Exception as e:
            log(f"YouTube: доступ {ch['token_env']} недействителен: {e}. "
                "Продолжаю рендер и публикацию на остальные площадки")
        if ch["scout"] and yt:
            data = trend_scout.reorder_topics(data, yt, log=log)
        elif ch["scout"]:
            log("Подбор трендов YouTube пропущен: использую исходный порядок тем")

    topic = next((t for t in data["topics"] if not t.get("used")), None)
    if not topic:
        log("Банк тем пуст — пора добавить новые!")
        return
    log(f"Тема: [{topic['category']}] {topic['subject']}")
    if dry:
        return

    stamp = f"{datetime.datetime.now():%Y%m%d_%H%M}"
    work_dir = os.path.join(ROOT, "output", f"{stamp}_{topic['id']}")
    os.makedirs(work_dir, exist_ok=True)

    meta = gemini.make_metadata(topic["subject"], ch["name"], ch["style_desc"],
                                ch["fallback_meta"])
    write_json_atomic(os.path.join(work_dir, "metadata.json"), {"meta": meta})
    log(f"Название: {meta['title']}")

    urls, platforms, errors = {}, {}, {}

    def publish_version(path, version_meta, kind):
        """YouTube и остальные площадки изолированы друг от друга."""
        video_id, version_urls, published, failed = _publish_version(
            path, version_meta, kind, ch, stamp, topic, work_dir, log=log)
        urls.update(version_urls)
        platforms.update(published)
        errors.update(failed)
        return video_id

    shorts = make_video(ch, topic, "shorts", work_dir)
    if not test:
        # Pending записывается до первого внешнего POST. Если процесс пропадёт после
        # принятия ролика площадкой, следующий запуск остановится вместо слепого дубля.
        gh_release.mark_daily_pending(channel, day, topic["id"], log=log)
        vid = publish_version(shorts, meta, "shorts")
    else:
        vid = None
        log("ТЕСТОВЫЙ РЕЖИМ: на площадки не загружаем")

    if ch["long"] and not no_long:
        meta_long = dict(meta)
        meta_long["hashtags"] = " ".join(
            h for h in meta.get("hashtags", "").split() if h.lower() != "#shorts")
        try:
            full = make_video(ch, topic, "long", work_dir)
            if not test:
                publish_version(full, meta_long, "long")
        except Exception as e:
            errors["long"] = str(e)[:700]
            log(f"Длинная версия не удалась (шортс уже готов): {e}")

    if not test:
        topic["used"] = True
        topic["used_at"] = f"{datetime.datetime.now():%Y-%m-%d %H:%M}"
        if vid:
            topic["video_id"] = vid
        write_json_atomic(ch["topics"], data)
        # Маркер защищает день от повторной генерации, а status/errors показывают,
        # какие площадки действительно приняли ролик, а какие завершились ошибкой.
        gh_release.mark_daily_success(
            channel, day, topic["id"], urls,
            platforms=platforms, errors=errors, log=log)
        gh_release.clear_daily_pending(channel, day, log=log)
    result = "; ".join(f"{k}: {v}" for k, v in urls.items()) or "без YouTube"
    if errors:
        result += "; ошибки: " + ", ".join(sorted(errors))
    log("Готово: " + (result if not test else "тест"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("channel", choices=list(CHANNELS))
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--no-long", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="намеренно разрешить ещё один выпуск канала в тот же день")
    a = ap.parse_args()
    run(a.channel, dry=a.dry, test=a.test, no_long=a.no_long, force=a.force)


if __name__ == "__main__":
    main()
