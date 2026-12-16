"""Live Stack: suma los cuadros que llegan para ver objetos tenues con menos ruido.

Corre en un hilo propio; si no alcanza a procesar todo, salta cuadros. Tres modos:
    estrellas   promedio, corriendo cada cuadro para que las estrellas calcen (la montura no
                las sigue: se desplazan solas). Solo corrige desplazamiento, no giro del campo.
    quieto      promedio sin mover nada (paisaje: torres, cerros; con la montura quieta)
    trazas      el valor maximo de cada pixel: satelites, meteoros, aviones y objetos que cruzan

Solo entran los cuadros buenos. Se descartan los tomados mientras la montura se movia, los
movidos o borrosos (o que no calzan) y, de los que quedan, los peores: se usa el porcentaje
mejor que se elija. En trazas solo cuenta que la montura este quieta.

Sin Tk: se prueba con app/test_stacker.py.
"""

import copy
import queue
import threading
import time

import numpy as np

ALIGN, STILL, TRAILS = "estrellas", "quieto", "trazas"
MIN_PEAK = 7.0           # cuanto debe sobresalir el calce (en desviaciones) para aceptarlo
LOST_AFTER = 5           # cuadros seguidos sin calzar: la imagen cambio, se empieza de nuevo
RESULT_EVERY_S = 0.25
WARM = 8                 # primeros cuadros: se guardan para elegir entre ellos (y la referencia)
BLUR = 0.6               # por debajo de esta parte de la calidad habitual, salio movido
MIN_ZONES = 3            # luces repartidas: una sola puede ser un avion, no sirve de referencia
STILL_PX = 2             # en "quieto", corrimiento maximo para considerarlo quieto
HISTORY = 100            # cuadros recientes con que se compara la calidad


def box_mean(a, r):
    """Media en un cuadrado de lado 2r+1 (con sumas acumuladas: el tamaño no cuesta mas)."""
    n = 2 * r + 1
    for ax in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[ax] = (r + 1, r)
        c = np.cumsum(np.pad(a, pad, mode="edge"), axis=ax, dtype=np.float64)
        hi = c[n:] if ax == 0 else c[:, n:]
        lo = c[:-n] if ax == 0 else c[:, :-n]
        a = ((hi - lo) / n).astype(np.float32)
    return a


def detail(img):
    """Realza lo tenue y fino (torres contra el cielo, la cresta de un cerro) en 16 bits.

    Saca los cambios amplios de luz y lleva cada zona a un contraste parecido: asi unas ramas
    oscuras o un resplandor no aplastan el resto. Cambia los brillos: es para mirar, no medir."""
    a = img.astype(np.float32)
    h, w = a.shape
    k = 8
    if h < 8 * k or w < 8 * k:
        return img
    fine = box_mean(a, 1)
    H, W = h // k * k, w // k * k

    def wide(x):                                       # promedio amplio, calculado en chico
        small = x[:H, :W].reshape(H // k, k, W // k, k).mean(axis=(1, 3))
        for _ in range(3):
            small = box_mean(small, 4)
        yy = np.clip((np.arange(h) - k / 2 + 0.5) / k, 0, H // k - 1.001)
        xx = np.clip((np.arange(w) - k / 2 + 0.5) / k, 0, W // k - 1.001)
        y0, x0 = yy.astype(int), xx.astype(int)
        fy, fx = (yy - y0)[:, None].astype(np.float32), (xx - x0)[None, :].astype(np.float32)
        rows = small[:, x0] * (1 - fx) + small[:, x0 + 1] * fx
        return rows[y0] * (1 - fy) + rows[y0 + 1] * fy
    d = fine - wide(fine)
    sd = np.sqrt(wide(d * d))
    sd = np.maximum(sd, float(np.percentile(sd[::8, ::8], 25)) + 1e-3)
    lo, hi = np.percentile(fine[::6, ::6], (0.5, 99.5))
    base = np.clip((fine - lo) / max(float(hi - lo), 1e-3), 0, 1) - 0.5
    return (np.clip(0.5 + 0.17 * d / sd + 0.25 * base, 0, 1) * 65535).astype(np.uint16)


class Prep:
    """Lo que se calcula una vez por cuadro: mapa de estrellas, puntos, calidad y en cuantas
    zonas de la imagen hay luces."""

    __slots__ = ("map", "n", "q", "zones")

    def __init__(self, img):
        self.map, self.n, self.q, self.zones = star_map(img)


def star_map(img):
    """(mapa, puntos, calidad, zonas con luces). El mapa, a la mitad de tamaño, tiene solo las estrellas: sin
    fondo, sin ruido y sin pixeles calientes (no se mueven con el cielo y arruinarian el calce).

    La calidad es lo concentrada que esta la luz: si el cuadro salio movido, desenfocado o con
    nubes, cada estrella reparte o pierde su luz y baja. Se mide por zonas y se toma la mediana,
    asi una lampara saturada no decide por todo el cuadro. None = no hay con que medir."""
    a = img
    up = np.maximum(a[:-2, 1:-1], a[2:, 1:-1])
    side = np.maximum(a[1:-1, :-2], a[1:-1, 2:])
    s = np.minimum(a[1:-1, 1:-1], np.maximum(up, side)).astype(np.float32)   # un pixel solo no cuenta
    h, w = s.shape[0] // 2 * 2, s.shape[1] // 2 * 2
    s = (s[0:h:2, 0:w:2] + s[1:h:2, 0:w:2] + s[0:h:2, 1:w:2] + s[1:h:2, 1:w:2]) * 0.25
    b = 30
    H, W = s.shape[0] // b * b, s.shape[1] // b * b
    if H == 0 or W == 0:
        return np.zeros_like(s), 0, None, 0
    s = s[:H, :W]
    flat = s - box_mean(s, 5)
    # un punto de luz sobresale hacia todos lados; un borde (la cresta de un cerro), una rama o
    # un resplandor tienen algo igual de claro al lado
    g, ring = box_mean(s, 1), None
    for dy, dx in ((6, 0), (-6, 0), (0, 6), (0, -6), (4, 4), (4, -4), (-4, 4), (-4, -4)):
        r = np.roll(g, (dy, dx), (0, 1))
        ring = r if ring is None else np.maximum(ring, r, out=ring)
    s = s - ring
    s[:7], s[-7:], s[:, :7], s[:, -7:] = 0, 0, 0, 0
    # el ruido depende de la luz de cada parte de la imagen: se mide por bloques
    dev = np.abs(flat).reshape(H // b, b, W // b, b).transpose(0, 2, 1, 3).reshape(H // b, W // b, -1)
    noise = 1.4826 * np.median(dev[:, :, ::5], axis=2)
    noise = np.maximum(noise, max(0.5 * float(np.median(noise)), 1e-3 * float(img.max()) + 1e-6))
    noise = np.repeat(np.repeat(noise, b, axis=0), b, axis=1)
    t = np.maximum(s / noise - 5, 0)
    z = 90
    zh, zw = t.shape[0] // z, t.shape[1] // z
    q, lit = None, 0
    if zh and zw:
        zones = t[:zh * z, :zw * z].reshape(zh, z, zw, z)
        one, two = zones.sum(axis=(1, 3)), (zones * zones).sum(axis=(1, 3))
        has = (zones > 0).sum(axis=(1, 3)) >= 4
        lit = int(has.sum())
        if lit:
            q = float(np.median(two[has] / one[has]))
    t = np.minimum(t, 25)
    return t, int(np.count_nonzero(t)), q, lit


class Aligner:
    """Desplazamiento de cada cuadro respecto del primero, por correlacion (FFT)."""

    def __init__(self, img, prep=None):
        prep = prep or Prep(img)
        s, n = prep.map, prep.n
        self.ok = n >= 12 and prep.zones >= MIN_ZONES  # hay algo a que agarrarse
        self.shape = s.shape
        win = np.outer(np.hanning(s.shape[0]), np.hanning(s.shape[1])).astype(np.float32) ** 0.25
        self.win = win
        self.ref = np.conj(np.fft.rfft2(s * win)) if self.ok else None

    def shift(self, img, prep=None):
        """(dy, dx) en pixeles para llevar el cuadro sobre el primero, o None si no calza."""
        prep = prep or Prep(img)
        s = prep.map
        if not self.ok or prep.zones < MIN_ZONES:
            return None
        c = np.fft.irfft2(np.fft.rfft2(s * self.win) * self.ref, s=self.shape)
        iy, ix = np.unravel_index(int(np.argmax(c)), c.shape)
        sd = float(c.std()) or 1.0
        if (c[iy, ix] - float(c.mean())) / sd < MIN_PEAK:
            return None

        def sub(m, p, q):                              # parabola: medio pixel del mapa = 1 real
            d = m - 2 * p + q
            return 0.0 if d == 0 else max(-0.5, min(0.5, 0.5 * (m - q) / d))
        h, w = c.shape
        fy = iy + sub(c[iy - 1, ix], c[iy, ix], c[(iy + 1) % h, ix])
        fx = ix + sub(c[iy, ix - 1], c[iy, ix], c[iy, (ix + 1) % w])
        fy, fx = fy - h if fy > h / 2 else fy, fx - w if fx > w / 2 else fx
        dy, dx = -int(round(2 * fy)), -int(round(2 * fx))
        if abs(dy) > img.shape[0] * 0.4 or abs(dx) > img.shape[1] * 0.4:
            return None
        return dy, dx


class Stack:
    """Una pila de cuadros del mismo tamaño, formato, exposicion y ganancia."""

    def __init__(self, frame, mode, prep=None):
        self.mode = mode
        self.key = self.key_of(frame)
        self.first = frame
        self.n = 0
        self.drift = (0, 0)
        img = frame.image
        self.aligner = Aligner(img, prep) if mode != TRAILS else None
        self.blind = mode != TRAILS and not self.aligner.ok    # sin puntos de luz: no se puede alinear
        self.look = self._look(img) if self.blind else None
        self.acc = np.zeros(img.shape, dtype=img.dtype if mode == TRAILS else np.float32)
        self.cnt = None if mode == TRAILS else np.zeros(img.shape, dtype=np.float32)

    @staticmethod
    def key_of(f):
        return (f.image.shape, f.image.dtype.str, f.bin,
                None if f.auto_exposure else f.exposure_us, None if f.auto_gain else f.gain)

    @staticmethod
    def _look(img):
        """La escena a grandes rasgos (media por bloques), para notar movimiento sin estrellas."""
        b = 40
        h, w = max(b, img.shape[0] // b * b), max(b, img.shape[1] // b * b)
        a = img[:h:2, :w:2].astype(np.float32)
        h, w = a.shape[0] // (b // 2), a.shape[1] // (b // 2)
        return a[:h * (b // 2), :w * (b // 2)].reshape(h, b // 2, w, b // 2).mean(axis=(1, 3))

    def _moved_blind(self, img):
        d = self._look(img) - self.look
        d = np.abs(d - np.median(d))                   # que cambie la luz de todo no es moverse
        return float((d > 0.04 * (256 if img.dtype == np.uint8 else 65536)).mean()) > 0.1

    def add(self, frame, prep=None):
        """Suma el cuadro; False si no calza con los anteriores (hubo movimiento)."""
        img = frame.image
        dy = dx = 0
        if self.mode == TRAILS:
            np.maximum(self.acc, img, out=self.acc)
        else:
            if self.blind:
                if self._moved_blind(img):
                    return False
            else:
                d = self.aligner.shift(img, prep)
                if d is None or (self.mode == STILL and max(abs(d[0]), abs(d[1])) > STILL_PX):
                    return False
                if self.mode == ALIGN:
                    dy, dx = d
            h, w = img.shape
            to = (slice(max(0, dy), min(h, h + dy)), slice(max(0, dx), min(w, w + dx)))
            fr = (slice(max(0, -dy), min(h, h - dy)), slice(max(0, -dx), min(w, w - dx)))
            self.acc[to] += img[fr]
            self.cnt[to] += 1
        self.drift = (dy, dx)
        self.n += 1
        return True

    def image(self):
        """Resultado en 16 bits (el promedio de cuadros de 8 bits gana niveles intermedios)."""
        k = 256 if self.first.image.dtype == np.uint8 else 1
        if self.mode == TRAILS:
            return self.acc.astype(np.uint16) * k
        return np.clip(self.acc / np.maximum(self.cnt, 1) * k + 0.5, 0, 65535).astype(np.uint16)


class Session:
    """Elige que cuadros entran en la pila. `best` = porcentaje de los mejores que se usa."""

    def __init__(self, mode, best):
        self.mode, self.best = mode, best
        self.stack = None
        self.held = []           # los primeros: [(frame, prep)], hasta juntar WARM
        self.qs = []             # calidad de los ultimos cuadros no movidos
        self.total = 0
        self.moved = 0           # montura en movimiento, movidos, borrosos o que no calzan
        self.poor = 0            # quedaron fuera por el porcentaje
        self.lost = 0            # movidos seguidos, sin contar los de la montura
        self.seconds = 0.0
        self.mount = False       # el ultimo se descarto porque la montura se movia

    @property
    def used(self):
        return self.stack.n if self.stack is not None else 0

    def add(self, f, mount_moving=False):
        self.total += 1
        self.mount = bool(mount_moving)
        if mount_moving:
            self.moved += 1
            return
        if self.mode == TRAILS:
            self.stack = self.stack or Stack(f, TRAILS)
            self.stack.add(f)
            self.seconds += f.exposure_us / 1e6
            return
        prep = Prep(f.image)
        if self.held is not None:
            self.held.append((f, prep))
            self._choose()
            if len(self.held) >= WARM:
                self.qs = [] if self.stack.blind else [p.q for _, p in self.held if p.q is not None]
                self.held = None
            return
        q = None if self.stack.blind else prep.q
        if self.qs and (q is None or q < BLUR * float(np.median(self.qs))):
            self.moved += 1
            self.lost += 1
            return
        if q is not None:
            self.qs = (self.qs + [q])[-HISTORY:]
            if self.best < 100 and q < float(np.percentile(self.qs, 100 - self.best)):
                self.poor += 1
                return
        if self.stack.add(f, prep):
            self.seconds += f.exposure_us / 1e6
            self.lost = 0
        else:
            self.moved += 1
            self.lost += 1

    def _choose(self):
        """Con los primeros cuadros: el mejor es la referencia y entran los que corresponda."""
        val = [p.q if p.q is not None else 0.0 for _, p in self.held]
        f, p = self.held[max(range(len(val)), key=lambda i: val[i])]
        lit = p.zones >= MIN_ZONES                   # sin luces no hay con que comparar: entran todos
        best = self.best if lit else 100
        if not lit:
            val = [0.0] * len(val)
        order = sorted(range(len(val)), key=lambda i: -val[i])
        sharp = [i for i in order if val[i] >= BLUR * float(np.median(val))]
        keep = sharp[:max(1, int(round(len(order) * best / 100.0)))]
        f, p = self.held[order[0]]
        st = Stack(f, self.mode, p)
        missed = 0
        self.seconds = 0.0
        for i in keep:
            if st.add(*self.held[i]):
                self.seconds += self.held[i][0].exposure_us / 1e6
            else:
                missed += 1
        self._early = (len(order) - len(sharp) + missed, len(sharp) - len(keep))
        base = self.total - len(self.held)              # los de la montura, antes o entre medio
        self.moved, self.poor = base + self._early[0], self._early[1]
        self.stack = st


class Stacker:
    """Recibe cuadros (feed, desde el hilo de red) y deja el resultado en `result`."""

    KEEP_MIN = 10            # al empezar de nuevo, lo anterior se entrega si tenia al menos estos

    def __init__(self, mode=ALIGN, best=100, enhance=False):
        self.mode = mode
        self.enhance = enhance   # realzar el detalle en lo que se muestra (detail)
        self.done = []           # pilas terminadas sin Detener: (Frame, usados, total, segundos, modo)
        self.raw = None          # como las de `done`, de lo mismo que muestra `result`, sin realzar
        self._se = self._last = None
        self.best = best         # se puede cambiar en marcha: vale para los cuadros que siguen
        self.result = None       # Frame con la imagen apilada (RAW16) y los datos del ultimo cuadro
        self.n = self.total = self.moved = self.poor = self.restarts = 0
        self.seconds = 0.0       # exposicion sumada
        self.note = ""
        self.blind = self.mount = False
        self._q = queue.Queue(maxsize=2)
        self._reset = False
        self._run = True
        self._t = threading.Thread(target=self._loop, name="livestack", daemon=True)
        self._t.start()

    def feed(self, frame, mount_moving=False):
        if self._run:
            try:
                self._q.put_nowait((frame, mount_moving))
            except queue.Full:
                pass                                   # no alcanza: se salta

    def restart(self, mode=None):
        if mode is not None:
            self.mode = mode
        self._reset = True

    def stop(self):
        """Termina y devuelve la pila final como las de `done`, o None si no llego a haber."""
        self._run = False
        self._t.join(5)
        return self._pack(self._se, self._last)

    @staticmethod
    def _pack(se, f):
        if se is None or f is None or not se.used:
            return None
        r = copy.copy(f)
        r.image, r.image_type = se.stack.image(), "RAW16"
        return r, se.used, se.total, se.seconds, se.mode

    def _loop(self):
        se, key, last = None, None, 0.0
        while self._run:
            try:
                f, moving = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                why = ""
                if se is not None and not self._reset:
                    if key != Stack.key_of(f):
                        why = "cambió la exposición, la ganancia o el tamaño: empecé de nuevo"
                    elif se.lost >= LOST_AFTER:
                        why = "la imagen cambió (se movió la cámara): empecé de nuevo"
                if se is None or self._reset or why:
                    if why:
                        self.restarts += 1
                    self.note = why
                    self._reset = False
                    if se is not None and se.used >= self.KEEP_MIN:
                        self.done.append(self._pack(se, self._last))
                    se, key, last = Session(self.mode, self.best), Stack.key_of(f), 0.0
                se.best = self.best
                self._se, self._last = se, f
                before = se.used, se.seconds
                se.add(f, moving)
                self.n, self.total, self.moved, self.poor = se.used, se.total, se.moved, se.poor
                self.seconds, self.mount = se.seconds, se.mount
                self.blind = se.stack is not None and se.stack.blind
                if se.used > 30:
                    self.note = ""
                now = time.monotonic()
                if se.stack is not None and (se.used, se.seconds) != before and now - last >= RESULT_EVERY_S:
                    last = now
                    raw = self._pack(se, f)
                    r = raw[0]
                    if self.enhance:
                        r = copy.copy(r)
                        r.image = detail(r.image)
                    if not self._reset and self._run:
                        self.raw, self.result = raw, r
            except Exception as e:  # noqa: BLE001 - p. ej. sin memoria: avisar, no morir
                self.note = "error al apilar: %s" % e
                se = None
