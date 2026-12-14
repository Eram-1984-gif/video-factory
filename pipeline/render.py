# -*- coding: utf-8 -*-
"""Сборка ролика: клипы → нарезка под озвучку → склейка → субтитры → звук.
Один вызов ffmpeg, жёсткие склейки (для shorts это норм), субтитры слово-за-словом."""
import os, random, subprocess

from . import stock_fetch

SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080)}


def render(clips, audio_path, srt_path, out_path, aspect="9:16",
           audio_duration=None, log=print):
    W, H = SIZES[aspect]
    total = (audio_duration or stock_fetch.clip_duration(audio_path)) + 0.8
    if total <= 1:
        raise RuntimeError("Не удалось определить длительность озвучки")

    # План нарезки: равные куски 3-4.5с, клипы повторяются с разными стартами
    durs = [max(stock_fetch.clip_duration(c), 1.0) for c in clips]
    order = list(range(len(clips)))
    random.shuffle(order)
    segs = []  # (clip_index, start, length)
    covered, i = 0.0, 0
    while covered < total:
        ci = order[i % len(order)]
        seg = min(4.0, max(3.0, total / max(len(clips), 6)))
        seg = min(seg, durs[ci] - 0.2)
        max_start = max(0.0, durs[ci] - seg - 0.2)
        start = random.uniform(0, max_start) if max_start > 0 else 0.0
        segs.append((ci, start, seg))
        covered += seg
        i += 1

    out_dir = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(out_dir, exist_ok=True)
    # Субтитры: работаем из папки ролика относительными путями —
    # так ffmpeg-фильтр не путается в Windows-путях с двоеточиями
    srt_name = os.path.basename(srt_path)
    ffmpeg, _ = stock_fetch._bins()

    cmd = [ffmpeg, "-y", "-v", "error"]
    for ci, start, seg in segs:
        cmd += ["-ss", f"{start:.2f}", "-t", f"{seg:.2f}", "-i", clips[ci]]
    cmd += ["-i", audio_path]

    parts = []
    for k in range(len(segs)):
        parts.append(
            f"[{k}:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},fps=30,setsar=1,format=yuv420p[v{k}]")
    concat_in = "".join(f"[v{k}]" for k in range(len(segs)))
    parts.append(f"{concat_in}concat=n={len(segs)}:v=1:a=0[cv]")
    # Субтитры только если файл не пустой
    srt_abs = os.path.join(out_dir, srt_name)
    if os.path.exists(srt_abs) and os.path.getsize(srt_abs) > 10:
        style = ("FontName=Arial,FontSize=14,PrimaryColour=&HFFFFFF,"
                 "OutlineColour=&H90000000,BorderStyle=1,Outline=2,Shadow=0,"
                 "Alignment=2,MarginV=" + ("220" if aspect == "9:16" else "90"))
        parts.append(f"[cv]subtitles='{srt_name}':force_style='{style}'[vout]")
    else:
        log("Субтитры пустые — собираем без них")
        parts.append("[cv]null[vout]")
    cmd += ["-filter_complex", ";".join(parts),
            "-map", "[vout]", "-map", f"{len(segs)}:a",
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k",
            "-t", f"{total:.2f}", os.path.basename(out_path)]
    log(f"Рендер: {len(segs)} сегментов, {total:.0f}с, {aspect}...")
    r = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1200)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg упал: " + (r.stderr or "")[-1500:])
    log(f"Рендер готов: {out_path}")
    return out_path
