"""Halaman Riwayat Proyek: Daftar episode di SQLite & buka hasil video di Windows player."""

from __future__ import annotations

from pathlib import Path
from tkinter import messagebox
from typing import Callable, Optional

import customtkinter as ctk

from core.schemas import ProjectRecord
from core.storage import StudioStorage
from core.video_editor import open_in_system_player

STATUS_BADGE_COLORS = {
    "rendered": ("#065F46", "#A7F3D0", "RENDERED"),
    "assets_ready": ("#1E3A8A", "#BFDBFE", "ASSETS READY"),
    "prompts_ready": ("#5B21B6", "#DDD6FE", "PROMPTS READY"),
    "script_ready": ("#78350F", "#FDE68A", "SCRIPT READY"),
    "draft": ("#374151", "#E5E7EB", "DRAFT"),
    "failed": ("#7F1D1D", "#FECACA", "FAILED"),
}


class HistoryView(ctk.CTkFrame):
    """View 3: Riwayat episode dari SQLite `database.db`, muat ulang ke Studio, atau putar video."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        storage: StudioStorage,
        on_open_in_studio: Optional[Callable[[str], None]] = None,
        on_projects_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.storage = storage
        self.on_open_in_studio = on_open_in_studio
        self.on_projects_changed = on_projects_changed

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_filters()
        self._build_list()
        self.refresh_history()

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="#111827", corner_radius=12)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w", padx=18, pady=14)
        ctk.CTkLabel(
            title_box,
            text="Riwayat Proyek & Output Video",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#F9FAFB",
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_box,
            text="Daftar episode tersimpan di SQLite (database.db). Putar final_output.mp4 langsung di pemutar video Windows.",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(anchor="w", pady=(2, 0))

        ctk.CTkButton(
            header,
            text="Refresh Daftar",
            width=130,
            fg_color="#1F2937",
            hover_color="#374151",
            border_width=1,
            border_color="#4B5563",
            command=self.refresh_history,
        ).grid(row=0, column=1, padx=16, pady=14)

    def _build_filters(self) -> None:
        bar = ctk.CTkFrame(self, fg_color="#111827", corner_radius=10)
        bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 10))
        bar.grid_columnconfigure(0, weight=1)

        self.search_var = ctk.StringVar()
        search_entry = ctk.CTkEntry(
            bar,
            textvariable=self.search_var,
            placeholder_text="Cari judul serial, judul episode, atau slug folder...",
            height=34,
        )
        search_entry.grid(row=0, column=0, sticky="ew", padx=(12, 8), pady=10)
        search_entry.bind("<KeyRelease>", lambda _e: self.refresh_history())

        self.status_filter = ctk.CTkOptionMenu(
            bar,
            values=["all", "rendered", "assets_ready", "prompts_ready", "script_ready"],
            width=155,
            command=lambda _v: self.refresh_history(),
        )
        self.status_filter.set("all")
        self.status_filter.grid(row=0, column=1, padx=(0, 12), pady=10)

    def _build_list(self) -> None:
        self.scroll = ctk.CTkScrollableFrame(self, fg_color="#111827", corner_radius=12)
        self.scroll.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 16))
        self.scroll.grid_columnconfigure(0, weight=1)

    def refresh_history(self) -> None:
        for child in self.scroll.winfo_children():
            child.destroy()

        projects = self.storage.list_projects(
            status_filter=self.status_filter.get(),
            search_query=self.search_var.get(),
        )
        if not projects:
            ctk.CTkLabel(
                self.scroll,
                text="Belum ada riwayat episode.\nBuat episode baru di tab 'Episode Studio' untuk memulai produksi.",
                text_color="#9CA3AF",
                justify="center",
                font=ctk.CTkFont(size=13),
            ).pack(pady=60)
            return

        for rec in projects:
            self._render_project_card(rec)

    def _render_project_card(self, rec: ProjectRecord) -> None:
        card = ctk.CTkFrame(self.scroll, fg_color="#1F2937", corner_radius=10, border_width=1, border_color="#374151")
        card.pack(fill="x", padx=10, pady=6)
        card.grid_columnconfigure(0, weight=1)

        info = ctk.CTkFrame(card, fg_color="transparent")
        info.grid(row=0, column=0, sticky="ew", padx=14, pady=12)

        top_row = ctk.CTkFrame(info, fg_color="transparent")
        top_row.pack(fill="x")

        ctk.CTkLabel(
            top_row,
            text=f"{rec.series_title} — Ep. {rec.episode_number:02d}: {rec.episode_title}",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color="#F9FAFB",
        ).pack(side="left")

        bg_c, fg_c, label = STATUS_BADGE_COLORS.get(rec.status, ("#374151", "#E5E7EB", rec.status.upper()))
        ctk.CTkLabel(
            top_row,
            text=label,
            fg_color=bg_c,
            text_color=fg_c,
            corner_radius=6,
            padx=8,
            pady=2,
            font=ctk.CTkFont(size=11, weight="bold"),
        ).pack(side="left", padx=(10, 6))

        mode_bg = "#312E81" if rec.mock_mode else "#064E3B"
        mode_fg = "#C7D2FE" if rec.mock_mode else "#6EE7B7"
        ctk.CTkLabel(
            top_row,
            text="MOCK" if rec.mock_mode else "LIVE API",
            fg_color=mode_bg,
            text_color=mode_fg,
            corner_radius=6,
            padx=8,
            pady=2,
            font=ctk.CTkFont(size=11, weight="bold"),
        ).pack(side="left")

        meta_text = (
            f"Folder: projects/{rec.project_slug}  •  Genre: {rec.genre}  •  "
            f"{rec.scene_count} Scene  •  {rec.aspect_ratio}  •  Durasi: {rec.duration_seconds:.1f}s  •  "
            f"Update: {rec.updated_at.replace('T', ' ')[:19]} UTC"
        )
        ctk.CTkLabel(
            info,
            text=meta_text,
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
            anchor="w",
        ).pack(anchor="w", pady=(6, 0))

        # Action buttons
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=0, column=1, sticky="e", padx=14, pady=12)

        pdir = self.storage.project_dir(rec.project_slug)
        video_path = Path(rec.final_video_path) if rec.final_video_path else (pdir / "final_output.mp4")
        has_video = video_path.exists()
        dual_path = next(
            (cand for cand in (pdir / "final_vertical_9x16.mp4", pdir / "final_youtube_16x9.mp4") if cand.exists()),
            None,
        )
        split_path = pdir / "final_split_showcase.mp4"
        has_split = split_path.exists()

        ctk.CTkButton(
            actions,
            text="Putar Video",
            width=98,
            fg_color="#10B981" if has_video else "#374151",
            hover_color="#059669" if has_video else "#374151",
            state="normal" if has_video else "disabled",
            command=lambda p=video_path: self._open_path(p),
        ).pack(side="left", padx=3)

        if dual_path:
            dual_lbl = "9:16" if "9x16" in dual_path.name else "16:9"
            ctk.CTkButton(
                actions,
                text=dual_lbl,
                width=52,
                fg_color="#0284C7",
                hover_color="#0369A1",
                command=lambda p=dual_path: self._open_path(p),
            ).pack(side="left", padx=3)

        if has_split:
            ctk.CTkButton(
                actions,
                text="Split",
                width=54,
                fg_color="#7C3AED",
                hover_color="#6D28D9",
                command=lambda p=split_path: self._open_path(p),
            ).pack(side="left", padx=3)

        ctk.CTkButton(
            actions,
            text="Folder",
            width=74,
            fg_color="#374151",
            hover_color="#4B5563",
            command=lambda slug=rec.project_slug: self._open_path(self.storage.project_dir(slug)),
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            actions,
            text="Muat Studio",
            width=96,
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=lambda slug=rec.project_slug: self._load_in_studio(slug),
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            actions,
            text="Hapus",
            width=66,
            fg_color="#991B1B",
            hover_color="#7F1D1D",
            command=lambda slug=rec.project_slug: self._delete_project(slug),
        ).pack(side="left", padx=(3, 0))

    def _open_path(self, target: Path) -> None:
        try:
            open_in_system_player(target)
        except Exception as exc:
            messagebox.showerror("Gagal Membuka File/Folder", str(exc))

    def _load_in_studio(self, project_slug: str) -> None:
        if self.on_open_in_studio:
            self.on_open_in_studio(project_slug)

    def _delete_project(self, project_slug: str) -> None:
        ok = messagebox.askyesno(
            "Hapus Proyek Episode",
            f"Hapus proyek '{project_slug}' dari database dan folder projects/?\n"
            "(Aktor permanen di Talent Bank TIDAK akan terhapus.)",
        )
        if not ok:
            return
        self.storage.delete_project(project_slug, delete_files=True)
        self.refresh_history()
        if self.on_projects_changed:
            self.on_projects_changed()
