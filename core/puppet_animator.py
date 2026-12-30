"""Mesin Animasi Puppet 0-Token: menggerakkan mulut (lip-sync audio), tangan/lengan, kepala, kedipan mata, dan badan di atas Background terpisah yang bisa di-reuse."""

from __future__ import annotations

import math
import os
import struct
import subprocess
import wave
from collections import deque
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from core.config import AppConfig


def _windows_popen_kwargs() -> dict:
    kwargs: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kwargs


def extract_character_cutout(image_path: Path, out_png_path: Path) -> Path:
    """Menghapus latar solid/studio dari foto karakter menjadi sprite RGBA transparan (tanpa library eksternal)."""
    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as src:
        rgba = src.convert("RGBA")

    w, h = rgba.size
    # Perkecil sementara untuk flood-fill cepat & bersih, lalu terapkan ke alpha asli
    work_max = 360
    scale = min(1.0, work_max / max(w, h))
    sw, sh = max(32, int(w * scale)), max(32, int(h * scale))
    small = rgba.resize((sw, sh), Image.Resampling.BILINEAR)
    px = small.load()

    # Sample warna latar dari 4 sudut
    corners = [
        px[1, 1][:3],
        px[sw - 2, 1][:3],
        px[1, sh - 2][:3],
        px[sw - 2, sh - 2][:3],
    ]
    bg_r = sum(c[0] for c in corners) // 4
    bg_g = sum(c[1] for c in corners) // 4
    bg_b = sum(c[2] for c in corners) // 4

    def color_dist(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
        return math.sqrt((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2)

    visited = bytearray(sw * sh)
    bg_mask = bytearray(sw * sh)
    q: deque[tuple[int, int]] = deque()

    # Seed dari seluruh tepi gambar
    for x in range(sw):
        q.append((x, 0))
        q.append((x, sh - 1))
    for y in range(sh):
        q.append((0, y))
        q.append((sw - 1, y))

    hard_thresh = 48.0
    while q:
        x, y = q.popleft()
        idx = y * sw + x
        if visited[idx]:
            continue
        visited[idx] = 1
        r, g, b, _a = px[x, y]
        # Cek kedekatan terhadap rata-rata latar atau sudut terdekat
        d_avg = color_dist((r, g, b), (bg_r, bg_g, bg_b))
        d_min = min(color_dist((r, g, b), c) for c in corners)
        if min(d_avg, d_min) <= hard_thresh:
            bg_mask[idx] = 1
            if x > 0:
                q.append((x - 1, y))
            if x + 1 < sw:
                q.append((x + 1, y))
            if y > 0:
                q.append((x, y - 1))
            if y + 1 < sh:
                q.append((x, y + 1))

    bg_ratio = sum(bg_mask) / max(1, sw * sh)
    alpha_small = Image.new("L", (sw, sh), 255)
    apx = alpha_small.load()

    if 0.06 <= bg_ratio <= 0.90:
        for yy in range(sh):
            for xx in range(sw):
                if bg_mask[yy * sw + xx]:
                    apx[xx, yy] = 0
        # Haluskan tepi cutout dengan sedikit blur
        alpha_small = alpha_small.filter(ImageFilter.GaussianBlur(radius=1.2))
    else:
        # Fallback jika latar terlalu ramai/mirip karakter: feather oval lembut agar tetap menyatu
        draw = ImageDraw.Draw(alpha_small)
        draw.rectangle([0, 0, sw, sh], fill=0)
        draw.ellipse([int(sw * 0.08), int(sh * 0.04), int(sw * 0.92), int(sh * 0.96)], fill=255)
        alpha_small = alpha_small.filter(ImageFilter.GaussianBlur(radius=8.0))

    alpha_full = alpha_small.resize((w, h), Image.Resampling.BICUBIC)
    rgba.putalpha(alpha_full)

    bbox = rgba.getbbox()
    if bbox:
        pad = 8
        crop_box = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(w, bbox[2] + pad),
            min(h, bbox[3] + pad),
        )
        rgba = rgba.crop(crop_box)

    rgba.save(out_png_path, format="PNG")
    return out_png_path


def compute_audio_envelope(
    audio_path: Optional[Path],
    fps: int = 24,
    duration_seconds: float = 6.0,
) -> list[float]:
    """Menghitung amplitudo suara per frame (0.0..1.0) dari file WAV untuk lip-sync & gestur tangan."""
    total_frames = max(fps * 2, int(round(duration_seconds * fps)))
    if audio_path and audio_path.exists() and audio_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_path), "rb") as wf:
                n_channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                framerate = wf.getframerate()
                n_frames = wf.getnframes()
                raw = wf.readframes(n_frames)

            if sampwidth == 2 and n_frames > 0 and framerate > 0:
                samples = struct.unpack(f"<{n_frames * n_channels}h", raw)
                if n_channels > 1:
                    samples = samples[::n_channels]
                samples_per_video_frame = max(1, int(framerate / fps))
                env: list[float] = []
                for f_idx in range(total_frames):
                    start = f_idx * samples_per_video_frame
                    end = min(len(samples), start + samples_per_video_frame)
                    if start >= len(samples):
                        env.append(0.0)
                        continue
                    chunk = samples[start:end]
                    rms = math.sqrt(sum(s * s for s in chunk) / max(1, len(chunk))) / 32768.0
                    env.append(min(1.0, rms * 4.5))
                # Smoothing ringan agar gerakan mulut natural
                smoothed: list[float] = []
                prev = 0.0
                for val in env:
                    cur = prev * 0.35 + val * 0.65
                    smoothed.append(cur)
                    prev = cur
                return smoothed
        except Exception:
            pass

    # Fallback ritme bicara alami jika audio bukan WAV
    return [
        max(0.0, 0.55 * abs(math.sin(2.0 * math.pi * (i / fps) * 2.4)))
        if (i % (fps * 2)) < int(fps * 1.6)
        else 0.05
        for i in range(total_frames)
    ]


class _RiggedPuppet:
    """Memecah sprite karakter RGBA menjadi bagian Kepala, Badan, Tangan Kiri, dan Tangan Kanan yang bisa bergerak."""

    def __init__(self, sprite_path: Path, target_height: int) -> None:
        with Image.open(sprite_path) as im:
            rgba = im.convert("RGBA")
        scale = target_height / max(1, rgba.height)
        w = max(48, int(rgba.width * scale))
        h = max(64, target_height)
        self.base = rgba.resize((w, h), Image.Resampling.LANCZOS)
        self.w = w
        self.h = h

        # Zona anatomi proporsional (dengan feathering di sambungan agar mulus)
        self.head_split_y = int(h * 0.47)
        self.arm_top_y = int(h * 0.38)
        self.arm_bot_y = int(h * 0.78)
        self.left_arm_x = int(w * 0.30)
        self.right_arm_x = int(w * 0.70)

        # 1. Kepala (0 .. head_split_y)
        self.head = self.base.crop((0, 0, w, self.head_split_y))

        # 2. Badan tengah (tanpa lengan luar saat lengan digerakkan)
        self.torso = self.base.crop((0, int(h * 0.40), w, h)).copy()
        # Redupkan bagian lengan pada torso agar tidak dobel saat lengan berputar
        tpx = self.torso.load()
        for yy in range(self.torso.height):
            abs_y = yy + int(h * 0.40)
            if self.arm_top_y <= abs_y <= self.arm_bot_y:
                for xx in range(w):
                    if xx < int(w * 0.24) or xx > int(w * 0.76):
                        r, g, b, a = tpx[xx, yy]
                        tpx[xx, yy] = (r, g, b, 0)

        # 3. Lengan kiri & kanan
        self.left_arm = self.base.crop((0, self.arm_top_y, int(w * 0.34), self.arm_bot_y))
        self.right_arm = self.base.crop((int(w * 0.66), self.arm_top_y, w, self.arm_bot_y))

    def render_pose(
        self,
        t_sec: float,
        talk_level: float,
        is_speaking: bool,
        blink: bool,
        phase_offset: float = 0.0,
    ) -> Image.Image:
        """Merender 1 frame pose karakter dengan mulut, tangan, kepala, dan badan yang bergerak."""
        pad_x = int(self.w * 0.28)
        pad_y = int(self.h * 0.20)
        canvas = Image.new("RGBA", (self.w + pad_x * 2, self.h + pad_y * 2), (0, 0, 0, 0))

        # Energi gerak
        energy = talk_level if is_speaking else 0.12
        breath = math.sin(2.0 * math.pi * (t_sec + phase_offset) * 0.8)
        bounce_y = int(-abs(math.sin(t_sec * 9.0)) * 7.0 * energy + breath * 2.5)

        # 1. Gambar Torso (sedikit squash & stretch)
        torso_scale_y = 1.0 + 0.018 * breath + (0.02 * energy)
        torso_img = self.torso.resize(
            (self.torso.width, max(16, int(self.torso.height * torso_scale_y))),
            Image.Resampling.BILINEAR,
        )
        canvas.alpha_composite(torso_img, (pad_x, pad_y + int(self.h * 0.40) + bounce_y))

        # 2. Lengan Kiri & Kanan (berayun/melambai saat bicara!)
        if is_speaking:
            l_angle = 12.0 * math.sin(t_sec * 6.5 + phase_offset) * (0.4 + 0.8 * energy) + 6.0
            r_angle = -14.0 * math.cos(t_sec * 5.8 + phase_offset) * (0.4 + 0.8 * energy) - 6.0
        else:
            l_angle = 3.0 * math.sin(t_sec * 1.8 + phase_offset)
            r_angle = -3.0 * math.cos(t_sec * 1.6 + phase_offset)

        l_rot = self.left_arm.rotate(l_angle, resample=Image.Resampling.BICUBIC, expand=True)
        r_rot = self.right_arm.rotate(r_angle, resample=Image.Resampling.BICUBIC, expand=True)
        canvas.alpha_composite(
            l_rot,
            (pad_x - (l_rot.width - self.left_arm.width) // 2, pad_y + self.arm_top_y + bounce_y - 4),
        )
        canvas.alpha_composite(
            r_rot,
            (
                pad_x + int(self.w * 0.66) - (r_rot.width - self.right_arm.width) // 2,
                pad_y + self.arm_top_y + bounce_y - 4,
            ),
        )

        # 3. Kepala (angguk + miring ekspresif + kedip + mulut lip-sync)
        head_img = self.head.copy()
        hw, hh = head_img.size
        hdraw = ImageDraw.Draw(head_img)

        # Kedipan mata natural tiap ~2.8 detik
        if blink:
            eye_y = int(hh * 0.48)
            eye_h = max(3, int(hh * 0.045))
            hdraw.rectangle([int(hw * 0.28), eye_y, int(hw * 0.44), eye_y + eye_h], fill=(35, 35, 35, 220))
            hdraw.rectangle([int(hw * 0.56), eye_y, int(hw * 0.72), eye_y + eye_h], fill=(35, 35, 35, 220))

        # Lip-sync mulut reaktif suara!
        if is_speaking and talk_level > 0.14:
            mouth_cx = hw // 2
            mouth_cy = int(hh * 0.72)
            mw = max(10, int(hw * (0.14 + 0.06 * talk_level)))
            mh = max(4, int(hh * (0.04 + 0.11 * talk_level)))
            # Rongga mulut gelap + lidah merah muda + outline
            hdraw.ellipse(
                [mouth_cx - mw // 2, mouth_cy - mh // 2, mouth_cx + mw // 2, mouth_cy + mh // 2],
                fill=(75, 18, 22, 235),
                outline=(20, 20, 20, 240),
                width=2,
            )
            if mh >= 8:
                hdraw.ellipse(
                    [mouth_cx - mw // 3, mouth_cy, mouth_cx + mw // 3, mouth_cy + mh // 2 - 1],
                    fill=(235, 105, 120, 240),
                )

        head_tilt = (4.5 * math.sin(t_sec * 4.2 + phase_offset) * energy) if is_speaking else (1.5 * breath)
        head_rot = head_img.rotate(head_tilt, resample=Image.Resampling.BICUBIC, expand=True)
        hx = pad_x + (self.w - head_rot.width) // 2
        hy = pad_y + bounce_y + int(-3 * energy) - (head_rot.height - hh) // 2
        canvas.alpha_composite(head_rot, (hx, hy))

        return canvas


class PuppetAnimator:
    """Engine kompositing 2D/2.5D Puppet Animation + Background Reuse (0 Token Video)."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.ffmpeg_bin = config.ffmpeg_path or "ffmpeg"

    def render_puppet_scene_clip(
        self,
        background_path: Path,
        actor_sprites: list[tuple[str, Path]],
        primary_speaker_id: Optional[str],
        audio_path: Optional[Path],
        output_clip_path: Path,
        duration_seconds: int = 6,
        aspect_ratio: str = "9:16",
        scene_number: int = 1,
        fps: int = 24,
    ) -> Path:
        """Merender klip MP4 animasi puppet (mulut, tangan, kepala, kedipan mata) di atas Background terpisah."""
        width, height = (1280, 720) if aspect_ratio == "16:9" else (720, 1280)
        dur = max(2, int(duration_seconds))
        total_frames = max(fps * 2, dur * fps)
        output_clip_path.parent.mkdir(parents=True, exist_ok=True)

        # 1. Siapkan Background ber-depth (sedikit diperbesar agar bisa pan/zoom 2.5D halus)
        bg_work_w, bg_work_h = int(width * 1.12), int(height * 1.12)
        with Image.open(background_path) as bg_src:
            bg_base = ImageOps.fit(bg_src.convert("RGB"), (bg_work_w, bg_work_h), method=Image.Resampling.LANCZOS)
        bg_base = bg_base.filter(ImageFilter.GaussianBlur(radius=1.5))

        # 2. Rig seluruh aktor (maks 3 aktor per scene)
        sprites = actor_sprites[:3]
        puppets: list[tuple[str, _RiggedPuppet]] = []
        char_h = int(height * (0.56 if aspect_ratio == "9:16" else 0.72))
        for aid, sp_path in sprites:
            if sp_path.exists():
                puppets.append((aid, _RiggedPuppet(sp_path, target_height=char_h)))

        # 3. Envelope suara untuk lip-sync & gestur tangan
        envelope = compute_audio_envelope(audio_path=audio_path, fps=fps, duration_seconds=float(dur))

        # 4. Buka pipe ke FFmpeg
        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "-",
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
        proc = subprocess.Popen(cmd, **_windows_popen_kwargs())
        assert proc.stdin is not None

        # Posisi panggung karakter
        n_chars = len(puppets)
        if n_chars == 1:
            x_ratios = [0.50]
        elif n_chars == 2:
            x_ratios = [0.30, 0.70]
        else:
            x_ratios = [0.22, 0.50, 0.78]

        ground_y = int(height * (0.86 if aspect_ratio == "9:16" else 0.92))

        try:
            for f_idx in range(total_frames):
                t_sec = f_idx / fps
                progress = f_idx / max(1, total_frames - 1)
                talk = envelope[f_idx] if f_idx < len(envelope) else 0.0
                blink = (f_idx % 68) in (64, 65, 66)

                # Parallax pan/zoom Background
                pan_dir = 1 if (scene_number % 2 == 1) else -1
                max_dx = bg_work_w - width
                max_dy = bg_work_h - height
                crop_x = int(max_dx * (0.5 + 0.38 * pan_dir * (progress - 0.5)))
                crop_y = int(max_dy * (0.5 - 0.25 * progress))
                crop_x = max(0, min(max_dx, crop_x))
                crop_y = max(0, min(max_dy, crop_y))
                frame = bg_base.crop((crop_x, crop_y, crop_x + width, crop_y + height)).convert("RGBA")

                # Render tiap puppet + bayangan tanah
                for idx, (aid, puppet) in enumerate(puppets):
                    is_speaker = (primary_speaker_id == aid) or (primary_speaker_id is None and idx == 0)
                    pose = puppet.render_pose(
                        t_sec=t_sec,
                        talk_level=talk,
                        is_speaking=is_speaker,
                        blink=blink,
                        phase_offset=idx * 1.3,
                    )
                    cx = int(width * x_ratios[idx])
                    px = cx - pose.width // 2
                    py = ground_y - pose.height + int(puppet.h * 0.14)

                    # Bayangan elips di tanah agar karakter menyatu dengan BG 3D
                    shadow = Image.new("RGBA", (int(puppet.w * 0.85), 26), (0, 0, 0, 0))
                    sdraw = ImageDraw.Draw(shadow)
                    sdraw.ellipse([0, 0, shadow.width, shadow.height], fill=(0, 0, 0, 95))
                    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=5))
                    frame.alpha_composite(shadow, (max(0, cx - shadow.width // 2), min(height - 28, ground_y - 12)))

                    # Komposit karakter (clip aman)
                    frame.alpha_composite(pose, (px, py))

                proc.stdin.write(frame.convert("RGB").tobytes())

            proc.stdin.close()
            stderr_bytes = proc.stderr.read() if proc.stderr else b""
            ret = proc.wait(timeout=120)
            if ret != 0:
                err = stderr_bytes.decode("utf-8", errors="replace")[-800:]
                raise RuntimeError(f"FFmpeg PuppetAnimator gagal (code {ret}): {err}")
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            if proc.poll() is None:
                proc.kill()

        return output_clip_path
