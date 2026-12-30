"""Helper CRUD Talent Bank permanen, folder proyek episode, dan SQLite `database.db`."""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

from PIL import Image, ImageDraw, ImageFont

from core.config import AppConfig
from core.schemas import ActorProfile, EpisodeScript, ProjectRecord, ThemePreset, slugify_id, utc_now_iso


def load_ui_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Memuat font TrueType lintas-platform (Windows Segoe UI / Arial, Linux DejaVu) dengan fallback aman."""
    candidates = (
        [
            "segoeuib.ttf",
            "arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "segoeui.ttf",
            "arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for font_path in candidates:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


class StudioStorage:
    """Pengelola penyimpanan lokal: Talent Bank (permanen), projects/, dan SQLite database.db."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.db_path = config.db_path
        self.talent_bank_dir = config.talent_bank_dir
        self.projects_dir = config.projects_dir
        self.backgrounds_dir = config.base_dir / "backgrounds"
        self.ensure_directories()
        self.init_db()
        self.ensure_default_themes()

    def ensure_directories(self) -> None:
        self.talent_bank_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.backgrounds_dir.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Membuka koneksi SQLite thread-safe per operasi."""
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT UNIQUE NOT NULL,
                    series_title TEXT NOT NULL,
                    episode_number INTEGER NOT NULL DEFAULT 1,
                    episode_title TEXT NOT NULL,
                    genre TEXT NOT NULL DEFAULT 'Drama',
                    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                    scene_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'draft',
                    final_video_path TEXT,
                    duration_seconds REAL NOT NULL DEFAULT 0.0,
                    mock_mode INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS themes (
                    theme_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    default_series_title TEXT NOT NULL DEFAULT 'Serial AI Studio',
                    genre TEXT NOT NULL DEFAULT 'Drama Thriller',
                    visual_style TEXT NOT NULL,
                    aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                    default_num_scenes INTEGER NOT NULL DEFAULT 3,
                    default_idea TEXT NOT NULL DEFAULT '',
                    showrunner_instruction TEXT NOT NULL DEFAULT '',
                    director_instruction TEXT NOT NULL DEFAULT '',
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    # ------------------------------------------------------------------
    # Talent Bank CRUD (Permanen lintas serial & episode)
    # ------------------------------------------------------------------

    def actor_dir(self, actor_id: str) -> Path:
        return self.talent_bank_dir / slugify_id(actor_id, fallback="actor")

    def get_actor_front_path(self, actor_id: str) -> Path:
        return self.actor_dir(actor_id) / "front.png"

    def get_actor_full_body_path(self, actor_id: str) -> Optional[Path]:
        path = self.actor_dir(actor_id) / "full_body.png"
        return path if path.exists() else None

    def get_actor_sprite_path(self, actor_id: str) -> Path:
        return self.actor_dir(actor_id) / "sprite.png"

    def get_background_path(self, location: str, style_preset: str, aspect_ratio: str) -> Path:
        key = slugify_id(f"{location}_{style_preset}_{aspect_ratio.replace(':', 'x')}", fallback="bg")
        self.backgrounds_dir.mkdir(parents=True, exist_ok=True)
        return self.backgrounds_dir / f"{key}.png"

    def list_actors(self) -> list[ActorProfile]:
        actors: list[ActorProfile] = []
        if not self.talent_bank_dir.exists():
            return actors
        for item in sorted(self.talent_bank_dir.iterdir()):
            if not item.is_dir():
                continue
            profile_file = item / "profile.json"
            if not profile_file.exists():
                continue
            try:
                data = json.loads(profile_file.read_text(encoding="utf-8"))
                actors.append(ActorProfile.model_validate(data))
            except Exception:
                continue
        actors.sort(key=lambda a: a.name.lower())
        return actors

    def get_actor(self, actor_id: str) -> Optional[ActorProfile]:
        profile_file = self.actor_dir(actor_id) / "profile.json"
        if not profile_file.exists():
            return None
        data = json.loads(profile_file.read_text(encoding="utf-8"))
        return ActorProfile.model_validate(data)

    def get_actor_map(self, actor_ids: Optional[list[str]] = None) -> dict[str, ActorProfile]:
        all_actors = self.list_actors()
        if actor_ids is None:
            return {a.actor_id: a for a in all_actors}
        wanted = set(actor_ids)
        return {a.actor_id: a for a in all_actors if a.actor_id in wanted}

    @staticmethod
    def _save_as_png(source_path: Path, destination_path: Path, max_size: tuple[int, int] = (1024, 1024)) -> None:
        """Menyalin gambar sumber menjadi PNG bersih (RGB/RGBA) untuk referensi wajah/tubuh."""
        src = source_path.resolve()
        dst = destination_path.resolve()
        if src == dst:
            return
        with Image.open(src) as img:
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            dst.parent.mkdir(parents=True, exist_ok=True)
            img.save(dst, format="PNG")

    def save_actor(
        self,
        profile: ActorProfile,
        front_image_src: Optional[str | Path] = None,
        full_body_image_src: Optional[str | Path] = None,
        remove_full_body: bool = False,
    ) -> ActorProfile:
        """Menyimpan atau memperbarui profil aktor beserta aset `front.png` (wajib) & `full_body.png` (opsional)."""
        target_dir = self.actor_dir(profile.actor_id)
        target_dir.mkdir(parents=True, exist_ok=True)

        front_dst = target_dir / "front.png"
        if front_image_src:
            src_path = Path(front_image_src)
            if not src_path.exists():
                raise FileNotFoundError(f"File referensi wajah tidak ditemukan: {src_path}")
            self._save_as_png(src_path, front_dst)
        elif not front_dst.exists():
            raise ValueError("Referensi wajah utama (front.png) wajib disediakan untuk aktor baru.")

        full_body_dst = target_dir / "full_body.png"
        if remove_full_body and full_body_dst.exists():
            full_body_dst.unlink()
            profile.full_body_image = None
        elif full_body_image_src:
            src_fb = Path(full_body_image_src)
            if not src_fb.exists():
                raise FileNotFoundError(f"File referensi tubuh tidak ditemukan: {src_fb}")
            self._save_as_png(src_fb, full_body_dst)
            profile.full_body_image = "full_body.png"
        elif full_body_dst.exists():
            profile.full_body_image = "full_body.png"
        else:
            profile.full_body_image = None

        profile.front_image = "front.png"
        profile.updated_at = utc_now_iso()

        profile_file = target_dir / "profile.json"
        profile_file.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
        return profile

    def delete_actor(self, actor_id: str) -> bool:
        target_dir = self.actor_dir(actor_id)
        if not target_dir.exists():
            return False
        shutil.rmtree(target_dir)
        return True

    def generate_mock_actor_portrait(
        self,
        actor_name: str,
        archetype: str,
        accent_hex: str = "#4F46E5",
        variant: str = "front",
        destination: Optional[Path] = None,
    ) -> Path:
        """Membuat gambar portrait sintetis rapi untuk pengujian di MOCK_MODE."""
        width, height = (512, 512) if variant == "front" else (512, 768)
        img = Image.new("RGB", (width, height), color="#111827")
        draw = ImageDraw.Draw(img)

        # Gradien latar belakang studio gelap
        r_acc = int(accent_hex[1:3], 16)
        g_acc = int(accent_hex[3:5], 16)
        b_acc = int(accent_hex[5:7], 16)
        for y in range(height):
            ratio = y / max(1, height - 1)
            r = int(16 + (r_acc - 16) * ratio * 0.35)
            g = int(20 + (g_acc - 20) * ratio * 0.35)
            b = int(32 + (b_acc - 32) * ratio * 0.35)
            draw.line([(0, y), (width, y)], fill=(r, g, b))

        # Bingkai studio & siluet karakter bergaya modern
        cx = width // 2
        if variant == "front":
            # Bahu & kerah
            draw.rounded_rectangle([cx - 135, 305, cx + 135, 490], radius=65, fill=(31, 41, 55), outline=(r_acc, g_acc, b_acc), width=3)
            # Leher
            draw.rectangle([cx - 28, 250, cx + 28, 320], fill=(214, 174, 146))
            # Kepala
            draw.ellipse([cx - 78, 105, cx + 78, 275], fill=(226, 186, 158), outline=(255, 255, 255), width=2)
            # Rambut bergaya
            draw.pieslice([cx - 82, 95, cx + 82, 225], start=180, end=360, fill=(24, 24, 30))
            # Mata & ekspresi halus
            draw.ellipse([cx - 35, 180, cx - 19, 194], fill=(25, 28, 36))
            draw.ellipse([cx + 19, 180, cx + 35, 194], fill=(25, 28, 36))
            draw.arc([cx - 22, 215, cx + 22, 238], start=15, end=165, fill=(130, 74, 64), width=3)
        else:
            # Full body silhouette card
            draw.ellipse([cx - 46, 70, cx + 46, 170], fill=(226, 186, 158), outline=(255, 255, 255), width=2)
            draw.pieslice([cx - 48, 65, cx + 48, 140], start=180, end=360, fill=(24, 24, 30))
            draw.rounded_rectangle([cx - 85, 180, cx + 85, 420], radius=32, fill=(31, 41, 55), outline=(r_acc, g_acc, b_acc), width=3)
            draw.rounded_rectangle([cx - 64, 410, cx - 10, 645], radius=16, fill=(22, 28, 40))
            draw.rounded_rectangle([cx + 10, 410, cx + 64, 645], radius=16, fill=(22, 28, 40))

        # Label identitas bawah
        draw.rectangle([0, height - 96, width, height], fill=(10, 14, 24))
        draw.line([(0, height - 96), (width, height - 96)], fill=(r_acc, g_acc, b_acc), width=3)

        title_font = load_ui_font(24, bold=True)
        sub_font = load_ui_font(15, bold=False)
        badge_font = load_ui_font(13, bold=True)

        draw.rounded_rectangle([18, 18, 185, 48], radius=10, fill=(r_acc, g_acc, b_acc))
        badge_label = "TALENT FRONT" if variant == "front" else "TALENT FULL BODY"
        draw.text((30, 25), badge_label, fill="#FFFFFF", font=badge_font)

        draw.text((24, height - 80), actor_name[:28], fill="#F9FAFB", font=title_font)
        draw.text((24, height - 44), archetype[:42], fill="#9CA3AF", font=sub_font)

        if destination is None:
            tmp_dir = self.talent_bank_dir / "_generated_previews"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            destination = tmp_dir / f"{slugify_id(actor_name)}_{variant}.png"

        destination.parent.mkdir(parents=True, exist_ok=True)
        img.save(destination, format="PNG")
        return destination

    def seed_sample_actors(self) -> list[ActorProfile]:
        """Membuat 3 aktor contoh permanen di Talent Bank agar pengguna bisa langsung uji alur."""
        samples = [
            (
                ActorProfile(
                    actor_id="raka_pratama",
                    name="Raka Pratama",
                    role_archetype="Detektif Investigasi",
                    age_gender="Pria Indonesia, 33 tahun",
                    visual_anchor=(
                        "Pria Indonesia usia 33 tahun, rahang tegas, mata cokelat tajam dengan sedikit lingkaran lelah, "
                        "rambut hitam pendek agak berantakan disisir ke samping, kumis tipis terawat, kulit sawo matang, "
                        "bekas luka halus kecil di pelipis kanan."
                    ),
                    default_outfit="Jaket bomber kulit cokelat tua di atas kaus hitam polos, jam tangan kulit klasik, celana chino gelap",
                    voice_id="Charon",
                    voice_style="Bariton tenang, tegas, penuh perhitungan",
                    notes="Protagonis utama serial thriller & misteri urban.",
                ),
                "#4F46E5",
            ),
            (
                ActorProfile(
                    actor_id="nadia_kirana",
                    name="Nadia Kirana",
                    role_archetype="Analis Forensik & Jurnalis",
                    age_gender="Wanita Indonesia, 28 tahun",
                    visual_anchor=(
                        "Wanita Indonesia usia 28 tahun, wajah oval ekspresif, mata gelap cerdas berkacamata tipis bingkai emas, "
                        "rambut hitam sebahu bergelombang rapi, kulit kuning langsat natural, tatapan fokus dan percaya diri."
                    ),
                    default_outfit="Blazer abu-abu arang modern, turtleneck krem lembut, lanyard kartu pers, celana bahan hitam",
                    voice_id="Fola",
                    voice_style="Jernih, artikulatif, hangat namun lugas",
                    notes="Partner investigasi yang analitis dan cepat mengambil keputusan.",
                ),
                "#0EA5E9",
            ),
            (
                ActorProfile(
                    actor_id="bima_suryo",
                    name="Bima Suryo",
                    role_archetype="Antagonis / Eksekutif Misterius",
                    age_gender="Pria Indonesia, 42 tahun",
                    visual_anchor=(
                        "Pria Indonesia usia 42 tahun, rambut hitam klimis dengan sedikit uban di pelipis, "
                        "alis tebal, senyum dingin penuh kalkulasi, postur tegap berwibawa, kulit kecokelatan bersih."
                    ),
                    default_outfit="Jas wol hitam tailored, kemeja abu gelap tanpa dasi, pin kerah perak minimalis",
                    voice_id="Fenrir",
                    voice_style="Rendah, lambat, mengintimidasi secara halus",
                    notes="Tokoh berpengaruh di balik konspirasi korporasi.",
                ),
                "#D97706",
            ),
        ]

        created: list[ActorProfile] = []
        for profile, color in samples:
            if self.get_actor(profile.actor_id) is not None:
                created.append(self.get_actor(profile.actor_id))  # type: ignore[arg-type]
                continue
            target_dir = self.actor_dir(profile.actor_id)
            target_dir.mkdir(parents=True, exist_ok=True)
            front_path = self.generate_mock_actor_portrait(
                actor_name=profile.name,
                archetype=profile.role_archetype,
                accent_hex=color,
                variant="front",
                destination=target_dir / "front.png",
            )
            full_path = self.generate_mock_actor_portrait(
                actor_name=profile.name,
                archetype=profile.role_archetype,
                accent_hex=color,
                variant="full_body",
                destination=target_dir / "full_body.png",
            )
            saved = self.save_actor(profile, front_image_src=front_path, full_body_image_src=full_path)
            created.append(saved)
        return created

    # ------------------------------------------------------------------
    # Project / Episode Folder & SQLite CRUD
    # ------------------------------------------------------------------

    def build_project_slug(self, series_title: str, episode_number: int) -> str:
        base = slugify_id(f"{series_title}_ep{episode_number:02d}", fallback="episode")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{base}_{stamp}"

    def project_dir(self, project_slug: str) -> Path:
        return self.projects_dir / slugify_id(project_slug, fallback="episode")

    def create_project_workspace(self, project_slug: str) -> dict[str, Path]:
        root = self.project_dir(project_slug)
        frames = root / "frames"
        clips = root / "clips"
        audio = root / "audio"
        for folder in (root, frames, clips, audio):
            folder.mkdir(parents=True, exist_ok=True)
        return {
            "root": root,
            "frames": frames,
            "clips": clips,
            "audio": audio,
            "script": root / "script.json",
            "final_output": root / "final_output.mp4",
        }

    def save_episode_script(self, script: EpisodeScript) -> Path:
        paths = self.create_project_workspace(script.project_slug)
        script.updated_at = utc_now_iso()
        paths["script"].write_text(script.model_dump_json(indent=2), encoding="utf-8")
        return paths["script"]

    def load_episode_script(self, project_slug: str) -> Optional[EpisodeScript]:
        script_path = self.project_dir(project_slug) / "script.json"
        if not script_path.exists():
            return None
        data = json.loads(script_path.read_text(encoding="utf-8"))
        return EpisodeScript.model_validate(data)

    def upsert_project_record(
        self,
        script: EpisodeScript,
        mock_mode: bool,
        final_video_path: Optional[str] = None,
        duration_seconds: Optional[float] = None,
    ) -> ProjectRecord:
        now = utc_now_iso()
        dur = float(duration_seconds) if duration_seconds is not None else float(script.total_estimated_duration)
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM projects WHERE project_slug = ?",
                (script.project_slug,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO projects (
                        project_slug, series_title, episode_number, episode_title,
                        genre, aspect_ratio, scene_count, status,
                        final_video_path, duration_seconds, mock_mode, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        script.project_slug,
                        script.series_title,
                        script.episode_number,
                        script.episode_title,
                        script.genre,
                        script.aspect_ratio,
                        len(script.scenes),
                        script.status,
                        final_video_path,
                        dur,
                        1 if mock_mode else 0,
                        script.created_at or now,
                        now,
                    ),
                )
            else:
                kept_video = final_video_path if final_video_path is not None else existing["final_video_path"]
                conn.execute(
                    """
                    UPDATE projects
                    SET series_title = ?, episode_number = ?, episode_title = ?,
                        genre = ?, aspect_ratio = ?, scene_count = ?, status = ?,
                        final_video_path = ?, duration_seconds = ?, mock_mode = ?, updated_at = ?
                    WHERE project_slug = ?
                    """,
                    (
                        script.series_title,
                        script.episode_number,
                        script.episode_title,
                        script.genre,
                        script.aspect_ratio,
                        len(script.scenes),
                        script.status,
                        kept_video,
                        dur,
                        1 if mock_mode else 0,
                        now,
                        script.project_slug,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM projects WHERE project_slug = ?",
                (script.project_slug,),
            ).fetchone()
        return self._row_to_project(row)

    def list_projects(self, status_filter: Optional[str] = None, search_query: str = "") -> list[ProjectRecord]:
        sql = "SELECT * FROM projects WHERE 1=1"
        params: list[object] = []
        if status_filter and status_filter != "all":
            sql += " AND status = ?"
            params.append(status_filter)
        if search_query.strip():
            q = f"%{search_query.strip().lower()}%"
            sql += " AND (LOWER(series_title) LIKE ? OR LOWER(episode_title) LIKE ? OR LOWER(project_slug) LIKE ?)"
            params.extend([q, q, q])
        sql += " ORDER BY updated_at DESC, id DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_project(r) for r in rows]

    def get_project(self, project_slug: str) -> Optional[ProjectRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_slug = ?",
                (project_slug,),
            ).fetchone()
        return self._row_to_project(row) if row else None

    def delete_project(self, project_slug: str, delete_files: bool = True) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE project_slug = ?", (project_slug,))
            deleted = cur.rowcount > 0
        if delete_files:
            pdir = self.project_dir(project_slug)
            if pdir.exists():
                shutil.rmtree(pdir)
        return deleted

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> ProjectRecord:
        return ProjectRecord(
            id=row["id"],
            project_slug=row["project_slug"],
            series_title=row["series_title"],
            episode_number=row["episode_number"],
            episode_title=row["episode_title"],
            genre=row["genre"],
            aspect_ratio=row["aspect_ratio"],
            scene_count=row["scene_count"],
            status=row["status"],
            final_video_path=row["final_video_path"],
            duration_seconds=float(row["duration_seconds"] or 0.0),
            mock_mode=bool(row["mock_mode"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------
    # Theme Presets CRUD (Tema Tersimpan di SQLite)
    # ------------------------------------------------------------------

    def ensure_default_themes(self) -> None:
        """Menyimpan tema bawaan (Presenter AI, Drama AI, Info Fakta Unik AI, dll.) jika belum ada."""
        now = utc_now_iso()
        defaults = [
            ThemePreset(
                theme_id="presenter_ai",
                name="Presenter AI",
                description="Host / News Anchor profesional di studio siaran modern — cocok untuk berita, tech update, dan edukasi.",
                default_series_title="Studio Berita AI",
                genre="Berita & Presentasi",
                visual_style=(
                    "Modern broadcast TV news studio, crisp softbox key lighting, subtle blue-amber LED backdrop, "
                    "shallow depth of field, sharp 4K broadcast camera look, clean professional framing"
                ),
                aspect_ratio="16:9",
                default_num_scenes=3,
                default_idea="Perkembangan teknologi baterai solid-state yang mampu mengisi penuh mobil listrik hanya dalam 5 menit.",
                showrunner_instruction=(
                    "Gaya PRESENTASI HOST / PRESENTER: Gunakan 1 pembawa acara utama dari Talent Bank yang berbicara "
                    "langsung ke kamera (direct-to-camera) dengan struktur: Scene 1 Opening Hook & Headline, "
                    "Scene 2 Penjelasan Inti & Dampak, Scene 3 Kesimpulan & Penutup interaktif. Kalimat padat, lugas, dan profesional."
                ),
                director_instruction=(
                    "Framing medium close-up presenter menghadap langsung ke kamera dengan kontak mata hangat, "
                    "gestur tangan profesional natural, pencahayaan studio broadcast 3-titik, latar studio berita modern."
                ),
                is_builtin=True,
                created_at=now,
                updated_at=now,
            ),
            ThemePreset(
                theme_id="drama_ai",
                name="Drama AI",
                description="Serial drama sinematik antar karakter dengan konflik emosional, dialog intens, dan cliffhanger.",
                default_series_title="Bayangan Kota Jakarta",
                genre="Drama Thriller",
                visual_style=(
                    "Cinematic 35mm film photography, moody dramatic chiaroscuro lighting, natural skin textures, "
                    "anamorphic bokeh, 4K realistic cinema color grading"
                ),
                aspect_ratio="16:9",
                default_num_scenes=4,
                default_idea=(
                    "Seorang detektif menemukan kebocoran data server rahasia di tengah malam hujan yang mengarah "
                    "langsung ke eksekutif puncak perusahaan energi."
                ),
                showrunner_instruction=(
                    "Gaya SERIAL DRAMA SINEMATIK: Libatkan interaksi & dialog dramatis antar aktor terpilih dari Talent Bank "
                    "dengan alur: Pembukaan atmosfer -> Penemuan konflik -> Konfrontasi tegang -> Klimaks cliffhanger."
                ),
                director_instruction=(
                    "Komposisi sinematik film layar lebar (over-the-shoulder, slow dolly-in, close-up ekspresi emosional), "
                    "hindari tatapan langsung ke kamera kecuali untuk efek dramatis khusus."
                ),
                is_builtin=True,
                created_at=now,
                updated_at=now,
            ),
            ThemePreset(
                theme_id="info_fakta_unik_ai",
                name="Info Fakta Unik AI",
                description="Format viral vertikal (9:16) 'Tahukah Kamu?' dengan hook cepat, fakta mengejutkan, dan visual dinamis.",
                default_series_title="Tahukah Kamu? Fakta Unik",
                genre="Edukasi & Fakta Unik",
                visual_style=(
                    "Vibrant high-contrast editorial cinematography, crisp ultra-detailed visual storytelling, "
                    "dynamic studio rim lighting, clean modern documentary look, 4K vertical 9:16"
                ),
                aspect_ratio="9:16",
                default_num_scenes=4,
                default_idea="Kenapa gurita memiliki 3 jantung, 9 otak, dan darah berwarna biru yang membuatnya bisa bertahan di laut dalam?",
                showrunner_instruction=(
                    "Gaya KONTEN SHORT / REELS FAKTA UNIK: Ritme cepat dan bikin penasaran! "
                    "Scene 1 wajib dibuka dengan hook pertanyaan mengejutkan ('Tahukah kamu...?'), "
                    "Scene 2 & 3 memaparkan fakta inti yang mudah dicerna dalam 1-2 kalimat singkat, "
                    "Scene 4 penutup mind-blowing & ajakan ikuti episode berikutnya."
                ),
                director_instruction=(
                    "Komposisi vertikal 9:16 energik dan fokus pada ekspresi antusias host/aktor + elemen latar visual relevan "
                    "yang mendukung fakta unik, gerakan kamera dinamis ringan."
                ),
                is_builtin=True,
                created_at=now,
                updated_at=now,
            ),
            ThemePreset(
                theme_id="review_produk_ai",
                name="Review & Promosi AI",
                description="Presentasi produk / promosi brand dengan struktur Hook Masalah -> Solusi -> Keunggulan -> CTA.",
                default_series_title="Showcase & Review AI",
                genre="Komersial & Review",
                visual_style=(
                    "Clean commercial studio photography, warm inviting daylight key light, minimalist modern desk backdrop, "
                    "crisp commercial lens bokeh, 4K advertisement quality"
                ),
                aspect_ratio="9:16",
                default_num_scenes=3,
                default_idea="Review headphone peredam bising generasi baru dengan baterai 60 jam yang cocok untuk kerja fokus dan traveling.",
                showrunner_instruction=(
                    "Gaya PROMOSI & REVIEW: Aktor berbicara ramah dan meyakinkan ke kamera dengan struktur: "
                    "Scene 1 Hook masalah sehari-hari, Scene 2 Demo & keunggulan utama, Scene 3 Kesimpulan & Call-to-Action jelas."
                ),
                director_instruction=(
                    "Pencahayaan komersial cerah dan bersih, ekspresi aktor ramah dan meyakinkan menghadap kamera, "
                    "fokus tajam dengan latar meja studio estetik."
                ),
                is_builtin=True,
                created_at=now,
                updated_at=now,
            ),
            ThemePreset(
                theme_id="misteri_horor_ai",
                name="Misteri & Horor AI",
                description="Storytelling mencekam bernuansa gelap dengan tempo perlahan, atmosfer tegang, dan twist akhir.",
                default_series_title="Arsip Malam Misteri",
                genre="Misteri Horor",
                visual_style=(
                    "Atmospheric dark thriller cinematography, foggy moonlight and dim tungsten practical lights, "
                    "high contrast shadows, subtle film grain, suspenseful 4K cinema look"
                ),
                aspect_ratio="16:9",
                default_num_scenes=4,
                default_idea="Penjaga arsip tua menemukan kaset rekaman tahun 1998 yang memuat suara langkah kaki di ruangan yang seharusnya kosong.",
                showrunner_instruction=(
                    "Gaya STORYTELLING MISTERI / HOROR: Bangun ketegangan perlahan lewat detail suara dan suasana sunyi, "
                    "dialog pendek penuh rasa curiga, diakhiri twist mengejutkan di scene terakhir."
                ),
                director_instruction=(
                    "Pencahayaan low-key gelap dengan bayangan dramatis, pergerakan kamera sangat lambat (creeping push-in), "
                    "ekspresi tegang dan waspada, nuansa audio ambient sunyi yang mencekam."
                ),
                is_builtin=True,
                created_at=now,
                updated_at=now,
            ),
        ]

        with self._connect() as conn:
            for theme in defaults:
                exists = conn.execute(
                    "SELECT 1 FROM themes WHERE theme_id = ?",
                    (theme.theme_id,),
                ).fetchone()
                if exists is None:
                    self._insert_theme_row(conn, theme)

    @staticmethod
    def _insert_theme_row(conn: sqlite3.Connection, theme: ThemePreset) -> None:
        conn.execute(
            """
            INSERT INTO themes (
                theme_id, name, description, default_series_title, genre,
                visual_style, aspect_ratio, default_num_scenes, default_idea,
                showrunner_instruction, director_instruction, is_builtin,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                theme.theme_id,
                theme.name,
                theme.description,
                theme.default_series_title,
                theme.genre,
                theme.visual_style,
                theme.aspect_ratio,
                theme.default_num_scenes,
                theme.default_idea,
                theme.showrunner_instruction,
                theme.director_instruction,
                1 if theme.is_builtin else 0,
                theme.created_at,
                theme.updated_at,
            ),
        )

    def list_themes(self) -> list[ThemePreset]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM themes ORDER BY is_builtin DESC, LOWER(name) ASC"
            ).fetchall()
        return [self._row_to_theme(r) for r in rows]

    def get_theme(self, theme_id: str) -> Optional[ThemePreset]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM themes WHERE theme_id = ?",
                (slugify_id(theme_id, fallback=""),),
            ).fetchone()
        return self._row_to_theme(row) if row else None

    def save_theme(self, theme: ThemePreset) -> ThemePreset:
        now = utc_now_iso()
        theme.updated_at = now
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT is_builtin, created_at FROM themes WHERE theme_id = ?",
                (theme.theme_id,),
            ).fetchone()
            if existing is None:
                theme.created_at = theme.created_at or now
                self._insert_theme_row(conn, theme)
            else:
                # Pertahankan flag builtin jika mengedit tema bawaan
                is_builtin = 1 if (existing["is_builtin"] or theme.is_builtin) else 0
                conn.execute(
                    """
                    UPDATE themes
                    SET name = ?, description = ?, default_series_title = ?, genre = ?,
                        visual_style = ?, aspect_ratio = ?, default_num_scenes = ?,
                        default_idea = ?, showrunner_instruction = ?, director_instruction = ?,
                        is_builtin = ?, updated_at = ?
                    WHERE theme_id = ?
                    """,
                    (
                        theme.name,
                        theme.description,
                        theme.default_series_title,
                        theme.genre,
                        theme.visual_style,
                        theme.aspect_ratio,
                        theme.default_num_scenes,
                        theme.default_idea,
                        theme.showrunner_instruction,
                        theme.director_instruction,
                        is_builtin,
                        now,
                        theme.theme_id,
                    ),
                )
            row = conn.execute("SELECT * FROM themes WHERE theme_id = ?", (theme.theme_id,)).fetchone()
        return self._row_to_theme(row)

    def delete_theme(self, theme_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT is_builtin FROM themes WHERE theme_id = ?", (theme_id,)).fetchone()
            if row is None:
                return False
            if row["is_builtin"]:
                raise ValueError("Tema bawaan tidak dapat dihapus. Anda dapat menyimpan salinan tema kustom baru.")
            cur = conn.execute("DELETE FROM themes WHERE theme_id = ?", (theme_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_theme(row: sqlite3.Row) -> ThemePreset:
        aspect = row["aspect_ratio"] if row["aspect_ratio"] in ("16:9", "9:16") else "16:9"
        return ThemePreset(
            theme_id=row["theme_id"],
            name=row["name"],
            description=row["description"] or "",
            default_series_title=row["default_series_title"] or "Serial AI Studio",
            genre=row["genre"] or "Drama",
            visual_style=row["visual_style"],
            aspect_ratio=aspect,
            default_num_scenes=int(row["default_num_scenes"] or 3),
            default_idea=row["default_idea"] or "",
            showrunner_instruction=row["showrunner_instruction"] or "",
            director_instruction=row["director_instruction"] or "",
            is_builtin=bool(row["is_builtin"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

