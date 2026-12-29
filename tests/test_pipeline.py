"""Pengujian otomatis end-to-end untuk Talent Bank, Multi-Agent Pipeline, FFmpeg, dan GUI CustomTkinter."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from agents.director import DirectorAgent
from agents.producer import ProducerAgent
from agents.showrunner import ShowrunnerAgent
from agents.social_packager import SocialPackagerAgent
from core.config import AppConfig
from core.schemas import ActorProfile, EpisodeScript, RenderOutputSummary, SocialMediaPack
from core.storage import StudioStorage
from core.video_editor import VideoEditor


class TestEndToEndMockPipeline(unittest.TestCase):
    """Menguji seluruh alur produksi di MOCK_MODE=True menggunakan temporary workspace terisolasi."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base_dir = Path(self._tmp.name)
        self.config = AppConfig(
            base_dir=self.base_dir,
            db_path=self.base_dir / "database.db",
            talent_bank_dir=self.base_dir / "talent_bank",
            projects_dir=self.base_dir / "projects",
            bgm_dir=self.base_dir / "assets" / "bgm",
            mock_mode=True,
        )
        self.storage = StudioStorage(self.config)
        self.editor = VideoEditor(self.config)
        self.showrunner = ShowrunnerAgent(self.config, self.storage)
        self.director = DirectorAgent(self.config, self.storage)
        self.producer = ProducerAgent(self.config, self.storage, self.editor)
        self.social_packager = SocialPackagerAgent(self.config, self.storage)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_talent_bank_crud_and_persistence(self) -> None:
        # 1. Seed sample actors
        seeded = self.storage.seed_sample_actors()
        self.assertEqual(len(seeded), 3)
        self.assertEqual(len(self.storage.list_actors()), 3)

        # 2. Create custom actor with generated front portrait
        portrait = self.storage.generate_mock_actor_portrait("Sinta Dewi", "Hacker Etis", variant="front")
        custom = ActorProfile(
            actor_id="sinta_dewi",
            name="Sinta Dewi",
            role_archetype="Hacker Etis",
            age_gender="Wanita Indonesia, 25 tahun",
            visual_anchor="Wanita Indonesia usia 25 tahun berambut bob pendek hitam, mata tajam, anting perak kecil.",
            default_outfit="Hoodie oversized abu gelap, celana kargo hitam, tas selempang teknis",
            voice_id="Kore",
            voice_style="Cepat, cerdas, penuh energi",
        )
        saved = self.storage.save_actor(custom, front_image_src=portrait)
        self.assertEqual(saved.actor_id, "sinta_dewi")
        self.assertTrue((self.config.talent_bank_dir / "sinta_dewi" / "profile.json").exists())
        self.assertTrue((self.config.talent_bank_dir / "sinta_dewi" / "front.png").exists())

        # 3. Reload & verify
        loaded = self.storage.get_actor("sinta_dewi")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.voice_id, "Kore")  # type: ignore[union-attr]

        # 4. Delete custom actor
        self.assertTrue(self.storage.delete_actor("sinta_dewi"))
        self.assertIsNone(self.storage.get_actor("sinta_dewi"))

    def test_full_4_stage_pipeline_and_ffmpeg_social_export(self) -> None:
        ffmpeg_ok, ffmpeg_info = self.editor.check_ffmpeg_available()
        self.assertTrue(ffmpeg_ok, f"FFmpeg harus tersedia untuk uji end-to-end: {ffmpeg_info}")

        # Tahap 0: Siapkan Talent Bank permanen
        actors = self.storage.seed_sample_actors()
        selected = actors[:2]
        actor_map = self.storage.get_actor_map()

        # Tahap 1: Agent Showrunner (Ide -> EpisodeScript)
        script = self.showrunner.generate_script(
            series_title="Misteri Menara Selatan",
            episode_number=1,
            idea="Sebuah chip enkripsi hilang dari laboratorium bawah tanah menjelang tengah malam.",
            actors=selected,
            genre="Drama Thriller",
            aspect_ratio="16:9",
            num_scenes=2,
            mock_mode=True,
        )
        self.assertIsInstance(script, EpisodeScript)
        self.assertEqual(len(script.scenes), 2)
        self.assertEqual(script.status, "script_ready")

        # Uji per-scene audio_mode (scene 1 native lip-sync, scene 2 TTS voiceover)
        script.scenes[0].audio_mode = "native_video_audio"
        script.scenes[1].audio_mode = "tts_voiceover"

        pdir = self.storage.project_dir(script.project_slug)
        self.assertTrue((pdir / "script.json").exists())

        # Tahap 2: Agent Director (Injeksi visual_anchor Talent Bank + audio_mode, 0-token deterministik)
        script = self.director.build_prompts(script=script, actor_map=actor_map, mock_mode=True)
        self.assertEqual(script.status, "prompts_ready")
        self.assertIn("lip-sync", (script.scenes[0].video_prompt or "").lower())
        self.assertIn("no spoken dialogue", (script.scenes[1].video_prompt or "").lower())
        for scene in script.scenes:
            self.assertIsNotNone(scene.image_prompt)
            self.assertIsNotNone(scene.video_prompt)
            self.assertTrue(len(scene.reference_images) >= 1)
            first_actor = actor_map[scene.cast_actor_ids[0]]
            self.assertIn(first_actor.visual_anchor[:35], scene.image_prompt or "")
            self.assertIn("Use the first image as the starting frame", scene.video_prompt or "")

        # Tahap 3: Agent Producer (Paralel + Resume skip_existing)
        script = self.producer.generate_all_frames(script=script, actor_map=actor_map, mock_mode=True, skip_existing=True)
        first_mtime = Path(script.scenes[0].frame_path or "").stat().st_mtime_ns
        # Jalankan ulang dengan skip_existing=True -> file lama tidak ditimpa (hemat saldo!)
        script = self.producer.generate_all_frames(script=script, actor_map=actor_map, mock_mode=True, skip_existing=True)
        self.assertEqual(first_mtime, Path(script.scenes[0].frame_path or "").stat().st_mtime_ns)

        script = self.producer.generate_all_clips_and_audio(script=script, actor_map=actor_map, mock_mode=True, skip_existing=True)
        self.assertEqual(script.status, "assets_ready")

        for scene in script.scenes:
            self.assertTrue(Path(scene.frame_path or "").exists())
            self.assertTrue(Path(scene.clip_path or "").exists())
            self.assertTrue(Path(scene.audio_path or "").exists())
            scene.approved = True

        # Tahap 4A: FFmpeg Assembly (ASS Safe-Zone + BGM Auto-Ducking + -14 LUFS + xfade + Dual Export + Watermark)
        summary = self.editor.assemble_episode(
            script=script,
            project_dir=pdir,
            burn_subtitles=True,
            enable_bgm=True,
            enable_loudnorm=True,
            enable_transitions=True,
            export_dual_format=True,
            watermark_text="@StudioAI",
        )
        self.assertIsInstance(summary, RenderOutputSummary)
        final_video = Path(summary.primary_video_path)
        secondary_video = Path(summary.secondary_video_path or "")
        self.assertTrue(final_video.exists())
        self.assertTrue(secondary_video.exists())
        self.assertEqual(summary.secondary_aspect_ratio, "9:16")
        self.assertGreater(final_video.stat().st_size, 10_000)
        self.assertGreater(secondary_video.stat().st_size, 10_000)
        self.assertGreater(summary.duration_seconds, 5.0)
        self.assertTrue((pdir / "subtitles.srt").exists())
        self.assertTrue((pdir / "subtitles.ass").exists())
        self.assertIsNotNone(summary.bgm_used)

        # Verifikasi stream video + audio + resolusi 16:9 & 9:16 memakai ffprobe
        for path, exp_w, exp_h in [(final_video, 1280, 720), (secondary_video, 720, 1280)]:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
                capture_output=True,
                text=True,
                check=True,
            )
            streams = json.loads(probe.stdout).get("streams", [])
            codec_types = {st.get("codec_type") for st in streams}
            self.assertIn("video", codec_types)
            self.assertIn("audio", codec_types)
            vstream = next(st for st in streams if st.get("codec_type") == "video")
            self.assertEqual(vstream.get("width"), exp_w)
            self.assertEqual(vstream.get("height"), exp_h)

        # Tahap 4B: Agent 4 Social Packager (Caption IG/TikTok/FB/YT + 2 Thumbnail + AI Disclosure)
        pack = self.social_packager.generate_social_pack(script=script, mock_mode=True)
        self.assertIsInstance(pack, SocialMediaPack)
        self.assertTrue((pdir / "social_pack.json").exists())
        self.assertTrue(Path(pack.thumbnail_16x9_path or "").exists())
        self.assertTrue(Path(pack.cover_9x16_path or "").exists())
        self.assertIn("AI-generated", pack.ai_disclosure_reminder)

        # Update SQLite History & verifikasi
        script.status = "rendered"
        self.storage.save_episode_script(script)
        rec = self.storage.upsert_project_record(
            script=script,
            mock_mode=True,
            final_video_path=str(final_video),
            duration_seconds=summary.duration_seconds,
        )
        self.assertEqual(rec.status, "rendered")
        history = self.storage.list_projects(status_filter="rendered")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].project_slug, script.project_slug)

        # Pastikan Talent Bank tetap utuh walaupun proyek dihapus
        self.storage.delete_project(script.project_slug, delete_files=True)
        self.assertEqual(len(self.storage.list_actors()), 3)

    def test_saved_themes_and_auto_prompt_generation(self) -> None:
        from core.schemas import ThemePreset

        # 1. Pastikan tema bawaan tersimpan otomatis di SQLite
        themes = self.storage.list_themes()
        theme_ids = {t.theme_id for t in themes}
        self.assertTrue({"presenter_ai", "drama_ai", "info_fakta_unik_ai"}.issubset(theme_ids))

        # 2. Uji Auto-Generate Ide & Prompt untuk masing-masing tema utama
        actors = self.storage.seed_sample_actors()
        actor_map = self.storage.get_actor_map()

        for tid in ("presenter_ai", "info_fakta_unik_ai", "drama_ai"):
            theme = self.storage.get_theme(tid)
            self.assertIsNotNone(theme)
            generated = self.showrunner.auto_generate_prompt_for_theme(
                theme=theme,  # type: ignore[arg-type]
                actors=actors[:2],
                mock_mode=True,
            )
            self.assertTrue(len(generated["episode_title"]) > 3)
            self.assertTrue(len(generated["idea"]) > 15)
            self.assertTrue(len(generated["showrunner_instruction"]) > 10)
            self.assertTrue(len(generated["director_instruction"]) > 10)

            # Pastikan Showrunner + Director menginjeksi arahan tema tersebut
            ep = self.showrunner.generate_script(
                series_title=theme.default_series_title,  # type: ignore[union-attr]
                episode_number=1,
                episode_title=generated["episode_title"],
                idea=generated["idea"],
                actors=actors[:2],
                genre=theme.genre,  # type: ignore[union-attr]
                visual_style=generated["visual_style"],
                aspect_ratio=theme.aspect_ratio,  # type: ignore[union-attr]
                num_scenes=2,
                theme=theme,
                showrunner_instruction=generated["showrunner_instruction"],
                director_instruction=generated["director_instruction"],
                mock_mode=True,
            )
            self.assertEqual(ep.theme_id, tid)
            ep = self.director.build_prompts(ep, actor_map=actor_map, mock_mode=True)
            self.assertIn(theme.name, ep.scenes[0].image_prompt or "")  # type: ignore[union-attr]

        # 3. Simpan & hapus tema kustom + proteksi tema bawaan
        custom = self.storage.save_theme(
            ThemePreset(
                theme_id="podcast_santai_ai",
                name="Podcast Santai AI",
                description="Obrolan santai dua host.",
                aspect_ratio="16:9",
                default_num_scenes=3,
                default_idea="Diskusi santai seputar produktivitas kerja remote.",
            )
        )
        self.assertEqual(custom.theme_id, "podcast_santai_ai")
        self.assertTrue(self.storage.delete_theme("podcast_santai_ai"))
        with self.assertRaises(ValueError):
            self.storage.delete_theme("presenter_ai")


        # 4. Verifikasi 4 Visual Style Presets (Realistis Manusia, 2D Realistis, 2D Lego, 2D Roblox)
        from core.schemas import VISUAL_STYLE_PRESETS

        for style_key, expected_token in [
            ("realistic_human", "Photorealistic"),
            ("2d_realistic", "2D cinematic"),
            ("2d_lego", "LEGO"),
            ("2d_roblox", "Roblox"),
        ]:
            ep_style = self.showrunner.generate_script(
                series_title="Tes Style",
                episode_number=1,
                idea="Uji pergantian gaya visual.",
                actors=actors[:1],
                visual_style=VISUAL_STYLE_PRESETS[style_key]["prompt"],
                visual_style_preset=style_key,
                num_scenes=2,
                mock_mode=True,
            )
            ep_style = self.director.build_prompts(ep_style, actor_map=actor_map, mock_mode=True)
            self.assertIn(expected_token, ep_style.scenes[0].image_prompt or "")
            if style_key != "realistic_human":
                self.assertNotIn("Photorealistic live-action", ep_style.scenes[0].image_prompt or "")


if __name__ == "__main__":
    unittest.main()
