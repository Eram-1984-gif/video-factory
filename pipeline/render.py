# -*- coding: utf-8 -*-
"""Сборка ролика: клипы → нарезка под озвучку → склейка → субтитры → звук.
Один вызов ffmpeg, жёсткие склейки (для shorts это норм), субтитры слово-за-словом.
render() — клипы в случайном порядке (старый режим);
render_scenes() — клипы в порядке сцен озвучки (визуал следует за текстом)."""
import os, random, subprocess

from . import stock_fetch

SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080)}


def _assemble(segs, clips, audio_path, srt_path, out_path, aspect, total, log):
    """Общая сборка ffmpeg из готового плана сегментов."""
    W, H = SIZES[aspect]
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


def render(clips, audio_path, srt_path, out_path, aspect="9:16",
           audio_duration=None, log=print):
    """Старый режим: клипы в перемешку равными кусками 3-4.5с."""
    total = (audio_duration or stock_fetch.clip_duration(audio_path)) + 0.8
    if total <= 1:
        raise RuntimeError("Не удалось определить длительность озвучки")

    durs = [max(stock_fetch.clip_duration(c), 1.0) for c in clips]
    order = list(range(len(clips)))
    random.shuffle(order)
    segs = []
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
    return _assemble(segs, clips, audio_path, srt_path, out_path,
                     aspect, total, log)


def render_scenes(scene_plans, audio_path, srt_path, out_path, aspect="9:16",
                  audio_duration=None, log=print):
    """Посценовый монтаж: scene_plans = [(clips_list, duration), ...].
    Клипы идут строго в порядке сцен — визуал совпадает с озвучкой."""
    total = (audio_duration or stock_fetch.clip_duration(audio_path)) + 0.8
    if total <= 1:
        raise RuntimeError("Не удалось определить длительность озвучки")

    plans = [(c, d) for c, d in scene_plans if c and d > 0]
    if not plans:
        raise RuntimeError("Пустой план сцен")
    sum_dur = sum(d for _, d in plans)
    scale = total / sum_dur if sum_dur > 0 else 1.0

    clips, segs = [], []
    for plan_clips, dur in plans:
        dur *= scale
        durs = [max(stock_fetch.clip_duration(c), 1.0) for c in plan_clips]
        idx = [len(clips) + i for i in range(len(plan_clips))]
        clips += plan_clips
        left, i = dur, 0
        while left > 0.3:
            ci = idx[i % len(idx)]
            d_ci = durs[i % len(idx)]
            seg = min(4.5, left, d_ci - 0.1)
            if seg < 0.6:
                seg = min(left, max(d_ci - 0.05, 0.6))
            max_start = max(0.0, d_ci - seg - 0.2)
            start = random.uniform(0, max_start) if max_start > 0 else 0.0
            segs.append((ci, start, seg))
            left -= seg
            i += 1
    return _assemble(segs, clips, audio_path, srt_path, out_path,
                     aspect, total, log)
