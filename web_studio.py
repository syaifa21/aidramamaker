#!/usr/bin/env python3
"""Minimal Hybrid Web Studio: Three.js Live Preview + Python Backend (AI/Talent Bank/FFmpeg).

Run:
    python web_studio.py
"""

from __future__ import annotations

import copy
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core.config import AppConfig
from core.schemas import slugify_id
from core.storage import StudioStorage
import c2d_helpers

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
MESIN_DIR = BASE_DIR / "engines" / "animasi_cozy" / "mesin"
COZY_SCRIPT = BASE_DIR / "engines" / "animasi_cozy" / "skrip" / "cozy.py"
SAMPLE_SHEET = BASE_DIR / "engines" / "animasi_cozy" / "contoh" / "lembar-karakter.json"
BGM_DIR = BASE_DIR / "aset-musik"

CONFIG = AppConfig.load(BASE_DIR)
STORAGE = StudioStorage(CONFIG)
PALETTE = ["#2B6CB0", "#4A6741", "#9B2C2C", "#6B46C1", "#B7791F", "#2C7A7B", "#805AD5", "#C05621"]
KERAH = ["#F6AD55", "#E2E8F0", "#FBD38D", "#90CDF4", "#FEB2B2", "#C6F6D5"]


def _load_templates() -> tuple[dict, dict]:
    sheet = json.loads(SAMPLE_SHEET.read_text(encoding="utf-8"))
    human = sheet.get("pak-darmo") or next(iter(sheet.values()))
    mascot = sheet.get("labu") or human
    return human, mascot


def _guess_expr(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("kaget", "terkejut", "astaga", "waduh", "hah", "panik", "takut")):
        return "kaget"
    if any(k in t for k in ("marah", "geram", "kesal", "diam", "brengsek", "berani")):
        return "marah"
    if any(k in t for k in ("sedih", "maaf", "menangis", "hilang", "pergi")):
        return "sedih"
    if any(k in t for k in ("bingung", "kenapa", "mengapa", "bagaimana", "siapa", "?")):
        return "bingung"
    if any(k in t for k in ("senang", "syukur", "bagus", "hebat", "selamat", "haha", "hehe", "!")):
        return "senang"
    return "netral"


def _guess_gerak(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("halo", "selamat datang", "hei", "permisi")):
        return "lambai"
    if any(k in t for k in ("tidak", "jangan", "bukan", "nggak", "gak mungkin")):
        return "geleng"
    if any(k in t for k in ("ya", "benar", "setuju", "betul", "oke")):
        return "angguk"
    if any(k in t for k in ("kaget", "mundur", "awas", "bahaya")):
        return "mundur"
    if any(k in t for k in ("lihat", "tunjuk", "sana", "itu")):
        return "tunjuk"
    if any(k in t for k in ("bingung", "entah", "mungkin")):
        return "angkat-bahu"
    return "condong"


def _est_seconds(dialog: str) -> float:
    words = len(re.findall(r"\w+", dialog or ""))
    return round(max(2.0, words / 2.5 + 0.6), 2)


def _list_bgm() -> list[dict]:
    if not BGM_DIR.exists():
        return []
    out = []
    for f in sorted(BGM_DIR.iterdir()):
        if f.is_file() and f.suffix.lower() in {".mp3", ".wav", ".m4a", ".ogg"}:
            out.append({"name": f.name, "url": f"/media/aset-musik/{urllib.parse.quote(f.name)}"})
    return out


def _actor_image_url(actor_id: str) -> str | None:
    folder = CONFIG.talent_bank_dir / actor_id
    src: Path | None = None
    for name in ("full_body.png", "front.png"):
        p = folder / name
        if p.exists():
            src = p
            break
    if not src:
        return None
    cutout = folder / "cutout.png"
    try:
        if not cutout.exists() or cutout.stat().st_mtime < src.stat().st_mtime:
            from core.puppet_animator import extract_character_cutout
            extract_character_cutout(src, cutout)
        if cutout.exists():
            return f"/media/talent_bank/{urllib.parse.quote(actor_id)}/cutout.png"
    except Exception:
        pass
    return f"/media/talent_bank/{urllib.parse.quote(actor_id)}/{src.name}"


SKIN_TONES = ["#d9a074", "#c98a5b", "#e3b48c", "#a96e46", "#cfa07e"]
HAIR_COLORS = ["#1f1a18", "#3d2b1f", "#24242c", "#523a28", "#2d1f18"]


def _build_char(
    template: dict,
    name: str,
    color: str,
    accent: str,
    about: str = "",
    idx: int = 0,
    is_mascot: bool = False,
) -> dict:
    c = copy.deepcopy(template)
    c["nama"] = name
    c["tentang"] = about or f"Karakter 3D prosedural untuk {name}"
    warna = c.setdefault("warna", {})

    if is_mascot:
        warna["cairan"] = color
        warna["kelopak"] = accent
        return c

    # Simpan penampilan asli Pak Darmo hanya untuk karakter yang memang bernama Darmo
    if "darmo" in name.lower():
        warna["kemeja"] = color
        warna["motif"] = accent
        return c

    # Untuk karakter lain: buang atribut khas Pak Darmo (handuk, kumis, kopiah)
    # lalu ganti ke gaya pakaian polos + rambut/topi berbeda + warna kulit bervariasi
    warna["kemeja"] = color
    warna["motif"] = accent
    warna["kulit"] = SKIN_TONES[idx % len(SKIN_TONES)]
    warna["celana"] = ["#2d3748", "#1e293b", "#3f3f46", "#374151"][idx % 4]
    warna["kopiah"] = HAIR_COLORS[idx % len(HAIR_COLORS)]
    warna["alis"] = HAIR_COLORS[idx % len(HAIR_COLORS)]
    c["skala"] = [0.96, 0.92, 1.02, 0.95][idx % 4]

    new_badan: list[dict] = []
    for part in c.get("badan", []):
        w = part.get("warna")
        if w in ("handuk", "kumis", "kopiah"):
            continue
        p = copy.deepcopy(part)
        if w == "kemeja":
            p["bahan"] = "clay"  # kemeja polos (bukan batik Pak Darmo)
            p.pop("motif", None)
        new_badan.append(p)

    # Tambah variasi rambut / topi per karakter agar siluetnya jelas berbeda
    hair_color = HAIR_COLORS[idx % len(HAIR_COLORS)]
    style = idx % 3
    if style == 0:
        # Rambut pendek rapi
        new_badan.append({
            "di": "kepala", "bentuk": "bola", "warna": hair_color,
            "ukuran": [0.43, 0.24, 0.40], "posisi": [0, 1.72, -0.04],
        })
    elif style == 1:
        # Rambut agak panjang / bob
        new_badan.append({
            "di": "kepala", "bentuk": "bola", "warna": hair_color,
            "ukuran": [0.45, 0.27, 0.42], "posisi": [0, 1.71, -0.05],
        })
        for sx in (-0.36, 0.36):
            new_badan.append({
                "di": "kepala", "bentuk": "kapsul", "warna": hair_color,
                "ukuran": [0.11, 0.24], "posisi": [sx, 1.46, -0.08],
            })
    else:
        # Topi kasual / kupluk bulat warna aksen
        new_badan.append({
            "di": "kepala", "bentuk": "bola", "warna": accent,
            "ukuran": [0.43, 0.21, 0.41], "posisi": [0, 1.76, -0.02],
        })
        new_badan.append({
            "di": "kepala", "bentuk": "silinder", "warna": accent,
            "ukuran": [0.22, 0.22, 0.04], "posisi": [0, 1.70, 0.34],
            "putar": [12, 0, 0],
        })

    c["badan"] = new_badan
    return c


def _map_script_to_cozy(payload: dict) -> dict:
    raw = str(payload.get("script_text", "") or "").strip()
    latar = payload.get("latar", "gang")
    waktu = payload.get("waktu", "sore")
    title = str(payload.get("title") or "Drama Panjang Three.js").strip()
    overrides = payload.get("overrides") or {}

    if not raw:
        raise ValueError("Naskah masih kosong. Tulis minimal beberapa baris `Nama: dialog`.")

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    parsed: list[dict] = []
    for ln in lines:
        if ln.startswith("#") or ln.startswith("//") or ln.startswith("•") or ln.startswith("- "):
            continue
        if re.match(r"^(babak\s*\d+|alur\b|ringkasan\b|catatan\b|penutup\b)", ln, re.IGNORECASE):
            continue
        # Dukungan tag kondisi per scene: [gang | malam | hujan/tegang | kaget] Nama: dialog
        meta = {"latar": latar, "waktu": waktu, "kondisi": "normal", "emosi": "", "cam_preset": "auto"}
        tag_m = re.match(r"^\[([^\]]+)\]\s*(.+)$", ln)
        if tag_m:
            parts = [x.strip() for x in tag_m.group(1).split("|")]
            if len(parts) >= 1 and parts[0]:
                meta["latar"] = parts[0].lower()
            if len(parts) >= 2 and parts[1]:
                meta["waktu"] = parts[1].lower()
            if len(parts) >= 3 and parts[2]:
                meta["kondisi"] = parts[2]
            if len(parts) >= 4 and parts[3]:
                meta["emosi"] = parts[3].lower()
            ln = tag_m.group(2).strip()
        m = re.match(r"^([A-Za-z0-9_. \-]{2,28})\s*[:\-]\s*(.+)$", ln)
        if m:
            speaker, dialog = m.group(1).strip(), m.group(2).strip()
        else:
            speaker, dialog = "Narator", ln
        # Lewati baris instruksi meta seperti "Memperkenalkan suasana awal..."
        if re.match(r"^(memperkenalkan|menggambarkan|menjelaskan|babak\s*\d+|adegan\s*\d+|instruksi|resolusi singkat)", dialog.strip(), re.IGNORECASE) and speaker.lower() in ("narator", "narrator", "vo"):
            continue
        parsed.append({"speaker": speaker, "dialog": dialog, **meta})

    if not parsed:
        raise ValueError("Tidak ada baris dialog yang terbaca.")

    actors = STORAGE.list_actors()
    actor_by_key: dict[str, object] = {}
    for a in actors:
        actor_by_key[a.actor_id.lower()] = a
        actor_by_key[a.name.lower()] = a
        actor_by_key[slugify_id(a.name).lower()] = a

    human_tpl, mascot_tpl = _load_templates()
    lembar: dict[str, dict] = {}
    mapping: list[dict] = []
    seen_speakers: list[str] = []
    speaker_to_id: dict[str, str] = {}

    for item in parsed:
        speaker = item["speaker"]
        # Narator cukup suara saja (VO Only) — jangan dibuatkan karakter 3D di panggung!
        if speaker.lower() in ("narator", "narrator", "vo", "voiceover"):
            continue
        if speaker not in speaker_to_id:
            cid = slugify_id(speaker, fallback=f"aktor_{len(seen_speakers)+1}").replace("_", "-")
            speaker_to_id[speaker] = cid
            seen_speakers.append(speaker)

    for idx, speaker in enumerate(seen_speakers):
        cid = speaker_to_id[speaker]
        key_name = speaker.lower()
        key_slug = slugify_id(speaker).lower()
        found = actor_by_key.get(key_name) or actor_by_key.get(key_slug)
        img_url = _actor_image_url(found.actor_id) if found else None

        ov = overrides.get(cid) or {}
        default_mode = "ai_cutout" if (found and img_url) else "cozy_3d"
        mode = ov.get("mode", default_mode)
        color = ov.get("color", PALETTE[idx % len(PALETTE)])
        accent = KERAH[idx % len(KERAH)]

        tpl = mascot_tpl if mode == "mascot_3d" else human_tpl
        about = found.role_archetype if found else "Auto fallback Three.js (aktor tidak ada di Talent Bank)"
        custom_cozy = (CONFIG.talent_bank_dir / found.actor_id / "cozy_char.json") if found else None
        if custom_cozy and custom_cozy.exists() and not ov.get("color"):
            lembar[cid] = json.loads(custom_cozy.read_text(encoding="utf-8"))
        else:
            lembar[cid] = _build_char(
                tpl,
                speaker,
                color,
                accent,
                about,
                idx=idx,
                is_mascot=(mode == "mascot_3d"),
            )

        mapping.append({
            "id": cid,
            "name": speaker,
            "matched": bool(found),
            "actor_id": found.actor_id if found else None,
            "image_url": img_url,
            "mode": mode,
            "color": color,
            "source_label": f"Talent Bank ({found.name})" if found else "Kurang -> Auto Three.js 3D",
        })

    # Posisi panggung (support > 2 karakter dengan sebaran rapi)
    cids = list(lembar.keys())
    panggung: dict[str, dict] = {}
    if len(cids) == 1:
        panggung[cids[0]] = {"x": 0.0}
    else:
        span = min(2.2, 0.78 * (len(cids) - 1))
        for i, cid in enumerate(cids):
            x = -span + (2 * span * i / max(1, len(cids) - 1))
            panggung[cid] = {"x": round(x, 2)}

    adegan: list[dict] = []
    scenes_meta: list[dict] = []
    total_sec = 0.0
    for idx, item in enumerate(parsed):
        speaker = item["speaker"]
        dialog = item["dialog"]
        is_vo = speaker.lower() in ("narator", "narrator", "vo", "voiceover")
        cid = "" if is_vo else speaker_to_id[speaker]
        dur = _est_seconds(dialog)
        total_sec += dur
        expr = item["emosi"] or _guess_expr(dialog)
        gerak = _guess_gerak(dialog)
        if is_vo:
            cam_mode = "lebar"
        else:
            cam_mode = ["lebar", f"dekat:{cid}", "berdua"][idx % 3]
            if len(cids) == 1 and cam_mode == "berdua":
                cam_mode = f"dekat:{cid}"
        adegan.append({
            "bicara": cid,
            "dialog": dialog,
            "durasi": dur,
            "ekspresi": {c: (expr if c == cid else "netral") for c in cids},
            "gerak": ({cid: gerak} if cid else {}),
            "kamera": cam_mode,
            "gerak_kamera": "geser" if idx % 2 else "dorong",
            "latar": item["latar"],
            "waktu": item["waktu"],
            "kondisi": item["kondisi"],
            "cam_preset": item["cam_preset"],
            "is_vo": is_vo,
        })
        bg_prompt = (
            f"Cinematic {item['latar']} environment at {item['waktu']}, atmosphere {item['kondisi']}, "
            f"mood {expr}, empty background scene with no characters in center, detailed lighting, "
            "no text, no watermarks, no borders."
        )
        scenes_meta.append({
            "scene_number": idx + 1,
            "speaker": "Narator (VO Only)" if is_vo else speaker,
            "speaker_id": cid,
            "is_vo": is_vo,
            "dialog": dialog,
            "latar": item["latar"],
            "waktu": item["waktu"],
            "kondisi": item["kondisi"],
            "emosi": expr,
            "cam_preset": item["cam_preset"],
            "durasi": dur,
            "bg_prompt": bg_prompt,
            "bg_url": "",
            "tts_voice": "Charon" if is_vo else ((lembar.get(cid, {}).get("suara") or {}).get("saran", "Charon") if isinstance(lembar.get(cid, {}).get("suara"), dict) else "Charon"),
            "tts_style": "Narator hangat & sinematik" if is_vo else ((lembar.get(cid, {}).get("suara") or {}).get("gaya", "Natural") if isinstance(lembar.get(cid, {}).get("suara"), dict) else "Natural"),
            "audio_url": None,
        })

    naskah = {
        "judul": title,
        "ukuran": "9:16",
        "latar": latar,
        "waktu": waktu,
        "panggung": panggung,
        "adegan": adegan,
    }
    return {
        "title": title,
        "lembar": lembar,
        "naskah": naskah,
        "mapping": mapping,
        "scenes_meta": scenes_meta,
        "total_seconds": round(total_sec, 1),
        "scene_count": len(adegan),
    }


def _find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or CONFIG.ffmpeg_path or "ffmpeg"


def _apply_16x9_blur_and_bgm(
    src_mp4: Path,
    out_mp4: Path,
    layout_16x9_blur: bool,
    bgm_name: str,
) -> Path:
    ffmpeg = _find_ffmpeg()
    bgm_path = (BGM_DIR / bgm_name) if bgm_name else None
    has_bgm = bool(bgm_path and bgm_path.exists())

    if not layout_16x9_blur and not has_bgm:
        if src_mp4 != out_mp4:
            shutil.copy2(src_mp4, out_mp4)
        return out_mp4

    cmd = [ffmpeg, "-y", "-i", str(src_mp4)]
    if has_bgm:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]

    filter_parts: list[str] = []
    v_map = "0:v"
    if layout_16x9_blur:
        filter_parts.append(
            "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,"
            "crop=1920:1080,boxblur=24:6[bg];"
            "[0:v]scale=-1:1080[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vout]"
        )
        v_map = "[vout]"

    a_map = "0:a?"
    if has_bgm:
        # Cek apakah src punya audio track
        probe = subprocess.run(
            [ffmpeg, "-i", str(src_mp4)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        has_src_audio = "Audio:" in (probe.stderr or "")
        if has_src_audio:
            filter_parts.append("[1:a]volume=0.14[bgm];[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]")
        else:
            filter_parts.append("[1:a]volume=0.18[aout]")
        a_map = "[aout]"

    if filter_parts:
        cmd += ["-filter_complex", ";".join(filter_parts)]
    cmd += ["-map", v_map, "-map", a_map]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"] if layout_16x9_blur else ["-c:v", "copy"]
    if has_bgm:
        cmd += ["-c:a", "aac", "-b:a", "160k", "-shortest"]
    else:
        cmd += ["-c:a", "copy"]
    cmd.append(str(out_mp4))

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg post-process gagal:\n{proc.stderr[-800:]}")
    return out_mp4


def _render_export(payload: dict) -> dict:
    t0 = time.perf_counter()
    lembar = payload.get("lembar")
    naskah = payload.get("naskah")
    if not lembar or not naskah or not naskah.get("adegan"):
        raise ValueError("Data adegan belum dipetakan. Klik '1. Petakan Aktor & Scene' dulu.")

    title = str(naskah.get("judul") or "drama").strip()
    slug = slugify_id(title, fallback="drama")
    layout_16x9_blur = bool(payload.get("layout_16x9_blur", False))
    hemat = bool(payload.get("hemat", True))
    bgm_name = str(payload.get("bgm") or "").strip()

    proj_dir = CONFIG.projects_dir / f"threejs_{slug}"
    cozy_dir = proj_dir / "_cozy_proj"
    cozy_dir.mkdir(parents=True, exist_ok=True)
    (cozy_dir / "lembar-karakter.json").write_text(json.dumps(lembar, indent=2, ensure_ascii=False), encoding="utf-8")
    (cozy_dir / "naskah.json").write_text(json.dumps(naskah, indent=2, ensure_ascii=False), encoding="utf-8")

    # Render base 9:16 video via cozy.py (per-scene fingerprint caching built-in!)
    has_any_voice = any(bool(a.get("suara")) for a in naskah.get("adegan", []))
    cmd = [sys.executable, str(COZY_SCRIPT), "render", str(cozy_dir), "--ukuran", "9:16"]
    if not has_any_voice:
        cmd.append("--tanpa-suara")
    if hemat:
        cmd.append("--hemat")
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=1800)
    if proc.returncode != 0:
        raise RuntimeError(f"cozy.py render gagal:\n{(proc.stderr or proc.stdout)[-1000:]}")

    hasil_dir = cozy_dir / "hasil"
    mp4s = sorted(hasil_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True) if hasil_dir.exists() else []
    if not mp4s:
        mp4s = sorted(cozy_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not mp4s:
        raise RuntimeError("Render selesai tapi file MP4 output tidak ditemukan di _cozy_proj/hasil.")
    raw_mp4 = mp4s[0]

    suffix = "16x9_blur" if layout_16x9_blur else "9x16"
    final_mp4 = proj_dir / f"{slug}_{suffix}.mp4"
    _apply_16x9_blur_and_bgm(raw_mp4, final_mp4, layout_16x9_blur, bgm_name)

    rel = final_mp4.relative_to(CONFIG.projects_dir).as_posix()
    elapsed = round(time.perf_counter() - t0, 1)
    return {
        "ok": True,
        "video_url": f"/media/projects/{urllib.parse.quote(rel)}",
        "output_path": str(final_mp4),
        "layout": suffix,
        "elapsed_seconds": elapsed,
        "log": (proc.stdout or "")[-800:],
    }


def _list_outputs() -> list[dict]:
    out = []
    if not CONFIG.projects_dir.exists():
        return out
    for f in sorted(CONFIG.projects_dir.rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
        if "_kerja" in f.parts or ".kerja" in f.parts:
            continue
        rel = f.relative_to(CONFIG.projects_dir).as_posix()
        out.append({
            "name": f.name,
            "folder": f.parent.name,
            "size_mb": round(f.stat().st_size / (1024 * 1024), 2),
            "url": f"/media/projects/{urllib.parse.quote(rel)}",
        })
        if len(out) >= 30:
            break
    return out


def _list_backgrounds() -> list[dict]:
    bg_dir = STORAGE.backgrounds_dir
    bg_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(bg_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            out.append({"name": f.name, "url": f"/media/backgrounds/{urllib.parse.quote(f.name)}"})
    return out


def _generate_outline(payload: dict) -> dict:
    title = str(payload.get("title") or "Misteri Warung Kopi Tengah Malam").strip()
    target_min = max(1, min(30, int(payload.get("target_minutes") or 10)))
    actors = [str(x).strip() for x in (payload.get("actors") or []) if str(x).strip()]
    if not actors:
        actors = [a.name for a in STORAGE.list_actors()][:3] or ["Ali", "Bima"]
    actor_csv = ", ".join(actors)

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            prompt = (
                f"Buatkan ALUR CERITA (outline 3-4 babak singkat & padat) dalam bahasa Indonesia untuk drama berjudul: \"{title}\".\n"
                f"Durasi target: {target_min} menit. Pemeran utama: {actor_csv}.\n"
                "Format: 1 paragraf pembuka + poin Babak 1, Babak 2, Babak 3 (dan Klimaks/Penutup). Tanpa markdown berlebihan."
            )
            resp = client.models.generate_content(model=CONFIG.gemini_text_model, contents=prompt)
            text = (resp.text or "").strip()
            if text:
                return {"ok": True, "outline": text, "source": f"Gemini ({CONFIG.gemini_text_model})"}
        except Exception as exc:
            return {"ok": False, "error": f"Gemini alur gagal: {exc}"}

    outline = (
        f"Alur \"{title}\" ({target_min} menit, pemeran: {actor_csv}):\n"
        f"• Babak 1 (Pembukaan): Memperkenalkan suasana awal dan kejadian janggal pertama yang memicu rasa penasaran.\n"
        f"• Babak 2 (Konflik & Penelusuran): Para tokoh menemukan petunjuk baru, berbeda pendapat, dan situasi makin tegang.\n"
        f"• Babak 3 (Klimaks & Plot Twist): Fakta sebenarnya terungkap di momen puncak yang mengejutkan.\n"
        f"• Babak 4 (Penutup): Resolusi singkat yang menggugah dan ajakan mengikuti episode berikutnya."
    )
    return {"ok": True, "outline": outline, "source": "Generator Alur Lokal 0-Token"}


def _generate_story(payload: dict) -> dict:
    idea = str(payload.get("idea") or "Misteri di sebuah gang kecil malam hari").strip()
    title = str(payload.get("title") or "").strip()
    latar = str(payload.get("latar") or "gang").strip()
    waktu = str(payload.get("waktu") or "malam").strip()
    kondisi = str(payload.get("kondisi") or "tegang, sepi").strip()
    emosi = str(payload.get("emosi") or "netral").strip()
    target_min = max(1, min(30, int(payload.get("target_minutes") or 10)))
    sel = [str(x).strip() for x in (payload.get("actors") or []) if str(x).strip()]
    actors = sel if sel else ([a.name for a in STORAGE.list_actors()][:4] or ["Pak Darmo", "Ali", "Bima"])
    actor_csv = ", ".join(actors)

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            prompt = (
                f"Tulis naskah drama panjang berbahasa Indonesia tentang: {idea}.\n"
                f"Latar tempat: {latar} | Waktu: {waktu} | Kondisi: {kondisi} | Emosi utama: {emosi}.\n"
                f"Target durasi: ~{target_min} menit (sekitar {target_min * 12} baris dialog).\n"
                f"Gunakan karakter: {actor_csv}.\n"
                "Format WAJIB setiap baris: `[latar | waktu | kondisi | emosi] Nama: kalimat siap baca` "
                "(contoh: `[gang | malam | hujan gerimis | kaget] Ali: Astaga, siapa itu?`). "
                "PENTING: JANGAN tulis outline/instruksi sutradara seperti 'Babak 1 (Pembukaan): Memperkenalkan suasana...'. "
                "Untuk Narator, tulis kalimat narasi yang LANGSUNG SIAP DIBACAKAN suara TTS (tanpa bullet, tanpa markdown)."
            )
            resp = client.models.generate_content(model=CONFIG.gemini_text_model, contents=prompt)
            text = (resp.text or "").strip()
            if text:
                return {"ok": True, "script_text": text, "source": f"Gemini ({CONFIG.gemini_text_model})"}
        except Exception as exc:
            return {"ok": False, "error": f"Gemini gagal: {exc}"}

    # Local 0-token generator sesuai kondisi (Mock / tanpa API)
    a0 = actors[0]
    a1 = actors[1] if len(actors) > 1 else "Siti"
    a2 = actors[2] if len(actors) > 2 else "Bima"
    beats = [
        f"[{latar} | {waktu} | {kondisi} | {emosi}] {a0}: Suasana {latar} pas {waktu} ini terasa beda banget, apalagi kondisi lagi {kondisi}.",
        f"[{latar} | {waktu} | {kondisi} | bingung] {a1}: Iya, dari tadi aku kepikiran soal {idea}. Rasanya ada yang janggal.",
        f"[{latar} | {waktu} | {kondisi} | kaget] {a2}: Tunggu sebentar! Kalian dengar suara itu nggak? Tepat dari arah sana!",
        f"[{latar} | {waktu} | {kondisi} | netral] {a0}: Tenang dulu, kita cek pelan-pelan biar nggak salah sangka.",
        f"[{latar} | {waktu} | {kondisi} | sedih] {a1}: Aku cuma berharap semuanya nggak seperti yang kita takutin.",
        f"[{latar} | {waktu} | {kondisi} | marah] {a2}: Kalau memang ada yang sengaja ganggu, lebih baik kita selesaikan sekarang!",
        f"[{latar} | {waktu} | {kondisi} | kaget] {a0}: Lihat itu! Ada jejak dan petunjuk tertinggal tepat di depan kita.",
        f"[{latar} | {waktu} | {kondisi} | senang] {a1}: Akhirnya kita mulai nemu titik terang soal {idea}!",
    ]
    repeats = max(1, round((target_min * 60) / (len(beats) * 4.2)))
    lines = [ln for _ in range(repeats) for ln in beats]
    return {"ok": True, "script_text": "\n".join(lines), "source": "Generator Lokal 0-Token (sesuai kondisi)"}


def _generate_mass_actors(payload: dict) -> dict:
    names_raw = payload.get("names") or []
    if isinstance(names_raw, str):
        names = [x.strip() for x in re.split(r"[,\n;]+", names_raw) if x.strip()]
    else:
        names = [str(x).strip() for x in names_raw if str(x).strip()]

    count = int(payload.get("count") or 0)
    default_pool = [
        ("Rina Sari", "Warga Penasaran", "Jaket jeans biru, kaos putih"),
        ("Bagus Wibowo", "Teknisi Motor", "Kemeja kerja abu-abu"),
        ("Dina Putri", "Mahasiswa", "Sweater krem, celana hitam"),
        ("Hendra Wijaya", "Satpam Malam", "Seragam satpam biru tua"),
        ("Siti Aminah", "Pemilik Warung", "Daster motif batik rapi"),
        ("Tono Pratama", "Driver Ojol", "Jaket hijau gelap"),
    ]
    if not names and count > 0:
        existing = {a.name.lower() for a in STORAGE.list_actors()}
        for nm, _, _ in default_pool:
            if len(names) >= count:
                break
            if nm.lower() not in existing:
                names.append(nm)
        while len(names) < count:
            names.append(f"Aktor Extra {len(names) + 1}")

    if not names:
        raise ValueError("Tidak ada nama aktor untuk digenerate massal.")

    created = []
    pool_map = {nm.lower(): (role, outfit) for nm, role, outfit in default_pool}
    for nm in names[:12]:
        role, outfit = pool_map.get(nm.lower(), ("Tokoh Drama", "Pakaian kasual rapi"))
        res = _generate_actor({
            "name": nm,
            "role": role,
            "outfit": outfit,
            "visual_anchor": f"{nm}, {role}, memakai {outfit}, karakter konsisten",
        })
        created.append(res)
    return {"ok": True, "count": len(created), "created": created}


def _generate_single_scene(payload: dict) -> dict:
    speaker = str(payload.get("speaker") or "Ali").strip()
    latar = str(payload.get("latar") or "gang").strip()
    waktu = str(payload.get("waktu") or "malam").strip()
    kondisi = str(payload.get("kondisi") or "tegang").strip()
    emosi = str(payload.get("emosi") or "kaget").strip()
    idea = str(payload.get("idea") or "misteri malam ini").strip()

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            prompt = (
                f"Buat SATU baris dialog pendek berbahasa Indonesia (12-22 kata) untuk karakter {speaker}.\n"
                f"Konteks cerita: {idea}\nLatar: {latar} | Waktu: {waktu} | Kondisi: {kondisi} | Emosi: {emosi}.\n"
                "Tulis dialognya saja tanpa nama karakter dan tanpa tanda kutip."
            )
            resp = client.models.generate_content(model=CONFIG.gemini_text_model, contents=prompt)
            dlg = (resp.text or "").strip().strip('"')
            if dlg:
                return {"ok": True, "dialog": dlg}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    templates = {
        "kaget": f"Astaga! Di {latar} pas {waktu} dengan kondisi {kondisi} begini, barusan itu beneran terjadi?!",
        "marah": f"Cukup! Kondisi di {latar} sudah {kondisi}, kita nggak bisa diam aja soal {idea}!",
        "sedih": f"Rasanya berat banget melihat {latar} jadi {kondisi} pas {waktu} kayak sekarang...",
        "bingung": f"Aneh banget, kenapa {latar} bisa {kondisi} mendadak pas {waktu} begini ya?",
        "senang": f"Syukurlah! Akhirnya di tengah {latar} yang {kondisi} kita nemu jawaban soal {idea}!",
    }
    return {"ok": True, "dialog": templates.get(emosi, f"Suasana {latar} pas {waktu} ini terasa {kondisi}, kita harus tetap fokus soal {idea}.")}


def _draw_mock_actor_pngs(folder: Path, name: str, role: str, color_hex: str, accent_hex: str) -> None:
    """Membuat gambar karakter lokal 0-token (front.png + full_body.png + cutout.png) saat MOCK_MODE aktif."""
    from PIL import Image, ImageDraw
    import hashlib

    h_idx = int(hashlib.md5(name.encode("utf-8")).hexdigest()[:6], 16)
    skin_hex = SKIN_TONES[h_idx % len(SKIN_TONES)]
    hair_hex = HAIR_COLORS[h_idx % len(HAIR_COLORS)]

    def _rgb(hx: str) -> tuple[int, int, int]:
        hx = hx.lstrip("#")
        return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))

    bg = (226, 232, 240, 255)
    shirt = _rgb(color_hex) + (255,)
    accent = _rgb(accent_hex) + (255,)
    skin = _rgb(skin_hex) + (255,)
    hair = _rgb(hair_hex) + (255,)
    pants = (30, 41, 59, 255)

    # 1) front.png (512x512, latar abu polos untuk cutout)
    im = Image.new("RGBA", (512, 512), bg)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([120, 320, 392, 512], radius=48, fill=shirt)
    d.polygon([(210, 320), (302, 320), (256, 385)], fill=accent)
    d.rectangle([228, 268, 284, 336], fill=skin)
    d.ellipse([176, 110, 336, 290], fill=skin)
    d.pieslice([170, 96, 342, 224], start=180, end=360, fill=hair)
    d.ellipse([212, 186, 236, 210], fill=(20, 20, 25, 255))
    d.ellipse([276, 186, 300, 210], fill=(20, 20, 25, 255))
    d.arc([226, 226, 286, 260], start=10, end=170, fill=(90, 45, 35, 255), width=5)
    im.save(folder / "front.png")

    # 2) full_body.png (480x860, latar abu polos) + cutout.png transparan
    def _render_body(transparent: bool) -> Image.Image:
        fb = Image.new("RGBA", (480, 860), (0, 0, 0, 0) if transparent else bg)
        g = ImageDraw.Draw(fb)
        # Kaki & sepatu
        g.rounded_rectangle([176, 560, 232, 790], radius=22, fill=pants)
        g.rounded_rectangle([248, 560, 304, 790], radius=22, fill=pants)
        g.rounded_rectangle([168, 770, 236, 815], radius=14, fill=hair)
        g.rounded_rectangle([244, 770, 312, 815], radius=14, fill=hair)
        # Badan & lengan
        g.rounded_rectangle([144, 310, 336, 585], radius=40, fill=shirt)
        g.polygon([(205, 310), (275, 310), (240, 370)], fill=accent)
        g.rounded_rectangle([94, 326, 148, 540], radius=24, fill=shirt)
        g.rounded_rectangle([332, 326, 386, 540], radius=24, fill=shirt)
        g.ellipse([96, 520, 146, 570], fill=skin)
        g.ellipse([334, 520, 384, 570], fill=skin)
        # Leher, kepala, rambut, wajah
        g.rectangle([216, 260, 264, 324], fill=skin)
        g.ellipse([166, 112, 314, 282], fill=skin)
        if h_idx % 3 == 0:
            g.pieslice([160, 96, 320, 220], start=180, end=360, fill=hair)
        elif h_idx % 3 == 1:
            g.pieslice([156, 92, 324, 226], start=180, end=360, fill=hair)
            g.rounded_rectangle([152, 160, 184, 290], radius=14, fill=hair)
            g.rounded_rectangle([296, 160, 328, 290], radius=14, fill=hair)
        else:
            g.pieslice([160, 90, 320, 200], start=180, end=360, fill=accent)
            g.rounded_rectangle([168, 152, 312, 174], radius=8, fill=accent)
        g.ellipse([202, 184, 224, 206], fill=(20, 20, 25, 255))
        g.ellipse([256, 184, 278, 206], fill=(20, 20, 25, 255))
        g.arc([214, 220, 266, 252], start=10, end=170, fill=(90, 45, 35, 255), width=5)
        return fb

    _render_body(False).save(folder / "full_body.png")
    _render_body(True).save(folder / "cutout.png")


def _generate_actor(payload: dict) -> dict:
    from core.schemas import ActorProfile
    import hashlib

    name = str(payload.get("name") or "").strip()
    role = str(payload.get("role") or "Tokoh Drama").strip()
    outfit = str(payload.get("outfit") or "Pakaian kasual rapi").strip()
    anchor = str(payload.get("visual_anchor") or f"{name}, {role}, memakai {outfit}, ekspresi natural").strip()
    if len(anchor) < 10:
        anchor = f"{anchor}, karakter drama konsisten"
    if not name:
        raise ValueError("Nama aktor wajib diisi.")

    actor_id = slugify_id(name, fallback="aktor")
    profile = ActorProfile(
        actor_id=actor_id,
        name=name,
        role_archetype=role,
        default_outfit=outfit,
        visual_anchor=anchor,
        voice_id=str(payload.get("voice_id") or "Charon").strip(),
        voice_style=str(payload.get("voice_style") or "Natural dan ekspresif").strip(),
    )
    folder = STORAGE.talent_bank_dir / actor_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "profile.json").write_text(profile.model_dump_json(indent=2), encoding="utf-8")

    h_idx = int(hashlib.md5(name.encode("utf-8")).hexdigest()[:6], 16)
    color_hex = PALETTE[h_idx % len(PALETTE)]
    accent_hex = KERAH[h_idx % len(KERAH)]

    note = ""
    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            import base64
            from google import genai
            from core.puppet_animator import extract_character_cutout

            client = genai.Client(api_key=CONFIG.gemini_api_key)
            prompt_front = (
                f"Portrait head and shoulders character reference, {anchor}, outfit: {outfit}, "
                "facing camera straight, solid plain flat light-gray studio background, even soft lighting. "
                "No text, no watermarks, no borders."
            )
            r1 = client.interactions.create(
                model=CONFIG.gemini_image_model,
                input=prompt_front,
                response_format={"type": "image", "aspect_ratio": "1:1", "image_size": "1K"},
            )
            (folder / "front.png").write_bytes(base64.b64decode(r1.output_image.data))

            prompt_body = (
                f"Full body standing character reference, A-pose facing camera straight, head to toe, {anchor}, "
                f"outfit: {outfit}, solid plain flat light-gray studio background, no harsh shadows. "
                "No text, no watermarks, no borders."
            )
            r2 = client.interactions.create(
                model=CONFIG.gemini_image_model,
                input=prompt_body,
                response_format={"type": "image", "aspect_ratio": "9:16", "image_size": "1K"},
            )
            (folder / "full_body.png").write_bytes(base64.b64decode(r2.output_image.data))
            extract_character_cutout(folder / "full_body.png", folder / "cutout.png")
            note = f"AI generate front.png + full_body.png + cutout.png via {CONFIG.gemini_image_model}!"
        except Exception as exc:
            _draw_mock_actor_pngs(folder, name, role, color_hex, accent_hex)
            note = f"Gemini gagal ({exc}) -> fallback gambar lokal front.png + full_body.png + cutout.png!"
    else:
        _draw_mock_actor_pngs(folder, name, role, color_hex, accent_hex)
        note = "Gambar karakter 0-token dibuat (front.png + full_body.png + cutout.png transparan)!"

    return {"ok": True, "actor_id": actor_id, "name": name, "image_url": _actor_image_url(actor_id), "note": note}


def _generate_tts(payload: dict) -> dict:
    text = str(payload.get("dialog") or "").strip()
    voice = str(payload.get("voice") or "Charon").strip()
    idx = int(payload.get("scene_number") or 1)
    if not text:
        return {"ok": False, "error": "Dialog kosong."}
    if CONFIG.mock_mode or not CONFIG.gemini_api_key:
        return {
            "ok": False,
            "message": f"Mode MOCK aktif (atau GEMINI_API_KEY kosong). Nyalakan toggle LIVE API di sidebar kiri untuk generate suara TTS ({voice}).",
        }
    try:
        from google import genai
        from google.genai import types
        import wave

        out_dir = CONFIG.projects_dir / "_live_preview" / "_cozy_proj" / "suara"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_wav = out_dir / f"scene_{idx:02d}.wav"

        client = genai.Client(api_key=CONFIG.gemini_api_key)
        resp = client.models.generate_content(
            model=CONFIG.gemini_tts_model,
            contents=text,
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
                    )
                ),
            ),
        )
        part = resp.candidates[0].content.parts[0]
        pcm = part.inline_data.data
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(pcm)
        return {
            "ok": True,
            "audio_url": f"/media/projects/_live_preview/_cozy_proj/suara/{out_wav.name}",
            "voice": voice,
        }
    except Exception as exc:
        return {"ok": False, "error": f"TTS gagal: {exc}"}


def _sample_ref_colors(payload: dict) -> dict:
    """Ambil warna dominan (rambut, kulit, baju, celana) dari foto referensi Talent Bank."""
    from PIL import Image

    actor_id = slugify_id(str(payload.get("actor_id") or ""), fallback="")
    if not actor_id:
        raise ValueError("Pilih aktor referensi terlebih dulu.")
    folder = STORAGE.talent_bank_dir / actor_id
    src = next((folder / n for n in ("full_body.png", "front.png") if (folder / n).exists()), None)
    if not src:
        raise ValueError("Aktor ini belum punya foto referensi (front.png/full_body.png).")

    def _avg_hex(im: Image.Image, box: tuple[float, float, float, float], fallback: str) -> str:
        w, h = im.size
        crop = im.crop((int(w * box[0]), int(h * box[1]), max(1, int(w * box[2])), max(1, int(h * box[3]))))
        pixels = [p[:3] for p in crop.getdata() if (len(p) < 4 or p[3] > 180)]
        if not pixels:
            return fallback
        r = sum(p[0] for p in pixels) // len(pixels)
        g = sum(p[1] for p in pixels) // len(pixels)
        b = sum(p[2] for p in pixels) // len(pixels)
        return f"#{r:02x}{g:02x}{b:02x}"

    with Image.open(src) as raw:
        rgba = raw.convert("RGBA")
        return {
            "ok": True,
            "actor_id": actor_id,
            "hair": _avg_hex(rgba, (0.32, 0.05, 0.68, 0.18), "#2d1f18"),
            "skin": _avg_hex(rgba, (0.36, 0.18, 0.64, 0.30), "#d9a074"),
            "shirt": _avg_hex(rgba, (0.28, 0.36, 0.72, 0.62), "#2B6CB0"),
            "pants": _avg_hex(rgba, (0.32, 0.66, 0.68, 0.90), "#2D3748"),
        }


def _photo_to_cozy_json(payload: dict) -> dict:
    """Analisis foto referensi Talent Bank -> output JSON karakter 3D lengkap format animasi-cozy."""
    import base64

    actor_id = slugify_id(str(payload.get("actor_id") or ""), fallback="")
    if not actor_id:
        raise ValueError("Pilih aktor referensi terlebih dulu.")
    folder = STORAGE.talent_bank_dir / actor_id
    src = next((folder / n for n in ("full_body.png", "front.png") if (folder / n).exists()), None)
    if not src:
        raise ValueError("Aktor ini belum punya foto referensi.")

    prof_file = folder / "profile.json"
    prof = json.loads(prof_file.read_text(encoding="utf-8")) if prof_file.exists() else {}
    name = prof.get("name", actor_id)
    role = prof.get("role_archetype", "Tokoh Drama")
    style = str(payload.get("style") or "roblox").strip().lower()
    style_hint = (
        "GAYA WAJIB: ROBLOX BLOCKY AVATAR (kepala kotak membulat, badan/torso kotak tegak, celana/rok kotak, "
        "rambut/topi/aksesori kotak berlapis bergaya Roblox!). Gunakan dominan `bentuk: \"kotak\"` dengan `bulat: 0.025` s/d `0.05`."
        if style == "roblox"
        else "GAYA WAJIB: 3D Clay / Chibi hangat dan halus (pakai kombinasi `putar`, `bola`, `kapsul`, `kotak`)."
    )

    # Coba Gemini Vision bila mode LIVE aktif
    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            b64 = base64.b64encode(src.read_bytes()).decode("utf-8")
            mime = "image/jpeg" if src.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            schema_example = SAMPLE_SHEET.read_text(encoding="utf-8")
            prompt = (
                f"Analisis foto karakter \"{name}\" ({role}) ini, lalu rancang SATU objek JSON karakter 3D "
                "dengan format PERSIS seperti contoh `lembar-karakter.json` di bawah.\n"
                f"{style_hint}\n"
                "WAJIB sesuaikan: warna kulit, warna & bentuk baju/jaket/hijab/rok/celana, bentuk rambut/topi, "
                "aksesori (kacamata/tas/kalung/dll), proporsi tinggi/skala, wajah, dan `gerakan_khas`.\n"
                "Bentuk yang diizinkan di `badan`: bola, kapsul, silinder, kerucut, cincin, kotak, putar (dengan `profil`).\n"
                "Bahan yang diizinkan: clay, kain, batik, logam, kaca, cairan, nyala.\n"
                "Balas HANYA JSON murni (satu objek karakter dengan key nama/tentang/suara/tinggi/skala/warna/badan/kepala/wajah/lengan/kaki/gerakan_khas), tanpa markdown ```json.\n\n"
                f"CONTOH SKEMA:\n{schema_example[:2800]}"
            )
            resp = client.interactions.create(
                model=CONFIG.gemini_text_model,
                input=[
                    {"type": "image", "mime_type": mime, "data": b64},
                    {"type": "text", "text": prompt},
                ],
            )
            raw_text = (getattr(resp, "output_text", None) or "").strip()
            if not raw_text:
                outputs = getattr(resp, "outputs", None) or []
                for o in outputs:
                    if getattr(o, "text", None):
                        raw_text += o.text
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE)
            cozy_char = json.loads(raw_text)
            if isinstance(cozy_char, dict) and len(cozy_char) == 1 and "badan" not in cozy_char:
                cozy_char = next(iter(cozy_char.values()))
            if isinstance(cozy_char, dict) and cozy_char.get("badan") and cozy_char.get("wajah"):
                cozy_char["nama"] = name
                (folder / "cozy_char.json").write_text(json.dumps(cozy_char, indent=2, ensure_ascii=False), encoding="utf-8")
                return {
                    "ok": True,
                    "actor_id": actor_id,
                    "cozy_char": cozy_char,
                    "source": f"Gemini Vision ({CONFIG.gemini_text_model})",
                    "note": f"JSON 3D '{name}' berhasil dirancang dari foto & disimpan ke cozy_char.json!",
                }
        except Exception as exc:
            err_msg = str(exc)
    else:
        err_msg = "MOCK_MODE aktif"

    # Fallback: sampling warna asli foto -> bangun JSON 3D kustom (Roblox blocky atau clay)
    cols = _sample_ref_colors({"actor_id": actor_id})
    human_tpl, _ = _load_templates()
    if style == "roblox":
        c = {
            "nama": name, "tentang": f"{role} (Roblox Blocky Style)", "tinggi": 1.95, "skala": 1.0,
            "warna": {"kulit": cols["skin"], "kemeja": cols["shirt"], "celana": cols["pants"], "rambut": cols["hair"], "aksen": "#F6AD55", "alis": cols["hair"]},
            "badan": [
                {"bentuk": "kotak", "bahan": "clay", "warna": "kemeja", "ukuran": [0.78, 0.72, 0.42], "bulat": 0.04, "posisi": [0, 0.80, 0]},
                {"bentuk": "kotak", "bahan": "clay", "warna": "celana", "ukuran": [0.74, 0.30, 0.40], "bulat": 0.03, "posisi": [0, 0.34, 0]},
                {"di": "kepala", "bentuk": "kotak", "bahan": "clay", "warna": "kulit", "ukuran": [0.64, 0.60, 0.56], "bulat": 0.07, "posisi": [0, 1.48, 0]},
                {"di": "kepala", "bentuk": "kotak", "bahan": "clay", "warna": "rambut", "ukuran": [0.70, 0.22, 0.62], "bulat": 0.04, "posisi": [0, 1.77, -0.02]},
                {"di": "kepala", "bentuk": "kotak", "bahan": "clay", "warna": "rambut", "ukuran": [0.68, 0.36, 0.16], "bulat": 0.03, "posisi": [0, 1.56, -0.26]},
            ],
            "kepala": {"poros": [0, 1.18, 0]},
            "wajah": {
                "pusat": [0, 1.48, 0], "radius": [0.34, 0.32, 0.29],
                "mata": {"jarak": 0.13, "tinggi": 0.05, "besar": 0.072, "pupil": 0.65, "kelopak": "kulit"},
                "alis": {"tinggi": 0.13, "panjang": 0.09, "tebal": 0.02, "warna": "alis"},
                "mulut": {"tinggi": -0.14, "lebar": 0.11, "buka": 0.09},
                "pipi": {"warna": "#e07a5f", "jarak": 0.21, "tinggi": -0.04, "besar": 0.05},
            },
            "lengan": {"bahu": [0.46, 1.06, 0.0], "panjang": 0.30, "tebal": 0.125, "warna": "kemeja", "tangan": "kulit", "besar_tangan": 0.11},
            "kaki": {"jarak": 0.19, "panjang": 0.24, "tebal": 0.14, "warna": "celana", "sepatu": "#1e293b"},
            "gerakan_khas": ["lambai", "lompat"],
        }
    else:
        c = _build_char(human_tpl, name, cols["shirt"], "#F6AD55", role, idx=abs(hash(actor_id)) % 3)
        c["warna"]["kulit"] = cols["skin"]
        c["warna"]["celana"] = cols["pants"]
        c["warna"]["alis"] = cols["hair"]
    (folder / "cozy_char.json").write_text(json.dumps(c, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "actor_id": actor_id,
        "cozy_char": c,
        "source": f"Color-Sampling Lokal ({err_msg})",
        "note": f"JSON 3D '{name}' dibuat dari warna foto ({err_msg}) & bisa langsung diedit/revisi!",
    }


def _save_rpg_actor(payload: dict) -> dict:
    """Simpan karakter RPG 3D kustom ke talent_bank/<id>/cozy_char.json + profile.json (reusable lintas episode)."""
    from core.schemas import ActorProfile

    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("Nama karakter RPG wajib diisi.")
    role = str(payload.get("role") or "Karakter 3D Kustom").strip()
    cozy_char = payload.get("cozy_char")
    if not isinstance(cozy_char, dict) or not cozy_char.get("badan"):
        raise ValueError("Data model 3D cozy_char belum lengkap.")

    actor_id = slugify_id(name, fallback="rpg_actor")
    folder = STORAGE.talent_bank_dir / actor_id
    folder.mkdir(parents=True, exist_ok=True)
    cozy_char["nama"] = name
    cozy_char["tentang"] = role
    (folder / "cozy_char.json").write_text(json.dumps(cozy_char, indent=2, ensure_ascii=False), encoding="utf-8")

    warna = cozy_char.get("warna") or {}
    profile = ActorProfile(
        actor_id=actor_id,
        name=name,
        role_archetype=role,
        default_outfit=f"Baju {warna.get('kemeja', '#2B6CB0')}, celana {warna.get('celana', '#2D3748')}",
        visual_anchor=f"{name}, karakter 3D RPG kustom, peran {role}",
        voice_id=str(payload.get("voice_id") or "Charon").strip(),
        voice_style=str(payload.get("voice_style") or "Natural").strip(),
    )
    (folder / "profile.json").write_text(profile.model_dump_json(indent=2), encoding="utf-8")

    # Opsional: simpan foto referensi dari canvas WebGL 3D (snapshot dataURL!) bila dikirim
    snap = str(payload.get("snapshot_data_url") or "")
    if snap.startswith("data:image/png;base64,"):
        import base64
        b64 = snap.split(",", 1)[1]
        (folder / "front.png").write_bytes(base64.b64decode(b64))
    return {"ok": True, "actor_id": actor_id, "name": name, "note": f"Karakter 3D RPG '{name}' tersimpan & reusable (cozy_char.json)!"}


def _generate_bg(payload: dict) -> dict:
    prompt_id = str(payload.get("prompt") or "Gang kampung Indonesia malam hari dengan lampu hangat").strip()
    ratio = str(payload.get("ratio") or "9:16")
    slug = slugify_id(prompt_id[:36], fallback="bg")
    out_file = STORAGE.backgrounds_dir / f"{slug}_{int(time.time())}.png"
    STORAGE.backgrounds_dir.mkdir(parents=True, exist_ok=True)

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            import base64
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            full_prompt = (
                f"Atmospheric cinematic background environment, {prompt_id}, empty scene with no characters in center, "
                "detailed lighting, clean composition. No text, no watermarks, no borders."
            )
            interaction = client.interactions.create(
                model=CONFIG.gemini_image_model,
                input=full_prompt,
                response_format={
                    "type": "image",
                    "aspect_ratio": "9:16" if ratio == "9:16" else "16:9",
                    "image_size": "1K",
                },
            )
            if not interaction.output_image or not interaction.output_image.data:
                raise RuntimeError("Model tidak mengembalikan data gambar.")
            out_file.write_bytes(base64.b64decode(interaction.output_image.data))
            return {
                "ok": True,
                "name": out_file.name,
                "url": f"/media/backgrounds/{urllib.parse.quote(out_file.name)}",
                "note": f"AI Background selesai ({CONFIG.gemini_image_model})!",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Generate AI BG gagal: {exc}"}

    return {
        "ok": False,
        "message": "MOCK_MODE aktif / belum ada GEMINI_API_KEY. Pakai latar 3D prosedural (gang/studio) 0-token dulu, atau matikan MOCK_MODE di .env untuk generate AI Background.",
    }


# ------------------------------------------------------------------
# Cartoon 2D in 3D World (SKILL: cartoon-2d-dunia-3d-video) APIs
# ------------------------------------------------------------------
_C2D_SESSIONS: dict[str, dict] = {}


def _c2d_extract_timeline(audio_path: Path, text: str, fps: int = 30) -> dict:
    """Ekstrak durasi, 30fps RMS envelope (lip-sync), dan word timestamps untuk caption 1-2 kata."""
    import array
    import math
    import wave

    ffmpeg = _find_ffmpeg()
    pcm_proc = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(audio_path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if pcm_proc.returncode != 0 or not pcm_proc.stdout:
        raise RuntimeError("Gagal membaca audio untuk analisis timeline.json.")
    samples = array.array("h")
    raw = pcm_proc.stdout[: len(pcm_proc.stdout) // 2 * 2]
    samples.frombytes(raw)
    hz = 16000
    duration = max(1.0, len(samples) / hz)
    total_frames = max(1, math.ceil(duration * fps))
    step = hz // fps
    rms = []
    for i in range(total_frames):
        seg = samples[i * step : (i + 1) * step]
        if not seg:
            rms.append(0.0)
        else:
            rms.append(math.sqrt(sum(v * v for v in seg) / len(seg)))
    sorted_r = sorted(v for v in rms if v > 80)
    peak = sorted_r[int(len(sorted_r) * 0.92)] if sorted_r else 1.0
    env = [round(min(1.0, max(0.0, (v / max(peak, 1e-4) - 0.05) / 0.95)), 3) for v in rms]

    # Bagi word timestamps proporsional panjang kata sepanjang durasi audio
    words = [w for w in re.split(r"\s+", (text or "").strip()) if w]
    total_chars = max(1, sum(len(w) for w in words))
    word_ts = []
    cursor = 0.05
    usable = max(0.5, duration - 0.1)
    for w in words:
        w_dur = usable * (len(w) / total_chars)
        word_ts.append({"word": w, "start": round(cursor, 3), "end": round(cursor + w_dur, 3)})
        cursor += w_dur

    return {
        "duration": round(duration, 3),
        "fps": fps,
        "total_frames": total_frames,
        "rms": env,
        "words": word_ts,
    }


def _split_into_fast_beats(lines: list[str], total_dur: float, target_sec: float = 2.8) -> list[str]:
    """Pecah paragraf panjang menjadi beat pendek ~2.5-3.5s per shot agar kamera dinamis (anti Shot 35s!)."""
    raw_beats: list[str] = []
    for ln in lines:
        for sent in re.split(r"(?<=[.!?])\s+", ln.strip()):
            sent = sent.strip()
            if not sent:
                continue
            words = sent.split()
            if len(words) <= 10:
                raw_beats.append(sent)
            else:
                for i in range(0, len(words), 8):
                    raw_beats.append(" ".join(words[i : i + 8]))
    if not raw_beats:
        return lines
    # Jika durasi per beat masih > 3.8s, pecah lagi tiap 5 kata
    if total_dur / max(1, len(raw_beats)) > 3.8:
        finer: list[str] = []
        for b in raw_beats:
            ws = b.split()
            if len(ws) > 6:
                for i in range(0, len(ws), 5):
                    finer.append(" ".join(ws[i : i + 5]))
            else:
                finer.append(b)
        raw_beats = finer
    return raw_beats


def _detect_prop_from_text(text: str) -> str:
    low = (text or "").lower()
    mapping = [
        ("harimau", ("harimau", "macan", "tiger")),
        ("rusa", ("rusa", "kijang", "kancil")),
        ("burung", ("burung", "kicau")),
        ("elang", ("elang", "garuda")),
        ("ular", ("ular", "kobra")),
        ("monyet", ("monyet", "kera", "orangutan")),
        ("gajah", ("gajah",)),
        ("anjing", ("anjing",)),
        ("kucing", ("kucing",)),
        ("api_unggun", ("api unggun", "api ", "terbakar", "membakar")),
        ("tenda", ("tenda", "kemah", "camp")),
        ("truk", ("truk", "pickup", "mobil kayu")),
        ("motor", ("motor", "sepeda motor")),
        ("perahu", ("perahu", "sampan", "kapal")),
        ("gergaji_mesin", ("gergaji", "chainsaw")),
        ("pohon_tumbang", ("tumbang", "balok kayu", "batang kayu", "gelondongan")),
        ("brankas", ("brankas",)),
        ("peti", ("peti", "kotak misteri", "harta")),
        ("drone", ("drone",)),
        ("helikopter", ("helikopter", "heli")),
        ("komputer", ("komputer", "laptop", "layar", "monitor")),
        ("bom", ("bom", "ledak")),
        ("uang", ("uang", "duit", "sogok")),
    ]
    for key, kws in mapping:
        if any(k in low for k in kws):
            return key
    return "none"


def _detect_transform_from_text(text: str) -> str:
    low = (text or "").lower()
    if not any(k in low for k in ("berubah", "dikutuk", "terkutuk", "menjelma", "ubah jadi", "diubah jadi", "sihir jadi", "jadi hewan", "menjadi hewan")):
        return "none"
    animal = _detect_prop_from_text(low)
    allowed = {"harimau", "rusa", "burung", "elang", "ular", "monyet", "gajah", "anjing", "kucing"}
    if animal in allowed:
        return animal
    for a in allowed:
        if a in low:
            return a
    return "none"


def _c2d_generate_storyboard(payload: dict) -> dict:
    """AI Director: susun storyboard kontekstual (lokasi, waktu, karakter fokus, ekspresi, aksi, kamera, VFX) sesuai cerita."""
    raw_lines = [str(x).strip() for x in (payload.get("lines") or []) if str(x).strip()]
    chars = payload.get("chars") or []
    theme = str(payload.get("theme") or "kehutanan").strip().lower()
    default_world = str(payload.get("world") or ("hutan" if theme == "kehutanan" else "lapangan")).strip().lower()
    total_dur = float(payload.get("total_duration") or max(12.0, len(raw_lines) * 3.0))
    if not raw_lines:
        raise ValueError("Naskah kosong. Buat naskah dulu di Tahap 2.")
    lines = _split_into_fast_beats(raw_lines, total_dur)

    char_desc = ", ".join(f"{i}:{c.get('name','Tokoh')}" for i, c in enumerate(chars)) or "0:Tokoh"

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            numbered = "\n".join(f"{i}. {ln}" for i, ln in enumerate(lines))
            prompt = (
                f"Kamu adalah sutradara animasi 2D-in-3D. Rancang storyboard SINEMATIK & SESUAI KONTEKS untuk tiap kalimat.\n"
                f"Tema: {theme}. Karakter (index:nama): {char_desc}.\n"
                f"JANGAN ganti lokasi secara acak! Jika cerita di hutan, tetap pakai `hutan` atau `lapangan` (jangan lompat ke `luar_angkasa`).\n"
                f"Untuk momen KAGET -> pakai `cam: \"crash_zoom\"` atau `\"closeup\"`, `expr: \"kaget\"`, `action: \"shock_recoil\"`.\n"
                f"Untuk momen TIDUR / NGOROK / LELAP / REBAHAN -> pakai `action: \"sleep\"` atau `\"snore\"`, `expr: \"netral\"`, `cam: \"dolly_in\"`.\n"
                f"Untuk momen BERUBAH / DIKUTUK MENJADI HEWAN -> isi `transform` dengan nama hewan (`harimau`, `rusa`, `burung`, `elang`, `ular`, `monyet`, `gajah`, `anjing`, `kucing`), `vfx: \"spark\"`, `cam: \"crash_zoom\"`.\n"
                f"Untuk momen PUKUL/SERANG/TANGKAP -> pakai `action: \"punch\"`, `vfx: \"spark\"`, `cam: \"dutch\"`.\n"
                f"Untuk momen LARI/KABUR -> pakai `action: \"run\"`, `vfx: \"dust\"`, `cam: \"handheld\"`.\n"
                f"Untuk momen LOMPAT/HEBOH -> pakai `action: \"jump\"`, `vfx: \"spark\"`.\n"
                "Pilihan field:\n"
                "- world: hutan | lapangan | kota | ruang_kontrol | luar_angkasa\n"
                "- waktu: siang | senja | malam\n"
                "- zone: 0..5 (ubah zona agar lokasi berpindah di peta 3D luas, JANGAN semua 0!)\n"
                "- prop: none | harimau | rusa | burung | elang | ular | monyet | gajah | anjing | kucing | api_unggun | tenda | truk | motor | perahu | gergaji_mesin | pohon_tumbang | brankas | peti | drone | helikopter | komputer | bom | uang\n"
                "- transform: none | harimau | rusa | burung | elang | ular | monyet | gajah | anjing | kucing\n"
                "- expr: netral | sombong | kaget | ngakak | marah | cemas | senang\n"
                "- action: idle | walk | run | punch | hammer | jump | point | wave | shock_recoil | sleep | snore | faint | sit\n"
                "- cam: wide | closeup | crash_zoom | dolly_in | orbit | low_angle | dutch | whip_pan | top_down | handheld\n"
                "- vfx: none | spark | dust | explosion\n"
                "Balas HANYA JSON array murni (panjang PERSIS sama dengan jumlah kalimat), tanpa markdown:\n"
                '[{"world":"hutan","waktu":"siang","zone":1,"prop":"harimau","transform":"none","charIdx":0,"expr":"kaget","action":"shock_recoil","cam":"crash_zoom","vfx":"spark"}]\n\n'
                f"NASKAH:\n{numbered}"
            )
            resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
            txt = (getattr(resp, "output_text", None) or "").strip()
            if not txt:
                for o in getattr(resp, "outputs", None) or []:
                    if getattr(o, "text", None):
                        txt += o.text
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip(), flags=re.IGNORECASE)
            arr = json.loads(txt)
            if isinstance(arr, list) and len(arr) >= 1:
                dur_each = max(1.8, min(3.8, total_dur / max(1, len(lines))))
                shots = []
                for i, ln in enumerate(lines):
                    item = arr[i] if i < len(arr) and isinstance(arr[i], dict) else {}
                    shots.append({
                        "text": ln,
                        "dur": round(dur_each, 2),
                        "world": item.get("world") or default_world,
                        "waktu": item.get("waktu") or "siang",
                        "zone": int(item.get("zone", i // 2)) % 6,
                        "prop": item.get("prop") or _detect_prop_from_text(ln),
                        "transform": item.get("transform") or _detect_transform_from_text(ln),
                        "charIdx": int(item.get("charIdx", i % max(1, len(chars)))) % max(1, len(chars)),
                        "expr": item.get("expr") or "netral",
                        "action": item.get("action") or "idle",
                        "cam": item.get("cam") or "dolly_in",
                        "vfx": item.get("vfx") or "none",
                    })
                return {"ok": True, "shots": shots, "source": f"Gemini Director ({CONFIG.gemini_text_model})"}
        except Exception as exc:
            err_note = str(exc)
    else:
        err_note = "MOCK_MODE"

    # Smart context-aware local director (bukan modulo acak!)
    dur_each = max(1.8, min(3.8, total_dur / max(1, len(lines))))
    shots = []
    for i, ln in enumerate(lines):
        low = ln.lower()
        world = default_world
        if any(k in low for k in ("hutan", "pohon", "rimba", "kayu", "patroli", "pembalak", "polhut")):
            world = "hutan"
        elif any(k in low for k in ("kota", "jalan", "gedung", "lampu")):
            world = "kota"
        elif any(k in low for k in ("tombol", "layar", "monitor", "kontrol", "panel")):
            world = "ruang_kontrol"
        elif any(k in low for k in ("angkasa", "planet", "bintang", "orbit")):
            world = "luar_angkasa"

        waktu = "malam" if any(k in low for k in ("malam", "gelap", "bulan")) else ("senja" if any(k in low for k in ("sore", "senja", "ledak", "asap")) else "siang")

        # Cocokkan karakter berdasarkan nama yang muncul di kalimat
        c_idx = i % max(1, len(chars))
        for ci, c in enumerate(chars):
            nm = str(c.get("name", "")).lower().split()[0]
            if nm and nm in low:
                c_idx = ci
                break

        prev_ln = lines[i - 1] if i > 0 else ""
        next_ln = lines[i + 1] if i + 1 < len(lines) else ""
        transform_to = _detect_transform_from_text(ln)
        if transform_to == "none" and any(k in low for k in ("berubah", "dikutuk", "terkutuk", "menjelma", "ubah jadi", "diubah jadi")):
            transform_to = _detect_transform_from_text(f"{ln} {next_ln}")
        elif transform_to == "none" and any(k in prev_ln.lower() for k in ("berubah", "dikutuk", "terkutuk", "menjelma", "ubah jadi", "diubah jadi")):
            transform_to = _detect_transform_from_text(f"{prev_ln} {ln}")
        if transform_to != "none":
            expr, action, cam, vfx = "kaget", "shock_recoil", "crash_zoom", "spark"
        elif any(k in low for k in ("ngorok", "mendengkur", "dengkur")):
            expr, action, cam, vfx = "netral", "snore", "dolly_in", "none"
        elif any(k in low for k in ("tidur", "tertidur", "terlelap", "lelap", "rebahan", "terbaring")):
            expr, action, cam, vfx = "netral", "sleep", "dolly_in", "none"
        elif any(k in low for k in ("pingsan", "ambruk tak sadar", "tak sadarkan")):
            expr, action, cam, vfx = "netral", "faint", "low_angle", "dust"
        elif any(k in low for k in ("kaget", "terkejut", "melongo", "terdiam", "pergok", "tiba-tiba", "tidak diduga", "tanpa diduga")):
            expr, action, cam, vfx = "kaget", "shock_recoil", "crash_zoom", "spark"
        elif any(k in low for k in ("pukul", "hajar", "serang", "tangkap", "tendang", "jebak", "gergaji", "palu")):
            expr, action, cam, vfx = "marah", "punch", "dutch", "spark"
        elif any(k in low for k in ("lari", "kabur", "kejar", "melesat", "terbang", "cepat")):
            expr, action, cam, vfx = "cemas", "run", "handheld", "dust"
        elif any(k in low for k in ("ledak", "api", "hancur", "ambruk", "kacau")):
            expr, action, cam, vfx = "kaget", "shock_recoil", "wide", "explosion"
        elif any(k in low for k in ("tawa", "ngakak", "ejek", "sombong", "remeh")):
            expr, action, cam, vfx = "ngakak", "point", "closeup", "none"
        elif any(k in low for k in ("lompat", "menang", "hebat", "berhasil", "akhirnya")):
            expr, action, cam, vfx = "senang", "jump", "low_angle", "spark"
        elif i == 0:
            expr, action, cam, vfx = "senang", "wave", "wide", "none"
        else:
            expr, action, cam, vfx = "netral", "walk", "dolly_in", "none"

        detected_prop = _detect_prop_from_text(ln)
        if transform_to != "none" and detected_prop == transform_to:
            detected_prop = "none"  # karakter itu sendiri yang berubah jadi hewan!

        shots.append({
            "text": ln, "dur": round(dur_each, 2), "world": world, "waktu": waktu,
            "zone": (i // 2) % 6, "prop": detected_prop, "transform": transform_to,
            "charIdx": c_idx, "expr": expr, "action": action, "cam": cam, "vfx": vfx,
        })
    return {"ok": True, "shots": shots, "source": f"Smart Director Lokal ({err_note})"}


def _c2d_assets_path() -> Path:
    p = STORAGE.talent_bank_dir / "_c2d_custom_assets.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _c2d_load_custom_assets() -> dict:
    p = _c2d_assets_path()
    default = {"head": {}, "extra": {}, "hand": {}, "action": {}, "world": {}, "prop": {}}
    if not p.exists():
        return default
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        for k in default:
            if not isinstance(d.get(k), dict):
                d[k] = {}
        return d
    except Exception:
        return default


def _c2d_generate_worlds(payload: dict) -> dict:
    """Baca kebutuhan topik + naskah -> auto-generate 1..4 dunia 3D stylized yang dibutuhkan & simpan permanen."""
    topic = str(payload.get("topic") or "").strip()
    script = str(payload.get("script") or "").strip()
    theme = str(payload.get("theme") or "kehutanan").strip().lower()
    context = f"{topic}\n{script}"[:1600]

    db = _c2d_load_custom_assets()
    created: list[str] = []
    source = "Lokal 0-Token"

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            prompt = (
                f"Baca topik & naskah drama ini (tema: {theme}). Tentukan SEMUA lokasi/dunia 3D yang benar-benar dibutuhkan (2 sampai 4 lokasi unik!).\n"
                f"KONTEKS:\n{context}\n\n"
                "Balas HANYA JSON array murni tanpa markdown:\n"
                '[{"name":"slug_lokasi","desc":"deskripsi singkat","floorColor":"#hex","skyDay":"#hex","skyDusk":"#hex","skyNight":"#hex","props":[{"type":"box|cylinder|cone|sphere","color":"#hex","size":[x,y,z],"pos":[x,y,z]}]}]'
            )
            resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", (getattr(resp, "output_text", "") or "").strip(), flags=re.IGNORECASE)
            arr = json.loads(txt)
            if isinstance(arr, list):
                for item in arr[:4]:
                    if not isinstance(item, dict) or not item.get("name"):
                        continue
                    wname = slugify_id(str(item["name"]), fallback="lokasi")
                    db["world"][wname] = {
                        "floorColor": item.get("floorColor", "#64748b"),
                        "skyDay": item.get("skyDay", "#60a5fa"),
                        "skyDusk": item.get("skyDusk", "#ea580c"),
                        "skyNight": item.get("skyNight", "#0b1026"),
                        "props": item.get("props") or [],
                        "desc": item.get("desc", wname),
                    }
                    created.append(wname)
                if created:
                    source = f"Gemini ({CONFIG.gemini_text_model})"
        except Exception:
            pass

    if not created:
        presets = (
            [
                ("pos_patroli", {"floorColor": "#4b5563", "skyDay": "#60a5fa", "skyDusk": "#ea580c", "skyNight": "#0b1026", "desc": "Pos Patroli Kehutanan",
                    "props": [{"type": "box", "color": "#166534", "size": [3.6, 2.2, 1.8], "pos": [-3.0, 1.1, -5.0]}, {"type": "cylinder", "color": "#78350f", "size": [0.22, 0.28, 2.8], "pos": [3.4, 1.4, -4.6]}, {"type": "cone", "color": "#15803d", "size": [1.3, 2.8, 10], "pos": [3.4, 3.2, -4.6]}]}),
                ("sungai_hutan", {"floorColor": "#0284c7", "skyDay": "#7dd3fc", "skyDusk": "#fb923c", "skyNight": "#0f172a", "desc": "Sungai Perbatasan Hutan",
                    "props": [{"type": "box", "color": "#265322", "size": [10.0, 0.4, 4.0], "pos": [0, 0.2, -5.5]}, {"type": "sphere", "color": "#64748b", "size": [0.9, 0.9, 0.9], "pos": [-2.8, 0.45, -3.5]}, {"type": "cylinder", "color": "#78350f", "size": [0.28, 0.32, 3.4], "pos": [2.2, 0.35, -3.8]}]}),
            ]
            if theme == "kehutanan"
            else [
                ("pasar_ramai", {"floorColor": "#64748b", "skyDay": "#60a5fa", "skyDusk": "#fb923c", "skyNight": "#0b1026", "desc": "Pasar Ramai",
                    "props": [{"type": "box", "color": "#ef4444", "size": [2.6, 1.8, 1.4], "pos": [-3.2, 0.9, -4.6]}, {"type": "box", "color": "#f59e0b", "size": [2.6, 1.8, 1.4], "pos": [3.2, 0.9, -4.6]}]}),
                ("taman_kota", {"floorColor": "#3fb950", "skyDay": "#7dd3fc", "skyDusk": "#f97316", "skyNight": "#0f172a", "desc": "Taman Kota",
                    "props": [{"type": "cylinder", "color": "#94a3b8", "size": [1.4, 1.6, 0.5], "pos": [0, 0.25, -4.2]}, {"type": "cone", "color": "#16a34a", "size": [1.2, 2.8, 10], "pos": [-3.8, 2.0, -5.0]}, {"type": "cone", "color": "#16a34a", "size": [1.2, 2.8, 10], "pos": [3.8, 2.0, -5.0]}]}),
            ]
        )
        for wname, wdata in presets:
            db["world"][wname] = wdata
            created.append(wname)

    _c2d_assets_path().write_text(json.dumps(db, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "created": created, "assets": db, "source": source}


def _c2d_generate_asset(payload: dict) -> dict:
    """Generate aset SVG (head/extra/hand), gerakan (action), atau Dunia 3D (world) baru -> simpan permanen ke JSON."""
    cat = str(payload.get("category") or "hand").strip().lower()
    if cat not in ("head", "extra", "hand", "action", "world", "prop"):
        raise ValueError("Kategori harus: head, extra, hand, action, world, atau prop.")
    name = slugify_id(str(payload.get("name") or "aset_baru"), fallback="aset_baru")
    desc = str(payload.get("description") or name.replace("_", " ")).strip()

    db = _c2d_load_custom_assets()
    source = "Lokal 0-Token"

    if cat == "world":
        world_data = {
            "floorColor": "#64748b",
            "skyDay": "#60a5fa",
            "skyDusk": "#ea580c",
            "skyNight": "#0b1026",
            "props": [
                {"type": "box", "color": "#475569", "size": [3.2, 2.2, 1.4], "pos": [-3.6, 1.1, -4.8]},
                {"type": "box", "color": "#334155", "size": [2.8, 2.8, 1.6], "pos": [3.8, 1.4, -5.2]},
                {"type": "cylinder", "color": "#94a3b8", "size": [0.5, 0.6, 1.6], "pos": [0, 0.8, -3.5]},
            ],
            "desc": desc,
        }
        if not CONFIG.mock_mode and CONFIG.gemini_api_key:
            try:
                from google import genai
                client = genai.Client(api_key=CONFIG.gemini_api_key)
                prompt = (
                    f"Rancang dunia 3D stylized Three.js bernama \"{name}\" ({desc}). "
                    "Balas HANYA JSON murni tanpa markdown:\n"
                    '{"floorColor":"#hex","skyDay":"#hex","skyDusk":"#hex","skyNight":"#hex","props":[{"type":"box|cylinder|cone|sphere","color":"#hex","size":[x,y,z],"pos":[x,y,z]}]} '
                    "(buat 6-10 props di belakang panggung z=-2.5..-8, x=-6..6, y>=0)."
                )
                resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
                txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", (getattr(resp, "output_text", "") or "").strip(), flags=re.IGNORECASE)
                parsed = json.loads(txt)
                if isinstance(parsed, dict) and parsed.get("props"):
                    world_data.update(parsed)
                    source = f"Gemini ({CONFIG.gemini_text_model})"
            except Exception:
                pass
        db["world"][name] = world_data
    elif cat == "action":
        data = {"ampX": 0.25, "ampY": 0.14, "freq": 8.0, "lean": 0.10, "spin": False, "shake": False, "desc": desc}
        if not CONFIG.mock_mode and CONFIG.gemini_api_key:
            try:
                from google import genai
                client = genai.Client(api_key=CONFIG.gemini_api_key)
                prompt = (
                    f"Buat parameter animasi 2D-in-3D untuk gerakan \"{name}\" ({desc}). "
                    "Balas HANYA JSON murni: "
                    '{"ampX":0.0..1.2,"ampY":0.0..1.0,"freq":2..18,"lean":-0.4..0.4,"spin":true|false,"shake":true|false}'
                )
                resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
                txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", (getattr(resp, "output_text", "") or "").strip(), flags=re.IGNORECASE)
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    data.update(parsed)
                    source = f"Gemini ({CONFIG.gemini_text_model})"
            except Exception:
                pass
        db["action"][name] = data
    else:
        pos_hint = (
            "area kepala (x=80..220, y=20..105)" if cat == "head"
            else ("area badan/wajah (x=95..205, y=110..320)" if cat == "extra" else ("objek/hewan utuh di tengah viewBox (x=30..270, y=40..280)" if cat == "prop" else "tangan kanan (x=215..290, y=155..255)"))
        )
        svg_code = (
            f'<rect x="224" y="192" width="38" height="38" rx="8" fill="#f59e0b" stroke="#1a1a1a" stroke-width="4"/>'
            if cat == "hand"
            else (f'<path d="M86 92 Q150 28 214 92 Z" fill="#f59e0b" stroke="#1a1a1a" stroke-width="5"/>' if cat == "head" else f'<circle cx="150" cy="248" r="16" fill="#f59e0b" stroke="#1a1a1a" stroke-width="4"/>')
        )
        if not CONFIG.mock_mode and CONFIG.gemini_api_key:
            try:
                from google import genai
                client = genai.Client(api_key=CONFIG.gemini_api_key)
                prompt = (
                    f"Gambar potongan SVG inline (TANPA tag <svg>) untuk aset {cat} bernama \"{name}\" ({desc}) "
                    f"pada viewBox 300x400, ditempatkan di {pos_hint}. "
                    "Gaya kartun outline hitam #1a1a1a stroke-width 3.5-5. Balas HANYA elemen SVG (<path>/<rect>/<circle>/<polygon>)."
                )
                resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
                raw = (getattr(resp, "output_text", "") or "").strip()
                raw = re.sub(r"^```(?:svg|xml|html)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
                raw = re.sub(r"</?svg[^>]*>", "", raw, flags=re.IGNORECASE).strip()
                if "<" in raw and ">" in raw:
                    svg_code = raw
                    source = f"Gemini ({CONFIG.gemini_text_model})"
            except Exception:
                pass
        db[cat][name] = svg_code

    _c2d_assets_path().write_text(json.dumps(db, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "category": cat, "name": name, "assets": db, "source": source}


def _c2d_char_bank_path() -> Path:
    p = STORAGE.talent_bank_dir / "_c2d_chars.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _c2d_load_chars() -> list[dict]:
    p = _c2d_char_bank_path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _c2d_save_chars(payload: dict) -> dict:
    chars = payload.get("chars") or []
    if not isinstance(chars, list) or not chars:
        raise ValueError("Daftar karakter kosong.")
    existing = {str(c.get("id") or slugify_id(c.get("name", "c"))): c for c in _c2d_load_chars() if isinstance(c, dict)}
    for c in chars:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        cid = str(c.get("id") or slugify_id(c["name"], fallback="tokoh"))
        c["id"] = cid
        existing[cid] = c
    merged = list(existing.values())
    _c2d_char_bank_path().write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "count": len(merged), "chars": merged}


def _c2d_generate_concept(payload: dict) -> dict:
    """Generate konsep cerita + daftar tokoh SVG 2D otomatis berdasarkan Topik & Tema (Kehutanan / Random)."""
    import random

    theme = str(payload.get("theme") or "kehutanan").strip().lower()
    raw_topic = str(payload.get("topic") or "").strip()
    dur_sec = max(15, min(1800, int(payload.get("duration") or 60)))

    kehutanan_pool = [
        {"id": "polhut", "name": "Polhut", "gender": "cowok", "trait": "tegas, berani", "style": "modern", "body": "#2e7d32", "acc": "topi", "accColor": "#558b2f", "extra": "badge", "hand": "ht", "voice": "Fenrir", "theme": "kehutanan"},
        {"id": "peh", "name": "PEH", "gender": "cowok", "trait": "teliti, cerdas", "style": "modern", "body": "#15803d", "acc": "helm", "accColor": "#facc15", "extra": "kacamata", "hand": "teropong", "voice": "Orus", "theme": "kehutanan"},
        {"id": "penyuluh", "name": "Penyuluh", "gender": "cewek", "trait": "ramah, sabar", "style": "modern", "body": "#0f766e", "acc": "hijab", "accColor": "#0d9488", "extra": "lanyard", "hand": "buku", "voice": "Leda", "theme": "kehutanan"},
        {"id": "warga", "name": "Warga", "gender": "cowok", "trait": "polos, panik", "style": "roblox", "body": "#d97706", "acc": "caping", "accColor": "#78350f", "extra": "syal", "hand": "senter", "voice": "Puck", "theme": "kehutanan"},
        {"id": "penjahat", "name": "Penjahat Hutan", "gender": "cowok", "trait": "licik, seram", "style": "roblox", "body": "#334155", "acc": "beanie", "accColor": "#0f172a", "extra": "masker", "hand": "gergaji", "voice": "Charon", "theme": "kehutanan"},
    ]
    random_pool = [
        {"id": "budi", "name": "Budi", "gender": "cowok", "body": "#ef4444", "acc": "topi", "accColor": "#dc2626", "extra": "none", "theme": "random"},
        {"id": "raka", "name": "Raka", "gender": "cowok", "body": "#2563eb", "acc": "helm", "accColor": "#eab308", "extra": "kumis", "theme": "random"},
        {"id": "sari", "name": "Sari", "gender": "cewek", "body": "#a855f7", "acc": "sanggul", "accColor": "#1f2937", "extra": "kacamata", "theme": "random"},
        {"id": "tono", "name": "Tono", "gender": "cowok", "body": "#16a34a", "acc": "headset", "accColor": "#0f172a", "extra": "syal", "theme": "random"},
    ]

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            theme_desc = (
                "Tema KEHUTANAN Indonesia. Gunakan karakter relevan dari: Polhut (hijau tua), "
                "PEH / Pengendali Ekosistem Hutan (hijau rimba), Penyuluh Kehutanan (teal), "
                "Warga (cokelat/oranye), atau Penjahat Hutan / Pembalak Liar (gelap)."
                if theme == "kehutanan"
                else "Tema RANDOM / bebas, kreatif, lucu, atau fakta unik dengan karakter bebas."
            )
            prompt = (
                f"Rancang konsep video pendek ({dur_sec} detik) kartun 2D di dunia 3D yang SANGAT DETAIL.\n"
                f"{theme_desc}\n"
                f"Topik dari user (kosong berarti buat ide terbaik): \"{raw_topic}\".\n"
                "Balas HANYA JSON murni tanpa markdown ```json dengan format:\n"
                '{"topic":"premis singkat 2 kalimat menarik + punchline","summary":"ringkasan alur cerita detail 3-4 kalimat dari awal sampai akhir","plot_beats":["Babak 1: ...","Babak 2: ...","Babak 3: ...","Babak 4: ..."],"transformations":["Nama Tokoh -> hewan/wujud (jika ada kutukan/perubahan)"],"world":"hutan|lapangan|kota|ruang_kontrol|luar_angkasa","props":["daftar properti/hewan yg dibutuhkan cerita"],"locations":["daftar 3-4 zona latar kejadian"],"chars":[{"id":"slug","name":"Nama","gender":"cowok|cewek","role":"peran dalam cerita","trait":"karakteristik fisik & sifat sangat detail","style":"modern|roblox","body":"#hex","acc":"topi|helm|rambut|sanggul|headset|hijab|caping|beanie","accColor":"#hex","extra":"none|badge|kacamata|masker|syal|kumis|dasi|kalung|rompi","hand":"none|palu|gergaji|senter|ht|hp|buku|pedang|teropong","voice":"Charon|Puck|Fenrir|Leda|Orus|Aoede"}]} '
                "(jumlah chars: 2 sampai 4 tokoh, tiap tokoh WAJIB punya `voice` berbeda dan `trait` yang jelas!)."
            )
            resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
            txt = (getattr(resp, "output_text", None) or "").strip()
            if not txt:
                for o in getattr(resp, "outputs", None) or []:
                    if getattr(o, "text", None):
                        txt += o.text
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip(), flags=re.IGNORECASE)
            data = json.loads(txt)
            if isinstance(data, dict) and data.get("topic") and data.get("chars"):
                for ch in data["chars"]:
                    ch.setdefault("theme", theme)
                    ch.setdefault("extra", "none")
                _c2d_save_chars({"chars": data["chars"]})
                return {"ok": True, **data, "source": f"Gemini ({CONFIG.gemini_text_model})"}
        except Exception as exc:
            err_note = str(exc)
    else:
        err_note = "MOCK_MODE"

    if theme == "kehutanan":
        idea = raw_topic or (
            "Saat patroli di hutan hujan, Polhut dan PEH memergoki Penjahat Hutan yang nekat membawa gergaji raksasa "
            "berkat laporan cepat dari Warga dan Penyuluh. Bukannya lari, jebakan lucu Penyuluh bikin penjahat itu terjebak sendiri!"
        )
        chars = [kehutanan_pool[0], kehutanan_pool[4], kehutanan_pool[1], kehutanan_pool[3]]
        world = "hutan"
        summary = (
            "Di pos patroli yang tenang, Warga sempat tertidur ngorok sebelum terbangun oleh suara gergaji mesin. "
            "Polhut dan PEH bergerak menyelidiki area penebangan liar dan memergoki Penjahat Hutan. "
            "Ketika Penjahat Hutan mencoba kabur, keanehan hutan terjadi dan semua orang panik hingga akhirnya situasi berhasil dikendalikan."
        )
        plot_beats = [
            "Pembukaan: suasana pos patroli malam, Warga tertidur ngorok lalu kaget mendengar gergaji mesin.",
            "Konflik: Polhut dan PEH melacak suara ke area penebangan dan memergoki Penjahat Hutan.",
            "Klimaks: kejar-kejaran seru melewati pohon tumbang hingga muncul kejutan hutan.",
            "Penutup: Penjahat Hutan tertangkap, hutan kembali aman dan semua tokoh bersorak.",
        ]
        transformations = ["(opsional) Tulis kata 'berubah jadi harimau/ular/burung' di naskah jika ada adegan kutukan"]
    else:
        idea = raw_topic or "Dua warga kampung polos berebut membuat alat terbang paling aneh dari bahan seadanya di lapangan."
        chars = random.sample(random_pool, 3)
        world = random.choice(["lapangan", "kota", "ruang_kontrol", "luar_angkasa"])
        summary = f"Cerita seru tentang {idea} dengan konflik lucu antar karakter yang memiliki sifat dan suara berbeda."
        plot_beats = [
            "Pembukaan: perkenalan tokoh dan keanehan awal di lokasi utama.",
            "Konflik: rencana pertama gagal dengan kekacauan lucu.",
            "Klimaks: twist tak terduga mengubah keadaan secara drastis.",
            "Penutup: punchline kocak yang bikin semua tokoh terdiam.",
        ]
        transformations = []
    _c2d_save_chars({"chars": chars})
    props_needed = ["gergaji_mesin", "pohon_tumbang", "harimau", "tenda"] if theme == "kehutanan" else ["peti", "motor", "api_unggun"]
    locations_needed = ["gerbang_hutan", "pos_patroli", "sungai_perbatasan", "area_penebangan"] if theme == "kehutanan" else ["lapangan_utama", "jalan_utama", "sudut_kota"]
    return {
        "ok": True, "topic": idea, "summary": summary, "plot_beats": plot_beats,
        "transformations": transformations, "world": world,
        "props": props_needed, "locations": locations_needed,
        "chars": chars, "source": f"Lokal 0-Token ({err_note})",
    }


def _c2d_generate_script(payload: dict) -> dict:
    topic = str(payload.get("topic") or "Tukang bangunan polos nekat bikin roket dari kayu").strip()
    dur_sec = max(15, min(1800, int(payload.get("duration") or 60)))
    chars = str(payload.get("characters") or "Budi (polos) vs Raka (sombong)").strip()
    tone = str(payload.get("tone") or "santai & lucu").strip()
    multi_voice = bool(payload.get("multi_voice", True))
    target_words = int(dur_sec * 2.4)
    char_names = [x.strip() for x in re.split(r"\s+vs\s+|,", chars) if x.strip()] or ["Tokoh 1", "Tokoh 2"]

    if not CONFIG.mock_mode and CONFIG.gemini_api_key:
        try:
            from google import genai
            client = genai.Client(api_key=CONFIG.gemini_api_key)
            if multi_voice:
                prompt = (
                    f"Tulis naskah drama pendek berbahasa Indonesia dengan MULTI-SUARA (kombinasi Narator + dialog tiap karakter).\n"
                    f"Topik: {topic}\nTokoh: {chars}\nGaya bahasa: {tone}\nPanjang sekitar {target_words} kata.\n"
                    "ATURAN RETENTION & STORYTELLING (tenfoldmarc/script-skill):\n"
                    "- Kalimat 1 (0-3 detik) WAJIB langsung HOOK konflik/misteri/keanehan (DILARANG membuka dengan 'Pada suatu hari...').\n"
                    "- Setiap 10-15 detik buat ESKALASI / kejutan kecil (pattern interrupt) agar penonton betah sampai akhir.\n"
                    "- Gunakan bahasa Indonesia lisan alami, pendek, ritmis, tanpa kalimat kaku khas AI.\n"
                    "- Tutup dengan twist/punchline tajam.\n"
                    "FORMAT WAJIB: setiap baris HARUS diawali label pembicara diikuti titik dua, contoh:\n"
                    "Narator: ...\n"
                    f"{char_names[0]}: ...\n"
                    f"{char_names[min(1, len(char_names)-1)]}: ...\n"
                    "TANPA label adegan (Scene 1), TANPA label struktur (Hook:, Isi:, CTA:), TANPA tanda markdown."
                )
            else:
                prompt = (
                    f"Tulis naskah storytelling narator orang ketiga berbahasa Indonesia untuk video pendek.\n"
                    f"Topik: {topic}\nTokoh: {chars}\nGaya bahasa: {tone}\nPanjang sekitar {target_words} kata.\n"
                    "ATURAN RETENTION & STORYTELLING (tenfoldmarc/script-skill):\n"
                    "- Kalimat 1 (0-3 detik) WAJIB langsung HOOK konflik/keanehan (DILARANG 'Pada suatu hari...').\n"
                    "- Pola: Hook -> tujuan tokoh -> eskalasi tiap 10-15 detik -> twist tak terduga -> penutup singkat nendang.\n"
                    "- Bahasa Indonesia lisan alami & tajam.\n"
                    "FORMAT WAJIB CLEAN: tampilkan teks narasi mengalir saja per kalimat/paragraf. "
                    "TANPA label adegan (Scene 1), TANPA label struktur (Hook:, Isi:, CTA:), TANPA catatan visual, TANPA tanda markdown."
                )
            resp = client.interactions.create(model=CONFIG.gemini_text_model, input=prompt)
            text = (getattr(resp, "output_text", None) or "").strip()
            if not text:
                for o in getattr(resp, "outputs", None) or []:
                    if getattr(o, "text", None):
                        text += o.text
            text = text.strip()
            if text:
                return {"ok": True, "script": text, "source": f"Gemini ({CONFIG.gemini_text_model})"}
        except Exception as exc:
            return {"ok": False, "error": f"Gemini gagal: {exc}"}

    c0 = char_names[0]
    c1 = char_names[min(1, len(char_names) - 1)]
    if multi_voice:
        text = (
            f"Narator: Hari itu suasana mendadak ramai karena {topic}.\n"
            f"{c0}: Tenang semuanya, aku punya rencana paling jitu untuk mengatasinya!\n"
            f"{c1}: Hahaha, jangan harap rencanamu bakal berhasil secepat itu!\n"
            f"Narator: Tiba-tiba terdengar suara keras yang membuat semua orang kaget.\n"
            f"{c0}: Eh, lihat itu! Percobaan pertama malah bikin debu beterbangan ke mana-mana!\n"
            f"{c1}: Tuh kan sudah kubilang! Eh... tunggu, kok sekarang malah berhasil?!\n"
            f"Narator: Tanpa diduga, hasil akhirnya melampaui semua ekspektasi sampai semua orang melongo.\n"
            f"{c0}: Gimana? Masih mau meremehkan idemu sendiri sekarang?"
        )
    else:
        text = (
            f"Hari itu semua orang mengira {topic} cuma ide gila yang pasti gagal total.\n"
            f"Apalagi tokoh utama kita dengan penuh percaya diri mulai bekerja sementara saingannya cuma tertawa mengejek dari jauh.\n"
            f"Percobaan pertama langsung berakhir kacau sampai debu beterbangan ke seluruh halaman.\n"
            f"Bukannya menyerah, dia malah menambahkan satu ide sederhana yang awalnya terlihat makin aneh.\n"
            f"Semua orang menahan napas saat hitung mundur dimulai.\n"
            f"Tanpa diduga, hasilnya justru melampaui semua ekspektasi sampai saingannya terdiam melongo.\n"
            f"Sejak hari itu, nggak ada lagi yang berani meremehkan ide paling gila sekalipun."
        )
    return {"ok": True, "script": text, "source": "Generator Lokal 0-Token (MOCK)"}


def _pick_edge_profile(speaker: str, idx: int) -> tuple[str, str, str]:
    """Auto-pilih (voice, pitch, rate) msedge-tts sesuai peran/nama karakter."""
    s = (speaker or "narator").lower()
    if any(k in s for k in ("narator", "narrator", "vo")):
        return ("id-ID-ArdiNeural", "+0Hz", "+8%")
    if any(k in s for k in ("penjahat", "pembalak", "antagonis", "preman", "musuh")):
        return ("id-ID-ArdiNeural", "-22Hz", "-4%")
    if any(k in s for k in ("polhut", "polisi", "komandan", "bapak", "darmo", "pak ")):
        return ("id-ID-ArdiNeural", "-10Hz", "+2%")
    if any(k in s for k in ("penyuluh", "sari", "nina", "nadia", "dina", "rina", "wanita", "ibu", "gadis")):
        return ("id-ID-GadisNeural", "+2Hz", "+6%")
    if any(k in s for k in ("peh", "detektif", "raka", "bima")):
        return ("id-ID-ArdiNeural", "-4Hz", "+6%")
    if any(k in s for k in ("warga", "budi", "anak", "tono", "lucu")):
        return ("id-ID-ArdiNeural", "+16Hz", "+10%")
    return ("id-ID-GadisNeural", "+0Hz", "+5%") if idx % 2 else ("id-ID-ArdiNeural", "+6Hz", "+6%")


def _parse_vo_turns(text: str) -> list[tuple[str, str]]:
    turns: list[tuple[str, str]] = []
    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        m = re.match(r"^([A-Za-z0-9_. \-]{2,26})\s*:\s*(.+)$", ln)
        if m:
            turns.append((m.group(1).strip(), m.group(2).strip()))
        else:
            turns.append(("Narator", ln))
    return turns or [("Narator", text.strip())]


def _c2d_generate_vo(payload: dict) -> dict:
    text = str(payload.get("text") or "").strip()
    engine = str(payload.get("engine") or "gemini").strip().lower()
    voice = str(payload.get("voice") or "Charon").strip()
    if not text:
        raise ValueError("Teks voice over masih kosong.")

    out_dir = CONFIG.projects_dir / "_c2d_studio"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_wav = out_dir / "voiceover.wav"
    ffmpeg = _find_ffmpeg()

    if engine == "gemini":
        if CONFIG.mock_mode or not CONFIG.gemini_api_key:
            return {"ok": False, "message": "Nyalakan LIVE GEMINI API di sidebar kiri (atau pilih msedge-tts) untuk generate VO."}
        import base64
        from google import genai
        client = genai.Client(
            api_key=CONFIG.gemini_api_key,
            http_options={"api_version": "v1beta", "timeout": 180_000},
        )
        voice_map: dict[str, str] = {"narator": voice}
        for ch in (payload.get("chars") or []):
            if isinstance(ch, dict) and ch.get("name"):
                voice_map[str(ch["name"]).strip().lower()] = str(ch.get("voice") or "Puck").strip()
        fallback_voices = ["Puck", "Fenrir", "Leda", "Orus", "Aoede"]
        turns = _parse_vo_turns(text)
        unique_speakers = list(dict.fromkeys(sp for sp, _ in turns))
        if len(unique_speakers) == 2:
            speakers_cfg = [
                {"speaker": sp, "voice": voice_map.get(sp.lower(), voice if sp.lower() == "narator" else fallback_voices[i % len(fallback_voices)])}
                for i, sp in enumerate(unique_speakers)
            ]
            content_turns = [
                {"type": "text", "text": dlg, "annotations": [{"type": "speech_metadata", "speaker": sp, "style": "Bahasa Indonesia alami, ekspresif sesuai karakter"}]}
                for sp, dlg in turns
            ]
            speech_config: object = {"speakers": speakers_cfg}
            multi_note = f"multi-speaker ({len(unique_speakers)} suara)"
            interaction = client.interactions.create(
                model=CONFIG.gemini_tts_model,
                input=[{"type": "user_input", "content": content_turns}],
                response_format={"type": "audio"},
                generation_config={"speech_config": speech_config},
            )
            if not interaction.output_audio or not interaction.output_audio.data:
                raise RuntimeError(f"Model TTS {CONFIG.gemini_tts_model} tidak mengembalikan audio.")
            out_wav.write_bytes(base64.b64decode(interaction.output_audio.data))
        elif len(unique_speakers) >= 3:
            # Gemini single-request speakers dibatasi 2 speaker -> render per-turn dengan suara masing-masing lalu gabung FFmpeg!
            tmp_dir = out_dir / "_gemini_parts"
            shutil.rmtree(tmp_dir, ignore_errors=True); tmp_dir.mkdir(parents=True, exist_ok=True)
            part_wavs = []
            for ti, (sp, dlg) in enumerate(turns):
                sp_idx = unique_speakers.index(sp)
                sp_voice = voice_map.get(sp.lower(), voice if sp.lower() == "narator" else fallback_voices[sp_idx % len(fallback_voices)])
                inter = client.interactions.create(
                    model=CONFIG.gemini_tts_model,
                    input=[{"type": "user_input", "content": [{"type": "text", "text": dlg, "annotations": [{"type": "speech_metadata", "style": "Bahasa Indonesia alami, ekspresif sesuai karakter"}]}]}],
                    response_format={"type": "audio"},
                    generation_config={"speech_config": [{"voice": sp_voice}]},
                )
                if not inter.output_audio or not inter.output_audio.data:
                    continue
                pw = tmp_dir / f"g_{ti:03d}.wav"
                pw.write_bytes(base64.b64decode(inter.output_audio.data))
                part_wavs.append(pw)
            if not part_wavs:
                raise RuntimeError(f"Model TTS {CONFIG.gemini_tts_model} tidak mengembalikan audio.")
            concat_txt = tmp_dir / "concat.txt"
            concat_txt.write_text("".join(f"file '{w.resolve().as_posix()}'\n" for w in part_wavs), encoding="utf-8")
            subprocess.run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(out_wav)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
            shutil.rmtree(tmp_dir, ignore_errors=True)
            multi_note = f"multi-speaker ({len(unique_speakers)} suara: {', '.join(unique_speakers[:5])})"
        else:
            content_turns = [{"type": "text", "text": text, "annotations": [{"type": "speech_metadata", "style": "Bahasa Indonesia alami, bercerita santai, lucu, tempo cepat, jeda dramatis sebelum punchline"}]}]
            speech_config = [{"voice": voice}]
            multi_note = f"single-speaker ({voice})"
            interaction = client.interactions.create(
                model=CONFIG.gemini_tts_model,
                input=[{"type": "user_input", "content": content_turns}],
                response_format={"type": "audio"},
                generation_config={"speech_config": speech_config},
            )
            if not interaction.output_audio or not interaction.output_audio.data:
                raise RuntimeError(f"Model TTS {CONFIG.gemini_tts_model} tidak mengembalikan audio.")
            out_wav.write_bytes(base64.b64decode(interaction.output_audio.data))
        tl = _c2d_extract_timeline(out_wav, text, fps=30)
        (out_dir / "timeline.json").write_text(json.dumps(tl, indent=2), encoding="utf-8")
        return {"ok": True, "audio_url": f"/media/projects/_c2d_studio/{out_wav.name}", "timeline": tl, "engine": f"gemini · {multi_note}"}

    elif engine == "edge":
        turns = _parse_vo_turns(text)
        unique_speakers = list(dict.fromkeys(sp for sp, _ in turns))
        # Hormati pilihan dropdown voice per karakter jika tersedia
        voice_to_edge = {
            "Charon": ("id-ID-ArdiNeural", "-18Hz", "-2%"),
            "Fenrir": ("id-ID-ArdiNeural", "-10Hz", "+4%"),
            "Orus": ("id-ID-ArdiNeural", "-2Hz", "+6%"),
            "Puck": ("id-ID-ArdiNeural", "+14Hz", "+10%"),
            "Leda": ("id-ID-GadisNeural", "+2Hz", "+6%"),
            "Aoede": ("id-ID-GadisNeural", "-6Hz", "+4%"),
        }
        char_voice_map: dict[str, tuple[str, str, str]] = {}
        for ch in (payload.get("chars") or []):
            if isinstance(ch, dict) and ch.get("name") and ch.get("voice") in voice_to_edge:
                char_voice_map[str(ch["name"]).strip().lower()] = voice_to_edge[str(ch["voice"]).strip()]

        def _pick_edge_with_chars(sp: str, idx: int) -> tuple[str, str, str]:
            key = (sp or "").strip().lower()
            if key in char_voice_map:
                return char_voice_map[key]
            return _pick_edge_profile(sp, idx)

        tmp_dir = out_dir / "_edge_parts"
        try:
            exact_words = c2d_helpers.edge_tts_with_boundaries(turns, _pick_edge_with_chars, tmp_dir, ffmpeg, out_wav)
            tl = _c2d_extract_timeline(out_wav, text, fps=30)
            if exact_words:
                tl["words"] = exact_words
            (out_dir / "timeline.json").write_text(json.dumps(tl, indent=2), encoding="utf-8")
            engine_lbl = f"edge-tts ({len(unique_speakers)} suara: {', '.join(unique_speakers[:5])})"
            return {"ok": True, "audio_url": f"/media/projects/_c2d_studio/{out_wav.name}", "timeline": tl, "engine": engine_lbl}
        except Exception as exc:
            return {"ok": False, "message": f"msedge-tts gagal: {exc}"}

    elif engine == "piper":
        piper_bin = shutil.which("piper")
        models_dir = CONFIG.base_dir / "models" / "piper"
        onnx_files = sorted(models_dir.glob("*.onnx")) if models_dir.exists() else []
        if not piper_bin or not onnx_files:
            return {
                "ok": False,
                "message": "Piper TTS belum lengkap. Pasang: `pip install piper-tts` lalu taruh file model `.onnx` (mis. `id_ID-news_tts-medium.onnx`) ke folder `models/piper/`.",
            }
        turns = _parse_vo_turns(text)
        tmp_dir = out_dir / "_piper_parts"
        shutil.rmtree(tmp_dir, ignore_errors=True); tmp_dir.mkdir(parents=True, exist_ok=True)
        part_wavs = []
        for ti, (sp, dlg) in enumerate(turns):
            model = onnx_files[hash(sp.lower()) % len(onnx_files)]
            pw = tmp_dir / f"t_{ti:03d}.wav"
            subprocess.run([piper_bin, "--model", str(model), "--output_file", str(pw)], input=dlg, text=True, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            part_wavs.append(pw)
        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text("".join(f"file '{w.resolve().as_posix()}'\n" for w in part_wavs), encoding="utf-8")
        subprocess.run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(out_wav)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        engine_lbl = f"piper-tts offline ({len(onnx_files)} model)"

    elif engine == "kokoro":
        try:
            from kokoro import KPipeline  # type: ignore
            import soundfile as sf  # type: ignore
        except Exception:
            return {
                "ok": False,
                "message": "Kokoro TTS belum terpasang. Pasang: `pip install kokoro soundfile` (catatan: kualitas terbaik Kokoro saat ini di bahasa Inggris/multi-bahasa tertentu).",
            }
        import numpy as np
        pipe = KPipeline(lang_code="a")
        turns = _parse_vo_turns(text)
        k_voices = ["am_adam", "am_michael", "af_heart", "bf_emma", "af_bella"]
        chunks = []
        for sp, dlg in turns:
            v = "af_heart" if any(k in sp.lower() for k in ("penyuluh", "sari", "nina", "wanita", "ibu")) else k_voices[abs(hash(sp.lower())) % len(k_voices)]
            for _, _, audio in pipe(dlg, voice=v, speed=1.0):
                chunks.append(audio)
        full_audio = np.concatenate(chunks)
        sf.write(str(out_wav), full_audio, 24000)
        engine_lbl = "kokoro-tts offline (auto voice per tokoh)"

    else:
        return {"ok": False, "message": f"Engine VO tidak dikenal: {engine}"}

    tl = _c2d_extract_timeline(out_wav, text, fps=30)
    (out_dir / "timeline.json").write_text(json.dumps(tl, indent=2), encoding="utf-8")
    return {"ok": True, "audio_url": f"/media/projects/_c2d_studio/{out_wav.name}", "timeline": tl, "engine": engine_lbl}


def _c2d_render_start(payload: dict) -> dict:
    import uuid
    sid = uuid.uuid4().hex[:10]
    work = CONFIG.projects_dir / "_c2d_studio" / f"frames_{sid}"
    work.mkdir(parents=True, exist_ok=True)
    _C2D_SESSIONS[sid] = {
        "work": work,
        "width": int(payload.get("width") or 720),
        "height": int(payload.get("height") or 1280),
        "fps": int(payload.get("fps") or 30),
        "title": slugify_id(str(payload.get("title") or "kartun_2d_3d"), fallback="kartun_2d_3d"),
        "count": 0,
    }
    return {"ok": True, "session_id": sid}


def _c2d_render_frame(payload: dict) -> dict:
    import base64
    sid = str(payload.get("session_id") or "")
    s = _C2D_SESSIONS.get(sid)
    if not s:
        raise ValueError("Sesi render tidak ditemukan.")
    data_url = str(payload.get("data_url") or "")
    if "," not in data_url:
        raise ValueError("Frame data_url tidak valid.")
    ext = "jpg" if "image/jpeg" in data_url[:32] else "png"
    b64 = data_url.split(",", 1)[1]
    idx = int(payload.get("frame_index", s["count"]))
    (s["work"] / f"f_{idx:05d}.{ext}").write_bytes(base64.b64decode(b64))
    s["count"] = max(s["count"], idx + 1)
    s["ext"] = ext
    return {"ok": True, "saved": idx}


def _c2d_export_remotion(payload: dict) -> dict:
    """Export proyek aktif (karakter, shot, prop, transformasi, & voiceover.wav) ke remotion-studio/src/drama-data.json."""
    remotion_dir = CONFIG.base_dir / "remotion-studio"
    data_path = remotion_dir / "src" / "drama-data.json"
    if not remotion_dir.exists():
        return {"ok": False, "error": "Folder remotion-studio/ tidak ditemukan."}

    raw_chars = payload.get("chars") or []
    raw_shots = payload.get("shots") or []
    title = str(payload.get("title") or "Drama Remotion").strip()

    allowed_props = {
        "none", "gergaji_mesin", "pohon_tumbang", "tenda", "api_unggun",
        "pohon_pinus", "pohon_blok", "batu", "bibit", "papan_lindung", "semak", "harimau",
    }
    allowed_acc = {"topi", "hijab", "helm", "caping", "beanie", "rambut"}
    allowed_hand = {"none", "ht", "buku", "gergaji_mesin", "senter"}
    allowed_actions = {"idle", "walk", "run", "wave", "point", "punch", "jump", "shock_recoil", "sleep", "snore"}
    allowed_expr = {"netral", "senang", "kaget", "marah", "cemas", "ngakak", "sombong"}

    chars = []
    for i, c in enumerate(raw_chars):
        if not isinstance(c, dict):
            continue
        style = "roblox" if c.get("style") == "roblox" else "modern"
        acc = c.get("acc") if c.get("acc") in allowed_acc else "topi"
        hand = c.get("hand") if c.get("hand") in allowed_hand else ("gergaji_mesin" if c.get("hand") == "gergaji" else "none")
        gender = c.get("gender") if c.get("gender") in ("cowok", "cewek") else ("cewek" if acc == "hijab" else "cowok")
        chars.append({
            "id": str(c.get("id") or f"c{i}"),
            "name": str(c.get("name") or f"Tokoh {i+1}"),
            "style": style,
            "gender": gender,
            "body": str(c.get("body") or "#2e7d32"),
            "acc": acc,
            "accColor": str(c.get("accColor") or "#558b2f"),
            "hand": hand,
            "extra": str(c.get("extra") or "none"),
        })
    if not chars:
        chars = [{"id": "bima", "name": "Bima", "style": "modern", "gender": "cowok", "body": "#2e7d32", "acc": "topi", "accColor": "#558b2f", "hand": "ht"}]

    shots = []
    for i, s in enumerate(raw_shots):
        if not isinstance(s, dict):
            continue
        prop = s.get("prop") if s.get("prop") in allowed_props else "none"
        tr = s.get("transform") if s.get("transform") in allowed_props else "none"
        act = s.get("action") if s.get("action") in allowed_actions else "idle"
        expr = s.get("expr") if s.get("expr") in allowed_expr else "netral"
        waktu = s.get("waktu") if s.get("waktu") in ("siang", "senja", "malam") else "siang"
        raw_cam = str(s.get("cam") or "wide")
        if raw_cam == "closeup":
            cam = "closeup_prop" if prop != "none" else "closeup_actor"
        elif raw_cam in ("wide", "closeup_actor", "closeup_prop", "dolly_in", "crash_zoom", "whip_pan"):
            cam = raw_cam
        else:
            cam = "dolly_in"

        shot_obj: dict = {
            "id": f"s{i+1}",
            "text": str(s.get("text") or ""),
            "durationSec": float(s.get("dur") or 3.0),
            "bgStyle": chars[0]["style"],
            "waktu": waktu,
            "focusCharIdx": int(s.get("charIdx") or 0) % len(chars),
            "expr": expr,
            "action": act,
            "cam": cam,
            "prop": prop,
            "transform": tr,
            "transitionBlur": True,
        }
        if tr != "none":
            shot_obj["zoomMask"] = "actor"
            shot_obj["callout"] = {"text": "BERUBAH!", "target": "actor", "color": "#fb923c"}
        elif cam == "closeup_prop" and prop != "none":
            shot_obj["zoomMask"] = "prop"
            shot_obj["callout"] = {"text": prop.replace("_", " ").upper(), "target": "prop", "color": "#facc15"}
        shots.append(shot_obj)

    if not shots:
        return {"ok": False, "error": "Storyboard masih kosong. Generate Storyboard dulu di Tahap 4."}

    # Salin voiceover.wav kalau sudah ada agar siap dipakai di Remotion
    vo_src = CONFIG.projects_dir / "_c2d_studio" / "voiceover.wav"
    has_audio = False
    if vo_src.exists():
        pub_dir = remotion_dir / "public"
        pub_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(vo_src, pub_dir / "voiceover.wav")
        has_audio = True

    out_data = {"title": title, "chars": chars, "shots": shots, "hasAudio": has_audio}
    data_path.parent.mkdir(parents=True, exist_ok=True)
    data_path.write_text(json.dumps(out_data, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "path": str(data_path),
        "shots": len(shots),
        "chars": len(chars),
        "has_audio": has_audio,
    }


def _c2d_render_batch(payload: dict) -> dict:
    """Terima banyak frame sekaligus (batch) untuk mempercepat render 10+ menit."""
    import base64
    sid = str(payload.get("session_id") or "")
    s = _C2D_SESSIONS.get(sid)
    if not s:
        raise ValueError("Sesi render tidak ditemukan.")
    frames = payload.get("frames") or []
    saved = 0
    for item in frames:
        data_url = str(item.get("data_url") or "")
        if "," not in data_url:
            continue
        ext = "jpg" if "image/jpeg" in data_url[:32] else "png"
        idx = int(item.get("frame_index", s["count"]))
        (s["work"] / f"f_{idx:05d}.{ext}").write_bytes(base64.b64decode(data_url.split(",", 1)[1]))
        s["count"] = max(s["count"], idx + 1)
        s["ext"] = ext
        saved += 1
    return {"ok": True, "saved": saved, "total": s["count"]}


def _c2d_delete_char(payload: dict) -> dict:
    cid = str(payload.get("id") or "").strip()
    if not cid:
        raise ValueError("ID karakter kosong.")
    chars = [c for c in _c2d_load_chars() if str(c.get("id")) != cid]
    _c2d_char_bank_path().write_text(json.dumps(chars, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "count": len(chars), "chars": chars}


def _c2d_render_finish(payload: dict) -> dict:
    sid = str(payload.get("session_id") or "")
    s = _C2D_SESSIONS.pop(sid, None)
    if not s:
        raise ValueError("Sesi render tidak ditemukan.")
    ext = s.get("ext", "jpg")
    out_dir = CONFIG.projects_dir / f"c2d_{s['title']}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = out_dir / f"{s['title']}_{int(time.time())}.mp4"
    vo_wav = CONFIG.projects_dir / "_c2d_studio" / "voiceover.wav"
    bgm_name = str(payload.get("bgm") or "").strip()
    bgm_path = (BGM_DIR / bgm_name) if bgm_name else None
    has_bgm = bool(bgm_path and bgm_path.exists())
    has_vo = vo_wav.exists()
    enable_sfx = bool(payload.get("enable_sfx", True))
    shots_in = payload.get("shots") or []
    sfx_wav = None
    if enable_sfx and shots_in:
        try:
            total_dur = max(1.0, s["count"] / max(1, s["fps"]))
            sfx_wav = c2d_helpers.build_sfx_track(
                shots_in, total_dur,
                CONFIG.projects_dir / "_c2d_studio" / "_sfx",
                CONFIG.projects_dir / "_c2d_studio" / "_sfx_mix.wav",
            )
        except Exception:
            sfx_wav = None
    has_sfx = bool(sfx_wav and sfx_wav.exists())
    ffmpeg = _find_ffmpeg()
    cmd = [ffmpeg, "-y", "-framerate", str(s["fps"]), "-i", str(s["work"] / f"f_%05d.{ext}")]
    audio_inputs: list[tuple[str, str]] = []
    idx_in = 1
    if has_vo:
        cmd += ["-i", str(vo_wav)]
        audio_inputs.append((f"[{idx_in}:a]aresample=24000,volume=1.0", "vo"))
        idx_in += 1
    if has_bgm:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]
        audio_inputs.append((f"[{idx_in}:a]aresample=24000,volume=0.10", "bg"))
        idx_in += 1
    if has_sfx:
        cmd += ["-i", str(sfx_wav)]
        audio_inputs.append((f"[{idx_in}:a]aresample=24000,volume=0.65", "sfx"))
        idx_in += 1

    if has_vo and has_bgm:
        # Real Sidechain Audio Ducking (vidmoat/skills) + Broadcast Loudnorm -14 LUFS (kajisho5/ffmpeg-skill)
        vo_expr = "[1:a]aresample=24000,asplit=2[vo_mix][vo_sc]"
        bg_expr = "[2:a]aresample=24000,volume=0.22[bg_raw];[bg_raw][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=350[bg_duck]"
        mix_inputs = ["[vo_mix]", "[bg_duck]"]
        fc_parts = [vo_expr, bg_expr]
        if has_sfx:
            fc_parts.append("[3:a]aresample=24000,volume=0.72[sfx]")
            mix_inputs.append("[sfx]")
        fc = ";".join(fc_parts) + f";{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=2,loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    elif len(audio_inputs) >= 2:
        fc = ";".join(f"{expr}[{lbl}]" for expr, lbl in audio_inputs)
        labels = "".join(f"[{lbl}]" for _, lbl in audio_inputs)
        fc += f";{labels}amix=inputs={len(audio_inputs)}:duration=first:dropout_transition=2,loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    elif len(audio_inputs) == 1:
        expr, lbl = audio_inputs[0]
        cmd += ["-filter_complex", f"{expr},loudnorm=I=-14:TP=-1.5:LRA=11[{lbl}]", "-map", "0:v", "-map", f"[{lbl}]", "-c:a", "aac", "-b:a", "192k", "-shortest"]

    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart", str(out_mp4)]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    shutil.rmtree(s["work"], ignore_errors=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg encode gagal:\n{proc.stderr[-800:]}")
    rel = out_mp4.relative_to(CONFIG.projects_dir).as_posix()
    parts_out: list[dict] = []

    split_sec = int(payload.get("split_seconds") or 0)
    show_overlay = bool(payload.get("part_overlay", True))
    overlay_title = str(payload.get("overlay_title") or s["title"].replace("_", " ").title()).strip()
    if split_sec >= 15:
        import math
        total_dur = max(1.0, s["count"] / max(1, s["fps"]))
        num_parts = max(1, math.ceil(total_dur / split_sec))
        font_file = "C\\:/Windows/Fonts/arialbd.ttf" if os.name == "nt" else "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        safe_title = c2d_helpers.escape_drawtext(overlay_title)
        for pi in range(num_parts):
            start_s = pi * split_sec
            part_mp4 = out_dir / f"{s['title']}_part_{pi + 1:02d}.mp4"
            p_cmd = [ffmpeg, "-y", "-ss", str(start_s), "-t", str(split_sec), "-i", str(out_mp4)]
            if show_overlay:
                vf = (
                    f"drawtext=fontfile='{font_file}':text='{safe_title}':"
                    "fontsize=38:fontcolor=white:borderw=4:bordercolor=black:"
                    "x=(w-text_w)/2:y=95,"
                    f"drawtext=fontfile='{font_file}':text='PART {pi + 1} / {num_parts}':"
                    "fontsize=34:fontcolor=0xFACC15:borderw=4:bordercolor=black:"
                    "x=(w-text_w)/2:y=148"
                )
                p_cmd += ["-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19"]
            else:
                p_cmd += ["-c:v", "copy"]
            p_cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(part_mp4)]
            subprocess.run(p_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
            prel = part_mp4.relative_to(CONFIG.projects_dir).as_posix()
            parts_out.append({"part": pi + 1, "name": part_mp4.name, "url": f"/media/projects/{urllib.parse.quote(prel)}"})

    return {
        "ok": True,
        "video_url": f"/media/projects/{urllib.parse.quote(rel)}",
        "output_path": str(out_mp4),
        "frames": s["count"],
        "parts": parts_out,
    }


class StudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        pass

    def _send(self, data: bytes, content_type: str = "application/json; charset=utf-8", status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, obj: dict, status: int = 200) -> None:
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), status=status)

    def _serve_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self._send_json({"error": "Not found"}, status=404)
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self._send(path.read_bytes(), content_type=ctype)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        if p in ("/", "/index.html"):
            return self._serve_file(WEB_DIR / "studio.html")
        if p.startswith("/mesin/"):
            rel = urllib.parse.unquote(p[len("/mesin/"):])
            target = (MESIN_DIR / rel).resolve()
            if MESIN_DIR.resolve() in target.parents:
                return self._serve_file(target)
            return self._send_json({"error": "Forbidden"}, status=403)
        if p.startswith("/media/"):
            parts = urllib.parse.unquote(p[len("/media/"):]).split("/", 1)
            if len(parts) == 2:
                roots = {
                    "talent_bank": CONFIG.talent_bank_dir.resolve(),
                    "projects": CONFIG.projects_dir.resolve(),
                    "aset-musik": BGM_DIR.resolve(),
                    "backgrounds": STORAGE.backgrounds_dir.resolve(),
                }
                root = roots.get(parts[0])
                if root:
                    target = (root / parts[1]).resolve()
                    if root in target.parents or target == root:
                        return self._serve_file(target)
            return self._send_json({"error": "Forbidden"}, status=403)
        if p == "/api/load_preview":
            qs = urllib.parse.parse_qs(parsed.query)
            proj = (qs.get("project") or ["_live_preview"])[0]
            cozy_dir = (CONFIG.projects_dir / proj / "_cozy_proj").resolve()
            if CONFIG.projects_dir.resolve() not in cozy_dir.parents or not (cozy_dir / "naskah.json").exists():
                return self._send_json({"error": "Project preview belum ditemukan"}, status=404)
            lembar = json.loads((cozy_dir / "lembar-karakter.json").read_text(encoding="utf-8"))
            naskah = json.loads((cozy_dir / "naskah.json").read_text(encoding="utf-8"))
            actors = {a.actor_id.lower(): a for a in STORAGE.list_actors()}
            actors_by_name = {a.name.lower(): a for a in STORAGE.list_actors()}
            mapping = []
            for idx, (cid, ch) in enumerate(lembar.items()):
                name = ch.get("nama", cid)
                found = actors.get(cid.replace("-", "_").lower()) or actors_by_name.get(name.lower())
                img_url = _actor_image_url(found.actor_id) if found else None
                color = ch.get("warna", {}).get("kemeja") or ch.get("warna", {}).get("cairan") or PALETTE[idx % len(PALETTE)]
                mode = "ai_cutout" if img_url else ("mascot_3d" if "cairan" in ch.get("warna", {}) else "cozy_3d")
                mapping.append({
                    "id": cid,
                    "name": name,
                    "matched": bool(found),
                    "actor_id": found.actor_id if found else None,
                    "image_url": img_url,
                    "mode": mode,
                    "color": color,
                    "source_label": f"Talent Bank ({found.name})" if found else "Kurang -> Auto Three.js 3D",
                })
            total_sec = sum(float(a.get("durasi") or 3.0) for a in naskah.get("adegan", []))
            return self._send_json({
                "title": naskah.get("judul", proj),
                "lembar": lembar,
                "naskah": naskah,
                "mapping": mapping,
                "total_seconds": round(total_sec, 1),
                "scene_count": len(naskah.get("adegan", [])),
            })
        if p == "/api/get_actor":
            qs = urllib.parse.parse_qs(parsed.query)
            aid = slugify_id((qs.get("actor_id") or [""])[0], fallback="")
            folder = (STORAGE.talent_bank_dir / aid).resolve()
            if not aid or STORAGE.talent_bank_dir.resolve() not in folder.parents or not folder.exists():
                return self._send_json({"error": "Aktor tidak ditemukan"}, status=404)
            prof_f = folder / "profile.json"
            cozy_f = folder / "cozy_char.json"
            return self._send_json({
                "ok": True,
                "actor_id": aid,
                "profile": json.loads(prof_f.read_text(encoding="utf-8")) if prof_f.exists() else {},
                "cozy_char": json.loads(cozy_f.read_text(encoding="utf-8")) if cozy_f.exists() else None,
                "image_url": _actor_image_url(aid),
            })
        if p == "/api/c2d/custom_assets":
            return self._send_json({"ok": True, "assets": _c2d_load_custom_assets()})
        if p == "/api/c2d/draft":
            return self._send_json(c2d_helpers.load_draft(CONFIG.projects_dir))
        if p == "/api/c2d/chars":
            return self._send_json({"ok": True, "chars": _c2d_load_chars()})
        if p == "/api/state":
            actors = [
                {
                    "actor_id": a.actor_id,
                    "name": a.name,
                    "role": a.role_archetype,
                    "image_url": _actor_image_url(a.actor_id),
                }
                for a in STORAGE.list_actors()
            ]
            return self._send_json({
                "actors": actors,
                "bgm_list": _list_bgm(),
                "backgrounds": _list_backgrounds(),
                "outputs": _list_outputs(),
                "mock_mode": CONFIG.mock_mode,
                "has_gemini_key": bool(CONFIG.gemini_api_key),
                "has_cozy": COZY_SCRIPT.exists(),
                "tts_status": c2d_helpers.tts_engines_status(CONFIG.base_dir, bool(CONFIG.gemini_api_key)),
            })
        return self._send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            return self._send_json({"error": "JSON tidak valid"}, status=400)

        try:
            if self.path == "/api/c2d/generate_worlds":
                return self._send_json(_c2d_generate_worlds(payload))
            if self.path == "/api/c2d/generate_asset":
                return self._send_json(_c2d_generate_asset(payload))
            if self.path == "/api/c2d/draft":
                return self._send_json(c2d_helpers.save_draft(CONFIG.projects_dir, payload))
            if self.path == "/api/c2d/delete_char":
                return self._send_json(_c2d_delete_char(payload))
            if self.path == "/api/c2d/export_remotion":
                return self._send_json(_c2d_export_remotion(payload))
            if self.path == "/api/c2d/render_mp4_batch":
                return self._send_json(_c2d_render_batch(payload))
            if self.path == "/api/c2d/save_chars":
                return self._send_json(_c2d_save_chars(payload))
            if self.path == "/api/c2d/generate_storyboard":
                return self._send_json(_c2d_generate_storyboard(payload))
            if self.path == "/api/c2d/generate_concept":
                return self._send_json(_c2d_generate_concept(payload))
            if self.path == "/api/c2d/generate_script":
                return self._send_json(_c2d_generate_script(payload))
            if self.path == "/api/c2d/generate_vo":
                return self._send_json(_c2d_generate_vo(payload))
            if self.path == "/api/c2d/render_mp4_start":
                return self._send_json(_c2d_render_start(payload))
            if self.path == "/api/c2d/render_mp4_frame":
                return self._send_json(_c2d_render_frame(payload))
            if self.path == "/api/c2d/render_mp4_finish":
                return self._send_json(_c2d_render_finish(payload))
            if self.path == "/api/toggle_mode":
                CONFIG.mock_mode = not CONFIG.mock_mode
                return self._send_json({
                    "ok": True,
                    "mock_mode": CONFIG.mock_mode,
                    "has_gemini_key": bool(CONFIG.gemini_api_key),
                })
            if self.path == "/api/generate_tts":
                return self._send_json(_generate_tts(payload))
            if self.path == "/api/map_actors":
                return self._send_json(_map_script_to_cozy(payload))
            if self.path == "/api/render_export":
                return self._send_json(_render_export(payload))
            if self.path == "/api/generate_outline":
                return self._send_json(_generate_outline(payload))
            if self.path == "/api/generate_story":
                return self._send_json(_generate_story(payload))
            if self.path == "/api/generate_actor":
                return self._send_json(_generate_actor(payload))
            if self.path == "/api/generate_mass_actors":
                return self._send_json(_generate_mass_actors(payload))
            if self.path == "/api/generate_scene":
                return self._send_json(_generate_single_scene(payload))
            if self.path == "/api/sample_ref_colors":
                return self._send_json(_sample_ref_colors(payload))
            if self.path == "/api/photo_to_cozy_json":
                return self._send_json(_photo_to_cozy_json(payload))
            if self.path == "/api/save_rpg_actor":
                return self._send_json(_save_rpg_actor(payload))
            if self.path == "/api/generate_bg":
                return self._send_json(_generate_bg(payload))
            return self._send_json({"error": "Endpoint tidak dikenal"}, status=404)
        except Exception as exc:
            return self._send_json({"error": str(exc)}, status=500)


def main() -> None:
    port = int(os.environ.get("STUDIO_PORT", "8765"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), StudioHandler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    print(f"[Three.js Drama Studio] Running at {url}")
    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[Three.js Drama Studio] Stopped.")


if __name__ == "__main__":
    main()
