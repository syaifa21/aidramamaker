"""Mesin Animasi Puppet 0-Token: cutout anti-aliased tanpa halo, auto-deteksi leher/bahu, lip-sync mulut 4x supersampled, gerak tangan, kedip mata, & Background Reuse."""

from __future__ import annotations

import math
import os
import struct
import subprocess
import wave
from collections import deque
from pathlib import Path
from typing import Optional

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageMath, ImageOps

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
    """Menghapus latar solid/studio pada resolusi penuh dengan tepi anti-aliased & color decontamination (tanpa halo putih/pecah)."""
    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as src:
        rgba = src.convert("RGBA")

    w, h = rgba.size
    rgb = rgba.convert("RGB")

    # 1. Sample warna latar dari 4 sudut
    px_orig = rgb.load()
    corners = [
        px_orig[1, 1],
        px_orig[w - 2, 1],
        px_orig[1, h - 2],
        px_orig[w - 2, h - 2],
    ]
    bg_r = sum(c[0] for c in corners) // 4
    bg_g = sum(c[1] for c in corners) // 4
    bg_b = sum(c[2] for c in corners) // 4

    # 2. Peta jarak warna di FULL RESOLUTION (kecepatan C via ImageChops)
    bg_solid = Image.new("RGB", (w, h), (bg_r, bg_g, bg_b))
    diff = ImageChops.difference(rgb, bg_solid)
    dr, dg, db = diff.split()
    max_diff = ImageChops.lighter(ImageChops.lighter(dr, dg), db)

    # Smooth alpha ramp di tepi (anti-aliased, bukan biner!)
    alpha_candidate = max_diff.point(lambda d: 0 if d <= 20 else (255 if d >= 72 else int((d - 20) * 255 / 52)))

    # 3. Konektivitas latar (flood-fill dari tepi + rongga tertutup di area bawah badan) pada skala 540px
    work_max = 540
    scale = min(1.0, work_max / max(w, h))
    sw, sh = max(32, int(w * scale)), max(32, int(h * scale))
    small_diff = max_diff.resize((sw, sh), Image.Resampling.BILINEAR)
    spx = small_diff.load()

    visited = bytearray(sw * sh)
    bg_mask = bytearray(sw * sh)
    q: deque[tuple[int, int]] = deque()
    for x in range(sw):
        q.append((x, 0))
        q.append((x, sh - 1))
    for y in range(sh):
        q.append((0, y))
        q.append((sw - 1, y))

    while q:
        x, y = q.popleft()
        idx = y * sw + x
        if visited[idx]:
            continue
        visited[idx] = 1
        if spx[x, y] <= 64:
            bg_mask[idx] = 1
            if x > 0:
                q.append((x - 1, y))
            if x + 1 < sw:
                q.append((x + 1, y))
            if y > 0:
                q.append((x, y - 1))
            if y + 1 < sh:
                q.append((x, y + 1))

    # Bersihkan juga kantong latar tertutup di sela lengan/kaki (area bawah > 48% tinggi)
    for yy in range(int(sh * 0.48), sh):
        row_off = yy * sw
        for xx in range(sw):
            if spx[xx, yy] <= 24:
                bg_mask[row_off + xx] = 1

    bg_ratio = sum(bg_mask) / max(1, sw * sh)
    if 0.06 <= bg_ratio <= 0.92:
        reach = Image.new("L", (sw, sh), 0)
        rpx = reach.load()
        for yy in range(sh):
            row_off = yy * sw
            for xx in range(sw):
                if bg_mask[row_off + xx]:
                    rpx[xx, yy] = 255
        # Dilasi 3px agar pinggiran anti-aliased ikut masuk zona matting, lalu upscale ke resolusi asli
        reach = reach.filter(ImageFilter.MaxFilter(5))
        reach_full = reach.resize((w, h), Image.Resampling.BILINEAR)
        # Di luar reach_full (interior karakter), alpha tetap 255; di dalam reach_full, pakai alpha_candidate yang halus!
        inv_reach = ImageChops.invert(reach_full)
        alpha_full = ImageChops.lighter(alpha_candidate, inv_reach)
        # Sedikit feathering 0.6px untuk kehalusan ekstra
        alpha_full = alpha_full.filter(ImageFilter.GaussianBlur(radius=0.6))
    else:
        # Fallback jika latar terlalu ramai/mirip karakter
        alpha_full = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(alpha_full)
        draw.ellipse([int(w * 0.08), int(h * 0.04), int(w * 0.92), int(h * 0.96)], fill=255)
        alpha_full = alpha_full.filter(ImageFilter.GaussianBlur(radius=12.0))

    # 4. Color Decontamination: buang bias warna latar (mis. putih) dari piksel tepi semi-transparan agar outline tetap pekat!
    r_ch, g_ch, b_ch = rgb.split()
    a_safe = alpha_full.point(lambda v: max(24, v))

    def _decontaminate(ch: Image.Image, bg_val: int) -> Image.Image:
        res = ImageMath.lambda_eval(
            lambda d, bv=bg_val: ((d["c"] - (255 - d["a"]) * bv / 255) * 255 / d["a_safe"]),
            c=ch,
            a=alpha_full,
            a_safe=a_safe,
        )
        return res.convert("L")

    r_clean = _decontaminate(r_ch, bg_r)
    g_clean = _decontaminate(g_ch, bg_g)
    b_clean = _decontaminate(b_ch, bg_b)
    out_rgba = Image.merge("RGBA", (r_clean, g_clean, b_clean, alpha_full))

    bbox = out_rgba.getbbox()
    if bbox:
        pad = 10
        crop_box = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(w, bbox[2] + pad),
            min(h, bbox[3] + pad),
        )
        out_rgba = out_rgba.crop(crop_box)

    out_rgba.save(out_png_path, format="PNG")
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
                smoothed: list[float] = []
                prev = 0.0
                for val in env:
                    cur = prev * 0.35 + val * 0.65
                    smoothed.append(cur)
                    prev = cur
                return smoothed
        except Exception:
            pass

    return [
        max(0.0, 0.55 * abs(math.sin(2.0 * math.pi * (i / fps) * 2.4)))
        if (i % (fps * 2)) < int(fps * 1.6)
        else 0.05
        for i in range(total_frames)
    ]


def _detect_neck_y(alpha_band: Image.Image) -> int:
    """Mencari baris tersempit (leher) di antara 35%..62% tinggi sprite agar pemisahan kepala tidak memotong pipi/dagu."""
    w, h = alpha_band.size
    y_start = int(h * 0.34)
    y_end = int(h * 0.62)
    px = alpha_band.load()
    best_y = int(h * 0.48)
    best_span = w + 1
    for yy in range(y_start, y_end):
        left = w
        right = -1
        for xx in range(w):
            if px[xx, yy] > 40:
                if xx < left:
                    left = xx
                if xx > right:
                    right = xx
        span = (right - left) if right >= left else w
        if 8 <= span < best_span:
            best_span = span
            best_y = yy
    return best_y


def _detect_face_box(head_img: Image.Image) -> tuple[int, int, int, int]:
    """Mendeteksi kotak wajah sebenarnya (mengabaikan topi tinggi) dari piksel kulit/wajah terang di dalam head_img."""
    w, h = head_img.size
    px = head_img.load()

    def _scan(luma_thresh: float) -> Optional[tuple[int, int, int, int]]:
        rows: list[tuple[int, int, int]] = []
        for yy in range(int(h * 0.12), max(int(h * 0.12) + 1, h - 2)):
            lx, rx, cnt = w, -1, 0
            for xx in range(w):
                r, g, b, a = px[xx, yy]
                if a > 200:
                    luma = 0.299 * r + 0.587 * g + 0.114 * b
                    if luma >= luma_thresh:
                        cnt += 1
                        if xx < lx:
                            lx = xx
                        if xx > rx:
                            rx = xx
            if cnt >= max(10, int(w * 0.14)):
                rows.append((yy, lx, rx))
        if not rows:
            return None
        # Ambil klaster baris terbesar yang berdekatan (area wajah utama, abaikan pantulan kecil di topi)
        clusters: list[list[tuple[int, int, int]]] = [[rows[0]]]
        for row in rows[1:]:
            if row[0] - clusters[-1][-1][0] <= 4:
                clusters[-1].append(row)
            else:
                clusters.append([row])
        best = max(clusters, key=len)
        if len(best) < 8:
            return None
        x0 = min(r[1] for r in best)
        x1 = max(r[2] for r in best)
        y0 = best[0][0]
        y1 = best[-1][0]
        return (x0, y0, x1, y1)

    found = _scan(195.0) or _scan(145.0)
    if found:
        return found
    bbox = head_img.getbbox() or (0, 0, w, h)
    return bbox


def _draw_smooth_mouth(
    head_img: Image.Image,
    cx: int,
    cy: int,
    mw: int,
    mh: int,
    is_open: bool,
) -> None:
    """Menggambar mulut ekspresif (senyum tertutup saat diam, terbuka dinamis saat bicara) pada resolusi 4x supersampled."""
    ss = 4
    pad = 8
    box_w = mw + pad * 2
    box_h = max(mh, mw // 2) + pad * 2
    hi = Image.new("RGBA", (box_w * ss, box_h * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hi)
    hcx, hcy = (box_w * ss) // 2, (box_h * ss) // 2

    if not is_open:
        # Senyum tertutup rapi
        arc_w = int(mw * 0.85) * ss
        arc_h = max(6, int(mw * 0.36)) * ss
        draw.arc(
            [hcx - arc_w // 2, hcy - arc_h // 2, hcx + arc_w // 2, hcy + arc_h // 2],
            start=15,
            end=165,
            fill=(24, 24, 24, 245),
            width=max(2, int(mw * 0.11)) * ss,
        )
    else:
        x0, y0 = hcx - (mw * ss) // 2, hcy - (mh * ss) // 2
        x1, y1 = hcx + (mw * ss) // 2, hcy + (mh * ss) // 2
        draw.ellipse([x0, y0, x1, y1], fill=(72, 16, 22, 248), outline=(22, 22, 22, 252), width=2 * ss)
        if mh >= 7:
            draw.ellipse(
                [x0 + (mw * ss) // 5, y0 + (mh * ss) // 2, x1 - (mw * ss) // 5, y1 - ss],
                fill=(235, 102, 118, 248),
            )
    lo = hi.resize((box_w, box_h), Image.Resampling.LANCZOS)
    head_img.alpha_composite(lo, (cx - box_w // 2, cy - box_h // 2))


class _RiggedPuppet:
    """Rigging halus tanpa potongan keras: auto-deteksi leher & kotak wajah, sambungan bahu ber-feather, & mulut 4x anti-aliased."""

    def __init__(self, sprite_path: Path, target_height: int) -> None:
        with Image.open(sprite_path) as im:
            rgba = im.convert("RGBA")
        scale = target_height / max(1, rgba.height)
        w = max(64, int(rgba.width * scale))
        h = max(80, target_height)
        self.base = rgba.resize((w, h), Image.Resampling.LANCZOS)
        self.w = w
        self.h = h

        # Auto-deteksi leher agar pipi/dagu tidak pernah terpotong!
        alpha_ch = self.base.getchannel("A")
        self.neck_y = _detect_neck_y(alpha_ch)

        # 1. Kepala (0 .. neck_y + feather 4px) + deteksi lingkaran wajah asli (abaikan topi)
        head_cut = min(h - 16, self.neck_y + 4)
        self.head = self.base.crop((0, 0, w, head_cut)).copy()
        fx0, fy0, fx1, fy1 = _detect_face_box(self.head)
        self.face_cx = (fx0 + fx1) // 2
        self.face_top = fy0
        self.face_w = max(24, fx1 - fx0)
        self.face_h = max(24, fy1 - fy0)

        # 2. Lengan Kiri & Kanan hanya di bawah leher (neck_y + 2 .. 82% tinggi) dengan feathering mulus di bahu
        self.arm_top_y = min(h - 24, self.neck_y + 2)
        self.arm_bot_y = min(h, int(h * 0.82))
        arm_zone_h = max(16, self.arm_bot_y - self.arm_top_y)

        # Buat mask lengan kiri & kanan dengan gradien horizontal di bahu agar tidak ada garis potong tajam
        l_cut_x = int(w * 0.30)
        r_cut_x = int(w * 0.70)
        feather = max(8, int(w * 0.05))

        l_arm_mask = Image.new("L", (w, arm_zone_h), 0)
        r_arm_mask = Image.new("L", (w, arm_zone_h), 0)
        lpx, rpx = l_arm_mask.load(), r_arm_mask.load()
        for yy in range(arm_zone_h):
            for xx in range(w):
                if xx <= l_cut_x - feather:
                    lpx[xx, yy] = 255
                elif xx < l_cut_x:
                    lpx[xx, yy] = int(255 * (l_cut_x - xx) / feather)
                if xx >= r_cut_x + feather:
                    rpx[xx, yy] = 255
                elif xx > r_cut_x:
                    rpx[xx, yy] = int(255 * (xx - r_cut_x) / feather)

        body_slice = self.base.crop((0, self.arm_top_y, w, self.arm_bot_y))
        body_a = body_slice.getchannel("A")

        # Alpha lengan = alpha asli * arm_mask; Alpha torso = alpha asli * (1 - l_mask - r_mask) -> jumlah tepat 100%, tanpa celah & tanpa dobel!
        l_alpha = ImageChops.multiply(body_a, l_arm_mask)
        r_alpha = ImageChops.multiply(body_a, r_arm_mask)
        arms_union = ImageChops.lighter(l_arm_mask, r_arm_mask)
        torso_keep = ImageChops.invert(arms_union)
        torso_mid_alpha = ImageChops.multiply(body_a, torso_keep)

        self.left_arm = body_slice.copy()
        self.left_arm.putalpha(l_alpha)
        self.left_arm = self.left_arm.crop((0, 0, l_cut_x + 2, arm_zone_h))

        self.right_arm = body_slice.copy()
        self.right_arm.putalpha(r_alpha)
        self.right_arm = self.right_arm.crop((max(0, r_cut_x - 2), 0, w, arm_zone_h))

        # Torso penuh dari neck_y .. h (dengan area lengan luar sudah dihapus mulus via torso_mid_alpha)
        self.torso = self.base.crop((0, self.arm_top_y, w, h)).copy()
        full_torso_a = self.torso.getchannel("A")
        full_torso_a.paste(torso_mid_alpha, (0, 0))
        self.torso.putalpha(full_torso_a)

    def render_pose(
        self,
        t_sec: float,
        talk_level: float,
        is_speaking: bool,
        blink: bool,
        phase_offset: float = 0.0,
    ) -> Image.Image:
        """Merender 1 frame pose karakter yang mulus (kepala, mulut 4x, kedip, bahu ber-feather, badan)."""
        pad_x = int(self.w * 0.28)
        pad_y = int(self.h * 0.20)
        canvas = Image.new("RGBA", (self.w + pad_x * 2, self.h + pad_y * 2), (0, 0, 0, 0))

        energy = talk_level if is_speaking else 0.10
        breath = math.sin(2.0 * math.pi * (t_sec + phase_offset) * 0.8)
        bounce_y = int(-abs(math.sin(t_sec * 8.5)) * 6.0 * energy + breath * 2.0)

        # 1. Gambar Torso (squash & stretch halus LANCZOS)
        torso_scale_y = 1.0 + 0.015 * breath + (0.016 * energy)
        torso_img = self.torso.resize(
            (self.torso.width, max(16, int(self.torso.height * torso_scale_y))),
            Image.Resampling.LANCZOS,
        )
        canvas.alpha_composite(torso_img, (pad_x, pad_y + self.arm_top_y + bounce_y))

        # 2. Lengan Kiri & Kanan (berayun halus tanpa memotong wajah)
        if is_speaking:
            l_angle = 11.0 * math.sin(t_sec * 6.2 + phase_offset) * (0.4 + 0.75 * energy) + 4.0
            r_angle = -12.0 * math.cos(t_sec * 5.6 + phase_offset) * (0.4 + 0.75 * energy) - 4.0
        else:
            l_angle = 2.5 * math.sin(t_sec * 1.8 + phase_offset)
            r_angle = -2.5 * math.cos(t_sec * 1.6 + phase_offset)

        l_rot = self.left_arm.rotate(l_angle, resample=Image.Resampling.BICUBIC, expand=True)
        r_rot = self.right_arm.rotate(r_angle, resample=Image.Resampling.BICUBIC, expand=True)
        canvas.alpha_composite(
            l_rot,
            (pad_x - (l_rot.width - self.left_arm.width) // 2, pad_y + self.arm_top_y + bounce_y),
        )
        r_base_x = max(0, int(self.w * 0.70) - 2)
        canvas.alpha_composite(
            r_rot,
            (pad_x + r_base_x - (r_rot.width - self.right_arm.width) // 2, pad_y + self.arm_top_y + bounce_y),
        )

        # 3. Kepala (angguk + miring ekspresif + kedip + mulut 4x supersampled)
        head_img = self.head.copy()
        hw, hh = head_img.size

        if blink:
            hdraw = ImageDraw.Draw(head_img)
            eye_y = self.face_top + int(self.face_h * 0.42)
            eye_h = max(3, int(self.face_h * 0.05))
            hdraw.rounded_rectangle(
                [self.face_cx - int(self.face_w * 0.25), eye_y, self.face_cx - int(self.face_w * 0.06), eye_y + eye_h],
                radius=2,
                fill=(35, 35, 35, 215),
            )
            hdraw.rounded_rectangle(
                [self.face_cx + int(self.face_w * 0.06), eye_y, self.face_cx + int(self.face_w * 0.25), eye_y + eye_h],
                radius=2,
                fill=(35, 35, 35, 215),
            )

        mouth_cy = self.face_top + int(self.face_h * 0.76)
        is_open = is_speaking and talk_level > 0.14
        mw = max(14, int(self.face_w * (0.20 + (0.05 * talk_level if is_open else 0.0))))
        mh = max(6, int(self.face_h * (0.05 + 0.14 * talk_level)))
        _draw_smooth_mouth(head_img, self.face_cx, mouth_cy, mw, mh, is_open=is_open)

        head_tilt = (3.8 * math.sin(t_sec * 4.0 + phase_offset) * energy) if is_speaking else (1.2 * breath)
        head_rot = head_img.rotate(head_tilt, resample=Image.Resampling.BICUBIC, expand=True)
        hx = pad_x + (self.w - head_rot.width) // 2
        hy = pad_y + bounce_y + int(-2.5 * energy) - (head_rot.height - hh) // 2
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

        # 1. Siapkan Background ber-depth
        bg_work_w, bg_work_h = int(width * 1.12), int(height * 1.12)
        with Image.open(background_path) as bg_src:
            bg_base = ImageOps.fit(bg_src.convert("RGB"), (bg_work_w, bg_work_h), method=Image.Resampling.LANCZOS)
        bg_base = bg_base.filter(ImageFilter.GaussianBlur(radius=1.4))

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
            "20",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(output_clip_path),
        ]
        proc = subprocess.Popen(cmd, **_windows_popen_kwargs())
        assert proc.stdin is not None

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

                pan_dir = 1 if (scene_number % 2 == 1) else -1
                max_dx = bg_work_w - width
                max_dy = bg_work_h - height
                crop_x = int(max_dx * (0.5 + 0.38 * pan_dir * (progress - 0.5)))
                crop_y = int(max_dy * (0.5 - 0.25 * progress))
                crop_x = max(0, min(max_dx, crop_x))
                crop_y = max(0, min(max_dy, crop_y))
                frame = bg_base.crop((crop_x, crop_y, crop_x + width, crop_y + height)).convert("RGBA")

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

                    shadow = Image.new("RGBA", (int(puppet.w * 0.85), 26), (0, 0, 0, 0))
                    sdraw = ImageDraw.Draw(shadow)
                    sdraw.ellipse([0, 0, shadow.width, shadow.height], fill=(0, 0, 0, 95))
                    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=5))
                    frame.alpha_composite(shadow, (max(0, cx - shadow.width // 2), min(height - 28, ground_y - 12)))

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
