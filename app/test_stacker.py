#!/usr/bin/env python3
"""Pruebas del apilado (app/stacker.py) con cielos sinteticos. Sin camara ni ventanas.

    python app/test_stacker.py
"""

import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stacker as S  # noqa: E402

H, W = 1080, 1920
rng = np.random.default_rng(7)
results = []


class F:
    """Cuadro minimo, con los campos que usa el apilado."""
    bin, gain, auto_exposure, auto_gain, image_type = 1, 352, False, False, "RAW8"

    def __init__(self, image, exposure_us=2000000):
        self.image, self.exposure_us = image, exposure_us


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print("  [%s] %s%s" % ("OK " if ok else "FALLA", name, (" - " + str(detail)) if detail else ""), flush=True)


STARS = [(rng.uniform(-200, H + 200), rng.uniform(-300, W + 300), b) for b in rng.uniform(25, 160, 90)]
FAINT = (500.0, 900.0, 7.0)                   # bajo el ruido de un solo cuadro
HOT = [(rng.integers(0, H), rng.integers(0, W)) for _ in range(400)]
GLOW = np.linspace(30, 0, W, dtype=np.float32)[None, :]        # luz de un lado, como en la imagen real


def sky(dy, dx, dtype=np.uint8, stars=True, blur=0):
    """Cielo corrido (dy, dx): estrellas que se mueven, pixeles calientes y fondo que no.
    blur = pixeles que se movio la camara durante la toma."""
    a = np.full((H, W), 45, np.float32) + GLOW + rng.normal(0, 9, (H, W)).astype(np.float32)
    if stars:
        for y, x, b in STARS + [FAINT]:
            y, x = y + dy, x + dx
            iy, ix = int(round(y)), int(round(x))
            if 6 <= iy < H - 6 and 6 <= ix < W - 6:
                yy, xx = np.mgrid[iy - 5:iy + 6, ix - 5:ix + 6]
                for k in range(blur + 1):
                    if ix + k + 6 < W:
                        a[iy - 5:iy + 6, ix - 5 + k:ix + 6 + k] += b / (blur + 1) * np.exp(
                            -((yy - y) ** 2 + (xx - x) ** 2) / (2 * 1.3 ** 2))
    for y, x in HOT:
        a[y, x] = 255
    a = np.clip(a, 0, 255)
    return (a * 256 if dtype == np.uint16 else a).astype(dtype)


def main():
    print("1) Alineacion")
    al = S.Aligner(sky(0, 0))
    worst, t0, k = 0, time.perf_counter(), 0
    for dy, dx in ((0, 0), (3, -5), (-17, 42), (60.4, -133.7), (-210, 300)):
        d = al.shift(sky(dy, dx))
        k += 1
        err = 99 if d is None else max(abs(d[0] + dy), abs(d[1] + dx))
        worst = max(worst, err)
    check("sigue a las estrellas y no a los pixeles calientes", al.ok and worst <= 1.6, "error maximo %.1f px" % worst)
    img = sky(5, 5)
    t0 = time.perf_counter()
    for _ in range(5):
        al.shift(img)
    ms = (time.perf_counter() - t0) * 200
    check("alcanza a apilar en vivo", ms < 200, "%.0f ms por cuadro de 1080p" % ms)
    check("no calza con un cielo sin estrellas", al.shift(sky(0, 0, stars=False)) is None)
    check("sin estrellas avisa que no puede alinear", not S.Aligner(sky(0, 0, stars=False)).ok)
    al16 = S.Aligner(sky(0, 0, np.uint16))
    d = al16.shift(sky(10, -20, np.uint16))
    check("tambien en RAW16", d is not None and max(abs(d[0] + 10), abs(d[1] - 20)) <= 1.6, d)

    print("2) Promedio alineado")
    st = None
    for i in range(24):                        # el cielo se corre 4 px por cuadro
        f = F(sky(i * 1.5, i * 4.0))
        st = st or S.Stack(f, S.ALIGN)
        st.add(f)
    out = st.image().astype(np.float32) / 256
    one = sky(0, 0).astype(np.float32)
    box = (slice(700, 760), slice(1000, 1060))
    s1, sn = float(one[box].std()), float(out[box].std())
    check("baja el ruido unas 5 veces con 24 cuadros", st.n == 24 and s1 / sn > 3.8, "%.1f -> %.1f" % (s1, sn))
    y, x = int(FAINT[0]), int(FAINT[1])
    ring = out[y - 14:y + 15, x - 14:x + 15]
    snr = float((out[y - 1:y + 2, x - 1:x + 2].mean() - np.median(ring)) / (sn / 3))
    check("aparece una estrella que en un cuadro no se distingue", snr > 5, "señal/ruido %.0f" % snr)
    check("16 bits con niveles intermedios", st.image().dtype == np.uint16 and len(np.unique(st.image()[box])) > 60)

    print("3) Otros modos")
    st = S.Stack(F(sky(0, 0)), S.STILL)
    oks = [st.add(F(sky(0, x))) for x in (0, 1, 30, 0)]
    check("quieto: no corre los cuadros y descarta el que se movio", oks == [True, True, False, True]
          and st.drift == (0, 0) and st.n == 3, oks)
    hill = np.tile(np.linspace(20, 90, W, dtype=np.float32), (H, 1)) * (np.arange(H)[:, None] > 500) + 15
    land = [np.clip(np.roll(hill, dy, axis=0) * k + rng.normal(0, 3, (H, W)), 0, 255).astype(np.uint8)
            for dy, k in ((0, 1), (0, 1.1), (160, 1), (0, 1))]
    se = S.Session(S.STILL, 50)
    for k in range(10):
        se.add(F(land[0]))
    check("sin luces el porcentaje no descarta al azar", se.used == 10 and se.poor == 0, "%d de 10" % se.used)
    tower = np.full((H, W), 60, np.float32)            # como la escena real: cerro poco mas oscuro
    tower[500:] = 52                                   # que el cielo, y ramas negras que aplastan
    tower[:, :700] = 10                                # el contraste de todo lo demas
    tower[380:500, 1200:1203] -= 3
    many = np.mean([np.clip(tower + rng.normal(0, 5, (H, W)), 0, 255).astype(np.uint8) for _ in range(40)], axis=0)
    e = S.detail((many * 256).astype(np.uint16)).astype(np.float32) / 65535
    gap = float(np.median(e[400:490, 1180:1195]) - np.median(e[400:490, 1200:1203]))
    check("realzar: la torre tenue queda a la vista", e.max() <= 1 and gap > 0.12, "contraste %.0f %%" % (gap * 100))
    st = S.Stack(F(land[0]), S.STILL)
    oks = [st.add(F(x)) for x in land]
    check("quieto sin luces: tambien nota el movimiento, no el cambio de luz", st.blind
          and oks == [True, True, False, True], oks)
    plane = []
    for i in range(8):                         # escena quieta y oscura, y algo que cruza
        a = np.clip(rng.normal(30, 4, (H, W)), 0, 255).astype(np.uint8)
        a[400:408, 200 + i * 150:208 + i * 150] = 230
        plane.append(F(a))
    st = S.Stack(plane[0], S.STILL)
    check("quieto: un avion que cruza no se toma por movimiento de la camara", all(st.add(f) for f in plane))
    st = S.Stack(F(np.full((200, 300), 20, np.uint8)), S.TRAILS)
    for i in range(10):
        a = np.full((200, 300), 20, np.uint8)
        a[100:103, 20 + i * 25:26 + i * 25] = 200
        st.add(F(a))
    row = st.image()[101] >> 8
    check("trazas: queda el recorrido completo", all(row[22 + i * 25] == 200 for i in range(10)) and row[40] == 20)

    print("4) Solo los buenos")
    q0, q4, q14 = (S.Prep(sky(0, 0, blur=b)).q for b in (0, 3, 14))
    check("la calidad baja si la camara se movio en la toma", q0 > q4 > q14 and q14 < S.BLUR * q0,
          "quieta %.0f, poco %.0f, mucho %.0f" % (q0, q4, q14))
    blurs = [14, 0, 1, 0, 3, 0, 0, 2] + [0, 14, 1, 0, 3, 0, 0, 14, 2, 0, 0, 3, 0, 1, 0, 0]
    frames = [F(sky(0, i * 3.0, blur=b)) for i, b in enumerate(blurs)]
    used = {}
    for best in (100, 60):
        se, got = S.Session(S.ALIGN, best), []
        for f, b in zip(frames, blurs):
            was = se.used
            se.add(f)
            if se.held is None and se.used > was:
                got.append(b)
        used[best] = (se, got)
    se, got = used[100]
    check("al 100 % igual descarta los movidos, aunque el primero lo sea", se.moved == 3 and se.poor == 0
          and 14 not in got and se.used == 21, "usa %d de %d, %d movidos" % (se.used, se.total, se.moved))
    se, got = used[60]
    share = se.used / float(se.total)
    check("al 60 % deja los mejores", 0.4 <= share <= 0.7 and 3 not in got and 14 not in got
          and se.used + se.moved + se.poor == se.total, "usa %.0f %%, %d movidos, %d por calidad" % (
              100 * share, se.moved, se.poor))

    def peaks(stack):                            # altura media de las estrellas en el resultado
        im, (ry, rx) = stack.image().astype(np.float32) / 256, (0, 0)
        out = []
        dx = frames.index(stack.first) * 3.0     # la referencia es otro cuadro: corre el cielo
        for y, x, b in STARS:
            y, x = int(round(y)), int(round(x + dx))
            if b > 60 and 20 < y < H - 20 and 40 < x < W - 40:
                box = im[y - 3:y + 4, x - 3:x + 4]
                out.append((box.max() - np.median(im[y - 15:y + 16, x - 15:x + 16])) / b)
        return float(np.mean(out))
    everything = S.Stack(frames[1], S.ALIGN)
    for f in frames:
        everything.add(f)
    a, b = peaks(used[60][0].stack), peaks(everything)
    check("las estrellas quedan mas nitidas que sumando todo", a > 1.1 * b, "altura %.2f contra %.2f" % (a, b))
    se = S.Session(S.TRAILS, 50)
    for i in range(4):
        se.add(F(sky(0, 0)), mount_moving=i in (1, 2))
    check("montura en movimiento: no entra (ni en trazas)", se.used == 2 and se.moved == 2)

    print("5) En vivo")
    s = S.Stacker(S.ALIGN)

    def feed(frames):
        for f in frames:
            s.feed(f)
            time.sleep(0.45)
    feed([F(sky(0, i * 3.0)) for i in range(4)])
    check("apila lo que llega", s.n == 4 and s.result is not None and s.result.image_type == "RAW16"
          and abs(s.seconds - 8) < 0.01, "%d cuadros, %.0f s" % (s.n, s.seconds))
    feed([F(sky(0, 0), 1000000) for _ in range(2)])
    check("si cambia la exposicion empieza de nuevo", s.n == 2 and "exposición" in s.note, s.note)
    feed([F(sky(0, 0), 1000000) for _ in range(S.WARM)])
    n = s.n
    feed([F(sky(0, 0, stars=False), 1000000) for _ in range(S.LOST_AFTER)])
    check("los cuadros que no calzan no ensucian", s.n == n == S.WARM + 2 and s.moved == S.LOST_AFTER,
          "%d usados, %d descartados" % (s.n, s.moved))
    feed([F(sky(0, 900), 1000000) for _ in range(2)])
    check("si la imagen cambio (se movio la montura) empieza de nuevo", s.n == 2 and "cambió" in s.note, s.note)
    s.restart(S.TRAILS)
    feed([F(sky(0, 0), 1000000) for _ in range(2)])
    check("cambiar de modo reinicia", s.n == 2 and s.mode == S.TRAILS)
    s.stop()

    bad = [n for n, ok in results if not ok]
    print("\nRESUMEN: %d pruebas, %d fallas%s" % (len(results), len(bad), (": " + "; ".join(bad)) if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
