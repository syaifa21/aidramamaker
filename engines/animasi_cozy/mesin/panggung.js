/* animasi-cozy: panggung 3D. Semua gerakan dihitung dari waktu t, jadi frame mana pun
   bisa digambar ulang kapan saja dan hasilnya selalu sama. */
const Panggung = (() => {
  const T = THREE, { sin, cos, PI, min, max, abs, sqrt, pow, floor } = Math;
  const jepit = (x, a = 0, b = 1) => min(b, max(a, x));
  const halus = (x) => { x = jepit(x); return x * x * (3 - 2 * x); };
  const campur = (a, b, k) => a + (b - a) * k;
  const rad = (d) => d * PI / 180;
  const acak = (n) => { const s = sin(n * 127.1 + 311.7) * 43758.5453; return s - floor(s); };
  const desau = (t, b = 0) => { const i = floor(t), f = t - i; return campur(acak(i + b * 57), acak(i + 1 + b * 57), f * f * (3 - 2 * f)) * 2 - 1; };
  // naik lalu turun: 0 di awal, 1 di tengah, 0 di akhir
  const puncak = (u, naik = .2, turun = .3) => halus(u / naik) * halus((1 - u) / turun);

  /* ---------- tekstur yang digambar sendiri ---------- */
  function kanvas(w, h, gambar, ulang) {
    const c = document.createElement('canvas'); c.width = w; c.height = h;
    gambar(c.getContext('2d'), w, h);
    const t = new T.CanvasTexture(c); t.colorSpace = T.SRGBColorSpace; t.anisotropy = 4;
    if (ulang) { t.wrapS = t.wrapT = T.RepeatWrapping; t.repeat.set(...ulang); }
    return t;
  }
  const batik = (dasar, motif) => kanvas(256, 256, (g, w) => {   // kawung sederhana
    g.fillStyle = dasar; g.fillRect(0, 0, w, w);
    const s = w / 2;
    for (let a = 0; a < 3; a++) for (let b = 0; b < 3; b++) for (const geser of [0, s / 2]) {
      const x = a * s + geser, y = b * s + geser;
      for (let k = 0; k < 4; k++) {
        g.save(); g.translate(x, y); g.rotate(PI / 4 + k * PI / 2);
        g.fillStyle = motif; g.beginPath(); g.ellipse(s * .185, 0, s * .135, s * .075, 0, 0, 7); g.fill();
        g.fillStyle = dasar; g.beginPath(); g.ellipse(s * .185, 0, s * .075, s * .026, 0, 0, 7); g.fill(); g.restore();
      }
      g.fillStyle = motif; g.beginPath(); g.arc(x, y, s * .028, 0, 7); g.fill();
    }
  }, [5, 2.6]);

  /* ---------- bahan ---------- */
  const warnaDari = (k, w) => (w && k.warna && k.warna[w]) || w || '#cccccc';
  const clay = (w, o = {}) => new T.MeshStandardMaterial({ color: w, roughness: .68, ...o });
  // kaca ringan: tepi terang, dua pantulan jendela, tengah hampir bening
  const kaca = (w) => new T.ShaderMaterial({ transparent: true, depthWrite: false, uniforms: { w: { value: new T.Color(w) } },
    vertexShader: 'varying vec3 n,v;void main(){vec4 p=modelViewMatrix*vec4(position,1.);n=normalize(normalMatrix*normal);v=normalize(-p.xyz);gl_Position=projectionMatrix*p;}',
    fragmentShader: `uniform vec3 w;varying vec3 n,v;
      float kotak(vec3 r,vec3 d,vec2 u){vec3 x=normalize(cross(vec3(0.,1.,0.),d)),y=cross(d,x);vec2 q=abs(vec2(dot(r,x),dot(r,y)));return step(0.,dot(r,d))*smoothstep(u.x,u.x-.05,q.x)*smoothstep(u.y,u.y-.05,q.y)*step(.012,abs(dot(r,x)-.02));}
      void main(){vec3 a=normalize(n),e=normalize(v),r=reflect(-e,a);float f=pow(1.-abs(dot(a,e)),2.6);
      float k=kotak(r,normalize(vec3(-.75,.55,.5)),vec2(.2,.27))*.75+kotak(r,normalize(vec3(.85,.1,.45)),vec2(.07,.4))*.35;
      gl_FragColor=vec4(mix(w,vec3(1.),k),clamp(.07+.62*f+k,0.,.95));
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
      }` });
  function bahan(k, b) {
    const w = warnaDari(k, b.warna);
    if (b.bahan === 'kaca') return kaca(w);
    if (b.bahan === 'cairan') { const m = new T.MeshStandardMaterial({ color: w, emissive: w, emissiveIntensity: .25, roughness: .3, ...k._pantul }); k._cairan.push(m); return m; }
    if (b.bahan === 'nyala') return new T.MeshBasicMaterial({ color: w });
    if (b.bahan === 'logam') return new T.MeshStandardMaterial({ color: w, metalness: .85, roughness: .32 });
    if (b.bahan === 'kain') return new T.MeshStandardMaterial({ color: w, roughness: .95, side: T.DoubleSide });
    if (b.bahan === 'batik') return new T.MeshStandardMaterial({ map: batik(w, warnaDari(k, b.motif)), roughness: .85 });
    return clay(w);
  }
  const putar = (profil, n = 40) => {   // profil dihaluskan supaya tidak patah-patah
    const p = profil.map(([x, y]) => new T.Vector2(x, y));
    return new T.LatheGeometry(p.length > 6 ? new T.SplineCurve(p).getPoints(p.length * 3).map(v => (v.x = max(0, v.x), v)) : p, n);
  };
  function kotakBulat(x, y, z, r = .03) {
    r = min(r, x / 2.01, y / 2.01, z / 2.01);
    const s = new T.Shape(), a = x / 2 - r, b = y / 2 - r;
    s.absarc(a, b, r, 0, PI / 2); s.absarc(-a, b, r, PI / 2, PI); s.absarc(-a, -b, r, PI, PI * 1.5); s.absarc(a, -b, r, PI * 1.5, PI * 2);
    const g = new T.ExtrudeGeometry(s, { depth: z - 2 * r, bevelEnabled: true, bevelThickness: r, bevelSize: 0.0001 + r * .4, bevelSegments: 2, curveSegments: 4 });
    g.translate(0, 0, -(z - 2 * r) / 2); return g;
  }
  function bentuk(b) {
    const u = b.ukuran || [.1, .1, .1];
    switch (b.bentuk) {
      case 'bola': { const g = new T.SphereGeometry(1, 30, 20); g.scale(u[0], u[1] ?? u[0], u[2] ?? u[0]); return g; }
      case 'kapsul': return new T.CapsuleGeometry(u[0], u[1], 8, 20);
      case 'silinder': return new T.CylinderGeometry(u[0], u[1], u[2], 32);
      case 'kerucut': return new T.ConeGeometry(u[0], u[1], 32);
      case 'cincin': return new T.TorusGeometry(u[0], u[1], 14, 40);
      case 'kotak': return kotakBulat(u[0], u[1], u[2], b.bulat ?? .03);
      case 'putar': return putar(b.profil);
    }
    throw new Error('Bentuk tidak dikenal: ' + b.bentuk);
  }
  // permukaan sedikit tidak rata supaya terasa seperti clay buatan tangan
  function remas(g, kuat = .006, rapat = 9) {
    const p = g.attributes.position, n = g.attributes.normal;
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i) * rapat, y = p.getY(i) * rapat, z = p.getZ(i) * rapat;
      const b = kuat * (sin(x + 1.7 * sin(y * .8)) * cos(z * 1.1 + y) + .6 * sin(y * 1.9 + z * 1.3));
      p.setXYZ(i, p.getX(i) + n.getX(i) * b, p.getY(i) + n.getY(i) * b, p.getZ(i) + n.getZ(i) * b);
    }
    return g;
  }
  const jala = (g, m, bayang = true) => { const x = new T.Mesh(g, m); x.castShadow = bayang; x.receiveShadow = true; return x; };

  /* ---------- ekspresi ---------- */
  const EKSPRESI = {
    netral: { alis: 0, miring: 0, atas: .06, bawah: 0, kurva: .35, buka: 0, mata: 1, pupil: 1, nyala: .35, pipi: .35 },
    senang: { alis: .35, miring: .1, atas: 0, bawah: .42, kurva: 1, buka: .16, mata: 1.03, pupil: 1.1, nyala: 1, pipi: 1 },
    kaget: { alis: 1, miring: .15, atas: 0, bawah: 0, kurva: -.15, buka: .5, mata: 1.18, pupil: .68, nyala: .5, pipi: .2 },
    sedih: { alis: .1, miring: .95, atas: .32, bawah: .05, kurva: -.95, buka: 0, mata: .98, pupil: 1.12, nyala: .04, pipi: .2 },
    marah: { alis: -.45, miring: -.9, atas: .25, bawah: .1, kurva: -.6, buka: .05, mata: 1, pupil: .85, nyala: .7, pipi: .8 },
    bingung: { alis: .3, miring: .1, atas: .1, bawah: 0, kurva: -.2, buka: 0, mata: 1, pupil: .95, nyala: .25, pipi: .25, beda: .75 },
  };

  /* ---------- gerakan: u = detik sejak gerakan mulai, isi pose P ---------- */
  // P.kn / P.kr = lengan kanan/kiri: [maju, keluar, tekuk]
  const GERAK = {
    diam: { lama: 2, f() {} },
    angguk: { lama: 1.1, f(P, u) { P.angguk += .26 * abs(sin(u / 1.1 * PI * 2)) * puncak(u / 1.1); } },
    geleng: { lama: 1.5, f(P, u) { const k = puncak(u / 1.5); P.toleh += .36 * sin(u / 1.5 * PI * 4) * k; P.miring += .05 * sin(u / 1.5 * PI * 4 + 1) * k; } },
    lompat: { lama: 1.35, f(P, u) {
      for (const a of [0, .62]) { const v = (u - a) / .62; if (v < 0 || v > 1) continue;
        if (v < .24) P.gepeng += -.2 * sin(v / .24 * PI / 2) * (1);
        else if (v < .8) { const w = (v - .24) / .56; P.naik += .24 * 4 * w * (1 - w); P.gepeng += campur(.16, 0, w); P.kn[1] += 1.5 * sin(w * PI); P.kr[1] += 1.5 * sin(w * PI); }
        else P.gepeng += -.2 * sin((v - .8) / .2 * PI); } } },
    goyang: { lama: 1.7, f(P, u) { const k = puncak(u / 1.7), s = sin(u * 9.5) * k; P.miring += .15 * s; P.kn[1] += .7 * k + .25 * s; P.kr[1] += .7 * k - .25 * s; P.kocok += .35 * sin(u * 9.5 - 1.1) * k; } },
    lambai: { lama: 1.8, jauh: true, f(P, u) { const k = puncak(u / 1.8, .18, .22); P.kn[1] += 1.9 * k; P.kn[2] += (.55 + .45 * sin(u * 13)) * k; P.miring += -.05 * k; } },
    tunjuk: { lama: 1.9, f(P, u) { const k = puncak(u / 1.9, .15, .2); P.kn[0] += 1.35 * k; P.kn[1] += .3 * k; P.condong += .08 * k; } },
    aduk: { lama: 2.2, f(P, u) { const k = puncak(u / 2.2, .12, .12); P.kn[0] += (.62 + .12 * sin(u * 8)) * k; P.kn[2] += (1.15 + .16 * cos(u * 8)) * k; P.kn[1] += .12 * sin(u * 8) * k; P.angguk += .12 * k; } },
    garuk: { lama: 1.9, jauh: true, f(P, u) { const k = puncak(u / 1.9, .18, .2); P.kn[1] += 2.25 * k; P.kn[2] += (1.35 + .15 * sin(u * 22)) * k; P.miring += .07 * k; P.rebah += .1 * k; } },
    'angkat-bahu': { lama: 1.5, f(P, u) { const k = puncak(u / 1.5, .2, .25); for (const a of [P.kn, P.kr]) { a[0] += .55 * k; a[1] += .75 * k; a[2] += .9 * k; } P.rebah += .14 * k; } },
    condong: { lama: 2.4, f(P, u) { const k = puncak(u / 2.4, .2, .25); P.condong += .2 * k; P.rebah += .1 * k; } },
    mundur: { lama: 2, f(P, u) { const k = halus(u / .16) * halus((2 - u) / .7); P.condong += -.17 * k; P.naik += .07 * sin(jepit(u / .3) * PI); P.kn[0] += .8 * k; P.kr[0] += .8 * k; P.kn[1] += .45 * k; P.kr[1] += .45 * k; P.kn[2] += .7 * k; P.kr[2] += .7 * k; } },
  };

  /* ---------- merakit karakter dari lembar karakter ---------- */
  const bulatHalus = () => kanvas(64, 64, (g) => { const q = g.createRadialGradient(32, 32, 6, 32, 32, 32); q.addColorStop(0, 'rgba(255,255,255,1)'); q.addColorStop(1, 'rgba(255,255,255,0)'); g.fillStyle = q; g.fillRect(0, 0, 64, 64); });
  function buatKarakter(id, lembar, pantul) {
    const k = { ...lembar, id, _cairan: [], _pantul: { envMap: pantul, envMapIntensity: .6 } };
    const akar = new T.Group(), tubuh = new T.Group(), badan = new T.Group(), kepala = new T.Group();
    akar.add(tubuh); tubuh.add(badan, kepala);
    const poros = k.kepala?.poros;
    if (poros) kepala.position.set(...poros);
    const wadah = (di) => (di === 'kepala' && poros) ? kepala : badan;
    const titik = (g, p) => g === kepala ? new T.Vector3(p[0] - poros[0], p[1] - poros[1], p[2] - poros[2]) : new T.Vector3(...p);
    const kocok = [], gelembung = [];
    for (const b of k.badan || []) {
      const g = wadah(b.di);
      if (b.bentuk === 'gelembung') {
        for (let i = 0; i < (b.jumlah || 6); i++) {
          const m = new T.Mesh(new T.SphereGeometry(.014 + .016 * acak(i + 3), 12, 8), new T.MeshBasicMaterial({ color: warnaDari(k, b.warna), transparent: true, opacity: .75 }));
          m.userData = { a: acak(i) * PI * 2, r: acak(i + 20), f: acak(i + 40), b }; badan.add(m); gelembung.push(m);
        }
        continue;
      }
      const m = jala(!b.bahan || b.bahan === 'clay' ? remas(bentuk(b), .005) : bentuk(b), bahan(k, b), b.bahan !== 'kaca');
      if (b.bahan === 'kaca') m.renderOrder = 5;
      m.position.copy(titik(g, b.posisi || [0, 0, 0]));
      if (b.putar) m.rotation.set(...b.putar.map(rad));
      g.add(m); if (b.goyang) kocok.push(m);
    }

    /* wajah: semua ditempel ke permukaan elips supaya tidak melayang */
    const w = k.wajah, induk = poros ? kepala : tubuh, pusat = titik(induk, w.pusat), [rx, ry, rz] = w.radius;
    const kulit = (x, y, l = 0) => new T.Vector3(pusat.x + x, pusat.y + y, pusat.z + rz * sqrt(max(.02, 1 - (x / rx) ** 2 - (y / ry) ** 2)) + l);
    const arah = (x, y) => new T.Vector3(x / rx ** 2, y / ry ** 2, sqrt(max(.02, 1 - (x / rx) ** 2 - (y / ry) ** 2)) / rz).normalize();
    const hadap = (o, x, y) => o.quaternion.setFromUnitVectors(new T.Vector3(0, 0, 1), arah(x, y));
    const mata = [-1, 1].map(s => {
      const c = w.mata, r = c.besar, g = new T.Group(), x = s * c.jarak, y = c.tinggi;
      g.position.copy(kulit(x, y, -r * .42)); hadap(g, x * .55, y * .4); induk.add(g);
      const bola = jala(new T.SphereGeometry(r, 36, 24), new T.MeshStandardMaterial({ color: '#fffaf0', roughness: .25 }), false);
      const pupil = new T.Group();
      const tutupPupil = {}, bentukPupil = (q) => tutupPupil[q] ||= new T.SphereGeometry(r * 1.012, 32, 14, 0, PI * 2, 0, c.pupil * .95 * q);
      const hitam = new T.Mesh(bentukPupil(1), new T.MeshStandardMaterial({ color: '#1c1210', roughness: .12, ...k._pantul }));
      hitam.rotation.x = PI / 2; pupil.add(hitam);
      const kilau = (dx, dy, q) => { const m = new T.Mesh(new T.SphereGeometry(r * q, 14, 10), new T.MeshBasicMaterial({ color: '#ffffff' })); m.position.set(dx * r, dy * r, sqrt(1 - dx * dx - dy * dy) * r * 1.0); m.scale.z = .35; return m; };
      const kil = new T.Group(); kil.add(kilau(-.24, .34, .15), kilau(.24, -.16, .075));
      const mk = clay(warnaDari(k, c.kelopak), { side: T.DoubleSide });
      const cap = () => new T.Mesh(new T.SphereGeometry(r * 1.07, 32, 14, 0, PI * 2, 0, PI / 2), mk);
      const atas = cap(), bawah = cap(), bulu = new T.Mesh(new T.TorusGeometry(r * 1.075, r * .04, 8, 36), new T.MeshBasicMaterial({ color: '#3a1d12' })); bulu.rotation.x = PI / 2; atas.add(bulu); g.add(bola, pupil, kil, atas, bawah);
      return { g, pupil, atas, bawah, s, kil, hitam, bentukPupil };
    });
    const alis = [-1, 1].map(s => {
      const c = w.alis; if (!c) return null;
      const m = jala(new T.CapsuleGeometry(c.tebal, c.panjang, 6, 14), clay(warnaDari(k, c.warna)), false), g = new T.Group();
      m.rotation.z = PI / 2; g.add(m); induk.add(g); return { g, s, c };
    });
    const pipi = [-1, 1].map(s => {
      const c = w.pipi; if (!c) return null;
      const m = new T.Mesh(new T.CircleGeometry(c.besar * 1.3, 28), new T.MeshBasicMaterial({ color: c.warna, transparent: true, opacity: .3, depthWrite: false, map: bulatHalus() }));
      m.position.copy(kulit(s * c.jarak, c.tinggi, .008)); hadap(m, s * c.jarak, c.tinggi); m.renderOrder = 6; induk.add(m); return m;
    });
    // mulut: tiga lembar tipis (bibir, rongga, lidah) yang titiknya dihitung ulang tiap frame
    const N = 36, lembarMulut = (warna, urut) => {
      const g = new T.BufferGeometry(), idx = [];
      g.setAttribute('position', new T.BufferAttribute(new Float32Array((N * 2 + 1) * 3), 3));
      for (let i = 0; i < N; i++) { const j = (i + 1) % N; idx.push(0, 1 + i, 1 + j, 1 + i, 1 + N + i, 1 + j, 1 + j, 1 + N + i, 1 + N + j); }
      g.setIndex(idx);
      const m = new T.Mesh(g, new T.MeshBasicMaterial({ color: warna, side: T.DoubleSide })); m.frustumCulled = false; m.renderOrder = urut; induk.add(m); return m;
    };
    const mulut = { bibir: lembarMulut('#5a2416', 6), rongga: lembarMulut('#3a0f10', 7), lidah: lembarMulut('#d9605a', 8), gigi: lembarMulut('#fff6e6', 8) };
    const isiMulut = (m, lapis, fn) => {
      const p = m.geometry.attributes.position; let v = fn(0, 0); p.setXYZ(0, ...kulit(v[0], v[1], lapis).toArray());
      for (let c = 1; c <= 2; c++) for (let i = 0; i < N; i++) { const a = i / N * PI * 2; v = fn(cos(a) * c / 2, sin(a) * c / 2); p.setXYZ(1 + (c - 1) * N + i, ...kulit(v[0], v[1], lapis).toArray()); }
      p.needsUpdate = true;
    };

    /* lengan dan kaki */
    const L = k.lengan, lengan = L && [-1, 1].map(s => {
      const b = new T.Group(), siku = new T.Group(), mw = L.warna === 'kemeja' && k.badan.some(x => x.bahan === 'batik') ? bahan(k, { bahan: 'batik', warna: L.warna, motif: 'motif' }) : clay(warnaDari(k, L.warna));
      if (mw.map) { mw.map.repeat.set(1.6, 1.4); }
      b.position.set(s * L.bahu[0], L.bahu[1], L.bahu[2]); tubuh.add(b);
      const a = jala(new T.CapsuleGeometry(L.tebal, L.panjang, 8, 18), mw); a.position.y = -L.panjang / 2; b.add(a);
      siku.position.y = -L.panjang; b.add(siku);
      const c = jala(new T.CapsuleGeometry(L.tebal * .92, L.panjang * .8, 8, 18), mw); c.position.y = -L.panjang * .4; siku.add(c);
      const t = jala(new T.SphereGeometry(L.besar_tangan, 24, 18), clay(warnaDari(k, L.tangan))); t.position.y = -L.panjang * .8 - L.besar_tangan * .75; siku.add(t);
      return { b, siku, t, s };
    });
    const F = k.kaki, kaki = F && [-1, 1].map(s => {
      const g = new T.Group(); akar.add(g); g.position.set(s * F.jarak, 0, 0);
      const a = jala(new T.CapsuleGeometry(F.tebal, F.panjang, 6, 16), clay(warnaDari(k, F.warna))); a.position.y = F.panjang / 2 + F.tebal * .8; g.add(a);
      const q = new T.SphereGeometry(1, 24, 16); q.scale(F.tebal * 1.25, F.tebal * .75, F.tebal * 1.7);
      const h = jala(q, clay(warnaDari(k, F.sepatu))); h.position.set(0, F.tebal * .6, F.tebal * .55); g.add(h); return g;
    });

    /* cahaya cairan */
    let pijar, lampu;
    if (k._cairan.length) {
      const c = warnaDari(k, 'cairan');
      pijar = new T.Sprite(new T.SpriteMaterial({ map: kanvas(128, 128, (g) => { const q = g.createRadialGradient(64, 64, 0, 64, 64, 64); q.addColorStop(0, 'rgba(255,255,255,.9)'); q.addColorStop(.35, 'rgba(255,255,255,.35)'); q.addColorStop(1, 'rgba(255,255,255,0)'); g.fillStyle = q; g.fillRect(0, 0, 128, 128); }), color: c, blending: T.AdditiveBlending, transparent: true, depthWrite: false, fog: false }));
      pijar.position.set(0, w.pusat[1], -.35); pijar.renderOrder = -1; tubuh.add(pijar);
      lampu = new T.PointLight(c, 0, 5, 1.8); lampu.position.set(0, w.pusat[1] - .1, 1.15); tubuh.add(lampu);
    }

    /* pose pada detik t */
    function pose(t, d) {
      // d: { x, naik, hadap, arahLihat, ekspresi, gerak, bicara, vol, lebar, benih, skala, nyala }
      const e = EKSPRESI[d.ekspresi] || EKSPRESI.netral, sk = (k.skala || 1) * (d.skala || 1), v = d.vol, z = d.benih;
      const P = { naik: 0, gepeng: 0, condong: 0, miring: 0, angguk: 0, toleh: 0, rebah: 0, kocok: 0, kn: [0, 0, 0], kr: [0, 0, 0] };
      const masuk = halus(t / .22);
      const g = GERAK[d.gerak]; if (g) { const m = d.mulai ?? .15, jeda = d.bicara ? 1.0 : 1.6, u = t - m; if (u >= 0) { const s = u % (g.lama + jeda); if (s < g.lama && (d.ulang !== false || u < g.lama)) { g.f(P, s); if (g.jauh && d.sisi < 0) [P.kn, P.kr] = [P.kr, P.kn]; } } }   // jauh: pakai lengan yang menjauhi lawan bicara
      if (d.ekspresi === 'sedih') { P.angguk += .16; P.condong += .05; }
      if (d.ekspresi === 'bingung') P.rebah += .13;
      // napas, ayunan kecil, dan tekanan suara
      const napas = sin(t * 2.3 + z * 2);
      P.gepeng += .012 * napas; P.miring += .016 * desau(t * .7, z); P.toleh += .05 * desau(t * .55, z + 3);
      P.angguk += .03 * desau(t * .8, z + 5); P.kocok += .05 * sin(t * 2.7 + z);
      if (d.bicara) {
        P.angguk += -.1 * v + .05 * desau(t * 2.4, z + 8); P.rebah += .06 * desau(t * 1.6, z + 9); P.gepeng += .035 * v; P.condong += .04;
        const a = halus(.5 + 1.1 * desau(t * 1.25, z + 11)), b = halus(.5 + 1.1 * desau(t * 1.1, z + 15));
        if (P.kn[0] + P.kn[1] + P.kn[2] < .15) { P.kn[0] += .55 * a; P.kn[1] += .22 * a; P.kn[2] += .85 * a; }
        if (P.kr[0] + P.kr[1] + P.kr[2] < .15) { P.kr[0] += .5 * b; P.kr[1] += .2 * b; P.kr[2] += .8 * b; }
      }
      const h = sk, gy = 1 + P.gepeng, gx = 1 / sqrt(gy);
      akar.position.set(d.x, (d.pijakan || 0) + P.naik * h, d.z || 0); akar.rotation.y = d.hadap; akar.scale.setScalar(h);
      tubuh.scale.set(gx, gy, gx); tubuh.rotation.set(P.condong, 0, P.miring);
      if (poros) kepala.rotation.set(P.angguk, P.toleh + (d.lirik || 0) * .35, P.rebah, 'YXZ');
      else { tubuh.rotation.x += P.angguk * .55; tubuh.rotation.y = P.toleh * .8 + (d.lirik || 0) * .2; tubuh.rotation.z += P.rebah * .7; }
      for (const m of kocok) m.rotation.z = P.kocok * .22;
      for (const m of gelembung) { const u = m.userData, b = u.b, f = (t * (.16 + .16 * u.r) + u.f) % 1, r = .35 + .6 * u.r; m.position.set((b.posisi?.[0] || 0) + cos(u.a + f * 2) * b.ukuran[0] * r, b.posisi[1] + f * b.ukuran[1], (b.posisi?.[2] || 0) + abs(sin(u.a)) * b.ukuran[2] * r + .16); m.material.opacity = .7 * sin(f * PI); }
      if (lengan) for (const q of lengan) { const a = q.s > 0 ? P.kr : P.kn;   // lengan kanan karakter ada di kiri layar
        q.b.rotation.set(-a[0], 0, q.s * (.32 + a[1] + .02 * napas), 'ZXY'); q.siku.rotation.set(-.22 - a[2], 0, 0); }
      if (kaki) for (const [i, q] of kaki.entries()) { const j = P.naik > .02 ? 1 : 0; q.rotation.x = j * (i ? .35 : -.25) * min(1, P.naik * 5); q.position.y = 0; }

      // kedip
      let kedip = 0; if (!d.melek && t > .4) { const siklus = 3.1 + acak(z + 2) * 1.1; for (const o of [0, siklus * .43]) { const q = ((t + z * 1.7 + o) % siklus) / .17; if (q < 1) kedip = max(kedip, sin(q * PI)); } }
      const lx = (d.lirik || 0) * .5 + .1 * desau(t * .6, z + 21), ly = (d.lirikY || 0) + .06 * desau(t * .5, z + 24);
      for (const m of mata) {
        m.g.scale.set(e.mata, e.mata, e.mata * .82); m.pupil.rotation.set(-ly, lx, 0); m.hitam.geometry = m.bentukPupil(e.pupil);
        m.kil.scale.set(min(1, e.pupil * 1.05), min(1, e.pupil * 1.05), 1); m.kil.position.set(lx * w.mata.besar * .55, ly * w.mata.besar * .5, 0);
        const buka = campur(-1.25, .35, max(e.atas + (e.beda && m.s > 0 ? .22 : 0), 0)), tutup = 1.45;
        m.atas.rotation.set(campur(buka, tutup, kedip), 0, 0);
        m.bawah.rotation.set(PI + campur(1.25, -.1, e.bawah), 0, 0);
      }
      for (const a of alis) if (a) {
        const c = a.c, x = a.s * w.mata.jarak * 1.02, beda = e.beda ? (a.s > 0 ? e.beda : -.3 * e.beda) : 0, y = c.tinggi + (e.alis + beda + .22 * v * (d.bicara ? 1 : 0)) * c.panjang * .55;
        a.g.position.copy(kulit(x, y, c.tebal * .7)); hadap(a.g, x, y); a.g.rotateZ(-a.s * e.miring * .5 + a.s * -.1);
      }
      for (const p of pipi) if (p) p.material.opacity = .2 + .5 * e.pipi;

      // mulut mengikuti volume (buka) dan warna suara (lebar)
      const M = w.mulut, bicara = d.bicara ? 1 : 0, o = jepit(max(v * bicara, e.buka * (1 - .45 * bicara) * (d.bicara ? .5 : 1))), lw = M.lebar * (1 + bicara * (d.lebar - .5) * .42 - o * .12 * (e.kurva < 0 ? 2 : 1)), tg = .008 + M.buka * o, kv = e.kurva * campur(1, .72, o) * M.lebar * .5;
      const T0 = M.tinggi, bentukMulut = (tepi) => (a, b) => { const X = a * (lw + tepi), q = a * a; return [X, T0 + b * (tg + tepi) * (e.kurva > .5 && b > 0 ? .55 : 1) + kv * (q - .45)]; };
      isiMulut(mulut.bibir, .006, bentukMulut(.013)); isiMulut(mulut.rongga, .010, bentukMulut(0));
      mulut.lidah.visible = o > .22; mulut.gigi.visible = o > .3 && e.kurva > -.5;
      const dalam = bentukMulut(-.004);
      if (mulut.lidah.visible) isiMulut(mulut.lidah, .013, (a, b) => { const p = dalam(a * .62, 0); return [p[0], T0 - tg * .56 + b * tg * .36 + kv * (a * a * .3 - .45)]; });
      if (mulut.gigi.visible) isiMulut(mulut.gigi, .014, (a, b) => { const p = dalam(a * .7, .74 + b * .17); return p; });

      // nyala cairan
      if (pijar) { const n = (e.nyala + (d.bicara ? .22 * v : 0)) * (k.nyala ?? 1) * (d.nyala ?? 1) * (.94 + .06 * sin(t * 5)); for (const m of k._cairan) m.emissiveIntensity = .02 + .3 * n; pijar.material.opacity = jepit(.02 + .6 * n); pijar.scale.setScalar(2.1 + .5 * n); lampu.intensity = .85 * n * h; }
      akar.updateMatrixWorld(true);
      return { P, masuk };
    }
    const tinggi = () => (k.tinggi || 1.5) * (k.skala || 1);
    return { id, k, akar, pose, lengan, tinggi, wajahY: w.pusat[1], wajahR: max(rx, ry) };
  }

  /* ---------- latar ---------- */
  const WAKTU = {
    pagi: { atas: '#6fb7d8', tengah: '#cfe6da', bawah: '#ffe9bd', kabut: '#dfe9d8', matahari: '#ffe7bd', kuat: 3.0, langit: '#cfe8ff', tanah: '#b59a72', isi: 1.15, jendela: .15, lampu: .2, dari: [-4, 6, 5] },
    sore: { atas: '#5b86b8', tengah: '#f3b487', bawah: '#ffd596', kabut: '#e6a77c', matahari: '#ffd0a0', kuat: 3.2, langit: '#c9d4f2', tanah: '#96705a', isi: .95, jendela: 1, lampu: 1, dari: [-4.6, 4.6, 5] },
    malam: { atas: '#141a33', tengah: '#2b3560', bawah: '#5a5078', kabut: '#2a2f52', matahari: '#ffe0c0', kuat: 2.1, langit: '#8b97cf', tanah: '#5a4650', isi: 1, jendela: 1.5, lampu: 2.2, dari: [-3, 6, 5] },
  };
  const catMat = {}, mat = (w, o) => o ? new T.MeshLambertMaterial({ color: w, ...o }) : catMat[w] ||= new T.MeshLambertMaterial({ color: w });
  // latar tidak bergerak: gabungkan bentuk yang bahannya sama, dan hitung cahayanya sekali saja
  function padatkan(g, cahaya) {
    g.updateMatrixWorld(true); const balik = g.matrixWorld.clone().invert(), kel = new Map(), hasil = new T.Group();
    g.traverse(o => { if (o.isMesh) { const k = o.material.uuid + o.castShadow; if (!kel.has(k)) kel.set(k, []); kel.get(k).push(o); } });
    for (const isi of kel.values()) {
      const P = [], N = [], U = [], I = []; let n = 0;
      for (const o of isi) {
        const q = o.geometry.clone().applyMatrix4(balik.clone().multiply(o.matrixWorld)), a = q.attributes, c = a.position.count;
        for (let i = 0; i < c * 3; i++) { P.push(a.position.array[i]); N.push(a.normal.array[i]); }
        for (let i = 0; i < c * 2; i++) U.push(a.uv ? a.uv.array[i] : 0);
        if (q.index) for (const i of q.index.array) I.push(i + n); else for (let i = 0; i < c; i++) I.push(i + n); n += c;
      }
      const G = new T.BufferGeometry(); let bahanIsi = isi[0].material;
      if (bahanIsi.isMeshLambertMaterial) {
        const C = [], v = new T.Vector3(), q = new T.Color(), nm = new T.Matrix3().getNormalMatrix(g.matrixWorld);
        for (let i = 0; i < N.length; i += 3) { v.set(N[i], N[i + 1], N[i + 2]).applyMatrix3(nm).normalize(); cahaya(v, q); C.push(q.r, q.g, q.b); }
        G.setAttribute('color', new T.Float32BufferAttribute(C, 3)); bahanIsi = new T.MeshBasicMaterial({ color: bahanIsi.color, map: bahanIsi.map, side: bahanIsi.side, vertexColors: true });
      }
      G.setAttribute('position', new T.Float32BufferAttribute(P, 3)); G.setAttribute('normal', new T.Float32BufferAttribute(N, 3)); G.setAttribute('uv', new T.Float32BufferAttribute(U, 2)); G.setIndex(I);
      const m = new T.Mesh(G, bahanIsi); m.castShadow = isi[0].castShadow; hasil.add(m);
    }
    return hasil;
  }
  function gerobak(malam) {
    const g = new T.Group(), kayu = mat('#a8673a'), kayuTua = mat('#74432a'), krem = mat('#f1dfb9'), tambah = (geo, m, x, y, z, r) => { const q = jala(geo, m); q.position.set(x, y, z); if (r) q.rotation.set(...r); g.add(q); return q; };
    tambah(kotakBulat(1.5, .55, .72, .04), kayu, 0, .72, 0); tambah(kotakBulat(1.62, .07, .84, .03), kayuTua, 0, 1.03, 0);
    tambah(new T.PlaneGeometry(1.2, .38), mat('#fff', { map: kanvas(512, 160, (c, w, h) => { c.fillStyle = '#5b2f1b'; c.fillRect(0, 0, w, h); c.strokeStyle = '#e5a638'; c.lineWidth = 8; c.strokeRect(12, 12, w - 24, h - 24); c.fillStyle = '#ffe9c2'; c.font = 'bold 74px "DejaVu Sans", sans-serif'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText('KOPI DARMO', w / 2, h / 2 + 4, w - 60); }) }), 0, .74, .375);
    for (const x of [-.7, .7]) for (const z of [-.33, .33]) tambah(new T.CylinderGeometry(.026, .026, 1.05, 10), kayuTua, x, 1.55, z);
    const strip = kanvas(256, 32, (c, w, h) => { for (let i = 0; i < 8; i++) { c.fillStyle = i % 2 ? '#fbeed2' : '#c8553d'; c.fillRect(i * w / 8, 0, w / 8, h); } });
    const atap = tambah(kotakBulat(1.86, .06, 1.1, .02), mat('#fff', { map: null }), 0, 2.1, .06, [.13, 0, 0]); atap.material = mat('#c8553d');
    const rumbai = new T.Group(); for (let i = 0; i < 9; i++) { const q = jala(new T.CylinderGeometry(.103, .103, .03, 18, 1, false, 0, PI), mat(i % 2 ? '#fbeed2' : '#c8553d')); q.rotation.set(PI / 2, PI / 2, 0); q.position.set(-.824 + i * .206, 2.005, .62); rumbai.add(q); } g.add(rumbai);
    for (const x of [-.48, .48]) { const r = jala(new T.TorusGeometry(.27, .045, 10, 28), mat('#3a2a22')); r.position.set(x, .3, .42); g.add(r); for (let i = 0; i < 3; i++) { const q = jala(new T.BoxGeometry(.5, .03, .03), kayu); q.position.set(x, .3, .42); q.rotation.z = i * PI / 3; g.add(q); } }
    // toples, termos, gelas
    [['#5a3018', -.5], ['#c98d4b', -.27], ['#e7d3a6', -.05]].forEach(([w, x]) => { tambah(new T.CylinderGeometry(.088, .088, .2, 20), mat(w), x, 1.17, -.05); tambah(new T.CylinderGeometry(.092, .092, .045, 20), mat('#c8553d'), x, 1.29, -.05); });
    tambah(putar([[0, 0], [.1, 0], [.115, .04], [.115, .3], [.08, .38], [.06, .4], [.06, .46], [0, .47]], 24), mat('#3f7f7a'), .28, 1.065, -.06);
    for (const [x, z] of [[.5, .16], [.62, .02], [.5, -.14]]) { tambah(new T.CylinderGeometry(.055, .045, .12, 18), kaca('#ffffff'), x, 1.13, z); tambah(new T.CylinderGeometry(.047, .04, .08, 18), mat('#3b1d10'), x, 1.115, z); }
    const bola = tambah(new T.SphereGeometry(.07, 18, 12), new T.MeshBasicMaterial({ color: '#ffe2a3' }), 0, 1.93, .2); bola.castShadow = false;
    return g;
  }
  function gang(W, cahaya) {
    const g = new T.Group(), tambah = (geo, m, x, y, z, r) => { const q = jala(geo, m, false); q.receiveShadow = false; q.position.set(x, y, z); if (r) q.rotation.set(...r); g.add(q); return q; };
    // jalan paving
    const paving = kanvas(512, 512, (c, w) => { c.fillStyle = '#9c7656'; c.fillRect(0, 0, w, w); const s = w / 8; for (let y = 0; y < 16; y++) for (let x = -1; x < 8; x++) { const n = acak(x * 13 + y * 7 + 3); c.fillStyle = `hsl(${22 + n * 8},${26 + n * 9}%,${50 + n * 9}%)`; c.beginPath(); c.roundRect(x * s + (y % 2) * s / 2 + 3, y * s / 2 + 3, s - 6, s / 2 - 6, 7); c.fill(); } }, [7, 10]);
    tambah(new T.PlaneGeometry(26, 18), mat('#fff', { map: paving }), 0, 0, 5.7, [-PI / 2, 0, 0], false);
    tambah(kotakBulat(26, .16, .35, .04), mat('#c2a888'), 0, .06, -2.35);
    tambah(new T.PlaneGeometry(26, 3), mat('#7d8f55'), 0, .02, -3.8, [-PI / 2, 0, 0], false);
    // rumah
    const genteng = kanvas(256, 256, (c, w) => { c.fillStyle = '#8f412b'; c.fillRect(0, 0, w, w); const s = w / 8; for (let y = 0; y < 9; y++) for (let x = -1; x < 9; x++) { const n = acak(x * 5 + y * 11); c.fillStyle = `hsl(${13 + n * 7},${52}%,${38 + n * 9}%)`; c.beginPath(); c.arc(x * s + (y % 2) * s / 2 + s / 2, y * s, s * .55, 0, PI); c.fill(); } }, [5, 2]);
    const jendela = (x, y, z, w = .8, h = .85, m = W.jendela) => { tambah(kotakBulat(w + .16, h + .16, .08, .03), mat('#6e452c'), x, y, z); tambah(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color('#ffcf7a').multiplyScalar(.45 + .55 * min(m, 1)) }), x, y, z + .05, null); tambah(new T.BoxGeometry(.05, h, .03), mat('#6e452c'), x, y, z + .06); tambah(new T.BoxGeometry(w, .05, .03), mat('#6e452c'), x, y, z + .06); };
    const rumah = (x, w, warna, bawah, t = 2.7) => {
      tambah(new T.BoxGeometry(w, t, 2), mat(warna), x, t / 2, -5.6); tambah(new T.BoxGeometry(w + .03, .7, 2.04), mat(bawah), x, .35, -5.6);
      const a = tambah(new T.BoxGeometry(w + .8, .12, 1.9), mat('#fff', { map: genteng }), x, t + .42, -4.95, [.56, 0, 0]); a.material.map.repeat.set(w * .9, 1.6);
      tambah(new T.BoxGeometry(w + .8, .16, .1), mat('#5f2a1c'), x, t - .1, -4.12);
    };
    rumah(-4.3, 5, '#ecd2a4', '#5c8a86'); rumah(1.9, 5.6, '#d9e0c3', '#a5563c', 2.9); rumah(8.4, 5, '#e7b48f', '#6b7f9e');
    jendela(-5.3, 1.55, -4.58); jendela(-2.75, 1.55, -4.58); jendela(.2, 1.65, -4.58); jendela(3.6, 1.65, -4.58); jendela(7.4, 1.55, -4.58);
    tambah(kotakBulat(.95, 1.95, .1, .03), mat('#74432a'), -4.05, .98, -4.57); tambah(kotakBulat(.95, 2.05, .1, .03), mat('#3f6f6a'), 1.9, 1.03, -4.57);
    // tanaman, pohon, tiang lampu
    const daun = [mat('#5f8a3f'), mat('#7ba24c'), mat('#497339')];
    const pot = (x, z, s = 1) => { tambah(putar([[0, 0], [.13 * s, 0], [.18 * s, .26 * s], [.2 * s, .28 * s], [.17 * s, .3 * s], [0, .28 * s]], 20), mat('#b5593a'), x, 0, z); for (let i = 0; i < 7; i++) { const a = i / 7 * PI * 2, q = tambah(new T.SphereGeometry(1, 12, 8), daun[i % 3], x + cos(a) * .13 * s, (.45 + .1 * acak(i + x)) * s, z + sin(a) * .13 * s, [sin(a) * .5, 0, -cos(a) * .6]); q.scale.set(.07 * s, .24 * s, .035 * s); } };
    pot(-3.3, -2.7, 1.25); pot(-1.55, -2.75, 1); pot(-2.05, -2.8, 1.35); pot(.95, -2.75, 1.1); pot(4.4, -2.7, 1.5); pot(5.1, -2.75, 1);
    const pohon = (x, z, s) => { tambah(new T.CylinderGeometry(.1 * s, .16 * s, 2.4 * s, 12), mat('#7a5236'), x, 1.2 * s, z); [[0, 2.7, 0, .85], [.6, 2.4, .1, .6], [-.62, 2.45, 0, .62], [.1, 3.2, -.1, .62]].forEach(([a, b, c, r], i) => tambah(new T.IcosahedronGeometry(r * s, 3), daun[i % 3], x + a * s, b * s, z + c * s)); };
    pohon(-7.4, -3.4, 1.15); pohon(-1.05, -7.6, 1.6); pohon(5.3, -7.8, 1.7);
    const tiang = (x, z) => { tambah(new T.CylinderGeometry(.05, .07, 3.1, 12), mat('#4a4440'), x, 1.55, z); tambah(new T.CylinderGeometry(.03, .03, .6, 8), mat('#4a4440'), x + .26, 3.05, z, [0, 0, PI / 2]); const l = tambah(new T.SphereGeometry(.13, 18, 12), new T.MeshBasicMaterial({ color: '#ffe0a0' }), x + .55, 2.93, z); l.castShadow = false; };
    tiang(-2.55, -2.15);
    // tali bendera kecil dan lampu gantung
    for (let i = 0; i <= 26; i++) { const u = i / 26, x = -6.5 + u * 13, y = 3.15 - .55 * 4 * (((u * 2) % 1) * (1 - ((u * 2) % 1))); const s = new T.Shape([new T.Vector2(-.13, 0), new T.Vector2(.13, 0), new T.Vector2(0, -.27)]); const q = tambah(new T.ShapeGeometry(s), mat(['#d8543f', '#fff1d6', '#e5a638', '#3f7f7a'][i % 4], { side: T.DoubleSide }), x, y, -2.6, [0, 0, .1 * sin(i)], false); q.receiveShadow = false; }
    // bayangan lembut di kaki benda dan di bawah atap
    const teduh = new T.MeshBasicMaterial({ color: '#2a120a', map: bulatHalus(), transparent: true, opacity: .5, depthWrite: false }), rebah = [-PI / 2, 0, 0];
    for (const [x, z, a] of [[-3.3, -2.7, .8], [-1.55, -2.75, .65], [-2.05, -2.8, .85], [.95, -2.75, .7], [4.4, -2.7, .95], [5.1, -2.75, .65], [-2.55, -2.15, .4]]) tambah(new T.PlaneGeometry(a, a * .8), teduh, x + .06, .035, z, rebah);
    const gradasi = new T.MeshBasicMaterial({ color: '#5a2a14', transparent: true, opacity: .55, depthWrite: false, map: kanvas(4, 64, (c) => { const q = c.createLinearGradient(0, 0, 0, 64); q.addColorStop(0, 'rgba(255,255,255,1)'); q.addColorStop(1, 'rgba(255,255,255,0)'); c.fillStyle = q; c.fillRect(0, 0, 4, 64); }) });
    tambah(new T.PlaneGeometry(5, .8), gradasi, -4.3, 2.3, -4.585); tambah(new T.PlaneGeometry(5.6, .8), gradasi, 1.9, 2.5, -4.585); tambah(new T.PlaneGeometry(5, .8), gradasi, 8.4, 2.3, -4.585);
    return padatkan(g, cahaya);
  }

  /* ---------- panggung utama ---------- */
  function buat(lebar, tinggi, lembar, naskah, opsi = {}) {
    const R = new T.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true, powerPreference: 'high-performance' });
    R.setPixelRatio(1); R.setSize(lebar, tinggi); R.shadowMap.enabled = true; R.shadowMap.type = T.PCFShadowMap; R.toneMapping = T.NeutralToneMapping; R.toneMappingExposure = 1.06; R.autoClear = false;
    document.body.appendChild(R.domElement);
    const adegan3d = new T.Scene(), W = WAKTU[naskah.waktu] || WAKTU.sore, studio = naskah.latar === 'studio';
    const langit = kanvas(4, 512, (g, w, h) => { const q = g.createLinearGradient(0, 0, 0, h); if (studio) { q.addColorStop(0, '#a9c4b8'); q.addColorStop(1, '#7fa398'); } else { q.addColorStop(0, W.atas); q.addColorStop(.42, W.tengah); q.addColorStop(.62, W.bawah); q.addColorStop(1, W.bawah); } g.fillStyle = q; g.fillRect(0, 0, w, h); });
    adegan3d.background = langit;
    adegan3d.fog = new T.Fog(studio ? '#8fb0a5' : W.kabut, studio ? 9 : 8, studio ? 22 : 26);
    // pantulan: ruangan kecil berisi panel cahaya
    let pantul;
    { const s = new T.Scene(), panel = (w, i, x, y, z, a, b) => { const m = new T.Mesh(new T.PlaneGeometry(a, b), new T.MeshBasicMaterial({ color: new T.Color(w).multiplyScalar(i), side: T.DoubleSide })); m.position.set(x, y, z); m.lookAt(0, 0, 0); s.add(m); };
      s.background = new T.Color(W.tengah).multiplyScalar(.35); panel('#fff3dc', 5, -4, 3.5, 3.5, 2.4, 3); panel('#bcd2ff', 2.2, 4.5, 2, 2, 1.6, 4); panel('#ffd9a0', 2.5, 0, 5, -2, 5, 2); panel(W.tanah, .5, 0, -4, 0, 12, 12);
      const p = new T.PMREMGenerator(R); pantul = p.fromScene(s, .02).texture; }
    const surya = new T.DirectionalLight(W.matahari, W.kuat); surya.position.set(...W.dari); surya.castShadow = true;
    surya.shadow.mapSize.set(1536, 1536); Object.assign(surya.shadow.camera, { left: -4.2, right: 4.2, top: 3.6, bottom: -2.6, near: .5, far: 16 }); surya.shadow.normalBias = .025; surya.shadow.bias = -.0004; surya.shadow.radius = 3.5;
    const isi = new T.HemisphereLight(W.langit, W.tanah, 2.3 * W.isi), tepi = new T.DirectionalLight('#ffd7a8', 1.5); tepi.position.set(3.5, 3.6, -4.5);
    adegan3d.add(surya, isi, tepi);
    // cahaya untuk benda diam, rumusnya sama dengan lampu di atas
    const cahaya = (() => { const a = surya.position.clone().normalize(), b = tepi.position.clone().normalize(), A = surya.color.clone().multiplyScalar(W.kuat / PI), B = tepi.color.clone().multiplyScalar(1.5 / PI), L1 = isi.color.clone().multiplyScalar(isi.intensity / PI), L0 = isi.groundColor.clone().multiplyScalar(isi.intensity / PI), q = new T.Color();
      return (n, k) => { k.copy(L0).lerp(L1, n.y * .5 + .5); k.add(q.copy(A).multiplyScalar(max(0, n.dot(a)))); k.add(q.copy(B).multiplyScalar(max(0, n.dot(b)))); }; })();
    const latar = new T.Group(); let depan; adegan3d.add(latar);
    if (studio) { const m = jala(putar([[0, 0], [5, 0], [6.2, .3], [7, 1.4], [7.2, 6]], 64), new T.MeshLambertMaterial({ color: '#8fb3a6', side: T.DoubleSide, depthWrite: false }), false); m.renderOrder = -10; latar.add(m); }
    else { const g = gerobak(); g.position.set(2.15, 0, -.75); g.rotation.y = -.3; latar.add(gang(W, cahaya)); depan = padatkan(g, cahaya); depan.position.copy(g.position); depan.rotation.copy(g.rotation); adegan3d.add(depan); for (const [x, y, z, q] of [[-2, 2.93, -2.1, 2.6], [2.1, 1.95, -.5, 1.5]]) { const l = new T.Sprite(new T.SpriteMaterial({ map: bulatHalus(), color: '#ffb958', blending: T.AdditiveBlending, transparent: true, opacity: .3 * min(1.15, W.lampu), depthWrite: false, fog: false })); l.position.set(x, y, z); l.scale.setScalar(q); latar.add(l); } }

    /* karakter dan pijakan */
    const pemain = {}, urut = Object.keys(lembar).filter(id => !opsi.hanya || opsi.hanya.includes(id));
    const ikut = naskah.pemain || (naskah.adegan ? urut.filter(id => naskah.panggung?.[id] || naskah.adegan.some(a => a.bicara === id)) : urut);
    ikut.forEach((id, i) => {
      if (!lembar[id]) throw new Error(`Karakter "${id}" tidak ada di lembar-karakter.json`);
      const p = buatKarakter(id, lembar[id], pantul), s = naskah.panggung?.[id] || {}; p.x = s.x ?? (ikut.length < 2 ? 0 : -0.75 + i * 1.5 / (ikut.length - 1)); p.pijakan = s.pijakan || 0; p.benih = i * 4 + 1;
      if (p.pijakan) { const h = p.pijakan, m = clay('#a8673a'), g = new T.Group(); for (const y of [.12, .5, .88]) { const q = jala(kotakBulat(1.02, h * .26, .86, .02), m); q.position.y = h * y; g.add(q); } const inti = jala(kotakBulat(.94, h * .94, .78, .02), clay('#6b4029')); inti.position.y = h * .49; g.add(inti); g.position.set(p.x, 0, 0); adegan3d.add(g); p.alas = g; }
      adegan3d.add(p.akar); pemain[id] = p;
    });
    const gelas = new T.Group(); gelas.add(jala(new T.CylinderGeometry(.075, .06, .17, 20), kaca('#ffffff'), false)); { const q = jala(new T.CylinderGeometry(.066, .055, .12, 20), mat('#3b1d10')); q.position.y = -.015; gelas.add(q); } gelas.visible = false; adegan3d.add(gelas);

    /* latar buram untuk close-up: lebih cantik dan lebih ringan */
    const kam = new T.PerspectiveCamera(32, lebar / tinggi, .1, 60), rt = (q, contoh) => new T.WebGLRenderTarget(Math.round(lebar / q), Math.round(tinggi / q), { type: T.HalfFloatType, samples: contoh });
    const kecil = [rt(4, 0), rt(4, 0)], tajam = [rt(1.5, 4), null];
    const layarKam = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1), segi = new T.PlaneGeometry(2, 2);
    const layar = (frag, u, o = {}) => { const s = new T.Scene(), m = new T.ShaderMaterial({ uniforms: u, vertexShader: 'varying vec2 vUv;void main(){vUv=uv;gl_Position=vec4(position.xy,0.,1.);}', fragmentShader: frag, depthTest: false, depthWrite: false, ...o }); s.add(new T.Mesh(segi, m)); s.kids = m; return s; };
    const kabur = layar('uniform sampler2D a;uniform vec2 d;varying vec2 vUv;void main(){vec4 c=vec4(0.);float w=0.;for(int i=-6;i<=6;i++){float g=exp(-float(i*i)/14.);c+=min(texture2D(a,vUv+d*float(i)),vec4(6.))*g;w+=g;}gl_FragColor=c/w;}', { a: { value: null }, d: { value: new T.Vector2() } }, { toneMapped: false });
    const tempel = layar('uniform sampler2D a;varying vec2 vUv;void main(){gl_FragColor=vec4(texture2D(a,vUv).rgb,1.);\n#include <tonemapping_fragment>\n#include <colorspace_fragment>\nvec2 p=(vUv-.5)*vec2(1.,.92);gl_FragColor.rgb=mix(gl_FragColor.rgb,vec3(.10,.05,.03),smoothstep(.36,.82,length(p))*.55);}', { a: { value: null } });
    const sudut = layar('varying vec2 vUv;void main(){vec2 p=(vUv-.5)*vec2(1.,.92);float v=smoothstep(.36,.82,length(p));gl_FragColor=vec4(.10,.05,.03,v*.55);}', {}, { transparent: true, toneMapped: false });

    const bayangTanah = new T.Mesh(new T.PlaneGeometry(6.4, 3.4), new T.ShadowMaterial({ color: '#2a120a', opacity: .5 })); bayangTanah.rotation.x = -PI / 2; bayangTanah.position.set(1.1, .004, -.45); bayangTanah.receiveShadow = true; bayangTanah.visible = false; adegan3d.add(bayangTanah);
    function gambar(buram, hanya) {
      const tampil = (v) => { for (const p of Object.values(pemain)) { const x = v && (!hanya || p === hanya); p.akar.visible = x; if (p.alas) p.alas.visible = x; } };
      R.setRenderTarget(null); R.clear();
      if (!studio) {   // latar digambar terpisah: agak buram di belakang, sekaligus lebih ringan
        const [A, B] = buram ? kecil : tajam, gv = gelas.visible; tampil(false); gelas.visible = false; depan.visible = buram > 0 && !!hanya; bayangTanah.visible = false; latar.visible = true; adegan3d.background = langit;
        R.shadowMap.autoUpdate = false; R.setRenderTarget(A); R.clear(); R.render(adegan3d, kam); R.shadowMap.autoUpdate = true;
        const u = kabur.kids.uniforms;
        if (buram) for (let i = 0; i < 2; i++) { const q = (1 + i * .6) * buram; u.a.value = A.texture; u.d.value.set(q / A.width, 0); R.setRenderTarget(B); R.render(kabur, layarKam); u.a.value = B.texture; u.d.value.set(0, q / A.height); R.setRenderTarget(A); R.render(kabur, layarKam); }
        R.setRenderTarget(null); tempel.kids.uniforms.a.value = A.texture; R.render(tempel, layarKam);
        tampil(true); gelas.visible = gv; depan.visible = !hanya; latar.visible = false; bayangTanah.visible = !hanya; adegan3d.background = null;
      }
      R.render(adegan3d, kam);
      if (studio) R.render(sudut, layarKam);
    }

    /* kamera: pilih bidikan, lalu selalu bergerak pelan */
    function kamera(a, u, lama) {
      const [jenis, siapa] = String(a.kamera || 'berdua').split(':'), semua = Object.values(pemain), aspek = lebar / tinggi, vf = rad(kam.fov) / 2;
      const atas = (p) => p.pijakan + p.tinggi() * (a.ubah?.[p.id]?.skala || 1), p = pemain[siapa] || pemain[a.bicara] || semua[0];
      let cx, cy, w, h, buram = 0, samping = 0;
      if (jenis === 'dekat') { const s = (a.ubah?.[p.id]?.skala || 1) * (p.k.skala || 1); cx = p.x; cy = p.pijakan + p.wajahY * s + .04; w = p.wajahR * s * 3.1; h = p.wajahR * s * 3.35; buram = 1.35; samping = p.x < 0 ? .32 : -.32; }
      else { const kiri = min(...semua.map(q => q.x - .55)), kanan = max(...semua.map(q => q.x + .55)), t = max(...semua.map(atas)); cx = (kiri + kanan) / 2; if (jenis === 'lebar') { const tegak = aspek < 1; cx += tegak ? .2 : .45; cy = t * .58; w = kanan - kiri + (tegak ? .9 : 2.6); h = t * 1.75; } else { cy = t * .56; w = kanan - kiri + .15; h = t * 1.27; buram = .8; } }
      const jarak = max(h / (2 * Math.tan(vf)), w / (2 * Math.tan(vf) * aspek)) + .3, g = a.gerak_kamera || 'dorong', q = u / max(lama, .1), e = q - .5;
      let j = jarak, sx = 0;
      if (g === 'dorong') j *= 1.045 - .09 * q; else if (g === 'tarik') j *= .955 + .09 * q; else if (g === 'geser') { sx = e * jarak * .1; j *= 1.01; }
      const sd = samping + (g === 'geser' ? e * .16 : e * .05), y0 = cy + jarak * .07;
      kam.position.set(cx + sx + sin(sd) * j, y0 + .02 * sin(u * .6), cos(sd) * j); kam.lookAt(cx + sx * .6, cy, 0); kam.updateMatrixWorld(); adegan3d.fog.near = j + 3; adegan3d.fog.far = j + 20; return [buram, jenis === 'dekat' ? p : null];
    }

    const tangan = new T.Vector3();
    /* gambar adegan ke-i pada detik u; suara = { vol:[], lebar:[] } per frame */
    function adeganPada(i, u, suara, fps, lama, melek) {
      const a = naskah.adegan[i], f = min(floor(u * fps + .001), suara.vol.length - 1); gelas.visible = false;
      for (const p of Object.values(pemain)) {
        const o = Object.values(pemain).filter(q => q !== p), lawan = pemain[a.bicara] !== p ? pemain[a.bicara] : o[0], ub = a.ubah?.[p.id] || {}, dx = lawan ? Math.sign(lawan.x - p.x) : 0, ini = a.bicara === p.id;
        const beda = lawan ? (lawan.pijakan + lawan.wajahY) - (p.pijakan + p.wajahY) : 0;
        p.pose(u, { x: p.x, pijakan: p.pijakan, hadap: dx * (ini ? .42 : .58), lirik: dx * (ini ? .35 : .62), lirikY: jepit(beda * .3, -.25, .25), ekspresi: a.ekspresi?.[p.id] || 'netral', gerak: a.gerak?.[p.id], bicara: ini, vol: ini ? suara.vol[max(0, f)] || 0 : 0, lebar: suara.lebar[max(0, f)] ?? .5, benih: p.benih + i * .37, sisi: dx, skala: ub.skala, nyala: ub.nyala, melek });
        if (a.pegang?.[p.id] === 'gelas-kopi' && p.lengan) { p.lengan[1].t.getWorldPosition(tangan); gelas.position.copy(tangan); gelas.position.y += .1; gelas.position.z += .08; gelas.visible = true; }
      }
      gambar(...kamera(a, u, lama));
    }
    /* lembar karakter: berdiri berdampingan dan berputar */
    function lembarPada(u, putaran = 8, ekspresi = 'netral', gerak = 'diam') {
      const semua = Object.values(pemain), t = max(...semua.map(p => p.tinggi())), w = 1.5 * semua.length + .4; semua.forEach((p, i) => { const s = p.pose(u, { x: (i - (semua.length - 1) / 2) * 1.45, hadap: u / putaran * PI * 2, ekspresi, gerak, bicara: false, vol: 0, lebar: .5, benih: p.benih }); });
      const vf = rad(kam.fov) / 2, j = max(t * 1.3 / (2 * Math.tan(vf)), w / (2 * Math.tan(vf) * lebar / tinggi)) + .6; kam.position.set(0, t * .5 + j * .12, j); kam.lookAt(0, t * .5, 0); kam.updateMatrixWorld(); gambar(0);
    }
    return { R, kam, surya, adegan3d, latar, adeganPada, lembarPada, pemain };
  }

  /* ---------- mode kerja: ambil tugas dari cozy.py, kirim gambar balik ---------- */
  async function kerja() {
    const minta = (u, o) => fetch(u, o);
    try {
      const d = await (await minta('/data')).json(), p = buat(d.lebar, d.tinggi, d.lembar, d.naskah, d.opsi || {});
      const jepret = () => new Promise(r => p.R.domElement.toBlob(r, 'image/jpeg', .95));
      for (;;) {
        const t = await (await minta('/tugas')).json(); if (t.selesai) break;
        let kirim = Promise.resolve();
        for (const f of t.frame) {
          if (t.jenis === 'lembar') p.lembarPada(f.u, 8, f.ekspresi, f.gerak); else p.adeganPada(t.adegan, f.u, t.suara, d.fps, t.lama, t.melek);
          const b = await jepret(); await kirim; kirim = minta('/bingkai', { method: 'POST', body: b });
        }
        await kirim;
      }
    } catch (e) { await minta('/galat', { method: 'POST', body: String(e && e.stack || e) }); }
  }
  /* ---------- mode pratinjau: file HTML yang bisa dibuka langsung di browser ---------- */
  function pratinjau(lembar) {
    const p = buat(innerWidth, innerHeight, lembar, { latar: 'studio', waktu: 'sore' }), e = Object.keys(EKSPRESI).slice(0, 4), t0 = performance.now();
    p.R.setAnimationLoop(() => { const u = (performance.now() - t0) / 1000; p.lembarPada(u, 10, e[floor(u / 2.5) % e.length], 'diam'); });
  }
  return { kerja, pratinjau, buat, EKSPRESI: Object.keys(EKSPRESI), GERAK: Object.keys(GERAK) };
})();
