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

from core.config import AppConfig
from core.schemas import EpisodeScript, RenderOutputSummary, Scene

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
    ) -> tuple[Path, int]:
        """Menghasilkan subtitle ASS bergaya Reels/TikTok/Shorts (chunk 3-5 kata & posisi Safe Zone)."""
        is_vertical = aspect_ratio == "9:16"
        play_res_x, play_res_y = (720, 1280) if is_vertical else (1280, 720)
        # Safe Zone TikTok / IG Reels / FB Reels / YT Shorts:
        # 9:16 -> MarginV=340 (~26.5% dari bawah agar tidak tertutup caption & tombol bawah), MarginR=95 (hindari ikon kanan)
        # 16:9 -> MarginV=56 di bawah layar YouTube
        font_size = 44 if is_vertical else 38
        margin_l = 55 if is_vertical else 80
        margin_r = 95 if is_vertical else 80
        margin_v = 340 if is_vertical else 56
        outline_w = 4 if is_vertical else 3
        words_per_chunk = 4 if is_vertical else 7

        # Warna ASS memakai format &HAABBGGRR (Kuning terang #FFE600 = &H0000E6FF, Putih = &H00FFFFFF)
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
            f"Style: ReelsPop,Arial,{font_size},&H0000E6FF,&H00FFFFFF,&H00000000,&H99000000,"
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
                safe_chunk = chunk.replace("{", "(").replace("}", ")").upper() if is_vertical else chunk.replace("{", "(").replace("}", ")")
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

    def _apply_subtitles_and_watermark(
        self,
        video_in: Path,
        video_out: Path,
        ass_path: Optional[Path],
        watermark_text: str,
        aspect_ratio: str,
    ) -> None:
        """Membakar subtitle ASS Safe-Zone + watermark opsional ke video output."""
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

        if not vf_filters:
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
            )
            if cnt == 0:
                companion_ass = None

        self._apply_subtitles_and_watermark(
            video_in=reframed,
            video_out=out_path,
            ass_path=companion_ass,
            watermark_text=watermark_text,
            aspect_ratio=target_ratio,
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
        enable_bgm: bool = True,
        custom_bgm_path: Optional[Path] = None,
        enable_loudnorm: bool = True,
        enable_transitions: bool = True,
        export_dual_format: bool = False,
        watermark_text: Optional[str] = None,
        progress_cb: Optional[ProgressCallback] = None,
    ) -> RenderOutputSummary:
        """Merakit seluruh scene menjadi `final_output.mp4` (+ opsional dual format 9:16 & 16:9) siap upload."""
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
                    0.08 + (idx - 1) / max(1, total_scenes) * 0.38,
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
            emit(0.50, "FFmpeg: Menggabungkan scene dengan transisi halus (xfade)...")
            merged_path = temp_dir / "merged_raw.mp4"
            actual_trans = self._merge_segments(
                segment_paths=segment_paths,
                segment_durations=segment_durations,
                output_path=merged_path,
                transition_duration=0.30 if enable_transitions else 0.0,
            )

            # 2. Mixing BGM Auto-Ducking + Loudness -14 LUFS
            emit(0.64, "FFmpeg: Mixing BGM Auto-Ducking & Normalisasi Loudness (-14 LUFS)...")
            bgm_track = self.resolve_bgm_track(script.theme_id, project_dir, custom_bgm_path) if enable_bgm else None
            mixed_master = temp_dir / "mixed_master.mp4"
            bgm_used = self._mix_bgm_and_loudnorm(
                video_in=merged_path,
                video_out=mixed_master,
                bgm_path=bgm_track,
                enable_bgm=enable_bgm,
                enable_loudnorm=enable_loudnorm,
            )

            # 3. Generate SRT (YouTube CC) + ASS Safe-Zone Reels/TikTok
            srt_path = project_dir / "subtitles.srt"
            self.generate_srt(script.scenes, segment_durations, srt_path, transition_duration=actual_trans)

            ass_path = project_dir / "subtitles.ass"
            _, ass_count = self.generate_ass_reels_subtitles(
                scenes=script.scenes,
                segment_durations=segment_durations,
                ass_path=ass_path,
                aspect_ratio=script.aspect_ratio,
                transition_duration=actual_trans,
            )

            # 4. Burn ASS Safe-Zone + Watermark ke final_output.mp4
            emit(0.78, "FFmpeg: Membakar subtitle Safe-Zone & menyimpan final_output.mp4...")
            final_output = project_dir / "final_output.mp4"
            self._apply_subtitles_and_watermark(
                video_in=mixed_master,
                video_out=final_output,
                ass_path=ass_path if (burn_subtitles and ass_count > 0) else None,
                watermark_text=wm,
                aspect_ratio=script.aspect_ratio,
            )

            # 5. Opsional Dual-Format Export (9:16 untuk TikTok/Reels/Shorts & 16:9 untuk YouTube)
            secondary_path: Optional[Path] = None
            secondary_ratio: Optional[str] = None
            if export_dual_format:
                secondary_ratio = "9:16" if script.aspect_ratio == "16:9" else "16:9"
                sec_name = "final_vertical_9x16.mp4" if secondary_ratio == "9:16" else "final_youtube_16x9.mp4"
                emit(0.88, f"FFmpeg: Export Dual-Format ({secondary_ratio}) -> {sec_name}...")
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
                )

            final_duration = self.probe_duration(final_output) or sum(segment_durations)
            emit(1.0, f"Render selesai! Durasi akhir: {final_duration:.1f}s (Loudness -14 LUFS).")
            return RenderOutputSummary(
                primary_video_path=str(final_output),
                duration_seconds=final_duration,
                aspect_ratio=script.aspect_ratio,
                secondary_video_path=str(secondary_path) if secondary_path else None,
                secondary_aspect_ratio=secondary_ratio,
                ass_subtitle_path=str(ass_path),
                srt_subtitle_path=str(srt_path),
                bgm_used=bgm_used,
                loudness_normalized=enable_loudnorm,
            )
        finally:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
