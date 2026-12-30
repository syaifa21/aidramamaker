"""Halaman Talent Bank: Manajemen Database Aktor Permanen lintas judul & episode."""

from __future__ import annotations

import base64
import threading
import time
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageOps

from core.config import AppConfig
from core.schemas import VISUAL_STYLE_PRESETS, ActorProfile, slugify_id
from core.storage import StudioStorage

VOICE_PRESETS = [
    "Fola",
    "Charon",
    "Fenrir",
    "Puck",
    "Kore",
    "Aoede",
    "Zephyr",
    "Orus",
]


class TalentBankView(ctk.CTkFrame):
    """View 1: CRUD aktor permanen (wajah front.png, full_body.png, visual_anchor, outfit, Voice ID)."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        storage: StudioStorage,
        config: Optional[AppConfig] = None,
        get_mock_mode: Optional[Callable[[], bool]] = None,
        on_actors_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.storage = storage
        self.config = config
        self.get_mock_mode = get_mock_mode
        self.on_actors_changed = on_actors_changed

        self.selected_actor_id: Optional[str] = None
        self.pending_front_path: Optional[Path] = None
        self.pending_full_body_path: Optional[Path] = None
        self.remove_full_body_flag: bool = False
        self._ai_generating: bool = False
        self._thumb_refs: list[ctk.CTkImage] = []
        self._preview_front_img: Optional[ctk.CTkImage] = None
        self._preview_full_img: Optional[ctk.CTkImage] = None

        self.grid_columnconfigure(0, weight=0, minsize=320)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_left_list()
        self._build_right_editor()
        self.refresh_actor_list()

    # ------------------------------------------------------------------
    # Layout Construction
    # ------------------------------------------------------------------

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="#111827", corner_radius=12)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=(16, 10))
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w", padx=18, pady=14)
        ctk.CTkLabel(
            title_box,
            text="Talent Bank — Database Aktor Permanen",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#F9FAFB",
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_box,
            text="Buat identitas aktor sekali (wajah, visual anchor, outfit default, Voice ID) lalu pakai ulang di berbagai serial & episode.",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(anchor="w", pady=(2, 0))

        btn_box = ctk.CTkFrame(header, fg_color="transparent")
        btn_box.grid(row=0, column=1, sticky="e", padx=16, pady=14)
        ctk.CTkButton(
            btn_box,
            text="Muat Aktor Contoh",
            width=145,
            fg_color="#1F2937",
            hover_color="#374151",
            border_width=1,
            border_color="#4B5563",
            command=self._on_seed_samples,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_box,
            text="+ Aktor Baru",
            width=120,
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=self._reset_form_new_actor,
        ).pack(side="left")

    def _build_left_list(self) -> None:
        left = ctk.CTkFrame(self, fg_color="#111827", corner_radius=12)
        left.grid(row=1, column=0, sticky="nsew", padx=(16, 8), pady=(0, 16))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        search_row = ctk.CTkFrame(left, fg_color="transparent")
        search_row.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        search_row.grid_columnconfigure(0, weight=1)

        self.search_var = ctk.StringVar()
        self.search_entry = ctk.CTkEntry(
            search_row,
            textvariable=self.search_var,
            placeholder_text="Cari nama atau arketipe aktor...",
            height=34,
        )
        self.search_entry.grid(row=0, column=0, sticky="ew")
        self.search_entry.bind("<KeyRelease>", lambda _e: self.refresh_actor_list())

        self.actor_list_scroll = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.actor_list_scroll.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 10))
        self.actor_list_scroll.grid_columnconfigure(0, weight=1)

    def _build_right_editor(self) -> None:
        right = ctk.CTkScrollableFrame(self, fg_color="#111827", corner_radius=12)
        right.grid(row=1, column=1, sticky="nsew", padx=(8, 16), pady=(0, 16))
        right.grid_columnconfigure(0, weight=1)
        right.grid_columnconfigure(1, weight=1)

        self.editor_title_lbl = ctk.CTkLabel(
            right,
            text="Tambah Aktor Baru ke Talent Bank",
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color="#F3F4F6",
        )
        self.editor_title_lbl.grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 10))

        # --- Visual Reference Cards (Front & Full Body) ---
        img_panel = ctk.CTkFrame(right, fg_color="#1F2937", corner_radius=10)
        img_panel.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 12))
        img_panel.grid_columnconfigure(0, weight=1)
        img_panel.grid_columnconfigure(1, weight=1)

        # Style Visual Picker for AI Actor Generation
        self._style_label_to_key = {v["label"]: k for k, v in VISUAL_STYLE_PRESETS.items()}
        style_bar = ctk.CTkFrame(img_panel, fg_color="#111827", corner_radius=8)
        style_bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(12, 0))
        ctk.CTkLabel(
            style_bar,
            text="Style Visual (Generate AI):",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#FDE68A",
        ).pack(side="left", padx=(12, 8), pady=8)
        self.ai_style_menu = ctk.CTkOptionMenu(
            style_bar,
            values=list(self._style_label_to_key.keys()),
            width=280,
            height=30,
            fg_color="#374151",
            button_color="#4F46E5",
            button_hover_color="#4338CA",
        )
        self.ai_style_menu.set(VISUAL_STYLE_PRESETS["realistic_human"]["label"])
        self.ai_style_menu.pack(side="left", padx=(0, 12), pady=8)

        # Front Face Card
        front_card = ctk.CTkFrame(img_panel, fg_color="#111827", corner_radius=8)
        front_card.grid(row=1, column=0, sticky="nsew", padx=(12, 6), pady=12)
        ctk.CTkLabel(
            front_card,
            text="Referensi Wajah Utama (front.png) *",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#A5B4FC",
        ).pack(pady=(10, 6))
        self.front_preview_lbl = ctk.CTkLabel(
            front_card,
            text="Belum ada foto wajah\n(Wajib)",
            width=160,
            height=160,
            fg_color="#1F2937",
            corner_radius=8,
            text_color="#9CA3AF",
        )
        self.front_preview_lbl.pack(pady=4)
        front_btns = ctk.CTkFrame(front_card, fg_color="transparent")
        front_btns.pack(pady=(6, 10))
        front_row1 = ctk.CTkFrame(front_btns, fg_color="transparent")
        front_row1.pack()
        ctk.CTkButton(
            front_row1,
            text="Pilih File...",
            width=96,
            height=28,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._pick_front_image,
        ).pack(side="left", padx=4)
        ctk.CTkButton(
            front_row1,
            text="Buat Mock",
            width=96,
            height=28,
            fg_color="#4F46E5",
            hover_color="#4338CA",
            command=lambda: self._generate_mock_image("front"),
        ).pack(side="left", padx=4)
        self.front_ai_btn = ctk.CTkButton(
            front_btns,
            text="Generate AI (Wajah)",
            width=200,
            height=28,
            fg_color="#059669",
            hover_color="#047857",
            command=lambda: self._generate_ai_image("front"),
        )
        self.front_ai_btn.pack(pady=(6, 0))

        # Full Body Card
        full_card = ctk.CTkFrame(img_panel, fg_color="#111827", corner_radius=8)
        full_card.grid(row=1, column=1, sticky="nsew", padx=(6, 12), pady=12)
        ctk.CTkLabel(
            full_card,
            text="Referensi Tubuh / Outfit (full_body.png — Opsional)",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#93C5FD",
        ).pack(pady=(10, 6))
        self.full_preview_lbl = ctk.CTkLabel(
            full_card,
            text="Opsional",
            width=160,
            height=160,
            fg_color="#1F2937",
            corner_radius=8,
            text_color="#6B7280",
        )
        self.full_preview_lbl.pack(pady=4)
        full_btns = ctk.CTkFrame(full_card, fg_color="transparent")
        full_btns.pack(pady=(6, 10))
        full_row1 = ctk.CTkFrame(full_btns, fg_color="transparent")
        full_row1.pack()
        ctk.CTkButton(
            full_row1,
            text="Pilih File...",
            width=82,
            height=28,
            fg_color="#374151",
            hover_color="#4B5563",
            command=self._pick_full_body_image,
        ).pack(side="left", padx=3)
        ctk.CTkButton(
            full_row1,
            text="Buat Mock",
            width=82,
            height=28,
            fg_color="#0284C7",
            hover_color="#0369A1",
            command=lambda: self._generate_mock_image("full_body"),
        ).pack(side="left", padx=3)
        ctk.CTkButton(
            full_row1,
            text="Hapus",
            width=64,
            height=28,
            fg_color="#7F1D1D",
            hover_color="#991B1B",
            command=self._clear_full_body_image,
        ).pack(side="left", padx=3)
        self.full_ai_btn = ctk.CTkButton(
            full_btns,
            text="Generate AI (dari Referensi Wajah)",
            width=240,
            height=28,
            fg_color="#059669",
            hover_color="#047857",
            command=lambda: self._generate_ai_image("full_body"),
        )
        self.full_ai_btn.pack(pady=(6, 0))

        # --- Text Inputs ---
        self.name_entry = self._add_labeled_entry(right, 2, 0, "Nama Aktor *", "mis. Raka Pratama")
        self.name_entry.bind("<KeyRelease>", self._auto_fill_actor_id)
        self.actor_id_entry = self._add_labeled_entry(right, 2, 1, "Actor ID (Folder Permanen) *", "mis. raka_pratama")

        self.archetype_entry = self._add_labeled_entry(right, 4, 0, "Peran / Arketipe", "mis. Detektif Investigasi")
        self.age_gender_entry = self._add_labeled_entry(right, 4, 1, "Usia & Gender", "mis. Pria Indonesia, 33 tahun")

        # Voice ID & Voice Style
        ctk.CTkLabel(right, text="Voice ID (Gemini Preset / ElevenLabs ID) *", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=6, column=0, sticky="w", padx=16, pady=(6, 2)
        )
        self.voice_id_combo = ctk.CTkComboBox(right, values=VOICE_PRESETS, height=34)
        self.voice_id_combo.set("Fola")
        self.voice_id_combo.grid(row=7, column=0, sticky="ew", padx=16, pady=(0, 8))

        self.voice_style_entry = self._add_labeled_entry(
            right, 6, 1, "Gaya Vokal (Voice Style)", "mis. Bariton tenang, tegas, sinematik"
        )

        # Visual Anchor (Multiline)
        ctk.CTkLabel(
            right,
            text="Visual Anchor (Deskripsi Wajah & Fisik Permanen — Diinjeksi Otomatis oleh Director) *",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#FDE68A",
        ).grid(row=8, column=0, columnspan=2, sticky="w", padx=16, pady=(6, 2))
        self.visual_anchor_box = ctk.CTkTextbox(right, height=96, corner_radius=8)
        self.visual_anchor_box.grid(row=9, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 8))

        # Default Outfit
        ctk.CTkLabel(
            right,
            text="Default Outfit (Busana Standar Aktor) *",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=10, column=0, columnspan=2, sticky="w", padx=16, pady=(4, 2))
        self.outfit_entry = ctk.CTkEntry(
            right,
            placeholder_text="mis. Jaket bomber kulit cokelat tua, kaus hitam polos, jam tangan klasik",
            height=34,
        )
        self.outfit_entry.grid(row=11, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 8))

        # Notes
        ctk.CTkLabel(right, text="Catatan Karakter (Opsional)", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=12, column=0, columnspan=2, sticky="w", padx=16, pady=(4, 2)
        )
        self.notes_entry = ctk.CTkEntry(right, placeholder_text="Catatan kepribadian atau relasi antar tokoh...", height=34)
        self.notes_entry.grid(row=13, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))

        # Action buttons
        action_bar = ctk.CTkFrame(right, fg_color="transparent")
        action_bar.grid(row=14, column=0, columnspan=2, sticky="ew", padx=16, pady=(4, 18))
        action_bar.grid_columnconfigure(0, weight=1)

        self.status_lbl = ctk.CTkLabel(action_bar, text="", font=ctk.CTkFont(size=12), text_color="#34D399")
        self.status_lbl.grid(row=0, column=0, sticky="w")

        self.delete_btn = ctk.CTkButton(
            action_bar,
            text="Hapus Aktor",
            width=120,
            fg_color="#991B1B",
            hover_color="#7F1D1D",
            state="disabled",
            command=self._on_delete_actor,
        )
        self.delete_btn.grid(row=0, column=1, padx=(0, 10))

        self.save_btn = ctk.CTkButton(
            action_bar,
            text="Simpan ke Talent Bank",
            width=185,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10B981",
            hover_color="#059669",
            command=self._on_save_actor,
        )
        self.save_btn.grid(row=0, column=2)

    def _add_labeled_entry(self, parent: ctk.CTkBaseClass, row: int, col: int, label: str, placeholder: str) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label, font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=row, column=col, sticky="w", padx=16, pady=(6, 2)
        )
        entry = ctk.CTkEntry(parent, placeholder_text=placeholder, height=34)
        entry.grid(row=row + 1, column=col, sticky="ew", padx=16, pady=(0, 8))
        return entry

    # ------------------------------------------------------------------
    # Data & Interactions
    # ------------------------------------------------------------------

    def refresh_actor_list(self) -> None:
        for widget in self.actor_list_scroll.winfo_children():
            widget.destroy()
        self._thumb_refs.clear()

        query = self.search_var.get().strip().lower()
        actors = self.storage.list_actors()
        if query:
            actors = [
                a
                for a in actors
                if query in a.name.lower() or query in a.role_archetype.lower() or query in a.actor_id.lower()
            ]

        if not actors:
            ctk.CTkLabel(
                self.actor_list_scroll,
                text="Belum ada aktor di Talent Bank.\nKlik 'Muat Aktor Contoh' atau '+ Aktor Baru'.",
                text_color="#9CA3AF",
                justify="center",
            ).pack(pady=40, padx=12)
            return

        for actor in actors:
            is_selected = actor.actor_id == self.selected_actor_id
            card = ctk.CTkFrame(
                self.actor_list_scroll,
                fg_color="#1E1B4B" if is_selected else "#1F2937",
                border_width=2 if is_selected else 1,
                border_color="#6366F1" if is_selected else "#374151",
                corner_radius=10,
            )
            card.pack(fill="x", pady=5, padx=4)
            card.grid_columnconfigure(1, weight=1)

            front_path = self.storage.get_actor_front_path(actor.actor_id)
            thumb_lbl = ctk.CTkLabel(card, text="", width=54, height=54, corner_radius=8, fg_color="#111827")
            if front_path.exists():
                try:
                    with Image.open(front_path) as im:
                        fitted = ImageOps.fit(im.convert("RGB"), (54, 54), Image.Resampling.LANCZOS)
                        ctk_img = ctk.CTkImage(light_image=fitted, dark_image=fitted, size=(54, 54))
                        self._thumb_refs.append(ctk_img)
                        thumb_lbl.configure(image=ctk_img)
                except Exception:
                    thumb_lbl.configure(text="IMG")
            thumb_lbl.grid(row=0, column=0, rowspan=2, padx=10, pady=10)

            name_lbl = ctk.CTkLabel(
                card,
                text=actor.name,
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color="#F9FAFB",
                anchor="w",
            )
            name_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(10, 0))

            meta_lbl = ctk.CTkLabel(
                card,
                text=f"{actor.role_archetype}  •  Voice: {actor.voice_id}",
                font=ctk.CTkFont(size=11),
                text_color="#9CA3AF",
                anchor="w",
            )
            meta_lbl.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=(0, 10))

            for clickable in (card, thumb_lbl, name_lbl, meta_lbl):
                clickable.bind("<Button-1>", lambda _e, aid=actor.actor_id: self._select_actor(aid))

    def _select_actor(self, actor_id: str) -> None:
        actor = self.storage.get_actor(actor_id)
        if not actor:
            return
        self.selected_actor_id = actor.actor_id
        self.pending_front_path = None
        self.pending_full_body_path = None
        self.remove_full_body_flag = False

        self.editor_title_lbl.configure(text=f"Edit Aktor Permanen: {actor.name}")
        self.actor_id_entry.configure(state="normal")
        self.actor_id_entry.delete(0, "end")
        self.actor_id_entry.insert(0, actor.actor_id)
        self.actor_id_entry.configure(state="disabled")

        self.name_entry.delete(0, "end")
        self.name_entry.insert(0, actor.name)

        self.archetype_entry.delete(0, "end")
        self.archetype_entry.insert(0, actor.role_archetype)

        self.age_gender_entry.delete(0, "end")
        self.age_gender_entry.insert(0, actor.age_gender)

        self.voice_id_combo.set(actor.voice_id)

        self.voice_style_entry.delete(0, "end")
        self.voice_style_entry.insert(0, actor.voice_style)

        self.visual_anchor_box.delete("1.0", "end")
        self.visual_anchor_box.insert("1.0", actor.visual_anchor)

        self.outfit_entry.delete(0, "end")
        self.outfit_entry.insert(0, actor.default_outfit)

        self.notes_entry.delete(0, "end")
        self.notes_entry.insert(0, actor.notes)

        front_path = self.storage.get_actor_front_path(actor.actor_id)
        self._set_preview_image(front_path if front_path.exists() else None, variant="front")

        full_path = self.storage.get_actor_full_body_path(actor.actor_id)
        self._set_preview_image(full_path, variant="full_body")

        self.delete_btn.configure(state="normal")
        self.status_lbl.configure(text=f"Folder: talent_bank/{actor.actor_id}/", text_color="#9CA3AF")
        self.refresh_actor_list()

    def _reset_form_new_actor(self) -> None:
        self.selected_actor_id = None
        self.pending_front_path = None
        self.pending_full_body_path = None
        self.remove_full_body_flag = False

        self.editor_title_lbl.configure(text="Tambah Aktor Baru ke Talent Bank")
        self.actor_id_entry.configure(state="normal")
        for entry in (
            self.actor_id_entry,
            self.name_entry,
            self.archetype_entry,
            self.age_gender_entry,
            self.voice_style_entry,
            self.outfit_entry,
            self.notes_entry,
        ):
            entry.delete(0, "end")
        self.voice_id_combo.set("Fola")
        self.visual_anchor_box.delete("1.0", "end")

        self._set_preview_image(None, variant="front")
        self._set_preview_image(None, variant="full_body")
        self.delete_btn.configure(state="disabled")
        self.status_lbl.configure(text="Siap membuat aktor permanen baru.", text_color="#9CA3AF")
        self.refresh_actor_list()

    def _auto_fill_actor_id(self, _event=None) -> None:
        if self.selected_actor_id is not None:
            return
        slug = slugify_id(self.name_entry.get(), fallback="")
        self.actor_id_entry.delete(0, "end")
        self.actor_id_entry.insert(0, slug)

    def _set_preview_image(self, image_path: Optional[Path], variant: str) -> None:
        label = self.front_preview_lbl if variant == "front" else self.full_preview_lbl
        if image_path and image_path.exists():
            try:
                with Image.open(image_path) as im:
                    fitted = ImageOps.fit(im.convert("RGB"), (160, 160), Image.Resampling.LANCZOS)
                    ctk_img = ctk.CTkImage(light_image=fitted, dark_image=fitted, size=(160, 160))
                label.configure(image=ctk_img, text="")
                if variant == "front":
                    self._preview_front_img = ctk_img
                else:
                    self._preview_full_img = ctk_img
                return
            except Exception:
                pass
        label.configure(image=None)
        if variant == "front":
            self._preview_front_img = None
            label.configure(text="Belum ada foto wajah\n(Wajib)")
        else:
            self._preview_full_img = None
            label.configure(text="Opsional")

    def _pick_front_image(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Pilih Referensi Wajah Utama (front.png)",
            filetypes=[("Gambar", "*.png *.jpg *.jpeg *.webp"), ("Semua File", "*.*")],
        )
        if path_str:
            self.pending_front_path = Path(path_str)
            self._set_preview_image(self.pending_front_path, variant="front")

    def _pick_full_body_image(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Pilih Referensi Tubuh / Outfit (full_body.png)",
            filetypes=[("Gambar", "*.png *.jpg *.jpeg *.webp"), ("Semua File", "*.*")],
        )
        if path_str:
            self.pending_full_body_path = Path(path_str)
            self.remove_full_body_flag = False
            self._set_preview_image(self.pending_full_body_path, variant="full_body")

    def _clear_full_body_image(self) -> None:
        self.pending_full_body_path = None
        self.remove_full_body_flag = True
        self._set_preview_image(None, variant="full_body")

    def _generate_mock_image(self, variant: str) -> None:
        name = self.name_entry.get().strip() or "Aktor Studio"
        archetype = self.archetype_entry.get().strip() or "Pemeran Serial AI"
        palette = ["#4F46E5", "#0EA5E9", "#D97706", "#10B981", "#EC4899"]
        color = palette[sum(ord(c) for c in name) % len(palette)]
        generated_path = self.storage.generate_mock_actor_portrait(
            actor_name=name,
            archetype=archetype,
            accent_hex=color,
            variant=variant,
        )
        if variant == "front":
            self.pending_front_path = generated_path
        else:
            self.pending_full_body_path = generated_path
            self.remove_full_body_flag = False
        self._set_preview_image(generated_path, variant=variant)
        self.status_lbl.configure(text=f"Portrait mock ({variant}) siap disimpan.", text_color="#60A5FA")

    def _get_active_front_reference(self) -> Optional[Path]:
        if self.pending_front_path and self.pending_front_path.exists():
            return self.pending_front_path
        if self.selected_actor_id:
            front_path = self.storage.get_actor_front_path(self.selected_actor_id)
            if front_path and front_path.exists():
                return front_path
        return None

    def _generate_ai_image(self, variant: str) -> None:
        if self._ai_generating:
            return
        if not self.config or not self.config.gemini_api_key:
            messagebox.showwarning(
                "API Key Belum Diisi",
                "GEMINI_API_KEY belum diisi di file .env.\nIsi API key terlebih dahulu untuk menggunakan Generate AI.",
            )
            return

        name = self.name_entry.get().strip()
        archetype = self.archetype_entry.get().strip()
        age_gender = self.age_gender_entry.get().strip()
        visual_anchor = self.visual_anchor_box.get("1.0", "end").strip()
        outfit = self.outfit_entry.get().strip()
        notes = self.notes_entry.get().strip()

        if not any((visual_anchor, name, archetype, age_gender, outfit, notes)):
            messagebox.showwarning(
                "Data Aktor Kurang",
                "Isi minimal salah satu deskripsi aktor (Nama, Peran, Usia & Gender, Visual Anchor, Outfit, atau Catatan) sebelum Generate AI.",
            )
            return

        is_mock = self.get_mock_mode() if self.get_mock_mode else self.config.mock_mode
        if is_mock:
            proceed = messagebox.askyesno(
                "Mock Mode Masih Aktif",
                "Saat ini Mock Mode sedang aktif.\n"
                "Generate AI akan memanggil Gemini API sungguhan (memakai kuota API).\n\n"
                "Lanjutkan generate gambar aktor dengan AI?",
            )
            if not proceed:
                return

        front_ref = self._get_active_front_reference() if variant == "full_body" else None
        if variant == "full_body" and not front_ref:
            proceed_no_ref = messagebox.askyesno(
                "Belum Ada Referensi Wajah",
                "Foto wajah (front.png) belum tersedia untuk dikunci sebagai referensi.\n"
                "Tetap generate full_body.png hanya dari teks Visual Anchor?",
            )
            if not proceed_no_ref:
                return

        details_parts = []
        if name:
            details_parts.append(f"Character name: {name}.")
        if age_gender:
            details_parts.append(f"Demographics: {age_gender}.")
        if archetype:
            details_parts.append(f"Role/archetype: {archetype}.")
        if visual_anchor:
            details_parts.append(f"Fixed physical appearance (visual anchor): {visual_anchor}.")
        if outfit:
            details_parts.append(f"Default outfit: {outfit}.")
        if notes:
            details_parts.append(f"Additional character description: {notes}.")
        details_text = " ".join(details_parts)

        selected_style_label = self.ai_style_menu.get()
        style_key = self._style_label_to_key.get(selected_style_label, "realistic_human")
        style_prompt = VISUAL_STYLE_PRESETS[style_key]["prompt"]

        if variant == "front":
            prompt = (
                f"Visual style: {style_prompt}. "
                "Clean studio character reference portrait (head and shoulders, facing directly toward camera, "
                "neutral relaxed expression, soft even studio lighting, plain light gray background). "
                f"{details_text} "
                "Sharp focus, consistent symmetrical features, ideal as a master face reference for video production. "
                "No text, no watermarks, no borders."
            )
            aspect_ratio = "1:1"
        else:
            ref_clause = (
                "Maintain exact facial likeness, hair, skin tone, and identity from the attached reference portrait. "
                if front_ref
                else ""
            )
            prompt = (
                f"Visual style: {style_prompt}. "
                "Clean studio full-body character reference photo, standing upright facing camera from head to toe "
                "on a plain light gray studio background with soft even lighting. "
                f"{ref_clause}{details_text} "
                "Natural posture, clear outfit silhouette and shoes visible, ideal as a consistent actor reference sheet. "
                "No text, no watermarks, no borders."
            )
            aspect_ratio = "3:4"

        self._ai_generating = True
        self.front_ai_btn.configure(state="disabled")
        self.full_ai_btn.configure(state="disabled")
        label_target = "wajah (front.png)" if variant == "front" else "full body (full_body.png)"
        self.status_lbl.configure(
            text=f"Sedang generate AI {label_target} [{selected_style_label}] via {self.config.gemini_image_model}...",
            text_color="#FBBF24",
        )

        api_key = self.config.gemini_api_key
        model_name = self.config.gemini_image_model
        out_dir = self.storage.config.talent_bank_dir / "_temp"

        def worker() -> None:
            started = time.perf_counter()
            try:
                from google import genai

                client = genai.Client(
                    api_key=api_key,
                    http_options={"api_version": "v1beta", "timeout": 300_000},
                )
                input_parts: list[dict] = []
                if front_ref and front_ref.exists():
                    b64 = base64.b64encode(front_ref.read_bytes()).decode("utf-8")
                    mime = "image/jpeg" if front_ref.suffix.lower() in (".jpg", ".jpeg") else "image/png"
                    input_parts.append({"type": "image", "mime_type": mime, "data": b64})
                input_parts.append({"type": "text", "text": prompt})

                interaction = client.interactions.create(
                    model=model_name,
                    input=input_parts,
                    response_modalities=["image"],
                    response_format={
                        "type": "image",
                        "aspect_ratio": aspect_ratio,
                        "image_size": "1K",
                    },
                )
                if not interaction.output_image or not interaction.output_image.data:
                    raise RuntimeError(f"Model gambar {model_name} tidak mengembalikan gambar.")

                out_dir.mkdir(parents=True, exist_ok=True)
                slug = slugify_id(name or "actor", fallback="actor")
                out_path = out_dir / f"{slug}_{variant}_{int(time.time())}.png"
                out_path.write_bytes(base64.b64decode(interaction.output_image.data))
                elapsed = time.perf_counter() - started
                self.after(
                    0,
                    lambda p=out_path, e=elapsed: self._on_ai_image_done(variant, p, None, bool(front_ref), e),
                )
            except Exception as exc:
                err_msg = str(exc)
                elapsed = time.perf_counter() - started
                self.after(
                    0,
                    lambda m=err_msg, e=elapsed: self._on_ai_image_done(variant, None, m, bool(front_ref), e),
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_ai_image_done(
        self,
        variant: str,
        out_path: Optional[Path],
        error: Optional[str],
        used_ref: bool,
        elapsed: float = 0.0,
    ) -> None:
        self._ai_generating = False
        self.front_ai_btn.configure(state="normal")
        self.full_ai_btn.configure(state="normal")
        if error or out_path is None:
            self.status_lbl.configure(text=f"Gagal generate gambar AI aktor ({elapsed:.1f}s).", text_color="#F87171")
            messagebox.showerror("Generate AI Gagal", error or "Tidak ada gambar yang dikembalikan oleh API.")
            return

        if variant == "front":
            self.pending_front_path = out_path
        else:
            self.pending_full_body_path = out_path
            self.remove_full_body_flag = False
        self._set_preview_image(out_path, variant=variant)
        ref_note = " (terkunci ke referensi wajah)" if used_ref else ""
        self.status_lbl.configure(
            text=f"Gambar AI ({variant}){ref_note} selesai dalam {elapsed:.1f}s! Klik 'Simpan Aktor ke Talent Bank' untuk menyimpan permanen.",
            text_color="#34D399",
        )

    def _on_seed_samples(self) -> None:
        actors = self.storage.seed_sample_actors()
        self.refresh_actor_list()
        if actors:
            self._select_actor(actors[0].actor_id)
        if self.on_actors_changed:
            self.on_actors_changed()
        self.status_lbl.configure(text=f"{len(actors)} aktor contoh siap dipakai di Talent Bank!", text_color="#34D399")

    def _on_save_actor(self) -> None:
        actor_id = (
            self.selected_actor_id
            if self.selected_actor_id
            else slugify_id(self.actor_id_entry.get() or self.name_entry.get(), fallback="")
        )
        name = self.name_entry.get().strip()
        visual_anchor = self.visual_anchor_box.get("1.0", "end").strip()
        default_outfit = self.outfit_entry.get().strip()
        voice_id = self.voice_id_combo.get().strip() or "Fola"

        if not actor_id or len(actor_id) < 2:
            messagebox.showwarning("Validasi", "Nama Aktor & Actor ID (minimal 2 karakter) wajib diisi.")
            return
        if not name:
            messagebox.showwarning("Validasi", "Nama Aktor wajib diisi.")
            return
        if len(visual_anchor) < 10:
            messagebox.showwarning("Validasi", "Visual Anchor minimal 10 karakter agar identitas wajah konsisten.")
            return
        if len(default_outfit) < 3:
            messagebox.showwarning("Validasi", "Default Outfit wajib diisi.")
            return

        existing = self.storage.get_actor(actor_id)
        if existing is None and self.pending_front_path is None:
            messagebox.showwarning(
                "Foto Wajah Wajib",
                "Pilih foto referensi wajah utama (front.png) atau klik 'Buat Mock' terlebih dahulu.",
            )
            return

        try:
            profile = ActorProfile(
                actor_id=actor_id,
                name=name,
                role_archetype=self.archetype_entry.get().strip() or "Pemeran",
                age_gender=self.age_gender_entry.get().strip() or "Dewasa",
                visual_anchor=visual_anchor,
                default_outfit=default_outfit,
                voice_id=voice_id,
                voice_style=self.voice_style_entry.get().strip() or "Natural sinematik",
                notes=self.notes_entry.get().strip(),
                created_at=existing.created_at if existing else ActorProfile.model_fields["created_at"].default_factory(),
            )
            saved = self.storage.save_actor(
                profile=profile,
                front_image_src=self.pending_front_path,
                full_body_image_src=self.pending_full_body_path,
                remove_full_body=self.remove_full_body_flag,
            )
            self._select_actor(saved.actor_id)
            self.status_lbl.configure(text=f"Tersimpan permanen: talent_bank/{saved.actor_id}/", text_color="#34D399")
            if self.on_actors_changed:
                self.on_actors_changed()
        except Exception as exc:
            messagebox.showerror("Gagal Menyimpan Aktor", str(exc))

    def _on_delete_actor(self) -> None:
        if not self.selected_actor_id:
            return
        confirmed = messagebox.askyesno(
            "Hapus Aktor Permanen",
            f"Hapus aktor '{self.selected_actor_id}' beserta foto referensinya dari Talent Bank?",
        )
        if not confirmed:
            return
        self.storage.delete_actor(self.selected_actor_id)
        self._reset_form_new_actor()
        if self.on_actors_changed:
            self.on_actors_changed()
