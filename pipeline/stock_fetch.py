# -*- coding: utf-8 -*-
"""Загрузчик стоковых клипов с Pixabay с проверкой тегов и яркости.
Ключ берётся из переменной окружения PIXABAY_KEY."""
import json, os, shutil, subprocess, time, urllib.parse, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}
MIN_BRIGHTNESS = 45  # средняя яркость кадра 0-255; ниже — почти чёрное видео

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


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
        r = subprocess.run(
            [FFMPEG, "-v", "info", "-sseof", "-2", "-i", path,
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
    # Способ 1: ffprobe
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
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
        r = subprocess.run([FFMPEG, "-i", path],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        m = _re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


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
        url = (f"https://pixabay.com/api/videos/?key={key}"
               f"&q={urllib.parse.quote(q)}&per_page=50&safesearch=true")
        try:
            data = _get_json(url)
        except Exception as e:
            log(f"Pixabay поиск '{q}' не удался: {e}")
            continue
        for hit in data.get("hits", []):
            vid = hit.get("id")
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)
            tags = (hit.get("tags") or "").lower()
            if tag_words and not any(w in tags for w in tag_words):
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
            portrait = h > w
            score = 1 if portrait == want_portrait else 0
            picked.append((score, h, dur, rend["url"], vid, tags[:50]))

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
