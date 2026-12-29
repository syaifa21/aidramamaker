"""Agent 4 (Social Packager): Generate judul, caption, hashtag, AI disclosure & Thumbnail 16:9 / Cover 9:16."""

from __future__ import annotations

import json
import re
import textwrap
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageOps

from core.config import AppConfig
from core.schemas import EpisodeScript, SocialMediaPack
from core.storage import StudioStorage, load_ui_font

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


class SocialPackagerAgent:
    """Agent 4: Menghasilkan metadata upload siap pakai (IG/TikTok/FB/YouTube) + Thumbnail & Cover otomatis."""

    def __init__(self, config: AppConfig, storage: StudioStorage) -> None:
        self.config = config
        self.storage = storage

    def generate_social_pack(
        self,
        script: EpisodeScript,
        mock_mode: Optional[bool] = None,
        log_cb: Optional[LogCallback] = None,
    ) -> SocialMediaPack:
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        pdir = self.storage.project_dir(script.project_slug)

        def log(msg: str) -> None:
            if log_cb:
                log_cb(msg)

        if use_mock:
            log(f"[Social Packager | MOCK] Menyusun caption, hashtag & thumbnail untuk '{script.episode_title}'...")
            pack = self._generate_mock_pack(script)
        else:
            log(f"[Social Packager | LIVE] Memanggil {self.config.gemini_text_model} (hemat token) untuk Social Pack...")
            pack = self._generate_live_pack(script)

        # Render otomatis Thumbnail 16:9 (YouTube/FB) & Cover 9:16 (TikTok/IG Reels/Shorts)
        best_frame = self._find_best_frame(script, pdir)
        thumb_16x9 = pdir / "thumbnail_16x9.png"
        cover_9x16 = pdir / "cover_9x16.png"

        self.render_thumbnail(
            source_frame=best_frame,
            output_path=thumb_16x9,
            title_text=pack.youtube_title,
            badge_text=f"{script.theme_name.upper()} • EP {script.episode_number:02d}",
            aspect_ratio="16:9",
        )
        self.render_thumbnail(
            source_frame=best_frame,
            output_path=cover_9x16,
            title_text=pack.hook_3s,
            badge_text=f"{script.series_title.upper()} • EP {script.episode_number:02d}",
            aspect_ratio="9:16",
        )

        pack.thumbnail_16x9_path = str(thumb_16x9)
        pack.cover_9x16_path = str(cover_9x16)

        pack_file = pdir / "social_pack.json"
        pack_file.write_text(pack.model_dump_json(indent=2), encoding="utf-8")
        log(f"[Social Packager] Selesai! Tersimpan di projects/{script.project_slug}/social_pack.json + 2 thumbnail.")
        return pack

    def load_social_pack(self, project_slug: str) -> Optional[SocialMediaPack]:
        pack_file = self.storage.project_dir(project_slug) / "social_pack.json"
        if not pack_file.exists():
            return None
        return SocialMediaPack.model_validate_json(pack_file.read_text(encoding="utf-8"))

    @staticmethod
    def _find_best_frame(script: EpisodeScript, project_dir: Path) -> Optional[Path]:
        for sc in script.scenes:
            if sc.frame_path and Path(sc.frame_path).exists():
                return Path(sc.frame_path)
            candidate = project_dir / "frames" / f"scene_{sc.scene_number:02d}.png"
            if candidate.exists():
                return candidate
        return None

    def _generate_mock_pack(self, script: EpisodeScript) -> SocialMediaPack:
        first_line = script.scenes[0].spoken_text() if script.scenes else script.synopsis
        hook = textwrap.shorten(first_line or script.episode_title, width=90, placeholder="...")

        theme_tags = {
            "presenter_ai": ["#BeritaAI", "#PresenterAI", "#InfoTerkini", "#TeknologiAI", "#UpdateHariIni"],
            "drama_ai": ["#DramaAI", "#FilmPendekAI", "#SerialAI", "#CeritaSeru", "#FYP"],
            "info_fakta_unik_ai": ["#FaktaUnik", "#TahukahKamu", "#EdukasiAI", "#ShortsIndonesia", "#FYP"],
            "review_produk_ai": ["#ReviewAI", "#RekomendasiProduk", "#GadgetReview", "#RacunTikTok", "#Shorts"],
            "misteri_horor_ai": ["#CeritaMisteri", "#HororIndonesia", "#MisteriAI", "#Merinding", "#FYP"],
        }.get(script.theme_id, ["#VideoAI", "#KontenAI", "#SerialAI", "#FYP", "#ReelsIndonesia"])

        yt_title = textwrap.shorten(f"{script.episode_title} | {script.series_title} Ep.{script.episode_number}", width=68, placeholder="...")
        tag_line = " ".join(theme_tags)

        yt_desc = (
            f"{hook}\n\n"
            f"Saksikan {script.series_title} Episode {script.episode_number}: {script.episode_title} ({script.theme_name}).\n"
            f"{script.synopsis}\n\n"
            f"Tulis pendapat kamu di kolom komentar untuk menentukan kelanjutan episode berikutnya!\n\n"
            f"{tag_line}\n"
            f"(Konten ini dibuat menggunakan teknologi AI generatif.)"
        )

        return SocialMediaPack(
            hook_3s=hook,
            youtube_title=yt_title,
            youtube_description=yt_desc,
            youtube_tags=[t.lstrip("#") for t in theme_tags] + [script.series_title, script.genre],
            tiktok_caption=f"{hook} 👀 Tonton sampai akhir! {tag_line}",
            instagram_caption=f"{hook}\n\nMenurut kamu gimana? Tulis di komentar 👇\n\n{tag_line}",
            facebook_caption=f"{script.episode_title} — {hook}\n\nJangan lupa bagikan ke temanmu! {tag_line}",
            hashtags=theme_tags,
            pinned_comment=f"Menurut kamu apa yang paling menarik dari Episode {script.episode_number} ini? Tulis ide untuk episode selanjutnya di bawah!",
        )

    def _generate_live_pack(self, script: EpisodeScript) -> SocialMediaPack:
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY belum diisi di .env.")

        from google import genai

        client = genai.Client(api_key=self.config.gemini_api_key)
        # Payload super ringkas: hanya judul, tema, sinopsis, dan dialog pertama -> hemat token!
        first_hook = script.scenes[0].spoken_text()[:180] if script.scenes else ""
        prompt = (
            "Role: Social Media Strategist ID (IG Reels, TikTok, FB Reels, YouTube).\n"
            f"Tema:{script.theme_name}|Serial:{script.series_title} Ep.{script.episode_number}|Judul:{script.episode_title}|Genre:{script.genre}\n"
            f"Ringkasan:{script.synopsis[:260]}\n"
            f"DialogAwal:{first_hook}\n"
            "Tugas: Buat metadata upload CTR tinggi (Bahasa Indonesia natural):\n"
            "- hook_3s (<=12 kata bikin penasaran)\n"
            "- youtube_title (SEO <=65 karakter)\n"
            "- youtube_description (singkat + CTA komentar)\n"
            "- youtube_tags (6-8 kata kunci)\n"
            "- tiktok_caption, instagram_caption, facebook_caption (siap copy-paste)\n"
            "- hashtags (6-8 hashtag diawali #, niche+viral)\n"
            "- pinned_comment (pertanyaan pancing diskusi)"
        )

        interaction = client.interactions.create(
            model=self.config.gemini_text_model,
            input=prompt,
            generation_config={"thinking_level": "minimal"},
            response_format=SocialMediaPack.model_json_schema(),
        )
        raw_text = interaction.output_text or ""
        if not raw_text.strip():
            return self._generate_mock_pack(script)
        return SocialMediaPack.model_validate_json(_extract_json_block(raw_text))

    def render_thumbnail(
        self,
        source_frame: Optional[Path],
        output_path: Path,
        title_text: str,
        badge_text: str,
        aspect_ratio: str = "16:9",
    ) -> Path:
        """Merender Thumbnail YouTube (16:9) atau Cover Reels/TikTok (9:16) kontras tinggi dengan Safe Zone."""
        is_vertical = aspect_ratio == "9:16"
        width, height = (720, 1280) if is_vertical else (1280, 720)

        if source_frame and source_frame.exists():
            with Image.open(source_frame) as src:
                canvas = ImageOps.fit(src.convert("RGBA"), (width, height), Image.Resampling.LANCZOS)
        else:
            canvas = Image.new("RGBA", (width, height), color=(15, 23, 42, 255))

        # Overlay gradien gelap agar teks headline sangat terbaca di layar HP
        overlay = Image.new("RGBA", (width, height), color=(0, 0, 0, 0))
        draw_ov = ImageDraw.Draw(overlay)

        band_start = int(height * (0.48 if is_vertical else 0.50))
        band_end = int(height * (0.82 if is_vertical else 1.0))
        for y in range(band_start, band_end):
            ratio = (y - band_start) / max(1, band_end - band_start)
            alpha = int(215 * min(1.0, ratio * 1.4))
            draw_ov.line([(0, y), (width, y)], fill=(8, 12, 24, alpha))
        if is_vertical:
            # Gelap merata di area bawah agar cover tetap rapi
            draw_ov.rectangle([0, band_end, width, height], fill=(8, 12, 24, 185))

        canvas = Image.alpha_composite(canvas, overlay).convert("RGB")
        draw = ImageDraw.Draw(canvas)

        badge_font = load_ui_font(22 if is_vertical else 24, bold=True)
        title_font = load_ui_font(46 if is_vertical else 54, bold=True)

        # Badge di zona aman atas (9:16 di bawah status bar; 16:9 di pojok kiri atas)
        bx = 44
        by = 170 if is_vertical else 38
        badge_clean = badge_text[:34]
        bbox = draw.textbbox((0, 0), badge_clean, font=badge_font)
        bw = (bbox[2] - bbox[0]) + 32
        bh = (bbox[3] - bbox[1]) + 18
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=10, fill=(234, 179, 8))
        draw.text((bx + 16, by + 7), badge_clean, fill=(10, 14, 24), font=badge_font)

        # Judul besar di Safe Zone (9:16 di tengah-bawah di atas caption TikTok/Reels; 16:9 di bawah kiri)
        wrap_chars = 18 if is_vertical else 28
        lines = textwrap.wrap(title_text.upper(), width=wrap_chars)[:3]
        tx = 46
        ty = int(height * 0.54) if is_vertical else int(height * 0.62)
        line_step = 58 if is_vertical else 66

        for idx, line in enumerate(lines):
            y = ty + idx * line_step
            # Stroke hitam tebal agar pop di feed HP
            for ox, oy in [(-3, -3), (3, -3), (-3, 3), (3, 3), (0, 4)]:
                draw.text((tx + ox, y + oy), line, fill=(0, 0, 0), font=title_font)
            color = (254, 240, 138) if idx == 0 else (255, 255, 255)
            draw.text((tx, y), line, fill=color, font=title_font)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(output_path, format="PNG")
        return output_path
