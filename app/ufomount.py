#!/usr/bin/env python3
"""UFOMOUNT: menu de inicio y modos de uso de la montura con la Raspberry.

Modos:
    Montura            solo el control PTZ: velocidades, posicion de los ejes
                       X e Y, ir a, limites del tilt y mando. (Aqui iran mapas,
                       calibracion al norte, etc.)
    Camara             solo la camara: vista en vivo y todos sus ajustes.
    Montura completa   camara y montura en una ventana, con los paneles a gusto
                       (la division se arrastra). Doble clic en la imagen =
                       pantalla completa: un panel chico muestra hacia donde
                       apunta la montura (con sus limites), la red, los FPS,
                       la exposicion, la ganancia y la velocidad; la montura se
                       sigue moviendo con las flechas o el mando. La lupa del
                       panel (o Z) muestra el centro ampliado. Esc o doble
                       clic para salir.

No modifica las interfaces existentes: usa scripts/ptz_gui.py y
asicam/pc/asicam_gui.py tal cual, cada una dentro de un contenedor de esta
ventana. La montura se maneja por la Raspberry (servidor asicam, PTZ en el
puerto 5000); el Arduino queda como respaldo con UfomountPTZ.exe.

Uso:
    python app/ufomount.py                       # menu de inicio
    python app/ufomount.py --mode full           # directo a un modo: ptz, cam, full
    python app/ufomount.py --mode full --fullscreen
    python app/ufomount.py --host 192.168.200.159
    python app/ufomount.py --simulate            # con un servidor simulado local
    python app/ufomount.py --simulate --selftest # prueba automatica y sale
"""

import argparse
import gc
import json
import math
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import tkinter as tk
import traceback
import zlib
from pathlib import Path
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for _sub in (("app",), ("scripts",), ("asicam", "pc")):
    _p = os.path.join(REPO, *_sub)
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asicam_gui as CAM  # noqa: E402
import direct_link  # noqa: E402
import icons  # noqa: E402
import ptz_gui as PTZ  # noqa: E402
import stacker  # noqa: E402

np = CAM.np
from asicam_client import discover  # noqa: E402

APP = "UFOMOUNT"
VERSION = "0.8.1"
CONFIG_PATH = Path.home() / ".ufomount_app.json"
PTZ_PORT = 5000
CAM_CTRL_PORT = 5300
HUD = "hud"   # etiqueta de lo que se dibuja sobre la imagen en pantalla completa

C_BG, C_PANEL, C_PANEL2 = CAM.C_BG, CAM.C_PANEL, CAM.C_PANEL2
C_TEXT, C_MUTED, C_LINE, C_ACC = CAM.C_TEXT, CAM.C_MUTED, CAM.C_LINE, CAM.C_ACC
C_OK, C_WARN, C_ERR = CAM.C_OK, CAM.C_WARN, CAM.C_ERR
C_X, C_Y = PTZ.C_X, PTZ.C_Y
C_HUD = "#0B0F13"

MODES = [
    ("ptz", "Montura",
     "Solo la montura (PTZ): velocidades, posición de los ejes X e Y, ir a, límites del tilt y mando."),
    ("cam", "Cámara",
     "Solo la cámara: vista en vivo, histograma, exposición, ganancia, formato, foto y video."),
    ("full", "Montura completa",
     "Cámara y montura juntas, con los paneles a gusto. Doble clic en la imagen: pantalla completa, "
     "y la montura se sigue moviendo."),
]
MODE_NAMES = {key: name for key, name, _ in MODES}

SAVE_PREFS = True


def load_cfg():
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def save_cfg(**values):
    if not SAVE_PREFS:
        return
    cfg = load_cfg()
    cfg.update(values)
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except OSError:
        pass


def no_save_prefs():
    """--simulate / --selftest: no tocar las preferencias guardadas del usuario."""
    global SAVE_PREFS
    SAVE_PREFS = False
    CAM.save_cfg = lambda cfg: None
    PTZ.save_cfg = lambda **values: None


def last_host():
    return CAM.load_cfg().get("host") or ""


def remember_host(host):
    """La Raspberry quedo en `host`: los tres modos parten de ahi."""
    if not SAVE_PREFS:
        return
    cfg = CAM.load_cfg()
    hosts = [h for h in cfg.get("hosts", []) if isinstance(h, str) and h != host]
    cfg["host"], cfg["hosts"] = host, ([host] + hosts)[:8]
    CAM.save_cfg(cfg)
    PTZ.save_cfg(port="%s:%d" % (host, PTZ_PORT))


def known_hints():
    """IPs donde ya se encontro o uso la Pi: Buscar recorre sus redes /24, asi la encuentra
    aunque este en otra subred (el broadcast no cruza routers) o haya cambiado de IP."""
    hints = [h for h in CAM.load_cfg().get("hosts", []) if isinstance(h, str) and h]
    hints += PTZ.ip_hints(PTZ.load_cfg().get("port", ""))
    return list(dict.fromkeys(hints))


def nets_of(hints):
    return sorted({h.split(":")[0].rsplit(".", 1)[0] + ".x" for h in PTZ.ip_hints(" ".join(hints))})


NOT_FOUND_HINT = ("no encontré la Raspberry. Si está en otra red, escribe una IP de esa red "
                  "(p. ej. 192.168.201.0) y pulsa Buscar")


def default_ptz_port(host=None):
    if host:
        return "%s:%d" % (host, PTZ_PORT)
    saved = PTZ.load_cfg().get("port", "")
    if PTZ.is_net_port(saved):
        return saved
    h = last_host()
    return "%s:%d" % (h, PTZ_PORT) if h else ""


def free_closed_windows():
    """Libera ya, en este hilo, las ventanas Tk que se cerraron.

    Una ventana cerrada queda en ciclos de referencias; si el recolector la libera mas tarde
    desde otro hilo (busqueda, camara), Tcl aborta el programa ("Tcl_AsyncDelete: async
    handler deleted by the wrong thread"). Cada ventana nueva (menu, modo) es otro Tk.
    """
    gc.collect()


def cancel_afters(root):
    """Cancela los temporizadores pendientes de una ventana que se va a cerrar.

    Las interfaces incrustadas se refrescan con after(); si quedan pendientes,
    Tcl los dispara igual cuando corre la ventana siguiente (mismo hilo) y
    avisa "invalid command name".
    """
    try:
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            # solo cancelar: el comando Python lo borra el widget al destruirse
            # (after_cancel() lo borraria antes y destroy() fallaria)
            root.tk.call("after", "cancel", job)
    except tk.TclError:
        pass


def style_root(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure("TButton", background=C_PANEL2, foreground=C_TEXT, borderwidth=0,
                 focuscolor=C_PANEL2, padding=5)
    st.map("TButton", background=[("active", C_LINE), ("disabled", C_PANEL)],
           foreground=[("disabled", C_MUTED)])
    st.configure("TCombobox", fieldbackground=C_PANEL2, background=C_PANEL2, foreground=C_TEXT,
                 arrowcolor=C_TEXT, bordercolor=C_LINE, lightcolor=C_PANEL2, darkcolor=C_PANEL2,
                 selectbackground=C_PANEL2, selectforeground=C_TEXT)
    root.option_add("*TCombobox*Listbox.background", C_PANEL2)
    root.option_add("*TCombobox*Listbox.foreground", C_TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", C_LINE)


# ----------------------------------------------------------------------------
# Conexion directa: sin router ni DHCP, el programa entrega las IP
# ----------------------------------------------------------------------------

DIRECT = direct_link.DirectLink()
DIRECT_TEXT = ("Para conectar la montura directo a este PC (o por un switch) cuando no hay un router que "
               "entregue IP. El programa le pone una IP a este puerto y le da otra a la Raspberry. "
               "No hay que cambiar nada en ella.\n\n"
               "Windows pedirá permiso de administrador. Al detener, o al cerrar UFOMOUNT, "
               "el puerto queda como estaba.")


class DirectDialog:
    """Ventana de la conexion directa; `on_found(ip)` al contestar la Raspberry."""

    open_one = None

    def __init__(self, root, on_found=None, link=None):
        self.link = link or DIRECT
        self.on_found = on_found
        self.adapters = []
        self._scan = {}              # respuesta del hilo que mira los puertos
        self._probe = {}             # respuesta del hilo que busca la Raspberry
        self._shown = None
        self._announced = None
        self._ready_t = None
        t = self.win = tk.Toplevel(root, bg=C_BG)
        t.title("Conexión directa (sin router)")
        t.geometry("600x430+%d+%d" % (max(0, root.winfo_rootx() + (root.winfo_width() - 600) // 2),
                                      max(0, root.winfo_rooty() + (root.winfo_height() - 430) // 3)))
        t.minsize(520, 380)
        t.transient(root)
        st = ttk.Style(root)         # solo aqui: la lista de solo lectura sale clara con clam
        st.map("Direct.TCombobox", fieldbackground=[("disabled", C_PANEL), ("readonly", C_PANEL2)],
               foreground=[("disabled", C_MUTED), ("readonly", C_TEXT)],
               selectbackground=[("readonly", C_PANEL2)], selectforeground=[("readonly", C_TEXT)])
        tk.Label(t, text="Conexión directa (sin router)", bg=C_BG, fg=C_TEXT,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(t, text=DIRECT_TEXT, bg=C_BG, fg=C_MUTED, justify="left", wraplength=560).pack(
            anchor="w", padx=18)
        row = tk.Frame(t, bg=C_BG)
        row.pack(fill="x", padx=18, pady=(12, 4))
        tk.Label(row, text="Puerto Ethernet:", bg=C_BG, fg=C_MUTED).pack(side="left")
        self.adapter_var = tk.StringVar()
        self.adapter_cb = ttk.Combobox(row, textvariable=self.adapter_var, state="readonly", width=44,
                                       style="Direct.TCombobox")
        self.adapter_cb.pack(side="left", padx=6, fill="x", expand=True)
        self.rescan_btn = ttk.Button(row, text="↻", width=3, command=self.scan)
        icons.put(self.rescan_btn, "refresh", only=True)
        self.rescan_btn.pack(side="left")
        # la barra antes que el registro: asi no queda fuera si la ventana es chica
        bar = tk.Frame(t, bg=C_BG)
        bar.pack(fill="x", side="bottom", padx=18, pady=(2, 14))
        self.go_btn = ttk.Button(bar, text="Activar", command=self.toggle)
        self.go_btn.pack(side="left")
        icons.put(self.go_btn, "play")
        close = ttk.Button(bar, text="Cerrar", command=self.close)
        close.pack(side="right")
        icons.put(close, "close")
        self.note = tk.Label(bar, text="", bg=C_BG, fg=C_MUTED, justify="left", wraplength=380)
        self.note.pack(side="left", padx=10)
        self.log = tk.Text(t, height=6, bg=C_PANEL, fg=C_TEXT, bd=0, highlightthickness=0, wrap="word",
                           padx=8, pady=6, state="disabled", takefocus=0)
        self.log.pack(fill="both", expand=True, padx=18, pady=6)
        t.protocol("WM_DELETE_WINDOW", self.close)
        t.bind("<Escape>", self._escape)
        DirectDialog.open_one = self
        self.scan()
        self._tick()

    @classmethod
    def show(cls, root, on_found=None):
        d = cls.open_one
        if d is not None and d.alive():
            d.win.lift()
            return d
        return cls(root, on_found)

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def _escape(self, _e):
        self.close()
        return "break"

    def close(self):
        """Solo cierra la ventana: la conexion directa sigue hasta Detener o salir."""
        DirectDialog.open_one = None
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def scan(self):
        if self.link.active:
            return
        self.rescan_btn.configure(state="disabled")
        self.adapter_var.set("buscando puertos…")
        box = self._scan = {}

        def work():
            try:
                box["res"] = [a for a in direct_link.all_adapters() if direct_link.is_wired(a)]
            except Exception as e:  # noqa: BLE001
                box["res"] = e
        threading.Thread(target=work, daemon=True).start()

    def _scanned(self, res):
        self.rescan_btn.configure(state="normal")
        if isinstance(res, Exception):
            self.adapter_var.set("no pude leer los puertos: %s" % res)
            return
        self.adapters = sorted(res, key=lambda a: bool(direct_link.problem(a)))
        names = []
        for a in self.adapters:
            names.append("%s — %s" % (a["name"], direct_link.problem(a) or "listo"))
        self.adapter_cb.configure(values=names)
        if names:
            self.adapter_cb.current(0)
        else:
            self.adapter_var.set("este PC no tiene un puerto Ethernet")

    def selected(self):
        i = self.adapter_cb.current()
        return self.adapters[i] if 0 <= i < len(self.adapters) else None

    def toggle(self):
        if self.link.active:
            self.link.stop()
            return
        a = self.selected()
        if a is None:
            return
        why = direct_link.problem(a)
        if why:
            self.note.configure(text="%s: %s" % (a["name"], why), fg=C_WARN)
            return
        self.note.configure(text="", fg=C_MUTED)
        self._announced = self._ready_t = None
        self._probe = {}
        self.link.start(a["index"])

    def _tick(self):
        if not self.alive():
            return
        if "res" in self._scan:
            res, self._scan = self._scan["res"], {}
            self._scanned(res)
        if self.link.state == "ready":
            self._look_for_mount()
        if self.go_btn.cget("text") != ("Detener" if self.link.active else "Activar"):
            self.go_btn.configure(text="Detener" if self.link.active else "Activar")
            icons.put(self.go_btn, "stop" if self.link.active else "play")
        self.adapter_cb.configure(state="disabled" if self.link.active else "readonly")
        lines = "\n".join(self.link.lines)
        if lines != self._shown:
            self._shown = lines
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", lines)
            self.log.see("end")
            self.log.configure(state="disabled")
        self.win.after(300, self._tick)

    def _look_for_mount(self):
        """Cuando la montura ya tiene IP y su servidor contesta, avisa una vez."""
        lk = self.link
        if self._ready_t is None:
            self._ready_t = time.monotonic()
        if self._announced:
            return
        if "ip" in self._probe:
            ip, self._probe = self._probe["ip"], {}
            if ip:
                self._announced = ip
                remember_host(ip)
                lk._line("la Raspberry contesta en %s: lista para conectar" % ip)
                self.note.configure(text="Raspberry en %s" % ip, fg=C_OK)
                if self.on_found is not None:
                    self.on_found(ip)
        elif not self._probe and lk.mounts:
            box = self._probe = {"busy": True}

            def work():
                ip = lk.reachable()
                if not ip:
                    time.sleep(1.0)
                box["ip"] = ip
            threading.Thread(target=work, daemon=True).start()
        elif not lk.mounts and time.monotonic() - self._ready_t > 45:
            self.note.configure(text="si no aparece, desconecta y conecta el cable de la montura", fg=C_WARN)


# ----------------------------------------------------------------------------
# Contenedor para las interfaces existentes
# ----------------------------------------------------------------------------

class Embed(tk.Frame):
    """Hace de ventana para una interfaz escrita para Tk().

    Las interfaces existentes llaman a title(), geometry(), protocol()... de
    su "root" y le ponen el teclado. Aqui esas llamadas no hacen nada y el
    teclado se engancha a la ventana real, sumandose sin pisar otros enlaces.
    """

    KEY_EVENTS = ("<KeyPress>", "<KeyRelease>", "<FocusOut>")

    def title(self, *args):
        return ""

    def geometry(self, *args):
        return ""

    def minsize(self, *args):
        return None

    def protocol(self, *args):
        return ""

    def bind(self, sequence=None, func=None, add=None):
        if sequence in self.KEY_EVENTS and func is not None:
            return self.winfo_toplevel().bind(sequence, func, "+")
        return super().bind(sequence, func, add)

    def top_bar(self):
        """Barra superior de la interfaz incrustada (fila 0 de su grilla), o None."""
        row0 = self.grid_slaves(row=0)
        return row0[0] if row0 else None


# ----------------------------------------------------------------------------
# Exposicion clara: valores redondos, con su unidad
# ----------------------------------------------------------------------------

# 1, 1.2, 1.5, 2... por cada decada, en us: cada paso es ~25 % mas de luz
EXP_STEPS = [m * 10 ** d // 10 for d in range(1, 8) for m in (10, 12, 15, 20, 25, 30, 40, 50, 60, 80)]
EXP_STEPS = [32] + [us for us in EXP_STEPS if 32 < us < 10000000] + [10000000]


def fmt_exp(us):
    """Texto corto: "250 µs", "63.9 ms", "640 ms", "1.23 s" (nunca 1234.322)."""
    if us < 1000:
        return "%d µs" % us
    v, unit = (us / 1e6, "s") if us >= 999500 else (us / 1e3, "ms")
    txt = "%.*f" % (2 if v < 10 else 1 if v < 100 else 0, v)
    return "%s %s" % (txt.rstrip("0").rstrip(".") if "." in txt else txt, unit)


def parse_exp(text):
    """us desde lo escrito: "250us", "20 ms", "1,5 s", "1/30"; sin unidad son ms. None si no."""
    m = re.match(r"^\s*(\d+(?:[.,]\d*)?|[.,]\d+)\s*(?:/\s*(\d+(?:[.,]\d*)?))?\s*(µs|μs|us|ms|s|seg)?\s*$",
                 text.lower())
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    if m.group(2):
        den = float(m.group(2).replace(",", "."))
        if den == 0:
            return None
        v /= den
    unit = m.group(3) or ("s" if m.group(2) else "ms")      # 1/30 es de segundo, como en fotografia
    return int(round(v * {"ms": 1e3, "s": 1e6, "seg": 1e6}.get(unit, 1)))


STACK_MODES = [("Estrellas (alinea)", stacker.ALIGN), ("Paisaje (quieto)", stacker.STILL),
               ("Trazas (máximo)", stacker.TRAILS)]
STACK_BEST = (100, 90, 80, 70, 60, 50, 40, 30, 20)


def gray_png(a):
    """PNG de 8 bits en grises (bytes)."""
    h, w = a.shape

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = np.zeros((h, w + 1), np.uint8)              # cada fila empieza con el filtro 0
    rows[:, 1:] = a
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows.tobytes(), 4)) + chunk(b"IEND", b""))


def fmt_secs(s):
    return "%d min %02d s" % (s // 60, s % 60) if s >= 60 else "%.3g s" % s


class PiCam(CAM.AsiCamGui):
    """La interfaz de la camara de siempre, con la exposicion en pasos redondos, el aviso de
    la toma en curso sobre la imagen y el Live Stack."""

    EXPO_MIN_S = 0.4         # con exposiciones mas cortas la imagen ya se ve moverse sola
    EXPO_MS = 80
    STACK_SAVE_MIN = 3       # con menos imagenes no vale la pena guardar al detener

    _exp_text = ""

    def __init__(self, root, **kw):
        self.stack = None            # stacker.Stacker mientras se apila
        self._hooked = None          # conexion a la que ya se engancho
        self._rx_t = 0.0             # llegada del ultimo cuadro (o cambio de exposicion)
        self._rx_n = self._rx_seen = 0
        self._ready_t = 0.0          # hasta cuando mostrar "cuadro listo"
        self._toast = ("", C_OK, 0.0)
        self._exp_was = None
        self.mount_moving = None     # funcion -> True si la montura se mueve (la pone la ventana)
        self._moved_t = 0.0          # ultima vez que se la vio moverse
        self.expo_text = ""          # lo que dice el aviso (tambien para la autoprueba)
        super().__init__(root, **kw)
        self._build_stack_ui()
        c = self.canvas
        self._expo = {"box": c.create_rectangle(0, 0, 0, 0, fill=C_HUD, outline=C_LINE, tags="expo", state="hidden"),
                      "bar": c.create_rectangle(0, 0, 0, 0, fill=C_ACC, outline="", tags="expo", state="hidden"),
                      "text": c.create_text(0, 0, text="", fill=C_TEXT, font=("Segoe UI", 10), anchor="nw",
                                            tags="expo", state="hidden")}
        self.root.after(self.EXPO_MS, self._expo_tick)
        e = self.exp_entry
        for w in e.master.winfo_children():        # la unidad ahora va dentro del campo
            if isinstance(w, tk.Label) and w.cget("text") == "ms":
                w.pack_forget()
        self.exp_btns = []
        for text, step in (("−", -1), ("+", 1)):
            b = tk.Button(e.master, text=text, width=3, bd=0, bg=C_PANEL2, fg=C_TEXT, takefocus=0,
                          activebackground=C_LINE, activeforeground=C_TEXT, disabledforeground=C_LINE,
                          font=("Segoe UI", 10, "bold"), repeatdelay=400, repeatinterval=150,
                          command=lambda s=step: self.exp_step(s))
            b.pack(side="left", padx=(4, 0), after=self.exp_btns[-1] if self.exp_btns else e)
            self.exp_btns.append(b)
        for w in (e, self.exp_scale):
            w.bind("<MouseWheel>", self._exp_wheel)
        self._sync_exp_btns()

    # ------------------------------------------------------------- Live Stack
    def _build_stack_ui(self):
        p = self.rec_lbl.master
        head = next(w for w in p.winfo_children() if isinstance(w, ttk.Label) and w.cget("text") == "CAPTURA")
        ttk.Label(p, text="LIVE STACK", style="Head.TLabel").pack(anchor="w", pady=(12, 4), before=head)
        f = tk.Frame(p, bg=C_PANEL)
        f.pack(fill="x", pady=2, before=head)
        keep = load_cfg()
        mode = next((name for name, k in STACK_MODES if k == keep.get("stack_mode")), STACK_MODES[0][0])
        self.stack_mode = tk.StringVar(value=mode)
        cb = ttk.Combobox(f, textvariable=self.stack_mode, values=[x[0] for x in STACK_MODES], width=19,
                          state="readonly")
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._mode_changed())
        self.stack_btn = tk.Button(f, text="Iniciar", bg=C_PANEL2, fg=C_TEXT, bd=0, padx=8, pady=4, takefocus=0,
                                   activebackground=C_LINE, activeforeground=C_TEXT, command=self.toggle_stack)
        self.stack_btn.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self.stack_new = tk.Button(f, text="De cero", bg=C_PANEL2, fg=C_TEXT, bd=0, padx=8, pady=4, takefocus=0,
                                   activebackground=C_LINE, activeforeground=C_TEXT, disabledforeground=C_LINE,
                                   state="disabled", command=lambda: self.stack and self.stack.restart())
        self.stack_new.pack(side="left", padx=(4, 0))
        f = tk.Frame(p, bg=C_PANEL)
        f.pack(fill="x", pady=2, before=head)
        tk.Label(f, text="Usar las mejores", bg=C_PANEL, fg=C_MUTED).pack(side="left")
        best = load_cfg().get("stack_best", 80)
        self.stack_best = tk.StringVar(value="%d %%" % (best if best in STACK_BEST else 80))
        self.stack_best_cb = ttk.Combobox(f, textvariable=self.stack_best, values=["%d %%" % x for x in STACK_BEST],
                                          width=6, state="readonly")
        self.stack_best_cb.pack(side="left", padx=6)
        self.stack_best_cb.bind("<<ComboboxSelected>>", lambda e: self._best_changed())
        tk.Label(f, text="de las imágenes", bg=C_PANEL, fg=C_MUTED).pack(side="left")
        f = tk.Frame(p, bg=C_PANEL)
        f.pack(fill="x", pady=2, before=head)
        self.stack_detail = tk.BooleanVar(value=bool(keep.get("stack_detail", self._stack_key() == stacker.STILL)))
        ttk.Checkbutton(f, text="Realzar detalle tenue", variable=self.stack_detail,
                        command=self._detail_changed).pack(side="left")
        tk.Button(f, text="Ver carpeta", bg=C_PANEL2, fg=C_TEXT, bd=0, padx=8, pady=3, takefocus=0,
                  activebackground=C_LINE, activeforeground=C_TEXT, command=self.open_folder).pack(side="right")
        self.stack_lbl = tk.Label(p, text="", bg=C_PANEL, fg=C_MUTED, anchor="w", justify="left", wraplength=310)
        self.stack_lbl.pack(fill="x", before=head)

    def _stack_key(self):
        return next((k for name, k in STACK_MODES if name == self.stack_mode.get()), stacker.ALIGN)

    def _best(self):
        return int(self.stack_best.get().split()[0])

    def _mode_changed(self):
        key = self._stack_key()
        self.stack_detail.set(key == stacker.STILL)    # en paisaje ayuda mucho; en el cielo sube el ruido
        self._detail_changed()
        save_cfg(stack_mode=key)
        if self.stack is not None:
            self.stack.restart(key)

    def _detail_changed(self):
        save_cfg(stack_detail=bool(self.stack_detail.get()))
        if self.stack is not None:
            self.stack.enhance = bool(self.stack_detail.get())

    def _best_changed(self):
        save_cfg(stack_best=self._best())
        if self.stack is not None:
            self.stack.best = self._best()          # vale desde el proximo cuadro
            self.message("Desde ahora usa las mejores: %s. Para aplicarlo a todo, De cero."
                         % self.stack_best.get(), C_MUTED)

    def toggle_stack(self):
        if self.stack is not None:
            self.stop_stack()
            return
        if self.cam is None:
            self.message("Conecta la cámara para usar Live Stack.", C_WARN)
            return
        self.stack = stacker.Stacker(self._stack_key(), self._best(), bool(self.stack_detail.get()))
        self.stack_btn.configure(text="Detener", bg=CAM.C_REC)
        self.stack_new.configure(state="normal")
        self.message("Live Stack en marcha. Al detener se guarda solo; Foto guarda lo que va.", C_MUTED)

    def stop_stack(self):
        st, self.stack = self.stack, None
        if st is None:
            return
        last = st.stop()
        for pack in st.done + ([last] if last is not None and last[1] >= self.STACK_SAVE_MIN else []):
            self._save_stack(pack)
        self.stack_btn.configure(text="Iniciar", bg=C_PANEL2)
        self.stack_new.configure(state="disabled")
        self.stack_lbl.configure(text="")

    def _stack_info(self):
        st = self.stack
        if st is None:
            return ""
        if st.mount:
            return "Live Stack: en pausa, la montura se mueve"
        if not st.n:
            return "Live Stack: esperando cuadros"
        return "Live Stack: %d de %d · %s" % (st.n, st.total, fmt_secs(st.seconds))

    def _hook(self, cam):
        """Se engancha a cada conexion: cuenta los cuadros, alimenta el Live Stack y hace que la
        vista (y el zoom) muestren el resultado."""
        self._hooked = cam
        live = cam.latest

        def on_frame(f):                      # hilo de red
            self._rx_t = time.monotonic()
            self._rx_n += 1
            st = self.stack
            if st is not None:             # ¿se movio la montura mientras se tomaba este cuadro?
                st.feed(f, self._rx_t - self._moved_t < f.exposure_us / 1e6 + 0.5)

        def latest():
            st = self.stack
            return (st.result if st is not None else None) or live()
        cam.on_frame(on_frame)
        cam.latest = latest
        self._rx_t = time.monotonic()

    def _save_stack(self, pack):
        """Guarda una pila: PNG como se ve (para mirar y compartir) y FITS con el promedio real
        de 16 bits (para medir o procesar). Devuelve la ruta del FITS, o None."""
        f, used, total, secs, mode = pack
        try:
            path = self._out_path("fits")
            path = path.with_name(path.name.replace("asicam_", "livestack_", 1))
            CAM.save_fits(str(path), f, {
                "INSTRUME": (self.info or {}).get("camera", {}).get("name", ""), "NCOMBINE": used,
                "NFRAMES": total, "BESTPCT": self._best(), "TOTALEXP": float(secs), "STACKMOD": mode})
            if self.stack_detail.get():
                view = stacker.detail(f.image) >> 8
            else:
                a = f.image.astype(np.float32)
                lo, hi = np.percentile(a[::4, ::4], (0.5, 99.8))
                view = np.clip((a - lo) * (255.0 / max(float(hi - lo), 1.0)), 0, 255)
            path.with_suffix(".png").write_bytes(gray_png(view.astype(np.uint8)))
        except OSError as e:
            self.message("No pude guardar el Live Stack: %s" % e, C_ERR)
            return None
        self.message("Live Stack de %d imágenes guardado: %s (.png y .fits)" % (used, path.with_suffix("")), C_OK)
        self._toast = ("Live Stack guardado", C_OK, time.monotonic() + 3)
        self._save_prefs()
        return path

    def snapshot(self):
        raw = self.stack.raw if self.stack is not None else None
        if raw is not None:
            return self._save_stack(raw)
        path = super().snapshot()
        if path is not None:
            self._toast = ("Foto guardada", C_OK, time.monotonic() + 2)
        return path

    def open_folder(self):
        d = Path(self.folder.get() or CAM.DEFAULT_FOLDER)
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))
        except (OSError, AttributeError) as e:
            self.message("No pude abrir la carpeta %s: %s" % (d, e), C_ERR)

    def disconnect(self):
        self.stop_stack()
        super().disconnect()

    def on_close(self):
        self.stop_stack()
        super().on_close()

    # ------------------------------------------------- aviso de la toma en curso
    def _expo_state(self):
        """(texto, color, avance 0..1 o None) del cuadro que se esta tomando."""
        now = time.monotonic()
        text, color, until = self._toast
        if now < until:
            return text, color, None
        f = self._shown
        us = f.exposure_us if self.exp_auto.get() and f is not None else self.settings.get("exposure_us", 10000)
        if us != self._exp_was:                # exposicion nueva: la toma empieza otra vez
            self._exp_was, self._rx_t, self._rx_seen = us, now, self._rx_n
        exp, t = us / 1e6, now - self._rx_t
        if self._rx_n != self._rx_seen:
            self._rx_seen, self._ready_t = self._rx_n, now + min(0.4, exp * 0.3)
        if t > max(3.0, 2 * exp + 2):
            st = self._server_status.get("state")
            why = "la cámara no responde" if st == "error" else "la Raspberry lo reintenta sola"
            return "Sin cuadros hace %d s: %s" % (t, why), C_WARN, None
        if exp < self.EXPO_MIN_S:
            return "", C_TEXT, None
        if now < self._ready_t:
            return "✓ Cuadro listo", C_OK, 1.0
        if t < exp:
            return "Tomando cuadro  %.1f / %s" % (t, fmt_exp(us)), C_TEXT, t / exp
        return "Leyendo el cuadro…", C_TEXT, 1.0

    def _expo_tick(self):
        c, x = self.canvas, self._expo
        try:
            cam = self.cam
            if cam is not self._hooked and cam is not None:
                self._hook(cam)
            text, color, part = self._expo_state() if cam is not None else ("", C_TEXT, None)
            info = self._stack_info() if cam is not None else ""
            st = self.stack
            # la montura: por su propio canal (modo completo) y por el estado del servidor
            server = (self._server_status.get("ptz") or {}).get("moving")
            if server or (self.mount_moving is not None and self.mount_moving()):
                self._moved_t = time.monotonic()
            while st is not None and st.done:          # empezo de nuevo: lo anterior no se pierde
                self._save_stack(st.done.pop(0))
            if st is not None:
                gone = [t for n, t in ((st.moved, "%d con movimiento" % st.moved),
                                       (st.poor, "%d de menor calidad" % st.poor)) if n]
                if gone:
                    info_panel = info + "\nDescartadas: " + ", ".join(gone)
                else:
                    info_panel = info
                note = st.note or ("no veo luces ni estrellas: se suman sin alinear"
                                   if st.blind and st.mode == stacker.ALIGN else "")
                self.stack_lbl.configure(text=info_panel + ("\n" + note if note else ""), fg=C_WARN if note else C_MUTED)
            self.expo_text = "\n".join(s for s in (text, info) if s)
            if not self.expo_text:
                c.itemconfigure("expo", state="hidden")
            else:
                c.itemconfigure(x["text"], text=self.expo_text, fill=color, state="normal")
                c.coords(x["text"], 0, 0)
                bb = c.bbox(x["text"])
                w, h = max(190, bb[2] - bb[0]) + 20, bb[3] - bb[1] + 14
                x1, y1 = c.winfo_width() - 14, c.winfo_height() - 14
                c.coords(x["text"], x1 - w + 10, y1 - h + 6)
                c.coords(x["box"], x1 - w, y1 - h, x1, y1)
                c.itemconfigure(x["box"], state="normal")
                c.coords(x["bar"], x1 - w, y1 - 3, x1 - w + w * (part or 0), y1)
                c.itemconfigure(x["bar"], state="normal" if part else "hidden", fill=color if part == 1.0 else C_ACC)
                for k in ("box", "bar", "text"):
                    c.tag_raise(x[k])
        except tk.TclError:
            return
        self.root.after(self.EXPO_MS, self._expo_tick)

    # ---------------------------------------------------------------- exposicion
    def _wanted_exp(self):
        return self._pending.get("exposure_us", self.settings.get("exposure_us", 10000))

    def exp_step(self, step):
        """Un paso mas o menos, pasando de un rango al otro si hace falta."""
        if self.cam is None or self.exp_auto.get():
            return
        lo, hi = self._exp_limits()
        us = self._wanted_exp()
        steps = [v for v in EXP_STEPS if lo <= v <= hi and (v > us if step > 0 else v < us)]
        if steps:
            self._put_exp(steps[0] if step > 0 else steps[-1])

    def _exp_wheel(self, e):
        self.exp_step(1 if e.delta > 0 else -1)
        return "break"

    def _put_exp(self, us):
        self._show_exposure(us)
        if us != self._wanted_exp():
            self.queue_set(exposure_us=us)

    def _show_text(self, us):
        self._exp_text = fmt_exp(us)
        self.exp_var.set(self._exp_text)

    def _show_exposure(self, us, move_range=True):
        super()._show_exposure(us, move_range)
        self._show_text(us)

    def _exp_typed(self):
        if self._updating or self.cam is None or self.exp_auto.get() or self.exp_var.get() == self._exp_text:
            return                       # no se escribio nada: no redondear lo que hay
        us = parse_exp(self.exp_var.get())
        if us is None:
            self._show_exposure(self._wanted_exp())
            return
        lo, hi = self._exp_limits()
        self._put_exp(max(lo, min(hi, us)))

    def _exp_slid(self, pos):
        if self._updating or self.cam is None:
            return
        ranges = CAM.EXP_RANGES
        _, lo, hi = next((x for x in ranges if x[0] == self.exp_range.get()), ranges[1])
        raw = lo * (hi / lo) ** (float(pos) / 1000.0)
        lo2, hi2 = self._exp_limits()
        us = min((v for v in EXP_STEPS if max(lo, lo2) <= v <= min(hi, hi2)), key=lambda v: abs(math.log(v / raw)))
        self._show_text(us)
        if us != self._wanted_exp():
            self.queue_set(exposure_us=us)

    def _apply_auto_states(self):
        super()._apply_auto_states()
        self._sync_exp_btns()

    def _sync_exp_btns(self):
        for b in getattr(self, "exp_btns", ()):
            b.configure(state="disabled" if self.exp_auto.get() else "normal")


CAM.fmt_exp = fmt_exp            # la linea de datos sobre la imagen, igual de corta

PARK_RE = re.compile(r" park=(\w+)")
PARK_TEXT = {"no": ("Aparcar", "park"), "aparcando": ("Aparcando…", "park"),
             "aparcada": ("Encender", "power"), "encendiendo": ("Encendiendo…", "power")}


class PiPtz(PTZ.PtzGui):
    """La interfaz PTZ de siempre, solo por red: la montura es la Raspberry.

    Suma el boton Aparcar / Encender (la Raspberry hace la secuencia sola):
    aparcar = X al centro, Y a +90 (cielo) y soltar los servos, con la camara
    apoyada sobre la PTZ; encender = Y a 0 (horizonte). Aparcada, no se mueve
    con las flechas ni el mando hasta Encender.
    """

    park_state = None        # "no", "aparcando", "aparcada", "encendiendo"; None = sin dato
    _park_warn_t = 0.0
    _park_sent = 0.0         # time.time() del ultimo PARK/UNPARK (el STATUS tarda en reflejarlo)

    def _build_ui(self, port):
        super()._build_ui(port)
        center = self._find_button(self.root, "Centrar")
        row = tk.Frame(center.master.master, bg=PTZ.C_PANEL)
        row.pack(fill="x", pady=(0, 4), after=center.master)
        self.park_btn = ttk.Button(row, text="Aparcar", command=self.park_toggle)
        self.park_btn.pack(fill="x")
        self.park_btn._ufo_icon = None
        self._show_park()

    @classmethod
    def _find_button(cls, w, text):
        for child in w.winfo_children():
            if isinstance(child, ttk.Button) and str(child.cget("text")) == text:
                return child
            found = cls._find_button(child, text)
            if found is not None:
                return found
        return None

    def _show_park(self):
        st = self.park_state
        text, icon = PARK_TEXT.get(st, ("Aparcar", "park"))
        ok = self.link.connected and st in ("no", "aparcada")
        try:
            if str(self.park_btn.cget("text")) != text:
                self.park_btn.configure(text=text)
            if self.park_btn._ufo_icon != icon:
                icons.put(self.park_btn, icon)
                self.park_btn._ufo_icon = icon
            self.park_btn.configure(state="normal" if ok else "disabled")
        except tk.TclError:
            pass

    def park_toggle(self):
        st = self.park_state
        if not self.link.connected:
            self.log_line("no conectado", "warn")
        elif st == "aparcada":
            if self.send("UNPARK"):
                self.log_line("encendiendo: Y a 0° (horizonte) a 15 °/s", "info")
                self.park_state = "encendiendo"
                self._park_sent = time.time()
        elif st == "no":
            self.stop_all()
            if self.send("PARK"):
                self.log_line("aparcando: X al centro, luego Y a +90° (cielo) a 15 °/s y se sueltan "
                              "los servos. STOP lo cancela", "info")
                self.park_state = "aparcando"
                self._park_sent = time.time()
        self._show_park()

    def parked(self):
        """True si la montura esta aparcada o en camino: no se mueve a mano."""
        return self.park_state in ("aparcando", "aparcada", "encendiendo")

    def _park_block(self):
        if not self.parked():
            return False
        if time.monotonic() - self._park_warn_t > 3:
            self._park_warn_t = time.monotonic()
            self.log_line("la montura está aparcada: pulsa Encender" if self.park_state == "aparcada"
                          else "espera a que termine de %s (STOP lo cancela)" % (
                              "aparcar" if self.park_state == "aparcando" else "encender"), "warn")
        return True

    def jog_start(self, axis, direction, src):
        if self._park_block():
            return
        super().jog_start(axis, direction, src)

    def _goto_pair(self, x_us, y_us):
        if self._park_block():
            return
        super()._goto_pair(x_us, y_us)

    def _pad_drive(self, axis, s):
        if s != 0.0 and self.parked():
            self._park_block()
            self._pad_release(axis)
            return
        super()._pad_drive(axis, s)

    def _apply_status(self, m):
        super()._apply_status(m)
        pm = PARK_RE.search(m.string)
        st = pm.group(1) if pm else None          # el Arduino no sabe aparcar
        if time.time() - self._park_sent < PTZ.CMD_SETTLE_S:
            st = self.park_state                  # STATUS de antes del PARK/UNPARK
        if st != self.park_state:
            if st == "aparcada" and self.park_state is None:
                self.log_line("la montura está aparcada: pulsa Encender para usarla", "warn")
            elif st == "aparcada":
                self.log_line("aparcada: servos sueltos, la cámara apoyada. Ya se puede apagar", "info")
            elif st == "no" and self.park_state == "encendiendo":
                self.log_line("encendida: mirando al horizonte", "info")
            self.park_state = st
        self._show_park()

    # Al salir no se manda STOP: pararia lo que mueve otro usuario (el telefono, otro PC) y
    # cancelaria un aparcado en curso. Al cerrarse la conexion, la Raspberry para lo que
    # estaba moviendo este programa y nada mas.
    def toggle_conn(self):
        if self.link.connected:
            self.disconnect("desconectado por el usuario")
        else:
            super().toggle_conn()

    def _on_close(self):
        self._pending_y = None
        self.link.close()
        self.root.destroy()

    def disconnect(self, reason):
        super().disconnect(reason)
        self.park_state = None
        self._show_park()

    def _ports(self):
        ports = []
        saved = PTZ.load_cfg().get("port", "")
        if PTZ.is_net_port(saved):
            ports.append(saved)
        host = last_host()
        if host and "%s:%d" % (host, PTZ_PORT) not in ports:
            ports.append("%s:%d" % (host, PTZ_PORT))
        return ports

    def _key_press(self, event):
        # las flechas sobre un deslizador o el log no mueven la montura
        if isinstance(event.widget, (ttk.Scale, tk.Scale, tk.Text, tk.Listbox)):
            return
        super()._key_press(event)

    def find_mounts(self):
        """Como la original, pero recorre tambien las redes donde ya se uso la Pi."""
        hints = set(PTZ.ip_hints(self.port_var.get()))
        hints.update(PTZ.ip_hints(PTZ.load_cfg().get("port", "")))
        hints.update(known_hints())
        nets = nets_of(sorted(hints))
        self.log_line("buscando la Raspberry en la red local" + (" y en %s" % ", ".join(nets) if nets else "")
                      + "...", "info")
        self.find_btn.configure(state="disabled")
        threading.Thread(target=lambda: self.rxq.put(("found", PTZ.discover(hints))), daemon=True).start()

    def _show_found(self, found):
        super()._show_found(found)        # si no hay nada, ya explica como buscar en otra red
        if found and not self.link.connected:
            self.toggle_conn()            # encontrada: conectar sin otro clic


def draw_icon(c, key):
    """Dibujito de cada modo para el menu (lienzo de 64x64)."""
    def dial(cx, cy, r):
        c.create_arc(cx - r, cy - r, cx + r, cy + r, start=-45, extent=270, style="arc",
                     outline=C_MUTED, width=2)
        c.create_line(cx, cy, cx + r * 0.55, cy - r * 0.75, fill=C_X, width=3, arrow="last")
        c.create_line(cx, cy, cx + r * 0.9, cy - r * 0.1, fill=C_Y, width=3, arrow="last")
        c.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=C_TEXT, outline="")

    def camera(x, y, s):
        c.create_rectangle(x, y + s * 0.18, x + s, y + s * 0.82, outline=C_ACC, width=2)
        c.create_rectangle(x + s * 0.15, y + s * 0.05, x + s * 0.4, y + s * 0.18, outline=C_ACC, width=2)
        c.create_oval(x + s * 0.3, y + s * 0.3, x + s * 0.7, y + s * 0.7, outline=C_ACC, width=2)

    if key == "ptz":
        dial(32, 34, 26)
    elif key == "cam":
        camera(8, 10, 48)
    else:
        dial(24, 38, 20)
        camera(36, 4, 26)


# ----------------------------------------------------------------------------
# Menu de inicio
# ----------------------------------------------------------------------------

class Menu:
    def __init__(self, last=None, test=None):
        self.choice = None
        r = self.root = tk.Tk()
        r.title(APP)
        r.configure(bg=C_BG)
        r.geometry("760x560")
        r.minsize(640, 520)
        style_root(r)
        icons.set_window_icon(r)
        r.protocol("WM_DELETE_WINDOW", r.destroy)

        head = tk.Frame(r, bg=C_BG)
        head.pack(fill="x", padx=28, pady=(26, 8))
        tk.Label(head, text=APP, bg=C_BG, fg=C_TEXT, font=("Segoe UI", 24, "bold")).pack(anchor="w")
        tk.Label(head, text="¿Cómo quieres usar la montura?", bg=C_BG, fg=C_MUTED,
                 font=("Segoe UI", 11)).pack(anchor="w")

        self.cards = {}
        for i, (key, name, desc) in enumerate(MODES):
            self.cards[key] = self._card(r, key, name, desc, str(i + 1), key == last)
            r.bind(str(i + 1), lambda e, k=key: self.choose(k))
            r.bind("<KP_%d>" % (i + 1), lambda e, k=key: self.choose(k))

        foot = tk.Frame(r, bg=C_BG)
        foot.pack(fill="x", side="bottom", padx=28, pady=(0, 16))
        host = last_host()
        self.host_lbl = tk.Label(foot, text=("Raspberry: %s" % host) if host else "Raspberry: se busca al conectar",
                                 bg=C_BG, fg=C_MUTED)
        self.host_lbl.pack(side="left")
        self.direct_btn = ttk.Button(foot, text="Conexión directa (sin router)…", command=self.direct)
        self.direct_btn.pack(side="left", padx=12)
        icons.put(self.direct_btn, "direct")
        tk.Label(foot, text="v%s  ·  teclas 1, 2, 3  ·  Esc: salir" % VERSION, bg=C_BG,
                 fg=C_MUTED).pack(side="right")
        r.bind("<Escape>", lambda e: r.destroy())
        if test is not None:
            test.attach(self)

    def _card(self, parent, key, name, desc, num, last):
        edge = C_ACC if last else C_LINE
        f = tk.Frame(parent, bg=C_PANEL, highlightthickness=2, highlightbackground=edge,
                     highlightcolor=edge, cursor="hand2")
        f.pack(fill="x", padx=28, pady=7)
        icon = tk.Canvas(f, width=64, height=64, bg=C_PANEL, highlightthickness=0)
        icon.pack(side="left", padx=(14, 12), pady=12)
        draw_icon(icon, key)
        tk.Label(f, text=num, bg=C_PANEL2, fg=C_TEXT, font=("Segoe UI", 11, "bold"),
                 width=3, pady=4).pack(side="right", padx=16)
        txt = tk.Frame(f, bg=C_PANEL)
        txt.pack(side="left", fill="x", expand=True, pady=10)
        tk.Label(txt, text=name, bg=C_PANEL, fg=C_TEXT, font=("Segoe UI", 14, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(txt, text=desc, bg=C_PANEL, fg=C_MUTED, font=("Segoe UI", 9), anchor="w",
                 justify="left", wraplength=500).pack(fill="x")

        def wire(w):
            w.bind("<Button-1>", lambda e: self.choose(key))
            w.bind("<Enter>", lambda e: f.configure(highlightbackground=C_ACC))
            w.bind("<Leave>", lambda e: f.configure(highlightbackground=edge))
            for child in w.winfo_children():
                wire(child)
        wire(f)
        return f

    def direct(self):
        DirectDialog.show(self.root, lambda ip: self.host_lbl.configure(text="Raspberry: %s" % ip))

    def choose(self, key):
        self.choice = key
        save_cfg(last_mode=key)
        cancel_afters(self.root)
        self.root.destroy()


# ----------------------------------------------------------------------------
# Ventana de cada modo
# ----------------------------------------------------------------------------

class ModeWindow:
    def __init__(self, mode, host=None, test=None):
        self.mode = mode
        self.next = None             # "menu" si hay que volver al menu
        self.ptz = None              # PiPtz
        self.cam = None              # AsiCamGui
        self.fullscreen = False
        self._hud = {}
        self.zoom_on = False         # cuadro de zoom del centro (pantalla completa)
        self._zoom_want = False      # se recuerda al volver a pantalla completa
        self._zoom = {}
        self._zoom_i = self.ZOOM_LEVELS.index(4)
        self._zoom_photo = None
        self._zoom_seen = None
        self._btns = {}
        self._ptz_probing = False    # hay una prueba de conexion de la montura en curso
        r = self.root = tk.Tk()
        r.title("%s · %s" % (APP, MODE_NAMES[mode]))
        r.configure(bg=C_BG)
        style_root(r)
        icons.set_window_icon(r)
        r.protocol("WM_DELETE_WINDOW", self.close)
        {"ptz": self._build_ptz, "cam": self._build_cam, "full": self._build_full}[mode](host)
        self._decorate(r)
        self._sync_icons()
        self._cam_sync = {}          # pregunta en curso por los ajustes de la camara
        if self.cam is not None:
            r.after(self.CAM_SYNC_MS, self._sync_cam)
        # teclado: las flechas mueven la montura salvo mientras se escribe en un campo
        r.bind_all("<ButtonPress-1>", self._click_focus, "+")
        r.bind_all("<<ComboboxSelected>>", lambda e: self.root.after_idle(self.root.focus_set), "+")
        r.after(150, self._take_focus)
        if test is not None:
            test.attach(self)

    # campos donde se escribe: ahi las flechas mueven el cursor, no la montura
    TYPING = (tk.Entry, tk.Spinbox, ttk.Entry, ttk.Combobox, ttk.Spinbox)

    def _take_focus(self):
        """La ventana se crea despues de cerrar el menu y Windows no le da el teclado
        sola: sin esto las flechas no hacen nada hasta hacerle clic."""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    def _click_focus(self, e):
        """Un clic fuera de un campo de texto devuelve el teclado a la ventana, para que
        las flechas vuelvan a mover la montura (si no, quedan en la lista o el campo)."""
        w = e.widget
        if isinstance(w, str) or isinstance(w, self.TYPING):
            return                      # p. ej. la lista desplegable de un combobox
        try:
            self.root.focus_set()
        except tk.TclError:
            pass

    # iconos para los botones de las interfaces incrustadas, segun su texto
    BUTTON_ICONS = {"Buscar": "search", "Conectar": "plug", "Desconectar": "plug", "Centrar": "target",
                    "Ir": "go", "Aplicar": "check", "Por defecto": "undo", "Foto": "camera"}
    ICON_ONLY = {"↻": "refresh", "…": "folder"}

    def _decorate(self, w):
        """Pone iconos en los botones de las interfaces incrustadas, sin tocar sus archivos."""
        for child in w.winfo_children():
            if isinstance(child, ttk.Button) and not str(child.cget("image")):
                text = str(child.cget("text"))
                if text in self.BUTTON_ICONS:
                    icons.put(child, self.BUTTON_ICONS[text])
                elif text in self.ICON_ONLY:
                    icons.put(child, self.ICON_ONLY[text], only=True)
            self._decorate(child)

    def _sync_icons(self):
        """Los botones Conectar/Desconectar de las interfaces cambian de texto solos: el icono
        los sigue (enchufe para conectar, enchufe tachado para desconectar)."""
        try:
            for gui in (self.ptz, self.cam):
                b = getattr(gui, "conn_btn", None)
                if b is None:
                    continue
                want = "unplug" if str(b.cget("text")) == "Desconectar" else "plug"
                if getattr(b, "_ufo_icon", None) != want:
                    icons.put(b, want)
                    b._ufo_icon = want
        except tk.TclError:
            return
        self.root.after(400, self._sync_icons)

    CAM_SYNC_MS = 2000

    def _sync_cam(self):
        """La camara es una para todos: si otro usuario (el telefono, otro PC) cambia la
        exposicion o la ganancia, los controles de este programa lo muestran."""
        g = self.cam
        try:
            cam, box = g.cam, self._cam_sync
            if cam is not None and not box:
                box = self._cam_sync = {"busy": True}
                before = dict(g.settings)

                def done(s):
                    self._cam_sync = {}
                    # no pisar lo que se esta escribiendo, arrastrando o por mandar
                    busy = (g.cam is not cam or g._pending or g._send_job is not None
                            or g.settings != before or self._editing())
                    if not busy and s != before:
                        g._applied(s)
                g.worker.submit(cam.settings, done, lambda e: self._cam_sync.clear())
        except tk.TclError:
            return
        self.root.after(self.CAM_SYNC_MS, self._sync_cam)

    def _editing(self):
        try:
            w = self.root.focus_get()
            x, y = self.root.winfo_pointerxy()
            under = self.root.winfo_containing(x, y)
        except (KeyError, tk.TclError):
            return True                 # p. ej. una lista desplegada
        inside = under is not None and str(under).startswith(str(self.cam.root))
        return (isinstance(w, self.TYPING) and str(w).startswith(str(self.cam.root))) or (
            inside and isinstance(under, (ttk.Scale, tk.Scale)))

    # ---------------------------------------------------------------- modos
    def _menu_button(self, bar, column):
        b = ttk.Button(bar, text="Menú", command=self.to_menu)
        b.grid(row=0, column=column, padx=(10, 2))
        icons.put(b, "home")

    def _build_ptz(self, host):
        r = self.root
        r.geometry("1000x840")
        r.minsize(780, 740)
        r.columnconfigure(0, weight=1)
        r.rowconfigure(0, weight=1)
        box = Embed(r, bg=C_BG)
        box.grid(row=0, column=0, sticky="nsew")
        self.ptz = PiPtz(box, port=default_ptz_port(host))
        self._menu_button(box.top_bar(), column=8)
        self._probe_ptz_then_connect()

    def _probe_ptz_then_connect(self, quiet=False):
        """Conecta la montura si la Raspberry responde (sin congelar la ventana si esta
        apagada: la conexion de la interfaz PTZ bloquea hasta 5 s).

        Se prueba por TCP el puerto de control de la camara (el servidor lo abre haya o
        no camara) y no molesta a otro cliente de la montura. La busqueda UDP queda de
        respaldo (ptz.py solo): la Pi puede contestarla desde su otra IP y el firewall
        de Windows la descarta para programas sin permiso propio (pythonw, el .exe).
        """
        port = self.ptz.port_var.get().strip()
        if not PTZ.is_net_port(port) or self._ptz_probing:
            return
        self._ptz_probing = True
        host = port.split(":")[0]
        result = {}

        def probe():
            try:
                socket.create_connection((host, CAM_CTRL_PORT), timeout=1.5).close()
                result["ok"] = True
                return
            except OSError:
                pass
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(1.2)
            try:
                s.sendto(PTZ.DISCOVERY_MSG, (host, PTZ.DISCOVERY_PORT))
                result["ok"] = s.recvfrom(256)[0].startswith(b"UFOMOUNT")
            except OSError:
                result["ok"] = False
            finally:
                s.close()

        def check():
            if "ok" not in result:
                self.root.after(100, check)
                return
            self._ptz_probing = False
            if result["ok"]:
                if not self.ptz.link.connected:
                    self.ptz.toggle_conn()
            elif not quiet:
                self.ptz.log_line("la Raspberry no contesta en %s: revisa que esté encendida "
                                  "o pulsa Buscar" % port, "warn")
        threading.Thread(target=probe, daemon=True).start()
        self.root.after(100, check)

    def _build_cam(self, host):
        r = self.root
        r.geometry("1360x880")
        r.minsize(1000, 680)
        r.columnconfigure(0, weight=1)
        r.rowconfigure(0, weight=1)
        box = Embed(r, bg=C_BG)
        box.grid(row=0, column=0, sticky="nsew")
        self.cam = PiCam(box, host=host)
        self._menu_button(box.top_bar(), column=7)

    def _build_full(self, host):
        r = self.root
        r.geometry("1680x940")
        try:
            r.state("zoomed")
        except tk.TclError:
            pass
        r.minsize(1200, 720)
        r.columnconfigure(0, weight=1)
        r.rowconfigure(1, weight=1)
        self.paned = tk.PanedWindow(r, orient="horizontal", sashwidth=6, bg=C_LINE, bd=0,
                                    sashrelief="flat")
        self.paned.grid(row=1, column=0, sticky="nsew")
        self.cam_box = Embed(self.paned, bg=C_BG)
        self.ptz_box = Embed(self.paned, bg=C_BG)
        # la montura primero: asi quedan los estilos de la camara (deslizadores visibles)
        self.ptz = PiPtz(self.ptz_box, port=default_ptz_port(host))
        self.cam = PiCam(self.cam_box, host=host)
        p = self.ptz
        self.cam.mount_moving = lambda: p.link.connected and any(p.att[a] and p.cur[a] != p.tgt[a] for a in "XY")
        self.paned.add(self.cam_box, minsize=700, stretch="always")
        # la division se arrastra; de entrada, ancho suficiente para los dos diales
        self.paned.add(self.ptz_box, minsize=520, width=680, stretch="never")
        for box in (self.cam_box, self.ptz_box):   # una sola barra de conexion para las dos
            bar = box.top_bar()
            if bar is not None:
                bar.grid_remove()
        self._build_header(host)

        c = self.cam.canvas
        c.bind("<Double-Button-1>", self._double_click)       # aqui: pantalla completa (no zoom)
        c.bind("<Configure>", lambda e: self._hud_place(), add="+")
        r.bind("<Escape>", lambda e: self.set_fullscreen(False))
        r.bind("<F11>", lambda e: self.set_fullscreen(not self.fullscreen))
        for seq, step in (("<KeyPress-plus>", 1), ("<KeyPress-KP_Add>", 1),
                          ("<KeyPress-minus>", -1), ("<KeyPress-KP_Subtract>", -1)):
            r.bind(seq, lambda e, s=step: self._speed_key(e, s))
        for seq in ("<KeyPress-z>", "<KeyPress-Z>"):
            r.bind(seq, self._zoom_key)
        c.bind("<MouseWheel>", self._zoom_wheel, add="+")
        # la montura no depende de la camara: se conecta aunque la Pi no tenga camara, y
        # la camara se reintenta sola (asi conecta si se enchufa despues)
        self.want = bool(self.host_var.get().strip())
        self._ptz_try_t = 0.0
        self._ptz_tries = 0
        self._cam_try_t = time.monotonic()   # al abrir, la camara ya intenta por su cuenta
        self._header_tick()

    def _build_header(self, host):
        bar = tk.Frame(self.root, bg=C_PANEL, padx=8, pady=6)
        bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        self.header = bar
        tk.Label(bar, text=APP, bg=C_PANEL, fg=C_TEXT, font=("Segoe UI", 13, "bold")).pack(
            side="left", padx=(2, 6))
        tk.Label(bar, text="montura completa", bg=C_PANEL, fg=C_MUTED).pack(side="left", padx=(0, 16))
        tk.Label(bar, text="Raspberry:", bg=C_PANEL, fg=C_MUTED).pack(side="left")
        self.host_var = tk.StringVar(value=host or last_host())
        self.host_cb = ttk.Combobox(bar, textvariable=self.host_var, width=20,
                                    values=CAM.load_cfg().get("hosts", []))
        self.host_cb.pack(side="left", padx=4)
        self.find_btn = ttk.Button(bar, text="Buscar", command=self.find)
        self.find_btn.pack(side="left", padx=(4, 0))
        icons.put(self.find_btn, "search")
        self.conn_btn = ttk.Button(bar, text="Conectar", command=self.toggle_connection)
        self.conn_btn.pack(side="left", padx=8)
        icons.put(self.conn_btn, "plug")
        self.direct_btn = ttk.Button(bar, text="Sin router…", command=self.direct)
        self.direct_btn.pack(side="left")
        icons.put(self.direct_btn, "direct")
        self.hint_lbl = tk.Label(bar, text="", bg=C_PANEL, fg=C_MUTED)
        self.hint_lbl.pack(side="left", padx=6)
        menu = ttk.Button(bar, text="Menú", command=self.to_menu)
        menu.pack(side="right", padx=(8, 2))
        icons.put(menu, "home")
        full = ttk.Button(bar, text="Pantalla completa", command=lambda: self.set_fullscreen(True))
        full.pack(side="right", padx=4)
        icons.put(full, "fullscreen")
        self.mount_lbl = tk.Label(bar, text="montura: desconectada", bg=C_PANEL2, fg=C_MUTED, padx=10, pady=2)
        self.mount_lbl.pack(side="right", padx=4)
        self.cam_lbl = tk.Label(bar, text="cámara: desconectada", bg=C_PANEL2, fg=C_MUTED, padx=10, pady=2)
        self.cam_lbl.pack(side="right", padx=4)

    # ------------------------------------------------- conexion (modo completo)
    def find(self):
        """Busca en la red local y en las redes /24 del campo Raspberry (puede ser una red,
        p. ej. 192.168.201.0) y de las IPs donde ya se uso la Pi."""
        self.find_btn.configure(state="disabled")
        hints = [h for h in [self.host_var.get().strip()] + known_hints() if h]
        nets = nets_of(hints)
        self.hint_lbl.configure(text="buscando la Raspberry en la red local" + (
            " y en %s" % ", ".join(nets) if nets else "") + "…", fg=C_MUTED)
        self.cam.worker.submit(lambda: discover(targets=hints), self._found, self._found)

    def _found(self, res):
        self.find_btn.configure(state="normal")
        if isinstance(res, Exception) or not res:
            self.hint_lbl.configure(text=NOT_FOUND_HINT, fg=C_WARN)
            return
        ips = [s["ip"] for s in res]
        self.host_cb.configure(values=ips)
        self.host_var.set(ips[0])
        self.hint_lbl.configure(text="encontrada: %s (%s)" % (ips[0], res[0].get("host")), fg=C_OK)
        if not self.want:
            self.toggle_connection()      # encontrada: conectar sin otro clic

    def direct(self):
        DirectDialog.show(self.root, self._direct_found)

    def _direct_found(self, ip):
        if self.host_var.get().strip() != ip:     # estaba con la IP de antes
            if self.ptz.link.connected:
                self.ptz.toggle_conn()
            if self.cam.cam is not None:
                self.cam.disconnect()
        self.host_var.set(ip)
        self.hint_lbl.configure(text="encontrada: %s (conexión directa)" % ip, fg=C_OK)
        self.want = True                          # _header_tick conecta montura y camara
        self._ptz_try_t = self._cam_try_t = 0.0
        self._ptz_tries = 0
        save_cfg(host=ip)

    def _connected_any(self):
        cam = self.cam
        return self.want or cam.cam is not None or cam.connecting or self.ptz.link.connected

    def toggle_connection(self):
        cam, ptz = self.cam, self.ptz
        if self._connected_any():
            self.want = False
            if ptz.link.connected:
                ptz.toggle_conn()         # la Raspberry para lo que movia este programa
            if cam.cam is not None:
                cam.disconnect()
            self.hint_lbl.configure(text="")
            return
        host = self.host_var.get().strip()
        if not host:
            self.find()
            return
        self.want = True                  # _header_tick conecta montura y camara
        self._ptz_try_t = self._cam_try_t = 0.0
        self._ptz_tries = 0
        self.hint_lbl.configure(text="")
        save_cfg(host=host)

    def _connect_ptz(self):
        """La montura es la misma Raspberry; no espera a la camara."""
        host = self.host_var.get().strip()
        cam = self.cam.cam
        info = cam.server.get("ptz") if cam is not None else None
        port = info.get("port", PTZ_PORT) if isinstance(info, dict) else PTZ_PORT
        self.ptz.port_var.set("%s:%d" % (host, port))
        self._ptz_tries += 1
        self._probe_ptz_then_connect(quiet=self._ptz_tries > 1)   # el aviso, una sola vez

    def _header_tick(self):
        cam, ptz = self.cam, self.ptz
        try:
            self.cam_lbl.configure(text="cámara: " + cam.conn_lbl.cget("text"), fg=cam.conn_lbl.cget("fg"))
            self.mount_lbl.configure(text="montura: " + ptz.conn_lbl.cget("text"), fg=ptz.conn_lbl.cget("fg"))
            now = time.monotonic()
            host = self.host_var.get().strip()
            if self.want and host:
                if not ptz.link.connected and not self._ptz_probing and now - self._ptz_try_t > 5.0:
                    self._ptz_try_t = now
                    self._connect_ptz()
                if cam.cam is None and not cam.connecting and now - self._cam_try_t > 8.0:
                    self._cam_try_t = now   # reintento: conecta sola cuando se enchufa la camara
                    cam.host_var.set(host)
                    cam.connect()
                if cam.cam is None and ptz.link.connected and ptz.pong_ok:
                    self.hint_lbl.configure(text="la Raspberry no tiene la cámara conectada: la montura "
                                                 "funciona igual (reintento cada 8 s)", fg=C_WARN)
                elif cam.cam is not None and self.hint_lbl.cget("text").startswith("la Raspberry no tiene"):
                    self.hint_lbl.configure(text="")
            on = self._connected_any()
            if self.conn_btn.cget("text") != ("Desconectar" if on else "Conectar"):
                self.conn_btn.configure(text="Desconectar" if on else "Conectar")
                icons.put(self.conn_btn, "unplug" if on else "plug")
        except tk.TclError:
            return
        self.root.after(250, self._header_tick)

    # ------------------------------------------------------- pantalla completa
    def set_fullscreen(self, on):
        if self.mode != "full" or bool(on) == self.fullscreen:
            return
        r, view = self.root, self.cam.canvas.master
        if on:
            self.fullscreen = True
            try:
                self._sash = self.paned.sash_coord(0)
            except tk.TclError:
                self._sash = None
            self._hidden = [w for w in self.cam_box.grid_slaves() if w is not view]
            for w in self._hidden:
                w.grid_remove()
            self._view_pad = view.grid_info()
            view.grid_configure(padx=0, pady=0)
            self.header.grid_remove()
            self.paned.paneconfigure(self.ptz_box, hide=True)
            r.attributes("-fullscreen", True)
            self.cam.canvas.itemconfigure(self.cam.overlay, state="hidden")   # el panel lo reemplaza
            self._hud_create()
            self.cam.canvas.focus_set()
            self._hud_tick()
            if self._zoom_want:
                self.set_zoom(True)
        else:
            self.fullscreen = False
            r.attributes("-fullscreen", False)
            self.zoom_on = False
            self._hud_destroy()
            self.cam.canvas.itemconfigure(self.cam.overlay, state="normal")
            self.header.grid()
            for w in self._hidden:
                w.grid()
            view.grid_configure(padx=self._view_pad.get("padx", 0), pady=self._view_pad.get("pady", 0))
            self.paned.paneconfigure(self.ptz_box, hide=False)
            if self._sash:
                r.after(50, lambda: self.paned.sash_place(0, *self._sash))

    def _double_click(self, _e):
        c = self.cam.canvas
        if HUD in c.gettags("current"):      # doble clic sobre la lupa o el zoom: no sale
            return
        self.set_fullscreen(not self.fullscreen)

    # Panel de pantalla completa (abajo a la izquierda, chico): hacia donde apunta la
    # montura con sus limites, y los datos que importan al mirar: red, FPS, exposicion,
    # ganancia y velocidad. Lo demas no se dibuja sobre la imagen.
    HUD_R = 34                    # radio de los diales
    HUD_ROWS = ("Red", "FPS", "Exposición", "Ganancia", "Velocidad")
    HELP = ("Esc o doble clic: salir   ·   Flechas o mando: mover   ·   Espacio: STOP   ·   "
            "+ / −: velocidad   ·   Z o lupa: zoom")
    LUPA = 34                     # lado del boton de la lupa

    def _hud_create(self):
        c = self.cam.canvas
        self._hud_destroy()
        h = self._hud

        def text(**kw):
            return c.create_text(0, 0, tags=(HUD,), **kw)
        h["box"] = c.create_rectangle(0, 0, 0, 0, fill=C_HUD, outline=C_LINE, tags=(HUD,))
        h["pan"] = text(text="", fill=C_X, font=("Consolas", 11, "bold"), anchor="n")
        h["tilt"] = text(text="", fill=C_Y, font=("Consolas", 11, "bold"), anchor="n")
        h["rows"] = [(text(text=name, fill=C_MUTED, font=("Segoe UI", 9), anchor="w"),
                      text(text="—", fill=C_MUTED, font=("Consolas", 11, "bold"), anchor="w"))
                     for name in self.HUD_ROWS]
        h["lupa_bg"] = c.create_rectangle(0, 0, 0, 0, fill=C_PANEL2, outline=C_LINE, width=1,
                                          tags=(HUD, "lupa"))
        h["lupa"] = c.create_image(0, 0, image=icons.get(c, "zoom", size=20), tags=(HUD, "lupa"))
        c.tag_bind("lupa", "<ButtonPress-1>", lambda e: self.set_zoom(not self.zoom_on))
        c.tag_bind("lupa", "<Enter>", lambda e: c.configure(cursor="hand2"))
        c.tag_bind("lupa", "<Leave>", lambda e: c.configure(cursor=""))
        h["help_bg"] = c.create_rectangle(0, 0, 0, 0, fill=C_HUD, outline="", tags=(HUD, "hud_help"))
        h["help"] = c.create_text(0, 0, text=self.HELP, fill=C_TEXT, font=("Segoe UI", 10), anchor="s",
                                  tags=(HUD, "hud_help"))
        self._rate = None             # (t, bytes) para medir la red
        self._mbps = None
        self._seq = (None, 0.0)       # ultimo cuadro visto y cuando llego
        self._hud_place()
        # la ayuda se ve al entrar y despues se va, para no tapar
        self.root.after(6000, lambda: self.cam.canvas.delete("hud_help"))

    def _hud_destroy(self):
        c = self.cam.canvas
        c.delete(HUD)
        self._hud = {}

    def _hud_place(self):
        if not self._hud:
            return
        c, h, R = self.cam.canvas, self._hud, self.HUD_R
        w, ht = c.winfo_width(), c.winfo_height()
        pad, height = 12, 2 * self.HUD_R + 50
        x0, y0 = 16, ht - 16 - height
        px = x0 + pad + R                 # centro del dial de giro (X)
        tx = px + R + 22                  # centro del semicirculo de inclinacion (Y)
        cy = y0 + pad + R + 2
        lx = tx + R + 26                  # columna de datos
        vx = lx + 80
        bx = vx + 100                     # la lupa, a la derecha de los datos
        x1 = bx + self.LUPA + pad
        c.coords(h["box"], x0, y0, x1, y0 + height)
        by = y0 + (height - self.LUPA) / 2
        c.coords(h["lupa_bg"], bx, by, bx + self.LUPA, by + self.LUPA)
        c.coords(h["lupa"], bx + self.LUPA / 2, by + self.LUPA / 2)
        self._lupa_paint()
        c.coords(h["pan"], px, cy + R + 8)
        c.coords(h["tilt"], tx + R / 2, cy + R + 8)
        step = (height - 2 * pad) / len(self.HUD_ROWS)
        for i, (lt, vt) in enumerate(h["rows"]):
            y = y0 + pad + step * (i + 0.5)
            c.coords(lt, lx, y)
            c.coords(vt, vx, y)
        self._hud_geo = (px, tx, cy)
        if c.find_withtag("hud_help"):
            c.coords(h["help"], (x1 + w) / 2, ht - 22)   # abajo, junto al panel: arriba va el zoom
            bx = c.bbox(h["help"])
            if bx:
                c.coords(h["help_bg"], bx[0] - 12, bx[1] - 6, bx[2] + 12, bx[3] + 6)
        self._hud_dials()
        if self.zoom_on:
            self._zoom_place()

    def _hud_dials(self):
        """Los dos diales, en chico: giro visto desde arriba e inclinacion vista de costado.
        Verde = recorrido permitido, rojo = donde no llega o no se deja llegar."""
        c, p, R = self.cam.canvas, self.ptz, self.HUD_R
        px, tx, cy = self._hud_geo
        c.delete("hud_dial")
        t = (HUD, "hud_dial")
        fov = PTZ.PtzGui.FOV_HALF
        pan = PTZ.us_to_deg(p.cur["X"], "X")
        tilt = PTZ.us_to_deg(p.cur["Y"], "Y")
        ok = p.link.connected and p.pong_ok
        col_x, col_y = (C_X, C_Y) if ok else (C_MUTED, C_MUTED)

        # giro: 270° alcanzables y la zona ciega de atras
        box = (px - R, cy - R, px + R, cy + R)
        ring = (px - R + 2, cy - R + 2, px + R - 2, cy + R - 2)
        c.create_arc(*box, start=-45, extent=270, style="pieslice", fill=C_PANEL2, outline="", tags=t)
        c.create_arc(*box, start=225, extent=90, style="pieslice", fill=PTZ.C_ZONE_BAD, outline="", tags=t)
        c.create_arc(*box, start=90 - pan - fov, extent=2 * fov, style="pieslice", fill="#4A2E14",
                     outline="", tags=t)
        c.create_arc(*ring, start=-45, extent=270, style="arc", outline=PTZ.C_LIM_OK, width=4, tags=t)
        c.create_arc(*ring, start=225, extent=90, style="arc", outline=PTZ.C_LIM_BAD, width=4, tags=t)
        c.create_line(px, cy - R + 5, px, cy - R + 11, fill=C_MUTED, tags=t)   # 0° = frente
        a = math.radians(90 - pan)
        c.create_line(px, cy, px + (R - 6) * math.cos(a), cy - (R - 6) * math.sin(a), fill=col_x, width=3,
                      arrow="last", arrowshape=(8, 9, 3), tags=t)
        c.create_oval(px - 4, cy - 4, px + 4, cy + 4, fill=C_TEXT, outline="", tags=t)

        # inclinacion: semicirculo de -90° (suelo) a +90° (cielo), con los limites del tilt
        box = (tx - R, cy - R, tx + R, cy + R)
        ring = (tx - R + 2, cy - R + 2, tx + R - 2, cy + R - 2)
        lo, hi = p.y_lim
        zones = [z for z in ((-90, lo + 90, PTZ.C_ZONE_BAD, PTZ.C_LIM_BAD),
                             (lo, hi - lo, PTZ.C_ZONE_OK, PTZ.C_LIM_OK),
                             (hi, 90 - hi, PTZ.C_ZONE_BAD, PTZ.C_LIM_BAD)) if z[1] > 0]
        for start, extent, fill, _ in zones:
            c.create_arc(*box, start=start, extent=extent, style="pieslice", fill=fill, outline="", tags=t)
        c.create_arc(*box, start=tilt - fov, extent=2 * fov, style="pieslice", fill="#173246",
                     outline="", tags=t)
        for start, extent, _, edge in zones:      # el borde encima del cono: los limites siempre se ven
            c.create_arc(*ring, start=start, extent=extent, style="arc", outline=edge, width=4, tags=t)
        c.create_line(tx, cy, tx + R - 4, cy, fill=C_MUTED, dash=(2, 3), tags=t)   # horizonte
        a = math.radians(tilt)
        c.create_line(tx, cy, tx + (R - 6) * math.cos(a), cy - (R - 6) * math.sin(a), fill=col_y, width=3,
                      arrow="last", arrowshape=(8, 9, 3), tags=t)
        c.create_oval(tx - 4, cy - 4, tx + 4, cy + 4, fill=C_TEXT, outline="", tags=t)
        c.tag_raise("hud_dial", self._hud["box"])

    def hud_values(self):
        """Lo que muestra el panel: {fila: (texto, color)}."""
        p, g = self.ptz, self.cam
        now = time.monotonic()
        out = {}
        cam = g.cam
        f = g._shown if cam is not None else None
        if cam is None:
            for name in ("Red", "FPS", "Exposición", "Ganancia"):
                out[name] = ("—", C_MUTED)
        else:
            st = cam.stats()
            if self._rate is None or now - self._rate[0] >= 1.0:
                if self._rate is not None:
                    self._mbps = max(0.0, (st["bytes"] - self._rate[1]) * 8 / (now - self._rate[0]) / 1e6)
                self._rate = (now, st["bytes"])
            seq = f.seq if f is not None else None
            if seq != self._seq[0]:
                self._seq = (seq, now)
            stalled = now - self._seq[1] > 2.5          # sin cuadros nuevos: 0 fps, no el ultimo valor
            out["Red"] = ("…", C_MUTED) if self._mbps is None else (
                "%.0f Mbit/s" % (0.0 if stalled else self._mbps), C_TEXT)
            out["FPS"] = ("%.1f" % (0.0 if stalled else st["fps"]), C_WARN if stalled else C_TEXT)
            if f is None:
                out["Exposición"] = out["Ganancia"] = ("…", C_MUTED)
            else:
                out["Exposición"] = (CAM.fmt_exp(f.exposure_us) + (" auto" if f.auto_exposure else ""), C_TEXT)
                out["Ganancia"] = ("%d%s" % (f.gain, " auto" if f.auto_gain else ""), C_TEXT)
        if p.link.connected and p.pong_ok and p.parked():
            out["Velocidad"] = (p.park_state, C_WARN)      # aparcada: no se mueve hasta Encender
        elif p.link.connected and p.pong_ok:
            out["Velocidad"] = ("%g °/s" % p.speed_var.get(), C_TEXT)
        else:
            out["Velocidad"] = ("sin montura", C_WARN)
        return out

    def _hud_tick(self):
        if not self.fullscreen or not self._hud:
            return
        p, c, h = self.ptz, self.cam.canvas, self._hud
        try:
            vals = self.hud_values()
            for name, (_, vt) in zip(self.HUD_ROWS, h["rows"]):
                txt, color = vals[name]
                c.itemconfigure(vt, text=txt, fill=color)
            c.itemconfigure(h["pan"], text="%+.1f°" % PTZ.us_to_deg(p.cur["X"], "X"))
            c.itemconfigure(h["tilt"], text="%+.1f°" % PTZ.us_to_deg(p.cur["Y"], "Y"))
            self._hud_dials()
            c.tag_raise(HUD)
        except tk.TclError:
            return
        self.root.after(100, self._hud_tick)

    # Cuadro de zoom: el centro de la imagen ampliado, arriba a la derecha, en un cuarto de la
    # pantalla (sin tapar el centro ni el panel). Se prende con la lupa del panel o la tecla Z;
    # la rueda del raton o un clic sobre el cuadro cambian el aumento.
    ZOOM_LEVELS = (2, 3, 4, 6, 8)    # pixeles de pantalla por pixel del sensor

    def set_zoom(self, on):
        on = bool(on) and self.fullscreen and bool(self._hud)
        if not self.fullscreen:
            return
        self._zoom_want = on
        if on == self.zoom_on:
            return
        self.zoom_on = on
        self.cam.canvas.delete("zoom")
        self._zoom, self._zoom_photo, self._zoom_seen = {}, None, None
        if on:
            self._zoom_create()
            self._zoom_tick()
        self._lupa_paint()

    def _zoom_key(self, e):
        if self.fullscreen and not isinstance(e.widget, (tk.Entry, tk.Spinbox, ttk.Combobox)):
            self.set_zoom(not self.zoom_on)

    def _zoom_step(self, step):
        i = max(0, min(len(self.ZOOM_LEVELS) - 1, self._zoom_i + step))
        if i != self._zoom_i:
            self._zoom_i = i
            self._zoom_seen = None            # redibuja ya con el aumento nuevo

    def _zoom_wheel(self, e):
        if self.zoom_on and "zoom" in self.cam.canvas.gettags("current"):
            self._zoom_step(1 if e.delta > 0 else -1)

    def _lupa_paint(self):
        h, c = self._hud, self.cam.canvas
        if h.get("lupa_bg"):
            c.itemconfigure(h["lupa_bg"], fill="#1D3A4E" if self.zoom_on else C_PANEL2,
                            outline=C_ACC if self.zoom_on else C_LINE, width=2 if self.zoom_on else 1)

    def zoom_box(self):
        """Caja del cuadro de zoom: arriba a la derecha, la mitad del ancho y del alto de la
        pantalla menos un margen, asi deja libre el centro (lo que se esta ampliando)."""
        c = self.cam.canvas
        cw, ch = c.winfo_width(), c.winfo_height()
        m = 16
        x1, y0 = cw - m, m
        return x1 - (cw // 2 - 40), y0, x1, y0 + (ch // 2 - 40)

    def _zoom_create(self):
        c, z = self.cam.canvas, self._zoom
        t = (HUD, "zoom")
        z["bg"] = c.create_rectangle(0, 0, 0, 0, fill="#000000", outline="", tags=t)
        z["img"] = c.create_image(0, 0, anchor="center", tags=t)
        z["none"] = c.create_text(0, 0, text="sin imagen", fill=C_MUTED, font=("Segoe UI", 11), tags=t)
        z["cross"] = [c.create_line(0, 0, 0, 0, fill=C_ACC, width=1, tags=t) for _ in range(4)]
        z["edge"] = c.create_rectangle(0, 0, 0, 0, outline=C_ACC, width=2, tags=t)
        z["label_bg"] = c.create_rectangle(0, 0, 0, 0, fill=C_HUD, outline="", tags=t)
        z["label"] = c.create_text(0, 0, text="", fill=C_TEXT, font=("Segoe UI", 10, "bold"), anchor="nw",
                                   tags=t)
        c.tag_bind("zoom", "<ButtonPress-1>", lambda e: self._zoom_click())
        self._zoom_place()

    def _zoom_click(self):
        """Clic sobre el cuadro: siguiente aumento (despues del mayor vuelve al menor)."""
        self._zoom_i = (self._zoom_i + 1) % len(self.ZOOM_LEVELS)
        self._zoom_seen = None

    def _zoom_place(self):
        z, c = self._zoom, self.cam.canvas
        if not z:
            return
        x0, y0, x1, y1 = self.zoom_box()
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        c.coords(z["bg"], x0, y0, x1, y1)
        c.coords(z["edge"], x0, y0, x1, y1)
        c.coords(z["img"], mx, my)
        c.coords(z["none"], mx, my)
        gap, ln = 8, 18                      # cruz del centro con hueco, para no tapar el objeto
        for line, (dx, dy) in zip(z["cross"], ((-1, 0), (1, 0), (0, -1), (0, 1))):
            c.coords(line, mx + dx * gap, my + dy * gap, mx + dx * (gap + ln), my + dy * (gap + ln))
        c.coords(z["label"], x0 + 10, y0 + 7)
        self._zoom_seen = None

    def zoom_factor(self):
        """Aumento respecto de la imagen grande (lo que ve el usuario), no del sensor."""
        k = self.ZOOM_LEVELS[self._zoom_i]
        v = self.cam._view
        scale = (v[3] / float(v[2])) if v else 1.0     # pixeles de pantalla por pixel del sensor
        return k / scale

    def _zoom_render(self):
        g, c, z = self.cam, self.cam.canvas, self._zoom
        f = g._shown if g.cam is not None else None
        k = self.ZOOM_LEVELS[self._zoom_i]
        c.itemconfigure(z["label"], text="Zoom ×%g   ·   rueda o clic: cambiar" % round(self.zoom_factor(), 1))
        bb = c.bbox(z["label"])
        if bb:
            c.coords(z["label_bg"], bb[0] - 6, bb[1] - 3, bb[2] + 6, bb[3] + 3)
        if f is None:
            c.itemconfigure(z["img"], image="")
            c.itemconfigure(z["none"], state="normal")
            self._zoom_photo = None
            return
        x0, y0, x1, y1 = self.zoom_box()
        img = f.image
        h, w = img.shape[:2]
        sw, sh = max(1, min(w, (x1 - x0) // k)), max(1, min(h, (y1 - y0) // k))
        sx, sy = (w - sw) // 2, (h - sh) // 2
        sub = img[sy:sy + sh, sx:sx + sw]
        raw16 = sub.dtype != CAM.np.uint8
        if raw16:
            sub = sub >> 4                  # 12 bits reales, como la imagen grande
        disp = g._lut(sub[::2, ::2], raw16)[sub]   # contraste del recorte: se ve mejor lo chico
        data = b"P5\n%d %d\n255\n" % (sw, sh) + CAM.np.ascontiguousarray(disp).tobytes()
        photo = tk.PhotoImage(master=c, data=data, format="PPM")
        if k > 1:
            photo = photo.zoom(k)
        c.itemconfigure(z["img"], image=photo)
        c.itemconfigure(z["none"], state="hidden")
        self._zoom_photo = photo

    def _zoom_tick(self):
        if not self.zoom_on or not self._zoom:
            return
        try:
            f = self.cam._shown if self.cam.cam is not None else None
            key = (id(f), self._zoom_i, self.cam._view)
            if key != self._zoom_seen:
                self._zoom_seen = key
                self._zoom_render()
        except tk.TclError:
            return
        self.root.after(30, self._zoom_tick)

    def _speed_step(self, step):
        vals = [v for _, v in PTZ.SPEED_PRESETS]
        cur = self.ptz.speed_var.get()
        if step > 0:
            nxt = next((v for v in vals if v > cur + 1e-6), vals[-1])
        else:
            nxt = next((v for v in reversed(vals) if v < cur - 1e-6), vals[0])
        self.ptz.set_speed(nxt)

    def _speed_key(self, e, step):
        if self.fullscreen and not isinstance(e.widget, (tk.Entry, tk.Spinbox, ttk.Combobox)):
            self._speed_step(step)

    # ---------------------------------------------------------------- cerrar
    def to_menu(self):
        self.close("menu")

    def close(self, nxt=None):
        self.next = nxt
        if self.fullscreen:
            try:
                self.root.attributes("-fullscreen", False)
            except tk.TclError:
                pass
        # cada interfaz se cierra a su manera: la montura suelta la conexion (la Raspberry
        # para lo que movia este programa), la camara termina la grabacion
        cancel_afters(self.root)
        for gui, method in ((self.ptz, "_on_close"), (self.cam, "on_close")):
            if gui is not None:
                try:
                    getattr(gui, method)()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        cancel_afters(self.root)
        try:
            self.root.destroy()
        except tk.TclError:
            pass


# ----------------------------------------------------------------------------
# Prueba automatica (--selftest): recorre el menu y los tres modos
# ----------------------------------------------------------------------------

class SelfTest:
    TIMEOUT_S = 300

    def __init__(self, host):
        self.host = host
        self.results = []
        self.win = None
        self.finished = False
        self.exit_code = 1
        self.t0 = time.monotonic()
        self.steps = self._script()

    def attach(self, win):
        self.win = win
        free_closed_windows()            # la ventana anterior ya no la sostiene la prueba
        win.root.after(400, lambda: self._tick(win))

    def check(self, name, ok, detail=""):
        self.results.append((name, bool(ok)))
        print("  [%s] %s%s" % ("OK " if ok else "FALLA", name, (" - " + detail) if detail else ""), flush=True)
        return ok

    def _tick(self, win):
        if self.win is not win or self.finished:
            return
        if time.monotonic() - self.t0 > self.TIMEOUT_S:
            self.check("tiempo agotado", False)
            self._finish()
            return
        try:
            next(self.steps)
        except StopIteration:
            self._finish()
            return
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.check("excepción: %s" % e, False)
            self._finish()
            return
        if self.win is win:
            try:
                win.root.after(40, lambda: self._tick(win))
            except tk.TclError:
                pass

    def _finish(self):
        if self.finished:
            return
        self.finished = True
        bad = [n for n, ok in self.results if not ok]
        print("\nRESUMEN: %d pruebas, %d fallas%s" % (len(self.results), len(bad),
                                                    (": " + "; ".join(bad)) if bad else ""), flush=True)
        self.exit_code = 1 if bad else 0
        w = self.win
        if isinstance(w, ModeWindow):
            w.root.after(50, w.close)
        elif w is not None:
            w.root.after(50, w.root.destroy)

    # ayudas para el guion
    @staticmethod
    def wait(cond, timeout):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                if cond():
                    return True
            except Exception:  # noqa: BLE001
                pass
            yield
        return False

    @staticmethod
    def sleep(secs):
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs:
            yield

    @staticmethod
    def key(widget, keysym, press=True):
        widget.focus_force()
        widget.update()
        widget.event_generate("<KeyPress>" if press else "<KeyRelease>", keysym=keysym, when="tail")

    @staticmethod
    def click(widget, x, y, double=False):
        for _ in range(2 if double else 1):
            widget.event_generate("<ButtonPress-1>", x=x, y=y, when="tail")
            widget.event_generate("<ButtonRelease-1>", x=x, y=y, when="tail")

    def _settled(self, p, axis):
        return p.cur[axis] == p.tgt[axis]

    def _jog_by_key(self, label, widget, p, keysym, axis):
        """Mantiene una flecha 0,6 s: el eje se tiene que mover y frenar al soltar."""
        v0 = p.cur[axis]
        self.key(widget, keysym, True)
        moved = yield from self.wait(lambda: p.cur[axis] != v0, 3)
        yield from self.sleep(0.4)
        self.key(widget, keysym, False)
        yield from self.sleep(0.6)
        v1 = p.cur[axis]
        yield from self.sleep(0.4)
        self.check(label, moved and p.cur[axis] == v1 and p.jogging[axis] == 0,
                   "%s %d -> %d us" % (axis, v0, p.cur[axis]))

    def _park_test(self, w, p):
        b = p.park_btn
        self.check("botón Aparcar bajo Centrar", str(b.cget("text")) == "Aparcar" and str(b.cget("state")) == "normal"
                   and bool(str(b.cget("image"))), "%s / %s" % (b.cget("text"), b.cget("state")))
        b.invoke()
        ok = yield from self.wait(lambda: p.park_state == "aparcada", 25)
        yield from self.sleep(0.4)
        self.check("Aparcar: X al centro, Y a +90° y los servos sueltos", ok and p.cur["X"] == 1500
                   and p.cur["Y"] == 2500 and not p.att["X"] and not p.att["Y"],
                   "X=%d Y=%d att=%s" % (p.cur["X"], p.cur["Y"], p.att))
        self.check("el botón pasa a Encender", str(b.cget("text")) == "Encender" and str(b.cget("state")) == "normal")
        y0 = p.cur["Y"]
        self.key(w.root, "Down", True)
        yield from self.sleep(0.6)
        self.key(w.root, "Down", False)
        p.center()
        yield from self.sleep(0.6)
        self.check("aparcada no se mueve con flechas ni Centrar", p.cur["Y"] == y0 and not p.att["Y"]
                   and p.jogging["Y"] == 0, "Y=%d" % p.cur["Y"])
        b.invoke()
        ok = yield from self.wait(lambda: p.park_state == "no" and p.cur["Y"] == 1500, 25)
        yield from self.sleep(0.4)
        self.check("Encender: Y a 0° (horizonte) y sostenido", ok and p.att["Y"] and p.cur["Y"] == 1500,
                   "Y=%d att=%s" % (p.cur["Y"], p.att))
        self.check("el botón vuelve a Aparcar", str(b.cget("text")) == "Aparcar")

    def _exp_test(self, g):
        """Exposicion: textos cortos, pasos redondos, unidades al escribir."""
        us0 = g.settings["exposure_us"]
        self.check("exposición: textos cortos", [fmt_exp(x) for x in (32, 1234322, 63931, 999999, 640000, 1500)]
                   == ["32 µs", "1.23 s", "63.9 ms", "1 s", "640 ms", "1.5 ms"], fmt_exp(1234322))
        self.check("exposición: se puede escribir con unidad", [parse_exp(x) for x in (
            "20", "1,5 s", "250us", "1/50", "hola", "1/0")] == [20000, 1500000, 250, 20000, None, None])

        def server(us):
            return lambda: g.settings.get("exposure_us") == us and g.cam.settings()["exposure_us"] == us
        g.exp_var.set("1234.322")
        g._exp_typed()
        ok = yield from self.wait(server(1234322), 5)
        txt = g.exp_var.get()
        g._exp_typed()                       # salir del campo sin tocarlo no cambia nada
        yield from self.sleep(0.5)
        self.check("exposición: 1234.322 ms se lee 1.23 s", ok and txt == "1.23 s" and server(1234322)(), txt)
        g.exp_btns[1].invoke()
        ok = yield from self.wait(server(1500000), 5)
        self.check("exposición: + pasa al siguiente valor redondo", ok, g.exp_var.get())
        for _ in range(3):
            g.exp_btns[0].invoke()
        ok = yield from self.wait(server(800000), 5)
        self.check("exposición: − baja de a un paso y cambia de rango solo", ok and "ms" in g.exp_range.get(),
                   "%s, rango %s" % (g.exp_var.get(), g.exp_range.get()))
        g.exp_range.set(CAM.EXP_RANGES[1][0])
        g._exp_range_changed()
        seen = set()
        for pos in range(0, 1001, 37):
            g.exp_scale.set(pos)
            seen.add(g._pending.get("exposure_us", g.settings["exposure_us"]))
            yield
        self.check("exposición: el deslizador solo da valores redondos", len(seen) > 12 and seen <= set(EXP_STEPS),
                   "%d valores, %s" % (len(seen), g.exp_var.get()))
        # aviso de la toma y Live Stack, con 1 s
        g._put_exp(1000000)
        yield from self.wait(server(1000000), 5)
        said, parts = set(), []
        for _ in range(60):
            said.add(g.expo_text.split("  ")[0])
            parts.append(g._expo_state()[2])
            yield from self.sleep(0.05)
        self.check("aviso: muestra el avance de la toma", "Tomando cuadro" in said and "✓ Cuadro listo" in said
                   and len({round(x, 1) for x in parts if x}) >= 5, ", ".join(sorted(said)))
        g._put_exp(20000)
        yield from self.wait(server(20000), 5)
        yield from self.sleep(1.0)
        self.check("aviso: con exposición corta no molesta", g.expo_text == "", g.expo_text)
        g.stack_mode.set(STACK_MODES[1][0])
        g.stack_best.set("100 %")
        folder, tmp = g.folder.get(), tempfile.TemporaryDirectory()
        g.folder.set(tmp.name)                 # lo que se guarde en la prueba no va a la carpeta del usuario
        g.stack_detail.set(False)
        g.toggle_stack()
        ok = yield from self.wait(lambda: g.stack.n >= 10 and g._shown is g.stack.result, 15)
        noise = [float(x[100:400:3, 100:400:3].std()) for x in (g.stack.result.image / 256.0, g.cam._latest.image * 1.0)]
        self.check("Live Stack: la vista muestra el resultado con menos ruido", ok and noise[0] < noise[1] / 2,
                   "%s; ruido %.1f -> %.1f" % (g.expo_text, noise[1], noise[0]))
        g.stack_detail.set(True)
        g._detail_changed()
        yield from self.sleep(0.8)
        seen = g.stack.result.image
        self.check("Live Stack: realzar cambia lo que se ve, no el promedio", seen.dtype == np.uint16
                   and abs(float(seen.mean()) - 32768) < 9000 and g.stack.raw[0].image is not seen)
        path = g.snapshot()
        head = open(str(path), "rb").read(2880) if path else b""
        png = path.with_suffix(".png").read_bytes() if path else b""
        self.check("Live Stack: Foto guarda el resultado", path is not None and path.name.startswith("livestack_")
                   and b"NCOMBINE" in head and png[:4] == b"\x89PNG" and len(png) > 10000
                   and "guardado" in g._toast[0], path and path.name)
        g.stack.restart()
        ok = yield from self.wait(lambda: 0 < g.stack.n < 8, 3)
        yield from self.wait(lambda: g.stack.n >= 4, 5)
        n = len(list(Path(tmp.name).glob("livestack_*.png")))
        g.toggle_stack()
        yield from self.sleep(0.4)
        saved = len(list(Path(tmp.name).glob("livestack_*.png")))
        self.check("Live Stack: De cero y Detener guardan solos", n == 2 and saved == 3, "%d y %d archivos" % (n, saved))
        g.folder.set(folder)
        tmp.cleanup()
        self.check("Live Stack: De cero y Detener", ok and g.stack is None and g._shown.image.dtype == CAM.np.uint8)
        g._put_exp(us0)
        yield from self.wait(server(us0), 5)
        yield from self.wait(lambda: g.disp_fps() > 6, 12)     # olvidar los cuadros de 1,5 s

    def _stack_motion_test(self, g, p):
        """Live Stack con la montura: en pausa mientras se mueve. Solo con el simulador."""
        g.stack_mode.set(STACK_MODES[2][0])
        folder, tmp = g.folder.get(), tempfile.TemporaryDirectory()
        g.folder.set(tmp.name)
        g.toggle_stack()
        yield from self.wait(lambda: g.stack.n >= 5, 10)
        p.set_speed(25.0)
        p.jog_start("X", 1, "mouse")
        ok = yield from self.wait(lambda: g.stack.mount and g.stack.moved >= 5, 5)
        n, txt = g.stack.n, g.expo_text
        yield from self.sleep(0.5)
        held = g.stack.n == n
        p.jog_stop("X", "mouse")
        p.set_speed(8.0)
        back = yield from self.wait(lambda: g.stack.n >= n + 5, 8)
        self.check("Live Stack: no usa cuadros con la montura en movimiento y sigue al parar",
                   ok and held and back and "montura" in txt, "%d usadas, %d con movimiento" % (g.stack.n, g.stack.moved))
        g.toggle_stack()
        g.folder.set(folder)
        tmp.cleanup()
        p.center()
        yield from self.wait(lambda: self._settled(p, "X"), 10)

    def _shared_test(self, g, p):
        """Otro usuario conectado a la vez (como el telefono): solo con el simulador."""
        raw = socket.create_connection((self.host, PTZ_PORT), timeout=5)
        yield from self.sleep(1.5)
        self.check("otro usuario en la montura no desconecta este", p.link.connected and p.pong_ok)
        raw.close()
        gain0 = g.settings.get("gain") or 0
        other = CAM.AsiCam(self.host)
        new = 77 if gain0 != 77 else 78
        other.set(gain=new)
        ok = yield from self.wait(lambda: g.gain_var.get() == str(new), 8)
        self.check("si otro cambia la ganancia, aquí se ve", ok, g.gain_var.get())
        other.set(gain=gain0)
        other.close()
        yield from self.wait(lambda: g.gain_var.get() == str(gain0), 8)

    def _script(self):
        print("SELFTEST: servidor %s" % self.host, flush=True)

        # 1) menu -> Montura
        ok = yield from self.wait(lambda: isinstance(self.win, Menu), 5)
        self.check("menú de inicio con los tres modos", ok and set(self.win.cards) == {"ptz", "cam", "full"})
        card = self.win.cards["ptz"]
        self.click(card, 30, 30)               # como un clic del usuario sobre la tarjeta
        ok = yield from self.wait(lambda: isinstance(self.win, ModeWindow) and self.win.mode == "ptz", 5)
        self.check("clic en Montura abre ese modo", ok)
        if not ok:
            return
        w, p = self.win, self.win.ptz
        yield from self.sleep(0.6)
        self.check("la ventana toma el teclado al abrir", w.root.focus_get() is not None,
                   repr(w.root.focus_get()))
        vals = list(p.port_cb.cget("values") or ())
        self.check("sin puertos COM (solo red)", all(PTZ.is_net_port(v) for v in vals), str(vals))
        ok = yield from self.wait(lambda: p.pong_ok, 6)    # se conecta sola si la Pi contesta
        self.check("montura conectada sola al abrir", ok, p.port_var.get())
        if not ok and not p.link.connected:
            p.port_var.set("%s:%d" % (self.host, PTZ_PORT))
            p.toggle_conn()
            yield from self.wait(lambda: p.pong_ok, 6)
        yield from self.sleep(0.6)
        self.check("diales de los ejes dibujados", bool(p.dial_x.find_all()) and bool(p.dial_y.find_all()))
        self.check("iconos en los botones y en la ventana", bool(str(p.find_btn.cget("image")))
                   and bool(str(p.conn_btn.cget("image"))) and any(k[0] == "logo" for k in w.root.__dict__.get("_ufo_icons", {})),
                   "%s / %s" % (p.find_btn.cget("image"), p.conn_btn.cget("image")))
        p.port_cb.focus_force()             # como si el usuario hubiera usado la lista Puerto
        yield from self.sleep(0.2)
        self.click(p.dial_x, 40, 40)
        yield from self.sleep(0.3)
        self.check("clic fuera de un campo devuelve las flechas a la montura",
                   w.root.focus_get() is w.root, repr(w.root.focus_get()))
        yield from self._jog_by_key("flecha derecha mueve X y frena al soltar", w.root, p, "Right", "X")
        if self.host in ("127.0.0.1", "localhost"):     # sube Y a +90: solo con el simulador
            yield from self._park_test(w, p)
        p.center()
        yield from self.wait(lambda: self._settled(p, "X") and self._settled(p, "Y"), 6)
        w.to_menu()
        yield

        # 2) menu -> Camara
        ok = yield from self.wait(lambda: isinstance(self.win, Menu), 5)
        self.check("vuelve al menú", ok)
        self.win.choose("cam")
        ok = yield from self.wait(lambda: isinstance(self.win, ModeWindow) and self.win.mode == "cam", 5)
        self.check("abre el modo Cámara", ok)
        if not ok:
            return
        g = self.win.cam
        ok = yield from self.wait(lambda: g.cam is not None and g._shown is not None, 15)
        self.check("cámara conectada y con video", ok, g.conn_lbl.cget("text"))
        yield from self.sleep(2)
        if self.host in ("127.0.0.1", "localhost"):
            yield from self._exp_test(g)
        self.check("vista fluida", g.disp_fps() > 4, "%.1f fps" % g.disp_fps())
        self.win.to_menu()
        yield

        # 3) menu -> Montura completa
        ok = yield from self.wait(lambda: isinstance(self.win, Menu), 5)
        self.win.choose("full")
        ok = yield from self.wait(lambda: isinstance(self.win, ModeWindow) and self.win.mode == "full", 5)
        self.check("abre Montura completa", ok)
        if not ok:
            return
        w = self.win
        g, p, c = w.cam, w.ptz, w.cam.canvas
        if not g.host_var.get():
            w.host_var.set(self.host)
            w.toggle_connection()
        ok = yield from self.wait(lambda: g._shown is not None and p.pong_ok, 20)
        self.check("un solo Conectar: cámara y montura", ok, "%s / %s" % (
            w.cam_lbl.cget("text"), w.mount_lbl.cget("text")))
        self.check("una sola barra de conexión", w.cam_box.top_bar() is None and w.ptz_box.top_bar() is None
                   and w.header.winfo_ismapped())
        yield from self.sleep(0.5)
        yield from self._jog_by_key("flecha izquierda mueve X (ventana normal)", c, p, "Left", "X")

        if self.host in ("127.0.0.1", "localhost"):
            yield from self._shared_test(g, p)
            yield from self._stack_motion_test(g, p)

        # doble clic -> pantalla completa
        cw, ch = c.winfo_width(), c.winfo_height()
        self.click(c, cw // 3, ch // 3, double=True)
        ok = yield from self.wait(lambda: w.fullscreen, 3)
        yield from self.sleep(1.2)
        fs = str(w.root.attributes("-fullscreen")) in ("1", "True", "true")
        self.check("doble clic: pantalla completa", ok and fs and c.winfo_width() >= 0.9 * w.root.winfo_screenwidth(),
                   "lienzo %dx%d, pantalla %dx%d" % (c.winfo_width(), c.winfo_height(),
                                                     w.root.winfo_screenwidth(), w.root.winfo_screenheight()))
        self.check("se ocultan los paneles", not w.header.winfo_ismapped() and not w.ptz_box.winfo_ismapped()
                   and not g.side.winfo_ismapped())
        s0 = g._shown.seq if g._shown else -1
        ok = yield from self.wait(lambda: g._shown is not None and g._shown.seq > s0 + 5, 4)
        self.check("el video sigue en pantalla completa", ok)
        yield from self.sleep(1.5)                 # la red se mide cada segundo
        vals = w.hud_values()
        self.check("panel: diales de los dos ejes", len(c.find_withtag("hud_dial")) >= 10
                   and c.itemcget(w._hud["pan"], "text").endswith("°")
                   and c.itemcget(w._hud["tilt"], "text").endswith("°"),
                   "%s / %s" % (c.itemcget(w._hud["pan"], "text"), c.itemcget(w._hud["tilt"], "text")))
        mbps = vals["Red"][0].split()[0]
        self.check("panel: red, FPS, exposición, ganancia y velocidad",
                   mbps.replace(".", "").isdigit() and float(mbps) > 0 and float(vals["FPS"][0]) > 0
                   and vals["Exposición"][0][0].isdigit() and vals["Ganancia"][0][0].isdigit()
                   and vals["Velocidad"][0].endswith("°/s"),
                   "  ·  ".join("%s %s" % (k, v[0]) for k, v in vals.items()))
        bx = c.bbox(w._hud["box"])
        area = (bx[2] - bx[0]) * (bx[3] - bx[1]) / float(c.winfo_width() * c.winfo_height())
        self.check("el panel tapa poco la imagen", area < 0.06 and bx[0] >= 0 and bx[3] <= c.winfo_height(),
                   "%dx%d px, %.1f %% de la pantalla" % (bx[2] - bx[0], bx[3] - bx[1], 100 * area))
        self.check("sobre la imagen solo va el panel", c.itemcget(g.overlay, "state") == "hidden")

        # lupa -> cuadro de zoom del centro
        lb = c.bbox(w._hud["lupa_bg"])
        self.check("la lupa está en el panel", lb is not None and bx[0] <= lb[0] and lb[2] <= bx[2]
                   and bx[1] <= lb[1] and lb[3] <= bx[3])
        c.event_generate("<Motion>", x=(lb[0] + lb[2]) // 2, y=(lb[1] + lb[3]) // 2, when="tail")
        self.click(c, (lb[0] + lb[2]) // 2, (lb[1] + lb[3]) // 2)
        ok = yield from self.wait(lambda: w.zoom_on and w._zoom_photo is not None, 3)
        zx0, zy0, zx1, zy1 = w.zoom_box()
        cw, ch = c.winfo_width(), c.winfo_height()
        zarea = (zx1 - zx0) * (zy1 - zy0) / float(cw * ch)
        free = zx0 > cw / 2 and zy1 < ch / 2 and (zy1 < bx[1] or zx0 > bx[2])
        self.check("lupa: zoom del centro en ~1/4 de pantalla", ok and 0.18 < zarea < 0.27 and free,
                   "%dx%d px, %.0f %% de la pantalla" % (zx1 - zx0, zy1 - zy0, 100 * zarea))
        ph = w._zoom_photo
        k = w.ZOOM_LEVELS[w._zoom_i]
        sw = g._shown.image.shape[1]
        self.check("el zoom muestra el centro ampliado", ph is not None and ph.width() > 0.8 * (zx1 - zx0)
                   and ph.width() <= zx1 - zx0 and ph.width() // k < sw and w.zoom_factor() > 1,
                   "×%g, recorte %dx%d del sensor" % (w.zoom_factor(), ph.width() // k, ph.height() // k))
        s0 = w._zoom_seen
        ok = yield from self.wait(lambda: w._zoom_seen is not None and w._zoom_seen[0] != s0[0], 3)
        self.check("el zoom sigue al video", ok)
        f0 = w.zoom_factor()
        mx, my = (zx0 + zx1) // 2, (zy0 + zy1) // 2
        c.event_generate("<Motion>", x=mx, y=my + 60, when="tail")
        yield from self.sleep(0.2)
        c.event_generate("<MouseWheel>", x=mx, y=my + 60, delta=120, when="tail")
        yield from self.sleep(0.3)
        f1 = w.zoom_factor()
        self.click(c, mx, my + 60)
        yield from self.sleep(0.3)
        self.check("rueda y clic cambian el aumento", f1 > f0 and w.zoom_factor() != f1,
                   "×%g -> ×%g -> ×%g" % (f0, f1, w.zoom_factor()))
        self.key(c, "z")
        ok = yield from self.wait(lambda: not w.zoom_on and not c.find_withtag("zoom"), 2)
        self.key(c, "z")
        ok2 = yield from self.wait(lambda: w.zoom_on and c.find_withtag("zoom"), 2)
        self.check("la tecla Z apaga y prende el zoom", ok and ok2)
        yield from self._jog_by_key("flecha arriba mueve Y en pantalla completa", c, p, "Up", "Y")

        sp0 = p.speed_var.get()
        self.key(c, "plus")
        yield from self.sleep(0.3)
        sp1 = p.speed_var.get()
        self.key(c, "minus")
        yield from self.sleep(0.3)
        self.check("+ / − cambian la velocidad", sp1 > sp0 and abs(p.speed_var.get() - sp0) < 1e-6,
                   "%.1f -> %.1f -> %.1f °/s" % (sp0, sp1, p.speed_var.get()))

        self.key(c, "Escape")
        ok = yield from self.wait(lambda: not w.fullscreen, 3)
        yield from self.sleep(1.0)
        self.check("Esc vuelve a la ventana con los paneles", ok and w.header.winfo_ismapped()
                   and w.ptz_box.winfo_ismapped() and g.side.winfo_ismapped() and not c.find_withtag(HUD)
                   and c.itemcget(g.overlay, "state") == "normal" and not w.zoom_on)
        p.center()
        yield from self.wait(lambda: self._settled(p, "X") and self._settled(p, "Y"), 6)


def main(argv=None):
    ap = argparse.ArgumentParser(description="UFOMOUNT: montura y cámara con la Raspberry")
    ap.add_argument("--mode", choices=("ptz", "cam", "full"), help="abre directo ese modo (sin menú)")
    ap.add_argument("--host", help="IP de la Raspberry")
    ap.add_argument("--fullscreen", action="store_true", help="con --mode full: arranca en pantalla completa")
    ap.add_argument("--simulate", action="store_true", help="levanta un servidor simulado local y se conecta")
    ap.add_argument("--selftest", action="store_true", help="prueba automática de los tres modos y sale")
    # uso interno: el ayudante con permisos de administrador de la conexion directa
    ap.add_argument("--direct-helper", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--direct-port", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--direct-token", default="", help=argparse.SUPPRESS)
    ap.add_argument("--direct-if", type=int, default=-1, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.direct_helper:
        sys.exit(direct_link.run_helper(a.direct_port, a.direct_token, a.direct_if))
    # en el ejecutable sin consola no hay stdout/stderr: print fallaria
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    for stream in (sys.stdout, sys.stderr):   # la consola de Windows no tiene "◀" ni "°"
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if a.simulate or a.selftest:
        no_save_prefs()
    sim = CAM.start_simulator() if a.simulate else None
    host = "127.0.0.1" if a.simulate else a.host
    test = SelfTest(host or last_host()) if a.selftest else None
    mode = None if a.selftest else a.mode
    try:
        while True:
            if mode is None:
                menu = Menu(load_cfg().get("last_mode"), test)
                menu.root.mainloop()
                mode = menu.choice
                menu = None
                free_closed_windows()
                if mode is None:
                    break
            win = ModeWindow(mode, host, test)
            if a.fullscreen and mode == "full" and test is None:
                win.root.after(1500, lambda w=win: w.set_fullscreen(True))
            win.root.mainloop()
            nxt, win = win.next, None
            free_closed_windows()
            if nxt != "menu":
                break
            mode = None
    finally:
        DIRECT.stop()                # el ayudante deja el puerto como estaba
        if sim is not None:
            sim.terminate()
            sim.wait(10)
    sys.exit(test.exit_code if test is not None else 0)


if __name__ == "__main__":
    main()
