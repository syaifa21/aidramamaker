"""Halaman Episode Studio: Pipeline Multi-Agent 4 Tahap + Human-in-the-Loop Approval (Thread-Safe)."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageOps

from agents.critic import CriticAgent
from agents.director import DirectorAgent
from agents.producer import ProducerAgent
from agents.showrunner import ShowrunnerAgent
from agents.social_packager import SocialPackagerAgent
from core.config import AppConfig
from core.schemas import (
    VISUAL_STYLE_PRESETS,
    DialogueLine,
    EpisodeScript,
    RenderOutputSummary,
    Scene,
    SocialMediaPack,
    ThemePreset,
    slugify_id,
)
from core.storage import StudioStorage
from core.video_editor import VideoEditor, open_in_system_player


class EpisodeStudioView(ctk.CTkFrame):
    """View 2: Pipeline 4 Tahap (Showrunner -> Director -> Producer/Critic -> FFmpeg Social Export & Packager)."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        config: AppConfig,
        storage: StudioStorage,
        video_editor: VideoEditor,
        showrunner: ShowrunnerAgent,
        director: DirectorAgent,
        producer: ProducerAgent,
        social_packager: SocialPackagerAgent,
        get_mock_mode: Callable[[], bool],
        critic: Optional[CriticAgent] = None,
        on_projects_changed: Optional[Callable[[], None]] = None,
        on_open_talent_bank: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.storage = storage
        self.video_editor = video_editor
        self.showrunner = showrunner
        self.director = director
        self.producer = producer
        self.critic = critic or CriticAgent(config, storage)
        self.social_packager = social_packager
        self.get_mock_mode = get_mock_mode
        self.on_projects_changed = on_projects_changed
        self.on_open_talent_bank = on_open_talent_bank

        self.current_script: Optional[EpisodeScript] = None
        self.current_stage: int = 1
        self._is_busy: bool = False
        self._action_buttons: list[ctk.CTkButton] = []

        # Theme & Visual Style Presets state
        self._themes_by_name: dict[str, ThemePreset] = {}
        self.selected_theme: Optional[ThemePreset] = None
        self.selected_visual_style_preset: str = "realistic_human"

        # UI state caches
        self._actor_checkbox_vars: dict[str, ctk.BooleanVar] = {}
        self._cast_thumb_refs: list[ctk.CTkImage] = []
        self._mascot_actors_by_label: dict[str, str] = {}
        self._custom_mascot_path: Optional[Path] = None
        self._stage1_scene_widgets: list[dict] = []
        self._stage2_prompt_widgets: list[dict] = []
        self._stage2_thumb_refs: list[ctk.CTkImage] = []
        self._stage3_thumb_refs: list[ctk.CTkImage] = []
        self._stage3_approve_vars: dict[int, ctk.BooleanVar] = {}
        self._final_video_path: Optional[Path] = None
        self._secondary_video_path: Optional[Path] = None
        self._split_screen_video_path: Optional[Path] = None
        self._custom_bgm_path: Optional[Path] = None
        self._current_social_pack: Optional[SocialMediaPack] = None
        self._social_thumb_img: Optional[ctk.CTkImage] = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_stepper()
        self._build_stage_container()
        self._build_progress_and_log()

        self.refresh_theme_selector(apply_selected=True)
        self.refresh_cast_picker()
        self._switch_stage(1)

    # ------------------------------------------------------------------
    # Top Header & 4-Stage Stepper
    # ------------------------------------------------------------------

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="#111827", corner_radius=12)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)

        left = ctk.CTkFrame(header, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w", padx=18, pady=12)
        ctk.CTkLabel(
            left,
            text="Episode Studio — Pipeline Multi-Agent",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#F9FAFB",
        ).pack(anchor="w")
        self.project_subtitle_lbl = ctk.CTkLabel(
            left,
            text="Belum ada proyek aktif. Isi ide cerita dan pilih aktor permanen dari Talent Bank.",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        )
        self.project_subtitle_lbl.pack(anchor="w", pady=(2, 0))

        ctk.CTkButton(
            header,
            text="+ Episode Baru",
            width=130,
            fg_color="#1F2937",
            hover_color="#374151",
            border_width=1,
            border_color="#4B5563",
            command=self._reset_new_episode,
        ).grid(row=0, column=1, padx=16, pady=12)

    def _build_stepper(self) -> None:
        stepper = ctk.CTkFrame(self, fg_color="#111827", corner_radius=10)
        stepper.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        for i in range(4):
            stepper.grid_columnconfigure(i, weight=1)

        labels = [
            "1. Showrunner\n(Ide → Naskah)",
            "2. Director\n(Inject Talent Anchor)",
            "3. Producer\n(Frame, I2V & TTS)",
            "4. FFmpeg Editor\n(Assembly & Export)",
        ]
        self.stage_buttons: list[ctk.CTkButton] = []
        for idx, text in enumerate(labels, start=1):
            btn = ctk.CTkButton(
                stepper,
                text=text,
                height=48,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda s=idx: self._switch_stage(s),
            )
            btn.grid(row=0, column=idx - 1, sticky="ew", padx=6, pady=8)
            self.stage_buttons.append(btn)

    def _build_stage_container(self) -> None:
        self.stage_container = ctk.CTkFrame(self, fg_color="transparent")
        self.stage_container.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 8))
        self.stage_container.grid_columnconfigure(0, weight=1)
        self.stage_container.grid_rowconfigure(0, weight=1)

        self.stage_frames: dict[int, ctk.CTkFrame] = {
            1: self._build_stage1_showrunner(),
            2: self._build_stage2_director(),
            3: self._build_stage3_producer(),
            4: self._build_stage4_assembly(),
        }
        for frame in self.stage_frames.values():
            frame.grid(row=0, column=0, sticky="nsew")

    def _build_progress_and_log(self) -> None:
        footer = ctk.CTkFrame(self, fg_color="#111827", corner_radius=12)
        footer.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 14))
        footer.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(footer, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        top.grid_columnconfigure(0, weight=1)

        self.progress_status_lbl = ctk.CTkLabel(
            top,
            text="Siap — Semua proses API & FFmpeg berjalan di background thread (UI tidak freeze).",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#93C5FD",
            anchor="w",
        )
        self.progress_status_lbl.grid(row=0, column=0, sticky="ew")

        self.progress_bar = ctk.CTkProgressBar(top, width=260, height=12)
        self.progress_bar.set(0.0)
        self.progress_bar.grid(row=0, column=1, padx=(12, 0))

        self.log_box = ctk.CTkTextbox(footer, height=82, font=ctk.CTkFont(family="Consolas", size=11), fg_color="#0B1020")
        self.log_box.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # Stage 1: Showrunner (Concept + Talent Bank Cast + Script Approval)
    # ------------------------------------------------------------------

    def _build_stage1_showrunner(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.stage_container, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=2)
        frame.grid_columnconfigure(1, weight=3)
        frame.grid_rowconfigure(0, weight=1)

        # Left Panel: Input Konsep & Pilih Aktor Talent Bank
        left = ctk.CTkScrollableFrame(frame, fg_color="#111827", corner_radius=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.grid_columnconfigure(0, weight=1)
        left.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            left,
            text="Konsep Episode & Pemilihan Aktor",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(12, 8))

        # --- Kartu Tema Tersimpan (Preset) & Auto-Generate Prompt ---
        theme_card = ctk.CTkFrame(left, fg_color="#1E1B4B", corner_radius=10, border_width=1, border_color="#4F46E5")
        theme_card.grid(row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 10))
        theme_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            theme_card,
            text="Tema Tersimpan (Preset Konten & Auto-Prompt)",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#E0E7FF",
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 4))

        theme_row = ctk.CTkFrame(theme_card, fg_color="transparent")
        theme_row.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
        theme_row.grid_columnconfigure(0, weight=1)

        self.theme_option = ctk.CTkOptionMenu(
            theme_row,
            values=["Drama AI"],
            height=32,
            fg_color="#312E81",
            button_color="#4F46E5",
            button_hover_color="#4338CA",
            command=self._on_select_theme_by_name,
        )
        self.theme_option.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.save_theme_btn = ctk.CTkButton(
            theme_row,
            text="+ Simpan",
            width=78,
            height=32,
            fg_color="#059669",
            hover_color="#047857",
            command=self._on_save_custom_theme,
        )
        self.save_theme_btn.grid(row=0, column=1, padx=(0, 4))

        self.delete_theme_btn = ctk.CTkButton(
            theme_row,
            text="Hapus",
            width=60,
            height=32,
            fg_color="#991B1B",
            hover_color="#7F1D1D",
            state="disabled",
            command=self._on_delete_custom_theme,
        )
        self.delete_theme_btn.grid(row=0, column=2)

        self.theme_desc_lbl = ctk.CTkLabel(
            theme_card,
            text="Pilih tema bawaan (Presenter AI, Drama AI, Info Fakta Unik AI) atau simpan tema kustom.",
            font=ctk.CTkFont(size=11),
            text_color="#C7D2FE",
            wraplength=420,
            justify="left",
            anchor="w",
        )
        self.theme_desc_lbl.grid(row=2, column=0, sticky="ew", padx=10, pady=(2, 6))

        self.auto_prompt_btn = ctk.CTkButton(
            theme_card,
            text="Auto-Generate Ide & Prompt Tema",
            height=32,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            command=self._on_auto_generate_theme_prompt,
        )
        self.auto_prompt_btn.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 10))
        self._action_buttons.append(self.auto_prompt_btn)

        ctk.CTkLabel(left, text="Judul Serial *", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=2, column=0, sticky="w", padx=14
        )
        self.series_title_entry = ctk.CTkEntry(left, placeholder_text="mis. Bayangan Kota Jakarta", height=32)
        self.series_title_entry.insert(0, "Bayangan Kota Jakarta")
        self.series_title_entry.grid(row=3, column=0, sticky="ew", padx=14, pady=(2, 8))

        ctk.CTkLabel(left, text="Episode Ke-", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=2, column=1, sticky="w", padx=14
        )
        self.ep_num_entry = ctk.CTkEntry(left, height=32)
        self.ep_num_entry.insert(0, "1")
        self.ep_num_entry.grid(row=3, column=1, sticky="ew", padx=14, pady=(2, 8))

        ctk.CTkLabel(left, text="Judul Episode (Opsional)", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=4, column=0, sticky="w", padx=14
        )
        self.ep_title_entry = ctk.CTkEntry(left, placeholder_text="Kosongkan agar dibuat Showrunner", height=32)
        self.ep_title_entry.grid(row=5, column=0, sticky="ew", padx=14, pady=(2, 8))

        ctk.CTkLabel(left, text="Genre", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=4, column=1, sticky="w", padx=14
        )
        self.genre_combo = ctk.CTkComboBox(
            left,
            values=[
                "Drama Thriller",
                "Berita & Presentasi",
                "Edukasi & Fakta Unik",
                "Komersial & Review",
                "Misteri Horor",
                "Sci-Fi Cyberpunk",
                "Romansa Urban",
                "Komedi",
            ],
            height=32,
        )
        self.genre_combo.set("Drama Thriller")
        self.genre_combo.grid(row=5, column=1, sticky="ew", padx=14, pady=(2, 8))

        ctk.CTkLabel(left, text="Aspect Ratio", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=6, column=0, sticky="w", padx=14
        )
        self.aspect_option = ctk.CTkSegmentedButton(left, values=["16:9", "9:16"])
        self.aspect_option.set(self.config.default_aspect_ratio)
        self.aspect_option.grid(row=7, column=0, sticky="ew", padx=14, pady=(2, 8))

        ctk.CTkLabel(left, text="Jumlah Scene", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=6, column=1, sticky="w", padx=14
        )
        self.num_scenes_option = ctk.CTkOptionMenu(left, values=["2", "3", "4", "5", "6", "8"], height=32)
        self.num_scenes_option.set("3")
        self.num_scenes_option.grid(row=7, column=1, sticky="ew", padx=14, pady=(2, 8))

        style_box = ctk.CTkFrame(left, fg_color="#0F172A", corner_radius=8)
        style_box.grid(row=8, column=0, columnspan=2, rowspan=2, sticky="ew", padx=14, pady=(2, 8))
        style_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            style_box,
            text="Pilihan Style Visual (Bisa Digabung dengan Tema Mana Saja)",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#FDE68A",
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 4))

        style_labels = [info["label"] for info in VISUAL_STYLE_PRESETS.values()]
        self.visual_style_preset_seg = ctk.CTkOptionMenu(
            style_box,
            values=style_labels,
            height=32,
            fg_color="#1E293B",
            button_color="#4F46E5",
            button_hover_color="#4338CA",
            command=self._on_select_visual_style,
        )
        self.visual_style_preset_seg.set(VISUAL_STYLE_PRESETS["realistic_human"]["label"])
        self.visual_style_preset_seg.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))

        self.visual_style_entry = ctk.CTkEntry(style_box, height=30)
        self.visual_style_entry.insert(0, VISUAL_STYLE_PRESETS["realistic_human"]["prompt"])
        self.visual_style_entry.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 10))

        ctk.CTkLabel(left, text="Ide Cerita / Topik Episode *", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=10, column=0, columnspan=2, sticky="w", padx=14
        )
        self.idea_box = ctk.CTkTextbox(left, height=76, corner_radius=8)
        self.idea_box.insert(
            "1.0",
            "Seorang detektif menemukan kebocoran data server rahasia di tengah malam hujan yang mengarah langsung ke eksekutif puncak perusahaan energi.",
        )
        self.idea_box.grid(row=11, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 8))

        # Auto-Prompt Instruksi Tema (Editable)
        ctk.CTkLabel(
            left,
            text="Auto-Prompt Tema — Arahan Showrunner (Struktur & Gaya Bicara)",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#93C5FD",
        ).grid(row=12, column=0, columnspan=2, sticky="w", padx=14)
        self.showrunner_instr_box = ctk.CTkTextbox(left, height=54, corner_radius=8)
        self.showrunner_instr_box.grid(row=13, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 6))

        ctk.CTkLabel(
            left,
            text="Auto-Prompt Tema — Arahan Director (Kamera & Framing)",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#93C5FD",
        ).grid(row=14, column=0, columnspan=2, sticky="w", padx=14)
        self.director_instr_box = ctk.CTkTextbox(left, height=54, corner_radius=8)
        self.director_instr_box.grid(row=15, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 10))

        # Cast Picker Header
        cast_hdr = ctk.CTkFrame(left, fg_color="transparent")
        cast_hdr.grid(row=16, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 4))
        cast_hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            cast_hdr,
            text="Pilih Aktor Permanen (Talent Bank) *",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#FDE68A",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            cast_hdr,
            text="Kelola Talent",
            width=98,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="#1F2937",
            hover_color="#374151",
            command=lambda: self.on_open_talent_bank() if self.on_open_talent_bank else None,
        ).grid(row=0, column=1)

        self.cast_picker_frame = ctk.CTkFrame(left, fg_color="#0F172A", corner_radius=8)
        self.cast_picker_frame.grid(row=17, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 12))
        self.cast_picker_frame.grid_columnconfigure(0, weight=1)

        self.run_showrunner_btn = ctk.CTkButton(
            left,
            text="Jalankan Agent 1: Showrunner (Buat Naskah)",
            height=40,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=self._on_run_showrunner,
        )
        self.run_showrunner_btn.grid(row=18, column=0, columnspan=2, sticky="ew", padx=14, pady=(4, 14))
        self._action_buttons.append(self.run_showrunner_btn)

        # Right Panel: Review & Approval Naskah (script.json)
        right = ctk.CTkFrame(frame, fg_color="#111827", corner_radius=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        r_hdr = ctk.CTkFrame(right, fg_color="transparent")
        r_hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        r_hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            r_hdr,
            text="Review & Approval Naskah (Output Showrunner)",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, sticky="w")
        self.script_summary_lbl = ctk.CTkLabel(
            r_hdr, text="Jalankan Showrunner untuk melihat pembagian scene.", font=ctk.CTkFont(size=11), text_color="#9CA3AF"
        )
        self.script_summary_lbl.grid(row=1, column=0, sticky="w")

        self.stage1_scenes_scroll = ctk.CTkScrollableFrame(right, fg_color="#0F172A", corner_radius=8)
        self.stage1_scenes_scroll.grid(row=1, column=0, sticky="nsew", padx=14, pady=(4, 10))
        self.stage1_scenes_scroll.grid_columnconfigure(0, weight=1)

        r_foot = ctk.CTkFrame(right, fg_color="transparent")
        r_foot.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 12))
        r_foot.grid_columnconfigure(0, weight=1)

        self.save_script_edits_btn = ctk.CTkButton(
            r_foot,
            text="Simpan Edit Naskah",
            width=155,
            fg_color="#374151",
            hover_color="#4B5563",
            state="disabled",
            command=self._save_stage1_edits,
        )
        self.save_script_edits_btn.grid(row=0, column=1, padx=(0, 8))

        self.approve_stage1_btn = ctk.CTkButton(
            r_foot,
            text="Approve Naskah & Lanjut ke Director →",
            width=245,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            state="disabled",
            command=self._approve_stage1_and_continue,
        )
        self.approve_stage1_btn.grid(row=0, column=2)
        self._action_buttons.append(self.approve_stage1_btn)

        return frame

    # ------------------------------------------------------------------
    # Stage 2: Director (Visual Anchor Injection & Prompt Approval)
    # ------------------------------------------------------------------

    def _build_stage2_director(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.stage_container, fg_color="#111827", corner_radius=12)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        hdr = ctk.CTkFrame(frame, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            hdr,
            text="Agent 2: Director — Injeksi Visual Anchor & Prompt Produksi",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            hdr,
            text="Director menginjeksi deskripsi wajah permanen (visual_anchor), outfit default, dan foto referensi aktor ke setiap scene.",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).grid(row=1, column=0, sticky="w")

        self.run_director_btn = ctk.CTkButton(
            hdr,
            text="Jalankan Agent 2: Director",
            width=200,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=self._on_run_director,
        )
        self.run_director_btn.grid(row=0, column=1, rowspan=2, padx=(12, 0))
        self._action_buttons.append(self.run_director_btn)

        self.stage2_prompts_scroll = ctk.CTkScrollableFrame(frame, fg_color="#0F172A", corner_radius=10)
        self.stage2_prompts_scroll.grid(row=1, column=0, sticky="nsew", padx=16, pady=(4, 10))
        self.stage2_prompts_scroll.grid_columnconfigure(0, weight=1)

        foot = ctk.CTkFrame(frame, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        foot.grid_columnconfigure(0, weight=1)

        self.save_prompts_btn = ctk.CTkButton(
            foot,
            text="Simpan Revisi Prompt",
            width=165,
            fg_color="#374151",
            hover_color="#4B5563",
            state="disabled",
            command=self._save_stage2_edits,
        )
        self.save_prompts_btn.grid(row=0, column=1, padx=(0, 8))

        self.approve_stage2_btn = ctk.CTkButton(
            foot,
            text="Approve Prompt & Lanjut ke Producer →",
            width=260,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            state="disabled",
            command=self._approve_stage2_and_continue,
        )
        self.approve_stage2_btn.grid(row=0, column=2)
        self._action_buttons.append(self.approve_stage2_btn)

        return frame

    # ------------------------------------------------------------------
    # Stage 3: Producer (First-Frame, I2V Clips, TTS + Per-Scene Approval)
    # ------------------------------------------------------------------

    def _build_stage3_producer(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.stage_container, fg_color="#111827", corner_radius=12)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        hdr = ctk.CTkFrame(frame, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        hdr.grid_columnconfigure(0, weight=1)

        title_col = ctk.CTkFrame(hdr, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_col,
            text="Agent 3: Producer — First-Frame, Klip I2V & Audio (Paralel + Auto-Retry)",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(anchor="w")

        chk_row = ctk.CTkFrame(title_col, fg_color="transparent")
        chk_row.pack(anchor="w", pady=(4, 0))

        self.skip_existing_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            chk_row,
            text="Resume Mode (hemat API)",
            variable=self.skip_existing_var,
            font=ctk.CTkFont(size=11),
            text_color="#A7F3D0",
        ).pack(side="left", padx=(0, 12))

        self.auto_regen_qc_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            chk_row,
            text="Auto-Regen jika skor QC Critic < 4/5",
            variable=self.auto_regen_qc_var,
            font=ctk.CTkFont(size=11),
            text_color="#FDE68A",
        ).pack(side="left", padx=(0, 12))

        ctk.CTkLabel(
            chk_row,
            text="Animasi:",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#7DD3FC",
        ).pack(side="left", padx=(0, 6))

        self.motion_mode_option = ctk.CTkOptionMenu(
            chk_row,
            values=[
                "AI Video Omni",
                "0-Token 2.5D Parallax",
                "0-Token Puppet (Mulut/Tangan + BG Reuse)",
                "0-Token Animasi Cozy (Three.js Prosedural)",
            ],
            width=265,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#1E3A5F",
            button_color="#0284C7",
            button_hover_color="#0369A1",
        )
        self.motion_mode_option.set("0-Token Animasi Cozy (Three.js Prosedural)")
        self.motion_mode_option.pack(side="left")

        self.cam_preset_option = ctk.CTkOptionMenu(
            chk_row,
            values=[
                "Kamera: auto",
                "Kamera: dolly_in",
                "Kamera: dolly_out",
                "Kamera: orbit",
                "Kamera: truck",
                "Kamera: crane",
                "Kamera: dutch",
                "Kamera: vertigo",
                "Kamera: crash_zoom",
                "Kamera: handheld",
            ],
            width=142,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#312E81",
            button_color="#4F46E5",
            button_hover_color="#4338CA",
        )
        self.cam_preset_option.set("Kamera: auto")
        self.cam_preset_option.pack(side="left", padx=(6, 0))

        self.live_preview_3d_btn = ctk.CTkButton(
            chk_row,
            text="👁 Live Preview 3D",
            width=128,
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            command=self._on_open_threejs_preview,
        )
        self.live_preview_3d_btn.pack(side="left", padx=(6, 0))

        btn_bar = ctk.CTkFrame(hdr, fg_color="transparent")
        btn_bar.grid(row=0, column=1, sticky="e")

        self.gen_frames_btn = ctk.CTkButton(
            btn_bar,
            text="1. First-Frame",
            width=118,
            fg_color="#0284C7",
            hover_color="#0369A1",
            command=self._on_generate_all_frames,
        )
        self.gen_frames_btn.pack(side="left", padx=3)

        self.run_critic_btn = ctk.CTkButton(
            btn_bar,
            text="1b. Auto-QC Critic",
            width=136,
            font=ctk.CTkFont(weight="bold"),
            fg_color="#D97706",
            hover_color="#B45309",
            command=self._on_run_critic_qc,
        )
        self.run_critic_btn.pack(side="left", padx=3)

        self.gen_clips_btn = ctk.CTkButton(
            btn_bar,
            text="2. Klip & Audio",
            width=122,
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=self._on_generate_all_clips_audio,
        )
        self.gen_clips_btn.pack(side="left", padx=3)

        self.gen_all_assets_btn = ctk.CTkButton(
            btn_bar,
            text="Generate Semua",
            width=128,
            font=ctk.CTkFont(weight="bold"),
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            command=self._on_generate_all_assets,
        )
        self.gen_all_assets_btn.pack(side="left", padx=(3, 0))
        self._action_buttons.extend([self.gen_frames_btn, self.run_critic_btn, self.gen_clips_btn, self.gen_all_assets_btn])

        self.stage3_assets_scroll = ctk.CTkScrollableFrame(frame, fg_color="#0F172A", corner_radius=10)
        self.stage3_assets_scroll.grid(row=1, column=0, sticky="nsew", padx=16, pady=(4, 10))
        self.stage3_assets_scroll.grid_columnconfigure(0, weight=1)

        foot = ctk.CTkFrame(frame, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        foot.grid_columnconfigure(0, weight=1)

        self.approve_all_scenes_btn = ctk.CTkButton(
            foot,
            text="Centang Approve Semua Scene",
            width=195,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._approve_all_scenes,
        )
        self.approve_all_scenes_btn.grid(row=0, column=1, padx=(0, 8))

        self.approve_stage3_btn = ctk.CTkButton(
            foot,
            text="Approve Aset & Lanjut ke Export →",
            width=255,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            command=self._approve_stage3_and_continue,
        )
        self.approve_stage3_btn.grid(row=0, column=2)
        self._action_buttons.append(self.approve_stage3_btn)

        return frame

    # ------------------------------------------------------------------
    # Stage 4: FFmpeg Social Export + Auto Social Packager & Thumbnail
    # ------------------------------------------------------------------

    def _build_stage4_assembly(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.stage_container, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_columnconfigure(1, weight=1)
        frame.grid_rowconfigure(0, weight=1)

        # LEFT: Pengaturan Render FFmpeg Siap Upload IG/TikTok/FB/YouTube
        left = ctk.CTkScrollableFrame(frame, fg_color="#111827", corner_radius=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            left,
            text="Tahap 4A: Render Video Siap Upload (FFmpeg)",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        ctk.CTkLabel(
            left,
            text="Subtitle ASS Safe-Zone, BGM Auto-Ducking, Loudness -14 LUFS, xfade & Dual-Format.",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 10))

        self.assembly_info_lbl = ctk.CTkLabel(
            left,
            text="Belum ada episode aktif yang siap dirakit.",
            font=ctk.CTkFont(size=12),
            fg_color="#1F2937",
            corner_radius=8,
            padx=12,
            pady=10,
            justify="left",
            anchor="w",
        )
        self.assembly_info_lbl.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 10))

        opts = ctk.CTkFrame(left, fg_color="#1F2937", corner_radius=10)
        opts.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 10))
        opts.grid_columnconfigure(0, weight=1)

        sub_row = ctk.CTkFrame(opts, fg_color="transparent")
        sub_row.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 5))
        self.burn_subtitles_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            sub_row,
            text="Subtitle ASS Safe-Zone",
            variable=self.burn_subtitles_var,
            font=ctk.CTkFont(size=12),
        ).pack(side="left", padx=(0, 8))
        self.subtitle_style_option = ctk.CTkOptionMenu(
            sub_row,
            values=["Putih Tebal Viral", "Kuning Reels Pop"],
            width=155,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#111827",
            button_color="#4F46E5",
        )
        self.subtitle_style_option.set("Putih Tebal Viral")
        self.subtitle_style_option.pack(side="right")

        bgm_row = ctk.CTkFrame(opts, fg_color="transparent")
        bgm_row.grid(row=1, column=0, sticky="ew", padx=12, pady=4)
        self.enable_bgm_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            bgm_row,
            text="BGM Auto-Ducking (Bebas Hak Cipta sesuai Tema)",
            variable=self.enable_bgm_var,
            font=ctk.CTkFont(size=12),
        ).pack(side="left")
        ctk.CTkButton(
            bgm_row,
            text="BGM Kustom...",
            width=105,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._on_pick_custom_bgm,
        ).pack(side="right")

        self.bgm_status_lbl = ctk.CTkLabel(
            opts,
            text="BGM: Otomatis bebas hak cipta sesuai tema (atau taruh file di assets/bgm/).",
            font=ctk.CTkFont(size=10),
            text_color="#9CA3AF",
            anchor="w",
        )
        self.bgm_status_lbl.grid(row=2, column=0, sticky="ew", padx=36, pady=(0, 4))

        self.enable_loudnorm_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts,
            text="Normalisasi Loudness (-14 LUFS standar YouTube / TikTok / IG)",
            variable=self.enable_loudnorm_var,
            font=ctk.CTkFont(size=12),
        ).grid(row=3, column=0, sticky="w", padx=12, pady=4)

        self.enable_transitions_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts,
            text="Transisi Halus antar Scene (xfade + acrossfade 0.3s)",
            variable=self.enable_transitions_var,
            font=ctk.CTkFont(size=12),
        ).grid(row=4, column=0, sticky="w", padx=12, pady=4)

        self.dual_export_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts,
            text="Dual-Format Export (Hasilkan 16:9 YouTube + 9:16 TikTok/Reels sekaligus)",
            variable=self.dual_export_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#FDE68A",
        ).grid(row=5, column=0, sticky="w", padx=12, pady=4)

        # Skill 2: Mode Maskot / Avatar Komentator Pojok (PiP Overlay)
        mascot_row = ctk.CTkFrame(opts, fg_color="transparent")
        mascot_row.grid(row=6, column=0, sticky="ew", padx=12, pady=4)
        self.enable_mascot_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            mascot_row,
            text="Maskot PiP Pojok",
            variable=self.enable_mascot_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#A5B4FC",
        ).pack(side="left", padx=(0, 8))
        self.mascot_actor_option = ctk.CTkOptionMenu(
            mascot_row,
            values=["(Pilih Aktor Talent Bank)"],
            width=165,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#111827",
            button_color="#4F46E5",
        )
        self.mascot_actor_option.pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            mascot_row,
            text="PNG...",
            width=56,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._on_pick_custom_mascot,
        ).pack(side="right")

        # Skill 3: Export Before/After Split-Screen Showcase 9:16
        self.export_split_screen_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            opts,
            text="Export Split-Screen Showcase 9:16 (Atas: Gambar Diam • Bawah: Jadinya)",
            variable=self.export_split_screen_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#C4B5FD",
        ).grid(row=7, column=0, sticky="w", padx=12, pady=(4, 8))

        wm_row = ctk.CTkFrame(opts, fg_color="transparent")
        wm_row.grid(row=8, column=0, sticky="ew", padx=12, pady=(0, 12))
        wm_row.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(wm_row, text="Watermark Channel:", font=ctk.CTkFont(size=12)).grid(row=0, column=0, padx=(0, 8))
        self.watermark_entry = ctk.CTkEntry(wm_row, placeholder_text="Opsional, mis. @NamaChannelKamu", height=30)
        if self.config.channel_watermark:
            self.watermark_entry.insert(0, self.config.channel_watermark)
        self.watermark_entry.grid(row=0, column=1, sticky="ew")

        self.render_final_btn = ctk.CTkButton(
            left,
            text="Render Final Video (FFmpeg)",
            height=42,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            command=self._on_render_final_video,
        )
        self.render_final_btn.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 12))
        self._action_buttons.append(self.render_final_btn)

        # Output Result Card
        self.output_card = ctk.CTkFrame(left, fg_color="#0F172A", corner_radius=10, border_width=1, border_color="#374151")
        self.output_card.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 14))
        self.output_card.grid_columnconfigure(0, weight=1)

        self.output_result_lbl = ctk.CTkLabel(
            self.output_card,
            text="Hasil video final akan muncul di sini setelah render FFmpeg selesai.",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
            justify="left",
            anchor="w",
        )
        self.output_result_lbl.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 8))

        out_btns = ctk.CTkFrame(self.output_card, fg_color="transparent")
        out_btns.grid(row=1, column=0, sticky="w", padx=12, pady=(0, 12))

        self.play_final_btn = ctk.CTkButton(
            out_btns,
            text="Putar Utama",
            width=112,
            height=34,
            fg_color="#4F46E5",
            hover_color="#4338CA",
            state="disabled",
            command=self._on_play_final_video,
        )
        self.play_final_btn.pack(side="left", padx=(0, 5))

        self.play_secondary_btn = ctk.CTkButton(
            out_btns,
            text="Dual-Format",
            width=108,
            height=34,
            fg_color="#0284C7",
            hover_color="#0369A1",
            state="disabled",
            command=self._on_play_secondary_video,
        )
        self.play_secondary_btn.pack(side="left", padx=(0, 5))

        self.play_split_btn = ctk.CTkButton(
            out_btns,
            text="Split-Screen",
            width=106,
            height=34,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            state="disabled",
            command=self._on_play_split_video,
        )
        self.play_split_btn.pack(side="left", padx=(0, 5))

        self.open_folder_btn = ctk.CTkButton(
            out_btns,
            text="Folder",
            width=76,
            height=34,
            fg_color="#374151",
            hover_color="#4B5563",
            state="disabled",
            command=self._on_open_project_folder,
        )
        self.open_folder_btn.pack(side="left")

        # RIGHT: Agent 4 — Auto Social Pack, Thumbnail 16:9 & 9:16 + AI Disclosure
        right = ctk.CTkScrollableFrame(frame, fg_color="#111827", corner_radius=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            right,
            text="Tahap 4B: Social Media Pack & Thumbnail",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        ctk.CTkLabel(
            right,
            text="Auto-generate judul SEO YouTube, caption TikTok/IG/FB, hashtag, pinned comment & 2 thumbnail.",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 10))

        self.gen_social_pack_btn = ctk.CTkButton(
            right,
            text="Generate Social Pack & Thumbnail (IG/TikTok/FB/YT)",
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            command=self._on_generate_social_pack,
        )
        self.gen_social_pack_btn.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 10))
        self._action_buttons.append(self.gen_social_pack_btn)

        # Thumbnail Preview
        self.social_thumb_lbl = ctk.CTkLabel(
            right,
            text="Preview Thumbnail YouTube (16:9) akan muncul di sini",
            width=360,
            height=202,
            fg_color="#0F172A",
            corner_radius=10,
            text_color="#6B7280",
        )
        self.social_thumb_lbl.grid(row=3, column=0, padx=16, pady=(0, 8))

        # 1-Click Copy Buttons
        copy_bar = ctk.CTkFrame(right, fg_color="transparent")
        copy_bar.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.copy_yt_btn = ctk.CTkButton(
            copy_bar,
            text="Copy YouTube",
            width=112,
            height=30,
            fg_color="#B91C1C",
            hover_color="#991B1B",
            state="disabled",
            command=lambda: self._copy_social_field("youtube"),
        )
        self.copy_yt_btn.pack(side="left", padx=(0, 6))

        self.copy_reels_btn = ctk.CTkButton(
            copy_bar,
            text="Copy TikTok/IG/FB",
            width=136,
            height=30,
            fg_color="#DB2777",
            hover_color="#BE185D",
            state="disabled",
            command=lambda: self._copy_social_field("reels"),
        )
        self.copy_reels_btn.pack(side="left", padx=(0, 6))

        self.copy_tags_btn = ctk.CTkButton(
            copy_bar,
            text="Copy Hashtags",
            width=112,
            height=30,
            fg_color="#374151",
            hover_color="#4B5563",
            state="disabled",
            command=lambda: self._copy_social_field("hashtags"),
        )
        self.copy_tags_btn.pack(side="left", padx=(0, 6))

        self.open_thumb_btn = ctk.CTkButton(
            copy_bar,
            text="Buka Cover",
            width=96,
            height=30,
            fg_color="#0284C7",
            hover_color="#0369A1",
            state="disabled",
            command=self._on_open_thumbnail,
        )
        self.open_thumb_btn.pack(side="left")

        self.social_pack_box = ctk.CTkTextbox(right, height=175, corner_radius=8, font=ctk.CTkFont(size=12))
        self.social_pack_box.insert(
            "1.0",
            "Klik 'Generate Social Pack & Thumbnail' untuk membuat judul SEO, caption, hashtag, dan thumbnail siap upload.",
        )
        self.social_pack_box.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 10))

        # AI Disclosure Compliance Reminder
        ai_banner = ctk.CTkFrame(right, fg_color="#451A03", corner_radius=8, border_width=1, border_color="#D97706")
        ai_banner.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 14))
        ctk.CTkLabel(
            ai_banner,
            text=(
                "PENGINGAT KEBIJAKAN PLATFORM (ANTI-SHADOWBAN):\n"
                "Aktifkan centang 'AI-generated / Altered content' saat upload ke TikTok, Instagram Reels, "
                "Facebook, dan YouTube Studio untuk konten aktor realistis."
            ),
            font=ctk.CTkFont(size=11),
            text_color="#FDE68A",
            justify="left",
            wraplength=460,
            anchor="w",
        ).pack(fill="x", padx=12, pady=10)

        return frame

    # ------------------------------------------------------------------
    # Public Helpers & Navigation
    # ------------------------------------------------------------------

    def refresh_cast_picker(self) -> None:
        for widget in self.cast_picker_frame.winfo_children():
            widget.destroy()
        self._cast_thumb_refs.clear()

        previously_selected = {aid for aid, var in self._actor_checkbox_vars.items() if var.get()}
        self._actor_checkbox_vars.clear()

        actors = self.storage.list_actors()
        self._refresh_mascot_picker(actors)
        if not actors:
            empty_box = ctk.CTkFrame(self.cast_picker_frame, fg_color="transparent")
            empty_box.pack(fill="x", padx=10, pady=12)
            ctk.CTkLabel(
                empty_box,
                text="Talent Bank masih kosong. Muat aktor contoh atau buat aktor dulu.",
                text_color="#FBBF24",
                font=ctk.CTkFont(size=12),
            ).pack(anchor="w")
            ctk.CTkButton(
                empty_box,
                text="Muat 3 Aktor Contoh Sekarang",
                width=200,
                height=30,
                fg_color="#4F46E5",
                hover_color="#4338CA",
                command=self._quick_seed_actors,
            ).pack(anchor="w", pady=(8, 0))
            return

        for idx, actor in enumerate(actors):
            default_checked = (actor.actor_id in previously_selected) if previously_selected else (idx < 2)
            var = ctk.BooleanVar(value=default_checked)
            self._actor_checkbox_vars[actor.actor_id] = var

            row = ctk.CTkFrame(self.cast_picker_frame, fg_color="#1F2937", corner_radius=8)
            row.pack(fill="x", padx=8, pady=4)

            front_path = self.storage.get_actor_front_path(actor.actor_id)
            if front_path.exists():
                try:
                    with Image.open(front_path) as im:
                        fitted = ImageOps.fit(im.convert("RGB"), (34, 34), Image.Resampling.LANCZOS)
                        cimg = ctk.CTkImage(light_image=fitted, dark_image=fitted, size=(34, 34))
                        self._cast_thumb_refs.append(cimg)
                        ctk.CTkLabel(row, image=cimg, text="").pack(side="left", padx=(8, 6), pady=6)
                except Exception:
                    pass

            ctk.CTkCheckBox(
                row,
                text=f"{actor.name}  ({actor.role_archetype} • Voice: {actor.voice_id})",
                variable=var,
                font=ctk.CTkFont(size=12),
            ).pack(side="left", padx=4, pady=6)

    def _refresh_mascot_picker(self, actors: list) -> None:
        self._mascot_actors_by_label = {f"{a.name} ({a.actor_id})": a.actor_id for a in actors}
        values = list(self._mascot_actors_by_label.keys())
        if self._custom_mascot_path and self._custom_mascot_path.exists():
            values.insert(0, f"PNG: {self._custom_mascot_path.name}")
        if not values:
            values = ["(Belum ada aktor)"]
        current = self.mascot_actor_option.get()
        self.mascot_actor_option.configure(values=values)
        if current not in values:
            self.mascot_actor_option.set(values[0])

    # ------------------------------------------------------------------
    # Theme Presets (Tema Tersimpan & Auto-Generate Prompt)
    # ------------------------------------------------------------------

    def refresh_theme_selector(self, select_theme_id: Optional[str] = None, apply_selected: bool = False) -> None:
        themes = self.storage.list_themes()
        self._themes_by_name = {t.name: t for t in themes}
        names = list(self._themes_by_name.keys()) or ["Drama AI"]
        self.theme_option.configure(values=names)

        chosen: Optional[ThemePreset] = None
        if select_theme_id:
            chosen = next((t for t in themes if t.theme_id == select_theme_id), None)
        if chosen is None and self.selected_theme:
            chosen = next((t for t in themes if t.theme_id == self.selected_theme.theme_id), None)
        if chosen is None and themes:
            chosen = next((t for t in themes if t.theme_id == "presenter_ai"), themes[0])

        if chosen:
            self.theme_option.set(chosen.name)
            self.selected_theme = chosen
            self.delete_theme_btn.configure(state="disabled" if chosen.is_builtin else "normal")
            if apply_selected:
                self._apply_theme_preset(chosen)

    def _on_select_theme_by_name(self, theme_name: str) -> None:
        theme = self._themes_by_name.get(theme_name)
        if not theme:
            return
        self.selected_theme = theme
        self._apply_theme_preset(theme)
        self._append_log(f"Tema aktif diganti ke '{theme.name}' ({theme.aspect_ratio}, {theme.default_num_scenes} scene).")

    def _on_select_visual_style(self, selected_label: str) -> None:
        matched_key = next(
            (k for k, info in VISUAL_STYLE_PRESETS.items() if info["label"] == selected_label),
            "realistic_human",
        )
        self.selected_visual_style_preset = matched_key
        preset = VISUAL_STYLE_PRESETS[matched_key]
        self.visual_style_entry.delete(0, "end")
        self.visual_style_entry.insert(0, preset["prompt"])
        self._append_log(f"Style visual dipilih: {preset['label']}.")

    def _apply_theme_preset(self, theme: ThemePreset) -> None:
        tag = "Bawaan" if theme.is_builtin else "Kustom"
        self.theme_desc_lbl.configure(
            text=f"[{tag} • {theme.aspect_ratio} • {theme.default_num_scenes} Scene] {theme.description}"
        )
        self.delete_theme_btn.configure(state="disabled" if theme.is_builtin else "normal")

        self.series_title_entry.delete(0, "end")
        self.series_title_entry.insert(0, theme.default_series_title)
        self.ep_title_entry.delete(0, "end")
        self.genre_combo.set(theme.genre)
        self.aspect_option.set(theme.aspect_ratio)
        self.num_scenes_option.set(str(theme.default_num_scenes))

        # Pertahankan style 2D/Lego/Roblox bila user sudah memilihnya; untuk Realistis Manusia pakai visual_style tema
        if self.selected_visual_style_preset == "realistic_human":
            self.visual_style_entry.delete(0, "end")
            self.visual_style_entry.insert(0, theme.visual_style)
        else:
            preset = VISUAL_STYLE_PRESETS.get(self.selected_visual_style_preset, VISUAL_STYLE_PRESETS["realistic_human"])
            self.visual_style_entry.delete(0, "end")
            self.visual_style_entry.insert(0, preset["prompt"])

        self.idea_box.delete("1.0", "end")
        self.idea_box.insert("1.0", theme.default_idea)

        self.showrunner_instr_box.delete("1.0", "end")
        self.showrunner_instr_box.insert("1.0", theme.showrunner_instruction)

        self.director_instr_box.delete("1.0", "end")
        self.director_instr_box.insert("1.0", theme.director_instruction)

    def _on_auto_generate_theme_prompt(self) -> None:
        theme = self.selected_theme
        if not theme:
            messagebox.showwarning("Tema Belum Dipilih", "Pilih salah satu tema tersimpan terlebih dahulu.")
            return

        selected_ids = [aid for aid, var in self._actor_checkbox_vars.items() if var.get()]
        actors = [a for a in self.storage.list_actors() if a.actor_id in set(selected_ids)]
        use_mock = self.get_mock_mode()

        def task() -> dict[str, str]:
            self._set_progress(0.35, f"Auto-generating ide & prompt untuk tema '{theme.name}'...")
            result = self.showrunner.auto_generate_prompt_for_theme(
                theme=theme,
                actors=actors,
                mock_mode=use_mock,
                log_cb=self._append_log,
            )
            self._set_progress(1.0, f"Ide & prompt tema '{theme.name}' siap dipakai!")
            return result

        def done(result: object) -> None:
            data = result  # type: ignore[assignment]
            self.ep_title_entry.delete(0, "end")
            self.ep_title_entry.insert(0, data.get("episode_title", ""))

            self.idea_box.delete("1.0", "end")
            self.idea_box.insert("1.0", data.get("idea", ""))

            if data.get("visual_style") and self.selected_visual_style_preset == "realistic_human":
                self.visual_style_entry.delete(0, "end")
                self.visual_style_entry.insert(0, data["visual_style"])

            if data.get("showrunner_instruction"):
                self.showrunner_instr_box.delete("1.0", "end")
                self.showrunner_instr_box.insert("1.0", data["showrunner_instruction"])

            if data.get("director_instruction"):
                self.director_instr_box.delete("1.0", "end")
                self.director_instr_box.insert("1.0", data["director_instruction"])

        self._run_background(task, done, process_name="Auto-Generate Ide & Prompt")

    def _on_save_custom_theme(self) -> None:
        dialog = ctk.CTkInputDialog(
            text="Masukkan nama tema baru yang ingin disimpan (mis. Podcast AI / Berita Olahraga AI):",
            title="Simpan Tema Baru",
        )
        raw_name = dialog.get_input()
        if not raw_name or not raw_name.strip():
            return

        name = raw_name.strip()
        theme_id = slugify_id(name, fallback="tema_kustom")
        existing = self.storage.get_theme(theme_id)
        if existing and existing.is_builtin:
            theme_id = f"{theme_id}_custom"

        try:
            num_scenes = int(self.num_scenes_option.get() or "3")
        except ValueError:
            num_scenes = 3

        aspect = self.aspect_option.get()
        if aspect not in ("16:9", "9:16"):
            aspect = "16:9"

        preset = ThemePreset(
            theme_id=theme_id,
            name=name,
            description=f"Tema kustom tersimpan ({self.genre_combo.get().strip() or 'Umum'}).",
            default_series_title=self.series_title_entry.get().strip() or name,
            genre=self.genre_combo.get().strip() or "Drama",
            visual_style=self.visual_style_entry.get().strip() or "Cinematic 4K realistic photography",
            aspect_ratio=aspect,  # type: ignore[arg-type]
            default_num_scenes=max(2, min(10, num_scenes)),
            default_idea=self.idea_box.get("1.0", "end").strip(),
            showrunner_instruction=self.showrunner_instr_box.get("1.0", "end").strip(),
            director_instruction=self.director_instr_box.get("1.0", "end").strip(),
            is_builtin=False,
        )
        saved = self.storage.save_theme(preset)
        self.refresh_theme_selector(select_theme_id=saved.theme_id, apply_selected=False)
        self.theme_desc_lbl.configure(
            text=f"[Kustom • {saved.aspect_ratio} • {saved.default_num_scenes} Scene] {saved.description}"
        )
        self._append_log(f"Tema baru '{saved.name}' tersimpan permanen di database.db.")

    def _on_delete_custom_theme(self) -> None:
        if not self.selected_theme or self.selected_theme.is_builtin:
            return
        ok = messagebox.askyesno(
            "Hapus Tema Kustom",
            f"Hapus tema kustom '{self.selected_theme.name}' dari database?",
        )
        if not ok:
            return
        deleted_name = self.selected_theme.name
        self.storage.delete_theme(self.selected_theme.theme_id)
        self.selected_theme = None
        self.refresh_theme_selector(apply_selected=True)
        self._append_log(f"Tema kustom '{deleted_name}' dihapus.")

    def load_existing_project(self, project_slug: str) -> None:
        script = self.storage.load_episode_script(project_slug)
        if not script:
            messagebox.showerror("Proyek Tidak Ditemukan", f"File script.json tidak ditemukan untuk '{project_slug}'.")
            return
        self.current_script = script
        self.refresh_theme_selector(select_theme_id=script.theme_id, apply_selected=False)
        self.series_title_entry.delete(0, "end")
        self.series_title_entry.insert(0, script.series_title)
        self.ep_num_entry.delete(0, "end")
        self.ep_num_entry.insert(0, str(script.episode_number))
        self.ep_title_entry.delete(0, "end")
        self.ep_title_entry.insert(0, script.episode_title)
        self.genre_combo.set(script.genre)
        self.aspect_option.set(script.aspect_ratio)
        self.num_scenes_option.set(str(len(script.scenes)))
        preset_key = script.visual_style_preset if script.visual_style_preset in VISUAL_STYLE_PRESETS else "realistic_human"
        self.selected_visual_style_preset = preset_key
        self.visual_style_preset_seg.set(VISUAL_STYLE_PRESETS[preset_key]["label"])
        mm = getattr(script, "motion_mode", "ai_video")
        if mm == "cozy_procedural":
            self.motion_mode_option.set("0-Token Animasi Cozy (Three.js Prosedural)")
        elif mm == "puppet_2d":
            self.motion_mode_option.set("0-Token Puppet (Mulut/Tangan + BG Reuse)")
        elif mm == "local_25d_motion":
            self.motion_mode_option.set("0-Token 2.5D Parallax")
        else:
            self.motion_mode_option.set("AI Video Omni")
        self.visual_style_entry.delete(0, "end")
        self.visual_style_entry.insert(0, script.visual_style)
        if script.director_instruction:
            self.director_instr_box.delete("1.0", "end")
            self.director_instr_box.insert("1.0", script.director_instruction)

        self.refresh_cast_picker()
        selected_set = set(script.selected_actor_ids)
        for aid, var in self._actor_checkbox_vars.items():
            var.set(aid in selected_set)

        self._refresh_all_stage_views()
        target_stage = {
            "draft": 1,
            "script_ready": 1,
            "prompts_ready": 2,
            "assets_ready": 3,
            "rendered": 4,
        }.get(script.status, 1)
        self._switch_stage(target_stage)
        self._append_log(f"Memuat proyek '{script.project_slug}' (status: {script.status}).")

    def _quick_seed_actors(self) -> None:
        self.storage.seed_sample_actors()
        self.refresh_cast_picker()
        self._append_log("3 aktor contoh berhasil ditambahkan ke Talent Bank permanen.")
        if self.on_projects_changed:
            self.on_projects_changed()

    def _reset_new_episode(self) -> None:
        if self._is_busy:
            return
        self.current_script = None
        self._final_video_path = None
        self._secondary_video_path = None
        self._split_screen_video_path = None
        self.project_subtitle_lbl.configure(
            text="Proyek baru siap dimulai. Isi ide cerita dan pilih aktor permanen dari Talent Bank."
        )
        self._refresh_all_stage_views()
        self._switch_stage(1)

    def _switch_stage(self, stage: int) -> None:
        self.current_stage = stage
        self.stage_frames[stage].tkraise()
        for idx, btn in enumerate(self.stage_buttons, start=1):
            if idx == stage:
                btn.configure(fg_color="#4F46E5", hover_color="#4338CA", text_color="#FFFFFF")
            else:
                btn.configure(fg_color="#1F2937", hover_color="#374151", text_color="#D1D5DB")

    # ------------------------------------------------------------------
    # Thread-Safe Background Execution & Logging
    # ------------------------------------------------------------------

    def _append_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {message}\n"

        def _write() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
            self.progress_status_lbl.configure(text=message)

        self.after(0, _write)

    def _set_progress(self, value: float, message: Optional[str] = None) -> None:
        def _upd() -> None:
            self.progress_bar.set(max(0.0, min(1.0, value)))
            if message:
                self.progress_status_lbl.configure(text=message)

        self.after(0, _upd)

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        state = "disabled" if busy else "normal"
        for btn in self._action_buttons:
            try:
                btn.configure(state=state)
            except Exception:
                pass
        if not busy:
            self._sync_gate_buttons()

    @staticmethod
    def _format_duration(seconds: float) -> str:
        if seconds < 60:
            return f"{seconds:.1f}s"
        mins, secs = divmod(seconds, 60)
        return f"{int(mins)}m {secs:.1f}s"

    def _run_background(
        self,
        task_fn: Callable[[], object],
        on_success: Callable[[object], None],
        process_name: str = "Proses",
    ) -> None:
        if self._is_busy:
            messagebox.showinfo("Sedang Memproses", "Tunggu proses agent/render saat ini selesai terlebih dahulu.")
            return
        self._set_busy(True)
        self.progress_bar.set(0.05)

        def worker() -> None:
            started = time.perf_counter()
            self._append_log(f"▶ Mulai: {process_name}...")
            try:
                result = task_fn()
                elapsed = self._format_duration(time.perf_counter() - started)
                self._append_log(f"⏱ Selesai: {process_name} ({elapsed})")
                self.after(0, lambda r=result: on_success(r))
            except Exception as exc:
                elapsed = self._format_duration(time.perf_counter() - started)
                err_msg = str(exc)
                self._append_log(f"⏱ Gagal: {process_name} ({elapsed}) — {err_msg}")
                self.after(0, lambda m=err_msg: messagebox.showerror("Pipeline Error", m))
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Stage Renderers
    # ------------------------------------------------------------------

    def _refresh_all_stage_views(self) -> None:
        if self.current_script:
            s = self.current_script
            self.project_subtitle_lbl.configure(
                text=f"Proyek Aktif: {s.series_title} — Ep. {s.episode_number:02d}: {s.episode_title}  |  "
                f"Folder: projects/{s.project_slug}  |  Status: {s.status.upper()}"
            )
        self._render_stage1_scenes()
        self._render_stage2_prompts()
        self._render_stage3_assets()
        self._render_stage4_summary()
        self._sync_gate_buttons()

    def _sync_gate_buttons(self) -> None:
        has_script = self.current_script is not None
        has_prompts = bool(has_script and all(sc.image_prompt and sc.video_prompt for sc in self.current_script.scenes))
        has_any_frame = bool(
            has_script
            and any(sc.frame_path and Path(sc.frame_path).exists() for sc in self.current_script.scenes)
        )

        self.save_script_edits_btn.configure(state="normal" if has_script else "disabled")
        self.approve_stage1_btn.configure(state="normal" if has_script else "disabled")
        self.run_director_btn.configure(state="normal" if has_script else "disabled")
        self.save_prompts_btn.configure(state="normal" if has_prompts else "disabled")
        self.approve_stage2_btn.configure(state="normal" if has_prompts else "disabled")
        self.gen_frames_btn.configure(state="normal" if has_prompts else "disabled")
        self.run_critic_btn.configure(state="normal" if has_any_frame else "disabled")
        self.gen_clips_btn.configure(state="normal" if has_prompts else "disabled")
        self.gen_all_assets_btn.configure(state="normal" if has_prompts else "disabled")
        self.gen_social_pack_btn.configure(state="normal" if has_script else "disabled")

        pdir = self.storage.project_dir(self.current_script.project_slug) if self.current_script else None
        final_file = (pdir / "final_output.mp4") if pdir else None
        has_final = bool(final_file and final_file.exists())
        self._final_video_path = final_file if has_final else None
        self.play_final_btn.configure(state="normal" if has_final else "disabled")

        sec_file: Optional[Path] = None
        if pdir:
            for cand in (pdir / "final_vertical_9x16.mp4", pdir / "final_youtube_16x9.mp4"):
                if cand.exists():
                    sec_file = cand
                    break
        self._secondary_video_path = sec_file
        self.play_secondary_btn.configure(state="normal" if sec_file else "disabled")

        split_file = (pdir / "final_split_showcase.mp4") if pdir else None
        has_split = bool(split_file and split_file.exists())
        self._split_screen_video_path = split_file if has_split else None
        self.play_split_btn.configure(state="normal" if has_split else "disabled")

        self.open_folder_btn.configure(state="normal" if has_script else "disabled")

        has_pack = self._current_social_pack is not None
        for btn in (self.copy_yt_btn, self.copy_reels_btn, self.copy_tags_btn, self.open_thumb_btn):
            btn.configure(state="normal" if has_pack else "disabled")

    def _render_stage1_scenes(self) -> None:
        for child in self.stage1_scenes_scroll.winfo_children():
            child.destroy()
        self._stage1_scene_widgets.clear()

        if not self.current_script:
            self.script_summary_lbl.configure(text="Jalankan Showrunner untuk melihat pembagian scene.")
            ctk.CTkLabel(
                self.stage1_scenes_scroll,
                text="Naskah episode (script.json) akan tampil di sini untuk direview & di-approve.",
                text_color="#6B7280",
            ).pack(pady=50)
            return

        s = self.current_script
        self.script_summary_lbl.configure(
            text=f"[{s.theme_name}] {s.episode_title}  •  {len(s.scenes)} Scene  •  Estimasi ~{s.total_estimated_duration}s"
        )

        for scene in s.scenes:
            card = ctk.CTkFrame(self.stage1_scenes_scroll, fg_color="#1F2937", corner_radius=8)
            card.pack(fill="x", padx=8, pady=6)
            card.grid_columnconfigure(0, weight=1)

            hdr = ctk.CTkFrame(card, fg_color="transparent")
            hdr.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
            hdr.grid_columnconfigure(0, weight=1)

            title_entry = ctk.CTkEntry(hdr, height=28, font=ctk.CTkFont(size=13, weight="bold"))
            title_entry.insert(0, scene.title)
            title_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

            ctk.CTkLabel(hdr, text=f"S{scene.scene_number:02d} Dur(s):", font=ctk.CTkFont(size=11)).grid(
                row=0, column=1, padx=(0, 4)
            )
            dur_entry = ctk.CTkEntry(hdr, width=42, height=28)
            dur_entry.insert(0, str(scene.duration_seconds))
            dur_entry.grid(row=0, column=2, padx=(0, 8))

            audio_mode_menu = ctk.CTkOptionMenu(
                hdr,
                values=["TTS Voiceover", "Native Lip-Sync"],
                width=132,
                height=28,
                font=ctk.CTkFont(size=11),
                fg_color="#312E81",
                button_color="#4F46E5",
            )
            audio_mode_menu.set("Native Lip-Sync" if scene.audio_mode == "native_video_audio" else "TTS Voiceover")
            audio_mode_menu.grid(row=0, column=3)

            meta = f"Lokasi: {scene.location} ({scene.time_of_day})  •  Cast: {', '.join(scene.cast_actor_ids)}"
            ctk.CTkLabel(card, text=meta, font=ctk.CTkFont(size=11), text_color="#93C5FD", anchor="w").grid(
                row=1, column=0, sticky="ew", padx=10, pady=(0, 4)
            )

            ctk.CTkLabel(card, text="Deskripsi Aksi:", font=ctk.CTkFont(size=11, weight="bold"), anchor="w").grid(
                row=2, column=0, sticky="w", padx=10
            )
            action_box = ctk.CTkTextbox(card, height=56, corner_radius=6)
            action_box.insert("1.0", scene.action_description)
            action_box.grid(row=3, column=0, sticky="ew", padx=10, pady=(2, 6))

            ctk.CTkLabel(card, text="Dialog Utama:", font=ctk.CTkFont(size=11, weight="bold"), anchor="w").grid(
                row=4, column=0, sticky="w", padx=10
            )
            dialogue_entry = ctk.CTkEntry(card, height=30)
            dialogue_entry.insert(0, scene.spoken_text())
            dialogue_entry.grid(row=5, column=0, sticky="ew", padx=10, pady=(2, 10))

            self._stage1_scene_widgets.append(
                {
                    "scene_number": scene.scene_number,
                    "title": title_entry,
                    "duration": dur_entry,
                    "audio_mode": audio_mode_menu,
                    "action": action_box,
                    "dialogue": dialogue_entry,
                }
            )

    def _render_stage2_prompts(self) -> None:
        for child in self.stage2_prompts_scroll.winfo_children():
            child.destroy()
        self._stage2_prompt_widgets.clear()
        self._stage2_thumb_refs.clear()

        if not self.current_script:
            ctk.CTkLabel(
                self.stage2_prompts_scroll,
                text="Selesaikan Tahap 1 (Showrunner) terlebih dahulu.",
                text_color="#6B7280",
            ).pack(pady=50)
            return

        actor_map = self.storage.get_actor_map()
        for scene in self.current_script.scenes:
            card = ctk.CTkFrame(self.stage2_prompts_scroll, fg_color="#1F2937", corner_radius=10)
            card.pack(fill="x", padx=10, pady=8)
            card.grid_columnconfigure(0, weight=1)

            top = ctk.CTkFrame(card, fg_color="transparent")
            top.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 4))
            ctk.CTkLabel(
                top,
                text=f"Scene {scene.scene_number:02d} — {scene.title} ({scene.duration_seconds}s)",
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color="#F9FAFB",
            ).pack(side="left")

            # Injected Actor Badges + Thumbnails
            ref_strip = ctk.CTkFrame(card, fg_color="#111827", corner_radius=8)
            ref_strip.grid(row=1, column=0, sticky="ew", padx=12, pady=(2, 8))
            ctk.CTkLabel(
                ref_strip,
                text="Aktor Terinjeksi:",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#FDE68A",
            ).pack(side="left", padx=(10, 8), pady=6)
            for aid in scene.cast_actor_ids:
                actor = actor_map.get(aid)
                if not actor:
                    continue
                front_p = self.storage.get_actor_front_path(aid)
                if front_p.exists():
                    try:
                        with Image.open(front_p) as im:
                            fit = ImageOps.fit(im.convert("RGB"), (28, 28), Image.Resampling.LANCZOS)
                            cimg = ctk.CTkImage(light_image=fit, dark_image=fit, size=(28, 28))
                            self._stage2_thumb_refs.append(cimg)
                            ctk.CTkLabel(ref_strip, image=cimg, text="").pack(side="left", padx=(0, 4), pady=4)
                    except Exception:
                        pass
                ctk.CTkLabel(
                    ref_strip,
                    text=f"{actor.name} (Voice: {actor.voice_id})",
                    fg_color="#312E81",
                    text_color="#E0E7FF",
                    corner_radius=6,
                    padx=8,
                    pady=2,
                    font=ctk.CTkFont(size=11),
                ).pack(side="left", padx=(0, 10), pady=4)

            ctk.CTkLabel(card, text="Image Prompt (First-Frame + Visual Anchor):", font=ctk.CTkFont(size=11, weight="bold")).grid(
                row=2, column=0, sticky="w", padx=12
            )
            img_box = ctk.CTkTextbox(card, height=78, corner_radius=6)
            img_box.insert("1.0", scene.image_prompt or "(Klik 'Jalankan Agent 2: Director' untuk menyusun prompt)")
            img_box.grid(row=3, column=0, sticky="ew", padx=12, pady=(2, 6))

            ctk.CTkLabel(card, text="Video Prompt (I2V Gemini Omni 1.2 Flash):", font=ctk.CTkFont(size=11, weight="bold")).grid(
                row=4, column=0, sticky="w", padx=12
            )
            vid_box = ctk.CTkTextbox(card, height=72, corner_radius=6)
            vid_box.insert("1.0", scene.video_prompt or "(Belum disusun)")
            vid_box.grid(row=5, column=0, sticky="ew", padx=12, pady=(2, 6))

            ctk.CTkLabel(card, text="TTS Script (Dialog Suara):", font=ctk.CTkFont(size=11, weight="bold")).grid(
                row=6, column=0, sticky="w", padx=12
            )
            tts_entry = ctk.CTkEntry(card, height=30)
            tts_entry.insert(0, scene.tts_script or scene.spoken_text())
            tts_entry.grid(row=7, column=0, sticky="ew", padx=12, pady=(2, 12))

            self._stage2_prompt_widgets.append(
                {
                    "scene_number": scene.scene_number,
                    "image_prompt": img_box,
                    "video_prompt": vid_box,
                    "tts_script": tts_entry,
                }
            )

    def _render_stage3_assets(self) -> None:
        for child in self.stage3_assets_scroll.winfo_children():
            child.destroy()
        self._stage3_thumb_refs.clear()
        self._stage3_approve_vars.clear()

        if not self.current_script:
            ctk.CTkLabel(
                self.stage3_assets_scroll,
                text="Selesaikan Tahap 2 (Director) terlebih dahulu.",
                text_color="#6B7280",
            ).pack(pady=50)
            return

        for scene in self.current_script.scenes:
            card = ctk.CTkFrame(self.stage3_assets_scroll, fg_color="#1F2937", corner_radius=10)
            card.pack(fill="x", padx=10, pady=8)
            card.grid_columnconfigure(1, weight=1)

            # Frame Preview Thumbnail (Pillow)
            preview_size = (224, 126) if self.current_script.aspect_ratio == "16:9" else (112, 198)
            preview_lbl = ctk.CTkLabel(
                card,
                text="Belum ada\nFirst-Frame",
                width=preview_size[0],
                height=preview_size[1],
                fg_color="#111827",
                corner_radius=8,
                text_color="#6B7280",
            )
            if scene.frame_path and Path(scene.frame_path).exists():
                try:
                    with Image.open(scene.frame_path) as im:
                        fit = ImageOps.fit(im.convert("RGB"), preview_size, Image.Resampling.LANCZOS)
                        cimg = ctk.CTkImage(light_image=fit, dark_image=fit, size=preview_size)
                        self._stage3_thumb_refs.append(cimg)
                        preview_lbl.configure(image=cimg, text="")
                except Exception:
                    pass
            preview_lbl.grid(row=0, column=0, rowspan=3, padx=12, pady=12)

            # Info & Asset Status Badges
            has_frame = bool(scene.frame_path and Path(scene.frame_path).exists())
            has_clip = bool(scene.clip_path and Path(scene.clip_path).exists())
            has_audio = bool(scene.audio_path and Path(scene.audio_path).exists())

            ctk.CTkLabel(
                card,
                text=f"Scene {scene.scene_number:02d}: {scene.title} ({scene.duration_seconds}s)",
                font=ctk.CTkFont(size=14, weight="bold"),
                anchor="w",
            ).grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=(12, 2))

            badge_row = ctk.CTkFrame(card, fg_color="transparent")
            badge_row.grid(row=1, column=1, sticky="w", pady=4)
            for label, ok in [("First-Frame", has_frame), ("Klip Video I2V", has_clip), ("Audio TTS", has_audio)]:
                ctk.CTkLabel(
                    badge_row,
                    text=f"{'✓' if ok else '○'} {label}",
                    fg_color="#065F46" if ok else "#374151",
                    text_color="#A7F3D0" if ok else "#9CA3AF",
                    corner_radius=6,
                    padx=8,
                    pady=2,
                    font=ctk.CTkFont(size=11, weight="bold"),
                ).pack(side="left", padx=(0, 6))

            if scene.qc_score is not None:
                qc_ok = scene.qc_score >= 4
                ctk.CTkLabel(
                    badge_row,
                    text=f"{'★' if qc_ok else '⚠'} QC {scene.qc_score}/5 {'PASS' if qc_ok else 'CEK'}",
                    fg_color="#065F46" if qc_ok else "#92400E",
                    text_color="#FDE68A" if qc_ok else "#FEF3C7",
                    corner_radius=6,
                    padx=8,
                    pady=2,
                    font=ctk.CTkFont(size=11, weight="bold"),
                ).pack(side="left", padx=(0, 6))

            dialog_and_qc = f"Dialog: {scene.subtitle_text() or '(Tanpa dialog)'}"
            if scene.qc_notes:
                dialog_and_qc += f"\nCritic QC: {scene.qc_notes}"

            ctk.CTkLabel(
                card,
                text=dialog_and_qc,
                font=ctk.CTkFont(size=11),
                text_color="#D1D5DB",
                anchor="w",
                wraplength=460,
                justify="left",
            ).grid(row=2, column=1, sticky="nw", padx=(0, 12), pady=(2, 10))

            # Per-Scene Controls & Approval
            ctrl = ctk.CTkFrame(card, fg_color="transparent")
            ctrl.grid(row=0, column=2, rowspan=3, sticky="ns", padx=12, pady=12)

            approve_var = ctk.BooleanVar(value=scene.approved)
            self._stage3_approve_vars[scene.scene_number] = approve_var
            ctk.CTkCheckBox(
                ctrl,
                text="Approve Scene",
                variable=approve_var,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda sn=scene.scene_number, v=approve_var: self._toggle_scene_approved(sn, v.get()),
            ).pack(anchor="w", pady=(0, 8))

            ctk.CTkButton(
                ctrl,
                text="Regen Frame",
                width=128,
                height=28,
                fg_color="#0284C7",
                hover_color="#0369A1",
                command=lambda sn=scene.scene_number: self._on_regen_single_frame(sn),
            ).pack(pady=3)

            ctk.CTkButton(
                ctrl,
                text="Regen Klip & TTS",
                width=128,
                height=28,
                fg_color="#4F46E5",
                hover_color="#4338CA",
                command=lambda sn=scene.scene_number: self._on_regen_single_clip_audio(sn),
            ).pack(pady=3)

            ctk.CTkButton(
                ctrl,
                text="Putar Klip",
                width=128,
                height=28,
                fg_color="#374151",
                hover_color="#4B5563",
                state="normal" if has_clip else "disabled",
                command=lambda p=scene.clip_path: self._open_media_file(p),
            ).pack(pady=3)

    def _render_stage4_summary(self) -> None:
        if not self.current_script:
            self._current_social_pack = None
            self.assembly_info_lbl.configure(text="Belum ada episode aktif yang siap dirakit.")
            self.output_result_lbl.configure(
                text="Hasil video final akan muncul di sini setelah proses render FFmpeg selesai.", text_color="#9CA3AF"
            )
            self._render_social_pack_view(None)
            return

        s = self.current_script
        pdir = self.storage.project_dir(s.project_slug)
        ready_clips = sum(1 for sc in s.scenes if sc.clip_path and Path(sc.clip_path).exists())
        ready_audio = sum(
            1
            for sc in s.scenes
            if (sc.audio_path and Path(sc.audio_path).exists()) or sc.audio_mode == "native_video_audio"
        )
        approved_cnt = sum(1 for sc in s.scenes if sc.approved)

        style_label = VISUAL_STYLE_PRESETS.get(s.visual_style_preset, {}).get("label", s.visual_style_preset)
        self.assembly_info_lbl.configure(
            text=(
                f"Serial: {s.series_title} — Ep. {s.episode_number:02d}: {s.episode_title} [{s.theme_name} • {style_label}]\n"
                f"Output: projects/{s.project_slug}/final_output.mp4\n"
                f"Rasio Utama: {s.aspect_ratio}  •  Klip: {ready_clips}/{len(s.scenes)}  •  "
                f"Audio: {ready_audio}/{len(s.scenes)}  •  Approved: {approved_cnt}/{len(s.scenes)}"
            )
        )

        final_file = pdir / "final_output.mp4"
        sec_file = next(
            (cand for cand in (pdir / "final_vertical_9x16.mp4", pdir / "final_youtube_16x9.mp4") if cand.exists()),
            None,
        )
        split_file = pdir / "final_split_showcase.mp4"
        self._secondary_video_path = sec_file
        self._split_screen_video_path = split_file if split_file.exists() else None

        if final_file.exists():
            size_mb = final_file.stat().st_size / (1024 * 1024)
            dur = self.video_editor.probe_duration(final_file)
            self._final_video_path = final_file
            extra_lines = ""
            if sec_file:
                extra_lines += f"\nDual-Format: {sec_file.name}"
            if self._split_screen_video_path:
                extra_lines += f"\nSplit-Screen 9:16: {self._split_screen_video_path.name}"
            self.output_result_lbl.configure(
                text=(
                    f"FINAL VIDEO SIAP UPLOAD!\n"
                    f"Utama ({s.aspect_ratio}): {final_file.name} ({dur:.1f}s • {size_mb:.2f} MB){extra_lines}"
                ),
                text_color="#34D399",
            )
        else:
            self._final_video_path = None
            self.output_result_lbl.configure(
                text="Klik 'Render Final Video (FFmpeg)' untuk menggabungkan klip, BGM ducking, -14 LUFS & ASS Safe-Zone.",
                text_color="#9CA3AF",
            )

        # Muat social_pack.json bila sudah tersedia
        loaded_pack = self.social_packager.load_social_pack(s.project_slug)
        self._current_social_pack = loaded_pack
        self._render_social_pack_view(loaded_pack)

    def _render_social_pack_view(self, pack: Optional[SocialMediaPack]) -> None:
        self.social_pack_box.delete("1.0", "end")
        if pack is None:
            self.social_thumb_lbl.configure(image=None)
            self._social_thumb_img = None
            self.social_thumb_lbl.configure(text="Preview Thumbnail YouTube (16:9) akan muncul di sini")
            self.social_pack_box.insert(
                "1.0",
                "Klik 'Generate Social Pack & Thumbnail' untuk membuat judul SEO, caption, hashtag, dan thumbnail siap upload.",
            )
            return

        if pack.thumbnail_16x9_path and Path(pack.thumbnail_16x9_path).exists():
            try:
                with Image.open(pack.thumbnail_16x9_path) as im:
                    fit = ImageOps.fit(im.convert("RGB"), (360, 202), Image.Resampling.LANCZOS)
                    cimg = ctk.CTkImage(light_image=fit, dark_image=fit, size=(360, 202))
                    self.social_thumb_lbl.configure(image=cimg, text="")
                    self._social_thumb_img = cimg
            except Exception:
                pass

        formatted = (
            f"HOOK 3 DETIK:\n{pack.hook_3s}\n\n"
            f"YOUTUBE TITLE:\n{pack.youtube_title}\n\n"
            f"TIKTOK CAPTION:\n{pack.tiktok_caption}\n\n"
            f"INSTAGRAM REELS CAPTION:\n{pack.instagram_caption}\n\n"
            f"FACEBOOK CAPTION:\n{pack.facebook_caption}\n\n"
            f"PINNED COMMENT:\n{pack.pinned_comment}\n\n"
            f"HASHTAGS:\n{' '.join(pack.hashtags)}\n\n"
            f"THUMBNAIL 16:9: {pack.thumbnail_16x9_path or '-'}\n"
            f"COVER 9:16: {pack.cover_9x16_path or '-'}"
        )
        self.social_pack_box.insert("1.0", formatted)

    # ------------------------------------------------------------------
    # Pipeline Actions (Executed in Background Threads)
    # ------------------------------------------------------------------

    def _on_run_showrunner(self) -> None:
        selected_ids = [aid for aid, var in self._actor_checkbox_vars.items() if var.get()]
        if not selected_ids:
            messagebox.showwarning("Aktor Belum Dipilih", "Pilih minimal 1 aktor permanen dari Talent Bank.")
            return
        actors = [a for a in self.storage.list_actors() if a.actor_id in set(selected_ids)]
        if not actors:
            messagebox.showwarning("Talent Bank Kosong", "Tambahkan aktor ke Talent Bank terlebih dahulu.")
            return

        series_title = self.series_title_entry.get().strip() or "Serial AI Studio"
        try:
            ep_num = max(1, int(self.ep_num_entry.get().strip() or "1"))
        except ValueError:
            ep_num = 1
        ep_title = self.ep_title_entry.get().strip()
        genre = self.genre_combo.get().strip() or "Drama"
        aspect = self.aspect_option.get() or "16:9"
        num_scenes = int(self.num_scenes_option.get() or "3")
        visual_style = self.visual_style_entry.get().strip()
        visual_style_preset = self.selected_visual_style_preset
        idea = self.idea_box.get("1.0", "end").strip()
        showrunner_instr = self.showrunner_instr_box.get("1.0", "end").strip()
        director_instr = self.director_instr_box.get("1.0", "end").strip()
        active_theme = self.selected_theme
        if not idea:
            messagebox.showwarning("Ide Kosong", "Masukkan ide cerita / premis episode terlebih dahulu.")
            return

        use_mock = self.get_mock_mode()

        def task() -> EpisodeScript:
            theme_label = active_theme.name if active_theme else "Drama AI"
            self._set_progress(0.25, f"Agent 1 (Showrunner | {theme_label}) sedang menyusun naskah...")
            script = self.showrunner.generate_script(
                series_title=series_title,
                episode_number=ep_num,
                episode_title=ep_title,
                idea=idea,
                genre=genre,
                visual_style=visual_style,
                visual_style_preset=visual_style_preset,
                aspect_ratio=aspect,
                num_scenes=num_scenes,
                actors=actors,
                theme=active_theme,
                showrunner_instruction=showrunner_instr,
                director_instruction=director_instr,
                mock_mode=use_mock,
                log_cb=self._append_log,
            )
            self._set_progress(1.0, "Agent 1 selesai! Silakan review & approve naskah.")
            return script

        def done(script: object) -> None:
            self.current_script = script  # type: ignore[assignment]
            self._refresh_all_stage_views()
            if self.on_projects_changed:
                self.on_projects_changed()

        self._run_background(task, done, process_name="Agent 1 (Showrunner)")

    def _save_stage1_edits(self) -> bool:
        if not self.current_script:
            return False
        by_num = {sc.scene_number: sc for sc in self.current_script.scenes}
        for item in self._stage1_scene_widgets:
            sc = by_num.get(item["scene_number"])
            if not sc:
                continue
            sc.title = item["title"].get().strip() or sc.title
            try:
                sc.duration_seconds = max(3, min(15, int(item["duration"].get().strip())))
            except ValueError:
                pass
            if "audio_mode" in item:
                sc.audio_mode = "native_video_audio" if item["audio_mode"].get() == "Native Lip-Sync" else "tts_voiceover"
            sc.action_description = item["action"].get("1.0", "end").strip() or sc.action_description
            dlg_text = item["dialogue"].get().strip()
            if dlg_text:
                if sc.dialogue:
                    sc.dialogue[0].text = dlg_text
                else:
                    speaker_id = sc.cast_actor_ids[0] if sc.cast_actor_ids else "narrator"
                    actor = self.storage.get_actor(speaker_id)
                    sc.dialogue = [
                        DialogueLine(
                            actor_id=speaker_id,
                            actor_name=actor.name if actor else "Narrator",
                            text=dlg_text,
                        )
                    ]
        self.storage.save_episode_script(self.current_script)
        self._append_log("Revisi naskah Tahap 1 tersimpan ke script.json.")
        return True

    def _approve_stage1_and_continue(self) -> None:
        if not self._save_stage1_edits():
            return
        self._switch_stage(2)
        self._on_run_director()

    def _on_run_director(self) -> None:
        if not self.current_script:
            messagebox.showwarning("Belum Ada Naskah", "Jalankan Agent 1 (Showrunner) terlebih dahulu.")
            return
        script = self.current_script
        use_mock = self.get_mock_mode()

        def task() -> EpisodeScript:
            self._set_progress(0.2, "Agent 2 (Director) menginjeksi visual_anchor Talent Bank...")
            actor_map = self.storage.get_actor_map()
            updated = self.director.build_prompts(
                script=script,
                actor_map=actor_map,
                mock_mode=use_mock,
                log_cb=self._append_log,
            )
            self._set_progress(1.0, "Agent 2 selesai! Review prompt lalu klik Approve.")
            return updated

        def done(updated: object) -> None:
            self.current_script = updated  # type: ignore[assignment]
            self._refresh_all_stage_views()
            if self.on_projects_changed:
                self.on_projects_changed()

        self._run_background(task, done, process_name="Agent 2 (Director)")

    def _save_stage2_edits(self) -> bool:
        if not self.current_script:
            return False
        by_num = {sc.scene_number: sc for sc in self.current_script.scenes}
        for item in self._stage2_prompt_widgets:
            sc = by_num.get(item["scene_number"])
            if not sc:
                continue
            sc.image_prompt = item["image_prompt"].get("1.0", "end").strip()
            sc.video_prompt = item["video_prompt"].get("1.0", "end").strip()
            sc.tts_script = item["tts_script"].get().strip()
        self.storage.save_episode_script(self.current_script)
        self._append_log("Revisi prompt Director tersimpan ke script.json.")
        return True

    def _approve_stage2_and_continue(self) -> None:
        if not self._save_stage2_edits():
            return
        self._switch_stage(3)

    def _on_generate_all_frames(self) -> None:
        if not self.current_script:
            return
        script = self.current_script
        use_mock = self.get_mock_mode()
        skip_existing = self.skip_existing_var.get()

        def task() -> EpisodeScript:
            actor_map = self.storage.get_actor_map()
            return self.producer.generate_all_frames(
                script=script,
                actor_map=actor_map,
                mock_mode=use_mock,
                skip_existing=skip_existing,
                progress_cb=lambda p, m: (self._set_progress(p, m), self._append_log(m)),
            )

        def done(updated: object) -> None:
            self.current_script = updated  # type: ignore[assignment]
            self._refresh_all_stage_views()

        self._run_background(task, done, process_name="Generate First-Frames")

    def _selected_motion_mode(self) -> str:
        val = self.motion_mode_option.get()
        if "Cozy" in val:
            return "cozy_procedural"
        if "Puppet" in val:
            return "puppet_2d"
        if "2.5D" in val:
            return "local_25d_motion"
        return "ai_video"

    def _selected_cam_preset(self) -> str:
        raw = self.cam_preset_option.get() if hasattr(self, "cam_preset_option") else "Kamera: auto"
        return raw.split(":", 1)[-1].strip() or "auto"

    def _on_open_threejs_preview(self) -> None:
        """Membuka Live Preview Three.js (2.5D Cutout Rig + camera-movement-presets) langsung memuat episode aktif."""
        import os
        import socket
        import subprocess
        import sys
        import webbrowser

        port = 8765
        cam = self._selected_cam_preset()
        url = f"http://127.0.0.1:{port}/?cam={cam}"
        script_path = self.config.base_dir / "web_studio.py"
        if not script_path.exists():
            self._append_log("ERROR: web_studio.py tidak ditemukan.")
            return

        # Jika ada episode aktif di Studio, ekspor langsung ke projects/_live_preview/_cozy_proj
        if self.current_script and self.current_script.scenes:
            try:
                from core.cozy_bridge import CozyProceduralEngine, map_actors_summary

                actor_map = self._actor_map()
                preview_dir = self.config.projects_dir / "_live_preview"
                CozyProceduralEngine(self.config).prepare_cozy_project(
                    script=self.current_script,
                    actor_map=actor_map,
                    project_dir=preview_dir,
                )
                mapping = map_actors_summary(self.current_script, actor_map, self.config.talent_bank_dir)
                total_sec = sum(s.duration_seconds for s in self.current_script.scenes)
                self._append_log(
                    f"[Preview 3D] {len(self.current_script.scenes)} scene (~{self._format_duration(total_sec)} / target 10:00), "
                    f"kamera={cam} | Aktor: "
                    + ", ".join(f"{m['name']} [{m['mode']}]" for m in mapping)
                )
                url = f"http://127.0.0.1:{port}/?project=_live_preview&cam={cam}"
            except Exception as exc:
                self._append_log(f"[Preview 3D] Gagal menyiapkan episode aktif: {exc}")

        def _is_listening() -> bool:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.35):
                    return True
            except OSError:
                return False

        if not _is_listening():
            env = dict(os.environ)
            env["NO_BROWSER"] = "1"
            env["STUDIO_PORT"] = str(port)
            kwargs: dict = {"cwd": str(self.config.base_dir), "env": env}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.Popen([sys.executable, str(script_path)], **kwargs)
            self._append_log("Menyalakan Live Preview Three.js di port 8765...")
            self.after(1200, lambda: webbrowser.open(url))
        else:
            webbrowser.open(url)
            self._append_log(f"Membuka Live Preview Three.js: {url}")

    def _on_generate_all_clips_audio(self) -> None:
        if not self.current_script:
            return
        script = self.current_script
        use_mock = self.get_mock_mode()
        skip_existing = self.skip_existing_var.get()
        motion_mode = self._selected_motion_mode()

        def task() -> EpisodeScript:
            actor_map = self.storage.get_actor_map()
            return self.producer.generate_all_clips_and_audio(
                script=script,
                actor_map=actor_map,
                mock_mode=use_mock,
                skip_existing=skip_existing,
                motion_mode=motion_mode,
                progress_cb=lambda p, m: (self._set_progress(p, m), self._append_log(m)),
            )

        def done(updated: object) -> None:
            self.current_script = updated  # type: ignore[assignment]
            self._refresh_all_stage_views()
            if self.on_projects_changed:
                self.on_projects_changed()

        self._run_background(task, done, process_name="Generate Clips & Audio")

    def _on_run_critic_qc(self) -> None:
        if not self.current_script:
            return
        script = self.current_script
        use_mock = self.get_mock_mode()
        auto_regen = 4 if self.auto_regen_qc_var.get() else 0

        def task() -> EpisodeScript:
            actor_map = self.storage.get_actor_map()
            updated, _critiques = self.critic.evaluate_and_refine_all(
                script=script,
                actor_map=actor_map,
                producer=self.producer,
                auto_regen_below=auto_regen,
                max_regen_attempts=1,
                mock_mode=use_mock,
                progress_cb=lambda p, m: (self._set_progress(p, m), self._append_log(m)),
            )
            return updated

        def done(updated: object) -> None:
            self.current_script = updated  # type: ignore[assignment]
            self._refresh_all_stage_views()

        self._run_background(task, done, process_name="Critic Auto-QC")

    def _on_generate_all_assets(self) -> None:
        if not self.current_script:
            return
        script = self.current_script
        use_mock = self.get_mock_mode()
        skip_existing = self.skip_existing_var.get()
        run_qc = self.auto_regen_qc_var.get()
        motion_mode = self._selected_motion_mode()

        def task() -> EpisodeScript:
            actor_map = self.storage.get_actor_map()
            if motion_mode in ("puppet_2d", "cozy_procedural"):
                return self.producer.generate_all_clips_and_audio(
                    script=script,
                    actor_map=actor_map,
                    mock_mode=use_mock,
                    skip_existing=skip_existing,
                    motion_mode=motion_mode,
                    progress_cb=lambda p, m: (self._set_progress(p, m), self._append_log(m)),
                )
            t_frames = time.perf_counter()
            self.producer.generate_all_frames(
                script=script,
                actor_map=actor_map,
                mock_mode=use_mock,
                skip_existing=skip_existing,
                progress_cb=lambda p, m: (self._set_progress(p * 0.35, m), self._append_log(m)),
            )
            self._append_log(f"⏱ Sub-proses First-Frames: {self._format_duration(time.perf_counter() - t_frames)}")
            if run_qc:
                t_qc = time.perf_counter()
                self.critic.evaluate_and_refine_all(
                    script=script,
                    actor_map=actor_map,
                    producer=self.producer,
                    auto_regen_below=4,
                    max_regen_attempts=1,
                    mock_mode=use_mock,
                    progress_cb=lambda p, m: (self._set_progress(0.35 + p * 0.15, m), self._append_log(m)),
                )
                self._append_log(f"⏱ Sub-proses Critic Auto-QC: {self._format_duration(time.perf_counter() - t_qc)}")
            t_clips = time.perf_counter()
            result = self.producer.generate_all_clips_and_audio(
                script=script,
                actor_map=actor_map,
                mock_mode=use_mock,
                skip_existing=skip_existing,
                motion_mode=motion_mode,
                progress_cb=lambda p, m: (self._set_progress(0.50 + p * 0.50, m), self._append_log(m)),
            )
            self._append_log(f"⏱ Sub-proses Video Clips & Audio: {self._format_duration(time.perf_counter() - t_clips)}")
            return result

        def done(updated: object) -> None:
            self.current_script = updated  # type: ignore[assignment]
            self._refresh_all_stage_views()
            if self.on_projects_changed:
                self.on_projects_changed()

        self._run_background(task, done, process_name="Generate Semua Aset")

    def _on_regen_single_frame(self, scene_number: int) -> None:
        if not self.current_script:
            return
        script = self.current_script
        scene = next((s for s in script.scenes if s.scene_number == scene_number), None)
        if not scene:
            return
        use_mock = self.get_mock_mode()

        def task() -> EpisodeScript:
            self._append_log(f"[Producer] Regenerate First-Frame Scene {scene_number}...")
            actor_map = self.storage.get_actor_map()
            pdir = self.storage.project_dir(script.project_slug)
            frame_file = self.producer.generate_first_frame(scene, script, pdir, actor_map, mock_mode=use_mock)
            scene.frame_path = str(frame_file)
            scene.qc_score = None
            scene.qc_notes = None
            self.storage.save_episode_script(script)
            self._set_progress(1.0, f"First-Frame Scene {scene_number} diperbarui.")
            return script

        self._run_background(task, lambda _r: self._refresh_all_stage_views())

    def _on_regen_single_clip_audio(self, scene_number: int) -> None:
        if not self.current_script:
            return
        script = self.current_script
        scene = next((s for s in script.scenes if s.scene_number == scene_number), None)
        if not scene:
            return
        use_mock = self.get_mock_mode()

        def task() -> EpisodeScript:
            self._append_log(f"[Producer] Regenerate Klip Video & Audio Scene {scene_number}...")
            actor_map = self.storage.get_actor_map()
            pdir = self.storage.project_dir(script.project_slug)
            scene.clip_path = str(self.producer.generate_video_clip(scene, script, pdir, actor_map, mock_mode=use_mock))
            if (not use_mock) and scene.audio_mode == "native_video_audio":
                scene.audio_path = None
            else:
                scene.audio_path = str(
                    self.producer.generate_tts_audio(scene, script, pdir, actor_map, mock_mode=use_mock)
                )
            self.storage.save_episode_script(script)
            self._set_progress(1.0, f"Klip & audio Scene {scene_number} diperbarui.")
            return script

        self._run_background(task, lambda _r: self._refresh_all_stage_views())

    def _toggle_scene_approved(self, scene_number: int, value: bool) -> None:
        if not self.current_script:
            return
        for sc in self.current_script.scenes:
            if sc.scene_number == scene_number:
                sc.approved = value
        self.storage.save_episode_script(self.current_script)
        self._render_stage4_summary()

    def _approve_all_scenes(self) -> None:
        if not self.current_script:
            return
        for sc in self.current_script.scenes:
            sc.approved = True
            if sc.scene_number in self._stage3_approve_vars:
                self._stage3_approve_vars[sc.scene_number].set(True)
        self.storage.save_episode_script(self.current_script)
        self._render_stage4_summary()
        self._append_log("Semua scene ditandai Approved.")

    def _approve_stage3_and_continue(self) -> None:
        if not self.current_script:
            return
        missing = [sc.scene_number for sc in self.current_script.scenes if not sc.clip_path or not Path(sc.clip_path).exists()]
        if missing:
            messagebox.showwarning(
                "Aset Klip Belum Lengkap",
                f"Generate klip video dulu untuk Scene: {', '.join(map(str, missing))}.",
            )
            return
        unapproved = [sc.scene_number for sc in self.current_script.scenes if not sc.approved]
        if unapproved:
            auto_ok = messagebox.askyesno(
                "Konfirmasi Approval Scene",
                f"Scene {', '.join(map(str, unapproved))} belum dicentang Approve.\nApprove semua dan lanjut ke Export?",
            )
            if not auto_ok:
                return
            self._approve_all_scenes()
        self._switch_stage(4)

    def _on_pick_custom_bgm(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Pilih File Musik Latar (BGM Bebas Hak Cipta)",
            filetypes=[("Audio", "*.mp3 *.wav *.m4a *.ogg"), ("Semua File", "*.*")],
        )
        if path_str:
            self._custom_bgm_path = Path(path_str)
            self.enable_bgm_var.set(True)
            self.bgm_status_lbl.configure(text=f"BGM Kustom: {self._custom_bgm_path.name}", text_color="#34D399")

    def _on_pick_custom_mascot(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Pilih Gambar Maskot / Avatar Komentator (PNG Transparan disarankan)",
            filetypes=[("Gambar", "*.png *.webp *.jpg *.jpeg"), ("Semua File", "*.*")],
        )
        if path_str:
            self._custom_mascot_path = Path(path_str)
            self.enable_mascot_var.set(True)
            self._refresh_mascot_picker(self.storage.list_actors())
            self.mascot_actor_option.set(f"PNG: {self._custom_mascot_path.name}")
            self._append_log(f"Maskot kustom dipilih: {self._custom_mascot_path.name}")

    def _resolve_mascot_image_path(self) -> Optional[Path]:
        if not self.enable_mascot_var.get():
            return None
        chosen = self.mascot_actor_option.get()
        if chosen.startswith("PNG:") and self._custom_mascot_path and self._custom_mascot_path.exists():
            return self._custom_mascot_path
        actor_id = self._mascot_actors_by_label.get(chosen)
        if actor_id:
            front = self.storage.get_actor_front_path(actor_id)
            if front.exists():
                return front
        if self._custom_mascot_path and self._custom_mascot_path.exists():
            return self._custom_mascot_path
        return None

    def _on_render_final_video(self) -> None:
        if not self.current_script:
            messagebox.showwarning("Belum Ada Proyek", "Selesaikan Tahap 1-3 terlebih dahulu.")
            return
        script = self.current_script
        burn_sub = self.burn_subtitles_var.get()
        sub_style = "reels_yellow" if self.subtitle_style_option.get() == "Kuning Reels Pop" else "viral_white"
        enable_bgm = self.enable_bgm_var.get()
        enable_loudnorm = self.enable_loudnorm_var.get()
        enable_transitions = self.enable_transitions_var.get()
        export_dual = self.dual_export_var.get()
        enable_mascot = self.enable_mascot_var.get()
        mascot_path = self._resolve_mascot_image_path()
        export_split = self.export_split_screen_var.get()
        watermark = self.watermark_entry.get().strip()
        custom_bgm = self._custom_bgm_path
        use_mock = self.get_mock_mode()

        def task() -> RenderOutputSummary:
            pdir = self.storage.project_dir(script.project_slug)
            summary = self.video_editor.assemble_episode(
                script=script,
                project_dir=pdir,
                burn_subtitles=burn_sub,
                subtitle_style=sub_style,
                enable_bgm=enable_bgm,
                custom_bgm_path=custom_bgm,
                enable_loudnorm=enable_loudnorm,
                enable_transitions=enable_transitions,
                export_dual_format=export_dual,
                watermark_text=watermark,
                enable_mascot_overlay=enable_mascot,
                mascot_image_path=mascot_path,
                export_split_screen=export_split,
                progress_cb=lambda p, m: (self._set_progress(p, m), self._append_log(m)),
            )
            script.status = "rendered"
            self.storage.save_episode_script(script)
            self.storage.upsert_project_record(
                script,
                mock_mode=use_mock,
                final_video_path=summary.primary_video_path,
                duration_seconds=summary.duration_seconds,
            )
            return summary

        def done(result: object) -> None:
            summary = result  # type: ignore[assignment]
            self._final_video_path = Path(summary.primary_video_path)
            self._secondary_video_path = Path(summary.secondary_video_path) if summary.secondary_video_path else None
            self._split_screen_video_path = (
                Path(summary.split_screen_video_path) if summary.split_screen_video_path else None
            )
            self._refresh_all_stage_views()
            if self.on_projects_changed:
                self.on_projects_changed()
            extra_msg = ""
            if summary.secondary_video_path:
                extra_msg += f"\nDual-Format ({summary.secondary_aspect_ratio}): {summary.secondary_video_path}"
            if summary.split_screen_video_path:
                extra_msg += f"\nSplit-Screen Showcase (9:16): {summary.split_screen_video_path}"
            if summary.mascot_used:
                extra_msg += f"\nMaskot PiP: {summary.mascot_used}"
            messagebox.showinfo(
                "Render Siap Upload Selesai",
                f"Video berhasil dirakit oleh FFmpeg!\n\n"
                f"Utama ({summary.aspect_ratio}): {summary.primary_video_path}{extra_msg}\n"
                f"Durasi: {summary.duration_seconds:.1f} detik | Loudness -14 LUFS",
            )

        self._run_background(task, done, process_name="Render Video FFmpeg")

    def _on_generate_social_pack(self) -> None:
        if not self.current_script:
            messagebox.showwarning("Belum Ada Proyek", "Buat naskah episode terlebih dahulu di Tahap 1.")
            return
        script = self.current_script
        use_mock = self.get_mock_mode()

        def task() -> SocialMediaPack:
            self._set_progress(0.3, "Agent 4 (Social Packager) menyusun caption, hashtag & 2 thumbnail...")
            pack = self.social_packager.generate_social_pack(
                script=script,
                mock_mode=use_mock,
                log_cb=self._append_log,
            )
            self._set_progress(1.0, "Social Pack & Thumbnail (16:9 + 9:16) siap di-copy!")
            return pack

        def done(result: object) -> None:
            pack = result  # type: ignore[assignment]
            self._current_social_pack = pack
            self._render_social_pack_view(pack)
            self._sync_gate_buttons()

        self._run_background(task, done, process_name="Generate Social Pack")

    def _copy_social_field(self, kind: str) -> None:
        pack = self._current_social_pack
        if not pack:
            return
        if kind == "youtube":
            text = f"{pack.youtube_title}\n\n{pack.youtube_description}\n\nTags: {', '.join(pack.youtube_tags)}"
            label = "Judul & Deskripsi YouTube"
        elif kind == "reels":
            text = (
                f"[TikTok]\n{pack.tiktok_caption}\n\n"
                f"[Instagram Reels]\n{pack.instagram_caption}\n\n"
                f"[Facebook]\n{pack.facebook_caption}\n\n"
                f"[Pinned Comment]\n{pack.pinned_comment}"
            )
            label = "Caption TikTok / IG Reels / FB"
        else:
            text = " ".join(pack.hashtags)
            label = "Hashtags"

        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self._append_log(f"{label} disalin ke clipboard Windows!")

    def _open_media_file(self, path_str: Optional[str]) -> None:
        if not path_str:
            return
        try:
            open_in_system_player(path_str)
        except Exception as exc:
            messagebox.showerror("Gagal Membuka Media", str(exc))

    def _on_play_final_video(self) -> None:
        if self._final_video_path and self._final_video_path.exists():
            self._open_media_file(str(self._final_video_path))

    def _on_play_secondary_video(self) -> None:
        if self._secondary_video_path and self._secondary_video_path.exists():
            self._open_media_file(str(self._secondary_video_path))

    def _on_play_split_video(self) -> None:
        if self._split_screen_video_path and self._split_screen_video_path.exists():
            self._open_media_file(str(self._split_screen_video_path))

    def _on_open_thumbnail(self) -> None:
        pack = self._current_social_pack
        if pack and pack.thumbnail_16x9_path and Path(pack.thumbnail_16x9_path).exists():
            self._open_media_file(pack.thumbnail_16x9_path)

    def _on_open_project_folder(self) -> None:
        if self.current_script:
            self._open_media_file(str(self.storage.project_dir(self.current_script.project_slug)))
