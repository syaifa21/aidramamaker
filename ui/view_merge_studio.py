"""Halaman Merge Studio: Gabung klip video/gambar, VO, dan BGM buatan luar aplikasi (0 Token API)."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

from core.config import AppConfig
from core.schemas import slugify_id
from core.video_editor import VideoEditor, open_in_system_player

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class MergeStudioView(ctk.CTkFrame):
    """View 4: Merge Studio — masukkan bahan video/gambar dari luar aplikasi lalu gabungkan jadi MP4."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        config: AppConfig,
        video_editor: VideoEditor,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.video_editor = video_editor

        self.items: list[dict] = []
        self.bgm_path: Optional[Path] = None
        self.last_output_path: Optional[Path] = None
        self._is_busy = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_body()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="#111827", corner_radius=12)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w", padx=18, pady=14)
        ctk.CTkLabel(
            title_box,
            text="Merge Studio — Gabung Bahan Eksternal",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#F9FAFB",
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_box,
            text="Masukkan klip video / gambar hasil Gemini Browser, Flow, Veo, atau CapCut + VO & BGM opsional (0 Token API).",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(anchor="w", pady=(2, 0))

        btn_box = ctk.CTkFrame(header, fg_color="transparent")
        btn_box.grid(row=0, column=1, sticky="e", padx=16, pady=14)
        self.add_btn = ctk.CTkButton(
            btn_box,
            text="+ Tambah Video / Gambar",
            width=185,
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=self._on_add_media,
        )
        self.add_btn.pack(side="left", padx=(0, 8))
        self.clear_btn = ctk.CTkButton(
            btn_box,
            text="Bersihkan Daftar",
            width=130,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._on_clear_items,
        )
        self.clear_btn.pack(side="left")

    def _build_body(self) -> None:
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 16))
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=340)
        body.grid_rowconfigure(0, weight=1)

        # Left: Queue List
        left_card = ctk.CTkFrame(body, fg_color="#111827", corner_radius=12)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left_card.grid_columnconfigure(0, weight=1)
        left_card.grid_rowconfigure(1, weight=1)

        list_hdr = ctk.CTkFrame(left_card, fg_color="transparent")
        list_hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        list_hdr.grid_columnconfigure(0, weight=1)
        self.list_title_lbl = ctk.CTkLabel(
            list_hdr,
            text="Daftar Urutan Klip (0 bahan)",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color="#E5E7EB",
        )
        self.list_title_lbl.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            list_hdr,
            text="Atur urutan dengan ↑ / ↓ • Bisa tambah VO per klip",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
        ).grid(row=0, column=1, sticky="e")

        self.list_scroll = ctk.CTkScrollableFrame(left_card, fg_color="#0F172A", corner_radius=8)
        self.list_scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.list_scroll.grid_columnconfigure(0, weight=1)
        self._refresh_list()

        # Right: Export Settings + Log
        right_card = ctk.CTkFrame(body, fg_color="#111827", corner_radius=12)
        right_card.grid(row=0, column=1, sticky="nsew")
        right_card.grid_columnconfigure(0, weight=1)
        right_card.grid_rowconfigure(9, weight=1)

        ctk.CTkLabel(
            right_card,
            text="Pengaturan Merge & Export",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color="#F3F4F6",
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 8))

        # Nama file output
        ctk.CTkLabel(right_card, text="Nama File Output", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=1, column=0, sticky="w", padx=14, pady=(2, 2)
        )
        self.output_name_entry = ctk.CTkEntry(right_card, placeholder_text="mis. episode_01_merged", height=32)
        self.output_name_entry.insert(0, "episode_merged")
        self.output_name_entry.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 8))

        # Rasio & Durasi Gambar
        row_opts = ctk.CTkFrame(right_card, fg_color="transparent")
        row_opts.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 8))
        row_opts.grid_columnconfigure(0, weight=1)
        row_opts.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row_opts, text="Rasio Output", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 2)
        )
        ctk.CTkLabel(row_opts, text="Durasi Gambar (dtk)", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=0, column=1, sticky="w", padx=(8, 0), pady=(0, 2)
        )
        self.ratio_menu = ctk.CTkOptionMenu(
            row_opts,
            values=["9:16 (Shorts/Reels)", "16:9 (YouTube)"],
            height=32,
            fg_color="#374151",
            button_color="#4F46E5",
        )
        self.ratio_menu.set("9:16 (Shorts/Reels)")
        self.ratio_menu.grid(row=1, column=0, sticky="ew")

        self.img_dur_entry = ctk.CTkEntry(row_opts, height=32)
        self.img_dur_entry.insert(0, "5.0")
        self.img_dur_entry.grid(row=1, column=1, sticky="ew", padx=(8, 0))

        # Transisi
        ctk.CTkLabel(right_card, text="Transisi Antar Klip", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=4, column=0, sticky="w", padx=14, pady=(2, 2)
        )
        self.trans_menu = ctk.CTkOptionMenu(
            right_card,
            values=["Fade Halus (0.3s)", "Potong Langsung (Cut)"],
            height=32,
            fg_color="#374151",
            button_color="#4F46E5",
        )
        self.trans_menu.set("Fade Halus (0.3s)")
        self.trans_menu.grid(row=5, column=0, sticky="ew", padx=14, pady=(0, 8))

        # BGM Picker
        bgm_box = ctk.CTkFrame(right_card, fg_color="#1F2937", corner_radius=8)
        bgm_box.grid(row=6, column=0, sticky="ew", padx=14, pady=(0, 8))
        bgm_box.grid_columnconfigure(0, weight=1)
        self.bgm_lbl = ctk.CTkLabel(
            bgm_box,
            text="BGM Latar: (Tidak ada)",
            font=ctk.CTkFont(size=11),
            text_color="#D1D5DB",
            anchor="w",
        )
        self.bgm_lbl.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        bgm_btns = ctk.CTkFrame(bgm_box, fg_color="transparent")
        bgm_btns.grid(row=1, column=0, sticky="w", padx=10, pady=(0, 8))
        ctk.CTkButton(
            bgm_btns,
            text="Pilih BGM...",
            width=110,
            height=26,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._on_pick_bgm,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            bgm_btns,
            text="Hapus",
            width=64,
            height=26,
            fg_color="#7F1D1D",
            hover_color="#991B1B",
            command=self._on_clear_bgm,
        ).pack(side="left")

        # Watermark + Loudnorm
        wm_box = ctk.CTkFrame(right_card, fg_color="transparent")
        wm_box.grid(row=7, column=0, sticky="ew", padx=14, pady=(0, 8))
        wm_box.grid_columnconfigure(0, weight=1)
        self.watermark_entry = ctk.CTkEntry(wm_box, placeholder_text="Watermark opsional (mis. @channelku)", height=30)
        self.watermark_entry.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.loudnorm_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            wm_box,
            text="Normalisasi Suara (-14 LUFS) & Auto-Ducking BGM",
            variable=self.loudnorm_var,
            font=ctk.CTkFont(size=11),
        ).grid(row=1, column=0, sticky="w")

        # Merge Action Buttons + Progress
        act_box = ctk.CTkFrame(right_card, fg_color="transparent")
        act_box.grid(row=8, column=0, sticky="ew", padx=14, pady=(4, 8))
        act_box.grid_columnconfigure(0, weight=1)
        self.merge_btn = ctk.CTkButton(
            act_box,
            text="Merge & Render Video (MP4)",
            height=40,
            fg_color="#059669",
            hover_color="#047857",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_start_merge,
        )
        self.merge_btn.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.progress_bar = ctk.CTkProgressBar(act_box, height=8)
        self.progress_bar.set(0.0)
        self.progress_bar.grid(row=1, column=0, sticky="ew", pady=(0, 6))

        out_btns = ctk.CTkFrame(act_box, fg_color="transparent")
        out_btns.grid(row=2, column=0, sticky="ew")
        out_btns.grid_columnconfigure(0, weight=1)
        out_btns.grid_columnconfigure(1, weight=1)
        self.play_btn = ctk.CTkButton(
            out_btns,
            text="Putar Video",
            height=30,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            state="disabled",
            command=self._on_play_output,
        )
        self.play_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.open_folder_btn = ctk.CTkButton(
            out_btns,
            text="Buka Folder",
            height=30,
            fg_color="#374151",
            hover_color="#4B5563",
            state="disabled",
            command=self._on_open_output_folder,
        )
        self.open_folder_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Log Box
        self.log_box = ctk.CTkTextbox(right_card, height=140, corner_radius=8, font=ctk.CTkFont(size=11))
        self.log_box.grid(row=9, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # Item Management
    # ------------------------------------------------------------------

    def _on_add_media(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Pilih Video atau Gambar untuk Di-Merge",
            filetypes=[
                ("Video & Gambar", "*.mp4 *.mov *.mkv *.webm *.avi *.png *.jpg *.jpeg *.webp *.bmp"),
                ("Video", "*.mp4 *.mov *.mkv *.webm *.avi"),
                ("Gambar", "*.png *.jpg *.jpeg *.webp *.bmp"),
                ("Semua File", "*.*"),
            ],
        )
        if not paths:
            return
        for p_str in paths:
            p = Path(p_str)
            is_img = p.suffix.lower() in IMAGE_EXTS
            dur = 0.0
            if not is_img:
                try:
                    dur = self.video_editor.probe_duration(p)
                except Exception:
                    dur = 0.0
            self.items.append({"media_path": p, "audio_path": None, "is_image": is_img, "duration": dur})
        self._refresh_list()
        self._append_log(f"Ditambahkan {len(paths)} file ke daftar merge.")

    def _on_clear_items(self) -> None:
        self.items.clear()
        self._refresh_list()

    def _on_move_item(self, idx: int, delta: int) -> None:
        target = idx + delta
        if 0 <= target < len(self.items):
            self.items[idx], self.items[target] = self.items[target], self.items[idx]
            self._refresh_list()

    def _on_remove_item(self, idx: int) -> None:
        if 0 <= idx < len(self.items):
            self.items.pop(idx)
            self._refresh_list()

    def _on_attach_vo(self, idx: int) -> None:
        if not (0 <= idx < len(self.items)):
            return
        path_str = filedialog.askopenfilename(
            title=f"Pilih Audio VO untuk Klip #{idx + 1}",
            filetypes=[("Audio", "*.wav *.mp3 *.m4a *.aac *.ogg"), ("Semua File", "*.*")],
        )
        if path_str:
            self.items[idx]["audio_path"] = Path(path_str)
            self._refresh_list()

    def _on_clear_vo(self, idx: int) -> None:
        if 0 <= idx < len(self.items):
            self.items[idx]["audio_path"] = None
            self._refresh_list()

    def _refresh_list(self) -> None:
        for child in self.list_scroll.winfo_children():
            child.destroy()

        self.list_title_lbl.configure(text=f"Daftar Urutan Klip ({len(self.items)} bahan)")
        if not self.items:
            ctk.CTkLabel(
                self.list_scroll,
                text="Belum ada bahan.\nKlik '+ Tambah Video / Gambar' untuk memasukkan klip dari luar aplikasi.",
                text_color="#6B7280",
                font=ctk.CTkFont(size=13),
                justify="center",
            ).grid(row=0, column=0, pady=60)
            return

        for idx, item in enumerate(self.items):
            media_path: Path = item["media_path"]
            vo_path: Optional[Path] = item.get("audio_path")
            is_img: bool = item.get("is_image", False)
            dur: float = item.get("duration", 0.0)

            row = ctk.CTkFrame(self.list_scroll, fg_color="#1E293B", corner_radius=8)
            row.grid(row=idx, column=0, sticky="ew", padx=4, pady=4)
            row.grid_columnconfigure(1, weight=1)

            badge_text = f"{idx + 1:02d} • {'GAMBAR' if is_img else 'VIDEO'}"
            badge_color = "#0284C7" if is_img else "#4F46E5"
            ctk.CTkLabel(
                row,
                text=badge_text,
                width=92,
                fg_color=badge_color,
                corner_radius=6,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#FFFFFF",
            ).grid(row=0, column=0, padx=(8, 10), pady=10)

            meta_box = ctk.CTkFrame(row, fg_color="transparent")
            meta_box.grid(row=0, column=1, sticky="ew", pady=6)
            dur_str = "default" if is_img else (f"{dur:.1f}s" if dur > 0 else "?")
            ctk.CTkLabel(
                meta_box,
                text=f"{media_path.name}  ({dur_str})",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#F3F4F6",
                anchor="w",
            ).pack(anchor="w")
            vo_txt = f"VO: {vo_path.name}" if vo_path else "VO: (pakai audio asli / senyap)"
            ctk.CTkLabel(
                meta_box,
                text=vo_txt,
                font=ctk.CTkFont(size=11),
                text_color="#34D399" if vo_path else "#9CA3AF",
                anchor="w",
            ).pack(anchor="w")

            btns = ctk.CTkFrame(row, fg_color="transparent")
            btns.grid(row=0, column=2, padx=(6, 8), pady=6)
            ctk.CTkButton(
                btns, text="+ VO", width=50, height=26, fg_color="#0F766E", hover_color="#115E59",
                command=lambda i=idx: self._on_attach_vo(i),
            ).pack(side="left", padx=2)
            if vo_path:
                ctk.CTkButton(
                    btns, text="×VO", width=40, height=26, fg_color="#4B5563", hover_color="#6B7280",
                    command=lambda i=idx: self._on_clear_vo(i),
                ).pack(side="left", padx=2)
            ctk.CTkButton(
                btns, text="↑", width=28, height=26, fg_color="#374151", hover_color="#4B5563",
                state="disabled" if idx == 0 else "normal",
                command=lambda i=idx: self._on_move_item(i, -1),
            ).pack(side="left", padx=2)
            ctk.CTkButton(
                btns, text="↓", width=28, height=26, fg_color="#374151", hover_color="#4B5563",
                state="disabled" if idx == len(self.items) - 1 else "normal",
                command=lambda i=idx: self._on_move_item(i, 1),
            ).pack(side="left", padx=2)
            ctk.CTkButton(
                btns, text="Hapus", width=56, height=26, fg_color="#7F1D1D", hover_color="#991B1B",
                command=lambda i=idx: self._on_remove_item(i),
            ).pack(side="left", padx=(4, 0))

    # ------------------------------------------------------------------
    # BGM, Logging & Merge Execution
    # ------------------------------------------------------------------

    def _on_pick_bgm(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Pilih Musik Latar (BGM)",
            filetypes=[("Audio", "*.mp3 *.wav *.m4a *.aac *.ogg"), ("Semua File", "*.*")],
        )
        if path_str:
            self.bgm_path = Path(path_str)
            self.bgm_lbl.configure(text=f"BGM Latar: {self.bgm_path.name}", text_color="#A7F3D0")

    def _on_clear_bgm(self) -> None:
        self.bgm_path = None
        self.bgm_lbl.configure(text="BGM Latar: (Tidak ada)", text_color="#D1D5DB")

    @staticmethod
    def _format_duration(seconds: float) -> str:
        if seconds < 60:
            return f"{seconds:.1f}s"
        mins, secs = divmod(seconds, 60)
        return f"{int(mins)}m {secs:.1f}s"

    def _append_log(self, msg: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}\n"

        def _write() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.after(0, _write)

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        state = "disabled" if busy else "normal"
        self.merge_btn.configure(state=state)
        self.add_btn.configure(state=state)
        self.clear_btn.configure(state=state)

    def _on_start_merge(self) -> None:
        if self._is_busy:
            return
        if not self.items:
            messagebox.showwarning("Belum Ada Bahan", "Tambahkan minimal 1 video atau gambar sebelum Merge.")
            return

        try:
            img_dur = max(1.0, float(self.img_dur_entry.get().strip().replace(",", ".")))
        except ValueError:
            img_dur = 5.0

        aspect = "9:16" if self.ratio_menu.get().startswith("9:16") else "16:9"
        trans_dur = 0.30 if "Fade" in self.trans_menu.get() else 0.0
        raw_name = slugify_id(self.output_name_entry.get().strip(), fallback="episode_merged")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = self.config.projects_dir / "_merged" / f"{raw_name}_{stamp}.mp4"

        items_snapshot = [
            {
                "media_path": it["media_path"],
                "audio_path": it.get("audio_path"),
                "duration": img_dur if it.get("is_image") else None,
            }
            for it in self.items
        ]
        bgm = self.bgm_path
        loudnorm = bool(self.loudnorm_var.get())
        watermark = self.watermark_entry.get().strip()

        self._set_busy(True)
        self.progress_bar.set(0.05)

        def worker() -> None:
            started = time.perf_counter()
            self._append_log(f"▶ Mulai: Merge {len(items_snapshot)} bahan ({aspect})...")
            try:
                res = self.video_editor.merge_external_assets(
                    items=items_snapshot,
                    output_path=out_path,
                    aspect_ratio=aspect,
                    image_duration=img_dur,
                    transition_duration=trans_dur,
                    bgm_path=bgm,
                    enable_loudnorm=loudnorm,
                    watermark_text=watermark,
                    progress_cb=lambda p, m: (
                        self.after(0, lambda v=p: self.progress_bar.set(max(0.0, min(1.0, v)))),
                        self._append_log(m),
                    ),
                )
                elapsed = self._format_duration(time.perf_counter() - started)
                self._append_log(f"⏱ Selesai: Merge Video ({elapsed}) -> {out_path.name}")
                self.after(0, lambda r=res: self._on_merge_done(r, None, elapsed))
            except Exception as exc:
                elapsed = self._format_duration(time.perf_counter() - started)
                err_msg = str(exc)
                self._append_log(f"⏱ Gagal: Merge Video ({elapsed}) — {err_msg}")
                self.after(0, lambda m=err_msg: self._on_merge_done(None, m, elapsed))
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=worker, daemon=True).start()

    def _on_merge_done(self, result: Optional[dict], error: Optional[str], elapsed: str) -> None:
        if error or not result:
            messagebox.showerror("Merge Gagal", error or "Proses merge gagal.")
            return
        self.last_output_path = Path(result["output_path"])
        self.play_btn.configure(state="normal")
        self.open_folder_btn.configure(state="normal")
        messagebox.showinfo(
            "Merge Selesai!",
            f"Berhasil menggabungkan {result['clip_count']} bahan dalam {elapsed}.\n\n"
            f"File: {self.last_output_path}\n"
            f"Durasi: {result['duration_seconds']:.1f} detik | Rasio: {result['aspect_ratio']}",
        )

    def _on_play_output(self) -> None:
        if self.last_output_path and self.last_output_path.exists():
            open_in_system_player(self.last_output_path)

    def _on_open_output_folder(self) -> None:
        if self.last_output_path and self.last_output_path.parent.exists():
            os.startfile(str(self.last_output_path.parent))  # type: ignore[attr-defined]
