# -*- coding: utf-8 -*-
"""Озвучка Edge с субтитрами и автоматическим переходом на Gemini TTS.
Временный сбой Microsoft не должен останавливать ежедневный выпуск."""
import base64
import os
import re
import subprocess
import time

VOICE = "ru-RU-SvetlanaNeural"
ALT_VOICES = ["ru-RU-DariyaNeural", "ru-RU-DmitryNeural"]
GEMINI_TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL") or "gemini-3.8-flash-tts"
GEMINI_TTS_VOICE = os.environ.get("GEMINI_TTS_VOICE") or "Kore"


def spoken_text(text):
    """Отдельное произношение каталожных имён; экранный текст остаётся точным."""
    speech = str(text or "")
    replacements = (
        (r"\bKOI\b", "кей оу ай"),
        (r"\bKepler\b", "Кеплер"),
        (r"\bGliese\b", "Глизе"),
        (r"\bHD\b", "эйч ди"),
    )
    for pattern, replacement in replacements:
        speech = re.sub(pattern, replacement, speech, flags=re.IGNORECASE)
    letters = {"b": "бэ", "c": "цэ", "d": "дэ", "f": "эф", "g": "джи"}
    speech = re.sub(r"\b([bcdfg])\b", lambda m: letters[m.group(1).lower()],
                    speech, flags=re.IGNORECASE)
    return speech


def _restore_display_subtitles(display_text, speech_text, audio_path, srt_path):
    """После озвучки возвращает в субтитры исходные KOI/Kepler/Gliese-обозначения."""
    if display_text == speech_text:
        return
    from . import stock_fetch

    duration = stock_fetch.clip_duration(audio_path)
    _write_approximate_srt(display_text, srt_path, duration)


def _edge_synthesize(text, audio_path, srt_path, voice, attempts, log):
    import edge_tts

    last = None
    for i in range(1, attempts + 1):
        cur = voice if i % 3 != 0 else ALT_VOICES[(i // 3 - 1) % len(ALT_VOICES)]
        try:
            comm = edge_tts.Communicate(text, cur, boundary="WordBoundary")
            sub = edge_tts.SubMaker()
            with open(audio_path, "wb") as f:
                for chunk in comm.stream_sync():
                    if chunk["type"] == "audio":
                        f.write(chunk.get("data") or chunk.get("content"))
                    elif chunk["type"] == "WordBoundary":
                        sub.feed(chunk)
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(sub.get_srt())
            _split_long_srt(srt_path)
            if not os.path.exists(audio_path) or os.path.getsize(audio_path) < 20000:
                raise RuntimeError("файл озвучки подозрительно маленький")
            log(f"TTS: озвучка готова ({cur})")
            return
        except Exception as e:
            last = e
            log(f"TTS Edge: попытка {i}/{attempts} ({cur}) упала: {str(e)[:500]}")
            if i < attempts:
                pause = min(10 * i, 30)
                log(f"TTS Edge: пауза {pause}с...")
                time.sleep(pause)
    raise RuntimeError(f"Edge TTS не ответил после {attempts} попыток: {last}")


def _gemini_audio(payload):
    """Достаёт аудиоблок Interactions API и проверяет base64."""
    blocks = []
    for step in (payload or {}).get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            if block.get("type") == "audio" and block.get("data"):
                blocks.append(block["data"])
    if not blocks:
        raise RuntimeError("Gemini TTS вернул ответ без аудиоблока")
    raw = base64.b64decode(blocks[-1], validate=True)
    if not raw:
        raise RuntimeError("Gemini TTS вернул пустое аудио")
    return raw


def _pcm_to_mp3(raw, audio_path):
    """Gemini отдаёт WAV или PCM 24 кГц/mono; конвейеру нужен обычный MP3."""
    from . import stock_fetch

    src = audio_path + ".gemini.raw"
    with open(src, "wb") as f:
        f.write(raw)
    ffmpeg, _ = stock_fetch._bins()
    try:
        cmd = [ffmpeg, "-y", "-v", "error"]
        if raw[:4] != b"RIFF":
            cmd += ["-f", "s16le", "-ar", "24000", "-ac", "1"]
        cmd += ["-i", src, "-ar", "44100", "-ac", "2",
                "-c:a", "libmp3lame", "-b:a", "160k", audio_path]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if result.returncode != 0:
            raise RuntimeError("ffmpeg не смог преобразовать Gemini TTS: "
                               + (result.stderr or "")[-500:])
    finally:
        try:
            os.remove(src)
        except FileNotFoundError:
            pass


def _srt_time(seconds):
    total_ms = max(0, round(seconds * 1000))
    hours, total_ms = divmod(total_ms, 3600000)
    minutes, total_ms = divmod(total_ms, 60000)
    secs, millis = divmod(total_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _srt_seconds(value):
    hours, minutes, rest = value.strip().split(":")
    seconds, millis = rest.split(",")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000


def _split_long_srt(srt_path, max_words=5):
    """Делит длинные cue Edge на короткие фразы, сохраняя общий тайминг."""
    with open(srt_path, encoding="utf-8") as f:
        raw = f.read().replace("\r\n", "\n").strip()
    rows = []
    for block in raw.split("\n\n"):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        start_raw, end_raw = [x.strip() for x in lines[timing_index].split("-->")]
        start, end = _srt_seconds(start_raw), _srt_seconds(end_raw)
        words = " ".join(lines[timing_index + 1:]).split()
        groups = [" ".join(words[i:i + max_words])
                  for i in range(0, len(words), max_words)]
        if not groups:
            continue
        weights = [max(1, len(group)) for group in groups]
        total_weight = sum(weights)
        cursor = start
        for group_index, (group, weight) in enumerate(zip(groups, weights)):
            group_end = (end if group_index == len(groups) - 1 else
                         cursor + (end - start) * weight / total_weight)
            rows.append((cursor, group_end, group))
            cursor = group_end
    if not rows:
        raise RuntimeError("Edge TTS вернул пустые или некорректные субтитры")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(
            f"{index}\n{_srt_time(start)} --> {_srt_time(end)}\n{group}"
            for index, (start, end, group) in enumerate(rows, 1)) + "\n")


def _write_approximate_srt(text, srt_path, duration):
    """У Gemini нет word boundaries: равномерно распределяем короткие фразы по аудио."""
    words = text.split()
    groups = [" ".join(words[i:i + 5]) for i in range(0, len(words), 5)]
    if not groups or duration <= 0:
        raise RuntimeError("Не удалось построить субтитры для Gemini TTS")
    weights = [max(1, len(group)) for group in groups]
    total_weight = sum(weights)
    cursor = 0.0
    rows = []
    for index, (group, weight) in enumerate(zip(groups, weights), 1):
        end = duration if index == len(groups) else cursor + duration * weight / total_weight
        rows.append(f"{index}\n{_srt_time(cursor)} --> {_srt_time(end)}\n{group}\n")
        cursor = end
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(rows))


def _gemini_synthesize(text, audio_path, srt_path, attempts, log):
    import requests
    from . import stock_fetch

    key = os.environ.get("GEMINI_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("для запасной озвучки не задан GEMINI_KEY")
    body = {
        "model": GEMINI_TTS_MODEL,
        "input": [{"type": "user_input", "content": [{"type": "text", "text": text}]}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": GEMINI_TTS_VOICE}]},
    }
    last = None
    for attempt in range(1, attempts + 1):
        try:
            response = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                headers={"x-goog-api-key": key}, json=body, timeout=180)
            if response.status_code >= 300:
                message = f"Gemini TTS HTTP {response.status_code}: {response.text[:400]}"
                if response.status_code not in (429, 500, 502, 503, 504):
                    raise RuntimeError(message)
                last = RuntimeError(message)
            else:
                raw = _gemini_audio(response.json())
                _pcm_to_mp3(raw, audio_path)
                if not os.path.exists(audio_path) or os.path.getsize(audio_path) < 20000:
                    raise RuntimeError("файл Gemini TTS подозрительно маленький")
                duration = stock_fetch.clip_duration(audio_path)
                _write_approximate_srt(text, srt_path, duration)
                log(f"TTS: запасная озвучка Gemini готова ({GEMINI_TTS_VOICE})")
                return
        except Exception as e:
            last = e
        log(f"TTS Gemini: попытка {attempt}/{attempts} упала: {str(last)[:500]}")
        if attempt < attempts:
            pause = min(5 * 2 ** (attempt - 1), 30)
            time.sleep(pause)
    raise RuntimeError(f"Gemini TTS не ответил после {attempts} попыток: {last}")


def synthesize(text, audio_path, srt_path, voice=VOICE, attempts=3, log=print):
    """Сначала Edge, затем Gemini; на экране сохраняются исходные обозначения."""
    display_text = str(text or "")
    speech_text = spoken_text(display_text)
    try:
        _edge_synthesize(speech_text, audio_path, srt_path, voice, attempts, log)
        _restore_display_subtitles(display_text, speech_text, audio_path, srt_path)
        return "edge"
    except Exception as edge_error:
        edge_failure = edge_error
        log(f"TTS: Edge недоступен, переключаюсь на Gemini: {str(edge_failure)[:500]}")
    try:
        _gemini_synthesize(speech_text, audio_path, srt_path, attempts=4, log=log)
        _restore_display_subtitles(display_text, speech_text, audio_path, srt_path)
        return "gemini"
    except Exception as gemini_error:
        raise RuntimeError(
            f"Оба движка озвучки недоступны. Edge: {edge_failure}. "
            f"Gemini: {gemini_error}") from gemini_error
