# -*- coding: utf-8 -*-
"""Сценарий и SEO-метаданные через Gemini REST API.
Ключ из переменной окружения GEMINI_KEY."""
import json, os, urllib.request

MODEL = "gemini-flash-lite-latest"


def _call(prompt, json_mode=False, tries=3):
    import time
    key = os.environ.get("GEMINI_KEY")
    if not key:
        raise RuntimeError("Не задан GEMINI_KEY")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{MODEL}:generateContent?key={key}")
    cfg = {"responseMimeType": "application/json"} if json_mode else {}
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": cfg}).encode("utf-8")
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            return payload["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            last = e
            time.sleep(10)
    raise RuntimeError(f"Gemini недоступен: {last}")


def make_script(subject, style, kind="shorts"):
    """Текст озвучки. shorts ≈ 50-55 сек, long ≈ 2,5-3 мин."""
    if kind == "shorts":
        words, seconds, min_words = "110-120 слов", "50-55 секунд", 60
    else:
        words, seconds, min_words = "250-280 слов", "около 3 минут", 180
    prompt = (
        f"{style}\n"
        f"Тема видео: «{subject}».\n"
        f"Напиши текст для диктора: {words} (хронометраж {seconds}).\n"
        "Правила: разговорный живой русский язык; сразу интрига в первом предложении; "
        "без приветствий и «в этом видео»; без markdown, цифр пиши словами где уместно; "
        "только чистый текст озвучки, без пояснений и заголовков.")
    best = ""
    for _ in range(3):  # Gemini иногда отвечает парой слов — переспрашиваем
        text = _call(prompt).strip()
        for junk in ("```", "**", "##"):
            text = text.replace(junk, "")
        text = text.strip()
        if len(text.split()) > len(best.split()):
            best = text
        if len(text.split()) >= min_words:
            return text
    if best:
        return best
    raise RuntimeError("Gemini не смог написать сценарий")


def make_visual_queries(subject, log=print):
    """Английские поисковые фразы и обязательные теги для стоковых клипов
    СТРОГО по теме ролика (осьминоги → octopus, а не 'wildlife')."""
    prompt = (
        f"Тема русскоязычного видео: «{subject}».\n"
        "Нужно подобрать видеоклипы на стоке Pixabay строго про главный объект "
        "темы (конкретное животное/объект, а не общая категория). "
        "Ответь строго JSON без markdown:\n"
        '{"queries": ["3-5 английских поисковых фраз из 1-3 слов про главный '
        'объект темы"], "must_tags": ["1-3 главных английских существительных '
        'в единственном числе, которые обязаны быть в тегах подходящего клипа"]}\n'
        "Пример для темы про осьминогов: "
        '{"queries": ["octopus", "octopus underwater", "octopus tentacles"], '
        '"must_tags": ["octopus"]}\n'
        "Пример для темы про кошек: "
        '{"queries": ["cat", "funny cat", "kitten playing"], '
        '"must_tags": ["cat", "kitten"]}')
    try:
        data = json.loads(_call(prompt, json_mode=True))
        qs = [q.strip() for q in data.get("queries", [])
              if isinstance(q, str) and q.strip()]
        ts = [t.strip().lower() for t in data.get("must_tags", [])
              if isinstance(t, str) and t.strip()]
        if qs and ts:
            return qs[:5], ts[:3]
    except Exception as e:
        log(f"Gemini визуальные запросы не удались: {e}")
    return [], []


def make_metadata(subject, channel_name, style_desc, fallback):
    """JSON: title/description/hashtags/tags. При сбое — fallback-шаблон."""
    prompt = (
        f"Ты — SMM-специалист YouTube-канала {style_desc} «{channel_name}». "
        f"Тема ролика: «{subject}». Придумай:\n"
        "1) title — цепляющее название на русском до 70 символов с 1-2 эмодзи, "
        "без кликбейт-вранья;\n"
        "2) description — 2-3 коротких абзаца на русском: интрига, что узнает "
        f"зритель, призыв подписаться на «{channel_name}»;\n"
        "3) hashtags — ровно 12 хештегов на русском и английском через пробел, "
        "первые 3 самые важные;\n"
        "4) tags — 10 поисковых тегов списком.\n"
        "Ответь строго JSON без markdown: "
        '{"title":..., "description":..., "hashtags":..., "tags":[...]}')
    try:
        meta = json.loads(_call(prompt, json_mode=True))
        assert meta.get("title") and meta.get("description")
        return meta
    except Exception:
        return fallback(subject)
