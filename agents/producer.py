"""Agent 3 (Producer): Pemanggil API Image (ref aktor), Video (I2V), & TTS (plus MOCK_MODE sintetis lengkap)."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import math
import struct
import textwrap
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Optional

import requests
from PIL import Image, ImageDraw, ImageOps

from core.config import AppConfig, run_with_retry
from core.cozy_bridge import CozyProceduralEngine
from core.puppet_animator import PuppetAnimator, extract_character_cutout
from core.schemas import ActorProfile, EpisodeScript, Scene
from core.storage import StudioStorage, load_ui_font
from core.video_editor import VideoEditor

ProgressCallback = Callable[[float, str], None]

# Preset voices resmi Gemini TTS (jika voice_id bukan salah satunya dan ELEVENLABS_API_KEY aktif, pakai ElevenLabs)
GEMINI_PRESET_VOICES = {
    "fola",
    "puck",
    "kore",
    "charon",
    "fenrir",
    "aoede",
    "zephyr",
    "orus",
    "leda",
    "callirrhoe",
}


class ProducerAgent:
    """Agent 3: Menghasilkan First-Frame PNG, Klip Video I2V MP4, & Audio TTS (paralel, auto-retry, resume)."""

    def __init__(self, config: AppConfig, storage: StudioStorage, video_editor: VideoEditor) -> None:
        self.config = config
        self.storage = storage
        self.video_editor = video_editor
        self.puppet_animator = PuppetAnimator(config)
        self.cozy_engine = CozyProceduralEngine(config)
        self._bg_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Orchestration Helpers (Parallel-Safe + Resume + Auto-Retry)
    # ------------------------------------------------------------------

    def generate_all_frames(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
        skip_existing: bool = True,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> EpisodeScript:
        paths = self.storage.create_project_workspace(script.project_slug)
        total = len(script.scenes)
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        workers = max(1, min(self.config.producer_max_workers, total))
        lock = threading.Lock()
        completed = 0

        if progress_cb:
            progress_cb(0.05, f"[Producer] Membuat {total} First-Frame paralel ({workers} worker, resume={skip_existing})...")

        def _work(scene: Scene) -> tuple[Scene, Path, bool]:
            expected = paths["root"] / "frames" / f"scene_{scene.scene_number:02d}.png"
            if skip_existing and expected.exists() and expected.stat().st_size > 1024:
                return scene, expected, True
            frame_file = run_with_retry(
                lambda: self.generate_first_frame(scene, script, paths["root"], actor_map, mock_mode=use_mock)
            )
            return scene, frame_file, False

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_work, sc): sc for sc in script.scenes}
            for fut in as_completed(futures):
                scene, frame_file, skipped = fut.result()
                scene.frame_path = str(frame_file)
                if not skipped:
                    scene.qc_score = None
                    scene.qc_notes = None
                with lock:
                    completed += 1
                    status_txt = "dilewati (sudah ada)" if skipped else "selesai"
                    if progress_cb:
                        progress_cb(
                            completed / max(1, total),
                            f"[Producer] First-Frame Scene {scene.scene_number:02d} {status_txt} ({completed}/{total}).",
                        )

        self.storage.save_episode_script(script)
        if progress_cb:
            progress_cb(1.0, f"[Producer] Semua {total} First-Frame siap.")
        return script

    def generate_all_clips_and_audio(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
        skip_existing: bool = True,
        motion_mode: Optional[str] = None,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> EpisodeScript:
        paths = self.storage.create_project_workspace(script.project_slug)
        total = len(script.scenes)
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        effective_motion = motion_mode or getattr(script, "motion_mode", "ai_video")
        if effective_motion not in ("ai_video", "local_25d_motion", "puppet_2d", "cozy_procedural"):
            effective_motion = "ai_video"
        script.motion_mode = effective_motion  # type: ignore[assignment]
        workers = max(1, min(self.config.producer_max_workers, total))
        lock = threading.Lock()
        completed = 0

        if progress_cb:
            mode_label = {
                "cozy_procedural": "0-Token Animasi Cozy (Three.js Prosedural)",
                "puppet_2d": "0-Token Puppet (Mulut/Tangan + BG Reuse)",
                "local_25d_motion": "0-Token 2.5D Parallax",
                "ai_video": "I2V Omni",
            }.get(effective_motion, "I2V Omni")
            progress_cb(
                0.05,
                f"[Producer] Membuat klip ({mode_label}) & audio untuk {total} scene paralel ({workers} worker, resume={skip_existing})...",
            )

        if effective_motion == "cozy_procedural":
            # 1. Buat TTS audio untuk seluruh scene terlebih dahulu
            for idx, sc in enumerate(script.scenes, start=1):
                existing_audio = next(
                    (
                        paths["root"] / "audio" / f"scene_{sc.scene_number:02d}{ext}"
                        for ext in (".wav", ".mp3")
                        if (paths["root"] / "audio" / f"scene_{sc.scene_number:02d}{ext}").exists()
                    ),
                    None,
                )
                if skip_existing and existing_audio and existing_audio.stat().st_size > 1024:
                    audio_file = existing_audio
                else:
                    audio_file = run_with_retry(
                        lambda s=sc: self.generate_tts_audio(s, script, paths["root"], actor_map, mock_mode=use_mock)
                    )
                sc.audio_path = str(audio_file)
                if progress_cb:
                    progress_cb(0.05 + 0.35 * (idx / max(1, total)), f"[Producer] Audio TTS Scene {sc.scene_number:02d} siap.")

            if use_mock:
                # Siapkan proyek Cozy (verifikasi lembar-karakter.json + naskah.json) & gunakan klip mock cepat
                self.cozy_engine.prepare_cozy_project(script=script, actor_map=actor_map, project_dir=paths["root"])
                for sc in script.scenes:
                    frame_file = self.generate_first_frame(sc, script, paths["root"], actor_map, mock_mode=True)
                    sc.frame_path = str(frame_file)
                    clip_out = paths["root"] / "clips" / f"scene_{sc.scene_number:02d}.mp4"
                    sc.clip_path = str(
                        self.video_editor.create_ken_burns_clip(
                            image_path=frame_file,
                            output_clip_path=clip_out,
                            duration_seconds=sc.duration_seconds,
                            aspect_ratio=script.aspect_ratio,
                        )
                    )
            else:
                self.cozy_engine.render_episode_clips(
                    script=script,
                    actor_map=actor_map,
                    project_dir=paths["root"],
                    hemat=True,
                    log_cb=(lambda msg: progress_cb(0.75, msg)) if progress_cb else None,
                )

            script.status = "assets_ready"
            self.storage.save_episode_script(script)
            self.storage.upsert_project_record(script, mock_mode=use_mock)
            if progress_cb:
                progress_cb(1.0, f"[Producer] Semua klip Animasi Cozy & audio ({total} scene) siap!")
            return script

        def _work(scene: Scene) -> tuple[Scene, Optional[Path], Path, Optional[Path], bool]:
            # 1. Audio TTS (jika puppet_2d, audio wajib dibuat DULU sebelum lip-sync!)
            audio_file: Optional[Path] = None
            if (not use_mock) and effective_motion == "ai_video" and scene.audio_mode == "native_video_audio":
                audio_file = None
            else:
                existing_audio = next(
                    (
                        paths["root"] / "audio" / f"scene_{scene.scene_number:02d}{ext}"
                        for ext in (".wav", ".mp3")
                        if (paths["root"] / "audio" / f"scene_{scene.scene_number:02d}{ext}").exists()
                    ),
                    None,
                )
                if skip_existing and existing_audio and existing_audio.stat().st_size > 1024:
                    audio_file = existing_audio
                else:
                    audio_file = run_with_retry(
                        lambda: self.generate_tts_audio(scene, script, paths["root"], actor_map, mock_mode=use_mock)
                    )

            expected_clip = paths["root"] / "clips" / f"scene_{scene.scene_number:02d}.mp4"
            clip_skipped = False

            if effective_motion == "puppet_2d":
                frame_file: Optional[Path] = Path(scene.frame_path) if scene.frame_path and Path(scene.frame_path).exists() else None
                bg_path = self.ensure_reusable_background(scene=scene, script=script, mock_mode=use_mock)
                scene.background_path = str(bg_path)
                if skip_existing and expected_clip.exists() and expected_clip.stat().st_size > 4096:
                    clip_file = expected_clip
                    clip_skipped = True
                else:
                    cast_ids = scene.cast_actor_ids or list(actor_map.keys())[:1]
                    actor_sprites: list[tuple[str, Path]] = []
                    for aid in cast_ids:
                        sp = self.ensure_actor_sprite(aid, actor_map, use_mock)
                        if sp is not None:
                            actor_sprites.append((aid, sp))
                    clip_file = self.puppet_animator.render_puppet_scene_clip(
                        background_path=bg_path,
                        actor_sprites=actor_sprites,
                        primary_speaker_id=scene.primary_speaker_id(),
                        audio_path=audio_file,
                        output_clip_path=expected_clip,
                        duration_seconds=scene.duration_seconds,
                        aspect_ratio=script.aspect_ratio,
                        scene_number=scene.scene_number,
                    )
                return scene, frame_file, clip_file, audio_file, clip_skipped

            expected_frame = paths["root"] / "frames" / f"scene_{scene.scene_number:02d}.png"
            if expected_frame.exists() and expected_frame.stat().st_size > 1024:
                frame_file = expected_frame
            else:
                frame_file = run_with_retry(
                    lambda: self.generate_first_frame(scene, script, paths["root"], actor_map, mock_mode=use_mock)
                )
            scene.frame_path = str(frame_file)

            if skip_existing and expected_clip.exists() and expected_clip.stat().st_size > 4096:
                clip_file = expected_clip
                clip_skipped = True
            else:
                clip_file = run_with_retry(
                    lambda: self.generate_video_clip(
                        scene,
                        script,
                        paths["root"],
                        actor_map,
                        mock_mode=use_mock,
                        motion_mode=effective_motion,
                    )
                )

            return scene, frame_file, clip_file, audio_file, clip_skipped

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_work, sc): sc for sc in script.scenes}
            for fut in as_completed(futures):
                scene, frame_file, clip_file, audio_file, skipped = fut.result()
                if frame_file is not None:
                    scene.frame_path = str(frame_file)
                scene.clip_path = str(clip_file)
                scene.audio_path = str(audio_file) if audio_file else None
                with lock:
                    completed += 1
                    if skipped:
                        tag = "resume/sudah ada"
                    elif effective_motion == "puppet_2d":
                        tag = "0-Token Puppet + BG Reuse"
                    elif effective_motion == "local_25d_motion":
                        tag = "0-Token 2.5D"
                    elif audio_file is None:
                        tag = "native lip-sync"
                    else:
                        tag = "selesai"
                    if progress_cb:
                        progress_cb(
                            completed / max(1, total),
                            f"[Producer] Klip & Audio Scene {scene.scene_number:02d} ({tag}) ({completed}/{total}).",
                        )

        script.status = "assets_ready"
        self.storage.save_episode_script(script)
        self.storage.upsert_project_record(script, mock_mode=use_mock)
        if progress_cb:
            progress_cb(1.0, f"[Producer] Semua klip video & audio ({total} scene) siap di-approve!")
        return script

    # ------------------------------------------------------------------
    # 0-Token Puppet Helpers: Reusable Background Bank & Actor Cutouts
    # ------------------------------------------------------------------

    def ensure_reusable_background(
        self,
        scene: Scene,
        script: EpisodeScript,
        mock_mode: bool,
    ) -> Path:
        """Mengambil background dari Bank Background jika sudah ada (0 token), atau membuat 1x tanpa karakter untuk di-reuse."""
        bg_path = self.storage.get_background_path(scene.location, script.visual_style_preset, script.aspect_ratio)
        with self._bg_lock:
            if bg_path.exists() and bg_path.stat().st_size > 4096:
                return bg_path

            width, height = (1280, 720) if script.aspect_ratio == "16:9" else (720, 1280)
            if mock_mode:
                img = Image.new("RGB", (width, height), color=(24, 52, 46))
                draw = ImageDraw.Draw(img)
                for y in range(height):
                    t = y / max(1, height - 1)
                    r = int(20 * (1 - t) + 46 * t)
                    g = int(48 * (1 - t) + 84 * t)
                    b = int(68 * (1 - t) + 52 * t)
                    draw.line([(0, y), (width, y)], fill=(r, g, b))
                # Lapisan siluet kedalaman 2D
                draw.rectangle([0, int(height * 0.75), width, height], fill=(28, 56, 36))
                draw.text((32, 32), f"BG REUSE: {scene.location[:40]}", fill="#D1FAE5", font=load_ui_font(20, bold=True))
                img.save(bg_path, format="PNG")
                return bg_path

            if not self.config.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY belum diisi di .env.")

            from google import genai

            client = genai.Client(api_key=self.config.gemini_api_key, http_options={"api_version": "v1beta"})
            bg_prompt = (
                f"Background environment only for {scene.location}, {scene.time_of_day}, mood: {scene.mood}. "
                f"Style: {script.visual_style}. "
                f"Rich layered 2D depth (foreground foliage/framing, midground architecture/trees, atmospheric distant background). "
                f"IMPORTANT: Empty scene with NO people, NO characters, NO animals, NO text, NO watermark."
            )
            interaction = run_with_retry(
                lambda: client.interactions.create(
                    model=self.config.gemini_image_model,
                    input=bg_prompt,
                    response_format={
                        "type": "image",
                        "aspect_ratio": script.aspect_ratio,
                        "image_size": "1K",
                    },
                )
            )
            if not interaction.output_image or not interaction.output_image.data:
                raise RuntimeError(f"Model gambar gagal membuat background reusable untuk {scene.location}")
            bg_path.write_bytes(base64.b64decode(interaction.output_image.data))
            return bg_path

    def ensure_actor_sprite(
        self,
        actor_id: str,
        actor_map: dict[str, ActorProfile],
        mock_mode: bool,
    ) -> Optional[Path]:
        """Menyiapkan sprite RGBA transparan dari Talent Bank (cache permanen di talent_bank/{actor_id}/sprite.png)."""
        sprite_path = self.storage.get_actor_sprite_path(actor_id)
        if sprite_path.exists() and sprite_path.stat().st_size > 2048:
            return sprite_path

        src = self.storage.get_actor_full_body_path(actor_id) or self.storage.get_actor_front_path(actor_id)
        if not src.exists():
            if actor_id in actor_map:
                actor = actor_map[actor_id]
                src = self.storage.generate_mock_actor_portrait(actor.name, actor.role_archetype)
            else:
                return None
        return extract_character_cutout(src, sprite_path)

    # ------------------------------------------------------------------
    # 1. First-Frame Image Generation (with Actor Reference Images)
    # ------------------------------------------------------------------

    def generate_first_frame(
        self,
        scene: Scene,
        script: EpisodeScript,
        project_dir: Path,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
    ) -> Path:
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        out_path = project_dir / "frames" / f"scene_{scene.scene_number:02d}.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if use_mock:
            return self._mock_generate_frame(scene, script, actor_map, out_path)
        return self._live_generate_frame(scene, script, out_path)

    def _mock_generate_frame(
        self,
        scene: Scene,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        out_path: Path,
    ) -> Path:
        """Merender frame storyboard sinematik realistis dengan foto asli aktor dari Talent Bank."""
        width, height = (1280, 720) if script.aspect_ratio == "16:9" else (720, 1280)
        palettes = [
            ((15, 23, 42), (30, 58, 138), (99, 102, 241)),
            ((17, 24, 39), (15, 76, 92), (14, 165, 233)),
            ((24, 18, 36), (88, 28, 135), (217, 119, 6)),
            ((12, 24, 28), (19, 78, 74), (16, 185, 129)),
        ]
        c_top, c_bot, c_acc = palettes[(scene.scene_number - 1) % len(palettes)]

        img = Image.new("RGB", (width, height), color=c_top)
        draw = ImageDraw.Draw(img)

        # Gradien latar belakang sinematik
        for y in range(height):
            t = y / max(1, height - 1)
            r = int(c_top[0] * (1 - t) + c_bot[0] * t)
            g = int(c_top[1] * (1 - t) + c_bot[1] * t)
            b = int(c_top[2] * (1 - t) + c_bot[2] * t)
            draw.line([(0, y), (width, y)], fill=(r, g, b))

        # Letterbox cinema bars
        bar_h = 56 if script.aspect_ratio == "16:9" else 72
        draw.rectangle([0, 0, width, bar_h], fill=(8, 11, 18))
        draw.rectangle([0, height - bar_h - 90, width, height], fill=(8, 11, 18))
        draw.line([(0, bar_h), (width, bar_h)], fill=c_acc, width=2)
        draw.line([(0, height - bar_h - 90), (width, height - bar_h - 90)], fill=c_acc, width=2)

        font_badge = load_ui_font(18, bold=True)
        font_title = load_ui_font(28, bold=True)
        font_body = load_ui_font(18, bold=False)
        font_small = load_ui_font(15, bold=False)

        # Top HUD info
        draw.text(
            (28, 16),
            f"{script.series_title.upper()}  •  EP {script.episode_number:02d}  •  SCENE {scene.scene_number:02d}: {scene.title}",
            fill="#F9FAFB",
            font=font_badge,
        )
        draw.text(
            (width - 210, 16),
            f"MOCK STUDIO • {scene.duration_seconds}s",
            fill="#A5B4FC",
            font=font_small,
        )

        # Komposit foto aktor permanen dari Talent Bank di tengah frame
        cast_actors = [actor_map[aid] for aid in scene.cast_actor_ids if aid in actor_map]
        card_size = 240 if script.aspect_ratio == "16:9" else 210
        if cast_actors:
            spacing = 36
            total_w = len(cast_actors) * card_size + (len(cast_actors) - 1) * spacing
            start_x = max(24, (width - total_w) // 2)
            start_y = bar_h + (80 if script.aspect_ratio == "16:9" else 160)

            for idx, actor in enumerate(cast_actors[:3]):
                x = start_x + idx * (card_size + spacing)
                front_path = self.storage.get_actor_front_path(actor.actor_id)
                draw.rounded_rectangle(
                    [x - 6, start_y - 6, x + card_size + 6, start_y + card_size + 52],
                    radius=16,
                    fill=(15, 23, 42),
                    outline=c_acc,
                    width=3,
                )
                if front_path.exists():
                    with Image.open(front_path) as portrait:
                        fitted = ImageOps.fit(portrait.convert("RGB"), (card_size, card_size), Image.Resampling.LANCZOS)
                        img.paste(fitted, (x, start_y))
                draw.text((x + 10, start_y + card_size + 8), actor.name[:22], fill="#FFFFFF", font=font_badge)
                draw.text((x + 10, start_y + card_size + 30), f"Voice: {actor.voice_id}", fill="#93C5FD", font=font_small)

        # Info Lokasi, Kamera & Aksi
        info_y = height - bar_h - 76
        draw.text(
            (32, info_y),
            f"Lokasi: {scene.location} ({scene.time_of_day})  |  Kamera: {scene.camera_direction[:68]}",
            fill="#E5E7EB",
            font=font_small,
        )
        action_wrapped = textwrap.shorten(scene.action_description, width=115, placeholder="...")
        draw.text((32, info_y + 28), action_wrapped, fill="#9CA3AF", font=font_body)

        subtitle = scene.subtitle_text().replace("\n", " ")
        if subtitle:
            sub_wrapped = textwrap.shorten(subtitle, width=105, placeholder="...")
            draw.text((32, info_y + 66), f"\"{sub_wrapped}\"", fill="#FDE68A", font=font_title if len(sub_wrapped) < 48 else font_body)

        img.save(out_path, format="PNG")
        return out_path

    def _live_generate_frame(self, scene: Scene, script: EpisodeScript, out_path: Path) -> Path:
        """Memanggil Gemini Image Generation (Nano Banana) dengan foto referensi wajah aktor."""
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY belum diisi di .env.")

        from google import genai

        client = genai.Client(
            api_key=self.config.gemini_api_key,
            http_options={"api_version": "v1beta", "timeout": 300_000},
        )

        input_parts: list[dict] = []
        for ref_str in scene.reference_images[:6]:
            ref_path = Path(ref_str)
            if ref_path.exists():
                b64 = base64.b64encode(ref_path.read_bytes()).decode("utf-8")
                mime = "image/jpeg" if ref_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
                input_parts.append(
                    {
                        "type": "image",
                        "mime_type": mime,
                        "data": b64,
                    }
                )

        prompt_text = scene.image_prompt or scene.action_description
        input_parts.append({"type": "text", "text": prompt_text})

        interaction = client.interactions.create(
            model=self.config.gemini_image_model,
            input=input_parts,
            response_modalities=["image"],
            response_format={
                "type": "image",
                "aspect_ratio": script.aspect_ratio,
                "image_size": "1K",
            },
        )
        if not interaction.output_image or not interaction.output_image.data:
            raise RuntimeError(f"Model gambar {self.config.gemini_image_model} tidak mengembalikan gambar.")

        out_path.write_bytes(base64.b64decode(interaction.output_image.data))
        return out_path

    # ------------------------------------------------------------------
    # 2. Video Clip Generation (Image-to-Video)
    # ------------------------------------------------------------------

    def generate_video_clip(
        self,
        scene: Scene,
        script: EpisodeScript,
        project_dir: Path,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
        motion_mode: Optional[str] = None,
    ) -> Path:
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        effective_motion = motion_mode or getattr(script, "motion_mode", "ai_video")
        frame_path = Path(scene.frame_path) if scene.frame_path else (project_dir / "frames" / f"scene_{scene.scene_number:02d}.png")
        if not frame_path.exists():
            frame_path = self.generate_first_frame(scene, script, project_dir, actor_map, mock_mode=use_mock)
            scene.frame_path = str(frame_path)

        out_path = project_dir / "clips" / f"scene_{scene.scene_number:02d}.mp4"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if effective_motion == "local_25d_motion":
            return self.video_editor.create_25d_parallax_clip(
                image_path=frame_path,
                output_clip_path=out_path,
                duration_seconds=scene.duration_seconds,
                aspect_ratio=script.aspect_ratio,
                scene_number=scene.scene_number,
                camera_hint=scene.camera_direction,
            )

        if use_mock:
            return self.video_editor.create_ken_burns_clip(
                image_path=frame_path,
                output_clip_path=out_path,
                duration_seconds=scene.duration_seconds,
                aspect_ratio=script.aspect_ratio,
            )
        return self._live_generate_video_clip(scene, script, frame_path, out_path)

    def _live_generate_video_clip(
        self,
        scene: Scene,
        script: EpisodeScript,
        frame_path: Path,
        out_path: Path,
    ) -> Path:
        """Memanggil Gemini Omni 1.2 Flash (Image-to-Video) memakai first-frame PNG via Files + Interactions API."""
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY belum diisi di .env.")

        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=self.config.gemini_api_key,
            http_options=types.HttpOptions(timeout=600_000),
        )
        uploaded_names: list[str] = []

        def upload_and_wait(local_path: Path) -> tuple[str, str]:
            uploaded = client.files.upload(file=str(local_path))
            name = uploaded.name
            uploaded_names.append(name)
            for _ in range(60):
                meta = client.files.get(name=name)
                state = getattr(meta, "state", None)
                state_str = getattr(state, "name", str(state or "")).upper()
                if state_str in ("ACTIVE", ""):
                    return meta.uri, (meta.mime_type or "image/png")
                if state_str == "FAILED":
                    raise RuntimeError(f"Upload file gagal untuk {local_path.name}")
                time.sleep(2)
            raise TimeoutError(f"Timeout menunggu file {local_path.name} berstatus ACTIVE.")

        try:
            input_parts: list[dict] = []
            frame_uri, frame_mime = upload_and_wait(frame_path)
            input_parts.append({"type": "image", "uri": frame_uri, "mime_type": frame_mime})

            # Sertakan hingga 3 referensi wajah aktor untuk menjaga konsistensi gerak
            for ref_str in scene.reference_images[:3]:
                ref_path = Path(ref_str)
                if ref_path.exists():
                    ref_uri, ref_mime = upload_and_wait(ref_path)
                    input_parts.append({"type": "image", "uri": ref_uri, "mime_type": ref_mime})

            prompt_text = (scene.video_prompt or scene.action_description).strip()
            if "starting frame" not in prompt_text.lower() and "first frame" not in prompt_text.lower():
                prompt_text = f"Use the first image as the starting frame. {prompt_text}"
            input_parts.append({"type": "text", "text": prompt_text})

            clamped_dur = max(3, min(15, int(scene.duration_seconds)))
            interaction = client.interactions.create(
                model=self.config.gemini_video_model,
                input=input_parts,
                response_format={
                    "type": "video",
                    "delivery": "uri",
                    "aspect_ratio": script.aspect_ratio,
                    "duration": f"{clamped_dur}s",
                    "resolution": "720p",
                },
            )
            output_video = interaction.output_video
            if not output_video or not output_video.uri:
                raise RuntimeError(f"Model video {self.config.gemini_video_model} tidak mengembalikan output video.")

            video_bytes = client.files.download(file=output_video.uri)
            out_path.write_bytes(video_bytes)
            return out_path
        finally:
            # Bersihkan file sementara di Gemini Files API agar kuota storage tetap lega
            for fname in uploaded_names:
                try:
                    client.files.delete(name=fname)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # 3. TTS Audio Generation (per Scene, Actor Voice ID)
    # ------------------------------------------------------------------

    def generate_tts_audio(
        self,
        scene: Scene,
        script: EpisodeScript,
        project_dir: Path,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
    ) -> Path:
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        out_path = project_dir / "audio" / f"scene_{scene.scene_number:02d}.wav"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        speaker_id = scene.primary_speaker_id()
        actor = actor_map.get(speaker_id) if speaker_id else None
        text = (scene.tts_script or scene.spoken_text()).strip()

        if use_mock or not text:
            return self._mock_generate_tts_wav(
                text=text,
                actor=actor,
                duration_hint=float(scene.duration_seconds),
                out_path=out_path,
            )

        # Jika ElevenLabs API Key tersedia dan voice_id bukan preset Gemini -> pakai ElevenLabs
        if (
            actor
            and self.config.elevenlabs_api_key
            and actor.voice_id.strip().lower() not in GEMINI_PRESET_VOICES
            and len(actor.voice_id.strip()) >= 12
        ):
            mp3_path = out_path.with_suffix(".mp3")
            return self._live_elevenlabs_tts(text=text, voice_id=actor.voice_id.strip(), out_path=mp3_path)

        return self._live_gemini_tts(scene=scene, text=text, actor=actor, actor_map=actor_map, out_path=out_path)

    def _mock_generate_tts_wav(
        self,
        text: str,
        actor: Optional[ActorProfile],
        duration_hint: float,
        out_path: Path,
    ) -> Path:
        """Menghasilkan audio WAV sintetis bernada halus sesuai karakteristik Voice ID aktor (zero external deps)."""
        sample_rate = 24000
        word_count = max(3, len(text.split())) if text else 4
        duration_sec = min(max(2.2, word_count * 0.28), max(3.0, duration_hint - 0.2))
        total_samples = int(sample_rate * duration_sec)

        # Tentukan nada dasar unik dari voice_id agar suara tiap aktor terdengar berbeda saat uji mock
        voice_seed = sum(ord(ch) for ch in (actor.voice_id if actor else "Fola"))
        base_freq = 155.0 + (voice_seed % 9) * 18.0

        frames = bytearray()
        for i in range(total_samples):
            t = i / sample_rate
            # Envelope suku kata lembut + fade in/out
            syllable_env = 0.55 + 0.45 * math.sin(2.0 * math.pi * 3.8 * t)
            fade_in = min(1.0, t / 0.12)
            fade_out = min(1.0, max(0.0, (duration_sec - t) / 0.18))
            env = syllable_env * fade_in * fade_out

            # Harmonik hangat agar nyaman didengar di Windows player
            pitch_mod = base_freq * (1.0 + 0.04 * math.sin(2.0 * math.pi * 1.4 * t))
            sample = (
                0.55 * math.sin(2.0 * math.pi * pitch_mod * t)
                + 0.25 * math.sin(2.0 * math.pi * pitch_mod * 2.0 * t)
                + 0.12 * math.sin(2.0 * math.pi * pitch_mod * 3.0 * t)
            ) * env * 0.28
            pcm_val = max(-32767, min(32767, int(sample * 32767)))
            frames.extend(struct.pack("<h", pcm_val))

        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(frames))
        return out_path

    def _live_gemini_tts(
        self,
        scene: Scene,
        text: str,
        actor: Optional[ActorProfile],
        actor_map: dict[str, ActorProfile],
        out_path: Path,
    ) -> Path:
        """Memanggil Gemini 3.8 TTS (v1beta) dengan dukungan single-speaker & multi-speaker dialogue."""
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY belum diisi di .env.")

        from google import genai

        client = genai.Client(
            api_key=self.config.gemini_api_key,
            http_options={"api_version": "v1beta", "timeout": 180_000},
        )

        # Cek apakah scene punya dialog multi-speaker (>=2 aktor berbeda)
        valid_lines = [ln for ln in scene.dialogue if ln.text.strip()]
        unique_speaker_ids = list(dict.fromkeys(ln.actor_id for ln in valid_lines))

        if len(unique_speaker_ids) >= 2:
            speakers_cfg: list[dict] = []
            speaker_name_by_id: dict[str, str] = {}
            for aid in unique_speaker_ids:
                a_obj = actor_map.get(aid)
                s_name = a_obj.name if a_obj else aid
                v_name = a_obj.voice_id.strip() if (a_obj and a_obj.voice_id.strip()) else "Fola"
                speaker_name_by_id[aid] = s_name
                speakers_cfg.append({"speaker": s_name, "voice": v_name})

            content_turns = []
            for ln in valid_lines:
                a_obj = actor_map.get(ln.actor_id)
                style = ln.emotion.strip() or (a_obj.voice_style if a_obj else "natural Indonesian delivery")
                content_turns.append(
                    {
                        "type": "text",
                        "text": ln.text.strip(),
                        "annotations": [
                            {
                                "type": "speech_metadata",
                                "speaker": speaker_name_by_id[ln.actor_id],
                                "style": f"Bahasa Indonesia alami, {style}",
                            }
                        ],
                    }
                )
            speech_config: object = {"speakers": speakers_cfg}
        else:
            voice_name = actor.voice_id.strip() if (actor and actor.voice_id.strip()) else "Fola"
            style_hint = actor.voice_style.strip() if (actor and actor.voice_style.strip()) else "Natural Indonesian delivery"
            content_turns = [
                {
                    "type": "text",
                    "text": text,
                    "annotations": [
                        {
                            "type": "speech_metadata",
                            "style": f"Bahasa Indonesia alami, {style_hint}",
                        }
                    ],
                }
            ]
            speech_config = [{"voice": voice_name}]

        interaction = client.interactions.create(
            model=self.config.gemini_tts_model,
            input=[{"type": "user_input", "content": content_turns}],
            response_format={"type": "audio"},
            generation_config={"speech_config": speech_config},
        )
        if not interaction.output_audio or not interaction.output_audio.data:
            raise RuntimeError(f"Model TTS {self.config.gemini_tts_model} tidak mengembalikan audio.")

        out_path.write_bytes(base64.b64decode(interaction.output_audio.data))
        return out_path

    def _live_elevenlabs_tts(self, text: str, voice_id: str, out_path: Path) -> Path:
        """Memanggil ElevenLabs Text-to-Speech REST API menggunakan `requests`."""
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        headers = {
            "xi-api-key": self.config.elevenlabs_api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "text": text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.78},
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=90)
        if resp.status_code != 200:
            raise RuntimeError(f"ElevenLabs TTS gagal ({resp.status_code}): {resp.text[:300]}")
        out_path.write_bytes(resp.content)
        return out_path
