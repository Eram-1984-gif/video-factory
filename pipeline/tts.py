# -*- coding: utf-8 -*-
"""Озвучка через edge-tts с субтитрами (SubMaker) и ретраями.
Сервис Microsoft периодически рвёт соединение (close code 1006) —
поэтому: ротация голосов, нарастающие паузы, больше попыток."""
import os, time

VOICE = "ru-RU-SvetlanaNeural"
# Запасные голоса — на случай, если основной временно блокируют
ALT_VOICES = ["ru-RU-DariyaNeural", "ru-RU-DmitryNeural"]


def synthesize(text, audio_path, srt_path, voice=VOICE, attempts=9, log=print):
    import edge_tts
    last = None
    for i in range(1, attempts + 1):
        # каждую третью попытку меняем голос — помогает при блокировке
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
            if not os.path.exists(audio_path) or os.path.getsize(audio_path) < 20000:
                raise RuntimeError("файл озвучки подозрительно маленький")
            log(f"TTS: озвучка готова ({cur})")
            return
        except Exception as e:
            last = e
            pause = min(30 * i, 120)
            log(f"TTS: попытка {i}/{attempts} ({cur}) упала ({e}), "
                f"пауза {pause}с...")
            time.sleep(pause)
    raise RuntimeError(f"Озвучка не удалась после {attempts} попыток: {last}")
