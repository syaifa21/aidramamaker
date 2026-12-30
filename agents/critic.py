"""Agent Critic (Auto-QC Visual): Evaluasi skor 1-5 & auto-regenerasi First-Frame sebelum render Video I2V."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import re
import threading
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageStat

from agents.producer import ProducerAgent
from core.config import AppConfig, run_with_retry
from core.schemas import (
    ActorProfile,
    EpisodeScript,
    FrameCritique,
    Scene,
    VISUAL_STYLE_PRESETS,
)
from core.storage import StudioStorage

ProgressCallback = Callable[[float, str], None]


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


def _encode_resized_jpeg_b64(image_path: Path, max_side: int = 512, quality: int = 80) -> str:
    """Perkecil gambar sebelum dikirim ke LLM multimodal agar hemat token & cepat."""
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


class CriticAgent:
    """Agent Critic: Menilai First-Frame (1-5) untuk kemiripan wajah, anatomi & style, lalu auto-regen jika < 4."""

    def __init__(self, config: AppConfig, storage: StudioStorage) -> None:
        self.config = config
        self.storage = storage

    def evaluate_frame(
        self,
        scene: Scene,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        mock_mode: Optional[bool] = None,
    ) -> FrameCritique:
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        frame_path = self._resolve_frame_path(scene, script)
        if not frame_path or not frame_path.exists():
            return FrameCritique(
                scene_number=scene.scene_number,
                score=1,
                passed=False,
                face_consistency=1,
                visual_quality=1,
                issues=["File First-Frame belum tersedia."],
                improved_prompt=scene.image_prompt or scene.action_description,
            )

        if use_mock:
            return self._mock_evaluate_frame(scene, script, frame_path, actor_map)
        return self._live_evaluate_frame(scene, script, frame_path, actor_map)

    def evaluate_and_refine_all(
        self,
        script: EpisodeScript,
        actor_map: dict[str, ActorProfile],
        producer: ProducerAgent,
        auto_regen_below: int = 4,
        max_regen_attempts: int = 1,
        mock_mode: Optional[bool] = None,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> tuple[EpisodeScript, list[FrameCritique]]:
        """Menjalankan Auto-QC seluruh First-Frame paralel dan otomatis regenerasi frame yang skornya < auto_regen_below."""
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        paths = self.storage.create_project_workspace(script.project_slug)
        total = len(script.scenes)
        workers = max(1, min(self.config.producer_max_workers, total))
        lock = threading.Lock()
        completed = 0
        results_by_scene: dict[int, FrameCritique] = {}

        if progress_cb:
            mode_txt = "MOCK" if use_mock else "LIVE Vision"
            progress_cb(
                0.05,
                f"[Critic | {mode_txt}] Memeriksa kualitas {total} First-Frame (auto-regen jika skor < {auto_regen_below})...",
            )

        def _check_and_fix(scene: Scene) -> tuple[Scene, FrameCritique, int]:
            critique = run_with_retry(
                lambda: self.evaluate_frame(scene, script, actor_map, mock_mode=use_mock)
            )
            regen_count = 0

            while auto_regen_below > 0 and critique.score < auto_regen_below and regen_count < max_regen_attempts:
                regen_count += 1
                if critique.improved_prompt and critique.improved_prompt.strip():
                    scene.image_prompt = critique.improved_prompt.strip()
                elif scene.image_prompt:
                    fix_hint = "; ".join(critique.issues[:2]) or "sharper facial likeness, clean anatomy, no stray text"
                    scene.image_prompt = f"{scene.image_prompt.rstrip('.')}. QC fix: {fix_hint}."

                new_frame = run_with_retry(
                    lambda: producer.generate_first_frame(
                        scene=scene,
                        script=script,
                        project_dir=paths["root"],
                        actor_map=actor_map,
                        mock_mode=use_mock,
                    )
                )
                scene.frame_path = str(new_frame)
                critique = run_with_retry(
                    lambda: self.evaluate_frame(scene, script, actor_map, mock_mode=use_mock)
                )

            return scene, critique, regen_count

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_check_and_fix, sc): sc for sc in script.scenes}
            for fut in as_completed(futures):
                scene, critique, regen_count = fut.result()
                scene.qc_score = critique.score
                notes_summary = "; ".join(critique.issues) if critique.issues else "Lolos QC visual & konsistensi wajah."
                if regen_count > 0:
                    notes_summary = f"[Auto-Regen x{regen_count}] {notes_summary}"
                scene.qc_notes = notes_summary[:590]
                results_by_scene[scene.scene_number] = critique

                with lock:
                    completed += 1
                    badge = "PASS" if critique.score >= max(1, auto_regen_below or 4) else "PERLU CEK"
                    if progress_cb:
                        progress_cb(
                            completed / max(1, total),
                            f"[Critic] Scene {scene.scene_number:02d}: Skor {critique.score}/5 ({badge}) - {scene.qc_notes[:70]}",
                        )

        ordered_critiques = [results_by_scene[sc.scene_number] for sc in script.scenes if sc.scene_number in results_by_scene]
        self.storage.save_episode_script(script)

        passed_cnt = sum(1 for c in ordered_critiques if c.passed)
        if progress_cb:
            progress_cb(
                1.0,
                f"[Critic] Auto-QC selesai! {passed_cnt}/{total} frame lolos standar (>=4/5).",
            )
        return script, ordered_critiques

    def _resolve_frame_path(self, scene: Scene, script: EpisodeScript) -> Optional[Path]:
        if scene.frame_path and Path(scene.frame_path).exists():
            return Path(scene.frame_path)
        candidate = self.storage.project_dir(script.project_slug) / "frames" / f"scene_{scene.scene_number:02d}.png"
        return candidate if candidate.exists() else None

    def _mock_evaluate_frame(
        self,
        scene: Scene,
        script: EpisodeScript,
        frame_path: Path,
        actor_map: dict[str, ActorProfile],
    ) -> FrameCritique:
        """Evaluasi heuristik deterministik berbasis metrik gambar Pillow untuk MOCK_MODE."""
        issues: list[str] = []
        visual_q = 5
        face_c = 5

        try:
            with Image.open(frame_path) as img:
                w, h = img.size
                rgb = img.convert("RGB")
                stat = ImageStat.Stat(rgb)
                mean_luma = sum(stat.mean) / 3.0
                avg_std = sum(stat.stddev) / 3.0
        except Exception as exc:
            return FrameCritique(
                scene_number=scene.scene_number,
                score=1,
                passed=False,
                face_consistency=1,
                visual_quality=1,
                issues=[f"Gambar rusak/tidak bisa dibaca: {exc}"],
                improved_prompt=scene.image_prompt or scene.action_description,
            )

        if min(w, h) < 480:
            visual_q = min(visual_q, 2)
            issues.append(f"Resolusi terlalu rendah ({w}x{h}).")
        if avg_std < 8.0:
            visual_q = min(visual_q, 2)
            issues.append("Frame hampir polos/kosong (kontras sangat rendah).")
        if mean_luma < 12.0 or mean_luma > 248.0:
            visual_q = min(visual_q, 3)
            issues.append("Pencahayaan terlalu gelap atau overexposed.")

        # Cek ketersediaan foto referensi aktor Talent Bank
        missing_refs = [
            aid for aid in scene.cast_actor_ids if aid in actor_map and not self.storage.get_actor_front_path(aid).exists()
        ]
        if missing_refs:
            face_c = min(face_c, 3)
            issues.append(f"Foto referensi aktor belum ada: {', '.join(missing_refs)}.")

        if not scene.image_prompt or len(scene.image_prompt.strip()) < 20:
            face_c = min(face_c, 3)
            issues.append("Prompt gambar terlalu singkat untuk menjaga konsistensi detail.")

        score = min(visual_q, face_c)
        passed = score >= 4
        improved = None
        if not passed:
            base = (scene.image_prompt or scene.action_description).strip()
            improved = (
                f"{base.rstrip('.')}. High contrast cinematic lighting, crisp facial detail matching reference portrait, "
                "balanced composition, clean anatomy, no text, no watermark."
            )

        style_label = VISUAL_STYLE_PRESETS.get(script.visual_style_preset, {}).get("label", script.visual_style_preset)
        if not issues:
            issues = [f"Resolusi {w}x{h} tajam, kontras baik, siap I2V ({style_label})."]

        return FrameCritique(
            scene_number=scene.scene_number,
            score=score,
            passed=passed,
            face_consistency=face_c,
            visual_quality=visual_q,
            issues=issues,
            improved_prompt=improved,
        )

    def _live_evaluate_frame(
        self,
        scene: Scene,
        script: EpisodeScript,
        frame_path: Path,
        actor_map: dict[str, ActorProfile],
    ) -> FrameCritique:
        """Evaluasi multimodal hemat token menggunakan Gemini Vision (`thinking_level='minimal'`, image <=512px)."""
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY belum diisi di .env.")

        from google import genai

        client = genai.Client(api_key=self.config.gemini_api_key)
        style_info = VISUAL_STYLE_PRESETS.get(script.visual_style_preset, VISUAL_STYLE_PRESETS["realistic_human"])

        actor_summaries: list[str] = []
        ref_parts: list[dict[str, str]] = []
        for aid in scene.cast_actor_ids[:2]:
            actor = actor_map.get(aid)
            if not actor:
                continue
            actor_summaries.append(f"{actor.name}: {actor.visual_anchor[:120]}; outfit={scene.outfit_override or actor.default_outfit[:80]}")
            front_img = self.storage.get_actor_front_path(aid)
            if front_img.exists():
                ref_parts.append(
                    {
                        "type": "image",
                        "data": _encode_resized_jpeg_b64(front_img, max_side=384, quality=78),
                        "mime_type": "image/jpeg",
                    }
                )

        scene_b64 = _encode_resized_jpeg_b64(frame_path, max_side=512, quality=80)
        prompt_text = (
            "Role: Strict AI Film Visual QC Critic. Evaluate the LAST image (generated scene First-Frame) "
            "against earlier actor reference portrait(s) if provided.\n"
            f"Scene:{scene.scene_number}|Style:{style_info['label']} ({style_info['prompt'][:140]})\n"
            f"Action:{scene.action_description[:200]}\n"
            f"Actors:{' | '.join(actor_summaries) if actor_summaries else 'none'}\n"
            f"CurrentPrompt:{(scene.image_prompt or '')[:350]}\n"
            "Score 1-5 (passed=true if score>=4):\n"
            "- face_consistency: likeness & outfit match to actor refs\n"
            "- visual_quality: clean anatomy (hands/eyes), no garbled text/watermarks, matches visual style\n"
            "- issues: concise Indonesian list (max 3 items)\n"
            "- improved_prompt: ONLY if score<4, write improved English image prompt fixing the issues; else null."
        )

        contents: list[dict[str, str]] = [{"type": "text", "text": prompt_text}]
        contents.extend(ref_parts)
        contents.append({"type": "image", "data": scene_b64, "mime_type": "image/jpeg"})

        interaction = client.interactions.create(
            model=self.config.gemini_text_model,
            input=contents,
            generation_config={"thinking_level": "minimal"},
            response_format=FrameCritique.model_json_schema(),
        )
        raw_text = interaction.output_text or ""
        if not raw_text.strip():
            return self._mock_evaluate_frame(scene, script, frame_path, actor_map)
        critique = FrameCritique.model_validate_json(_extract_json_block(raw_text))
        critique.scene_number = scene.scene_number
        critique.passed = critique.score >= 4
        return critique
