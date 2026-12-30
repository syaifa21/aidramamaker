"""Bridge integrasi mesin animasi prosedural 0-Token `animasi-cozy` (Three.js + Headless Chrome + Lip-Sync)."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

from core.config import AppConfig
from core.schemas import ActorProfile, EpisodeScript, Scene, slugify_id

LogCallback = Callable[[str], None]

CAMERA_PRESETS: tuple[str, ...] = (
    "auto",
    "dolly_in",
    "dolly_out",
    "orbit",
    "truck",
    "crane",
    "dutch",
    "vertigo",
    "crash_zoom",
    "handheld",
)


def map_actors_summary(
    script: EpisodeScript,
    actor_map: dict[str, ActorProfile],
    talent_bank_dir: Optional[Path] = None,
) -> list[dict]:
    """Ringkasan pemetaan aktor Tahap 0 (Talent Bank AI Cutout vs Auto 3D Prosedural)."""
    actor_ids: list[str] = []
    for aid in script.selected_actor_ids:
        if aid not in actor_ids:
            actor_ids.append(aid)
    for sc in script.scenes:
        for aid in sc.cast_actor_ids:
            if aid not in actor_ids:
                actor_ids.append(aid)
    result: list[dict] = []
    for aid in actor_ids:
        actor = actor_map.get(aid)
        has_img = False
        if talent_bank_dir:
            folder = talent_bank_dir / slugify_id(aid, fallback="actor")
            has_img = (folder / "full_body.png").exists() or (folder / "front.png").exists()
        is_mascot = bool(actor and any(k in actor.role_archetype.lower() for k in ("maskot", "hewan", "kucing", "chibi")))
        if has_img and not is_mascot:
            mode = "ai_cutout"
            label = "Talent Bank -> AI Cutout 2.5D"
        elif is_mascot:
            mode = "mascot_3d"
            label = "3D Maskot Three.js"
        else:
            mode = "cozy_3d"
            label = "Kurang/Tanpa Foto -> Auto 3D Three.js"
        result.append({
            "actor_id": aid,
            "name": actor.name if actor else aid,
            "mode": mode,
            "label": label,
            "has_image": has_img,
        })
    return result


def _win_kwargs() -> dict:
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kwargs


def _pick_cozy_waktu(time_of_day: str) -> str:
    t = (time_of_day or "").lower()
    if any(k in t for k in ("malam", "night", "gelap")):
        return "malam"
    if any(k in t for k in ("pagi", "subuh", "morning")):
        return "pagi"
    if any(k in t for k in ("siang", "tengah hari", "noon")):
        return "siang"
    return "sore"


def _pick_cozy_latar(location: str) -> str:
    loc = (location or "").lower()
    if any(k in loc for k in ("studio", "ruang", "kamar", "kantor", "kelas")):
        return "studio"
    return "gang"


def _pick_cozy_ekspresi(scene: Scene) -> str:
    text = f"{scene.mood} {(scene.dialogue[0].emotion if scene.dialogue else '')}".lower()
    if any(k in text for k in ("kaget", "terkejut", "panik", "shock", "takut")):
        return "kaget"
    if any(k in text for k in ("bingung", "heran", "tanya", "curiga")):
        return "bingung"
    if any(k in text for k in ("marah", "tegas", "kesal", "geram")):
        return "marah"
    if any(k in text for k in ("senang", "ceria", "semangat", "ramah", "bahagia", "inspiratif")):
        return "senang"
    return "netral"


def _pick_cozy_gerak(scene: Scene) -> str:
    act = (scene.action_description or "").lower()
    if any(k in act for k in ("lompat", "loncat", "semangat")):
        return "lompat"
    if any(k in act for k in ("mundur", "kaget", "menghindar")):
        return "mundur"
    if any(k in act for k in ("lambai", "panggil", "hormat", "tunjuk", "angkat")):
        return "lambai"
    if any(k in act for k in ("geleng", "tolak", "jangan")):
        return "geleng"
    if any(k in act for k in ("aduk", "pegang", "catat")):
        return "aduk"
    if any(k in act for k in ("goyang", "joget", "gembira")):
        return "goyang"
    return "condong"


def _customize_cozy_character(template: dict, actor: ActorProfile, idx: int) -> dict:
    """Menyesuaikan warna pakaian & siluet karakter prosedural agar tidak semua mirip Pak Darmo."""
    char = copy.deepcopy(template)
    char["nama"] = actor.name
    char["tentang"] = actor.role_archetype
    char["suara"] = f"{actor.voice_id} - {actor.voice_style}"

    desc = f"{actor.name} {actor.role_archetype} {actor.default_outfit} {actor.visual_anchor}".lower()
    warna = char.setdefault("warna", {})
    palette = ["#2B6CB0", "#4A6741", "#9B2C2C", "#6B46C1", "#B7791F", "#2C7A7B"]
    accents = ["#F6AD55", "#E2E8F0", "#FBD38D", "#90CDF4", "#FEB2B2", "#C6F6D5"]
    skins = ["#d9a074", "#c98a5b", "#e3b48c", "#a96e46", "#cfa07e"]
    hairs = ["#1f1a18", "#3d2b1f", "#24242c", "#523a28", "#2d1f18"]

    # Maskot (Labu) cukup ubah warna cairan/kelopak
    if "cairan" in warna:
        warna["cairan"] = palette[idx % len(palette)]
        warna["kelopak"] = accents[idx % len(accents)]
        return char

    # Tentukan warna kemeja dari deskripsi aktor
    if any(k in desc for k in ("peh", "hutan", "rimbawan", "polhut", "hijau")):
        shirt, accent, pants = "#4A6741", "#D4A359", "#3D473A"
    elif any(k in desc for k in ("pemburu", "cokelat", "loreng")):
        shirt, accent, pants = "#7A5638", "#C29B61", "#4B3B2B"
    else:
        shirt = palette[idx % len(palette)]
        accent = accents[idx % len(accents)]
        pants = ["#2D3748", "#1E293B", "#3F3F46", "#374151"][idx % 4]

    warna["kemeja"] = shirt
    warna["motif"] = accent
    warna["celana"] = pants

    # Simpan atribut khas Pak Darmo hanya jika nama/peran memang Darmo
    if "darmo" in desc:
        return char

    warna["kulit"] = skins[idx % len(skins)]
    warna["alis"] = hairs[idx % len(hairs)]
    char["skala"] = [0.96, 0.92, 1.02, 0.95][idx % 4]

    new_badan: list[dict] = []
    for part in char.get("badan", []):
        w = part.get("warna")
        if w in ("handuk", "kumis", "kopiah"):
            continue
        p = copy.deepcopy(part)
        if w == "kemeja":
            p["bahan"] = "clay"
            p.pop("motif", None)
        new_badan.append(p)

    hair_color = hairs[idx % len(hairs)]
    style = idx % 3
    if style == 0:
        new_badan.append({
            "di": "kepala", "bentuk": "bola", "warna": hair_color,
            "ukuran": [0.43, 0.24, 0.40], "posisi": [0, 1.72, -0.04],
        })
    elif style == 1:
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
        new_badan.append({
            "di": "kepala", "bentuk": "bola", "warna": accent,
            "ukuran": [0.43, 0.21, 0.41], "posisi": [0, 1.76, -0.02],
        })
        new_badan.append({
            "di": "kepala", "bentuk": "silinder", "warna": accent,
            "ukuran": [0.22, 0.22, 0.04], "posisi": [0, 1.70, 0.34],
            "putar": [12, 0, 0],
        })
    char["badan"] = new_badan
    return char


class CozyProceduralEngine:
    """Adapter resmi untuk menjalankan mesin `animasi-cozy` (Three.js + Chromium) dari dalam AI Drama Maker."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        candidate = config.base_dir / "engines" / "animasi_cozy"
        if not candidate.exists():
            candidate = Path(__file__).resolve().parent.parent / "engines" / "animasi_cozy"
        self.engine_dir = candidate
        self.cozy_script = self.engine_dir / "skrip" / "cozy.py"
        self.sample_sheet = self.engine_dir / "contoh" / "lembar-karakter.json"
        self.ffmpeg_bin = config.ffmpeg_path or "ffmpeg"

    def is_available(self) -> tuple[bool, str]:
        if not self.cozy_script.exists():
            return False, f"Skrip cozy.py tidak ditemukan di {self.cozy_script}"
        proc = subprocess.run([sys.executable, str(self.cozy_script), "cek"], **_win_kwargs())
        if proc.returncode == 0:
            return True, proc.stdout.strip()
        return False, (proc.stderr or proc.stdout).strip()

    def prepare_cozy_project(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        project_dir: Path,
    ) -> Path:
        """Menyusun folder proyek `animasi-cozy` (`lembar-karakter.json`, `naskah.json`, `suara/*.wav`)."""
        cozy_dir = project_dir / "_cozy_proj"
        suara_dir = cozy_dir / "suara"
        suara_dir.mkdir(parents=True, exist_ok=True)

        base_sheet = json.loads(self.sample_sheet.read_text(encoding="utf-8"))
        human_tpl = base_sheet.get("pak-darmo") or next(iter(base_sheet.values()))
        mascot_tpl = base_sheet.get("labu") or human_tpl

        # Kumpulkan aktor unik yang tampil
        actor_ids: list[str] = []
        for aid in script.selected_actor_ids:
            if aid not in actor_ids:
                actor_ids.append(aid)
        for sc in script.scenes:
            for aid in sc.cast_actor_ids:
                if aid not in actor_ids:
                    actor_ids.append(aid)
        if not actor_ids:
            actor_ids = list(actor_map.keys())[:2]

        lembar: dict[str, dict] = {}
        id_to_cozy: dict[str, str] = {}
        for idx, aid in enumerate(actor_ids):
            cozy_id = slugify_id(aid, fallback=f"aktor_{idx + 1}").replace("_", "-")
            id_to_cozy[aid] = cozy_id
            custom_json = self.config.talent_bank_dir / slugify_id(aid, fallback="actor") / "cozy_char.json"
            if custom_json.exists():
                lembar[cozy_id] = json.loads(custom_json.read_text(encoding="utf-8"))
            elif aid in actor_map:
                actor = actor_map[aid]
                tpl = mascot_tpl if any(k in actor.role_archetype.lower() for k in ("maskot", "hewan", "kucing", "chibi")) else human_tpl
                lembar[cozy_id] = _customize_cozy_character(tpl, actor, idx)
            else:
                lembar[cozy_id] = copy.deepcopy(human_tpl)

        # Susun posisi panggung
        cozy_ids = list(lembar.keys())
        panggung: dict[str, dict] = {}
        if len(cozy_ids) == 1:
            panggung[cozy_ids[0]] = {"x": 0.0}
        elif len(cozy_ids) >= 2:
            panggung[cozy_ids[0]] = {"x": -0.78}
            panggung[cozy_ids[1]] = {"x": 0.78}
            for extra_idx, cid in enumerate(cozy_ids[2:], start=2):
                panggung[cid] = {"x": -1.4 if extra_idx % 2 == 0 else 1.4}

        adegan_list: list[dict] = []
        for idx, sc in enumerate(script.scenes):
            speaker_raw = sc.primary_speaker_id() or (actor_ids[0] if actor_ids else "")
            speaker_cozy = id_to_cozy.get(speaker_raw, cozy_ids[0] if cozy_ids else "pak-darmo")

            # Salin file suara ke suara/
            suara_name = ""
            if sc.audio_path and Path(sc.audio_path).exists():
                src_audio = Path(sc.audio_path)
                suara_name = f"{sc.scene_number:02d}-{speaker_cozy}{src_audio.suffix.lower()}"
                shutil.copy2(src_audio, suara_dir / suara_name)

            ekspresi: dict[str, str] = {}
            gerak: dict[str, str] = {}
            sp_expr = _pick_cozy_ekspresi(sc)
            sp_gerak = _pick_cozy_gerak(sc)
            for cid in cozy_ids[:2]:
                ekspresi[cid] = sp_expr if cid == speaker_cozy else "netral"
                if cid == speaker_cozy:
                    gerak[cid] = sp_gerak

            cam_choices = ["lebar", f"dekat:{speaker_cozy}", "berdua"]
            cam = cam_choices[idx % len(cam_choices)]

            item: dict = {
                "bicara": speaker_cozy,
                "dialog": sc.spoken_text() or sc.action_description[:90],
                "durasi": float(sc.duration_seconds),
                "ekspresi": ekspresi,
                "gerak": gerak,
                "kamera": cam,
                "gerak_kamera": "geser" if idx % 2 == 1 else "zoom",
            }
            if suara_name:
                item["suara"] = suara_name
            adegan_list.append(item)

        first_scene = script.scenes[0]
        naskah = {
            "judul": script.episode_title,
            "ukuran": script.aspect_ratio,
            "latar": _pick_cozy_latar(first_scene.location),
            "waktu": _pick_cozy_waktu(first_scene.time_of_day),
            "panggung": panggung,
            "adegan": adegan_list,
        }

        (cozy_dir / "lembar-karakter.json").write_text(json.dumps(lembar, indent=2, ensure_ascii=False), encoding="utf-8")
        (cozy_dir / "naskah.json").write_text(json.dumps(naskah, indent=2, ensure_ascii=False), encoding="utf-8")
        return cozy_dir

    def render_episode_clips(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        project_dir: Path,
        hemat: bool = True,
        log_cb: Optional[LogCallback] = None,
    ) -> list[Path]:
        """Merender seluruh adegan via `cozy.py render` lalu mengekstrak klip per-scene ke `clips/scene_XX.mp4`."""
        def log(msg: str) -> None:
            if log_cb:
                log_cb(msg)

        cozy_dir = self.prepare_cozy_project(script=script, actor_map=actor_map, project_dir=project_dir)
        cmd = [
            sys.executable,
            str(self.cozy_script),
            "render",
            str(cozy_dir),
            "--ukuran",
            script.aspect_ratio,
        ]
        if hemat:
            cmd.append("--hemat")

        log(f"[Cozy Engine] Menjalankan render prosedural Three.js ({script.aspect_ratio}, hemat={hemat})...")
        proc = subprocess.run(cmd, timeout=900, **_win_kwargs())
        if proc.returncode != 0:
            raise RuntimeError(f"Animasi Cozy gagal:\n{proc.stderr or proc.stdout}")

        # Import siapkan dari cozy.py untuk membaca _sidik tiap adegan agar segmen video digabung presisi per scene
        if str(self.cozy_script.parent) not in sys.path:
            sys.path.insert(0, str(self.cozy_script.parent))
        import cozy as cozy_mod  # type: ignore

        fake_args = SimpleNamespace(ukuran=script.aspect_ratio, hemat=hemat)
        _naskah, _lembar, adegan, _w, _h, _fps = cozy_mod.siapkan(cozy_dir, fake_args)

        clips_dir = project_dir / "clips"
        frames_dir = project_dir / "frames"
        clips_dir.mkdir(parents=True, exist_ok=True)
        frames_dir.mkdir(parents=True, exist_ok=True)

        out_clips: list[Path] = []
        for idx, (sc, ad) in enumerate(zip(script.scenes, adegan)):
            sidik = ad["_sidik"]
            seg_dir = cozy_dir / ".kerja" / sidik
            segs = sorted(seg_dir.glob("*.mp4"))
            if not segs:
                raise RuntimeError(f"Segmen Cozy untuk Scene {sc.scene_number:02d} tidak ditemukan di {seg_dir}")

            clip_out = clips_dir / f"scene_{sc.scene_number:02d}.mp4"
            concat_txt = cozy_dir / f"concat_{idx:02d}.txt"
            concat_txt.write_text("".join(f"file '{s.resolve().as_posix()}'\n" for s in segs), encoding="utf-8")

            subprocess.run(
                [
                    self.ffmpeg_bin,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_txt),
                    "-c:v",
                    "copy",
                    "-an",
                    str(clip_out),
                ],
                check=True,
                **_win_kwargs(),
            )
            sc.clip_path = str(clip_out)

            # Ekstrak frame tengah sebagai preview card & thumbnail
            frame_out = frames_dir / f"scene_{sc.scene_number:02d}.png"
            subprocess.run(
                [
                    self.ffmpeg_bin,
                    "-y",
                    "-ss",
                    "0.5",
                    "-i",
                    str(clip_out),
                    "-frames:v",
                    "1",
                    str(frame_out),
                ],
                check=True,
                **_win_kwargs(),
            )
            sc.frame_path = str(frame_out)
            out_clips.append(clip_out)

        log(f"[Cozy Engine] Selesai mengekstrak {len(out_clips)} klip prosedural siap rakit.")
        return out_clips
