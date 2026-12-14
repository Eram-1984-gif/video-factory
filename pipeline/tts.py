# -*- coding: utf-8 -*-
"""Озвучка через edge-tts с субтитрами (SubMaker) и ретраями."""
import os, time

VOICE = "ru-RU-SvetlanaNeural"


def synthesize(text, audio_path, srt_path, voice=VOICE, attempts=5, log=print):
    import edge_tts
    last = None
    for i in range(1, attempts + 1):
        try:
            comm = edge_tts.Communicate(text, voice, boundary="WordBoundary")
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
            log(f"TTS: озвучка готова ({voice})")
            return
        except Exception as e:
            last = e
            log(f"TTS: попытка {i}/{attempts} упала ({e}), пауза 30с...")
            time.sleep(30)
    raise RuntimeError(f"Озвучка не удалась после {attempts} попыток: {last}")
