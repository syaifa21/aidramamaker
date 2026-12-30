"""Agent 1 (Showrunner): Auto-generate ide/prompt tema & menyusun EpisodeScript terstruktur."""

from __future__ import annotations

import json
import random
import re
from typing import Callable, Optional

from pydantic import BaseModel, Field

from core.config import AppConfig, run_with_retry
from core.schemas import (
    ActorProfile,
    DialogueLine,
    EpisodeScript,
    Scene,
    ShowrunnerDraft,
    ThemePreset,
    utc_now_iso,
)
from core.storage import StudioStorage

LogCallback = Callable[[str], None]


class ThemeIdeaOutput(BaseModel):
    """Output terstruktur untuk fitur Auto-Generate Ide & Prompt per Tema."""

    episode_title: str = Field(..., min_length=3, max_length=160)
    idea: str = Field(..., min_length=10, max_length=1200)
    visual_style: str = Field(..., min_length=10, max_length=500)
    showrunner_instruction: str = Field(..., min_length=10, max_length=1200)
    director_instruction: str = Field(..., min_length=10, max_length=1200)


MOCK_THEME_IDEAS: dict[str, list[tuple[str, str]]] = {
    "presenter_ai": [
        (
            "Revolusi Baterai 5 Menit untuk Kendaraan Listrik",
            "Laporan khusus tentang terobosan baterai solid-state generasi baru yang mampu mengisi daya mobil listrik dari 10% ke 90% hanya dalam 5 menit.",
        ),
        (
            "AI Asisten Medis Mulai Dipakai di Rumah Sakit",
            "Berita teknologi terkini tentang bagaimana sistem AI membantu dokter mendeteksi penyakit langka 3 kali lebih cepat dengan akurasi tinggi.",
        ),
        (
            "Tren Kota Pintar Berbasis Energi Surya di Asia Tenggara",
            "Liputan studio mengenai desain kota pintar masa depan yang memanfaatkan panel surya transparan di jendela gedung pencakar langit.",
        ),
    ],
    "drama_ai": [
        (
            "Kebocoran Server Tengah Malam",
            "Seorang detektif menemukan kebocoran data server rahasia di tengah malam hujan yang mengarah langsung ke eksekutif puncak perusahaan energi.",
        ),
        (
            "Surat Rahasia di Brankas Tua",
            "Saat menyelidiki kasus hilangnya seorang saksi kunci, dua penyelidik menemukan surat bertanggal sepuluh tahun lalu yang mengancam reputasi keluarga besar.",
        ),
        (
            "Janji di Stasiun Terakhir",
            "Pertemuan tak terduga di peron stasiun malam hari memaksa dua mantan rekan membongkar pengkhianatan yang pernah memisahkan mereka.",
        ),
    ],
    "info_fakta_unik_ai": [
        (
            "Rahasia Gurita: 3 Jantung & Darah Biru",
            "Tahukah kamu kenapa gurita punya 3 jantung, 9 otak, dan darah berwarna biru berbasis tembaga untuk bertahan di dasar laut super dingin?",
        ),
        (
            "Madu Asli Tidak Pernah Basi Selama 3.000 Tahun",
            "Fakta sains mengejutkan tentang mengapa madu yang ditemukan di makam Mesir kuno berusia ribuan tahun masih aman dan belum membusuk.",
        ),
        (
            "Satu Hari di Planet Venus Lebih Lama dari Setahunnya",
            "Fakta unik luar angkasa: rotasi Venus sangat lambat sampai-sampai satu kali putaran porosnya lebih lama daripada satu kali mengelilingi Matahari.",
        ),
    ],
    "review_produk_ai": [
        (
            "Headphone Peredam Bising Baterai 60 Jam",
            "Review mendalam headphone noise-cancelling terbaru dengan bobot super ringan dan daya tahan 60 jam yang ideal untuk kerja fokus dan perjalanan jauh.",
        ),
        (
            "Smartwatch Kesehatan dengan Sensor Tidur Akurat",
            "Ulasan jujur smartwatch generasi baru yang mampu memantau kualitas tidur, detak jantung, dan notifikasi penting tanpa perlu dicas tiap hari.",
        ),
    ],
    "misteri_horor_ai": [
        (
            "Kaset Rekaman Ruang Arsip 1998",
            "Penjaga arsip tua menemukan kaset rekaman tahun 1998 yang memuat suara langkah kaki di ruangan tertutup yang seharusnya kosong.",
        ),
        (
            "Lampu Lantai 13 yang Menyala Sendiri",
            "Setiap pukul 02.15 dini hari, kamera pengawas merekam satu lampu lorong lantai 13 menyala sendiri tepat sebelum lift berhenti tanpa penumpang.",
        ),
    ],
}


def _extract_json_block(raw_text: str) -> str:
    """Membersihkan wrapper markdown ```json ... ``` bila model mengembalikan blok kode."""
    cleaned = raw_text.strip()
    match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


class ShowrunnerAgent:
    """Agent 1: Auto-generate prompt tema & menyusun naskah serial, scene, casting, dan dialog."""

    def __init__(self, config: AppConfig, storage: StudioStorage) -> None:
        self.config = config
        self.storage = storage
        self._idea_cursor: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Auto-Generate Ide & Prompt Siap Pakai per Tema
    # ------------------------------------------------------------------

    def auto_generate_prompt_for_theme(
        self,
        theme: ThemePreset,
        actors: Optional[list[ActorProfile]] = None,
        mock_mode: Optional[bool] = None,
        log_cb: Optional[LogCallback] = None,
    ) -> dict[str, str]:
        """Menghasilkan ide segar, judul episode, visual style, dan instruksi prompt khusus untuk tema terpilih."""
        use_mock = self.config.mock_mode if mock_mode is None else mock_mode

        def log(msg: str) -> None:
            if log_cb:
                log_cb(msg)

        if use_mock:
            log(f"[Auto-Prompt | MOCK] Menghasilkan ide & prompt khusus untuk tema '{theme.name}'...")
            pool = MOCK_THEME_IDEAS.get(theme.theme_id)
            if pool:
                idx = self._idea_cursor.get(theme.theme_id, 0) % len(pool)
                self._idea_cursor[theme.theme_id] = idx + 1
                ep_title, idea_text = pool[idx]
            else:
                # Untuk tema kustom buatan user
                ep_title = f"Edisi Spesial: {theme.name}"
                idea_text = theme.default_idea or (
                    f"Konten video bertema '{theme.name}' ({theme.genre}) yang memikat penonton sejak 3 detik pertama "
                    f"dan menghadirkan pesan berkesan hingga akhir."
                )

            actor_hint = (
                f" Dibawakan oleh {', '.join(a.name for a in actors[:3])} dari Talent Bank."
                if actors
                else ""
            )
            return {
                "episode_title": ep_title,
                "idea": f"{idea_text}{actor_hint}".strip(),
                "visual_style": theme.visual_style,
                "showrunner_instruction": theme.showrunner_instruction
                or f"Susun naskah sesuai format tema '{theme.name}' ({theme.genre}) dengan ritme tajam & dialog alami.",
                "director_instruction": theme.director_instruction
                or f"Terapkan pencahayaan dan framing khas '{theme.name}' sambil menjaga konsistensi wajah aktor Talent Bank.",
            }

        if not self.config.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY belum diisi di file .env. Aktifkan MOCK_MODE=True atau isi GEMINI_API_KEY."
            )

        log(f"[Auto-Prompt | LIVE] Memanggil {self.config.gemini_text_model} (hemat token) untuk tema '{theme.name}'...")
        from google import genai

        client = genai.Client(api_key=self.config.gemini_api_key)
        cast_names = ", ".join(f"{a.name}({a.role_archetype})" for a in (actors or [])) or "Host AI"
        seed_nonce = random.randint(1000, 9999)

        # Prompt ringkas & padat — skema JSON sudah ditegakkan otomatis lewat response_format (hemat ~50% token)
        prompt = (
            f"Role: Creative Producer viral ID (variasi #{seed_nonce}).\n"
            f"Tema:{theme.name}|Genre:{theme.genre}|Ratio:{theme.aspect_ratio}|Cast:{cast_names}\n"
            f"StyleRef:{theme.visual_style[:180]}\n"
            "Tugas: Buat 1 konsep segar (hook 3 detik kuat, cocok IG/TikTok/FB/YT).\n"
            "Aturan: episode_title & idea (ID, tajam, 2 kalimat); visual_style (EN, ringkas kamera+cahaya); "
            "showrunner_instruction & director_instruction (ID, <=2 kalimat padat)."
        )

        interaction = run_with_retry(
            lambda: client.interactions.create(
                model=self.config.gemini_text_model,
                input=prompt,
                generation_config={"thinking_level": "minimal"},
                response_format=ThemeIdeaOutput.model_json_schema(),
            )
        )
        raw_text = interaction.output_text or ""
        if not raw_text.strip():
            raise RuntimeError("API tidak mengembalikan ide/prompt tema.")

        parsed = ThemeIdeaOutput.model_validate_json(_extract_json_block(raw_text))
        log(f"[Auto-Prompt] Ide & prompt untuk tema '{theme.name}' siap dipakai.")
        return parsed.model_dump()

    # ------------------------------------------------------------------
    # Generate Episode Script (Theme-Aware)
    # ------------------------------------------------------------------

    def generate_script(
        self,
        series_title: str,
        episode_number: int,
        idea: str,
        actors: list[ActorProfile],
        episode_title: str = "",
        genre: str = "Drama Thriller",
        visual_style: str = "Cinematic 35mm film photography, moody lighting, realistic skin texture, 4K",
        visual_style_preset: str = "realistic_human",
        aspect_ratio: str = "16:9",
        num_scenes: int = 4,
        theme: Optional[ThemePreset] = None,
        showrunner_instruction: str = "",
        director_instruction: str = "",
        mock_mode: Optional[bool] = None,
        log_cb: Optional[LogCallback] = None,
    ) -> EpisodeScript:
        """Menghasilkan EpisodeScript tervalidasi Pydantic v2 sesuai Tema & Style terpilih."""
        if not actors:
            raise ValueError("Pilih minimal 1 aktor dari Talent Bank sebelum menjalankan Showrunner.")
        if not idea.strip():
            raise ValueError("Ide cerita / premis episode tidak boleh kosong.")

        use_mock = self.config.mock_mode if mock_mode is None else mock_mode
        clamped_scenes = max(2, min(10, int(num_scenes)))
        ratio = "9:16" if aspect_ratio == "9:16" else "16:9"
        project_slug = self.storage.build_project_slug(series_title or "Serial_AI", episode_number)

        theme_id = theme.theme_id if theme else "drama_ai"
        theme_name = theme.name if theme else "Drama AI"
        eff_showrunner_instr = (showrunner_instruction or (theme.showrunner_instruction if theme else "")).strip()
        eff_director_instr = (director_instruction or (theme.director_instruction if theme else "")).strip()

        def log(msg: str) -> None:
            if log_cb:
                log_cb(msg)

        if use_mock:
            log(
                f"[Showrunner | MOCK | Tema: {theme_name}] Menyusun naskah {clamped_scenes} scene untuk '{series_title}' Ep. {episode_number}..."
            )
            script = self._generate_mock_script(
                project_slug=project_slug,
                series_title=series_title.strip() or "Serial AI Tanpa Judul",
                episode_number=episode_number,
                episode_title=episode_title.strip(),
                idea=idea.strip(),
                genre=genre.strip() or "Drama",
                visual_style=visual_style.strip(),
                aspect_ratio=ratio,
                num_scenes=clamped_scenes,
                actors=actors,
                theme_id=theme_id,
                theme_name=theme_name,
                director_instruction=eff_director_instr,
            )
        else:
            log(
                f"[Showrunner | LIVE | Tema: {theme_name}] Memanggil {self.config.gemini_text_model} untuk menyusun naskah {clamped_scenes} scene..."
            )
            script = self._generate_live_script(
                project_slug=project_slug,
                series_title=series_title.strip() or "Serial AI Tanpa Judul",
                episode_number=episode_number,
                episode_title=episode_title.strip(),
                idea=idea.strip(),
                genre=genre.strip() or "Drama",
                visual_style=visual_style.strip(),
                aspect_ratio=ratio,
                num_scenes=clamped_scenes,
                actors=actors,
                theme_id=theme_id,
                theme_name=theme_name,
                showrunner_instruction=eff_showrunner_instr,
                director_instruction=eff_director_instr,
            )

        script.visual_style_preset = visual_style_preset or "realistic_human"
        self.storage.save_episode_script(script)
        self.storage.upsert_project_record(script, mock_mode=use_mock)
        log(f"[Showrunner] Naskah selesai & tersimpan di projects/{script.project_slug}/script.json.")
        return script

    def _build_theme_mock_beats(
        self,
        theme_id: str,
        short_idea: str,
        actors: list[ActorProfile],
    ) -> list[tuple]:
        lead = actors[0]
        partner = actors[1] if len(actors) > 1 else actors[0]
        rival = actors[2] if len(actors) > 2 else partner

        if theme_id == "presenter_ai":
            return [
                (
                    "Opening Hook & Headline",
                    "Studio berita televisi modern dengan layar LED besar dan meja presenter",
                    "Studio indoor terang",
                    "Medium close-up eye-level langsung ke kamera, pencahayaan softbox broadcast 3-titik",
                    "Profesional & informatif",
                    [lead.actor_id],
                    f"{lead.name} duduk tegap di meja presenter sambil tersenyum ramah ke kamera, membuka segmen berita utama tentang: {short_idea}.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text=f"Halo pemirsa! Hari ini kita membahas kabar penting soal {short_idea[:62]}.",
                            emotion="profesional dan hangat",
                        )
                    ],
                    6,
                ),
                (
                    "Penjelasan Inti & Dampak",
                    "Studio berita modern dengan grafis latar belakang biru-emas yang elegan",
                    "Studio indoor terang",
                    "Slight slow push-in medium shot presenter menghadap kamera dengan gestur tangan natural",
                    "Meyakinkan & analitis",
                    [lead.actor_id],
                    f"{lead.name} menggerakkan tangan secara natural saat memaparkan poin inti dan dampaknya bagi masyarakat luas.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Inovasi ini bukan sekadar tren sesaat, melainkan perubahan besar yang langsung terasa dalam kehidupan sehari-hari.",
                            emotion="jelas dan meyakinkan",
                        )
                    ],
                    6,
                ),
                (
                    "Kesimpulan & Closing Presenter",
                    "Wide-to-medium shot studio siaran dengan pencahayaan hangat profesional",
                    "Studio indoor terang",
                    "Smooth pull-back medium shot, presenter menatap kamera penuh percaya diri",
                    "Ramah & interaktif",
                    [lead.actor_id],
                    f"{lead.name} merangkum inti pembahasan dan menutup segmen sambil mengajak penonton berdiskusi di kolom komentar.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Bagaimana menurut Anda? Tulis pendapat Anda di komentar dan sampai jumpa di pembaruan berita berikutnya!",
                            emotion="ramah dan optimis",
                        )
                    ],
                    5,
                ),
            ]

        if theme_id == "info_fakta_unik_ai":
            return [
                (
                    "Hook: Tahukah Kamu?",
                    "Latar studio kreatif gelap dengan aksen neon biru dan visual ilustrasi topik",
                    "Studio dinamis",
                    "Energetic close-up langsung ke kamera, slight zoom-in cepat, rim light kontras tinggi",
                    "Penasaran & energik",
                    [lead.actor_id],
                    f"{lead.name} mencondongkan badan sedikit ke kamera dengan ekspresi antusias melontarkan pertanyaan pemantik tentang: {short_idea}.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text=f"Tahukah kamu fakta luar biasa ini? Ternyata {short_idea[:62]}!",
                            emotion="antusias dan memancing penasaran",
                        )
                    ],
                    5,
                ),
                (
                    "Fakta Mengejutkan #1",
                    "Set visual dokumenter modern dengan pencahayaan editorial tajam",
                    "Studio dinamis",
                    "Dynamic medium close-up, pergerakan kamera halus ke samping, bokeh tajam",
                    "Informatif & seru",
                    [lead.actor_id],
                    f"{lead.name} menjelaskan fakta ilmiah pertama dengan gestur ekspresif dan ritme bicara cepat yang mudah dipahami.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Banyak orang mengira ini cuma mitos, padahal para peneliti sudah membuktikan mekanismenya secara nyata.",
                            emotion="ekspresif dan cepat",
                        )
                    ],
                    5,
                ),
                (
                    "Fakta Sains & Detail Unik #2",
                    "Ruang visual modern dengan cahaya aksen cyan dan keemasan",
                    "Studio dinamis",
                    "Crisp medium shot dengan transisi angle sedikit low-angle agar terasa epik",
                    "Mengagumkan",
                    [partner.actor_id],
                    f"{partner.name} menambahkan detail paling mind-blowing yang jarang diketahui orang tentang topik ini.",
                    [
                        DialogueLine(
                            actor_id=partner.actor_id,
                            actor_name=partner.name,
                            text="Dan bagian paling uniknya, kemampuan ini tidak dimiliki oleh spesies atau fenomena lain mana pun di dunia!",
                            emotion="kagum dan tegas",
                        )
                    ],
                    5,
                ),
                (
                    "Kesimpulan & Ajakan Follow",
                    "Studio kreatif modern dengan pencahayaan hangat cerah",
                    "Studio dinamis",
                    "Clean center-framed medium close-up, senyum ramah menghadap kamera",
                    "Menyenangkan & mengajak",
                    [lead.actor_id],
                    f"{lead.name} tersenyum ke kamera memberi penutup singkat yang membekas dan mengajak penonton mengikuti episode fakta unik berikutnya.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Keren banget, kan? Simpan video ini dan ikuti serial kami untuk fakta unik menarik lainnya besok!",
                            emotion="ceria dan ramah",
                        )
                    ],
                    5,
                ),
            ]

        if theme_id == "review_produk_ai":
            return [
                (
                    "Hook Masalah Sehari-hari",
                    "Meja kerja minimalis terang bergaya studio kreatif modern",
                    "Siang hari cerah",
                    "Clean medium close-up menghadap kamera, soft daylight key light",
                    "Relatable & ramah",
                    [lead.actor_id],
                    f"{lead.name} menyapa kamera di meja studio estetik, mengangkat masalah yang sering dialami pengguna terkait: {short_idea}.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Capek dengan perangkat yang cepat habis baterai saat kerja penting? Ini solusi yang wajib kamu lihat.",
                            emotion="ramah dan meyakinkan",
                        )
                    ],
                    5,
                ),
                (
                    "Demo & Keunggulan Utama",
                    "Meja review studio modern dengan pencahayaan komersial bersih",
                    "Siang hari cerah",
                    "Smooth orbit medium shot fokus pada ekspresi puas presenter dan detail visual",
                    "Antusias & terpercaya",
                    [lead.actor_id],
                    f"{lead.name} memperlihatkan keunggulan utama produk secara meyakinkan dengan ekspresi antusias.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text=f"Keunggulannya langsung terasa: {short_idea[:65]} — praktis dan nyaman dipakai seharian.",
                            emotion="antusias dan jelas",
                        )
                    ],
                    6,
                ),
                (
                    "Kesimpulan & Call-to-Action",
                    "Studio komersial cerah minimalis dengan bokeh hangat",
                    "Siang hari cerah",
                    "Steady medium close-up langsung ke kamera",
                    "Persuasif & positif",
                    [lead.actor_id],
                    f"{lead.name} tersenyum puas menutup ulasan dengan ajakan mencoba produk.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Worth it banget untuk menunjang produktivitas harian kamu. Cek detail lengkapnya sekarang juga!",
                            emotion="positif dan persuasif",
                        )
                    ],
                    5,
                ),
            ]

        if theme_id == "misteri_horor_ai":
            return [
                (
                    "Suasana Sunyi Mencekam",
                    "Lorong bangunan tua remang-remang diterangi satu lampu tungsten berkedip",
                    "Dini hari",
                    "Creeping slow push-in medium shot, bayangan pekat low-key lighting",
                    "Sunyi & mencekam",
                    [lead.actor_id],
                    f"{lead.name} berjalan pelan sambil menoleh waspada di lorong gelap saat menyelidiki: {short_idea}.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Seharusnya tidak ada siapa pun di gedung ini lewat tengah malam...",
                            emotion="pelan dan tegang",
                        )
                    ],
                    6,
                ),
                (
                    "Kejadian Janggal",
                    "Ruang arsip berdebu dengan cahaya bulan masuk lewat jendela tinggi",
                    "Pukul 02.15 dini hari",
                    "Close-up ekspresi tegang perlahan pan ke arah bayangan di sudut ruangan",
                    "Curiga & merinding",
                    [lead.actor_id],
                    f"{lead.name} terhenti mendadak mendengar suara samar dari balik pintu yang terkunci rapat.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Tunggu... pintu itu terkunci dari dalam, tapi kenapa terdengar langkah kaki?",
                            emotion="berbisik penuh ketegangan",
                        )
                    ],
                    6,
                ),
                (
                    "Pengungkapan & Twist Akhir",
                    "Sudut ruangan gelap dengan kilatan cahaya lampu darurat redup",
                    "Menjelang subuh",
                    "Dramatic slow zoom-in ke wajah aktor dengan kontras cahaya tajam",
                    "Mengejutkan & menggantung",
                    list(dict.fromkeys([lead.actor_id, partner.actor_id])),
                    f"{lead.name} dan {partner.name} menemukan petunjuk terakhir yang membuktikan kejadian itu baru saja terulang lagi.",
                    [
                        DialogueLine(
                            actor_id=lead.actor_id,
                            actor_name=lead.name,
                            text="Tanggal di catatan ini... tertulis malam ini. Kita tidak pernah sendirian di sini.",
                            emotion="dingin dan terkejut",
                        )
                    ],
                    6,
                ),
            ]

        # Default: drama_ai
        return [
            (
                "Pembukaan & Atmosfer",
                "Lorong kota hujan dengan pantulan lampu neon",
                "Malam hari",
                "Slow push-in establishing medium shot, shallow depth of field, rim light biru dingin",
                "Misterius & tegang",
                [lead.actor_id],
                f"{lead.name} berdiri menatap layar ponsel berisi petunjuk awal terkait: {short_idea}. "
                f"Ekspresi wajahnya serius saat rintik hujan membasahi jendela di belakangnya.",
                [
                    DialogueLine(
                        actor_id=lead.actor_id,
                        actor_name=lead.name,
                        text=f"Semua petunjuk tentang {short_idea[:55]} selalu bermuara ke tempat yang sama malam ini.",
                        emotion="tenang namun waspada",
                    )
                ],
                5,
            ),
            (
                "Pertemuan & Temuan Kunci",
                "Ruang arsip temaram penuh layar monitor dan berkas kasus",
                "Larut malam",
                "Over-the-shoulder two-shot berpindah ke close-up ekspresif, warm desk lamp key light",
                "Intens & analitis",
                list(dict.fromkeys([lead.actor_id, partner.actor_id])),
                f"{partner.name} membuka map rahasia di hadapan {lead.name}, menunjuk satu bukti janggal "
                f"yang mengubah arah penyelidikan mereka sepenuhnya.",
                [
                    DialogueLine(
                        actor_id=partner.actor_id,
                        actor_name=partner.name,
                        text="Lihat tanggal di dokumen ini. Seseorang sengaja memanipulasi rekaman sebelum kita tiba.",
                        emotion="serius dan cepat",
                    )
                ],
                6,
            ),
            (
                "Konfrontasi Tegang",
                "Lobi kaca lantai atas gedung pencakar langit dengan panorama kota malam",
                "Tengah malam",
                "Slow dolly-in medium close-up, kontras cahaya tinggi (chiaroscuro), kamera sedikit low-angle",
                "Dramatis & mengintimidasi",
                list(dict.fromkeys([rival.actor_id, lead.actor_id])),
                f"{rival.name} melangkah perlahan mendekati {lead.name} dengan tatapan dingin penuh percaya diri, "
                f"menyadari bahwa rahasia besar mereka mulai terungkap.",
                [
                    DialogueLine(
                        actor_id=rival.actor_id,
                        actor_name=rival.name,
                        text="Kalian melangkah terlalu jauh. Tidak semua kebenaran aman untuk dibuka ke publik.",
                        emotion="dingin dan tajam",
                    )
                ],
                6,
            ),
            (
                "Klimaks & Cliffhanger",
                "Atap gedung diterpa angin malam dan cahaya sirene samar di kejauhan",
                "Menjelang fajar",
                "Dramatic tracking shot melingkar perlahan, lens flare lembut, nuansa film thriller",
                "Klimaks epik & menggantung",
                list(dict.fromkeys([lead.actor_id, partner.actor_id])),
                f"{lead.name} menggenggam drive bukti utama sementara {partner.name} menatap cakrawala kota. "
                f"Sebuah pesan masuk misterius menyala di layar, membuka babak baru untuk episode berikutnya.",
                [
                    DialogueLine(
                        actor_id=lead.actor_id,
                        actor_name=lead.name,
                        text="Ini baru permulaan. Besok pagi, seluruh kota akan tahu siapa dalang sebenarnya.",
                        emotion="tegas dan bertekad",
                    )
                ],
                5,
            ),
        ]

    def _generate_mock_script(
        self,
        project_slug: str,
        series_title: str,
        episode_number: int,
        episode_title: str,
        idea: str,
        genre: str,
        visual_style: str,
        aspect_ratio: str,
        num_scenes: int,
        actors: list[ActorProfile],
        theme_id: str,
        theme_name: str,
        director_instruction: str,
    ) -> EpisodeScript:
        """Generator naskah deterministik & spesifik per tema untuk MOCK_MODE."""
        short_idea = idea.splitlines()[0][:120]
        resolved_ep_title = episode_title or f"{theme_name}: {short_idea[:38].strip().rstrip('.')}"
        beats = self._build_theme_mock_beats(theme_id=theme_id, short_idea=short_idea, actors=actors)

        scenes: list[Scene] = []
        for idx in range(num_scenes):
            template = beats[idx % len(beats)]
            actor_cycle = actors[idx % len(actors)]
            title_base, loc, tod, cam, mood, cast_ids, action, dialogue, dur = template
            if idx >= len(beats):
                title_base = f"Segmen Lanjutan {idx + 1}"
                cast_ids = [actor_cycle.actor_id]
                dialogue = [
                    DialogueLine(
                        actor_id=actor_cycle.actor_id,
                        actor_name=actor_cycle.name,
                        text=f"Mari kita lanjutkan poin berikutnya pada segmen {idx + 1} agar ceritanya makin lengkap.",
                        emotion="natural",
                    )
                ]
            scenes.append(
                Scene(
                    scene_number=idx + 1,
                    title=title_base,
                    location=loc,
                    time_of_day=tod,
                    duration_seconds=dur,
                    cast_actor_ids=cast_ids,
                    action_description=action,
                    camera_direction=cam,
                    mood=mood,
                    dialogue=dialogue,
                )
            )

        now = utc_now_iso()
        return EpisodeScript(
            project_slug=project_slug,
            series_title=series_title,
            episode_number=episode_number,
            episode_title=resolved_ep_title,
            theme_id=theme_id,
            theme_name=theme_name,
            director_instruction=director_instruction,
            genre=genre,
            visual_style=visual_style,
            aspect_ratio=aspect_ratio,  # type: ignore[arg-type]
            synopsis=f"[{theme_name}] Episode {episode_number} dari {series_title} ({genre}). Premis: {idea}",
            selected_actor_ids=[a.actor_id for a in actors],
            scenes=scenes,
            status="script_ready",
            created_at=now,
            updated_at=now,
        )

    def _generate_live_script(
        self,
        project_slug: str,
        series_title: str,
        episode_number: int,
        episode_title: str,
        idea: str,
        genre: str,
        visual_style: str,
        aspect_ratio: str,
        num_scenes: int,
        actors: list[ActorProfile],
        theme_id: str,
        theme_name: str,
        showrunner_instruction: str,
        director_instruction: str,
    ) -> EpisodeScript:
        """Memanggil Google Gemini Interactions API (gemini-helium) dengan output JSON ketat."""
        if not self.config.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY belum diisi di file .env. Aktifkan MOCK_MODE=True atau isi GEMINI_API_KEY."
            )

        from google import genai

        client = genai.Client(api_key=self.config.gemini_api_key)

        cast_summary = [
            {"id": a.actor_id, "name": a.name, "role": a.role_archetype}
            for a in actors
        ]

        # Prompt super ringkas & efektif: skema ditegakkan via response_format (hemat ~55% input tokens)
        prompt = (
            "Role: Showrunner serial video viral ID (IG/TikTok/FB/YT).\n"
            f"Tema:{theme_name}|Serial:{series_title} Ep.{episode_number}"
            + (f"|Judul:{episode_title}" if episode_title else "")
            + f"|Genre:{genre}|Ratio:{aspect_ratio}|Scenes:{num_scenes}\n"
            + (f"AturanTema:{showrunner_instruction[:360]}\n" if showrunner_instruction else "")
            + f"Ide:{idea[:500]}\n"
            + f"Cast(WAJIB pakai id persis):{json.dumps(cast_summary, ensure_ascii=False, separators=(',', ':'))}\n"
            + "Syarat:\n"
            + f"1. Tepat {num_scenes} scene (scene_number 1..{num_scenes}), duration_seconds 5..8.\n"
            + "2. Scene 1 WAJIB dibuka hook kuat 3 detik pertama agar retensi tinggi.\n"
            + "3. Tiap scene punya >=1 cast_actor_ids valid, action_description & camera_direction visual padat, "
            + "dan dialogue ID tajam (1-2 kalimat singkat <=18 kata agar pas durasi).\n"
            + "4. Biarkan image_prompt/video_prompt/tts_script kosong (diisi Director)."
        )

        interaction = run_with_retry(
            lambda: client.interactions.create(
                model=self.config.gemini_text_model,
                input=prompt,
                generation_config={"thinking_level": "low"},
                response_format=ShowrunnerDraft.model_json_schema(),
            )
        )

        raw_text = interaction.output_text or ""
        if not raw_text.strip():
            raise RuntimeError("Showrunner API tidak mengembalikan teks naskah.")

        draft = ShowrunnerDraft.model_validate_json(_extract_json_block(raw_text))
        valid_ids = {a.actor_id for a in actors}
        fallback_actor = actors[0]

        normalized_scenes: list[Scene] = []
        for idx, scene in enumerate(draft.scenes, start=1):
            scene.scene_number = idx
            scene.cast_actor_ids = [aid for aid in scene.cast_actor_ids if aid in valid_ids]
            if not scene.cast_actor_ids:
                scene.cast_actor_ids = [fallback_actor.actor_id]
            for line in scene.dialogue:
                if line.actor_id not in valid_ids:
                    line.actor_id = scene.cast_actor_ids[0]
                    matched = next((a for a in actors if a.actor_id == line.actor_id), fallback_actor)
                    line.actor_name = matched.name
            normalized_scenes.append(scene)

        now = utc_now_iso()
        return EpisodeScript(
            project_slug=project_slug,
            series_title=series_title,
            episode_number=episode_number,
            episode_title=episode_title or draft.episode_title,
            theme_id=theme_id,
            theme_name=theme_name,
            director_instruction=director_instruction,
            genre=genre,
            visual_style=visual_style,
            aspect_ratio=aspect_ratio,  # type: ignore[arg-type]
            synopsis=draft.synopsis,
            selected_actor_ids=[a.actor_id for a in actors],
            scenes=normalized_scenes,
            status="script_ready",
            created_at=now,
            updated_at=now,
        )
