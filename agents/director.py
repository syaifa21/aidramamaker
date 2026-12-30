"""Agent 2 (Director): Injeksi `visual_anchor` & `default_outfit` Talent Bank (Mode 0-Token Hemat Biaya by default)."""

from __future__ import annotations

import json
import re
from typing import Callable, Optional

from core.config import AppConfig, run_with_retry
from core.schemas import VISUAL_STYLE_PRESETS, ActorProfile, DirectorBatchOutput, EpisodeScript, Scene
from core.storage import StudioStorage

LogCallback = Callable[[str], None]


def _extract_json_block(raw_text: str) -> str:
    cleaned = raw_text.strip()
    match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


class DirectorAgent:
    """Agent 2: Menjamin konsistensi identitas aktor, arahan tema, dan mode audio (lip-sync vs voiceover)."""

    def __init__(self, config: AppConfig, storage: StudioStorage) -> None:
        self.config = config
        self.storage = storage

    def build_prompts(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
        use_llm_polish: Optional[bool] = None,
        log_cb: Optional[LogCallback] = None,
    ) -> EpisodeScript:
        """Mengisi `image_prompt`, `video_prompt`, `tts_script`, dan `reference_images` untuk semua scene."""
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        should_call_llm = (not use_mock) and (
            self.config.director_use_llm if use_llm_polish is None else use_llm_polish
        )

        def log(msg: str) -> None:
            if log_cb:
                log_cb(msg)

        # Resolve file referensi wajah/tubuh permanen dari Talent Bank untuk tiap scene
        for scene in script.scenes:
            refs: list[str] = []
            for actor_id in scene.cast_actor_ids:
                front_path = self.storage.get_actor_front_path(actor_id)
                if front_path.exists():
                    refs.append(str(front_path))
                full_body_path = self.storage.get_actor_full_body_path(actor_id)
                if full_body_path and full_body_path.exists():
                    refs.append(str(full_body_path))
            scene.reference_images = refs

        if not should_call_llm:
            mode_tag = "MOCK" if use_mock else "HEMAT TOKEN (0 Token LLM)"
            log(f"[Director | {mode_tag}] Menginjeksi visual_anchor Talent Bank ke {len(script.scenes)} scene...")
            for scene in script.scenes:
                self._compile_deterministic_scene(scene, script, actor_map)
        else:
            log(
                f"[Director | LIVE] Memanggil {self.config.gemini_text_model} (compact) untuk memoles prompt..."
            )
            self._compile_live_prompts(script, actor_map, log)

        script.status = "prompts_ready"
        self.storage.save_episode_script(script)
        self.storage.upsert_project_record(script, mock_mode=use_mock)
        log("[Director] Seluruh prompt Image, Video (I2V), dan TTS siap untuk tahap approval.")
        return script

    def _build_actor_injection_block(self, scene: Scene, actor_map: dict[str, ActorProfile]) -> str:
        """Blok ringkas & padat untuk identitas permanen (visual_anchor + outfit) dari Talent Bank."""
        blocks: list[str] = []
        for actor_id in scene.cast_actor_ids:
            actor = actor_map.get(actor_id)
            if not actor:
                continue
            outfit = scene.outfit_override.strip() if scene.outfit_override else actor.default_outfit
            blocks.append(f"{actor.name}: {actor.visual_anchor.strip()} | Outfit: {outfit.strip()}")
        return "; ".join(blocks)

    def _compile_deterministic_scene(
        self,
        scene: Scene,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
    ) -> None:
        """Kompilasi prompt padat, bebas basa-basi, identity-locked, sadar style & mode audio (0 token LLM)."""
        actor_block = self._build_actor_injection_block(scene, actor_map)
        cast_names = [actor_map[aid].name for aid in scene.cast_actor_ids if aid in actor_map]
        names_str = ", ".join(cast_names) if cast_names else "main character"

        preset_info = VISUAL_STYLE_PRESETS.get(script.visual_style_preset, VISUAL_STYLE_PRESETS["realistic_human"])
        ref_note = preset_info["likeness_rule"].format(names=names_str)
        style_label = preset_info["label"]

        theme_direction = (
            f"Theme ({script.theme_name}): {script.director_instruction.strip()}. "
            if script.director_instruction and script.director_instruction.strip()
            else f"Theme: {script.theme_name}. "
        )
        spoken = scene.spoken_text().strip()

        # Image Prompt padat & efektif sesuai style (Realistis Manusia / 2D Realistis / 2D Lego / 2D Roblox)
        scene.image_prompt = (
            f"{script.visual_style}. {script.aspect_ratio}. "
            f"{theme_direction}"
            f"Setting: {scene.location}, {scene.time_of_day}. "
            f"Shot: {scene.camera_direction}. Mood: {scene.mood}. "
            f"Cast lock: {actor_block}. "
            f"Action: {scene.action_description}. "
            f"{ref_note}"
        )

        # Video Prompt: bedakan mode lip-sync native vs voiceover TTS + pertahankan style
        if scene.audio_mode == "native_video_audio" and spoken:
            audio_cue = (
                f'Natural synchronized lip-sync speaking in clear Indonesian: "{spoken}". '
                f"Subtle ambient room tone matching {scene.location}."
            )
        else:
            audio_cue = (
                f"Ambient sound only matching {scene.location} ({scene.time_of_day}). "
                "No spoken dialogue, no background voices, no text overlays."
            )

        scene.video_prompt = (
            f"Use the first image as the starting frame. Keep exact {style_label} visual style throughout. "
            f"Single continuous unbroken shot, no scene cuts. {scene.duration_seconds}s. {theme_direction}"
            f"Camera: {scene.camera_direction}. "
            f"Cast lock: {actor_block}. "
            f"Motion: {scene.action_description}. Natural expressive animation matching mood '{scene.mood}'. "
            f"{audio_cue}"
        )

        scene.tts_script = spoken

    def _compile_live_prompts(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        log: LogCallback,
    ) -> None:
        """Memoles prompt via Gemini dengan payload terkompresi (deduplikasi aktor + tanpa duplikasi skema JSON)."""
        if not self.config.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY belum diisi di file .env. Aktifkan MOCK_MODE=True atau isi GEMINI_API_KEY."
            )

        from google import genai

        # Baseline deterministik sebagai pengaman
        for scene in script.scenes:
            self._compile_deterministic_scene(scene, script, actor_map)

        client = genai.Client(api_key=self.config.gemini_api_key)

        # Kirim profil aktor SEKALI saja di `actors` (tidak diulang di tiap scene -> hemat token drastis!)
        used_actor_ids = {aid for sc in script.scenes for aid in sc.cast_actor_ids}
        compact_actors = {
            aid: {
                "n": actor_map[aid].name,
                "va": actor_map[aid].visual_anchor,
                "o": actor_map[aid].default_outfit,
            }
            for aid in sorted(used_actor_ids)
            if aid in actor_map
        }
        compact_scenes = [
            {
                "sn": sc.scene_number,
                "loc": f"{sc.location}, {sc.time_of_day}",
                "dur": sc.duration_seconds,
                "cam": sc.camera_direction,
                "mood": sc.mood,
                "cast": sc.cast_actor_ids,
                "act": sc.action_description,
                "amode": sc.audio_mode,
                "say": sc.spoken_text(),
            }
            for sc in script.scenes
        ]

        prompt = (
            f"Role: AI Film Director. Tema:{script.theme_name}|Ratio:{script.aspect_ratio}|Style:{script.visual_style}\n"
            f"ThemeDir:{script.director_instruction or '-'}\n"
            "Rules:\n"
            "- image_prompt (EN, padat <=90 kata): gabung style, setting, cam, exact visual_anchor(va)+outfit(o) tiap cast, no text/watermark.\n"
            "- video_prompt (EN, padat <=90 kata): WAJIB awali 'Use the first image as the starting frame. Single continuous unbroken shot, no scene cuts.' "
            "Jika amode=native_video_audio, sertakan spoken Indonesian lip-sync untuk `say`; jika tts_voiceover, tulis 'Ambient sound only, no spoken dialogue'.\n"
            "- tts_script: teks ID bersih siap baca TTS (= `say`).\n"
            f"Actors:{json.dumps(compact_actors, ensure_ascii=False, separators=(',', ':'))}\n"
            f"Scenes:{json.dumps(compact_scenes, ensure_ascii=False, separators=(',', ':'))}"
        )

        interaction = run_with_retry(
            lambda: client.interactions.create(
                model=self.config.gemini_text_model,
                input=prompt,
                generation_config={"thinking_level": "minimal"},
                response_format=DirectorBatchOutput.model_json_schema(),
            )
        )
        raw_text = interaction.output_text or ""
        if not raw_text.strip():
            log("[Director | LIVE] Respon kosong, memakai hasil deterministik hemat token.")
            return

        batch = DirectorBatchOutput.model_validate_json(_extract_json_block(raw_text))
        by_num = {item.scene_number: item for item in batch.scenes}
        for scene in script.scenes:
            enriched = by_num.get(scene.scene_number)
            if not enriched:
                continue
            anchor_block = self._build_actor_injection_block(scene, actor_map)
            img_p = enriched.image_prompt.strip()
            for aid in scene.cast_actor_ids:
                actor = actor_map.get(aid)
                if actor and actor.name.lower() not in img_p.lower():
                    img_p = f"{img_p} Cast lock: {anchor_block}."
                    break
            scene.image_prompt = img_p
            scene.video_prompt = enriched.video_prompt.strip()
            scene.tts_script = enriched.tts_script.strip() or scene.spoken_text()
