#!/usr/bin/env python3
"""animasi-cozy: ubah naskah + suara jadi video animasi 3D.

  cozy.py cek                       periksa alat (tambahkan --pasang kalau ada yang kurang)
  cozy.py contoh   PROYEK           buat proyek baru dari contoh Labu dan Pak Darmo
  cozy.py lembar   PROYEK           gambar lembar karakter + pratinjau 3D berputar (HTML)
  cozy.py potong   PROYEK rekaman.wav   pecah satu rekaman jadi satu file per dialog
  cozy.py suara-contoh PROYEK       suara bohongan untuk uji coba
  cozy.py frame    PROYEK 1 3 akhir gambar contoh dari adegan pilihan
  cozy.py render   PROYEK           render (aman diulang: melanjutkan yang belum selesai)
"""
import argparse, array, functools, hashlib, json, math, os, queue, random, re, shutil, subprocess, sys, tarfile, tempfile, threading, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

print = functools.partial(print, flush=True)
SKILL = Path(__file__).resolve().parent.parent
MESIN, CONTOH = SKILL / "mesin", SKILL / "contoh"
GUDANG = Path(os.environ.get("COZY_GUDANG", Path.home() / ".cache" / "animasi-cozy"))
UKURAN = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)}
HZ, SEGMEN = 48000, 30          # frekuensi suara; jumlah frame per potongan video


def gagal(pesan):
    sys.exit("GAGAL: " + pesan)


# ---------- alat ----------
def cari_ffmpeg():
    if shutil.which("ffmpeg"):
        return shutil.which("ffmpeg")
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def cari_browser():
    if os.environ.get("COZY_BROWSER"):
        return os.environ["COZY_BROWSER"]
    for n in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "msedge"):
        if shutil.which(n):
            return shutil.which(n)
    if os.name == "nt":
        for p in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"),
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        ):
            if p and Path(p).is_file():
                return p
    akar = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH"), "/opt/pw-browsers", str(Path.home() / ".cache/ms-playwright")]
    for a in filter(None, akar):
        for pola in ("chromium", "chromium-*/chrome-linux*/chrome", "chromium_headless_shell-*/chrome-*/*headless*shell"):
            for f in sorted(Path(a).glob(pola), reverse=True):
                if f.is_file() and os.access(f, os.X_OK):
                    return str(f)
    f = GUDANG / "chromium" / "chromium"
    return str(f) if f.exists() else None


BONGKAR = """const fs=require('fs'),z=require('zlib'),[a,b]=process.argv.slice(1);
for(const [n,m] of [['chromium',0o755],['swiftshader.tar',0o644],['al2023.tar',0o644]])
  fs.writeFileSync(b+'/'+n,z.brotliDecompressSync(fs.readFileSync(a+'/'+n+'.br')),{mode:m});"""


def urai(arsip, tujuan):
    with tarfile.open(arsip) as t:
        t.extractall(tujuan, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))


def pasang():
    """Hanya dipakai kalau alatnya belum ada. Sumbernya PyPI dan npm resmi."""
    if not cari_ffmpeg():
        print("Memasang ffmpeg (paket imageio-ffmpeg dari PyPI)...")
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "imageio-ffmpeg"])
        if r.returncode:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "imageio-ffmpeg"])
    if not cari_browser():
        print("Memasang Chromium (paket @sparticuz/chromium dari npm, sekitar 76 MB)...")
        if not (shutil.which("npm") and shutil.which("node")):
            gagal("npm tidak ada, jadi Chromium tidak bisa dipasang di sini.")
        tujuan = GUDANG / "chromium"
        with tempfile.TemporaryDirectory() as t:
            if subprocess.run(["npm", "pack", "--silent", "@sparticuz/chromium"], cwd=t).returncode:
                gagal("npm tidak bisa mengunduh. Cek izin jaringan di Settings > Capabilities.")
            urai(next(Path(t).glob("*.tgz")), t)
            shutil.rmtree(tujuan, ignore_errors=True)
            tujuan.mkdir(parents=True)
            subprocess.run(["node", "-e", BONGKAR, f"{t}/package/bin", str(tujuan)], check=True)
            for n in ("swiftshader.tar", "al2023.tar"):
                urai(tujuan / n, tujuan); (tujuan / n).unlink()


def alat():
    f, b = cari_ffmpeg(), cari_browser()
    if not f or not b:
        gagal("alat belum lengkap (" + ", ".join(n for n, x in (("ffmpeg", f), ("Chromium", b)) if not x) + "). Jalankan: cozy.py cek --pasang")
    return f, b


# ---------- proyek ----------
def baca(proyek, nama):
    f = Path(proyek) / nama
    if not f.exists():
        gagal(f"{f} tidak ada.")
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        gagal(f"{nama} rusak di baris {e.lineno}: {e.msg}")


def berkas_suara(proyek, a):
    for d in (Path(proyek) / "suara", Path(proyek)):
        if a.get("suara") and (d / a["suara"]).exists():
            return d / a["suara"]
    return None


def dekode(f, hz=HZ):
    r = subprocess.run([alat()[0], "-v", "error", "-i", str(f), "-ac", "1", "-ar", str(hz), "-f", "s16le", "-"], capture_output=True)
    if r.returncode or not r.stdout:
        gagal(f"file suara {Path(f).name} tidak terbaca.")
    x = array.array("h")
    x.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    return x


def kira_detik(dialog):
    return max(1.2, len(re.findall(r"\w+", dialog or "")) / 2.6 + 0.3)


def analisis(x, fps, awal, total):
    """Volume (0..1) dan lebar mulut (0..1) untuk tiap frame video."""
    n = HZ // fps
    vol, silang = [], []
    for i in range(total):
        s = x[max(0, i * n - awal) : max(0, (i + 1) * n - awal)]
        if len(s) < n // 2:
            vol.append(0.0); silang.append(0.0); continue
        s = s[::4]
        vol.append(math.sqrt(sum(v * v for v in s) / len(s)))
        silang.append(sum(1 for a, b in zip(s, s[1:]) if (a < 0) != (b < 0)) / len(s))
    isi = sorted(v for v in vol if v > 60)
    keras = isi[int(len(isi) * 0.92)] if isi else 1.0
    vol = [min(1.0, max(0.0, v / keras - 0.06) / 0.94) ** 0.75 for v in vol]
    halus, h = [], 0.0
    for v in vol:                       # membuka cepat, menutup sedikit lebih pelan
        h += (v - h) * (0.75 if v > h else 0.5)
        halus.append(round(h, 3))
    urut = sorted(z for z, v in zip(silang, vol) if v > 0.1) or [0.05]
    lo, hi = urut[int(len(urut) * 0.1)], urut[int(len(urut) * 0.9)]
    lebar, h = [], 0.5
    for z in silang:
        h += (min(1.0, max(0.0, (z - lo) / max(hi - lo, 1e-4))) - h) * 0.4
        lebar.append(round(h, 3))
    return halus, lebar


def siapkan(proyek, args):
    naskah, lembar = baca(proyek, "naskah.json"), baca(proyek, "lembar-karakter.json")
    ukuran = getattr(args, "ukuran", None) or naskah.get("ukuran", "16:9")
    if ukuran not in UKURAN:
        gagal(f"ukuran {ukuran} tidak dikenal. Pilihan: {', '.join(UKURAN)}")
    w, h = UKURAN[ukuran]
    fps = 30
    adegan = naskah.get("adegan") or gagal("naskah.json belum punya adegan.")
    mesin = hashlib.sha256((MESIN / "panggung.js").read_bytes()).hexdigest()
    for i, a in enumerate(adegan):
        if a.get("bicara") and a["bicara"] not in lembar:
            gagal(f"adegan {i+1}: karakter '{a['bicara']}' tidak ada di lembar karakter.")
        f = berkas_suara(proyek, a)
        a["_ada_suara"] = bool(f)
        x = dekode(f) if f else array.array("h", bytes(2 * int(HZ * a.get("durasi", kira_detik(a.get("dialog"))))))
        jeda = a.get("jeda", [0.2, 0.4])
        a["_frame"] = max(1, math.ceil((len(x) / HZ + sum(jeda)) * fps))
        a["_awal"], a["_x"] = int(jeda[0] * HZ), x
        v, l = analisis(x, fps, a["_awal"], a["_frame"])
        if not f and a.get("bicara"):          # belum ada suara: mulut bergerak pura-pura
            v = [round(max(0, math.sin(k * 0.75) * math.sin(k * 0.23 + 1)), 3) if 6 < k < a["_frame"] - 14 else 0 for k in range(a["_frame"])]
        a["_suara"] = {"vol": v, "lebar": l}
        # sidik adegan: kalau isinya sama, potongan lama dipakai lagi
        inti = {k: a[k] for k in a if k[0] != "_" and k not in ("dialog", "suara", "judul")}
        umum = {k: naskah.get(k) for k in ("latar", "waktu", "panggung", "pemain")}
        a["_sidik"] = hashlib.sha256(json.dumps([inti, umum, lembar, a["_suara"], a["_frame"], i, w, h, bool(getattr(args, "hemat", False)), mesin], sort_keys=True).encode()).hexdigest()[:16]
    return naskah, lembar, adegan, w, h, fps


# ---------- studio: server kecil + browser tanpa layar ----------
class Studio:
    def __init__(self, data):
        self.tugas, self.bingkai, self.data = queue.Queue(), queue.Queue(maxsize=4), json.dumps(data).encode()
        s = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def kirim(self, isi, jenis="application/json", kode=200):
                self.send_response(kode); self.send_header("Content-Type", jenis); self.send_header("Content-Length", str(len(isi))); self.end_headers(); self.wfile.write(isi)
            def do_GET(self):
                if self.path == "/data": return self.kirim(s.data)
                if self.path == "/tugas": return self.kirim(json.dumps(s.tugas.get()).encode())
                f = MESIN / self.path.strip("/").split("?")[0]
                if f.parent == MESIN and f.is_file():
                    return self.kirim(f.read_bytes(), "text/html; charset=utf-8" if f.suffix == ".html" else "text/javascript; charset=utf-8")
                self.kirim(b"", kode=404)
            def do_POST(self):
                b = self.rfile.read(int(self.headers["Content-Length"]))
                s.bingkai.put(b if self.path == "/bingkai" else RuntimeError(b.decode("utf-8", "replace")))
                self.kirim(b"{}")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); self.srv.daemon_threads = True; self.srv.handle_error = lambda *a: None   # putus sambungan saat ditutup itu wajar
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        b = alat()[1]
        self.profil = tempfile.mkdtemp(prefix="cozy-")
        env = dict(os.environ)
        if Path(b).parent == GUDANG / "chromium":
            env["LD_LIBRARY_PATH"] = f"{Path(b).parent}:{Path(b).parent / 'lib'}:" + env.get("LD_LIBRARY_PATH", "")
        self.log = open(Path(self.profil) / "browser.log", "wb")
        self.p = subprocess.Popen([b, "--headless", "--no-sandbox", "--no-proxy-server", "--disable-dev-shm-usage", "--hide-scrollbars", "--mute-audio", "--no-first-run",
            "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--disable-background-timer-throttling",
            "--remote-debugging-port=0", f"--user-data-dir={self.profil}", f"--window-size={data['lebar']},{data['tinggi']}",
            f"http://127.0.0.1:{self.srv.server_port}/panggung.html"], stdout=self.log, stderr=self.log, env=env)

    def ambil(self, batas=180):
        t = time.time()
        while time.time() - t < batas:
            try:
                x = self.bingkai.get(timeout=1)
            except queue.Empty:
                if self.p.poll() is not None:
                    gagal("browser berhenti sendiri. " + (Path(self.profil) / "browser.log").read_text(errors="replace")[-600:])
                continue
            if isinstance(x, Exception):
                gagal("mesin gambar: " + str(x)[:900])
            return x
        gagal("browser tidak menjawab selama 3 menit.")

    def tutup(self):
        self.p.kill(); self.p.wait(); self.srv.shutdown(); self.log.close(); shutil.rmtree(self.profil, ignore_errors=True)

    def __enter__(self): return self
    def __exit__(self, *a): self.tutup()


def tugas_adegan(i, a, fps, frame):
    return {"jenis": "adegan", "adegan": i, "suara": a["_suara"], "lama": a["_frame"] / fps, "frame": [{"u": f / fps} for f in frame]}


def bersih(naskah):
    n = dict(naskah); n["adegan"] = [{k: v for k, v in a.items() if k[0] != "_"} for a in naskah["adegan"]]
    return n


# ---------- perintah ----------
def cek(args):
    if args.pasang:
        pasang()
    f, b = cari_ffmpeg(), cari_browser()
    print("ffmpeg  :", f or "BELUM ADA"); print("Chromium:", b or "BELUM ADA"); print("Inti CPU:", len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count())
    if not (f and b):
        sys.exit("Alat belum lengkap. Minta izin pengguna, lalu jalankan: cozy.py cek --pasang")
    print("Siap.")


def contoh(args):
    p = Path(args.proyek); (p / "suara").mkdir(parents=True, exist_ok=True)
    for n in ("naskah.json", "lembar-karakter.json"):
        if (p / n).exists(): print(f"{n} sudah ada, tidak ditimpa.")
        else: shutil.copy(CONTOH / n, p / n); print("Dibuat:", p / n)


def lembar_cmd(args):
    p, lembar = Path(args.proyek), baca(args.proyek, "lembar-karakter.json"); keluar = p / "hasil"; keluar.mkdir(exist_ok=True)
    ff, w, h = alat()[0], 960, 720
    pose = [(0, "netral", "diam"), (1, "netral", "diam"), (2, "netral", "diam"), (4, "netral", "diam"), (0, "senang", "diam"), (0, "kaget", "diam"), (0, "sedih", "diam"), (0, "bingung", "diam")]
    with Studio({"lebar": w, "tinggi": h, "lembar": lembar, "naskah": {"latar": "studio", "waktu": "sore"}}) as s, tempfile.TemporaryDirectory() as t:
        s.tugas.put({"jenis": "lembar", "frame": [{"u": 8.0 * (u / 8), "ekspresi": e, "gerak": g} for u, e, g in pose]})
        for i in range(len(pose)):
            (Path(t) / f"{i}.jpg").write_bytes(s.ambil())
        subprocess.run([ff, "-v", "error", "-y", "-i", f"{t}/%d.jpg", "-vf", "scale=640:-1,tile=4x2", "-frames:v", "1", "-update", "1", str(keluar / "lembar-karakter.png")], check=True)
    js = lambda n: (MESIN / n).read_text(encoding="utf-8").replace("</script", "<\\/script")
    html = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Lembar karakter</title><style>html,body{margin:0;overflow:hidden;background:#8fb0a5}</style><body>'
            f"<script>{js('three.min.js')}</script><script>{js('panggung.js')}</script><script>Panggung.pratinjau({json.dumps(lembar).replace('<', chr(92) + 'u003c')})</script>")
    (keluar / "pratinjau.html").write_text(html, encoding="utf-8")
    print("Jadi:", keluar / "lembar-karakter.png"); print("Jadi:", keluar / "pratinjau.html")


def frame_cmd(args):
    naskah, lembar, adegan, w, h, fps = siapkan(args.proyek, args)
    pilih = []
    for x in args.adegan or ["1", str(len(adegan) // 2 + 1), "akhir"]:
        n = len(adegan) if x == "akhir" else int(x)
        if not 1 <= n <= len(adegan): gagal(f"adegan {n} tidak ada (naskah punya {len(adegan)} adegan).")
        if n not in pilih: pilih.append(n)
    keluar = Path(args.proyek) / "hasil"; keluar.mkdir(exist_ok=True)
    with Studio({"lebar": w, "tinggi": h, "fps": fps, "lembar": lembar, "naskah": bersih(naskah)}) as s:
        waktu = []
        for n in pilih:
            a = adegan[n - 1]; v = a["_suara"]["vol"]; tengah = range(len(v) // 5, max(len(v) * 4 // 5, len(v) // 5 + 1))
            f = min(a["_frame"] - 1, int(args.detik * fps)) if args.detik is not None else max(tengah, key=lambda i: v[i])
            s.tugas.put({**tugas_adegan(n - 1, a, fps, [f, f]), "melek": True})
            b = s.ambil(); t = time.time(); s.ambil(); waktu.append(time.time() - t)
            o = keluar / f"cek-adegan-{n:02d}.jpg"; o.write_bytes(b); print("Jadi:", o)
    tot = sum(a["_frame"] for a in adegan)
    print(f"Durasi video {tot / fps:.1f} detik. Perkiraan render penuh di mesin ini: {tot * (sum(waktu) / len(waktu) + 0.03) / 60:.0f} menit, atau sekitar {tot * (sum(waktu) / len(waktu)) / 60 / 3.5:.0f} menit dengan --hemat.")
    for i, a in enumerate(adegan):
        if a.get("bicara") and not a["_ada_suara"]: print(f"Catatan: suara adegan {i+1} ({a.get('suara', 'belum diberi nama')}) belum ada.")


def render(args):
    mulai, p = time.time(), Path(args.proyek)
    naskah, lembar, adegan, w, h, fps = siapkan(p, args)
    ff, kerja, keluar = alat()[0], p / ".kerja", p / "hasil"
    kerja.mkdir(exist_ok=True); keluar.mkdir(exist_ok=True)
    pilih = set(args.adegan or range(1, len(adegan) + 1)); langkah = 2 if args.hemat else 1
    for i, a in enumerate(adegan):
        if a.get("bicara") and not a["_ada_suara"] and i + 1 in pilih and not args.tanpa_suara:
            gagal(f"suara adegan {i+1} ({a.get('suara', 'belum diberi nama')}) belum ada. Tambahkan filenya, atau pakai --tanpa-suara untuk uji coba.")
    potongan = [(i, k, kerja / a["_sidik"] / f"{k:04d}.mp4") for i, a in enumerate(adegan) for k in range(0, a["_frame"], SEGMEN)]
    panjang = lambda i, k: min(SEGMEN, adegan[i]["_frame"] - k)
    sisa = [(i, k, f) for i, k, f in potongan if not f.exists() and i + 1 in pilih]
    total = sum(panjang(i, k) for i, k, _ in potongan if i + 1 in pilih); beres = total - sum(panjang(i, k) for i, k, _ in sisa)
    if beres and sisa: print(f"Melanjutkan: {beres} dari {total} frame sudah jadi.")
    habis = False
    if sisa:
        gw, gh = (w * 2 // 3, h * 2 // 3) if args.hemat else (w, h)
        with Studio({"lebar": gw, "tinggi": gh, "fps": fps, "lembar": lembar, "naskah": bersih(naskah)}) as s:
            t0, dikerjakan = None, 0
            for i, k, f in sisa:
                n = panjang(i, k); f.parent.mkdir(parents=True, exist_ok=True); smt = f.with_suffix(".sementara.mp4")
                s.tugas.put(tugas_adegan(i, adegan[i], fps, list(range(k, k + n, langkah))))
                enc = subprocess.Popen([ff, "-v", "error", "-y", "-f", "mjpeg", "-framerate", str(fps), "-i", "-", "-vf", f"scale={w}:{h}:flags=lanczos:in_range=full:out_range=tv:in_color_matrix=bt601:out_color_matrix=bt709,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-g", str(SEGMEN), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-video_track_timescale", "15360", str(smt)], stdin=subprocess.PIPE)
                j = 0
                while j < n:
                    b = s.ambil()
                    if t0 is None: t0 = time.time(); dikerjakan = -langkah   # waktu buka browser tidak ikut dihitung
                    for _ in range(min(langkah, n - j)): enc.stdin.write(b); j += 1
                enc.stdin.close()
                if enc.wait(): gagal("ffmpeg gagal menyimpan potongan video.")
                smt.replace(f); beres += n; dikerjakan += n
                per = (time.time() - t0) / max(1, dikerjakan)
                print(f"Adegan {i+1}/{len(adegan)} | {beres * 100 // total}% | sisa sekitar {(total - beres) * per / 60:.1f} menit")
                if beres < total and time.time() - mulai + per * SEGMEN * 1.15 > args.batas: habis = True; break
    if habis:
        print("BELUM SELESAI. Semua potongan sudah tersimpan. Jalankan perintah yang sama lagi untuk melanjutkan."); return
    kurang = sorted({i + 1 for i, _, f in potongan if not f.exists()})
    if kurang:
        print("Adegan terpilih selesai. Adegan yang belum dirender:", *kurang); return
    # gabung gambar dan suara
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); (t / "daftar.txt").write_text("".join(f"file '{f.resolve()}'\n" for _, _, f in potongan))
        with wave.open(str(t / "suara.wav"), "wb") as o:
            o.setnchannels(1); o.setsampwidth(2); o.setframerate(HZ)
            for a in adegan:
                n = a["_frame"] * HZ // fps; b = array.array("h", bytes(2 * a["_awal"])) + a["_x"]
                b = b[:n] + array.array("h", bytes(2 * max(0, n - len(b)))); o.writeframes(b.tobytes())
        nama = re.sub(r"[^a-z0-9]+", "-", naskah.get("judul", "animasi").lower()).strip("-") or "animasi"
        jadi = keluar / f"{nama}-{w}x{h}.mp4"
        subprocess.run([ff, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(t / "daftar.txt"), "-i", str(t / "suara.wav"), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(jadi)], check=True)
    print(f"SELESAI: {jadi} ({sum(a['_frame'] for a in adegan) / fps:.1f} detik, {jadi.stat().st_size / 1e6:.1f} MB)")


def potong(args):
    """Satu rekaman dua pembicara -> satu file per dialog, dipotong di jeda yang paling cocok."""
    naskah = baca(args.proyek, "naskah.json"); adegan = [a for a in naskah["adegan"] if a.get("bicara")]
    x, hz = dekode(args.rekaman, 24000), 24000; n = hz // 100
    e = [math.sqrt(sum(v * v for v in x[i:i + n:3]) / (n / 3)) for i in range(0, len(x) - n, n)]
    amb = max(60.0, sorted(e)[int(len(e) * .95)] * .035); jeda, m = [], None
    for i, v in enumerate(e + [1e9]):
        if v < amb: m = i if m is None else m
        elif m is not None:
            if m > 0 and i < len(e) and i - m >= 18: jeda.append((m, i))
            m = None
    aw = next((i for i, v in enumerate(e) if v >= amb), 0); ak = len(e) - next((i for i, v in enumerate(reversed(e)) if v >= amb), 0)
    N = len(adegan)
    if len(jeda) < N - 1: gagal(f"hanya ada {len(jeda) + 1} bagian suara, padahal naskah punya {N} dialog. Buat suara per dialog saja.")
    bobot = [max(4, len(a.get("dialog", ""))) for a in adegan]; skala = (ak - aw) / sum(bobot); INF = 1e18
    # pilih N-1 jeda: dekat dengan panjang dialog yang diharapkan, dan lebih suka jeda yang panjang
    biaya = lambda j, mulai, akhir: ((akhir - mulai) / (bobot[j] * skala) - 1) ** 2 * bobot[j] / 20
    D = [[INF] * len(jeda) for _ in range(N)]; asal = [[-1] * len(jeda) for _ in range(N)]
    for g, (a, b) in enumerate(jeda): D[0][g] = biaya(0, aw, a) - min(1.0, (b - a) / 80)
    for j in range(1, N - 1):
        for g, (a, b) in enumerate(jeda):
            for q in range(g):
                c = D[j - 1][q] + biaya(j, jeda[q][1], a) - min(1.0, (b - a) / 80)
                if c < D[j][g]: D[j][g], asal[j][g] = c, q
    batas = []
    if N > 1:
        g = min(range(len(jeda)), key=lambda q: D[N - 2][q] + biaya(N - 1, jeda[q][1], ak))
        for j in range(N - 2, -1, -1): batas.insert(0, jeda[g]); g = asal[j][g]
    tepi = [aw] + [t for a, b in batas for t in (a, b)] + [ak]; d = Path(args.proyek) / "suara"; d.mkdir(exist_ok=True)
    for j, a in enumerate(adegan):
        a.setdefault("suara", f"{naskah['adegan'].index(a) + 1:02d}-{a['bicara']}.wav"); p, q = max(0, tepi[2 * j] - 5) * n, min(len(e), tepi[2 * j + 1] + 8) * n
        with wave.open(str(d / a["suara"]), "wb") as o: o.setnchannels(1); o.setsampwidth(2); o.setframerate(hz); o.writeframes(x[p:q].tobytes())
        print(f"{a['suara']}  {p / hz:6.2f} sampai {q / hz:6.2f} detik  {a.get('dialog', '')[:50]}")
    (Path(args.proyek) / "naskah.json").write_text(json.dumps(naskah, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Dengarkan tiap file sebentar sebelum render, terutama kalau ada dialog yang jedanya panjang.")


def suara_contoh(args):
    """Celoteh sintetis per suku kata, hanya untuk menguji gerak mulut."""
    naskah = baca(args.proyek, "naskah.json"); d = Path(args.proyek) / "suara"; d.mkdir(exist_ok=True); siapa = []
    formant = {"a": (800, 1300), "i": (320, 2300), "u": (350, 800), "e": (500, 1900), "o": (480, 950)}
    for i, a in enumerate(naskah["adegan"]):
        if not a.get("bicara"): continue
        if a["bicara"] not in siapa: siapa.append(a["bicara"])
        a.setdefault("suara", f"{i+1:02d}-{a['bicara']}.wav"); f = d / a["suara"]
        if f.exists() and not args.timpa: print(f.name, "sudah ada, dilewati."); continue
        hz, x, fase = 24000, array.array("h"), 0.0; f0 = [290, 125, 200][siapa.index(a["bicara"]) % 3]; r = random.Random(i)
        kata = re.findall(r"\w+|[,.!?]", a.get("dialog", "halo").lower())
        for kt in kata:
            if not kt[0].isalnum(): x.extend([0] * int(hz * .16)); continue
            for sk in re.findall(r"[aiueo]", kt) or ["a"]:
                m, (f1, f2), nada = int(hz * r.uniform(.12, .17)), formant[sk], f0 * r.uniform(.92, 1.14)
                for t in range(m):
                    q = t / m; fase += nada * (1.04 - .08 * q) / hz; am = math.sin(math.pi * q) ** .6; s = 0.0
                    for hh in range(1, 13):
                        fr = hh * nada; s += math.sin(2 * math.pi * hh * fase) * (math.exp(-((fr - f1) / 220) ** 2) + .6 * math.exp(-((fr - f2) / 300) ** 2) + .05)
                    x.append(int(max(-1, min(1, s * .28 * am)) * 26000))
            x.extend([0] * int(hz * .035))
        with wave.open(str(f), "wb") as o: o.setnchannels(1); o.setsampwidth(2); o.setframerate(hz); o.writeframes(x.tobytes())
        print("Dibuat:", f.name, f"{len(x) / hz:.1f} detik")
    (Path(args.proyek) / "naskah.json").write_text(json.dumps(naskah, ensure_ascii=False, indent=2), encoding="utf-8")


def utama():
    A = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); S = A.add_subparsers(dest="p", required=True)
    q = S.add_parser("cek"); q.add_argument("--pasang", action="store_true"); q.set_defaults(f=cek)
    for n, f in (("contoh", contoh), ("lembar", lembar_cmd)): q = S.add_parser(n); q.add_argument("proyek"); q.set_defaults(f=f)
    q = S.add_parser("potong"); q.add_argument("proyek"); q.add_argument("rekaman"); q.set_defaults(f=potong)
    q = S.add_parser("suara-contoh"); q.add_argument("proyek"); q.add_argument("--timpa", action="store_true"); q.set_defaults(f=suara_contoh)
    q = S.add_parser("frame"); q.add_argument("proyek"); q.add_argument("adegan", nargs="*"); q.add_argument("--detik", type=float); q.add_argument("--ukuran"); q.set_defaults(f=frame_cmd)
    q = S.add_parser("render"); q.add_argument("proyek"); q.add_argument("--adegan", type=int, nargs="*"); q.add_argument("--ukuran"); q.add_argument("--hemat", action="store_true", help="gambar 15 per detik dari 720p yang dibesarkan ke 1080p, jauh lebih cepat")
    q.add_argument("--batas", type=float, default=150, help="detik kerja per sekali jalan"); q.add_argument("--tanpa-suara", action="store_true"); q.set_defaults(f=render)
    a = A.parse_args(); a.f(a)


if __name__ == "__main__":
    utama()
