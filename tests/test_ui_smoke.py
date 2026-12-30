"""Smoke test antarmuka CustomTkinter untuk memastikan semua 3 View & 4 Stage merender tanpa error."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from core.config import AppConfig


@unittest.skipUnless(os.environ.get("DISPLAY") or os.name == "nt", "Memerlukan DISPLAY (mis. xvfb-run) atau Windows desktop.")
class TestDesktopUISmoke(unittest.TestCase):
    """Memastikan StudioApp, TalentBankView, EpisodeStudioView, dan HistoryView berjalan mulus."""

    def test_studio_app_views_and_stages(self) -> None:
        from ui.app_window import StudioApp

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = AppConfig(
                base_dir=base,
                db_path=base / "database.db",
                talent_bank_dir=base / "talent_bank",
                projects_dir=base / "projects",
                mock_mode=True,
            )
            app = StudioApp(config=config)
            try:
                app.update_idletasks()
                # 1. Seed sample actors melalui TalentBankView
                app.talent_view._on_seed_samples()
                app.update_idletasks()
                self.assertEqual(len(app.storage.list_actors()), 3)

                # 2. Navigasi ke semua 3 view utama
                for key in ("talent_bank", "episode_studio", "history", "episode_studio"):
                    app.show_view(key)
                    app.update_idletasks()

                # 3. Uji pergantian tema tersimpan & 7 Visual Style Presets di Episode Studio
                for theme_name in ("Presenter AI", "Drama AI", "Info Fakta Unik AI"):
                    app.studio_view._on_select_theme_by_name(theme_name)
                    app.update_idletasks()
                    self.assertIsNotNone(app.studio_view.selected_theme)
                    self.assertEqual(app.studio_view.selected_theme.name, theme_name)  # type: ignore[union-attr]

                for style_label, expected_key in [
                    ("Realistis Manusia", "realistic_human"),
                    ("2D Realistis", "2d_realistic"),
                    ("2D Kartun Komik", "2d_comic"),
                    ("2D Kartun Nusantara (Chibi Diorama)", "2d_hikarsa"),
                    ("2D Chibi Flat (Minimalis)", "2d_chibi_flat"),
                    ("2D Lego", "2d_lego"),
                    ("2D Roblox", "2d_roblox"),
                    ("2D Blok Cel-Shaded (Depth)", "2d_blok_depth"),
                    ("2D Stickman Kocak (Depth)", "2d_stickman_kocak"),
                    ("2D Diorama Berlapis (Depth)", "2d_diorama_depth"),
                ]:
                    app.studio_view._on_select_visual_style(style_label)
                    app.update_idletasks()
                    self.assertEqual(app.studio_view.selected_visual_style_preset, expected_key)

                # 4. Pastikan kontrol Critic & 0-Token Puppet/2.5D (Stage 3) + Maskot PiP / Split-Screen / Subtitle Style (Stage 4A) terpasang
                self.assertIsNotNone(app.critic)
                self.assertIs(app.studio_view.critic, app.critic)
                self.assertTrue(app.studio_view.auto_regen_qc_var.get())
                app.studio_view.motion_mode_option.set("0-Token Puppet (Mulut/Tangan + BG Reuse)")
                self.assertEqual(app.studio_view._selected_motion_mode(), "puppet_2d")
                app.studio_view.motion_mode_option.set("0-Token Animasi Cozy (Three.js Prosedural)")
                self.assertEqual(app.studio_view._selected_motion_mode(), "cozy_procedural")
                app.studio_view.enable_mascot_var.set(True)
                self.assertIsNotNone(app.studio_view._resolve_mascot_image_path())
                app.studio_view.export_split_screen_var.set(True)
                app.studio_view.subtitle_style_option.set("Putih Tebal Viral")

                # 5. Navigasi seluruh 4 tahap di Episode Studio
                for stage in (1, 2, 3, 4, 1):
                    app.studio_view._switch_stage(stage)
                    app.update_idletasks()

                # 6. Toggle MOCK_MODE switch
                app.mock_mode_var.set(False)
                app._on_toggle_mock_mode()
                self.assertFalse(app.is_mock_mode())
                app.mock_mode_var.set(True)
                app._on_toggle_mock_mode()
                self.assertTrue(app.is_mock_mode())
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()
