"""Pipeline perakitan video FFmpeg lokal siap upload IG/TikTok/FB/YouTube (Windows-safe CREATE_NO_WINDOW)."""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from core.config import AppConfig
from core.schemas import EpisodeScript, RenderOutputSummary, Scene
from core.storage import load_ui_font

ProgressCallback = Callable[[float, str], None]


def windows_subprocess_kwargs() -> dict:
    """Parameter subprocess agar jendela CMD tidak berkedip di Windows."""
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def format_srt_timestamp(seconds: float) -> str:
    """Mengubah detik float menjadi format timestamp SRT `HH:MM:SS,mmm`."""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_ass_timestamp(seconds: float) -> str:
    """Mengubah detik float menjadi format timestamp ASS `H:MM:SS.cc`."""
    total_cs = max(0, int(round(seconds * 100)))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escaping aman untuk path file di dalam filter FFmpeg (termasuk drive letter Windows `C:`)."""
    posix = path.resolve().as_posix()
    return posix.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def escape_drawtext(text: str) -> str:
    """Escaping aman untuk teks di filter FFmpeg `drawtext`."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def open_in_system_player(target_path: str | Path) -> None:
    """Membuka file video atau folder di aplikasi bawaan OS (Windows Player / Explorer)."""
    path = Path(target_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Path tidak ditemukan: {path}")
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif os.sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def chunk_words_for_reels(text: str, words_per_chunk: int = 4) -> list[str]:
    """Memecah kalimat panjang menjadi potongan pendek 3-5 kata bergaya Reels/TikTok agar cepat dibaca."""
    words = [w for w in text.replace("\n", " ").split() if w.strip()]
    if not words:
        return []
    chunks: list[str] = []
    for idx in range(0, len(words), max(2, words_per_chunk)):
        chunks.append(" ".join(words[idx : idx + max(2, words_per_chunk)]))
    return chunks


def generate_copyright_free_bgm(theme_id: str, output_wav: Path, duration_seconds: float = 16.0) -> Path:
    """Mensintesis BGM ambient bebas hak cipta per tema menggunakan stdlib Python (loopable & halus)."""
    sample_rate = 22050
    dur = max(6.0, float(duration_seconds))
    total_samples = int(sample_rate * dur)

    # Progresi akor harmonis & tempo lembut sesuai tema
    theme_profiles = {
        "presenter_ai": ([220.0, 277.18, 329.63, 440.0], 2.0, 0.14),
        "drama_ai": ([174.61, 220.0, 261.63, 329.63], 0.5, 0.16),
        "info_fakta_unik_ai": ([261.63, 329.63, 392.0, 523.25], 3.0, 0.15),
        "review_produk_ai": ([246.94, 311.13, 369.99, 493.88], 2.4, 0.14),
        "misteri_horor_ai": ([110.0, 130.81, 164.81, 155.56], 0.35, 0.18),
    }
    freqs, pulse_hz, gain = theme_profiles.get(theme_id, ([196.0, 246.94, 293.66, 392.0], 1.2, 0.15))

    frames = bytearray()
    for i in range(total_samples):
        t = i / sample_rate
        # Envelope loop halus (fade in/out pendek agar mulus saat di-loop)
        fade = min(1.0, t / 0.4, max(0.0, (dur - t) / 0.4))
        pulse = 0.72 + 0.28 * math.sin(2.0 * math.pi * pulse_hz * t)
        chord_shift = 1.0 if int(t // 4.0) % 2 == 0 else 1.12246  # perpindahan akor lembut tiap 4 detik
        val = 0.0
        for idx, f in enumerate(freqs):
            weight = 0.40 if idx == 0 else (0.28 if idx == 1 else 0.16)
            val += weight * math.sin(2.0 * math.pi * (f * chord_shift) * t)
        sample = max(-1.0, min(1.0, val * pulse * fade * gain))
        pcm = int(sample * 32767)
        frames.extend(struct.pack("<hh", pcm, pcm))  # stereo

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return output_wav


class VideoEditor:
    """Engine FFmpeg: xfade, audio sync/native, BGM auto-ducking, -14 LUFS loudnorm, ASS safe-zone, Dual Export."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.ffmpeg_bin = config.ffmpeg_path or "ffmpeg"
        self.ffprobe_bin = config.ffprobe_path or "ffprobe"

    def check_ffmpeg_available(self) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                [self.ffmpeg_bin, "-version"],
                timeout=8,
                **windows_subprocess_kwargs(),
            )
            if proc.returncode == 0:
                first_line = (proc.stdout.splitlines() or ["FFmpeg tersedia"])[0]
                return True, first_line
            return False, proc.stderr.strip() or "FFmpeg mengembalikan kode error."
        except FileNotFoundError:
            return False, f"Binary '{self.ffmpeg_bin}' tidak ditemukan di PATH."
        except Exception as exc:
            return False, str(exc)

    def run_ffmpeg(self, args: list[str], timeout: int = 360) -> subprocess.CompletedProcess[str]:
        cmd = [self.ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", *args]
        proc = subprocess.run(cmd, timeout=timeout, **windows_subprocess_kwargs())
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg gagal (exit {proc.returncode}): {proc.stderr.strip()}")
        return proc

    def probe_duration(self, media_path: Path) -> float:
        if not media_path.exists():
            return 0.0
        try:
            proc = subprocess.run(
                [
                    self.ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(media_path),
                ],
                timeout=15,
                **windows_subprocess_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return max(0.0, float(proc.stdout.strip()))
        except Exception:
            pass
        return 0.0

    def has_audio_stream(self, media_path: Path) -> bool:
        if not media_path.exists():
            return False
        try:
            proc = subprocess.run(
                [
                    self.ffprobe_bin,
                    "-v",
                    "error",
                    "-select_streams",
                    "a",
                    "-show_entries",
                    "stream=codec_type",
                    "-of",
                    "json",
                    str(media_path),
                ],
                timeout=15,
                **windows_subprocess_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                streams = json.loads(proc.stdout).get("streams", [])
                return len(streams) > 0
        except Exception:
            pass
        return False

    def resolve_bgm_track(self, theme_id: str, project_dir: Path, custom_bgm_path: Optional[Path] = None) -> Path:
        """Memilih file BGM kustom user, folder assets/bgm/, atau mensintesis BGM bebas hak cipta sesuai tema."""
        if custom_bgm_path and custom_bgm_path.exists():
            return custom_bgm_path

        bgm_dir = self.config.bgm_dir
        if bgm_dir.exists():
            # Cari file yang namanya mengandung theme_id terlebih dahulu
            for ext in ("*.mp3", "*.wav", "*.m4a"):
                for f in sorted(bgm_dir.glob(ext)):
                    if theme_id in f.stem.lower():
                        return f
            # Atau pakai file audio pertama di assets/bgm/ jika user menaruh musik default
            for ext in ("*.mp3", "*.wav", "*.m4a"):
                files = sorted(bgm_dir.glob(ext))
                if files:
                    return files[0]

        # Fallback: generate BGM ambient copyright-free sesuai tema
        synth_path = project_dir / "_build_tmp" / f"bgm_{theme_id}.wav"
        return generate_copyright_free_bgm(theme_id=theme_id, output_wav=synth_path, duration_seconds=16.0)

    def create_ken_burns_clip(
        self,
        image_path: Path,
        output_clip_path: Path,
        duration_seconds: int = 5,
        aspect_ratio: str = "16:9",
        fps: int = 24,
    ) -> Path:
        """Membuat klip video MP4 dengan animasi zoom halus dari first-frame PNG (untuk MOCK_MODE)."""
        width, height = (1280, 720) if aspect_ratio == "16:9" else (720, 1280)
        total_frames = max(fps * 2, int(duration_seconds) * fps)
        output_clip_path.parent.mkdir(parents=True, exist_ok=True)

        vf = (
            f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
            f"crop={width * 2}:{height * 2},"
            f"zoompan=z='min(zoom+0.0007,1.08)':d={total_frames}:"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps},"
            f"format=yuv420p"
        )
        self.run_ffmpeg(
            [
                "-loop",
                "1",
                "-i",
                str(image_path),
                "-vf",
                vf,
                "-t",
                str(duration_seconds),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(output_clip_path),
            ]
        )
        return output_clip_path

    def create_25d_parallax_clip(
        self,
        image_path: Path,
        output_clip_path: Path,
        duration_seconds: int = 5,
        aspect_ratio: str = "16:9",
        scene_number: int = 1,
        camera_hint: str = "",
        fps: int = 24,
    ) -> Path:
        """Mesin Animasi 2.5D Parallax 0-Token (tanpa AI Video): memisahkan layer depth latar & subjek agar terasa berdimensi, tidak flat, dan hemat token."""
        width, height = (1280, 720) if aspect_ratio == "16:9" else (720, 1280)
        dur = max(2, int(duration_seconds))
        total_frames = max(fps * 2, dur * fps)
        output_clip_path.parent.mkdir(parents=True, exist_ok=True)

        tmp_dir = output_clip_path.parent / f"_25d_tmp_{output_clip_path.stem}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        bg_path = tmp_dir / "bg_depth.png"
        fg_path = tmp_dir / "fg_subject.png"

        try:
            # 1. Siapkan layer Background (sedikit lebih lebar + soft DoF blur) & Foreground (subjek tajam ber-feather radial)
            work_w, work_h = int(width * 1.16), int(height * 1.16)
            with Image.open(image_path) as src:
                base_img = ImageOps.fit(src.convert("RGB"), (work_w, work_h), method=Image.Resampling.LANCZOS)

            bg_img = base_img.filter(ImageFilter.GaussianBlur(radius=6.5))
            bg_img = ImageEnhance.Brightness(bg_img).enhance(0.88)
            bg_img.save(bg_path, format="PNG")

            # Buat mask radial elips halus agar subjek tengah tajam & menyatu mulus dengan DoF latar
            fg_w, fg_h = int(width * 1.10), int(height * 1.10)
            fg_rgb = ImageOps.fit(base_img, (fg_w, fg_h), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", (fg_w, fg_h), 0)
            cx, cy = fg_w / 2.0, fg_h * 0.48
            rx, ry = fg_w * 0.42, fg_h * 0.42
            # Bangun gradien radial cepat di level baris/piksel via resize dari peta 160px
            small_w, small_h = 160, max(90, int(160 * fg_h / fg_w))
            small_mask = Image.new("L", (small_w, small_h), 0)
            px = small_mask.load()
            scx, scy = small_w / 2.0, small_h * 0.48
            srx, sry = small_w * 0.44, small_h * 0.44
            for yy in range(small_h):
                dy = (yy - scy) / max(1.0, sry)
                dy2 = dy * dy
                for xx in range(small_w):
                    dx = (xx - scx) / max(1.0, srx)
                    dist = math.sqrt(dx * dx + dy2)
                    if dist <= 0.55:
                        alpha = 255
                    elif dist >= 1.0:
                        alpha = 0
                    else:
                        t = (dist - 0.55) / 0.45
                        # Smoothstep falloff
                        alpha = int(255 * (1.0 - (t * t * (3.0 - 2.0 * t))))
                    px[xx, yy] = alpha
            mask = small_mask.resize((fg_w, fg_h), Image.Resampling.BICUBIC)
            fg_rgba = fg_rgb.convert("RGBA")
            fg_rgba.putalpha(mask)
            fg_rgba.save(fg_path, format="PNG")

            # 2. Pilih koreografi kamera bervariasi per scene / arahan kamera
            hint = (camera_hint or "").lower()
            if any(k in hint for k in ("pull", "wide", "mundur", "reveal")):
                mode = 3
            elif any(k in hint for k in ("shake", "punch", "kaget", "dramatic", "teriak", "pecat")):
                mode = 2
            elif any(k in hint for k in ("pan", "geser", "track", "ikuti")):
                mode = 1
            else:
                mode = (max(1, int(scene_number)) - 1) % 4

            if mode == 0:
                # Push-in parallax: latar zoom pelan, subjek bergerak maju & bernapas halus
                bg_zp = (
                    f"zoompan=z='min(1.0+0.04*(on/{total_frames}),1.05)':d={total_frames}:"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                )
                fg_x = f"(W-w)/2 + 10*sin(2*PI*t/{dur})"
                fg_y = f"(H-h)/2 - 14*(t/{dur}) + 5*cos(2*PI*t/2.6)"
            elif mode == 1:
                # Pan reveal: latar geser kanan->kiri pelan, subjek geser kiri->kanan (efek paralaks 2.5D)
                bg_zp = (
                    f"zoompan=z='1.04':d={total_frames}:"
                    f"x='(iw-iw/zoom)*0.5 + 16*(on/{total_frames}-0.5)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                )
                fg_x = f"(W-w)/2 - 28*(t/{dur}-0.5)"
                fg_y = f"(H-h)/2 + 6*sin(2*PI*t/3.0)"
            elif mode == 2:
                # Dramatic punch / comedy energy: zoom cepat + micro-bobbing energik
                bg_zp = (
                    f"zoompan=z='min(1.0+0.07*(on/{total_frames}),1.08)':d={total_frames}:"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                )
                fg_x = f"(W-w)/2 + 7*sin(t*7.5)"
                fg_y = f"(H-h)/2 - 10*(t/{dur}) + 6*cos(t*6.0)"
            else:
                # Pull-out diorama reveal: mulai dekat -> mundur memperlihatkan seluruh diorama 3D
                bg_zp = (
                    f"zoompan=z='max(1.08-0.07*(on/{total_frames}),1.01)':d={total_frames}:"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                )
                fg_x = f"(W-w)/2 + 8*cos(2*PI*t/{dur})"
                fg_y = f"(H-h)/2 + 12*(t/{dur}-0.5)"

            filter_complex = (
                f"[0:v]{bg_zp}[bg];"
                f"[1:v]format=rgba[fg];"
                f"[bg][fg]overlay=x='{fg_x}':y='{fg_y}':shortest=1,"
                f"vignette=PI/6,format=yuv420p[outv]"
            )

            self.run_ffmpeg(
                [
                    "-loop",
                    "1",
                    "-i",
                    str(bg_path),
                    "-loop",
                    "1",
                    "-i",
                    str(fg_path),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[outv]",
                    "-t",
                    str(dur),
                    "-r",
                    str(fps),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "22",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(output_clip_path),
                ]
            )
            return output_clip_path
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Subtitle Generators: SRT (YouTube CC) + ASS Safe-Zone Reels/TikTok
    # ------------------------------------------------------------------

    def _compute_scene_windows(
        self,
        segment_durations: list[float],
        transition_duration: float,
    ) -> list[tuple[float, float]]:
        """Menghitung waktu mulai & selesai tiap scene dengan memperhitungkan overlap transisi xfade."""
        windows: list[tuple[float, float]] = []
        cursor = 0.0
        for idx, dur in enumerate(segment_durations):
            start = cursor
            end = cursor + dur
            windows.append((start, end))
            overlap = transition_duration if (idx < len(segment_durations) - 1 and dur > transition_duration + 0.5) else 0.0
            cursor = end - overlap
        return windows

    def generate_srt(
        self,
        scenes: list[Scene],
        segment_durations: list[float],
        srt_path: Path,
        transition_duration: float = 0.0,
    ) -> tuple[Path, int]:
        entries: list[str] = []
        windows = self._compute_scene_windows(segment_durations, transition_duration)
        index = 1

        for scene, (start_t, end_t) in zip(scenes, windows):
            text = scene.subtitle_text().strip()
            seg_dur = end_t - start_t
            if text and seg_dur > 0.4:
                start_ts = format_srt_timestamp(start_t + 0.12)
                end_ts = format_srt_timestamp(max(start_t + 0.35, end_t - 0.12))
                entries.append(f"{index}\n{start_ts} --> {end_ts}\n{text}\n")
                index += 1

        srt_path.write_text("\n".join(entries), encoding="utf-8")
        return srt_path, len(entries)

    def generate_ass_reels_subtitles(
        self,
        scenes: list[Scene],
        segment_durations: list[float],
        ass_path: Path,
        aspect_ratio: str = "9:16",
        transition_duration: float = 0.0,
        subtitle_style: str = "viral_white",
    ) -> tuple[Path, int]:
        """Menghasilkan subtitle ASS bergaya Reels/TikTok/Shorts (viral_white ala @hikarsa/@kyuri atau reels_yellow)."""
        is_vertical = aspect_ratio == "9:16"
        play_res_x, play_res_y = (720, 1280) if is_vertical else (1280, 720)
        is_viral_white = subtitle_style == "viral_white"

        # Safe Zone TikTok / IG Reels / FB Reels / YT Shorts:
        # 9:16 -> MarginV=340 (~26.5% dari bawah agar tidak tertutup caption & tombol bawah), MarginR=95 (hindari ikon kanan)
        # 16:9 -> MarginV=56 di bawah layar YouTube
        font_size = (52 if is_vertical else 42) if is_viral_white else (44 if is_vertical else 38)
        margin_l = 55 if is_vertical else 80
        margin_r = 95 if is_vertical else 80
        margin_v = 340 if is_vertical else 56
        outline_w = (6 if is_vertical else 4) if is_viral_white else (4 if is_vertical else 3)
        words_per_chunk = (3 if is_vertical else 6) if is_viral_white else (4 if is_vertical else 7)
        primary_color = "&H00FFFFFF" if is_viral_white else "&H0000E6FF"

        # Warna ASS memakai format &HAABBGGRR (Putih = &H00FFFFFF, Kuning terang #FFE600 = &H0000E6FF)
        header = (
            "[Script Info]\n"
            "ScriptType: v4.00+\n"
            f"PlayResX: {play_res_x}\n"
            f"PlayResY: {play_res_y}\n"
            "WrapStyle: 2\n"
            "ScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: ReelsPop,Arial,{font_size},{primary_color},&H00FFFFFF,&H00000000,&H99000000,"
            f"-1,0,0,0,100,100,0,0,1,{outline_w},2,2,{margin_l},{margin_r},{margin_v},1\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        )

        windows = self._compute_scene_windows(segment_durations, transition_duration)
        events: list[str] = []

        for scene, (start_t, end_t) in zip(scenes, windows):
            spoken = (scene.tts_script or scene.spoken_text()).strip()
            if not spoken:
                continue
            chunks = chunk_words_for_reels(spoken, words_per_chunk=words_per_chunk)
            if not chunks:
                continue

            usable_start = start_t + 0.10
            usable_end = max(usable_start + 0.4, end_t - 0.12)
            usable_dur = usable_end - usable_start
            total_chars = sum(max(1, len(c)) for c in chunks)

            cur = usable_start
            for idx, chunk in enumerate(chunks):
                weight = max(1, len(chunk)) / total_chars
                chunk_end = usable_end if idx == len(chunks) - 1 else min(usable_end, cur + usable_dur * weight)
                clean_chunk = chunk.replace("{", "(").replace("}", ")")
                safe_chunk = clean_chunk if is_viral_white else (clean_chunk.upper() if is_vertical else clean_chunk)
                events.append(
                    f"Dialogue: 0,{format_ass_timestamp(cur)},{format_ass_timestamp(chunk_end)},ReelsPop,,0,0,0,,{safe_chunk}"
                )
                cur = chunk_end

        ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
        return ass_path, len(events)

    # ------------------------------------------------------------------
    # Segment Normalization, Transitions, Audio Ducking & Dual Export
    # ------------------------------------------------------------------

    def _sync_scene_segment(
        self,
        scene: Scene,
        clip_path: Path,
        audio_path: Optional[Path],
        output_segment: Path,
        target_width: int,
        target_height: int,
    ) -> float:
        """Menormalisasi resolusi/fps klip dan menyinkronkannya dengan audio TTS atau native video audio."""
        clip_dur = self.probe_duration(clip_path) or float(scene.duration_seconds)
        use_native_audio = (
            scene.audio_mode == "native_video_audio"
            and self.has_audio_stream(clip_path)
            and (audio_path is None or not audio_path.exists())
        )
        audio_dur = (
            clip_dur
            if use_native_audio
            else (self.probe_duration(audio_path) if (audio_path and audio_path.exists()) else 0.0)
        )
        target_dur = max(clip_dur, audio_dur, 1.0)

        vf_parts = [
            f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease",
            f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2:color=black",
            "fps=24",
            "format=yuv420p",
        ]
        if not use_native_audio and audio_dur > clip_dur + 0.08:
            pad_sec = (audio_dur - clip_dur) + 0.25
            vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_sec:.2f}")

        vf = ",".join(vf_parts)

        if use_native_audio:
            self.run_ffmpeg(
                [
                    "-i",
                    str(clip_path),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0",
                    "-vf",
                    vf,
                    "-af",
                    "aresample=44100",
                    "-t",
                    f"{target_dur:.3f}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "21",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(output_segment),
                ]
            )
        elif audio_path and audio_path.exists() and audio_dur > 0.05:
            self.run_ffmpeg(
                [
                    "-i",
                    str(clip_path),
                    "-i",
                    str(audio_path),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-vf",
                    vf,
                    "-af",
                    "apad,aresample=44100",
                    "-t",
                    f"{target_dur:.3f}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "21",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(output_segment),
                ]
            )
        else:
            self.run_ffmpeg(
                [
                    "-i",
                    str(clip_path),
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-vf",
                    vf,
                    "-t",
                    f"{target_dur:.3f}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "21",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(output_segment),
                ]
            )

        return self.probe_duration(output_segment) or target_dur

    def _merge_segments(
        self,
        segment_paths: list[Path],
        segment_durations: list[float],
        output_path: Path,
        transition_duration: float = 0.30,
    ) -> float:
        """Menggabungkan segmen dengan transisi halus `xfade` + `acrossfade` (atau fallback concat)."""
        if len(segment_paths) == 1:
            shutil.copy2(segment_paths[0], output_path)
            return 0.0

        can_xfade = transition_duration > 0.05 and all(d > transition_duration + 0.6 for d in segment_durations)
        if can_xfade:
            try:
                inputs: list[str] = []
                for p in segment_paths:
                    inputs.extend(["-i", str(p)])

                filter_parts: list[str] = []
                # Video xfade chain
                prev_v = "0:v"
                acc_dur = segment_durations[0]
                for i in range(1, len(segment_paths)):
                    offset = max(0.1, acc_dur - transition_duration)
                    out_v = f"v{i}"
                    filter_parts.append(
                        f"[{prev_v}][{i}:v]xfade=transition=fade:duration={transition_duration:.2f}:offset={offset:.3f}[{out_v}]"
                    )
                    prev_v = out_v
                    acc_dur += segment_durations[i] - transition_duration

                # Audio acrossfade chain
                prev_a = "0:a"
                for i in range(1, len(segment_paths)):
                    out_a = f"a{i}"
                    filter_parts.append(
                        f"[{prev_a}][{i}:a]acrossfade=d={transition_duration:.2f}:c1=tri:c2=tri[{out_a}]"
                    )
                    prev_a = out_a

                self.run_ffmpeg(
                    [
                        *inputs,
                        "-filter_complex",
                        ";".join(filter_parts),
                        "-map",
                        f"[{prev_v}]",
                        "-map",
                        f"[{prev_a}]",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "20",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        str(output_path),
                    ]
                )
                return transition_duration
            except RuntimeError:
                pass

        # Fallback concat demuxer tanpa overlap
        concat_file = output_path.parent / "concat_list.txt"
        concat_lines = [
            f"file '{seg.resolve().as_posix().replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'"
            for seg in segment_paths
        ]
        concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
        self.run_ffmpeg(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-c",
                "copy",
                str(output_path),
            ]
        )
        return 0.0

    def _mix_bgm_and_loudnorm(
        self,
        video_in: Path,
        video_out: Path,
        bgm_path: Optional[Path],
        enable_bgm: bool,
        enable_loudnorm: bool,
    ) -> Optional[str]:
        """Mencampur BGM dengan Auto-Ducking (`sidechaincompress`) + Normalisasi Loudness `-14 LUFS`."""
        total_dur = self.probe_duration(video_in) or 10.0

        if enable_bgm and bgm_path and bgm_path.exists():
            # Sidechain ducking: saat suara dialog (0:a) aktif, BGM (1:a) otomatis mengecil halus!
            loud_suffix = ",loudnorm=I=-14:TP=-1.5:LRA=11" if enable_loudnorm else ""
            fc = (
                "[0:a]aformat=sample_rates=44100:channel_layouts=stereo,asplit=2[voice_mix][voice_sc];"
                "[1:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=0.22[bgm_raw];"
                "[bgm_raw][voice_sc]sidechaincompress=threshold=0.025:ratio=6:attack=35:release=280[bgm_ducked];"
                f"[voice_mix][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0{loud_suffix}[aout]"
            )
            self.run_ffmpeg(
                [
                    "-i",
                    str(video_in),
                    "-stream_loop",
                    "-1",
                    "-i",
                    str(bgm_path),
                    "-filter_complex",
                    fc,
                    "-map",
                    "0:v:0",
                    "-map",
                    "[aout]",
                    "-t",
                    f"{total_dur:.3f}",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(video_out),
                ]
            )
            return bgm_path.name

        if enable_loudnorm:
            self.run_ffmpeg(
                [
                    "-i",
                    str(video_in),
                    "-c:v",
                    "copy",
                    "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(video_out),
                ]
            )
        else:
            shutil.copy2(video_in, video_out)
        return None

    def _prepare_mascot_badge(self, mascot_src: Path, out_png: Path, size: int = 168) -> Path:
        """Menyiapkan PNG maskot PiP komentator (menjaga transparansi PNG jika ada, atau badge melingkar pro)."""
        pad = 12
        canvas_size = size + pad * 2
        with Image.open(mascot_src) as raw:
            rgba = raw.convert("RGBA")
            alpha_min, _ = rgba.getchannel("A").getextrema()
            has_transparency = alpha_min < 235

            if has_transparency:
                # Pertahankan potongan transparan asli + beri drop shadow lembut agar tegas di atas B-roll
                fg = ImageOps.contain(rgba, (size, size), Image.Resampling.LANCZOS)
                shadow = Image.new("RGBA", fg.size, (0, 0, 0, 0))
                shadow_alpha = fg.getchannel("A").point(lambda a: int(a * 0.55))
                shadow.putalpha(shadow_alpha)
                shadow = shadow.filter(ImageFilter.GaussianBlur(radius=5))

                badge = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
                ox = (canvas_size - fg.width) // 2
                oy = (canvas_size - fg.height) // 2
                badge.alpha_composite(shadow, (ox + 3, oy + 5))
                badge.alpha_composite(fg, (ox, oy))
            else:
                # Potret aktor Talent Bank solid -> jadikan avatar komentator melingkar berbingkai emas
                fitted = ImageOps.fit(rgba, (size, size), Image.Resampling.LANCZOS)
                mask = Image.new("L", (size, size), 0)
                ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
                circle_fg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                circle_fg.paste(fitted, (0, 0), mask)

                badge = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
                shadow = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
                ImageDraw.Draw(shadow).ellipse(
                    [pad + 3, pad + 6, pad + size + 3, pad + size + 6],
                    fill=(0, 0, 0, 155),
                )
                shadow = shadow.filter(ImageFilter.GaussianBlur(radius=6))
                badge.alpha_composite(shadow)
                badge.alpha_composite(circle_fg, (pad, pad))

                ring = ImageDraw.Draw(badge)
                ring.ellipse([pad - 2, pad - 2, pad + size + 2, pad + size + 2], outline=(250, 204, 21, 245), width=5)
                ring.ellipse([pad + 2, pad + 2, pad + size - 2, pad + size - 2], outline=(15, 23, 42, 220), width=2)

        out_png.parent.mkdir(parents=True, exist_ok=True)
        badge.save(out_png, format="PNG")
        return out_png

    def _render_split_screen_hud(self, out_png: Path, width: int = 720, height: int = 1280) -> Path:
        """Membuat overlay HUD transparan bergaya editorial untuk Split-Screen Showcase (Atas: GAMBAR DIAM, Bawah: JADINYA)."""
        mid_y = height // 2
        hud = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(hud)

        # Garis pemisah tajam di tengah + glow halus
        draw.rectangle([0, mid_y - 4, width, mid_y + 4], fill=(15, 23, 42, 245))
        draw.rectangle([0, mid_y - 2, width, mid_y + 2], fill=(250, 204, 21, 255))

        font = load_ui_font(22, bold=True)

        def _draw_pill(text: str, x: int, y: int, bg_rgba: tuple[int, int, int, int], text_rgb: tuple[int, int, int]) -> None:
            bbox = draw.textbbox((0, 0), text, font=font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            pw = tw + 30
            ph = th + 16
            draw.rounded_rectangle([x, y, x + pw, y + ph], radius=ph // 2, fill=bg_rgba, outline=(255, 255, 255, 90), width=2)
            draw.text((x + 15, y + 7), text, fill=(*text_rgb, 255), font=font)

        # Badge Atas (Before: Gambar Diam) & Badge Bawah (After: Jadinya Film AI)
        _draw_pill("GAMBAR DIAM (AI IMAGE)", 28, 118, (15, 23, 42, 220), (248, 250, 252))
        _draw_pill("JADINYA (AI VIDEO)", 28, mid_y + 20, (220, 38, 38, 235), (255, 255, 255))

        out_png.parent.mkdir(parents=True, exist_ok=True)
        hud.save(out_png, format="PNG")
        return out_png

    def _apply_subtitles_and_watermark(
        self,
        video_in: Path,
        video_out: Path,
        ass_path: Optional[Path],
        watermark_text: str,
        aspect_ratio: str,
        mascot_badge_path: Optional[Path] = None,
    ) -> None:
        """Membakar subtitle ASS Safe-Zone + watermark + opsional Maskot PiP Komentator (beranimasi halus)."""
        vf_filters: list[str] = []
        if ass_path and ass_path.exists():
            vf_filters.append(f"ass='{escape_ffmpeg_filter_path(ass_path)}'")

        wm = watermark_text.strip()
        if wm:
            x_pos = "36" if aspect_ratio == "9:16" else "40"
            y_pos = "110" if aspect_ratio == "9:16" else "32"  # 9:16 aman di bawah status bar HP
            vf_filters.append(
                f"drawtext=text='{escape_drawtext(wm)}':fontcolor=white@0.72:fontsize=22:"
                f"borderw=2:bordercolor=black@0.6:x={x_pos}:y={y_pos}"
            )

        has_mascot = bool(mascot_badge_path and mascot_badge_path.exists())

        if not vf_filters and not has_mascot:
            shutil.copy2(video_in, video_out)
            return

        if has_mascot and mascot_badge_path:
            # Posisi pojok kanan bawah Safe Zone + animasi mengayun lembut ('breathing bounce')
            if aspect_ratio == "9:16":
                mx = "W-w-26"
                my = "H-h-385+6*sin(2*PI*t/2.4)"
            else:
                mx = "W-w-36"
                my = "H-h-36+6*sin(2*PI*t/2.4)"

            def _run_with_mascot(filters: list[str]) -> None:
                if filters:
                    fc = (
                        f"[0:v]{','.join(filters)}[vbase];"
                        f"[vbase][1:v]overlay=x={mx}:y='{my}':format=auto,format=yuv420p[vout]"
                    )
                else:
                    fc = f"[0:v][1:v]overlay=x={mx}:y='{my}':format=auto,format=yuv420p[vout]"
                self.run_ffmpeg(
                    [
                        "-i",
                        str(video_in),
                        "-i",
                        str(mascot_badge_path),
                        "-filter_complex",
                        fc,
                        "-map",
                        "[vout]",
                        "-map",
                        "0:a:0",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "fast",
                        "-crf",
                        "20",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "copy",
                        "-movflags",
                        "+faststart",
                        str(video_out),
                    ]
                )

            try:
                _run_with_mascot(vf_filters)
                return
            except RuntimeError:
                # Jika libass/freetype tidak tersedia, tetap pasang Maskot PiP tanpa subtitle
                try:
                    _run_with_mascot([])
                    return
                except RuntimeError:
                    shutil.copy2(video_in, video_out)
                    return

        try:
            self.run_ffmpeg(
                [
                    "-i",
                    str(video_in),
                    "-vf",
                    ",".join(vf_filters),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-crf",
                    "20",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(video_out),
                ]
            )
        except RuntimeError:
            # Fallback bila build FFmpeg tanpa libass/freetype
            shutil.copy2(video_in, video_out)

    def _export_companion_ratio(
        self,
        master_no_sub: Path,
        scenes: list[Scene],
        segment_durations: list[float],
        actual_transition: float,
        target_ratio: str,
        out_path: Path,
        temp_dir: Path,
        burn_subtitles: bool,
        watermark_text: str,
        mascot_badge_path: Optional[Path] = None,
        subtitle_style: str = "viral_white",
    ) -> Path:
        """Membuat versi rasio pendamping (9:16 Reels/TikTok atau 16:9 YouTube) dengan blurred cinema backdrop."""
        tw, th = (720, 1280) if target_ratio == "9:16" else (1280, 720)
        reframed = temp_dir / f"reframed_{target_ratio.replace(':', 'x')}.mp4"

        # Latar belakang blur estetik + video utama tajam di tengah (aman tanpa memotong wajah aktor!)
        fc = (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th},boxblur=20:5[bg];"
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vout]"
        )
        self.run_ffmpeg(
            [
                "-i",
                str(master_no_sub),
                "-filter_complex",
                fc,
                "-map",
                "[vout]",
                "-map",
                "0:a:0",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "20",
                "-c:a",
                "copy",
                str(reframed),
            ]
        )

        companion_ass: Optional[Path] = None
        if burn_subtitles:
            companion_ass = temp_dir / f"subtitles_{target_ratio.replace(':', 'x')}.ass"
            _, cnt = self.generate_ass_reels_subtitles(
                scenes=scenes,
                segment_durations=segment_durations,
                ass_path=companion_ass,
                aspect_ratio=target_ratio,
                transition_duration=actual_transition,
                subtitle_style=subtitle_style,
            )
            if cnt == 0:
                companion_ass = None

        self._apply_subtitles_and_watermark(
            video_in=reframed,
            video_out=out_path,
            ass_path=companion_ass,
            watermark_text=watermark_text,
            aspect_ratio=target_ratio,
            mascot_badge_path=mascot_badge_path,
        )
        return out_path

    def _export_split_screen_showcase(
        self,
        master_no_sub: Path,
        scenes: list[Scene],
        project_dir: Path,
        segment_durations: list[float],
        actual_transition: float,
        out_path: Path,
        temp_dir: Path,
        burn_subtitles: bool,
        watermark_text: str,
        subtitle_style: str = "viral_white",
    ) -> Path:
        """Membuat video Before/After Split-Screen 9:16 (Atas: First-Frame 'GAMBAR DIAM', Bawah: Video I2V 'JADINYA')."""
        tw, half_h, th = 720, 640, 1280
        total_dur = self.probe_duration(master_no_sub) or sum(segment_durations)

        # 1. Susun track atas berupa First-Frame statis tiap scene yang berpindah tepat sinkron dengan scene bawah
        still_segments: list[Path] = []
        still_durations: list[float] = []
        for idx, (scene, seg_dur) in enumerate(zip(scenes, segment_durations)):
            frame_p: Optional[Path] = None
            if scene.frame_path and Path(scene.frame_path).exists():
                frame_p = Path(scene.frame_path)
            else:
                cand = project_dir / "frames" / f"scene_{scene.scene_number:02d}.png"
                if cand.exists():
                    frame_p = cand

            still_seg = temp_dir / f"split_top_{idx:02d}.mp4"
            if frame_p and frame_p.exists():
                vf_top = (
                    f"scale={tw}:{half_h}:force_original_aspect_ratio=increase,"
                    f"crop={tw}:{half_h},fps=24,format=yuv420p"
                )
                self.run_ffmpeg(
                    [
                        "-loop",
                        "1",
                        "-i",
                        str(frame_p),
                        "-f",
                        "lavfi",
                        "-i",
                        "anullsrc=channel_layout=stereo:sample_rate=44100",
                        "-vf",
                        vf_top,
                        "-t",
                        f"{seg_dur:.3f}",
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "21",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "96k",
                        str(still_seg),
                    ]
                )
            else:
                # Fallback jika frame PNG hilang: ambil frame pertama video utama
                self.run_ffmpeg(
                    [
                        "-i",
                        str(master_no_sub),
                        "-vf",
                        f"scale={tw}:{half_h}:force_original_aspect_ratio=increase,crop={tw}:{half_h},fps=24,format=yuv420p",
                        "-t",
                        f"{seg_dur:.3f}",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "21",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "96k",
                        str(still_seg),
                    ]
                )
            still_segments.append(still_seg)
            still_durations.append(seg_dur)

        top_track = temp_dir / "split_top_merged.mp4"
        self._merge_segments(
            segment_paths=still_segments,
            segment_durations=still_durations,
            output_path=top_track,
            transition_duration=actual_transition,
        )

        # 2. Gabungkan Atas (Gambar Diam) + Bawah (Video Jadi) + HUD badge editorial
        hud_png = self._render_split_screen_hud(temp_dir / "split_hud.png", width=tw, height=th)
        split_raw = temp_dir / "split_stacked_raw.mp4"
        fc = (
            f"[0:v]scale={tw}:{half_h}:force_original_aspect_ratio=increase,crop={tw}:{half_h},setsar=1[top];"
            f"[1:v]scale={tw}:{half_h}:force_original_aspect_ratio=increase,crop={tw}:{half_h},setsar=1[bot];"
            "[top][bot]vstack=inputs=2[stacked];"
            "[stacked][2:v]overlay=0:0:format=auto,format=yuv420p[vout]"
        )
        self.run_ffmpeg(
            [
                "-i",
                str(top_track),
                "-i",
                str(master_no_sub),
                "-i",
                str(hud_png),
                "-filter_complex",
                fc,
                "-map",
                "[vout]",
                "-map",
                "1:a:0",
                "-t",
                f"{total_dur:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                str(split_raw),
            ]
        )

        split_ass: Optional[Path] = None
        if burn_subtitles:
            split_ass = temp_dir / "subtitles_split_9x16.ass"
            _, cnt = self.generate_ass_reels_subtitles(
                scenes=scenes,
                segment_durations=segment_durations,
                ass_path=split_ass,
                aspect_ratio="9:16",
                transition_duration=actual_transition,
                subtitle_style=subtitle_style,
            )
            if cnt == 0:
                split_ass = None

        self._apply_subtitles_and_watermark(
            video_in=split_raw,
            video_out=out_path,
            ass_path=split_ass,
            watermark_text=watermark_text,
            aspect_ratio="9:16",
            mascot_badge_path=None,
        )
        return out_path

    # ------------------------------------------------------------------
    # Main Assembly Entry Point
    # ------------------------------------------------------------------

    def assemble_episode(
        self,
        script: EpisodeScript,
        project_dir: Path,
        burn_subtitles: bool = True,
        subtitle_style: str = "viral_white",
        enable_bgm: bool = True,
        custom_bgm_path: Optional[Path] = None,
        enable_loudnorm: bool = True,
        enable_transitions: bool = True,
        export_dual_format: bool = False,
        watermark_text: Optional[str] = None,
        enable_mascot_overlay: bool = False,
        mascot_image_path: Optional[Path] = None,
        export_split_screen: bool = False,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> RenderOutputSummary:
        """Merakit seluruh scene menjadi `final_output.mp4` (+ Dual-Format, Maskot PiP & Split-Screen Showcase)."""
        available, version_info = self.check_ffmpeg_available()
        if not available:
            raise RuntimeError(f"FFmpeg tidak siap: {version_info}")

        def emit(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(pct, msg)

        width, height = (1280, 720) if script.aspect_ratio == "16:9" else (720, 1280)
        wm = self.config.channel_watermark if watermark_text is None else watermark_text
        temp_dir = project_dir / "_build_tmp"
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)

        segment_paths: list[Path] = []
        segment_durations: list[float] = []
        total_scenes = len(script.scenes)

        try:
            for idx, scene in enumerate(script.scenes, start=1):
                clip_path = (
                    Path(scene.clip_path)
                    if scene.clip_path
                    else (project_dir / "clips" / f"scene_{scene.scene_number:02d}.mp4")
                )
                if not clip_path.exists():
                    raise FileNotFoundError(
                        f"Klip video untuk Scene {scene.scene_number} belum tersedia: {clip_path}"
                    )

                audio_path: Optional[Path] = None
                if scene.audio_path and Path(scene.audio_path).exists():
                    audio_path = Path(scene.audio_path)
                else:
                    for ext in (".wav", ".mp3", ".m4a"):
                        candidate = project_dir / "audio" / f"scene_{scene.scene_number:02d}{ext}"
                        if candidate.exists():
                            audio_path = candidate
                            break

                emit(
                    0.08 + (idx - 1) / max(1, total_scenes) * 0.34,
                    f"FFmpeg: Normalisasi & sinkronisasi audio Scene {scene.scene_number}/{total_scenes}...",
                )
                seg_out = temp_dir / f"seg_{scene.scene_number:02d}.mp4"
                seg_dur = self._sync_scene_segment(
                    scene=scene,
                    clip_path=clip_path,
                    audio_path=audio_path,
                    output_segment=seg_out,
                    target_width=width,
                    target_height=height,
                )
                segment_paths.append(seg_out)
                segment_durations.append(seg_dur)

            # 1. Gabung segmen (dengan transisi xfade 0.3s jika diaktifkan)
            emit(0.46, "FFmpeg: Menggabungkan scene dengan transisi halus (xfade)...")
            merged_path = temp_dir / "merged_raw.mp4"
            actual_trans = self._merge_segments(
                segment_paths=segment_paths,
                segment_durations=segment_durations,
                output_path=merged_path,
                transition_duration=0.30 if enable_transitions else 0.0,
            )

            # 2. Mixing BGM Auto-Ducking + Loudness -14 LUFS
            emit(0.58, "FFmpeg: Mixing BGM Auto-Ducking & Normalisasi Loudness (-14 LUFS)...")
            bgm_track = self.resolve_bgm_track(script.theme_id, project_dir, custom_bgm_path) if enable_bgm else None
            mixed_master = temp_dir / "mixed_master.mp4"
            bgm_used = self._mix_bgm_and_loudnorm(
                video_in=merged_path,
                video_out=mixed_master,
                bgm_path=bgm_track,
                enable_bgm=enable_bgm,
                enable_loudnorm=enable_loudnorm,
            )

            # 3. Siapkan Maskot PiP Komentator (opsional, ukuran proporsional untuk 16:9 & 9:16)
            mascot_badge_path: Optional[Path] = None
            companion_mascot_badge_path: Optional[Path] = None
            mascot_used: Optional[str] = None
            if enable_mascot_overlay and mascot_image_path and mascot_image_path.exists():
                badge_size = 148 if script.aspect_ratio == "9:16" else 172
                mascot_badge_path = self._prepare_mascot_badge(
                    mascot_src=mascot_image_path,
                    out_png=temp_dir / "mascot_badge_primary.png",
                    size=badge_size,
                )
                if export_dual_format:
                    comp_size = 172 if script.aspect_ratio == "9:16" else 148
                    companion_mascot_badge_path = self._prepare_mascot_badge(
                        mascot_src=mascot_image_path,
                        out_png=temp_dir / "mascot_badge_companion.png",
                        size=comp_size,
                    )
                mascot_used = mascot_image_path.parent.name if mascot_image_path.name == "front.png" else mascot_image_path.name

            # 4. Generate SRT (YouTube CC) + ASS Safe-Zone Reels/TikTok
            srt_path = project_dir / "subtitles.srt"
            self.generate_srt(script.scenes, segment_durations, srt_path, transition_duration=actual_trans)

            ass_path = project_dir / "subtitles.ass"
            _, ass_count = self.generate_ass_reels_subtitles(
                scenes=script.scenes,
                segment_durations=segment_durations,
                ass_path=ass_path,
                aspect_ratio=script.aspect_ratio,
                transition_duration=actual_trans,
                subtitle_style=subtitle_style,
            )

            # 5. Burn ASS Safe-Zone + Watermark + Maskot PiP ke final_output.mp4
            mascot_msg = " + Maskot PiP" if mascot_badge_path else ""
            emit(0.72, f"FFmpeg: Membakar subtitle Safe-Zone{mascot_msg} & menyimpan final_output.mp4...")
            final_output = project_dir / "final_output.mp4"
            self._apply_subtitles_and_watermark(
                video_in=mixed_master,
                video_out=final_output,
                ass_path=ass_path if (burn_subtitles and ass_count > 0) else None,
                watermark_text=wm,
                aspect_ratio=script.aspect_ratio,
                mascot_badge_path=mascot_badge_path,
            )

            # 6. Opsional Dual-Format Export (9:16 untuk TikTok/Reels/Shorts & 16:9 untuk YouTube)
            secondary_path: Optional[Path] = None
            secondary_ratio: Optional[str] = None
            if export_dual_format:
                secondary_ratio = "9:16" if script.aspect_ratio == "16:9" else "16:9"
                sec_name = "final_vertical_9x16.mp4" if secondary_ratio == "9:16" else "final_youtube_16x9.mp4"
                emit(0.83, f"FFmpeg: Export Dual-Format ({secondary_ratio}) -> {sec_name}...")
                secondary_path = self._export_companion_ratio(
                    master_no_sub=mixed_master,
                    scenes=script.scenes,
                    segment_durations=segment_durations,
                    actual_transition=actual_trans,
                    target_ratio=secondary_ratio,
                    out_path=project_dir / sec_name,
                    temp_dir=temp_dir,
                    burn_subtitles=burn_subtitles,
                    watermark_text=wm,
                    mascot_badge_path=companion_mascot_badge_path or mascot_badge_path,
                    subtitle_style=subtitle_style,
                )

            # 7. Opsional Before/After Split-Screen Showcase 9:16 (Gambar Diam vs Jadinya Film)
            split_screen_path: Optional[Path] = None
            if export_split_screen:
                emit(0.92, "FFmpeg: Export Split-Screen Showcase (Gambar Diam vs Jadinya)...")
                split_screen_path = self._export_split_screen_showcase(
                    master_no_sub=mixed_master,
                    scenes=script.scenes,
                    project_dir=project_dir,
                    segment_durations=segment_durations,
                    actual_transition=actual_trans,
                    out_path=project_dir / "final_split_showcase.mp4",
                    temp_dir=temp_dir,
                    burn_subtitles=burn_subtitles,
                    watermark_text=wm,
                    subtitle_style=subtitle_style,
                )

            final_duration = self.probe_duration(final_output) or sum(segment_durations)
            emit(1.0, f"Render selesai! Durasi akhir: {final_duration:.1f}s (Loudness -14 LUFS).")
            return RenderOutputSummary(
                primary_video_path=str(final_output),
                duration_seconds=final_duration,
                aspect_ratio=script.aspect_ratio,
                secondary_video_path=str(secondary_path) if secondary_path else None,
                secondary_aspect_ratio=secondary_ratio,
                split_screen_video_path=str(split_screen_path) if split_screen_path else None,
                mascot_used=mascot_used,
                ass_subtitle_path=str(ass_path),
                srt_subtitle_path=str(srt_path),
                bgm_used=bgm_used,
                loudness_normalized=enable_loudnorm,
            )
        finally:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Merge Studio — Gabung Bahan Eksternal (Video/Gambar + VO + BGM)
    # ------------------------------------------------------------------

    def merge_external_assets(
        self,
        items: list[dict],
        output_path: Path,
        aspect_ratio: str = "9:16",
        image_duration: float = 5.0,
        transition_duration: float = 0.30,
        bgm_path: Optional[Path] = None,
        enable_loudnorm: bool = True,
        watermark_text: str = "",
        progress_cb: Optional[ProgressCallback] = None,
    ) -> dict:
        """Menggabungkan daftar video/gambar + VO opsional dari luar aplikasi menjadi 1 MP4 siap upload.

        Setiap item berupa dict:
          - `media_path`: Path atau str ke file video/gambar
          - `audio_path`: Optional[Path | str] ke file VO per klip
          - `duration`: Optional[float] override durasi untuk gambar
        """
        if not items:
            raise ValueError("Daftar bahan merge masih kosong. Tambahkan minimal 1 video atau gambar.")

        ok, info = self.check_ffmpeg_available()
        if not ok:
            raise RuntimeError(info)

        def emit(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(pct, msg)

        width, height = (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)
        image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_dir = output_path.parent / f"_merge_tmp_{int(output_path.stat().st_mtime) if output_path.exists() else 0}_{os.getpid()}"
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        temp_dir.mkdir(parents=True, exist_ok=True)

        try:
            segment_paths: list[Path] = []
            segment_durations: list[float] = []
            total = len(items)

            for idx, item in enumerate(items, start=1):
                media_path = Path(item["media_path"])
                if not media_path.exists():
                    raise FileNotFoundError(f"File bahan #{idx} tidak ditemukan: {media_path}")
                audio_raw = item.get("audio_path")
                audio_path = Path(audio_raw) if audio_raw else None
                if audio_path and not audio_path.exists():
                    raise FileNotFoundError(f"File VO #{idx} tidak ditemukan: {audio_path}")

                emit(0.05 + 0.55 * ((idx - 1) / total), f"Menyiapkan klip {idx}/{total}: {media_path.name}...")
                is_image = media_path.suffix.lower() in image_exts

                if is_image:
                    dur = float(item.get("duration") or image_duration or 5.0)
                    if audio_path:
                        vo_dur = self.probe_duration(audio_path)
                        if vo_dur > 0.2:
                            dur = vo_dur
                    base_clip = temp_dir / f"img_kb_{idx:02d}.mp4"
                    self.create_ken_burns_clip(
                        image_path=media_path,
                        output_clip_path=base_clip,
                        duration_seconds=max(1.0, dur),
                        aspect_ratio=aspect_ratio,
                    )
                    src_video = base_clip
                else:
                    src_video = media_path
                    dur = self.probe_duration(src_video)
                    if dur <= 0.1:
                        dur = float(image_duration or 5.0)

                seg_path = temp_dir / f"seg_{idx:02d}.mp4"
                vf = (
                    f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},fps=30,format=yuv420p"
                )

                if audio_path:
                    vo_dur = self.probe_duration(audio_path)
                    target_dur = max(dur, vo_dur) if (not is_image and vo_dur > 0.1) else dur
                    if is_image:
                        self.run_ffmpeg(
                            [
                                "-i", str(src_video),
                                "-i", str(audio_path),
                                "-vf", vf,
                                "-af", "aformat=sample_rates=44100:channel_layouts=stereo,apad",
                                "-t", f"{target_dur:.3f}",
                                "-map", "0:v:0",
                                "-map", "1:a:0",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                                str(seg_path),
                            ]
                        )
                    else:
                        # Untuk video + VO: tahan frame terakhir jika VO lebih panjang dari video
                        pad_tail = max(0.0, target_dur - dur)
                        vf_ext = f"{vf},tpad=stop_mode=clone:stop_duration={pad_tail:.3f}" if pad_tail > 0.05 else vf
                        self.run_ffmpeg(
                            [
                                "-i", str(src_video),
                                "-i", str(audio_path),
                                "-vf", vf_ext,
                                "-af", "aformat=sample_rates=44100:channel_layouts=stereo,apad",
                                "-t", f"{target_dur:.3f}",
                                "-map", "0:v:0",
                                "-map", "1:a:0",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                                str(seg_path),
                            ]
                        )
                    seg_dur = target_dur
                elif self.has_audio_stream(src_video):
                    self.run_ffmpeg(
                        [
                            "-i", str(src_video),
                            "-vf", vf,
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                            str(seg_path),
                        ]
                    )
                    seg_dur = self.probe_duration(seg_path) or dur
                else:
                    self.run_ffmpeg(
                        [
                            "-i", str(src_video),
                            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                            "-vf", vf,
                            "-shortest",
                            "-map", "0:v:0",
                            "-map", "1:a:0",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                            str(seg_path),
                        ]
                    )
                    seg_dur = self.probe_duration(seg_path) or dur

                segment_paths.append(seg_path)
                segment_durations.append(max(0.5, seg_dur))

            emit(0.68, f"FFmpeg: Menggabungkan {len(segment_paths)} klip...")
            merged_raw = temp_dir / "merged_raw.mp4"
            actual_trans = self._merge_segments(
                segment_paths=segment_paths,
                segment_durations=segment_durations,
                output_path=merged_raw,
                transition_duration=transition_duration,
            )

            emit(0.82, "FFmpeg: Mixing BGM Auto-Ducking & Normalisasi -14 LUFS...")
            mixed_out = temp_dir / "merged_mixed.mp4"
            valid_bgm = Path(bgm_path) if bgm_path and Path(bgm_path).exists() else None
            self._mix_bgm_and_loudnorm(
                video_in=merged_raw,
                video_out=mixed_out,
                bgm_path=valid_bgm,
                enable_bgm=bool(valid_bgm),
                enable_loudnorm=enable_loudnorm,
            )

            wm = (watermark_text or "").strip()
            if wm:
                emit(0.92, "FFmpeg: Menambahkan watermark...")
                wm_esc = escape_drawtext(wm)
                font_opt = ""
                for candidate in (Path(r"C:\Windows\Fonts\arial.ttf"), Path(r"C:\Windows\Fonts\segoeui.ttf")):
                    if candidate.exists():
                        font_opt = f"fontfile='{escape_ffmpeg_filter_path(candidate)}':"
                        break
                self.run_ffmpeg(
                    [
                        "-i", str(mixed_out),
                        "-vf", (
                            f"drawtext={font_opt}text='{wm_esc}':fontcolor=white@0.65:fontsize=26:"
                            "x=w-tw-32:y=32:shadowcolor=black@0.6:shadowx=2:shadowy=2"
                        ),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                        "-c:a", "copy",
                        str(output_path),
                    ]
                )
            else:
                shutil.copy2(mixed_out, output_path)

            final_duration = self.probe_duration(output_path) or sum(segment_durations)
            emit(1.0, f"Merge selesai! Durasi akhir: {final_duration:.1f}s")
            return {
                "output_path": str(output_path),
                "duration_seconds": final_duration,
                "clip_count": len(segment_paths),
                "aspect_ratio": aspect_ratio,
                "transition_used": actual_trans,
                "bgm_used": valid_bgm.name if valid_bgm else None,
            }
        finally:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
