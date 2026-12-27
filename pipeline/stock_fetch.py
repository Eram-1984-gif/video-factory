# -*- coding: utf-8 -*-
"""Загрузчик стоковых клипов с Pixabay с проверкой тегов и яркости.
Ключ берётся из переменной окружения PIXABAY_KEY."""
import json, os, shutil, subprocess, time, urllib.parse, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}
MIN_BRIGHTNESS = 45  # средняя яркость кадра 0-255; ниже — почти чёрное видео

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
        # ffmpeg из комплекта MoneyPrinterTurbo (лежит рядом с репо)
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
    # Последний шанс: пакетный менеджер (GitHub runner даёт sudo)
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


def _get_json(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5)


def _download(url, dest, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
            if os.path.getsize(dest) > 50000:
                return True
        except Exception:
            time.sleep(5)
    if os.path.exists(dest):
        os.remove(dest)
    return False


def _brightness(path):
    """Средняя яркость кадра из конца клипа. None — не удалось измерить."""
    import re as _re
    try:
        ffmpeg, _ = _bins()
        r = subprocess.run(
            [ffmpeg, "-v", "info", "-sseof", "-2", "-i", path,
             "-frames:v", "1", "-vf", "signalstats,metadata=print",
             "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        m = _re.findall(r"YAVG:([\d.]+)", r.stderr or "")
        if m:
            return float(m[-1])
    except Exception:
        pass
    return None


def clip_duration(path):
    ffmpeg, ffprobe = _bins()
    # Способ 1: ffprobe
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                            "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=30)
        val = r.stdout.strip()
        if val and val != "N/A":
            return float(val)
    except Exception:
        pass
    # Способ 2: парсим "Duration: HH:MM:SS.xx" из stderr ffmpeg
    try:
        import re as _re
        r = subprocess.run([ffmpeg, "-i", path],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        m = _re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _pixabay_search(query, key, per_page=50):
    url = (f"https://pixabay.com/api/videos/?key={key}"
           f"&q={urllib.parse.quote(query)}&per_page={per_page}"
           f"&safesearch=true")
    return _get_json(url).get("hits", [])


def _candidates(hits, tag_words, want_portrait, seen_ids, required_tags=None):
    """Отфильтрованные и отсортированные кандидаты из выдачи Pixabay.
    tag_words проверяют содержимое сцены, required_tags — главный объект темы."""
    import re as _re
    out = []
    for hit in hits:
        vid = hit.get("id")
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)
        tags = (hit.get("tags") or "").lower()

        def has_any(words):
            return any(_re.search(r"\b" + _re.escape(w) + r"\b", tags)
                       for w in words or [])

        # Совпадение по целому слову: 'ant' ≠ 'elephant'. Если заданы обе
        # группы, клип обязан пройти и фильтр сцены, и фильтр темы.
        if tag_words and not has_any(tag_words):
            continue
        if required_tags and not has_any(required_tags):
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


def fetch_scene_clip(scene, dest_dir, used_ids=None, aspect="9:16", log=print,
                     required_tags=None):
    """Один клип строго под сцену и главный объект темы.
    Возвращает путь к файлу или None, если ничего не подошло."""
    key = os.environ.get("PIXABAY_KEY")
    if not key:
        raise RuntimeError("Не задан PIXABAY_KEY")
    os.makedirs(dest_dir, exist_ok=True)
    want_portrait = aspect == "9:16"
    seen = set()
    cands = []
    for q in scene.get("queries", []):
        try:
            hits = _pixabay_search(q, key, per_page=30)
        except Exception as e:
            log(f"  сцена: поиск '{q}' не удался: {e}")
            continue
        cands += _candidates(hits, scene.get("must_tags", []),
                             want_portrait, seen, required_tags=required_tags)
    cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
    if used_ids is None:
        used_ids = set()
    for score, h, dur, url, vid, tags in cands[:6]:
        if vid in used_ids:
            continue
        dest = os.path.join(dest_dir, f"scene_{vid}.mp4")
        if not _download(url, dest):
            continue
        bright = _brightness(dest)
        if bright is not None and bright < MIN_BRIGHTNESS:
            log(f"  клип {vid}: пропуск, слишком тёмный ({bright:.0f})")
            os.remove(dest)
            continue
        used_ids.add(vid)
        log(f"  сцена «{scene['text'][:45]}…» → клип {vid} ({tags})")
        return dest
    log(f"  сцена «{scene['text'][:45]}…» — клипов не нашлось")
    return None


def fetch_clips(queries, tag_words, need_seconds, dest_dir, aspect="9:16",
                max_clips=22, log=print):
    """Качает клипы с Pixabay с проверкой тегов. Возвращает список путей."""
    key = os.environ.get("PIXABAY_KEY")
    if not key:
        raise RuntimeError("Не задан PIXABAY_KEY")
    os.makedirs(dest_dir, exist_ok=True)
    tag_words = [w.lower() for w in tag_words]
    want_portrait = aspect == "9:16"
    seen_ids = set()
    picked = []

    for q in queries:
        try:
            hits = _pixabay_search(q, key)
        except Exception as e:
            log(f"Pixabay поиск '{q}' не удался: {e}")
            continue
        picked += _candidates(hits, tag_words, want_portrait, seen_ids)

    picked.sort(key=lambda x: (x[0], x[1]), reverse=True)
    paths, total = [], 0.0
    for score, h, dur, url, vid, tags in picked:
        if total >= need_seconds or len(paths) >= max_clips:
            break
        dest = os.path.join(dest_dir, f"clip_{vid}.mp4")
        if _download(url, dest):
            bright = _brightness(dest)
            if bright is not None and bright < MIN_BRIGHTNESS:
                log(f"  клип {vid}: пропуск, слишком тёмный (яркость {bright:.0f})")
                os.remove(dest)
                continue
            paths.append(dest)
            total += dur
            log(f"  клип {vid}: {dur:.0f}с ({tags})")
    log(f"Материалы: {len(paths)} клипов, ~{total:.0f}с (нужно {need_seconds:.0f}с)")
    if not paths:
        raise RuntimeError("Не удалось скачать ни одного клипа")
    return paths
