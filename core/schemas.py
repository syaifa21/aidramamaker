"""Skema data Pydantic v2 ketat untuk komunikasi antar agent dan penyimpanan lokal."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    """Mengembalikan timestamp ISO-8601 UTC saat ini."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def slugify_id(text: str, fallback: str = "item") -> str:
    """Mengubah teks bebas menjadi identifier/slug aman untuk nama folder & ID."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return cleaned[:48] if cleaned else fallback


class ActorProfile(BaseModel):
    """Profil permanen aktor di Talent Bank (dipakai ulang lintas serial/episode)."""

    actor_id: str = Field(..., min_length=2, max_length=64, description="ID unik permanen aktor")
    name: str = Field(..., min_length=1, max_length=120, description="Nama panggung/karakter aktor")
    role_archetype: str = Field(
        default="Protagonis",
        max_length=120,
        description="Peran/arketipe khas (mis. Detektif Noir, Ilmuwan, Antagonis)",
    )
    age_gender: str = Field(
        default="Dewasa",
        max_length=80,
        description="Deskripsi singkat usia dan gender",
    )
    visual_anchor: str = Field(
        ...,
        min_length=10,
        max_length=2000,
        description="Deskripsi visual wajah & ciri fisik permanen yang diinjeksi ke semua prompt",
    )
    default_outfit: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Busana/outfit standar aktor bila tidak dioverride di episode",
    )
    voice_id: str = Field(
        default="Fola",
        min_length=1,
        max_length=120,
        description="Gemini preset voice (mis. Fola/Puck/Kore/Charon/Fenrir/Aoede) atau ElevenLabs Voice ID",
    )
    voice_style: str = Field(
        default="Natural, ekspresif, intonasi sinematik jelas",
        max_length=400,
        description="Gaya vokal & arahan intonasi untuk TTS",
    )
    front_image: str = Field(
        default="front.png",
        description="Nama file foto referensi wajah utama di folder talent_bank/{actor_id}/",
    )
    full_body_image: Optional[str] = Field(
        default=None,
        description="Nama file opsional referensi tubuh/outfit (full_body.png)",
    )
    notes: str = Field(default="", max_length=1500, description="Catatan tambahan karakter")
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    @field_validator("actor_id")
    @classmethod
    def validate_actor_id(cls, value: str) -> str:
        normalized = slugify_id(value, fallback="")
        if len(normalized) < 2:
            raise ValueError("actor_id minimal 2 karakter alfanumerik.")
        return normalized


class DialogueLine(BaseModel):
    """Satu baris dialog milik seorang aktor dalam sebuah scene."""

    actor_id: str = Field(..., min_length=1, description="ID aktor dari Talent Bank (atau narrator)")
    actor_name: str = Field(..., min_length=1, max_length=120)
    text: str = Field(..., min_length=1, max_length=600)
    emotion: str = Field(default="natural", max_length=80)


class Scene(BaseModel):
    """Representasi satu adegan (scene) lengkap dari naskah hingga aset produksi."""

    scene_number: int = Field(..., ge=1, le=50)
    title: str = Field(..., min_length=1, max_length=160)
    location: str = Field(..., min_length=1, max_length=200)
    time_of_day: str = Field(default="Malam hari", max_length=80)
    duration_seconds: int = Field(default=6, ge=3, le=15)
    cast_actor_ids: list[str] = Field(
        default_factory=list,
        description="Daftar actor_id dari Talent Bank yang tampil di scene ini",
    )
    action_description: str = Field(..., min_length=5, max_length=2000)
    camera_direction: str = Field(..., min_length=3, max_length=600)
    mood: str = Field(default="Sinematik dramatis", max_length=120)
    dialogue: list[DialogueLine] = Field(default_factory=list)
    outfit_override: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Override outfit khusus scene (kosongkan untuk memakai default_outfit aktor)",
    )

    # Mode audio per scene: tts_voiceover (konsisten Voice ID) vs native_video_audio (lip-sync langsung Omni)
    audio_mode: Literal["tts_voiceover", "native_video_audio"] = "tts_voiceover"

    # Diisi oleh Agent 2 (Director)
    image_prompt: Optional[str] = Field(default=None, max_length=4000)
    video_prompt: Optional[str] = Field(default=None, max_length=4000)
    tts_script: Optional[str] = Field(default=None, max_length=2000)
    reference_images: list[str] = Field(default_factory=list)

    # Diisi oleh Agent 3 (Producer)
    frame_path: Optional[str] = None
    background_path: Optional[str] = None
    clip_path: Optional[str] = None
    audio_path: Optional[str] = None

    # Diisi oleh Agent Critic (Auto-QC Kualitas Visual)
    qc_score: Optional[int] = Field(default=None, ge=1, le=5)
    qc_notes: Optional[str] = Field(default=None, max_length=600)

    # Human-in-the-loop approval per scene
    approved: bool = False

    def subtitle_text(self) -> str:
        """Menyusun teks subtitle yang rapi untuk FFmpeg SRT."""
        if self.dialogue:
            lines = [f"{line.actor_name}: {line.text.strip()}" for line in self.dialogue if line.text.strip()]
            return "\n".join(lines)
        if self.tts_script and self.tts_script.strip():
            return self.tts_script.strip()
        return ""

    def spoken_text(self) -> str:
        """Teks murni yang diucapkan TTS."""
        if self.dialogue:
            return " ".join(line.text.strip() for line in self.dialogue if line.text.strip())
        if self.tts_script and self.tts_script.strip():
            return self.tts_script.strip()
        return ""

    def primary_speaker_id(self) -> Optional[str]:
        """Mengembalikan actor_id pembicara utama pada scene."""
        if self.dialogue:
            return self.dialogue[0].actor_id
        if self.cast_actor_ids:
            return self.cast_actor_ids[0]
        return None


EpisodeStatus = Literal[
    "draft",
    "script_ready",
    "prompts_ready",
    "assets_ready",
    "rendered",
    "failed",
]


class ThemePreset(BaseModel):
    """Preset tema produksi yang tersimpan permanen di SQLite (mis. Presenter AI, Drama AI, Info Fakta Unik AI)."""

    theme_id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    description: str = Field(default="", max_length=400)
    default_series_title: str = Field(default="Serial AI Studio", max_length=160)
    genre: str = Field(default="Drama Thriller", max_length=100)
    visual_style: str = Field(
        default="Cinematic 35mm film photography, dramatic moody lighting, natural skin textures, 4K realistic",
        max_length=500,
    )
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    default_num_scenes: int = Field(default=3, ge=2, le=10)
    default_idea: str = Field(default="", max_length=1500)
    showrunner_instruction: str = Field(default="", max_length=1500)
    director_instruction: str = Field(default="", max_length=1500)
    is_builtin: bool = False
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    @field_validator("theme_id")
    @classmethod
    def validate_theme_id(cls, value: str) -> str:
        normalized = slugify_id(value, fallback="")
        if len(normalized) < 2:
            raise ValueError("theme_id minimal 2 karakter alfanumerik.")
        return normalized


VISUAL_STYLE_PRESETS: dict[str, dict[str, str]] = {
    "realistic_human": {
        "label": "Realistis Manusia",
        "prompt": "Photorealistic 35mm live-action film photography, natural human skin texture, cinematic lighting, shallow depth of field, 4K realistic",
        "likeness_rule": "Exact facial likeness to reference portrait(s) of {names}. Photorealistic live-action film still, sharp focus, no text, no watermark.",
    },
    "2d_realistic": {
        "label": "2D Realistis",
        "prompt": "High-detail semi-realistic 2D cinematic animation, modern anime cinema aesthetic, expressive natural faces, painterly backgrounds, dramatic lighting, crisp linework, 4K 2D illustration",
        "likeness_rule": "Keep recognizable facial features, hair, and outfit of {names} rendered in semi-realistic 2D cinematic illustration style. Crisp 2D animation keyframe, no 3D render, no text, no watermark.",
    },
    "2d_comic": {
        "label": "2D Kartun Komik",
        "prompt": "Dramatic 2D indie comic illustration style, bold ink outlines, expressive stylized cartoon characters, moody cel-shaded shadows, graphic novel cinematic atmosphere, 4K 2D cartoon film",
        "likeness_rule": "Adapt each reference actor ({names}) into an expressive 2D indie comic cartoon character keeping their distinct face shape, hair, and outfit details. Bold ink lineart, moody cel-shading, no 3D render, no text, no watermark.",
    },
    "2d_hikarsa": {
        "label": "2D Kartun Nusantara (Chibi Diorama)",
        "prompt": "Charming Indonesian 2D folktale chibi cartoon characters with thick bold dark-brown outlines, round cute proportions, soft warm airbrushed cheek shading, expressive cartoon eyes, set inside a warm cozy softly-lit 3D miniature Indonesian village diorama background with woven bamboo walls and warm lantern glow, 4K 2D-over-3D diorama animation",
        "likeness_rule": "Adapt each reference actor ({names}) into a cute Indonesian 2D chibi cartoon character with thick bold dark outlines, round face, soft warm shading, and recognizable hair/outfit/batik details, composited seamlessly into a warm 3D-lit miniature village diorama background. No text, no watermark.",
    },
    "2d_chibi_flat": {
        "label": "2D Chibi Flat (Minimalis)",
        "prompt": "Playful borderless 2D flat vector chibi animation style, oversized rounded square heads, cute simple arched or dot eyes, minimalist geometric outfits, clean flat pastel and bold solid colors, paper-cut South Park inspired modern 2D web cartoon aesthetic, crisp clean vector shapes",
        "likeness_rule": "Adapt each reference actor ({names}) into a cute minimalist borderless 2D flat-vector chibi character with oversized rounded head, simple expressive eyes, and signature hair and outfit colors. Clean flat 2D vector animation still, no outlines, no 3D shading, no text, no watermark.",
    },
    "2d_lego": {
        "label": "2D Lego",
        "prompt": "Playful 2D stylized LEGO brick animation style, glossy modular brick characters and brick-built environments, bold vibrant colors, clean cel-shaded 2D brick cinema aesthetic",
        "likeness_rule": "Adapt each reference actor ({names}) into a charming 2D stylized LEGO brick minifigure keeping their signature hair, expression, and outfit colors. Clean 2D LEGO animation still, no text, no watermark.",
    },
    "2d_roblox": {
        "label": "2D Roblox",
        "prompt": "Vibrant 2D stylized Roblox blocky avatar animation style, charming blocky avatars with expressive faces, colorful stylized game-world environment, clean bold outlines, modern 2D gaming animation",
        "likeness_rule": "Adapt each reference actor ({names}) into a vibrant 2D stylized Roblox blocky avatar keeping their signature hair, facial expression, and outfit style. Clean 2D Roblox animation still, no text, no watermark.",
    },
    "2d_blok_depth": {
        "label": "2D Blok Cel-Shaded (Depth)",
        "prompt": "2D cel-shaded blocky stylized cartoon illustration with thick bold black ink outlines, expressive big cartoon eyes and dynamic mouth, strong rim lighting, multi-layer 2D atmospheric depth, soft background depth-of-field blur, strictly 2D animation with rich parallax depth (no 3D render)",
        "likeness_rule": "Adapt each reference actor ({names}) into a 2D cel-shaded blocky cartoon character with bold ink outlines, expressive anime-cartoon face, layered shading, and clear foreground-background 2D depth separation. Strictly 2D illustration, no 3D render, no text, no watermark.",
    },
    "2d_stickman_kocak": {
        "label": "2D Stickman Kocak (Depth)",
        "prompt": "2D comedy cartoon stickman animation, cel-shaded round white/cream head with expressive funny cartoon face, thin black limbs, colorful 2D outfit accessories, set in a multi-layered 2D parallax city or forest background with warm sunbeams, atmospheric haze, and soft background depth blur (strictly 2D cartoon, no 3D render)",
        "likeness_rule": "Adapt each reference actor ({names}) into a hilarious 2D round-headed cartoon stickman character keeping their signature hair/hat, facial expression, and outfit colors, placed in a multi-layered 2D environment with strong depth and lighting. Strictly 2D illustration, no 3D render, no text, no watermark.",
    },
    "2d_diorama_depth": {
        "label": "2D Diorama Berlapis (Depth)",
        "prompt": "2D layered paper-cut and storybook diorama illustration style, charming 2D characters and cozy Indonesian/urban buildings arranged in distinct foreground, midground, and background planes, warm golden sunlight, soft atmospheric depth blur, strictly 2D illustration (no 3D render)",
        "likeness_rule": "Adapt each reference actor ({names}) into a charming 2D storybook cartoon character keeping their signature hair, expression, and outfit inside a multi-layered 2D diorama with strong foreground-background depth. Strictly 2D illustration, no 3D render, no text, no watermark.",
    },
}


class EpisodeScript(BaseModel):
    """Skema utama satu episode yang mengalir dari Showrunner -> Director -> Producer -> FFmpeg."""

    project_slug: str = Field(..., min_length=2, max_length=100)
    series_title: str = Field(..., min_length=1, max_length=160)
    episode_number: int = Field(default=1, ge=1, le=999)
    episode_title: str = Field(..., min_length=1, max_length=180)
    theme_id: str = Field(default="drama_ai", max_length=64)
    theme_name: str = Field(default="Drama AI", max_length=120)
    visual_style_preset: str = Field(default="realistic_human", max_length=64)
    motion_mode: Literal["ai_video", "local_25d_motion", "puppet_2d", "cozy_procedural"] = "ai_video"
    director_instruction: str = Field(default="", max_length=1500)
    genre: str = Field(default="Drama Thriller", max_length=100)
    visual_style: str = Field(
        default="Cinematic 35mm film photography, dramatic moody lighting, natural skin textures, 4K realistic",
        max_length=500,
    )
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    synopsis: str = Field(..., min_length=5, max_length=2000)
    selected_actor_ids: list[str] = Field(default_factory=list)
    scenes: list[Scene] = Field(..., min_length=1)
    status: EpisodeStatus = "script_ready"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    @field_validator("project_slug")
    @classmethod
    def validate_project_slug(cls, value: str) -> str:
        return slugify_id(value, fallback="episode_project")

    @property
    def total_estimated_duration(self) -> int:
        return sum(scene.duration_seconds for scene in self.scenes)


class ShowrunnerDraft(BaseModel):
    """Skema terstruktur yang diminta langsung dari LLM untuk Agent 1 (Showrunner)."""

    episode_title: str = Field(..., min_length=1, max_length=180)
    synopsis: str = Field(..., min_length=5, max_length=2000)
    scenes: list[Scene] = Field(..., min_length=1)


class DirectorScenePrompts(BaseModel):
    """Skema terstruktur output Agent 2 (Director) per scene."""

    scene_number: int = Field(..., ge=1)
    image_prompt: str = Field(..., min_length=10, max_length=4000)
    video_prompt: str = Field(..., min_length=10, max_length=4000)
    tts_script: str = Field(default="", max_length=2000)


class DirectorBatchOutput(BaseModel):
    """Batch output Director untuk seluruh scene."""

    scenes: list[DirectorScenePrompts] = Field(..., min_length=1)


class FrameCritique(BaseModel):
    """Hasil evaluasi Auto-QC Agent Critic untuk satu First-Frame sebelum masuk tahap Video I2V."""

    scene_number: int = Field(..., ge=1)
    score: int = Field(..., ge=1, le=5, description="Skor total kualitas visual 1-5 (>=4 lolos)")
    passed: bool = Field(..., description="True jika score >= 4 dan layak dianimasikan ke I2V")
    face_consistency: int = Field(..., ge=1, le=5, description="Konsistensi wajah/outfit aktor vs Talent Bank")
    visual_quality: int = Field(..., ge=1, le=5, description="Kualitas estetika, anatomi, bebas teks/artefak")
    issues: list[str] = Field(default_factory=list, description="Daftar temuan kekurangan singkat")
    improved_prompt: Optional[str] = Field(
        default=None,
        max_length=4000,
        description="Prompt perbaikan jika skor < 4 agar auto-regenerasi lebih akurat",
    )


class ProjectRecord(BaseModel):
    """Baris metadata proyek yang disimpan di SQLite `database.db`."""

    id: Optional[int] = None
    project_slug: str
    series_title: str
    episode_number: int = 1
    episode_title: str
    genre: str = "Drama"
    aspect_ratio: str = "16:9"
    scene_count: int = 0
    status: str = "draft"
    final_video_path: Optional[str] = None
    duration_seconds: float = 0.0
    mock_mode: bool = True
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class SocialMediaPack(BaseModel):
    """Paket metadata & aset upload siap pakai untuk YouTube, TikTok, Instagram Reels, dan Facebook."""

    hook_3s: str = Field(..., min_length=5, max_length=240)
    youtube_title: str = Field(..., min_length=5, max_length=100)
    youtube_description: str = Field(..., min_length=10, max_length=2500)
    youtube_tags: list[str] = Field(default_factory=list)
    tiktok_caption: str = Field(..., min_length=5, max_length=400)
    instagram_caption: str = Field(..., min_length=5, max_length=600)
    facebook_caption: str = Field(..., min_length=5, max_length=600)
    hashtags: list[str] = Field(default_factory=list)
    pinned_comment: str = Field(..., min_length=5, max_length=300)
    ai_disclosure_reminder: str = Field(
        default=(
            "WAJIB centang label 'AI-generated / Altered content' saat upload ke TikTok, Instagram Reels, "
            "Facebook, dan YouTube Studio agar akun aman dari pembatasan jangkauan."
        )
    )
    thumbnail_16x9_path: Optional[str] = None
    cover_9x16_path: Optional[str] = None


class RenderOutputSummary(BaseModel):
    """Ringkasan hasil render FFmpeg termasuk Dual-Format Export, Maskot PiP, Split-Screen & subtitle."""

    primary_video_path: str
    duration_seconds: float
    aspect_ratio: str
    secondary_video_path: Optional[str] = None
    secondary_aspect_ratio: Optional[str] = None
    split_screen_video_path: Optional[str] = None
    mascot_used: Optional[str] = None
    ass_subtitle_path: Optional[str] = None
    srt_subtitle_path: Optional[str] = None
    bgm_used: Optional[str] = None
    loudness_normalized: bool = True


