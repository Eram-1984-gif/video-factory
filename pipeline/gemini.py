# -*- coding: utf-8 -*-
"""Сценарий и SEO-метаданные через Gemini REST API.
Ключ из переменной окружения GEMINI_KEY."""
import json, os, re, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

MODEL = "gemini-flash-lite-latest"
RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}
HIGH_DEMAND_HTTP = {503}
_URL_CONTEXT_OK = True
MAX_SOURCE_URLS = 6
NEWS_CANDIDATES = 8
WIKIPEDIA_CANDIDATES = 4

_LIST_NUMBERS = {
    "один": 1, "одна": 1, "одно": 1, "два": 2, "две": 2, "три": 3,
    "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8,
    "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12,
}

_TOPIC_STOPWORDS = {
    "а", "в", "во", "и", "или", "на", "о", "об", "от", "по", "про",
    "с", "со", "у", "за", "до", "из", "для", "как", "что", "это",
    "они", "она", "оно", "все", "всё", "нет", "да", "же", "бы",
    "вас", "вам", "ваш", "ваша", "ваше", "вашего", "наш", "наша",
    "которые", "которых", "которая", "который", "которое", "если",
    "топ", "факт", "факты", "фактов", "самых", "самые", "самый",
    "интересных", "интересные", "удивительных", "удивительные",
    "невероятных", "невероятные", "ошеломляющих", "странных",
    "смешных", "смешные", "весёлых", "весёлые", "веселых", "веселые",
    "главных", "главные", "лучших", "лучшие", "новый", "нового",
    "год", "года", "против", "почему", "зачем", "сколько", "когда",
    "удивят", "поразят", "изменят", "взгляд", "представление",
    "научное", "научных", "объяснение", "объяснения", "простыми",
    "словами", "действительно", "точно", "трудно", "поверить",
    "the", "of", "and", "in", "on", "for", "to",
}


def _add_search_query(queries, value):
    """Добавляет поисковую формулировку без дублей и пустых строк."""
    value = re.sub(r"\s+", " ", str(value or "")).strip(" ,.:;—–-()«»\"")
    if value and value.casefold() not in {q.casefold() for q in queries}:
        queries.append(value)


def _topic_search_queries(subject):
    """Даёт безопасные варианты поиска: дословную тему и её предметное ядро."""
    text = re.sub(r"\[[^]]+\]", " ", str(subject or ""))
    text = re.sub(r"\s+", " ", text).strip()
    queries = []
    _add_search_query(queries, text)
    if not text:
        return queries
    head = re.split(r"[:—–(]", text, maxsplit=1)[0]
    _add_search_query(queries, head)
    numbers = "|".join(map(re.escape, _LIST_NUMBERS))
    core = re.sub(
        rf"(?<![\w-])(?:\d{{1,2}}|{numbers})(?=\s+[a-zа-яё])", " ",
        text, flags=re.IGNORECASE)
    keywords = []
    for word in re.findall(r"[a-zа-яё]+", core.lower()):
        if len(word) > 2 and word not in _TOPIC_STOPWORDS and word not in keywords:
            keywords.append(word)
    _add_search_query(queries, " ".join(keywords[:4]))
    _add_search_query(queries, " ".join(keywords[:2]))
    if keywords:
        _add_search_query(queries, keywords[0])
    return queries


def _topic_keywords(subject):
    """Ключевые слова предметного ядра темы для детерминированного резерва."""
    text = re.sub(r"\[[^]]+\]", " ", str(subject or ""))
    numbers = "|".join(map(re.escape, _LIST_NUMBERS))
    core = re.sub(
        rf"(?<![\w-])(?:\d{{1,2}}|{numbers})(?=\s+[a-zа-яё])", " ",
        text, flags=re.IGNORECASE)
    keywords = []
    for word in re.findall(r"[a-zа-яё]+", core.lower()):
        if len(word) > 2 and word not in _TOPIC_STOPWORDS and word not in keywords:
            keywords.append(word)
    return keywords


def _topic_roots(subject):
    """Корни ключевых слов темы для проверки релевантности заголовков."""
    roots = []
    for word in _topic_keywords(subject):
        root = word[:max(4, len(word) - 2)]
        if root not in roots:
            roots.append(root)
    return roots


class _NoGoogleNewsResults(LookupError):
    """RSS доступен, но по этой вечной теме нет новостной выдачи."""


def expected_list_count(subject):
    """Возвращает заявленное темой число объектов, если оно однозначно указано."""
    text = re.sub(r"\[[^]]+\]", " ", str(subject or "")).lower()
    words = "|".join(_LIST_NUMBERS)
    match = re.search(rf"(?<![\w-])(\d{{1,2}}|{words})(?=\s+[a-zа-яё])", text)
    if not match:
        return None
    value = match.group(1)
    count = int(value) if value.isdigit() else _LIST_NUMBERS[value]
    return count if 2 <= count <= 12 else None


class ScriptText(str):
    """Обычный текст для TTS плюс проверенная структура для планировщика сцен."""

    def __new__(cls, text, expected_count=None, items=None):
        value = str.__new__(cls, text)
        value.expected_count = expected_count
        value.items = list(items or [])
        return value


def _parse_list_script(raw, expected_count):
    """JSON сценария списка: число и уникальность объектов проверяются кодом."""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("сценарий списка не является корректным JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("сценарий списка должен быть JSON-объектом")
    script = data.get("script")
    items = data.get("items")
    if not isinstance(script, str) or not script.strip():
        raise ValueError("в сценарии списка нет текста script")
    if not isinstance(items, list) or len(items) != expected_count:
        raise ValueError(f"в items должно быть ровно {expected_count} объектов")
    cleaned = []
    seen = set()
    for item in items:
        if not isinstance(item, str) or not 2 <= len(item.strip()) <= 120:
            raise ValueError("каждый объект списка должен быть коротким названием")
        item = item.strip()
        key = re.sub(r"[^\w]+", "", item, flags=re.UNICODE).casefold()
        if not key or key in seen:
            raise ValueError("объекты списка не должны повторяться")
        if not _item_in_text(item, script):
            raise ValueError(f"название «{item}» из items отсутствует в script "
                             "даже с учётом склонения")
        seen.add(key)
        cleaned.append(item)
    return script.strip(), cleaned


def _word_root(word):
    """Начало слова, устойчивое к склонению: «отель»→«отел» («в отеле»),
    «семья»→«семь» («семьёй»). Короткие слова возвращаются целиком."""
    word = re.sub(r"[^\w]+", "", word, flags=re.UNICODE).casefold()
    if len(word) <= 4:
        return word
    return word[:max(4, len(word) - 3)]


def _item_in_text(item, text):
    """Название объекта есть в тексте, если каждое его значимое слово
    встречается с тем же корнем: склонение названия не считается потерей
    («отеле Стэнли» подтверждает «отель Стэнли»), а выдуманное или
    искажённое слово («магкая» вместо «мягкой») — по-прежнему отклоняется."""
    roots = []
    for word in str(item).split():
        plain = re.sub(r"[^\w]+", "", word, flags=re.UNICODE)
        if len(plain) >= 3:
            roots.append(_word_root(plain))
    if not roots:
        return str(item).casefold() in str(text).casefold()
    script_words = re.findall(r"\w+", str(text).casefold(), flags=re.UNICODE)
    for root in roots:
        if not any(len(w) - len(root) <= 3 and w.startswith(root)
                   for w in script_words):
            return False
    return True


def _safe_api_error(exc, key=""):
    """Сохраняет диагностику HTTP-ответа, не выводя ключ в журнал Actions."""
    if not isinstance(exc, urllib.error.HTTPError):
        detail = str(exc)
        return detail.replace(key, "[скрыт]") if key else detail
    try:
        raw = exc.read().decode("utf-8", "replace")
        error = json.loads(raw).get("error", {})
        message = error.get("message") or raw
        status = error.get("status") or ""
    except Exception:
        message = str(exc)
        status = ""
    detail = f"HTTP {exc.code}"
    if status:
        detail += f" {status}"
    detail = f"{detail}: {str(message).strip()[:800]}"
    return detail.replace(key, "[скрыт]") if key else detail


def _clean_source_urls(urls):
    """Оставляет только прямые публичные HTTP(S)-ссылки без дублей."""
    cleaned = []
    seen = set()
    for value in urls or []:
        if not isinstance(value, str):
            continue
        value = value.strip()
        parsed = urllib.parse.urlparse(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme not in ("http", "https") or not host
                or host == "news.google.com"
                or host == "vertexaisearch.cloud.google.com"):
            continue
        if value not in seen:
            seen.add(value)
            cleaned.append(value)
    return cleaned[:MAX_SOURCE_URLS]


def _read_google_news_query(query):
    """Читает один RSS-запрос; пустая выдача не считается сбоем сервиса."""
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({
        "q": query, "hl": "ru", "gl": "RU", "ceid": "RU:ru"})
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; video-factory/1.0)",
        "Accept": "application/rss+xml, application/xml, text/xml"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except Exception as exc:
        raise RuntimeError(
            f"Google News RSS недоступен: {_safe_api_error(exc)}") from None
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError) as exc:
        raise RuntimeError(f"Google News RSS вернул некорректный XML: {exc}") from None
    items = []
    for item in root.findall("./channel/item")[:NEWS_CANDIDATES]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        source = (item.findtext("source") or "").strip()
        if title and link:
            items.append({"title": title, "link": link, "source": source})
    return items


def _read_google_news(subject):
    """Ищет новости сначала по теме, затем по её предметному ядру."""
    queries = _topic_search_queries(subject)
    if not queries:
        raise RuntimeError("Пустая тема: источники не запрошены")
    items = []
    seen = set()
    for query in queries:
        for item in _read_google_news_query(query):
            if item["link"] in seen:
                continue
            seen.add(item["link"])
            items.append(item)
        if len(items) >= NEWS_CANDIDATES:
            break
    if not items:
        raise _NoGoogleNewsResults("Google News не нашёл источники по теме")
    return items[:NEWS_CANDIDATES]


def _read_wikipedia(subject):
    """Резервные энциклопедические источники для вечных тем без свежих новостей.
    Принимает только страницы, чьи заголовки совпадают с ключевыми словами
    темы: дословная формулировка иначе даёт нерелевантные нечёткие совпадения."""
    roots = _topic_roots(subject)
    items = []
    seen = set()
    for query in _topic_search_queries(subject):
        url = "https://ru.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "query", "list": "search", "srsearch": query,
            "format": "json", "utf8": 1, "srlimit": WIKIPEDIA_CANDIDATES})
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (compatible; video-factory/1.0)",
            "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
        page_items = []
        for page in payload.get("query", {}).get("search", []):
            title = str(page.get("title") or "").strip()
            if not title or title.casefold() in seen:
                continue
            if roots and not any(root in title.lower() for root in roots):
                continue
            seen.add(title.casefold())
            article_url = ("https://ru.wikipedia.org/wiki/"
                           + urllib.parse.quote(title.replace(" ", "_")))
            page_items.append({"title": title, "link": article_url,
                               "source": "Википедия", "url": article_url})
        if page_items:
            items.extend(page_items)
            break
    return items[:WIKIPEDIA_CANDIDATES]


def _accept_encyclopedic_sources(subject, candidates):
    """Принимает энциклопедические источники по корням ключевых слов темы,
    когда Gemini-отбор дважды отклонил всех кандидатов."""
    roots = _topic_roots(subject)
    accepted = []
    for item in candidates:
        if item.get("source") != "Википедия":
            continue
        text = (str(item.get("title", "")) + " "
                + str(item.get("url", ""))).lower()
        if any(root in text for root in roots):
            accepted.append(item)
    return accepted[:2]


def _select_relevant_sources(subject, candidates):
    """Отбирает статьи по заголовкам, не придумывая и не проверяя факты."""
    listing = [
        {"index": i, "title": item["title"], "source": item["source"]}
        for i, item in enumerate(candidates)
    ]
    prompt = (
        f"Тема: «{subject}».\n"
        "Отбери только статьи, непосредственно относящиеся к этой теме. "
        "Это отбор ссылок по заголовкам, а не проверка фактов: ничего не "
        "додумывай и не добавляй новые источники. Для темы-списка отбирай "
        "материалы хотя бы об одном реально подходящем объекте или обо всём "
        "списке. Отклоняй общие и посторонние материалы. Ответь строго JSON: "
        '{"relevant": [индексы подходящих статей]}. Если подходящих нет, '
        'верни {"relevant": []}.\n'
        + json.dumps(listing, ensure_ascii=False))
    data = json.loads(_call(prompt, json_mode=True))
    indexes = data.get("relevant") if isinstance(data, dict) else None
    if not isinstance(indexes, list):
        raise RuntimeError("Gemini вернул некорректный отбор источников")
    selected = []
    for index in indexes:
        if (not isinstance(index, int) or isinstance(index, bool)
                or not 0 <= index < len(candidates)):
            continue
        item = candidates[index]
        if item not in selected:
            selected.append(item)
    if not selected:
        raise RuntimeError("Google News не дал релевантных источников по теме")
    return selected


def research_sources(subject, log=print):
    """Находит прямые релевантные URL для сценария и всех его проверок."""
    candidates = []
    used = set()
    news_error = None

    def add_wikipedia():
        added = 0
        for item in _read_wikipedia(subject):
            url = item.get("url")
            if not url or url in used:
                continue
            used.add(url)
            candidates.append(item)
            added += 1
        if added:
            log(f"Добавлены энциклопедические источники: {added}")
        return added

    try:
        items = _read_google_news(subject)
    except (_NoGoogleNewsResults, RuntimeError) as exc:
        items = []
        news_error = exc
        log(f"{exc}; ищу энциклопедические источники")

    if items:
        try:
            from googlenewsdecoder import gnewsdecoder
        except ImportError:
            raise RuntimeError(
                "Не установлен googlenewsdecoder: прямые источники недоступны") from None
        try:
            decoded = gnewsdecoder([item["link"] for item in items], timeout=10)
        except Exception as exc:
            raise RuntimeError(
                "Не удалось раскрыть ссылки Google News: "
                f"{_safe_api_error(exc)[:500]}") from None
        if not isinstance(decoded, list) or len(decoded) != len(items):
            raise RuntimeError("Декодер Google News вернул некорректный ответ")
        for item, result in zip(items, decoded):
            if not isinstance(result, dict) or not result.get("success"):
                continue
            urls = _clean_source_urls([result.get("decoded_url")])
            if not urls or urls[0] in used:
                continue
            used.add(urls[0])
            candidates.append({**item, "url": urls[0]})

    if not candidates:
        add_wikipedia()
    if not candidates:
        if news_error:
            raise RuntimeError(
                f"{news_error}; Википедия также не дал источников") from None
        raise RuntimeError("Google News не дал ни одной прямой ссылки на источник")

    try:
        selected = _select_relevant_sources(subject, candidates)
    except RuntimeError:
        if not add_wikipedia():
            raise
        try:
            selected = _select_relevant_sources(subject, candidates)
        except RuntimeError:
            selected = _accept_encyclopedic_sources(subject, candidates)
            if not selected:
                raise
            log("Gemini-отбор дважды не принял источники; "
                "использую энциклопедические по ключевым словам темы")
    urls = _clean_source_urls([item["url"] for item in selected])
    if not urls:
        raise RuntimeError("Не осталось прямых релевантных источников")
    log(f"Источники для проверки фактов: {len(urls)}")
    return urls


def _retrieval_successes(candidate):
    """Поддерживает REST camelCase и документированную snake_case-форму."""
    metadata = (candidate.get("urlContextMetadata")
                or candidate.get("url_context_metadata") or {})
    if not isinstance(metadata, dict):
        return []
    items = metadata.get("urlMetadata") or metadata.get("url_metadata") or []
    if not isinstance(items, list):
        return []
    successes = []
    for item in items:
        if not isinstance(item, dict):
            continue
        status = (item.get("urlRetrievalStatus")
                  or item.get("url_retrieval_status"))
        retrieved = item.get("retrievedUrl") or item.get("retrieved_url")
        if status == "URL_RETRIEVAL_STATUS_SUCCESS" and retrieved:
            successes.append(retrieved)
    return successes


def _call(prompt, json_mode=False, tries=3, grounded=False, source_urls=None):
    import time
    key = os.environ.get("GEMINI_KEY")
    if not key:
        raise RuntimeError("Не задан GEMINI_KEY")
    model = MODEL
    if grounded:
        source_urls = _clean_source_urls(source_urls)
        if not source_urls:
            raise RuntimeError("Нет прямых источников для проверки фактов")
        prompt += (
            "\n\nПеред ответом прочти эти источники через URL context. Опирайся "
            "на их содержимое, а не на воспоминания модели. Если источники не "
            "подтверждают конкретную деталь, не выдумывай её. Прямые URL:\n"
            + "\n".join(source_urls))
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent?key={key}")
    cfg = {"responseMimeType": "application/json"} if json_mode else {}
    request = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": cfg}
    if grounded:
        request["tools"] = [{"url_context": {}}]
    body = json.dumps(request).encode("utf-8")
    last = None
    i = 0
    max_tries = tries
    while i < max_tries:
        delay = 10
        try:
            req = urllib.request.Request(url, data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            candidate = payload["candidates"][0]
            if grounded and not _retrieval_successes(candidate):
                raise RuntimeError(
                    "Gemini ответил без подтверждённого чтения источников URL context")
            return candidate["content"]["parts"][0]["text"]
        except urllib.error.HTTPError as e:
            last = _safe_api_error(e, key)
            if e.code not in RETRYABLE_HTTP:
                break
            if e.code in HIGH_DEMAND_HTTP:
                # Всплеск спроса на flash-lite обычно недолгий, но дольше
                # стандартных десяти секунд: даём модели несколько минут остыть.
                if max_tries < 6:
                    max_tries = 6
                delay = min(120, 20 * (2 ** i))
        except Exception as e:
            last = _safe_api_error(e, key)
        i += 1
        if i < max_tries:
            time.sleep(delay)
    raise RuntimeError(f"Gemini недоступен ({model}): {last}")


def _prompt_with_source_note(prompt, source_urls):
    urls = _clean_source_urls(source_urls)
    if not urls:
        return prompt
    return prompt + ("\n\nURL context не подтвердил чтение. Сверяй конкретные "
                     "детали с этими источниками и не выдумывай вне их:\n"
                     + "\n".join(urls))


def _call_with_source_fallback(prompt, json_mode=False, grounded=False,
                               source_urls=None, log=print):
    """Grounded-вызов с мягким резервом: если API ответил без метаданных
    URL context, повторяем без инструмента, но с теми же URL в тексте.
    После первого такого ответа grounded-режим не дёргаем повторно."""
    global _URL_CONTEXT_OK
    if not grounded:
        return _call(prompt, json_mode=json_mode)
    if not _URL_CONTEXT_OK:
        return _call(_prompt_with_source_note(prompt, source_urls),
                     json_mode=json_mode)
    try:
        return _call(prompt, json_mode=json_mode, grounded=True,
                     source_urls=source_urls)
    except RuntimeError as exc:
        if "без подтверждённого чтения источников URL context" not in str(exc):
            raise
        _URL_CONTEXT_OK = False
        log("Gemini не подтвердил чтение URL context; повторяю запрос "
            "с теми же источниками без grounded-режима")
        return _call(_prompt_with_source_note(prompt, source_urls),
                     json_mode=json_mode)


def script_fact_issues(subject, script):
    """Детерминированный барьер для подтверждённых ошибок и выдуманных сенсаций."""
    text = str(script or "").lower()
    topic = str(subject or "").lower()
    issues = []
    upper = str(script or "").upper()
    compact = re.sub(r"[\s_–—]+", "-", upper)
    if re.search(r"(?:KOI-?0?4414[.-]0?1|K04414\.01|KOI-?0?414[.-]0?1|K00414\.01)", compact):
        issues.append("KOI-4414.01 и KOI-414.01 классифицированы NASA Exoplanet Archive как FALSE POSITIVE; включать их в список экзопланет нельзя")
    if "КОСМОС-ЧЕТЫРЕ-ТЫСЯЧИ" in compact or re.search(
            r"(?:ГЛИЗЕ|КЕПЛЕР)-[А-ЯЁ-]*(?:СОТ|ТЫСЯЧ|ДЕСЯТ|ЦЕЛ)", compact):
        issues.append("Каталожные обозначения планет должны остаться латинскими буквами и цифрами, а не превращаться в русские числительные")
    if "экзорцист" in text and re.search(
            r"\b1940\b|девятнадцатом\s+сороковом", text):
        issues.append("История, вдохновившая «Экзорциста», относится к 1949 году, не к 1940-му")
    if "реальных событ" in topic:
        sensational = (
            r"расследован[а-яё]*\s+был[а-яё]*\s+засекреч",
            r"документ[а-яё]*\s+.*не\s+подлеж[а-яё]*\s+огласк",
            r"существ[а-яё]*\s+.*уч[её]н[а-яё]*\s+.*не\s+смог[а-яё]*\s+опозн",
        )
        if any(re.search(pattern, text) for pattern in sensational):
            issues.append("Недокументированная сенсация о засекреченном расследовании или неопознанном существе подана как факт")
        if "амитвил" in text and (
                re.search(r"нечто\s+живо", text)
                or re.search(r"до\s+сих\s+пор\s+жд[её]т\s+нового\s+хозяина", text)):
            issues.append("Паранормальная история Амитвилля подана как доказанный факт; нужно обозначить её спорность")
    return issues


def _parse_review_json(raw):
    """Читает первый корректный объект даже при случайном тексте после JSON."""
    if not isinstance(raw, str):
        raise TypeError("ответ проверки фактов не является текстом")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        if start < 0:
            raise
        data, _ = json.JSONDecoder().raw_decode(raw[start:])
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        raise ValueError("ожидался JSON-объект с массивом issues")
    return data


def _review_issue(item, script):
    """Проверяет замечание и сохраняет дословную цитату для точечного удаления."""
    if not isinstance(item, dict):
        raise TypeError("замечание проверки должно быть объектом с цитатой и исправлением")
    values = []
    for key in ("quote", "problem", "fix"):
        value = item.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"в замечании проверки фактов нет поля {key}")
        values.append(value.strip())
    quote, problem, fix = values
    if quote not in script:
        raise ValueError("цитата замечания не найдена в проверяемом сценарии")
    return {"quote": quote, "problem": problem, "fix": fix}


def _format_review_issue(issue):
    if isinstance(issue, dict):
        return (f"{issue['problem']} Фрагмент: «{issue['quote']}». "
                f"Исправление: {issue['fix']}")
    return str(issue)


def _review_issue_text(item, script):
    """Приводит замечание к тексту и привязывает его к реальной фразе сценария."""
    return _format_review_issue(_review_issue(item, script))


def _remove_rejected_sentences(script, issues, protected=()):
    """Удаляет только предложения с отвергнутыми цитатами, остальное сохраняет.
    Предложение с объектом списка удалять нельзя: его потеря вернула бы ошибку
    полноты, поэтому такая правка уходит в коррекцию следующей генерации."""
    protected = [str(item).casefold() for item in protected or []
                 if str(item).strip()]
    sentences = [part.strip() for part in
                 re.split(r"(?<=[.!?…])\s+", script.strip()) if part.strip()]
    quotes = []
    for issue in issues:
        if not (isinstance(issue, dict) and issue.get("quote") in script):
            continue
        sentence = next((s for s in sentences if issue["quote"] in s), "")
        if protected and any(p in sentence.casefold() for p in protected):
            continue  # вместе с предложением потеряем объект списка
        quotes.append(issue["quote"])
    if not quotes:
        return script.strip(), []
    kept, removed = [], []
    for sentence in sentences:
        matched = [quote for quote in quotes if quote in sentence]
        if matched:
            removed.extend(matched)
        else:
            kept.append(sentence)
    return " ".join(kept), removed


def review_script(subject, script, return_details=False, source_urls=None):
    """Второй, смысловой контроль; не заменяет детерминированные правила."""
    if source_urls is None:
        source_urls = research_sources(subject)
    prompt = (
        f"Тема: «{subject}».\nТекст озвучки:\n«{script}»\n"
        "Проверь достоверность, а не стиль. Грамматические, пунктуационные и "
        "стилистические замечания не блокируют сценарий; если они полезны для "
        "озвучки, помести их в notes. Проверяй конкретные утверждения "
        "по приложенным прямым источникам через URL context. Не считай собственное "
        "сомнение доказательством ошибки: спорную интерпретацию без надёжного "
        "источника не выноси в блокирующие замечания. Проверь имена, даты, числа, "
        "последовательность событий и причинно-следственные связи. Отметь "
        "выдуманные события, цитаты, исследования, секретные архивы и "
        "паранормальные утверждения, поданные как доказанный факт. Спорные "
        "свидетельства должны быть явно названы свидетельствами или легендой. "
        "Каждое блокирующее замечание обязано содержать дословный непрерывный "
        "фрагмент сценария, который сам является ложным утверждением. Не блокируй "
        "за отсутствие дополнительного контекста, просьбу уточнить верную фразу "
        "или за уже обозначенное свидетельство либо легенду. Если текст прямо "
        "различает место реальных событий и место съёмок, не считай это ошибкой. "
        "Проверь также полноту содержания: блокируй текст, который многократно "
        "обещает неожиданную деталь или шок, но так и не раскрывает их, повторяет "
        "интригу вместо новых фактов, не отвечает на вопрос темы или обрывается. "
        "Для такого замечания процитируй конкретное пустое обещание, а в fix укажи, "
        "какой содержательный ответ обязан появиться. Не выдумывай этот ответ сам. "
        "Не считай ошибкой очевидную метафору или безобидную шутку. "
        "Необязательные комментарии помести в notes, они не блокируют сценарий. "
        "Ответь строго JSON без markdown: "
        '{"issues": [{"quote": "дословная ложная фраза из текста", '
        '"problem": "конкретная ошибка", "fix": "точная замена"}], '
        '"notes": ["необязательное уточнение"]}. '
        "Если подтверждённых ошибок нет, верни пустой список issues.")
    last_error = None
    review_prompt = prompt
    for _ in range(3):
        try:
            data = _parse_review_json(_call_with_source_fallback(
                review_prompt, json_mode=True, grounded=True,
                source_urls=source_urls))
            items = [_review_issue(x, script) for x in data["issues"]]
            if return_details:
                return items
            return [_format_review_issue(x) for x in items]
        except (ValueError, TypeError) as e:
            last_error = e
            # Повтор слепым дублированием запроса часто возвращает ту же
            # выдуманную цитату. Явно сообщаем причину отказа и исходный текст
            # уже содержится в prompt, поэтому новую генерацию сценария не делаем.
            review_prompt = prompt + (
                f"\nПредыдущий ответ проверки отклонён: {e}. "
                "Исправь JSON. В quote скопируй только дословный непрерывный "
                "фрагмент из присланного сценария, без перефразирования.")
    raise RuntimeError(
        f"Смысловая проверка вернула некорректный JSON после 3 попыток: {last_error}")


def make_script(subject, style, kind="shorts", log=print):
    """Текст озвучки. shorts ≈ 50-55 сек, long ≈ 2,5-3 мин."""
    source_urls = research_sources(subject, log=log)
    expected_count = expected_list_count(subject)
    if kind == "shorts":
        words, seconds, min_words = "110-120 слов", "50-55 секунд", 60
    else:
        words, seconds, min_words = "250-280 слов", "около 3 минут", 250
    base_prompt = (
        f"{style}\n"
        f"Тема видео: «{subject}».\n"
        f"Напиши текст для диктора: {words} (хронометраж {seconds}).\n"
        "Правила: разговорный живой русский язык; сразу интрига в первом предложении, "
        "но уже со второго предложения переходи к конкретным фактам; "
        "не повторяй обещание интриги и не используй «досмотрите до конца», "
        "«настоящий шок» или «неожиданная деталь» вместо самой информации; "
        "обязательно назови главное событие или деталь и заверши текст прямым ответом "
        "на вопрос темы, без обрыва и без нового нераскрытого обещания в финале; "
        "без приветствий и «в этом видео»; без markdown, цифр пиши словами где уместно; "
        "перед написанием проверь каждое конкретное название, дату, число и причину "
        "события по приложенным прямым источникам через URL context; ссылки и сноски в "
        "текст озвучки не включай; не выдумывай факты, числа, цитаты, исследования, "
        "секретные архивы и события; если в теме указано количество объектов, "
        "перечисли ровно столько разных реальных объектов, каждый из которых "
        "действительно относится к теме; не дополняй список выдуманными или "
        "неподходящими названиями; "
        "свидетельства очевидцев и легенды не выдавай за доказанные факты; "
        "если достоверность конкретного эпизода сомнительна, совсем не включай его; "
        "не добавляй неподтверждённые госпитализации, травмы, отказы актёров "
        "и паранормальные происшествия; в историях о производстве фильма различай "
        "место реальных событий, декорации и города съёмок; "
        "не обещай сенсационный финал, если для него нет достоверного материала. "
        "Каталожные обозначения KOI, Kepler, Gliese, HD и им подобные сохраняй "
        "точно латинскими буквами и цифрами, включая дефисы, точки и букву объекта; "
        "не переводи KOI как «космос» и не заменяй обозначения русскими числительными.")
    if expected_count:
        base_prompt += (
            f"\nЭто тема-список ровно из {expected_count} объектов. Верни строго JSON "
            'без markdown: {"script": "чистый текст озвучки", "items": ["название 1", '
            '"название 2"]}. В items должно быть ровно '
            f"{expected_count} разных названий. Каждое название обязано дословно и без "
            "изменения написания встречаться в script. Каждый объект обязан соответствовать "
            "всем условиям темы, включая заявленный тип события; нельзя заменять гибель "
            "актёра травмой, если тема обещает именно погибших. Не добавляй другие поля.")
    else:
        base_prompt += "\nТолько чистый текст озвучки, без пояснений и заголовков."

    def check(text):
        issues = script_fact_issues(subject, text)
        missing = [item for item in list_items
                   if not _item_in_text(item, text)]
        if missing:
            issues = list(issues) + [
                "После редактирования из списка потеряны объекты: " + ", ".join(missing)]
        if issues:
            return issues, False
        last_error = None
        for attempt in range(2):
            try:
                return review_script(
                    subject, text, return_details=True,
                    source_urls=source_urls), False
            except Exception as e:
                last_error = e
                if attempt == 0:
                    log("Смысловая проверка временно недоступна; "
                        "повторяю проверку того же текста")
        return [f"Смысловая проверка недоступна: {last_error}"], True

    best = ""
    list_items = []
    last_issues = []
    correction = ""
    previous_text = ""
    surgical_edit = False
    for _ in range(4):  # Исправляем замечания, а не повторяем один и тот же запрос
        prompt = base_prompt
        if correction:
            prompt += "\nПредыдущая версия отклонена."
            if previous_text:
                prompt += "\nПрежний текст:\n«" + previous_text + "»"
            if surgical_edit:
                prompt += (
                    "\nОтредактируй только прежний текст, не создавай новую историю. "
                    "Удали отвергнутые утверждения и сохрани остальные предложения "
                    "без переписывания. Не добавляй новые фактические утверждения, "
                    "числа, имена, события или объяснения. Если достоверного материала "
                    "недостаточно, не выдумывай его.")
            else:
                prompt += (
                    "\nНапиши текст заново, не сокращай прежний вариант. Сохрани "
                    "только достоверные сведения и набери полную длину за счёт других "
                    "проверяемых фактов по теме. Не повторяй отвергнутые утверждения.")
            prompt += "\nОбязательно устрани замечания:\n" + correction
        raw = _call_with_source_fallback(
            prompt, json_mode=bool(expected_count), grounded=True,
            source_urls=source_urls).strip()
        if expected_count:
            try:
                text, list_items = _parse_list_script(raw, expected_count)
            except (ValueError, TypeError) as exc:
                last_issues = [f"Структура списка отклонена: {exc}"]
                previous_text = ""
                correction = str(exc)
                surgical_edit = False
                log(last_issues[0])
                continue
        else:
            text = raw
        for junk in ("```", "**", "##"):
            text = text.replace(junk, "")
        text = text.strip()
        previous_text = text
        word_count = len(text.split())
        if word_count > len(best.split()):
            best = text
        if word_count < min_words:
            # Короткая последняя попытка не должна маскироваться под старую
            # ошибку проверки фактов: итоговая причина обязана быть актуальной.
            last_issues = []
            correction = (f"Прошлый ответ содержал только {word_count} слов. "
                          f"Нужен законченный текст: {words}, хронометраж {seconds}.")
            surgical_edit = False
            log(f"Сценарий отклонён: только {word_count} слов, нужно {words}")
            continue
        issues, review_failed = check(text)
        if not issues:
            return ScriptText(text, expected_count, list_items)
        last_issues = [_format_review_issue(x) for x in issues]
        log("Сценарий отклонён проверкой фактов: " + "; ".join(last_issues))
        correction = ("" if review_failed else
                      "\n".join(f"- {x}" for x in last_issues))
        surgical_edit = not review_failed
        if not review_failed:
            cleaned, removed = _remove_rejected_sentences(
                text, issues, protected=list_items)
            if removed:
                cleaned_count = len(cleaned.split())
                if cleaned_count < min_words:
                    previous_text = cleaned or text
                    correction = (
                        f"После удаления отвергнутых предложений осталось только "
                        f"{cleaned_count} слов, нужно не менее {min_words}. Не возвращай "
                        "удалённые утверждения и не заполняй текст новыми выдумками.\n"
                        "Отвергнутые замечания:\n"
                        + "\n".join(f"- {x}" for x in last_issues))
                    # Только удалять предложения и одновременно восстановить полную
                    # длину невозможно. Разрешаем новую версию, но не отвергнутые факты.
                    surgical_edit = False
                    log("Очищенный сценарий слишком короткий; повторная генерация "
                        "не должна возвращать отвергнутые факты")
                    continue
                cleaned_issues, cleaned_review_failed = check(cleaned)
                if not cleaned_issues:
                    log(f"Удалено отвергнутых предложений: {len(removed)}; "
                        "очищенный сценарий прошёл повторную проверку")
                    return ScriptText(cleaned, expected_count, list_items)
                last_issues = [_format_review_issue(x) for x in cleaned_issues]
                previous_text = cleaned
                correction = ("" if cleaned_review_failed else
                              "\n".join(f"- {x}" for x in last_issues))
                # Очистка не дала валидного сценария: дальнейшее удаление только
                # сократит его. Следующая версия создаётся заново и снова проверяется.
                surgical_edit = False
                log("Очищенный сценарий снова отклонён: " + "; ".join(last_issues))
    if kind == "long" and best and not last_issues:
        # Если цельный ответ четыре раза оказался коротким, не ослабляем порог:
        # собираем новый сценарий из трёх самостоятельных частей и снова проверяем
        # весь итоговый текст по тем же источникам.
        try:
            parts = []
            for index in range(3):
                part_prompt = (
                    f"{style}\nТема: «{subject}». Напиши часть {index + 1} из 3 "
                    "нового длинного сценария на русском: 85-100 слов. "
                    "Первая часть начинает и раскрывает тему, вторая добавляет новые "
                    "проверяемые факты, третья завершает ответ без обрыва. Не повторяй "
                    "другие части, не пиши вступление о самом процессе, заголовки и "
                    "markdown. Сохраняй каталожные обозначения латинскими буквами и "
                    "цифрами. Проверь факты через URL context по приложенным источникам.")
                if list_items:
                    assigned = list_items[index::3]
                    part_prompt += ("\nВ этой части раскрой только следующие объекты "
                                    "из уже проверенного списка, сохраняя их названия "
                                    "дословно: " + json.dumps(assigned, ensure_ascii=False))
                # Одна деградировавшая часть не должна хоронить всю сборку:
                # повторяем её до трёх раз, прежде чем признать неудачу.
                part = ""
                for attempt in range(3):
                    part = _call_with_source_fallback(
                        part_prompt, grounded=True,
                        source_urls=source_urls).strip()
                    if len(part.split()) >= 80:
                        break
                    if attempt < 2:
                        log(f"Часть {index + 1} короткая "
                            f"({len(part.split())} слов), повтор {attempt + 2} из 3")
                if len(part.split()) < 80:
                    raise RuntimeError(
                        f"часть {index + 1} содержит только {len(part.split())} слов")
                parts.append(part)
            combined = " ".join(parts)
            if len(combined.split()) < min_words:
                raise RuntimeError("собранный текст всё ещё слишком короткий")
            missing = [item for item in list_items
                       if not _item_in_text(item, combined)]
            if missing:
                raise RuntimeError("в собранном тексте потеряны объекты: "
                                   + ", ".join(missing))
            issues, _review_failed = check(combined)
            if not issues:
                log("Длинный сценарий собран из трёх частей и прошёл полную проверку")
                return ScriptText(combined, expected_count, list_items)
            raise RuntimeError("собранный текст не прошёл проверку: "
                               + "; ".join(_format_review_issue(x) for x in issues))
        except Exception as exc:
            raise RuntimeError(
                "Gemini не смог написать сценарий достаточной длины; "
                f"резервная сборка по частям также отклонена: {exc}") from exc
    if last_issues:
        raise RuntimeError("Сценарий не прошёл проверку фактов: "
                           + "; ".join(last_issues))
    if best:
        raise RuntimeError("Gemini не смог написать сценарий достаточной длины")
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


def make_scene_plan(script, audio_seconds, log=print):
    """Разбивает сценарий на сцены; каждой — свои поисковые фразы и теги
    для стокового видео СТРОГО по содержанию сцены (удильщик → anglerfish).
    Возвращает список {"text","words","queries","must_tags","duration"}
    или [] при сбое."""
    n = "5-8" if audio_seconds < 90 else "8-12"
    expected_count = (getattr(script, "expected_count", None)
                      or expected_list_count(script))
    expected_items = list(getattr(script, "items", []) or [])
    prompt = (
        "Текст озвучки видео на русском:\n«" + script + "»\n"
        f"Разбей его на {n} сцен по смыслу (каждая сцена — законченная мысль). "
        "Для КАЖДОЙ сцены подбери видеофон со стока Pixabay строго по её "
        "содержанию: что называет диктор — то и должно быть в кадре. "
        "Ответь строго JSON без markdown — массив объектов:\n"
        '[{"text": "точный текст сцены из оригинала без изменений", '
        '"queries": ["2-3 английских поисковых фраз из 1-3 слов '
        'для стокового видео"], '
        '"must_tags": ["1-2 главных английских существительных, обязательных '
        'в тегах подходящего клипа"], "item": "точное название объекта списка '
        'либо пустая строка для вступления и вывода"}]\n'
        "Важно: тексты сцен в сумме покрывают ВЕСЬ исходный текст; "
        "запросы конкретные (глубоководный удильщик — anglerfish, а не sea; "
        "кот играет с ёлкой — cat christmas tree, а не animals).")
    if expected_count:
        prompt += (
            f"\nЭто список из {expected_count} объектов. Каждый объект обязан получить "
            "отдельную сцену с заполненным item; нельзя объединять несколько объектов "
            "в одну сцену. Вступление и заключение имеют пустой item. Названия в item "
            "копируй из текста без изменений.")
    if expected_items:
        prompt += ("\nРаспредели по отдельным сценам именно эти проверенные объекты: "
                   + json.dumps(expected_items, ensure_ascii=False))
    base_prompt = prompt
    feedback = ""
    for attempt in range(2):
        try:
            data = json.loads(_call(base_prompt + feedback, json_mode=True))
            items = data if isinstance(data, list) else data.get("scenes", [])
            scenes, total_words = [], 0
            for s in items:
                if not isinstance(s, dict):
                    continue
                text = (s.get("text") or "").strip()
                qs = [q.strip() for q in s.get("queries", [])
                      if isinstance(q, str) and q.strip()]
                ts = [t.strip().lower() for t in s.get("must_tags", [])
                      if isinstance(t, str) and t.strip()]
                if not text or not qs:
                    continue
                w = len(text.split())
                total_words += w
                scenes.append({"text": text, "words": w,
                               "queries": qs[:3], "must_tags": ts[:2],
                               "item": str(s.get("item") or "").strip()})
            if len(scenes) < 3 or not total_words:
                return []
            if expected_count:
                items = [s["item"] for s in scenes if s["item"]]
                unique = {re.sub(r"[^\w]+", "", item, flags=re.UNICODE).casefold()
                          for item in items}
                # Названия сопоставляются с учётом склонения в обе стороны:
                # «отеле Стэнли» в сцене засчитывает «отель Стэнли» из списка,
                # а сокращение «Стэнли» засчитывается, пока оно само содержится
                # в названии объекта. Полная подмена названия отклоняется.
                def _matches(expected, item):
                    return (_item_in_text(expected, item)
                            or _item_in_text(item, expected))
                unmatched = [expected for expected in expected_items
                             if not any(_matches(expected, item)
                                        for item in items)]
                if (len(items) != expected_count or len(unique) != expected_count
                        or unmatched):
                    log(f"План сцен отклонён: выделено {len(unique)} объектов вместо "
                        f"{expected_count} либо изменены их названия "
                        f"(в сценах: {items})")
                    feedback = (
                        "\nВ прошлом ответе в поле item оказались названия: "
                        + json.dumps(items, ensure_ascii=False)
                        + f". Это не соответствует списку из {expected_count} "
                        "объектов: "
                        + json.dumps(expected_items, ensure_ascii=False)
                        + ". Каждый объект списка обязан получить отдельную сцену "
                        "с заполненным item; не объединяй и не пропускай объекты, "
                        "названия в item копируй из текста дословно.")
                    continue
            for s in scenes:
                s["duration"] = max(2.5, audio_seconds * s["words"] / total_words)
            log(f"План сцен: {len(scenes)} сцен")
            return scenes
        except Exception as e:
            log(f"Gemini план сцен не удался: {e}")
            return []
    return []


def metadata_issues(subject, meta):
    """Заголовок не должен менять заявленное темой количество объектов."""
    expected = expected_list_count(subject)
    title = str((meta or {}).get("title") or "")
    actual = expected_list_count(title)
    if expected and actual != expected:
        return [f"Заголовок меняет количество объектов: тема — {expected}, заголовок — {actual}"]
    return []


def make_metadata(subject, channel_name, style_desc, fallback):
    """JSON: title/description/hashtags/tags. При сбое — fallback-шаблон."""
    prompt = (
        f"Ты — SMM-специалист YouTube-канала {style_desc} «{channel_name}». "
        f"Тема видео: «{subject}». Придумай:\n"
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
        if metadata_issues(subject, meta):
            return fallback(subject)
        return meta
    except Exception:
        return fallback(subject)
