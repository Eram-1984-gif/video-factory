# -*- coding: utf-8 -*-
"""Визуальные материалы с проверкой тегов и яркости.

Видео ищется по цепочке источников (Pixabay, Pexels, Wikimedia Commons,
Internet Archive, NASA); затем фотографии из нескольких сервисов превращаются
в короткие MP4-фрагменты. Сбой одного сервиса не останавливает поиск
в остальных, а отказавший по HTTP 401/403/429 отключается до конца запуска."""
import html, json, os, re, shutil, subprocess, textwrap, time
import urllib.error, urllib.parse, urllib.request

UA = {"User-Agent": "VideoFactory/1.0 (https://github.com/Eram-1984-gif/video-factory)"}
MIN_BRIGHTNESS = 45  # средняя яркость кадра 0-255; ниже — почти чёрное видео
MAX_DOWNLOAD_BYTES = 400_000_000  # полнометражные файлы архивов не качаем
FATAL_HTTP = {401, 403}  # мёртвый ключ/запрет: повторы только вызывают 429
BAN_HTTP = FATAL_HTTP | {429}  # провайдер отключается до конца запуска

# Отказавшие провайдеры живут в пределах одного процесса-раннера.
_dead_providers = set()
PHOTO_SECONDS = 8.0

_STATIC_URLS = [
    "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz",
]


def _search_cache(cache):
    for root, _, files in os.walk(cache):
        if "ffmpeg" in files and "ffprobe" in files:
            return os.path.join(root, "ffmpeg"), os.path.join(root, "ffprobe")
    return None


def _ensure_ffmpeg():
    """Возвращает (ffmpeg, ffprobe). Порядок: система → ffmpeg из
    MoneyPrinterTurbo (Windows) → статическая сборка в ~/.cache (Linux/CI)
    → установка через apt (на GitHub runners есть sudo)."""
    ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if ff and fp:
        return ff, fp
    if os.name == "nt":
        mpt_tools = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))),
            "MoneyPrinterTurbo", "tools")
        ff = os.path.join(mpt_tools, "ffmpeg.exe")
        fp = os.path.join(mpt_tools, "ffprobe.exe")
        if os.path.exists(ff) and os.path.exists(fp):
            return ff, fp
        raise RuntimeError("ffmpeg не найден ни в системе, ни в MoneyPrinterTurbo")
    cache = os.path.join(os.path.expanduser("~"), ".cache", "video-factory")
    found = _search_cache(cache)
    if found:
        return found
    os.makedirs(cache, exist_ok=True)
    ok = False
    for url in _STATIC_URLS:
        arc = os.path.join(cache, "ffmpeg.tar.xz")
        print(f"ffmpeg не найден — качаю статическую сборку: {url}", flush=True)
        try:
            if _download(url, arc):
                import tarfile
                with tarfile.open(arc) as t:
                    t.extractall(cache, filter="data")
                ok = True
        except Exception as e:
            print(f"  не вышло: {e}", flush=True)
        finally:
            if os.path.exists(arc):
                os.remove(arc)
        if ok:
            break
    if ok:
        found = _search_cache(cache)
        if found:
            os.chmod(found[0], 0o755)
            os.chmod(found[1], 0o755)
            return found
    try:
        print("Пробую установить ffmpeg через apt...", flush=True)
        subprocess.run(["sudo", "apt-get", "update", "-qq"], timeout=300)
        subprocess.run(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"],
                       timeout=600)
        ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if ff and fp:
            return ff, fp
    except Exception as e:
        print(f"  apt не помог: {e}", flush=True)
    raise RuntimeError("Не удалось получить ffmpeg")


FFMPEG, FFPROBE = None, None


def _bins():
    global FFMPEG, FFPROBE
    if not FFMPEG:
        FFMPEG, FFPROBE = _ensure_ffmpeg()
    return FFMPEG, FFPROBE


def _get_json(url, tries=4, headers=None, timeout=30):
    request_headers = dict(UA)
    if headers:
        request_headers.update(headers)
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=request_headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in FATAL_HTTP:
                raise  # повтор с тем же ключом бессмысленен и ведёт к 429
            if i == tries - 1:
                raise
            time.sleep(5)
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5)


def _download(url, dest, tries=4, min_bytes=50000, max_bytes=MAX_DOWNLOAD_BYTES):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                length = r.headers.get("Content-Length")
                if length and int(length) > max_bytes:
                    raise ValueError(
                        f"файл слишком большой ({int(length) // 1_000_000} МБ)")
                received = 0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > max_bytes:
                        raise ValueError("файл превысил лимит размера")
                    f.write(chunk)
            if os.path.getsize(dest) >= min_bytes:
                return True
        except ValueError:
            break  # перегруз повторять бессмысленно
        except Exception:
            pass
        if i + 1 < tries:
            time.sleep(3)
    if os.path.exists(dest):
        os.remove(dest)
    return False


def _brightness(path):
    """Средняя яркость кадра из конца клипа. None — не удалось измерить."""
    try:
        ffmpeg, _ = _bins()
        r = subprocess.run(
            [ffmpeg, "-v", "info", "-sseof", "-2", "-i", path,
             "-frames:v", "1", "-vf", "signalstats,metadata=print",
             "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        m = re.findall(r"YAVG:([\d.]+)", r.stderr or "")
        if m:
            return float(m[-1])
    except Exception:
        pass
    return None


def clip_duration(path):
    ffmpeg, ffprobe = _bins()
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                            "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=30)
        val = r.stdout.strip()
        if val and val != "N/A":
            return float(val)
    except Exception:
        pass
    try:
        r = subprocess.run([ffmpeg, "-i", path],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _pixabay_search(query, key, per_page=50):
    url = (f"https://pixabay.com/api/videos/?key={key}"
           f"&q={urllib.parse.quote(query)}&per_page={per_page}"
           f"&safesearch=true&video_type=film")
    return _get_json(url).get("hits", [])


def _video(provider, vid, url, width, height, duration, tags, credit):
    return {"id": f"{provider}_{vid}", "provider": provider, "url": url,
            "width": width or 0, "height": height or 0,
            "duration": float(duration or 0),
            "tags": (tags or "").lower(), "credit": credit or provider}


def _pixabay_normalised(hits):
    """Приводит клипы Pixabay к общему виду видеокандидатов."""
    out = []
    for hit in hits or []:
        rends = hit.get("videos") or {}
        rend = rends.get("medium") or rends.get("large") or rends.get("small")
        if not rend or not rend.get("url"):
            continue
        out.append(_video("pixabay", hit.get("id"), rend["url"],
                          rend.get("width"), rend.get("height"),
                          hit.get("duration"), hit.get("tags"),
                          f"Pixabay: {hit.get('pageURL', '')}"))
    return out


def _pexels_video_search(query, per_page=30):
    """Видео Pexels по тому же PEXELS_KEY, что и фотографии."""
    key = os.environ.get("PEXELS_KEY")
    if not key:
        return []
    params = urllib.parse.urlencode({"query": query, "per_page": min(per_page, 80)})
    data = _get_json("https://api.pexels.com/videos/search?" + params, tries=2,
                     headers={"Authorization": key}, timeout=20)
    out = []
    for clip in data.get("videos", []):
        files = [f for f in clip.get("video_files") or []
                 if f.get("link") and (f.get("width") or 0) >= 500]
        if not files:
            continue
        files.sort(key=lambda f: abs((f.get("width") or 1280) - 1280))
        chosen = files[0]
        user = str((clip.get("user") or {}).get("name") or "Pexels")
        out.append(_video("pexels", clip.get("id"), chosen["link"],
                          chosen.get("width"), chosen.get("height"),
                          clip.get("duration") or 10, query,
                          f"Pexels: {user} ({clip.get('url', '')})"))
    return out


def _wikimedia_video_search(query, per_page=30):
    """Видео с Wikimedia Commons без ключа."""
    params = urllib.parse.urlencode({
        "action": "query", "generator": "search",
        "gsrsearch": f"{query} filetype:video", "gsrlimit": per_page,
        "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
        "format": "json", "utf8": 1})
    data = _get_json("https://commons.wikimedia.org/w/api.php?" + params,
                     tries=2, timeout=20)
    out = []
    pages = (data.get("query") or {}).get("pages") or {}
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        url = str(info.get("url") or "")
        if not url or not str(info.get("mime") or "").startswith("video/"):
            continue
        title = str(page.get("title") or "")
        meta = info.get("extmetadata") or {}
        description = html.unescape(re.sub(
            r"<[^>]+>", " ",
            str((meta.get("ImageDescription") or {}).get("value", ""))))
        out.append(_video("wikimedia", page.get("pageid"), url,
                          info.get("width"), info.get("height"), 10,
                          _normalise_tags(title + " " + description),
                          "Wikimedia Commons: " + url.rsplit("/", 1)[-1]))
    return out


ARCHIVE_METADATA_LIMIT = 6   # запросов метаданных на один поисковый запрос
ARCHIVE_MAX_RESULTS = 8      # кандидатов от архива на запрос


def _archive_video_search(query, per_page=30):
    """Видео общественного достояния с Internet Archive без ключа."""
    params = urllib.parse.urlencode({
        "q": f"({query}) AND mediatype:movies",
        "fl[]": ["identifier", "title"], "rows": per_page,
        "sort[]": "downloads desc", "output": "json"})
    data = _get_json("https://archive.org/advancedsearch.php?" + params,
                     tries=2, timeout=20)
    out = []
    checked = 0
    for doc in (data.get("response") or {}).get("docs") or []:
        if len(out) >= ARCHIVE_MAX_RESULTS or checked >= ARCHIVE_METADATA_LIMIT:
            break
        ident = doc.get("identifier")
        if not ident:
            continue
        checked += 1
        try:
            meta = _get_json(f"https://archive.org/metadata/{ident}",
                             tries=1, timeout=15)
        except Exception:
            continue
        files = []
        for entry in meta.get("files") or []:
            name = str(entry.get("name") or "")
            if not name.lower().endswith(".mp4"):
                continue
            try:
                size = int(entry.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            if size > MAX_DOWNLOAD_BYTES:
                continue
            files.append((0 if "512kb" in name else 1, size, name))
        if not files:
            continue
        files.sort()
        name = files[0][2]
        title = str(doc.get("title") or ident)
        out.append(_video(
            "archive", ident,
            f"https://archive.org/download/{ident}/{urllib.parse.quote(name)}",
            0, 0, 10, title,
            f"Internet Archive: {title} (https://archive.org/details/{ident})"))
    return out


NASA_ASSET_LIMIT = 8  # запросов списка файлов на один поисковый запрос


def _nasa_video_search(query, per_page=30):
    """Видео NASA Images без ключа; нетематические запросы отфильтрует тег."""
    params = urllib.parse.urlencode({"q": query, "media_type": "video"})
    data = _get_json("https://images-api.nasa.gov/search?" + params,
                     tries=2, timeout=20)
    out = []
    items = ((data.get("collection") or {}).get("items") or [])[:NASA_ASSET_LIMIT]
    for item in items:
        meta = (item.get("data") or [{}])[0]
        nasa_id = meta.get("nasa_id")
        if not nasa_id:
            continue
        try:
            assets = _get_json(
                "https://images-api.nasa.gov/asset/"
                + urllib.parse.quote(str(nasa_id)), tries=1, timeout=15)
        except Exception:
            continue
        urls = [str(a.get("href") or "")
                for a in ((assets.get("collection") or {}).get("items") or [])]
        mp4s = [u for u in urls
                if u.startswith("http") and u.lower().endswith(".mp4")]
        if not mp4s:
            continue
        small = [u for u in mp4s
                 if "small" in u.lower() or "preview" in u.lower()]
        title = str(meta.get("title") or nasa_id)
        keywords = " ".join(map(str, meta.get("keywords") or []))
        out.append(_video("nasa", nasa_id, (small or mp4s)[0], 0, 0, 10,
                          title + " " + keywords,
                          f"NASA: {title} "
                          f"(https://images.nasa.gov/details-{nasa_id})"))
    return out


def _video_sources():
    """Видеоисточники по очереди. Закрытые — только при наличии ключа."""
    sources = []
    key = os.environ.get("PIXABAY_KEY")
    if key:
        sources.append(("Pixabay Video",
                        lambda q, per_page=30: _pixabay_normalised(
                            _pixabay_search(q, key, per_page))))
    if os.environ.get("PEXELS_KEY"):
        sources.append(("Pexels Video", _pexels_video_search))
    sources += [("Wikimedia Video", _wikimedia_video_search),
                ("Internet Archive", _archive_video_search),
                ("NASA Video", _nasa_video_search)]
    return sources


# Источники, которые ищут по самой фразе сцены (полнотекстовый поиск).
# Их выдача уже релевантна запросу, поэтому повторное требование must_tags
# и главного объекта темы отсекало годные материалы (Apollo для «Сияния»).
QUERY_DRIVEN_PROVIDERS = {"wikimedia", "archive", "nasa"}


def _video_candidates(hits, tag_words, want_portrait, seen_ids,
                      required_tags=None, scene=None):
    """Отфильтрованные кандидаты видео из нормализованных источников.
    Поисковым источникам достаточно правил расшифровки; стоки с вольными
    тегами проходят строгую проверку сцены и главного объекта."""
    out = []
    for hit in hits:
        vid = hit.get("id")
        if not vid or vid in seen_ids or not hit.get("url"):
            continue
        seen_ids.add(vid)
        tags = (hit.get("tags") or "").lower()
        query_driven = hit.get("provider") in QUERY_DRIVEN_PROVIDERS
        if scene is not None:
            if query_driven:
                if not _disambiguation_ok(tags, scene):
                    continue
            elif not _scene_matches(tags, scene):
                continue
        elif tag_words and not _has_any_tag(tags, tag_words):
            continue
        if (required_tags and not query_driven
                and not _has_required_subject(tags, required_tags)):
            continue
        if hit.get("duration", 10) < 3:
            continue
        w, h = hit.get("width") or 0, hit.get("height") or 0
        if w and h and min(w, h) < 500:
            continue
        item = dict(hit)
        item["_score"] = 1 if w and h and (h > w) == want_portrait else 0
        out.append(item)
    out.sort(key=lambda x: (x["_score"], x.get("height") or 0), reverse=True)
    return out


def _search_video_sources(queries, per_page, collect, log):
    """Опрашивает цепочку видеоисточников; отказавшие отключаются до конца
    запуска, чтобы их повторный дёрганье не съедало минуты и лимиты."""
    for name, search in _video_sources():
        if name in _dead_providers:
            continue
        for q in queries:
            try:
                hits = search(q, per_page=per_page)
            except urllib.error.HTTPError as e:
                if e.code in BAN_HTTP:
                    _dead_providers.add(name)
                    log(f"  {name}: недоступен (HTTP {e.code}); "
                        "источник отключён до конца запуска")
                    break
                log(f"  {name}: поиск '{q}' не удался: {e}")
                continue
            except Exception as e:
                log(f"  {name}: поиск '{q}' не удался: {e}")
                continue
            collect(hits)


def _normalise_tags(value):
    return re.sub(r"\s+", " ", re.sub(r"[-_/]+", " ", (value or "").lower())).strip()


def _has_any_tag(tags, words):
    tags = _normalise_tags(tags)
    return any(re.search(r"\b" + re.escape(_normalise_tags(w)) + r"\b", tags)
               for w in words or [])


_AMBIGUOUS_SCENE_TAGS = {
    "animal", "animals", "nature", "signal", "system", "space", "scene",
    "photo", "image", "picture", "history", "mystery", "incident", "event",
    "movie", "film", "cinema", "horror", "dark", "night", "science",
    "historical", "vintage", "people", "man", "woman", "city", "water",
}

_REAL_ISS_REJECT = (
    "futuristic", "sci fi", "science fiction", "fantasy", "alien",
    "extraterrestrial", "ufo", "bird",
)

_VISUAL_DISAMBIGUATION = (
    {
        "trigger": ("wow", "signal"),
        "accept": (
            "wow", "big ear", "jerry ehman", "ehman", "radio telescope",
            "radio astronomy", "observatory", "computer printout", "6equj5",
            "hydrogen line", "1420 mhz", "seti",
        ),
        "reject": (
            "railway", "railroad", "train", "locomotive", "traffic light",
            "signal system", "audio", "wow flutter", "sound mixer", "concert",
        ),
    },
    # Для реальной МКС недостаточно общего тега space station: фантастическая
    # станция, инопланетный пейзаж или птица не иллюстрируют быт экипажа.
    {"trigger": ("international", "space", "station"), "reject": _REAL_ISS_REJECT},
    {"trigger": ("мкс",), "reject": _REAL_ISS_REJECT},
    # Расчёты Цвикки ищем в астрономии, а не в случайных пейзажах пустыни.
    {"trigger": ("цвикки",),
     "accept": ("zwicky", "coma cluster", "galaxy", "galaxies", "astronomer",
                "observatory", "telescope"),
     "reject": ("desert", "sand", "dune", "dunes")},
    {"trigger": ("zwicky",),
     "accept": ("zwicky", "coma cluster", "galaxy", "galaxies", "astronomer",
                "observatory", "telescope"),
     "reject": ("desert", "sand", "dune", "dunes")},
    # Если диктор прямо называет рыжую лису, полярная лиса не подходит даже
    # при совпадающем общем теге fox. Без accept правило только отбраковывает.
    {"trigger": ("red", "fox"), "reject": ("arctic fox", "polar fox", "white fox")},
    {"trigger": ("рыж", "лис"), "reject": ("arctic fox", "polar fox", "white fox")},
)


def _visual_word_hit(haystack, word):
    word = _normalise_tags(word)
    prefix = word[:8] if len(word) > 8 else word
    return bool(prefix and re.search(r"\b" + re.escape(prefix), haystack))


def _disambiguation_ok(tags, scene):
    """Правила «сигнал Вау против железной дороги» применяются всегда.
    Возвращает False при отбраковке; "accept", когда правило само подтвердило
    кандидата (тогда must_tags не нужны); True, если правило не сработало."""
    tags = _normalise_tags(tags)
    source = _normalise_tags(" ".join(
        [str(scene.get("text") or "")] + list(scene.get("queries") or [])))
    for rule in _VISUAL_DISAMBIGUATION:
        if all(_visual_word_hit(source, word) for word in rule["trigger"]):
            if any(_normalise_tags(term) in tags for term in rule["reject"]):
                return False
            if rule.get("accept"):
                return ("accept" if any(
                    _normalise_tags(term) in tags for term in rule["accept"])
                    else False)
    return True


def _scene_matches(tags, scene):
    """Теги должны подтверждать именно сцену; общего слова недостаточно."""
    verdict = _disambiguation_ok(tags, scene)
    if not verdict:
        return False
    if verdict == "accept":
        return True
    tags = _normalise_tags(tags)
    required = []
    for word in scene.get("must_tags") or []:
        word = _normalise_tags(word)
        if len(word) >= 3 and word not in _AMBIGUOUS_SCENE_TAGS:
            required.append(word)
    if not required:
        return False
    return all(_has_any_tag(tags, [word]) for word in required)


def specific_subject_tags(words):
    """Глобальный фильтр объекта не должен опираться на movie/space/animal."""
    return [_normalise_tags(w) for w in words or []
            if len(_normalise_tags(w)) >= 3
            and _normalise_tags(w) not in _AMBIGUOUS_SCENE_TAGS]


# Общие слова могут объединять разные виды. Таблица расширяется новыми
# подтверждёнными парами, а проверка одинаково работает для видео и фото.
_SUBJECT_TAG_CONFLICTS = {
    "panda": (r"\bred\s+pandas?\b", r"\blesser\s+pandas?\b", r"\bailurus\b",
              r"\baliens?\b", r"\bextraterrestrials?\b", r"\bufos?\b"),
    "giant panda": (r"\bred\s+pandas?\b", r"\blesser\s+pandas?\b", r"\bailurus\b",
                    r"\baliens?\b", r"\bextraterrestrials?\b", r"\bufos?\b"),
}


def _has_required_subject(tags, required_tags):
    """Совпадение общего тега не должно маскировать конфликтующий вид."""
    normalised = _normalise_tags(tags)
    if not _has_any_tag(normalised, required_tags):
        return False
    for required in required_tags or []:
        key = _normalise_tags(required)
        if key in _SUBJECT_TAG_CONFLICTS and _has_any_tag(normalised, [key]):
            if any(re.search(pattern, normalised)
                   for pattern in _SUBJECT_TAG_CONFLICTS[key]):
                return False
    return True


def _candidates(hits, tag_words, want_portrait, seen_ids, required_tags=None, scene=None):
    """Отфильтрованные кандидаты Pixabay Video.
    tag_words проверяют содержимое сцены, required_tags — главный объект темы."""
    out = []
    for hit in hits:
        vid = hit.get("id")
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)
        tags = (hit.get("tags") or "").lower()
        if scene is not None:
            if not _scene_matches(tags, scene):
                continue
        elif tag_words and not _has_any_tag(tags, tag_words):
            continue
        if required_tags and not _has_required_subject(tags, required_tags):
            continue
        dur = hit.get("duration", 0)
        if not isinstance(dur, (int, float)) or dur < 3:
            continue
        vids = hit.get("videos") or {}
        rend = vids.get("medium") or vids.get("large") or vids.get("small")
        if not rend or not rend.get("url"):
            continue
        w, h = rend.get("width", 0), rend.get("height", 0)
        if min(w, h) < 500:
            continue
        score = 1 if (h > w) == want_portrait else 0
        out.append((score, h, dur, rend["url"], vid, tags[:60]))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return out


def _photo(provider, pid, url, width, height, tags, credit, **extra):
    item = {"id": f"{provider}_{pid}", "provider": provider, "url": url,
            "width": width or 0, "height": height or 0,
            "tags": (tags or "").lower(), "credit": credit or provider}
    item.update(extra)
    return item


def _pixabay_photo_search(query, per_page=30, portrait=True):
    key = os.environ.get("PIXABAY_KEY")
    if not key:
        return []
    params = urllib.parse.urlencode({
        "key": key, "q": query, "per_page": per_page, "image_type": "photo",
        "safesearch": "true", "orientation": "vertical" if portrait else "horizontal"})
    hits = _get_json("https://pixabay.com/api/?" + params, tries=2, timeout=20).get("hits", [])
    out = []
    for h in hits:
        url = h.get("largeImageURL") or h.get("webformatURL")
        if url:
            out.append(_photo(
                "pixabay", h.get("id"), url, h.get("imageWidth"), h.get("imageHeight"),
                h.get("tags"), f"{h.get('user', 'Pixabay')} / Pixabay: {h.get('pageURL', '')}"))
    return out


def _pexels_photo_search(query, per_page=30, portrait=True):
    key = os.environ.get("PEXELS_KEY")
    if not key:
        return []
    params = urllib.parse.urlencode({
        "query": query, "per_page": min(per_page, 80),
        "orientation": "portrait" if portrait else "landscape", "size": "medium"})
    data = _get_json("https://api.pexels.com/v1/search?" + params, tries=2,
                     headers={"Authorization": key}, timeout=20)
    out = []
    for h in data.get("photos", []):
        src = h.get("src") or {}
        url = src.get("large2x") or src.get("large") or src.get("original")
        if url:
            out.append(_photo(
                "pexels", h.get("id"), url, h.get("width"), h.get("height"), h.get("alt"),
                f"{h.get('photographer', 'Автор')} / Pexels: {h.get('url', '')}"))
    return out


def _unsplash_photo_search(query, per_page=30, portrait=True):
    key = os.environ.get("UNSPLASH_ACCESS_KEY") or os.environ.get("UNSPLASH_KEY")
    if not key:
        return []
    params = urllib.parse.urlencode({
        "query": query, "per_page": min(per_page, 30), "content_filter": "high",
        "orientation": "portrait" if portrait else "landscape"})
    data = _get_json("https://api.unsplash.com/search/photos?" + params, tries=2,
                     headers={"Authorization": "Client-ID " + key}, timeout=20)
    out = []
    for h in data.get("results", []):
        urls, links = h.get("urls") or {}, h.get("links") or {}
        url = urls.get("regular") or urls.get("full")
        if not url:
            continue
        user = h.get("user") or {}
        tags = " ".join([h.get("alt_description") or "", h.get("description") or ""] +
                        [t.get("name", "") for t in h.get("tags") or []])
        item = _photo(
            "unsplash", h.get("id"), url, h.get("width"), h.get("height"), tags,
            f"{user.get('name', 'Автор')} / Unsplash: {links.get('html', '')}",
            download_location=links.get("download_location"), access_key=key)
        out.append(item)
    return out


def _openverse_photo_search(query, per_page=30, portrait=True):
    params = urllib.parse.urlencode({
        "q": query, "page_size": min(per_page, 50), "mature": "false",
        "aspect_ratio": "tall" if portrait else "wide"})
    headers = {}
    token = os.environ.get("OPENVERSE_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    data = _get_json("https://api.openverse.org/v1/images/?" + params, tries=2,
                     headers=headers, timeout=20)
    out = []
    for h in data.get("results", []):
        url = h.get("url") or h.get("thumbnail")
        if not url:
            continue
        tags = " ".join([h.get("title") or ""] +
                        [t.get("name", "") for t in h.get("tags") or []])
        license_name = " ".join(str(x or "") for x in
                                (h.get("license"), h.get("license_version"))).strip()
        credit = (f"{h.get('title') or 'Изображение'} — {h.get('creator') or 'автор не указан'}, "
                  f"{license_name or 'лицензия на странице источника'}: "
                  f"{h.get('foreign_landing_url') or h.get('url')} {h.get('license_url') or ''}")
        out.append(_photo("openverse", h.get("id"), url, h.get("width"), h.get("height"),
                          tags, credit))
    return out


def _wikimedia_photo_search(query, per_page=30, portrait=True):
    params = urllib.parse.urlencode({
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "search", "gsrsearch": query + " filetype:bitmap",
        "gsrnamespace": "6", "gsrlimit": min(per_page, 50), "prop": "imageinfo",
        "iiprop": "url|size|mime", "iiurlwidth": "1600"})
    data = _get_json("https://commons.wikimedia.org/w/api.php?" + params, tries=2, timeout=20)
    pages = (data.get("query") or {}).get("pages") or []
    out = []
    for h in pages:
        info = (h.get("imageinfo") or [{}])[0]
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        title = h.get("title") or "Wikimedia Commons"
        out.append(_photo(
            "wikimedia", h.get("pageid"), url,
            info.get("thumbwidth") or info.get("width"),
            info.get("thumbheight") or info.get("height"), title,
            f"{title} / Wikimedia Commons: {info.get('descriptionurl', '')}"))
    return out


def _wordpress_photo_search(query, per_page=30, portrait=True):
    params = urllib.parse.urlencode({
        "search": query, "per_page": min(per_page, 50), "_embed": "1"})
    data = _get_json("https://wordpress.org/photos/wp-json/wp/v2/photos?" + params,
                     tries=2, timeout=20)
    out = []
    for h in data if isinstance(data, list) else []:
        embedded = h.get("_embedded") or {}
        media = (embedded.get("wp:featuredmedia") or [{}])[0]
        details = media.get("media_details") or {}
        sizes = details.get("sizes") or {}
        large = sizes.get("large") or sizes.get("full") or {}
        url = large.get("source_url") or media.get("link")
        if not url:
            continue
        plain = html.unescape(re.sub(r"<[^>]+>", " ", (h.get("content") or {}).get("rendered", "")))
        terms = []
        for group in embedded.get("wp:term") or []:
            terms += [t.get("name", "") for t in group if t.get("taxonomy") == "photo_tag"]
        author = (embedded.get("author") or [{}])[0].get("name", "Автор")
        title = html.unescape((h.get("title") or {}).get("rendered", ""))
        out.append(_photo(
            "wordpress", h.get("id"), url, large.get("width") or details.get("width"),
            large.get("height") or details.get("height"),
            " ".join([title, plain] + terms),
            f"{author} / WordPress Photo Directory: {h.get('link', '')}"))
    return out


def _photo_sources():
    """Источники по очереди. Закрытые сервисы включаются только при наличии ключа."""
    sources = []
    if os.environ.get("PIXABAY_KEY"):
        sources.append(("Pixabay Photos", _pixabay_photo_search))
    if os.environ.get("PEXELS_KEY"):
        sources.append(("Pexels", _pexels_photo_search))
    if os.environ.get("UNSPLASH_ACCESS_KEY") or os.environ.get("UNSPLASH_KEY"):
        sources.append(("Unsplash", _unsplash_photo_search))
    sources += [("Openverse", _openverse_photo_search),
                ("Wikimedia Commons", _wikimedia_photo_search),
                ("WordPress Photos", _wordpress_photo_search)]
    return sources


def _photo_candidates(hits, tag_words, want_portrait, seen_ids, required_tags=None, scene=None):
    out = []
    for hit in hits:
        pid = hit.get("id")
        if not pid or pid in seen_ids or not hit.get("url"):
            continue
        seen_ids.add(pid)
        tags = (hit.get("tags") or "").lower()
        if scene is not None:
            if not _scene_matches(tags, scene):
                continue
        elif tag_words and not _has_any_tag(tags, tag_words):
            continue
        if required_tags and not _has_required_subject(tags, required_tags):
            continue
        w, h = hit.get("width") or 0, hit.get("height") or 0
        if w and h and min(w, h) < 500:
            continue
        score = 1 if w and h and (h > w) == want_portrait else 0
        item = dict(hit)
        item["_score"] = score
        out.append(item)
    out.sort(key=lambda x: (x["_score"], x.get("height") or 0), reverse=True)
    return out


def _image_to_clip(image_path, dest, aspect, seconds=PHOTO_SECONDS):
    """Фотография → MP4, чтобы остальной монтаж работал без отдельной ветки."""
    ffmpeg, _ = _bins()
    w, h = (720, 1280) if aspect == "9:16" else (1280, 720)
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
          f"crop={w}:{h},fps=30,setsar=1,format=yuv420p")
    cmd = [ffmpeg, "-y", "-v", "error", "-loop", "1", "-i", image_path,
           "-t", f"{seconds:.2f}", "-vf", vf, "-an", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "21", "-movflags", "+faststart", dest]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if r.returncode == 0 and os.path.exists(dest) and os.path.getsize(dest) > 5000:
            return True
    except Exception:
        pass
    if os.path.exists(dest):
        os.remove(dest)
    return False


def _save_credit(dest_dir, hit):
    path = os.path.join(dest_dir, "visual_credits.txt")
    line = f"{hit.get('provider')}: {hit.get('credit')}\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)


def _photo_to_clip(hit, dest_dir, aspect, prefix="scene"):
    pid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(hit.get("id")))
    ext = os.path.splitext(urllib.parse.urlparse(hit["url"]).path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    image = os.path.join(dest_dir, f"{prefix}_{pid}{ext}")
    dest = os.path.join(dest_dir, f"{prefix}_{pid}.mp4")
    if hit.get("download_location"):
        try:
            _get_json(hit["download_location"], tries=1,
                      headers={"Authorization": "Client-ID " + hit["access_key"]}, timeout=15)
        except Exception:
            pass
    if not _download(hit["url"], image, tries=2, min_bytes=10000):
        return None
    try:
        if not _image_to_clip(image, dest, aspect):
            return None
        bright = _brightness(dest)
        if bright is not None and bright < MIN_BRIGHTNESS:
            os.remove(dest)
            return None
        _save_credit(dest_dir, hit)
        return dest
    finally:
        if os.path.exists(image):
            os.remove(image)


def _fetch_photos(queries, tag_words, dest_dir, aspect="9:16", required_tags=None,
                  used_ids=None, max_photos=1, need_seconds=PHOTO_SECONDS,
                  prefix="scene", log=print, scene=None):
    """Перебирает сервисы и скачивает подходящие фото. Возвращает (пути, секунды)."""
    os.makedirs(dest_dir, exist_ok=True)
    want_portrait = aspect == "9:16"
    used_ids = used_ids if used_ids is not None else set()
    seen = set()
    paths, total = [], 0.0
    for provider, search in _photo_sources():
        if provider in _dead_providers:
            continue
        candidates = []
        for q in queries:
            try:
                hits = search(q, per_page=30, portrait=want_portrait)
            except urllib.error.HTTPError as e:
                if e.code in BAN_HTTP:
                    _dead_providers.add(provider)
                    log(f"  {provider}: недоступен (HTTP {e.code}); "
                        "источник отключён до конца запуска")
                    break
                log(f"  {provider}: поиск '{q}' не удался: {e}")
                continue
            except Exception as e:
                log(f"  {provider}: поиск '{q}' не удался: {e}")
                continue
            candidates += _photo_candidates(hits, tag_words, want_portrait, seen,
                                            required_tags=required_tags, scene=scene)
        candidates.sort(key=lambda x: (x["_score"], x.get("height") or 0), reverse=True)
        for hit in candidates[:max(6, max_photos * 2)]:
            if hit["id"] in used_ids:
                continue
            path = _photo_to_clip(hit, dest_dir, aspect, prefix=prefix)
            if not path:
                continue
            used_ids.add(hit["id"])
            paths.append(path)
            total += PHOTO_SECONDS
            log(f"  {provider}: фото {hit['id']} → видеофрагмент ({hit.get('tags', '')[:60]})")
            if len(paths) >= max_photos or total >= need_seconds:
                return paths, total
    return paths, total


def make_scene_card(scene, dest_dir, aspect="9:16", index=0, total=None,
                    infographic=False):
    """Безопасный фон; infographic=True создаёт короткую различимую сцену."""
    os.makedirs(dest_dir, exist_ok=True)
    ffmpeg, _ = _bins()
    w, h = (720, 1280) if aspect == "9:16" else (1280, 720)
    stem = f"{'infographic' if infographic else 'card'}_{index:02d}"
    dest = os.path.join(dest_dir, stem + ".mp4")
    srt_name = stem + ".srt"
    srt_path = os.path.join(dest_dir, srt_name)
    text = str(scene.get("text") or "Тема видео").strip()
    if infographic:
        label = str(scene.get("item") or "").strip()
        if not label:
            label = re.split(r"(?<=[.!?…])\s+", text, maxsplit=1)[0]
            label = " ".join(label.split()[:10])
            if len(label.split()) == 10 and len(text.split()) > 10:
                label += "…"
        if total:
            label = f"СЦЕНА {index + 1}/{total}\n{label}"
        text = label
    width = (24 if infographic else 28) if aspect == "9:16" else (50 if infographic else 58)
    wrapped = "\n".join(textwrap.wrap(text, width=width)[:(6 if infographic else 9)])
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(f"1\n00:00:00,000 --> 00:00:{int(PHOTO_SECONDS):02d},000\n{wrapped}\n")
    # libass заметно увеличивает текст при последующем апскейле. Для длинной
    # горизонтальной карточки девять строк при FontSize=24 выходят за нижний край.
    # Компактный шрифт и поля сохраняют весь текст внутри обоих форматов.
    font_size = (12 if infographic else 10) if aspect == "9:16" else (18 if infographic else 16)
    style = (f"FontName=Arial,FontSize={font_size},PrimaryColour=&HFFFFFF,"
             "OutlineColour=&H90000000,BorderStyle=1,Outline=1,Shadow=0,"
             "Alignment=5,MarginL=45,MarginR=45,MarginV=80,WrapStyle=0")
    palette = ("0x18324a", "0x3b244d", "0x17453d", "0x4b3020", "0x263a5d", "0x4a2332")
    background = palette[index % len(palette)] if infographic else "0x18202c"
    cmd = [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
           f"color=c={background}:s={w}x{h}:d={PHOTO_SECONDS}",
           "-vf", f"subtitles='{srt_name}':force_style='{style}'",
           "-t", f"{PHOTO_SECONDS:.2f}", "-an", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", dest]
    try:
        result = subprocess.run(cmd, cwd=dest_dir, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=180)
        if (result.returncode == 0 and os.path.exists(dest)
                and os.path.getsize(dest) > 5000):
            return dest
        raise RuntimeError("Не удалось создать текстовую карточку: "
                           + (result.stderr or "ffmpeg завершился без файла")[-500:])
    finally:
        if os.path.exists(srt_path):
            os.remove(srt_path)


def fetch_scene_clip(scene, dest_dir, used_ids=None, aspect="9:16", log=print,
                     required_tags=None, fallback=None):
    """Один клип строго под сцену и главный объект темы.
    Если строгий поиск пуст, повторяем его по главному объекту темы
    (fallback = (queries, must_tags) от make_visual_queries): любой реальный
    кадр главного объекта лучше текстовой карточки. None — ничего не подошло."""
    clip = _fetch_scene_clip_once(scene, dest_dir, used_ids, aspect, log,
                                  required_tags)
    if clip:
        return clip
    queries, tags = fallback if fallback else ([], [])
    if queries:
        relaxed = dict(scene, queries=list(queries), must_tags=list(tags or []))
        log(f"  сцена «{scene['text'][:45]}…» — строгий поиск пуст, "
            "пробую кадры главного объекта темы")
        clip = _fetch_scene_clip_once(relaxed, dest_dir, used_ids, aspect, log,
                                      required_tags)
        if clip:
            return clip
    log(f"  сцена «{scene['text'][:45]}…» — материалов во всех источниках не нашлось")
    return None


def _fetch_scene_clip_once(scene, dest_dir, used_ids, aspect, log, required_tags):
    """Один проход: видеоисточники по очереди → фотографии из цепочки
    источников. None — ничего не подошло."""
    os.makedirs(dest_dir, exist_ok=True)
    want_portrait = aspect == "9:16"
    seen = set()
    cands = []

    def collect(hits):
        cands.extend(_video_candidates(
            hits, scene.get("must_tags", []), want_portrait, seen,
            required_tags=required_tags, scene=scene))

    _search_video_sources(scene.get("queries", []), 30, collect, log)
    cands.sort(key=lambda x: (x["_score"], x.get("height") or 0), reverse=True)
    if used_ids is None:
        used_ids = set()
    for hit in cands[:6]:
        if hit["id"] in used_ids:
            continue
        safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(hit["id"]))
        dest = os.path.join(dest_dir, f"scene_{safe_id}.mp4")
        if not _download(hit["url"], dest):
            continue
        bright = _brightness(dest)
        if bright is not None and bright < MIN_BRIGHTNESS:
            log(f"  клип {hit['id']}: пропуск, слишком тёмный ({bright:.0f})")
            os.remove(dest)
            continue
        used_ids.add(hit["id"])
        log(f"  сцена «{scene['text'][:45]}…» → {hit['provider']} "
            f"клип {hit['id']} ({hit['tags'][:60]})")
        _save_credit(dest_dir, hit)
        return dest
    photos, _ = _fetch_photos(
        scene.get("queries", []), scene.get("must_tags", []), dest_dir, aspect,
        required_tags=required_tags, used_ids=used_ids, max_photos=1,
        need_seconds=PHOTO_SECONDS, prefix="scene", log=log, scene=scene)
    if photos:
        return photos[0]
    return None


def fetch_clips(queries, tag_words, need_seconds, dest_dir, aspect="9:16",
                max_clips=22, log=print):
    """Тематический пул: видеоисточники по очереди, затем фото из сервисов."""
    os.makedirs(dest_dir, exist_ok=True)
    tag_words = [w.lower() for w in tag_words]
    want_portrait = aspect == "9:16"
    seen_ids = set()
    picked = []

    def collect(hits):
        picked.extend(_video_candidates(hits, tag_words, want_portrait, seen_ids))

    log("Видеоисточники: " + ", ".join(name for name, _ in _video_sources()))
    _search_video_sources(queries, 50, collect, log)

    picked.sort(key=lambda x: (x["_score"], x.get("height") or 0), reverse=True)
    paths, total = [], 0.0
    for hit in picked:
        if total >= need_seconds or len(paths) >= max_clips:
            break
        safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(hit["id"]))
        dest = os.path.join(dest_dir, f"clip_{safe_id}.mp4")
        if _download(hit["url"], dest):
            bright = _brightness(dest)
            if bright is not None and bright < MIN_BRIGHTNESS:
                log(f"  клип {hit['id']}: пропуск, слишком тёмный (яркость {bright:.0f})")
                os.remove(dest)
                continue
            paths.append(dest)
            total += hit.get("duration") or 10
            log(f"  {hit['provider']} клип {hit['id']}: "
                f"{hit.get('duration', 0):.0f}с ({hit['tags'][:60]})")
            _save_credit(dest_dir, hit)
    if total < need_seconds and len(paths) < max_clips:
        photos, photo_seconds = _fetch_photos(
            queries, tag_words, dest_dir, aspect, used_ids=seen_ids,
            max_photos=max_clips - len(paths), need_seconds=need_seconds - total,
            prefix="clip", log=log)
        paths += photos
        total += photo_seconds
    log(f"Материалы: {len(paths)} фрагментов, ~{total:.0f}с (нужно {need_seconds:.0f}с)")
    if not paths:
        raise RuntimeError("Не удалось скачать подходящие материалы ни из одного источника")
    return paths
