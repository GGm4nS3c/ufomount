"""Iconos de UFOMOUNT, dibujados por codigo (sin archivos de imagen ni Pillow).

Cada icono es una lista de figuras simples (lineas, circulos, arcos, poligonos,
rectangulos) en una grilla de 16x16; se rasteriza con suavizado a PNG y Tk lo
carga como PhotoImage. Asi el programa y el .exe no dependen de archivos aparte.

    img = icons.get(root, "search")             # para un boton
    icons.set_window_icon(root)                 # icono de la ventana
    python app/icons.py --ico app/ufomount.ico  # icono del .exe (PyInstaller --icon)
    python app/icons.py --preview iconos.png    # todos, ampliados, para revisarlos
"""

import base64
import math
import struct
import sys
import zlib

TEXT = "#E4E9ED"
MUTED = "#92A0AC"
ACC = "#64B5F6"
PAN = "#F08A2E"
TILT = "#64B5F6"
OK = "#7FC698"
ERR = "#E57373"
BG = "#14191F"
PANEL = "#232C34"

NAMES = ["search", "plug", "unplug", "direct", "fullscreen", "home", "refresh", "play", "stop",
         "close", "camera", "folder", "target", "go", "check", "undo", "zoom", "park", "power", "logo"]


def rgba(color, alpha=1.0):
    color = color.lstrip("#")
    return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16), alpha)


# ----------------------------------------------------------------------------
# Figuras: cada una sabe si un punto (x, y) cae dentro, y su caja
# ----------------------------------------------------------------------------

class Line:
    """Trazo recto de grosor `w` con puntas redondas."""

    def __init__(self, x1, y1, x2, y2, w, color):
        self.a, self.b, self.r, self.color = (x1, y1), (x2, y2), w / 2.0, color
        self.box = (min(x1, x2) - w, min(y1, y2) - w, max(x1, x2) + w, max(y1, y2) + w)

    def inside(self, x, y):
        (ax, ay), (bx, by) = self.a, self.b
        dx, dy = bx - ax, by - ay
        n = dx * dx + dy * dy
        t = 0.0 if n == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / n))
        px, py = ax + t * dx - x, ay + t * dy - y
        return px * px + py * py <= self.r * self.r


class Circle:
    """Disco; anillo si se da `w`. Con a0/a1 (grados, 0 = derecha, antihorario) es un arco,
    o un sector con pie=True."""

    def __init__(self, cx, cy, r, color, w=None, a0=None, a1=None, pie=False):
        self.c, self.rad, self.w, self.color = (cx, cy), r, w, color
        self.a0, self.a1, self.pie = a0, a1, pie
        e = r + (w or 0)
        self.box = (cx - e, cy - e, cx + e, cy + e)

    def inside(self, x, y):
        dx, dy = x - self.c[0], y - self.c[1]
        d = math.hypot(dx, dy)
        if self.w is None or self.pie:
            ok = d <= self.rad
        else:
            ok = abs(d - self.rad) <= self.w / 2.0
        if ok and self.a0 is not None:
            a = math.degrees(math.atan2(-dy, dx)) % 360
            ok = (a - self.a0) % 360 <= (self.a1 - self.a0) % 360
        return ok


class Poly:
    def __init__(self, pts, color):
        self.pts, self.color = pts, color
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.box = (min(xs), min(ys), max(xs), max(ys))

    def inside(self, x, y):
        c, pts = False, self.pts
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                c = not c
            j = i
        return c


class Rect:
    """Rectangulo con esquinas redondeadas `r`; con `w` es solo el borde."""

    def __init__(self, x1, y1, x2, y2, color, r=0.0, w=None):
        self.p, self.rad, self.w, self.color = (x1, y1, x2, y2), r, w, color
        self.box = (x1 - 1, y1 - 1, x2 + 1, y2 + 1)

    def inside(self, x, y):
        x1, y1, x2, y2 = self.p
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        hx, hy = (x2 - x1) / 2.0 - self.rad, (y2 - y1) / 2.0 - self.rad
        qx, qy = abs(x - cx) - hx, abs(y - cy) - hy
        d = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - self.rad
        return d <= 0 if self.w is None else -self.w <= d <= 0


# ----------------------------------------------------------------------------
# Rasterizado y PNG
# ----------------------------------------------------------------------------

def render(shapes, size, ss=4, grid=16.0):
    """RGBA (bytes) de size x size con suavizado (ss x ss muestras por pixel)."""
    k = grid / size
    out = bytearray(size * size * 4)
    sub = [(i + 0.5) / ss for i in range(ss)]
    n = ss * ss
    for py in range(size):
        for px in range(size):
            x0, y0 = px * k, py * k
            cand = [s for s in shapes if s.box[0] <= x0 + k and s.box[2] >= x0
                    and s.box[1] <= y0 + k and s.box[3] >= y0]
            if not cand:
                continue
            r = g = b = a = 0.0
            for sy in sub:
                for sx in sub:
                    x, y = x0 + sx * k, y0 + sy * k
                    cr = cg = cb = ca = 0.0              # color premultiplicado de esta muestra
                    for s in cand:
                        if s.inside(x, y):
                            sr, sg, sb, sa = s.color
                            cr = sr * sa + cr * (1 - sa)
                            cg = sg * sa + cg * (1 - sa)
                            cb = sb * sa + cb * (1 - sa)
                            ca = sa + ca * (1 - sa)
                    r, g, b, a = r + cr, g + cg, b + cb, a + ca
            if a > 0:
                i = (py * size + px) * 4
                out[i:i + 4] = bytes((min(255, int(r / a + 0.5)), min(255, int(g / a + 0.5)),
                                      min(255, int(b / a + 0.5)), min(255, int(255 * a / n + 0.5))))
    return bytes(out)


def _chunk(kind, data):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def png(rgba_bytes, width, height=None):
    height = height or width
    raw = b"".join(b"\0" + rgba_bytes[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b""))


# ----------------------------------------------------------------------------
# Los iconos (grilla 16x16)
# ----------------------------------------------------------------------------

W = 1.7   # grosor de trazo


def _plug(c):
    return [Line(6, 1.5, 6, 5, W, c), Line(10, 1.5, 10, 5, W, c),
            Rect(3.5, 5, 12.5, 9.5, c, r=1.2), Poly([(5, 9), (11, 9), (9.2, 12), (6.8, 12)], c),
            Line(8, 11.5, 8, 15, W, c)]


def _logo():
    """La montura vista desde arriba: recorrido de 270°, giro (naranja) e inclinacion (azul)."""
    return [Rect(0.3, 0.3, 15.7, 15.7, rgba(BG), r=3.4),
            Circle(8, 8.6, 5.6, rgba(PANEL), a0=-45, a1=225, pie=True),
            Circle(8, 8.6, 5.6, rgba(MUTED), w=1.0, a0=-45, a1=225),
            Line(8, 8.6, 4.6, 4.6, 1.9, rgba(PAN)), Poly([(3.0, 2.8), (6.0, 3.9), (3.9, 6.0)], rgba(PAN)),
            Line(8, 8.6, 12.6, 8.6, 1.9, rgba(TILT)), Poly([(14.4, 8.6), (11.9, 6.8), (11.9, 10.4)], rgba(TILT)),
            Circle(8, 8.6, 1.5, rgba(TEXT))]


def shapes(name, color=TEXT):
    c = rgba(color)
    if name == "search":
        return [Circle(6.5, 6.5, 4.4, c, w=W), Line(9.7, 9.7, 14.2, 14.2, 2.1, c)]
    if name == "plug":
        return _plug(c)
    if name == "unplug":
        return _plug(c) + [Line(2, 14.5, 14.5, 2, 1.5, rgba(ERR))]
    if name == "direct":       # PC y Raspberry unidos por un cable, sin nada en medio
        return [Rect(0.8, 4, 6.2, 9.5, c, r=0.8, w=1.4), Line(2.2, 12, 4.8, 12, 1.4, c),
                Line(3.5, 9.5, 3.5, 12, 1.4, c), Rect(10.5, 5.5, 15.2, 10.5, c, r=0.8, w=1.4),
                Line(6.2, 7.8, 10.5, 7.8, 1.4, rgba(ACC)), Circle(8.35, 7.8, 1.1, rgba(ACC))]
    if name == "fullscreen":
        return [Line(1.5, 1.5, 5.5, 1.5, W, c), Line(1.5, 1.5, 1.5, 5.5, W, c),
                Line(14.5, 1.5, 10.5, 1.5, W, c), Line(14.5, 1.5, 14.5, 5.5, W, c),
                Line(1.5, 14.5, 5.5, 14.5, W, c), Line(1.5, 14.5, 1.5, 10.5, W, c),
                Line(14.5, 14.5, 10.5, 14.5, W, c), Line(14.5, 14.5, 14.5, 10.5, W, c)]
    if name == "home":
        return [Poly([(8, 1.2), (15.3, 7.8), (13.4, 7.8), (8, 3.2), (2.6, 7.8), (0.7, 7.8)], c),
                Rect(3.4, 6.9, 12.6, 14.6, c, r=0.8, w=W), Rect(6.6, 9.8, 9.4, 14.6, c)]
    if name == "refresh":
        return [Circle(8, 8, 5.4, c, w=W, a0=110, a1=30),
                Poly([(9.8, 0.9), (14.6, 3.9), (9.6, 6.6)], c)]
    if name == "play":
        return [Poly([(4, 2), (13.5, 8), (4, 14)], rgba(OK))]
    if name == "stop":
        return [Rect(3.2, 3.2, 12.8, 12.8, rgba(ERR), r=1.4)]
    if name == "close":
        return [Line(3.5, 3.5, 12.5, 12.5, W, c), Line(12.5, 3.5, 3.5, 12.5, W, c)]
    if name == "camera":
        return [Rect(1, 4.2, 15, 13.8, c, r=1.6, w=W), Rect(5, 2.2, 9.8, 4.6, c, r=0.6),
                Circle(8, 9, 2.6, c, w=W)]
    if name == "folder":
        return [Poly([(1, 3), (6, 3), (7.6, 4.8), (15, 4.8), (15, 13.6), (1, 13.6)], c),
                Rect(2.6, 6.6, 13.4, 12.0, rgba(PANEL))]
    if name == "target":
        return [Circle(8, 8, 4.8, c, w=W), Circle(8, 8, 1.4, c),
                Line(8, 0.5, 8, 3.4, W, c), Line(8, 12.6, 8, 15.5, W, c),
                Line(0.5, 8, 3.4, 8, W, c), Line(12.6, 8, 15.5, 8, W, c)]
    if name == "go":
        return [Line(2, 8, 12, 8, W, c), Poly([(9, 3.6), (14.6, 8), (9, 12.4)], c)]
    if name == "check":
        return [Line(2.5, 8.5, 6.2, 12.2, 2.0, rgba(OK)), Line(6.2, 12.2, 13.8, 3.8, 2.0, rgba(OK))]
    if name == "undo":
        return [Circle(8.5, 9, 5.2, c, w=W, a0=-90, a1=130), Line(3, 14.2, 8.5, 14.2, W, c),
                Poly([(0.6, 6.3), (5.8, 3.2), (6.4, 9.2)], c)]
    if name == "zoom":         # lupa con un +: ampliar
        return [Circle(6.5, 6.5, 4.6, c, w=W), Line(9.9, 9.9, 14.4, 14.4, 2.3, c),
                Line(4.4, 6.5, 8.6, 6.5, 1.5, c), Line(6.5, 4.4, 6.5, 8.6, 1.5, c)]
    if name == "park":         # letrero de estacionamiento: aparcar la montura
        return [Rect(1.2, 1.2, 14.8, 14.8, c, r=2.2, w=1.4), Line(6, 4.2, 6, 12.4, 2.0, c),
                Circle(8.2, 6.9, 2.4, c, w=1.8, a0=-90, a1=90), Line(6, 4.5, 8.2, 4.5, 1.8, c),
                Line(6, 9.3, 8.2, 9.3, 1.8, c)]
    if name == "power":        # encender
        return [Circle(8, 8.8, 5.6, rgba(OK), w=1.9, a0=125, a1=55), Line(8, 1.4, 8, 7.8, 2.0, rgba(OK))]
    if name == "logo":
        return _logo()
    raise KeyError(name)


_PNG = {}


def png_data(name, color=TEXT, size=16):
    key = (name, color, size)
    if key not in _PNG:
        ss = 4 if size <= 32 else 3 if size <= 64 else 2
        _PNG[key] = png(render(shapes(name, color), size, ss=ss), size)
    return _PNG[key]


def get(widget, name, color=TEXT, size=16):
    """PhotoImage del icono para la ventana de `widget` (cada tk.Tk tiene sus propias imagenes)."""
    import tkinter as tk
    top = widget.winfo_toplevel()
    root = top._root() if hasattr(top, "_root") else top
    cache = root.__dict__.get("_ufo_icons")
    if cache is None:
        cache = root.__dict__["_ufo_icons"] = {}
        root.bind("<Destroy>", lambda e, r=root: e.widget is r and release(r), "+")
    key = (name, color, size)
    if key not in cache:
        cache[key] = tk.PhotoImage(master=root, data=base64.b64encode(png_data(name, color, size)),
                                   format="png")
    return cache[key]


def release(root):
    """Borra las imagenes al cerrar la ventana, en el hilo de Tk. Si las borrara el recolector
    de basura desde otro hilo (busqueda, camara), Tcl aborta el programa."""
    for img in (root.__dict__.pop("_ufo_icons", None) or {}).values():
        try:
            img.tk.call("image", "delete", img.name)
        except Exception:  # noqa: BLE001
            pass
        img.name = None              # su __del__ ya no llama a Tcl


def set_window_icon(root):
    """Icono de la ventana y de la barra de tareas (tambien para sus ventanas hijas)."""
    try:
        root.iconphoto(True, get(root, "logo", size=48), get(root, "logo", size=32),
                       get(root, "logo", size=16))
    except Exception:  # noqa: BLE001 - sin icono el programa funciona igual
        pass


def put(button, name, color=TEXT, only=False):
    """Pone el icono en un boton ya creado (ttk o tk): a la izquierda del texto, o solo."""
    try:
        img = get(button, name, color)
        if only:
            button.configure(image=img, text="", compound="image")
        else:
            button.configure(image=img, compound="left")
    except Exception:  # noqa: BLE001 - sin icono el boton funciona igual
        pass


def write_ico(path, sizes=(16, 24, 32, 48, 64, 128, 256)):
    """Archivo .ico con PNG adentro (Windows Vista en adelante)."""
    imgs = [png_data("logo", size=s) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(imgs))
    off = 6 + 16 * len(imgs)
    dirs = b""
    for s, data in zip(sizes, imgs):
        dirs += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), off)
        off += len(data)
    with open(path, "wb") as f:
        f.write(head + dirs + b"".join(imgs))


def preview(path, scale=3):
    """PNG con todos los iconos: arriba a tamano real, abajo ampliados."""
    big = 16 * scale
    cell = big + 14
    w, h = cell * len(NAMES), cell + 30
    r0, g0, b0, _ = rgba(PANEL)
    canvas = bytearray(bytes((r0, g0, b0, 255)) * (w * h))

    def blit(img, size, ox, oy):
        for y in range(size):
            for x in range(size):
                j = (y * size + x) * 4
                a = img[j + 3] / 255.0
                if a:
                    k = ((oy + y) * w + ox + x) * 4
                    for c in range(3):
                        canvas[k + c] = int(img[j + c] * a + canvas[k + c] * (1 - a))
    for i, n in enumerate(NAMES):
        blit(render(shapes(n), 16, ss=4), 16, i * cell + 7 + (big - 16) // 2, 7)
        blit(render(shapes(n), big, ss=4), big, i * cell + 7, 30)
    with open(path, "wb") as f:
        f.write(png(bytes(canvas), w, h))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--ico":
        write_ico(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "--preview":
        preview(sys.argv[2])
    else:
        print("uso: python app/icons.py --ico ARCHIVO.ico | --preview ARCHIVO.png")
