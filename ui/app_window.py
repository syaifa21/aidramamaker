"""Window utama CustomTkinter dengan sidebar navigasi (3 View) & status runtime studio."""

from __future__ import annotations

import customtkinter as ctk

from agents.critic import CriticAgent
from agents.director import DirectorAgent
from agents.producer import ProducerAgent
from agents.showrunner import ShowrunnerAgent
from agents.social_packager import SocialPackagerAgent
from core.config import AppConfig
from core.storage import StudioStorage
from core.video_editor import VideoEditor
from ui.view_episode_studio import EpisodeStudioView
from ui.view_history import HistoryView
from ui.view_merge_studio import MergeStudioView
from ui.view_talent_bank import TalentBankView


class StudioApp(ctk.CTk):
    """Aplikasi desktop native Windows: Multi-Agent AI Video Series Studio."""

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config

        # Konfigurasi tampilan dark mode modern
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("AI Video Series Studio — Multi-Agent Desktop")
        self.geometry("1380x860")
        self.minsize(1120, 700)
        self.configure(fg_color="#0B1120")

        # Inisialisasi core & multi-agent backend
        self.storage = StudioStorage(self.config)
        self.video_editor = VideoEditor(self.config)
        self.showrunner = ShowrunnerAgent(self.config, self.storage)
        self.director = DirectorAgent(self.config, self.storage)
        self.producer = ProducerAgent(self.config, self.storage, self.video_editor)
        self.critic = CriticAgent(self.config, self.storage)
        self.social_packager = SocialPackagerAgent(self.config, self.storage)

        self.mock_mode_var = ctk.BooleanVar(value=self.config.mock_mode)

        self.grid_columnconfigure(0, weight=0, minsize=245)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self._build_main_views()
        self._refresh_sidebar_stats()
        self.show_view("talent_bank")

    # ------------------------------------------------------------------
    # Sidebar Navigasi (3 View) + Status Card
    # ------------------------------------------------------------------

    def _build_sidebar(self) -> None:
        sidebar = ctk.CTkFrame(self, width=245, fg_color="#0F172A", corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(5, weight=1)

        # Brand Header
        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=18, pady=(22, 18))
        ctk.CTkLabel(
            brand,
            text="AI VIDEO STUDIO",
            font=ctk.CTkFont(size=19, weight="bold"),
            text_color="#F9FAFB",
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand,
            text="Multi-Agent Series Maker",
            font=ctk.CTkFont(size=12),
            text_color="#818CF8",
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        # 3 Navigation Buttons
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("talent_bank", "1.  Talent Bank (Aktor)"),
            ("episode_studio", "2.  Episode Studio"),
            ("history", "3.  Riwayat & Output"),
            ("merge_studio", "4.  Merge Studio"),
        ]
        for row_idx, (key, label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                sidebar,
                text=label,
                height=44,
                anchor="w",
                corner_radius=10,
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda k=key: self.show_view(k),
            )
            btn.grid(row=row_idx, column=0, sticky="ew", padx=14, pady=5)
            self.nav_buttons[key] = btn

        # Bottom Runtime Status Card
        status_card = ctk.CTkFrame(sidebar, fg_color="#1E293B", corner_radius=12)
        status_card.grid(row=6, column=0, sticky="ew", padx=14, pady=16)
        status_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            status_card,
            text="Status Lingkungan",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#E2E8F0",
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 6))

        self.mock_switch = ctk.CTkSwitch(
            status_card,
            text="MOCK_MODE (Gratis)",
            variable=self.mock_mode_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            progress_color="#4F46E5",
            command=self._on_toggle_mock_mode,
        )
        self.mock_switch.grid(row=1, column=0, sticky="w", padx=12, pady=4)

        self.mode_badge_lbl = ctk.CTkLabel(
            status_card,
            text="",
            corner_radius=6,
            padx=8,
            pady=3,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.mode_badge_lbl.grid(row=2, column=0, sticky="ew", padx=12, pady=(4, 8))

        ffmpeg_ok, ffmpeg_info = self.video_editor.check_ffmpeg_available()
        self.ffmpeg_badge_lbl = ctk.CTkLabel(
            status_card,
            text="✓ FFmpeg Siap" if ffmpeg_ok else "✗ FFmpeg Belum Terdeteksi",
            fg_color="#065F46" if ffmpeg_ok else "#7F1D1D",
            text_color="#A7F3D0" if ffmpeg_ok else "#FECACA",
            corner_radius=6,
            padx=8,
            pady=3,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.ffmpeg_badge_lbl.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 8))

        self.stats_lbl = ctk.CTkLabel(
            status_card,
            text="",
            font=ctk.CTkFont(size=11),
            text_color="#94A3B8",
            justify="left",
            anchor="w",
        )
        self.stats_lbl.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 12))

        self._update_mode_badge()

    # ------------------------------------------------------------------
    # Main View Stack
    # ------------------------------------------------------------------

    def _build_main_views(self) -> None:
        self.content_area = ctk.CTkFrame(self, fg_color="#0B1120", corner_radius=0)
        self.content_area.grid(row=0, column=1, sticky="nsew")
        self.content_area.grid_columnconfigure(0, weight=1)
        self.content_area.grid_rowconfigure(0, weight=1)

        self.talent_view = TalentBankView(
            master=self.content_area,
            storage=self.storage,
            config=self.config,
            get_mock_mode=self.is_mock_mode,
            on_actors_changed=self._on_actors_changed,
        )
        self.studio_view = EpisodeStudioView(
            master=self.content_area,
            config=self.config,
            storage=self.storage,
            video_editor=self.video_editor,
            showrunner=self.showrunner,
            director=self.director,
            producer=self.producer,
            critic=self.critic,
            social_packager=self.social_packager,
            get_mock_mode=self.is_mock_mode,
            on_projects_changed=self._on_projects_changed,
            on_open_talent_bank=lambda: self.show_view("talent_bank"),
        )
        self.history_view = HistoryView(
            master=self.content_area,
            storage=self.storage,
            on_open_in_studio=self._open_project_in_studio,
            on_projects_changed=self._on_projects_changed,
        )
        self.merge_view = MergeStudioView(
            master=self.content_area,
            config=self.config,
            video_editor=self.video_editor,
        )

        self.views: dict[str, ctk.CTkFrame] = {
            "talent_bank": self.talent_view,
            "episode_studio": self.studio_view,
            "history": self.history_view,
            "merge_studio": self.merge_view,
        }
        for view in self.views.values():
            view.grid(row=0, column=0, sticky="nsew")

    def show_view(self, view_key: str) -> None:
        if view_key not in self.views:
            return
        if view_key == "episode_studio":
            self.studio_view.refresh_cast_picker()
        elif view_key == "history":
            self.history_view.refresh_history()
        elif view_key == "talent_bank":
            self.talent_view.refresh_actor_list()

        self.views[view_key].tkraise()
        for key, btn in self.nav_buttons.items():
            if key == view_key:
                btn.configure(fg_color="#4F46E5", hover_color="#4338CA", text_color="#FFFFFF")
            else:
                btn.configure(fg_color="transparent", hover_color="#1E293B", text_color="#CBD5E1")

    # ------------------------------------------------------------------
    # State Sync Callbacks
    # ------------------------------------------------------------------

    def is_mock_mode(self) -> bool:
        return bool(self.mock_mode_var.get())

    def _on_toggle_mock_mode(self) -> None:
        self.config.mock_mode = self.is_mock_mode()
        self._update_mode_badge()

    def _update_mode_badge(self) -> None:
        if self.is_mock_mode():
            self.mode_badge_lbl.configure(
                text="MODE: MOCK (Tanpa Biaya API)",
                fg_color="#312E81",
                text_color="#C7D2FE",
            )
        else:
            has_key = bool(self.config.gemini_api_key)
            self.mode_badge_lbl.configure(
                text="MODE: LIVE GEMINI API" if has_key else "LIVE (GEMINI_API_KEY kosong!)",
                fg_color="#065F46" if has_key else "#78350F",
                text_color="#A7F3D0" if has_key else "#FDE68A",
            )

    def _refresh_sidebar_stats(self) -> None:
        actor_cnt = len(self.storage.list_actors())
        proj_cnt = len(self.storage.list_projects())
        self.stats_lbl.configure(text=f"Aktor Permanen: {actor_cnt}\nTotal Episode: {proj_cnt}")

    def _on_actors_changed(self) -> None:
        self.studio_view.refresh_cast_picker()
        self._refresh_sidebar_stats()

    def _on_projects_changed(self) -> None:
        self.history_view.refresh_history()
        self._refresh_sidebar_stats()

    def _open_project_in_studio(self, project_slug: str) -> None:
        self.show_view("episode_studio")
        self.studio_view.load_existing_project(project_slug)
