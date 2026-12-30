"""Agent 4 (Social Packager): Generate judul, caption, hashtag, AI disclosure & Thumbnail 16:9 / Cover 9:16."""

from __future__ import annotations

import json
import re
import textwrap
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageOps

from core.config import AppConfig, run_with_retry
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

        interaction = run_with_retry(
            lambda: client.interactions.create(
                model=self.config.gemini_text_model,
                input=prompt,
                generation_config={"thinking_level": "minimal"},
                response_format=SocialMediaPack.model_json_schema(),
            )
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
        """Merender Thumbnail YouTube (16:9) atau Cover Reels/TikTok (9:16) bergaya Editorial Majalah CTR tinggi."""
        is_vertical = aspect_ratio == "9:16"
        width, height = (720, 1280) if is_vertical else (1280, 720)

        if source_frame and source_frame.exists():
            with Image.open(source_frame) as src:
                canvas = ImageOps.fit(src.convert("RGBA"), (width, height), Image.Resampling.LANCZOS)
        else:
            canvas = Image.new("RGBA", (width, height), color=(15, 23, 42, 255))

        # 1. Vignette sinematik atas & bawah gaya cover majalah editorial agar subjek tetap fokus & teks pop
        overlay = Image.new("RGBA", (width, height), color=(0, 0, 0, 0))
        draw_ov = ImageDraw.Draw(overlay)

        # Top subtle dark gradient untuk eyebrow tag
        top_band = int(height * (0.24 if is_vertical else 0.22))
        for y in range(top_band):
            ratio = 1.0 - (y / max(1, top_band))
            alpha = int(155 * (ratio**1.3))
            draw_ov.line([(0, y), (width, y)], fill=(6, 9, 18, alpha))

        # Bottom editorial gradient kuat untuk headline dua-warna
        band_start = int(height * (0.44 if is_vertical else 0.42))
        band_end = int(height * (0.86 if is_vertical else 1.0))
        for y in range(band_start, band_end):
            ratio = (y - band_start) / max(1, band_end - band_start)
            alpha = int(232 * min(1.0, (ratio**1.15) * 1.25))
            draw_ov.line([(0, y), (width, y)], fill=(7, 10, 20, alpha))
        if is_vertical:
            draw_ov.rectangle([0, band_end, width, height], fill=(7, 10, 20, 220))

        # Frame tipis majalah editorial di tepi
        inset = 22 if is_vertical else 24
        draw_ov.rectangle(
            [inset, inset, width - inset, height - inset],
            outline=(255, 255, 255, 42),
            width=2,
        )

        # Eyebrow pill gelap transparan + titik merah editorial di zona aman atas
        badge_font = load_ui_font(20 if is_vertical else 22, bold=True)
        stamp_font = load_ui_font(16 if is_vertical else 18, bold=True)
        bx = 44
        by = 156 if is_vertical else 42
        badge_clean = badge_text[:34]
        tmp_draw = ImageDraw.Draw(overlay)
        bbox = tmp_draw.textbbox((0, 0), badge_clean, font=badge_font)
        bw = (bbox[2] - bbox[0]) + 52
        bh = (bbox[3] - bbox[1]) + 20
        draw_ov.rounded_rectangle(
            [bx, by, bx + bw, by + bh],
            radius=bh // 2,
            fill=(15, 23, 42, 215),
            outline=(239, 68, 68, 220),
            width=2,
        )
        dot_r = 6
        dot_cx = bx + 20
        dot_cy = by + bh // 2
        draw_ov.ellipse([dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r], fill=(239, 68, 68, 255))

        canvas = Image.alpha_composite(canvas, overlay).convert("RGB")
        draw = ImageDraw.Draw(canvas)

        # Teks Eyebrow & stempel editorial kanan atas
        draw.text((bx + 36, by + 8), badge_clean, fill=(248, 250, 252), font=badge_font)
        stamp_txt = "AI EDITION"
        st_bbox = draw.textbbox((0, 0), stamp_txt, font=stamp_font)
        st_w = st_bbox[2] - st_bbox[0]
        draw.text((width - inset - st_w - 18, by + 10), stamp_txt, fill=(203, 213, 225), font=stamp_font)

        # 2. Headline Editorial Dua-Warna (Putih tegas + Punchline Crimson/Gold + Vertical Accent Bar '|')
        title_font = load_ui_font(48 if is_vertical else 60, bold=True)
        wrap_chars = 16 if is_vertical else 25
        lines = textwrap.wrap(title_text.strip().upper(), width=wrap_chars)[:3] or ["AI VIDEO STUDIO"]

        bar_x = 44
        tx = bar_x + 22
        line_step = 64 if is_vertical else 76
        block_h = len(lines) * line_step
        ty = int(height * 0.54) if is_vertical else max(int(height * 0.52), height - block_h - 62)

        # Vertical accent cursor bar bergaya majalah di sisi kiri blok headline
        draw.rounded_rectangle(
            [bar_x, ty + 4, bar_x + 9, ty + block_h - 8],
            radius=4,
            fill=(239, 68, 68),
        )

        last_idx = len(lines) - 1
        for idx, line in enumerate(lines):
            y = ty + idx * line_step
            is_punchline = (idx == last_idx and len(lines) > 1) or (len(lines) == 1)

            if is_punchline and len(lines) > 1:
                # Baris punchline terakhir memakai highlight bar crimson editorial + teks putih super kontras
                lbbox = draw.textbbox((0, 0), line, font=title_font)
                lw = lbbox[2] - lbbox[0]
                lh = lbbox[3] - lbbox[1]
                pad_x, pad_y = 14, 8
                draw.rounded_rectangle(
                    [tx - pad_x + 4, y - pad_y + 4, tx + lw + pad_x + 4, y + lh + pad_y + 6],
                    radius=8,
                    fill=(10, 12, 20),
                )
                draw.rounded_rectangle(
                    [tx - pad_x, y - pad_y, tx + lw + pad_x, y + lh + pad_y + 2],
                    radius=8,
                    fill=(220, 38, 38),
                )
                draw.text((tx, y), line, fill=(255, 255, 255), font=title_font)
                # Accent cursor '|' emas di akhir punchline
                cursor_x = tx + lw + pad_x + 10
                draw.rounded_rectangle([cursor_x, y + 2, cursor_x + 7, y + lh + 2], radius=3, fill=(250, 204, 21))
            else:
                # Baris lead: putih bersih tebal dengan drop shadow & outline hitam tegas
                for ox, oy in [(-3, -3), (3, -3), (-3, 3), (3, 3), (0, 5), (4, 5)]:
                    draw.text((tx + ox, y + oy), line, fill=(8, 10, 18), font=title_font)
                text_color = (255, 255, 255) if len(lines) > 1 else (254, 240, 138)
                draw.text((tx, y), line, fill=text_color, font=title_font)

        # Garis tipis aksen emas di bawah blok headline
        accent_y = ty + block_h + 10
        draw.rounded_rectangle([bar_x, accent_y, bar_x + (150 if is_vertical else 220), accent_y + 5], radius=3, fill=(250, 204, 21))

        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(output_path, format="PNG")
        return output_path
