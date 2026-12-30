"""Helper modular untuk Cartoon 2D in 3D World (`c2d`): Draft Auto-Save, Edge-TTS WordBoundary, dan status engine."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


def draft_path(projects_dir: Path) -> Path:
    d = projects_dir / "_c2d_studio"
    d.mkdir(parents=True, exist_ok=True)
    return d / "draft.json"


def save_draft(projects_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    p = draft_path(projects_dir)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(p)}


def load_draft(projects_dir: Path) -> dict[str, Any]:
    p = draft_path(projects_dir)
    if not p.exists():
        return {"ok": False, "draft": None}
    try:
        return {"ok": True, "draft": json.loads(p.read_text(encoding="utf-8"))}
    except Exception:
        return {"ok": False, "draft": None}


def tts_engines_status(base_dir: Path, has_gemini_key: bool) -> dict[str, bool]:
    piper_dir = base_dir / "models" / "piper"
    piper_dir.mkdir(parents=True, exist_ok=True)
    has_piper = bool(shutil.which("piper")) and any(piper_dir.glob("*.onnx"))
    try:
        import edge_tts  # noqa: F401
        has_edge = True
    except Exception:
        has_edge = False
    try:
        import kokoro  # noqa: F401
        import soundfile  # noqa: F401
        has_kokoro = True
    except Exception:
        has_kokoro = False
    return {
        "edge": has_edge,
        "gemini": has_gemini_key,
        "piper": has_piper,
        "kokoro": has_kokoro,
    }


def edge_tts_with_boundaries(
    turns: list[tuple[str, str]],
    pick_profile,
    tmp_dir: Path,
    ffmpeg: str,
    out_wav: Path,
) -> list[dict[str, Any]]:
    """Render msedge-tts per turn sambil menangkap WordBoundary presisi untuk caption 1-2 kata."""
    import edge_tts  # type: ignore

    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    unique_speakers = list(dict.fromkeys(sp for sp, _ in turns))
    sp_idx_map = {sp: i for i, sp in enumerate(unique_speakers)}
    part_wavs: list[Path] = []
    all_words: list[dict[str, Any]] = []
    offset_sec = 0.0

    async def _run_turn(dlg: str, v_name: str, pitch: str, rate: str, p_mp3: Path) -> list[dict[str, Any]]:
        comm = edge_tts.Communicate(dlg, voice=v_name, pitch=pitch, rate=rate)
        words: list[dict[str, Any]] = []
        with open(p_mp3, "wb") as f:
            async for chunk in comm.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    f.write(chunk["data"])
                elif ctype == "WordBoundary":
                    start = float(chunk.get("offset", 0)) / 10_000_000.0
                    dur = float(chunk.get("duration", 0)) / 10_000_000.0
                    wtxt = str(chunk.get("text") or "").strip()
                    if wtxt:
                        words.append({"word": wtxt, "start": start, "end": start + max(0.06, dur)})
        return words

    for ti, (sp, dlg) in enumerate(turns):
        v_name, pitch, rate = pick_profile(sp, sp_idx_map[sp])
        p_mp3 = tmp_dir / f"t_{ti:03d}.mp3"
        p_wav = tmp_dir / f"t_{ti:03d}.wav"
        w_list = asyncio.run(_run_turn(dlg, v_name, pitch, rate, p_mp3))
        subprocess.run([ffmpeg, "-y", "-i", str(p_mp3), "-ac", "1", "-ar", "24000", str(p_wav)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        # Ukur durasi real wav agar offset WordBoundary antar turn presisi
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(p_wav)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        turn_dur = float((probe.stdout or "0").strip() or 0.0)
        for w in w_list:
            all_words.append({
                "word": w["word"],
                "start": round(offset_sec + w["start"], 3),
                "end": round(offset_sec + w["end"], 3),
            })
        offset_sec += turn_dur
        part_wavs.append(p_wav)

    concat_txt = tmp_dir / "concat.txt"
    concat_txt.write_text("".join(f"file '{w.resolve().as_posix()}'\n" for w in part_wavs), encoding="utf-8")
    subprocess.run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(out_wav)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return all_words


def escape_drawtext(text: str) -> str:
    """Amankan karakter khusus untuk FFmpeg drawtext."""
    s = re.sub(r"[\r\n]+", " ", (text or "").strip())
    return s.replace("\\", "").replace("'", "").replace(":", " -").replace("%", " persen")


def ensure_sfx_pack(sfx_dir: Path) -> dict[str, Path]:
    """Buat pack SFX prosedural ringan (whoosh, pop, hit, boom, jump, sparkle) 100% lokal tanpa file eksternal."""
    import math
    import random
    import struct
    import wave

    sfx_dir.mkdir(parents=True, exist_ok=True)
    sr = 24000

    def _write(name: str, samples: list[float]) -> Path:
        p = sfx_dir / f"{name}.wav"
        if not p.exists():
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
                data = bytearray()
                for v in samples:
                    data.extend(struct.pack("<h", max(-32767, min(32767, int(v * 32767)))))
                wf.writeframes(bytes(data))
        return p

    rng = random.Random(42)
    out: dict[str, Path] = {}
    # whoosh (0.28s)
    n = int(sr * 0.28)
    out["whoosh"] = _write("whoosh", [((rng.random() * 2 - 1) * math.sin(math.pi * i / n) * 0.35) for i in range(n)])
    # pop (0.14s)
    n = int(sr * 0.14)
    out["pop"] = _write("pop", [math.sin(2 * math.pi * (280 + 520 * (i / n)) * (i / sr)) * math.exp(-i / (sr * 0.045)) * 0.55 for i in range(n)])
    # hit / punch (0.20s)
    n = int(sr * 0.20)
    out["hit"] = _write("hit", [(math.sin(2 * math.pi * (140 - 95 * (i / n)) * (i / sr)) * 0.7 + (rng.random() * 2 - 1) * 0.25) * math.exp(-i / (sr * 0.055)) for i in range(n)])
    # boom (0.65s)
    n = int(sr * 0.65)
    out["boom"] = _write("boom", [(math.sin(2 * math.pi * (95 - 55 * (i / n)) * (i / sr)) * 0.6 + (rng.random() * 2 - 1) * 0.35) * math.exp(-i / (sr * 0.22)) for i in range(n)])
    # jump (0.22s)
    n = int(sr * 0.22)
    out["jump"] = _write("jump", [math.sin(2 * math.pi * (240 + 620 * (i / n)) * (i / sr)) * math.sin(math.pi * i / n) * 0.4 for i in range(n)])
    # sparkle (0.35s)
    n = int(sr * 0.35)
    out["sparkle"] = _write("sparkle", [(math.sin(2 * math.pi * 1046 * (i / sr)) + 0.6 * math.sin(2 * math.pi * 1568 * (i / sr))) * math.exp(-i / (sr * 0.11)) * 0.28 for i in range(n)])
    return out


def build_sfx_track(shots: list[dict[str, Any]], total_dur: float, sfx_dir: Path, out_wav: Path) -> Path | None:
    """Rakit 1 track SFX sesuai timing shot (whoosh/pop/hit/boom/jump/sparkle) untuk di-mix ke MP4."""
    import array
    import wave

    if not shots or total_dur <= 0.5:
        return None
    packs = ensure_sfx_pack(sfx_dir)
    sr = 24000
    total_samples = int(sr * total_dur)
    mix = array.array("f", [0.0]) * total_samples

    def _load(p: Path) -> array.array:
        with wave.open(str(p), "rb") as wf:
            a = array.array("h"); a.frombytes(wf.readframes(wf.getnframes()))
            return a

    loaded = {k: _load(v) for k, v in packs.items()}

    def _place(name: str, at_sec: float, gain: float = 0.45) -> None:
        arr = loaded.get(name)
        if not arr:
            return
        start = max(0, int(at_sec * sr))
        end = min(total_samples, start + len(arr))
        for i in range(end - start):
            mix[start + i] += (arr[i] / 32767.0) * gain

    cursor = 0.0
    for idx, sh in enumerate(shots):
        dur = float(sh.get("dur") or 3.0)
        if idx > 0:
            _place("whoosh", cursor, 0.35)
        act = str(sh.get("action") or "").lower()
        expr = str(sh.get("expr") or "").lower()
        vfx = str(sh.get("vfx") or "").lower()
        if vfx == "explosion":
            _place("boom", cursor + 0.12, 0.55)
        elif act in ("punch", "uppercut", "kick", "slam", "hammer"):
            _place("hit", cursor + 0.18, 0.52)
        elif act in ("jump", "double_jump", "hop"):
            _place("jump", cursor + 0.12, 0.40)
        elif expr == "kaget" or act == "shock_recoil":
            _place("pop", cursor + 0.08, 0.48)
        elif expr == "senang" or act == "cheer":
            _place("sparkle", cursor + 0.15, 0.38)
        cursor += dur

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        out = array.array("h", [max(-32767, min(32767, int(v * 32767))) for v in mix])
        wf.writeframes(out.tobytes())
    return out_wav
