"""Pengujian otomatis end-to-end untuk Talent Bank, Multi-Agent Pipeline, FFmpeg, dan GUI CustomTkinter."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from agents.critic import CriticAgent
from agents.director import DirectorAgent
from agents.producer import ProducerAgent
from agents.showrunner import ShowrunnerAgent
from agents.social_packager import SocialPackagerAgent
from core.config import AppConfig, run_with_retry
from core.schemas import VISUAL_STYLE_PRESETS, ActorProfile, EpisodeScript, FrameCritique, RenderOutputSummary, SocialMediaPack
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
        self.critic = CriticAgent(self.config, self.storage)
        self.social_packager = SocialPackagerAgent(self.config, self.storage)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_retry_helper_retries_transient_errors_only(self) -> None:
        attempts = {"n": 0}

        def flaky() -> str:
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("HTTP 429 rate limit exceeded")
            return "ok"

        self.assertEqual(run_with_retry(flaky, max_retries=3, base_delay=0.01), "ok")
        self.assertEqual(attempts["n"], 2)

        non_retry_attempts = {"n": 0}

        def fatal() -> str:
            non_retry_attempts["n"] += 1
            raise ValueError("Invalid argument")

        with self.assertRaises(ValueError):
            run_with_retry(fatal, max_retries=3, base_delay=0.01)
        self.assertEqual(non_retry_attempts["n"], 1)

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

    def test_full_4_stage_pipeline_critic_mascot_split_and_editorial_thumb(self) -> None:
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

        # Tahap 3b: Skill 1 — Agent Critic Auto-QC + Auto-Regen!
        # Simulasikan Scene 1 frame polos/cacat -> Critic harus mendeteksi skor < 4 dan otomatis meregenerasi sampai lolos!
        bad_frame = Path(script.scenes[0].frame_path or "")
        Image.new("RGB", (320, 180), color=(0, 0, 0)).save(bad_frame, format="PNG")
        script, critiques = self.critic.evaluate_and_refine_all(
            script=script,
            actor_map=actor_map,
            producer=self.producer,
            auto_regen_below=4,
            max_regen_attempts=1,
            mock_mode=True,
        )
        self.assertEqual(len(critiques), 2)
        for c, sc in zip(critiques, script.scenes):
            self.assertIsInstance(c, FrameCritique)
            self.assertGreaterEqual(c.score, 4)
            self.assertTrue(c.passed)
            self.assertGreaterEqual(sc.qc_score or 0, 4)
        self.assertIn("[Auto-Regen x1]", script.scenes[0].qc_notes or "")

        script = self.producer.generate_all_clips_and_audio(script=script, actor_map=actor_map, mock_mode=True, skip_existing=True)
        self.assertEqual(script.status, "assets_ready")

        for scene in script.scenes:
            self.assertTrue(Path(scene.frame_path or "").exists())
            self.assertTrue(Path(scene.clip_path or "").exists())
            self.assertTrue(Path(scene.audio_path or "").exists())
            scene.approved = True

        # Tahap 4A: FFmpeg Assembly (Viral White ASS + BGM Ducking + -14 LUFS + xfade + Dual Export + Maskot PiP + Split-Screen)
        mascot_front = self.storage.get_actor_front_path(selected[0].actor_id)
        summary = self.editor.assemble_episode(
            script=script,
            project_dir=pdir,
            burn_subtitles=True,
            subtitle_style="viral_white",
            enable_bgm=True,
            enable_loudnorm=True,
            enable_transitions=True,
            export_dual_format=True,
            watermark_text="@StudioAI",
            enable_mascot_overlay=True,
            mascot_image_path=mascot_front,
            export_split_screen=True,
        )
        self.assertIsInstance(summary, RenderOutputSummary)
        final_video = Path(summary.primary_video_path)
        secondary_video = Path(summary.secondary_video_path or "")
        split_video = Path(summary.split_screen_video_path or "")
        self.assertTrue(final_video.exists())
        self.assertTrue(secondary_video.exists())
        self.assertTrue(split_video.exists())
        self.assertEqual(summary.secondary_aspect_ratio, "9:16")
        self.assertEqual(summary.mascot_used, selected[0].actor_id)
        self.assertGreater(final_video.stat().st_size, 10_000)
        self.assertGreater(secondary_video.stat().st_size, 10_000)
        self.assertGreater(split_video.stat().st_size, 10_000)
        self.assertGreater(summary.duration_seconds, 5.0)
        self.assertTrue((pdir / "subtitles.srt").exists())
        self.assertTrue((pdir / "subtitles.ass").exists())
        self.assertIn("&H00FFFFFF", (pdir / "subtitles.ass").read_text(encoding="utf-8"))
        self.assertIsNotNone(summary.bgm_used)

        # Verifikasi stream video + audio + resolusi 16:9, 9:16 Dual & 9:16 Split-Screen memakai ffprobe
        for path, exp_w, exp_h in [
            (final_video, 1280, 720),
            (secondary_video, 720, 1280),
            (split_video, 720, 1280),
        ]:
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

        # Tahap 4B: Agent 4 Social Packager (Caption IG/TikTok/FB/YT + 2 Thumbnail Editorial + AI Disclosure)
        pack = self.social_packager.generate_social_pack(script=script, mock_mode=True)
        self.assertIsInstance(pack, SocialMediaPack)
        self.assertTrue((pdir / "social_pack.json").exists())
        thumb16 = Path(pack.thumbnail_16x9_path or "")
        cover9 = Path(pack.cover_9x16_path or "")
        self.assertTrue(thumb16.exists())
        self.assertTrue(cover9.exists())
        with Image.open(thumb16) as im16, Image.open(cover9) as im9:
            self.assertEqual(im16.size, (1280, 720))
            self.assertEqual(im9.size, (720, 1280))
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

    def test_saved_themes_auto_prompt_and_7_visual_styles(self) -> None:
        from core.schemas import ThemePreset, VISUAL_STYLE_PRESETS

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

        # 4. Verifikasi seluruh 10 Visual Style Presets (termasuk 3D Depth & 2D styles)
        expected_styles = [
            ("realistic_human", "Photorealistic"),
            ("2d_realistic", "2D cinematic"),
            ("2d_comic", "indie comic"),
            ("2d_hikarsa", "diorama"),
            ("2d_chibi_flat", "flat vector chibi"),
            ("2d_lego", "LEGO"),
            ("2d_roblox", "Roblox"),
            ("2d_blok_depth", "cel-shaded blocky"),
            ("2d_stickman_kocak", "stickman"),
            ("2d_diorama_depth", "layered paper-cut"),
        ]
        self.assertEqual(len(VISUAL_STYLE_PRESETS), len(expected_styles))
        for style_key, expected_token in expected_styles:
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

    def test_local_25d_parallax_motion_zero_token(self) -> None:
        ffmpeg_ok, _ = self.editor.check_ffmpeg_available()
        self.assertTrue(ffmpeg_ok)
        actors = self.storage.seed_sample_actors()
        actor_map = self.storage.get_actor_map()

        ep = self.showrunner.generate_script(
            series_title="Tes 2.5D Hemat Token",
            episode_number=1,
            idea="Uji mode animasi 0-token 2.5D parallax untuk 2D Blok Cel-Shaded.",
            actors=actors[:1],
            visual_style=VISUAL_STYLE_PRESETS["2d_blok_depth"]["prompt"],
            visual_style_preset="2d_blok_depth",
            aspect_ratio="9:16",
            num_scenes=2,
            mock_mode=True,
        )
        ep.scenes[0].audio_mode = "native_video_audio"  # harus fallback ke TTS saat local_25d_motion
        ep = self.director.build_prompts(ep, actor_map=actor_map, mock_mode=True)
        ep = self.producer.generate_all_frames(ep, actor_map=actor_map, mock_mode=True)
        ep = self.producer.generate_all_clips_and_audio(
            ep,
            actor_map=actor_map,
            mock_mode=True,
            skip_existing=False,
            motion_mode="local_25d_motion",
        )
        self.assertEqual(ep.motion_mode, "local_25d_motion")
        for sc in ep.scenes:
            self.assertTrue(Path(sc.clip_path or "").exists())
            self.assertTrue(Path(sc.audio_path or "").exists())
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(sc.clip_path)],
                capture_output=True,
                text=True,
                check=True,
            )
            vstream = next(st for st in json.loads(probe.stdout)["streams"] if st.get("codec_type") == "video")
            self.assertEqual(vstream.get("width"), 720)
            self.assertEqual(vstream.get("height"), 1280)

    def test_puppet_2d_mouth_hands_and_background_reuse(self) -> None:
        ffmpeg_ok, _ = self.editor.check_ffmpeg_available()
        self.assertTrue(ffmpeg_ok)
        actors = self.storage.seed_sample_actors()
        actor_map = self.storage.get_actor_map()

        ep = self.showrunner.generate_script(
            series_title="Tes Puppet 2D",
            episode_number=1,
            idea="Uji animasi puppet mulut tangan dan reuse background.",
            actors=actors[:2],
            visual_style=VISUAL_STYLE_PRESETS["2d_stickman_kocak"]["prompt"],
            visual_style_preset="2d_stickman_kocak",
            aspect_ratio="9:16",
            num_scenes=2,
            mock_mode=True,
        )
        # Paksa lokasi sama pada kedua scene -> background wajib di-reuse!
        ep.scenes[0].location = "Hutan Tropis 2D"
        ep.scenes[1].location = "Hutan Tropis 2D"
        ep = self.director.build_prompts(ep, actor_map=actor_map, mock_mode=True)
        ep = self.producer.generate_all_clips_and_audio(
            ep,
            actor_map=actor_map,
            mock_mode=True,
            skip_existing=False,
            motion_mode="puppet_2d",
        )
        self.assertEqual(ep.motion_mode, "puppet_2d")
        self.assertIsNotNone(ep.scenes[0].background_path)
        self.assertEqual(ep.scenes[0].background_path, ep.scenes[1].background_path)
        self.assertTrue(Path(ep.scenes[0].background_path or "").exists())
        self.assertTrue(self.storage.get_actor_sprite_path(actors[0].actor_id).exists())
        for sc in ep.scenes:
            self.assertTrue(Path(sc.clip_path or "").exists())
            self.assertTrue(Path(sc.audio_path or "").exists())
            self.assertGreater(Path(sc.clip_path or "").stat().st_size, 5_000)

    def test_cozy_procedural_bridge_and_mock_pipeline(self) -> None:
        actors = self.storage.seed_sample_actors()
        actor_map = self.storage.get_actor_map()

        ep = self.showrunner.generate_script(
            series_title="Tes Animasi Cozy",
            episode_number=1,
            idea="Uji integrasi Animasi Cozy Three.js prosedural dengan lip-sync audio.",
            actors=actors[:2],
            aspect_ratio="9:16",
            num_scenes=2,
            mock_mode=True,
        )
        ep = self.director.build_prompts(ep, actor_map=actor_map, mock_mode=True)
        ep = self.producer.generate_all_clips_and_audio(
            ep,
            actor_map=actor_map,
            mock_mode=True,
            skip_existing=False,
            motion_mode="cozy_procedural",
        )
        self.assertEqual(ep.motion_mode, "cozy_procedural")
        pdir = self.storage.project_dir(ep.project_slug)
        cozy_dir = pdir / "_cozy_proj"
        self.assertTrue((cozy_dir / "lembar-karakter.json").exists())
        self.assertTrue((cozy_dir / "naskah.json").exists())
        naskah = json.loads((cozy_dir / "naskah.json").read_text(encoding="utf-8"))
        self.assertEqual(naskah["ukuran"], "9:16")
        self.assertEqual(len(naskah["adegan"]), 2)
        for sc in ep.scenes:
            self.assertTrue(Path(sc.clip_path or "").exists())
            self.assertTrue(Path(sc.audio_path or "").exists())


if __name__ == "__main__":
    unittest.main()
