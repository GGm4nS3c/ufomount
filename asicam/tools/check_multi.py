#!/usr/bin/env python3
"""Prueba de varios usuarios a la vez (PC + telefono) contra un servidor simulado local.

    python asicam/tools/check_multi.py

Levanta asicam_server.py --simulate y se conecta como el PC (cuadro completo) y como la app
del telefono (vista propia). No toca la Raspberry ni la montura reales.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.join(HERE, "..", "pi")
sys.path.insert(0, PI)
import asicam_server as S  # noqa: E402
import zwo_sdk as Z  # noqa: E402

HOST, CTRL, DATA, PTZ = "127.0.0.1", 15300, 15301, 15000
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print("  [%s] %s%s" % ("OK " if ok else "FALLA", name, (" - " + str(detail)) if detail else ""), flush=True)


class Ctrl:
    def __init__(self):
        self.s = socket.create_connection((HOST, CTRL), timeout=5)
        self.f = self.s.makefile("rb")

    def __call__(self, cmd, **kw):
        self.s.sendall((json.dumps(dict(kw, cmd=cmd)) + "\n").encode())
        return json.loads(self.f.readline().decode())

    def ptz(self, line):
        return self("ptz", line=line)["replies"][0]

    def mount(self):
        return self("status")["ptz"]

    def close(self):
        self.f.close()
        self.s.close()


class Data:
    def __init__(self, view=None):
        self.s = socket.create_connection((HOST, DATA), timeout=10)
        if view:
            self.view(view)
        self.f = self.s.makefile("rb", 1 << 20)

    def view(self, v):
        self.s.sendall((json.dumps({"view": v}) + "\n").encode())

    def frame(self):
        h = S.FRAME_HDR.unpack(self.f.read(S.FRAME_HDR.size))
        return h, self.f.read(h[15])

    def size(self, n=1):
        for _ in range(n):
            h, data = self.frame()
        assert len(data) == h[15] == h[7] * h[8] * (2 if h[10] == Z.IMG_RAW16 else 1)
        return h[7], h[8]

    def until(self, size, secs=6):
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs:
            if self.size() == size:
                return True
        return False

    def fps(self, n=20):
        t0 = time.monotonic()
        for _ in range(n):
            self.frame()
        return n / (time.monotonic() - t0)

    def close(self):
        self.f.close()
        self.s.close()


def unit():
    print("1) Vistas (calculo)")
    def hdr(w, h, t, n):
        return S.FRAME_HDR.pack(S.FRAME_MAGIC, 1, 48, 7, 1.0, 1000, 5, w, h, 1, t, 0, 0, 0, 0, n)
    img = np.arange(16 * 8, dtype=np.uint8).reshape(8, 16)
    h, d = S.apply_view(hdr(16, 8, Z.IMG_RAW8, 128), img.tobytes(), {"max_width": 8})
    f = S.FRAME_HDR.unpack(h)
    want = [(int(a) + int(b) + int(c) + int(e)) // 4 for a, b, c, e in
            zip(img[0::2, 0::2].ravel(), img[0::2, 1::2].ravel(), img[1::2, 0::2].ravel(), img[1::2, 1::2].ravel())]
    check("mitad de tamaño = promedio de 2x2", f[7:10] == (8, 4, 2) and f[15] == 32 and list(d) == want, f[7:10])
    im16 = (np.arange(128, dtype=np.uint16) * 500).reshape(8, 16)
    h, d = S.apply_view(hdr(16, 8, Z.IMG_RAW16, 256), im16.tobytes(), {"width": 8, "height": 4, "raw8": True})
    f = S.FRAME_HDR.unpack(h)
    check("recorte del centro y RAW16 a 8 bits", f[7:9] == (8, 4) and f[10] == Z.IMG_RAW8
          and d == (im16[2:6, 4:12] >> 8).astype(np.uint8).tobytes())
    bad = [b"hola", b"{}", b'{"view":5}', b'{"view":{"width":640}}', b'{"view":{"max_width":-4}}', b"\xff\xfe"]
    check("pedidos raros = cuadro completo", all(S.parse_view(b) is None for b in bad))


def run():
    print("2) PC y telefono mirando a la vez")
    pc, tel = Ctrl(), Ctrl()
    check("hello anuncia las vistas", tel("hello").get("views") is True)
    s0 = pc("get")["settings"]
    vpc = Data()
    check("PC: cuadro completo", vpc.until((1920, 1080)))
    small = {"max_width": 960, "raw8": True}
    focus = {"width": 640, "height": 480, "raw8": True}
    vtel = Data(small)
    check("telefono: su primer cuadro ya es el reducido", vtel.size() == (960, 540))
    sizes = {vpc.size() for _ in range(20)}
    check("el PC sigue en cuadro completo", sizes == {(1920, 1080)}, sizes)
    vtel.view(focus)
    ok = vtel.until((640, 480))
    sizes = {vpc.size() for _ in range(20)}
    check("enfoque en el telefono no cambia el PC", ok and sizes == {(1920, 1080)}, sizes)
    check("los ajustes de la camara no cambiaron", pc("get")["settings"] == s0)
    st = pc("status")
    check("el estado muestra a los dos", len(st["clients"]) == 2 and st["geometry"]["width"] == 1920, st["clients"])
    vpc.close()
    t0 = time.monotonic()
    while tel("status")["geometry"]["width"] != 640 and time.monotonic() - t0 < 6:
        vtel.frame()
    check("solo en enfoque: la camara lee nada mas el centro (rapido)", tel("status")["geometry"]["width"] == 640
          and vtel.until((640, 480)), "%.0f fps" % vtel.fps())
    vpc = Data()
    check("vuelve el PC: cuadro completo otra vez", vpc.until((1920, 1080)) and vtel.until((640, 480)))

    print("3) Uno con red lenta no frena al otro")
    lento = Data(small)                                   # no lee mas
    time.sleep(3)
    check("el PC mantiene sus cuadros", vpc.fps(30) > 9, "%.1f fps" % vpc.fps(20))
    lento.close()

    print("3b) Exposiciones largas")

    def arrives(us, **more):
        pc("set", settings=dict(more, exposure_us=us))
        t0 = time.monotonic()
        while time.monotonic() - t0 < us / 1e6 * 2 + 3:
            if vpc.frame()[0][5] == us:
                return True
        return False
    vpc.s.settimeout(8)
    try:
        ok = arrives(600000) and arrives(600000, gain=50) and arrives(600000, bandwidth=65)
    except OSError as e:
        ok = False
        print("     ", e)
    check("al cambiar exposicion, ganancia o ancho de banda siguen llegando", ok)
    vpc.close()
    vtel.close()
    time.sleep(6.5)                                       # la Pi suelta la camara
    vpc = Data()
    vpc.s.settimeout(8)
    try:
        ok = vpc.frame()[0][5] == 600000
    except OSError:
        ok = False
    check("abrir directo con una exposicion larga guardada entrega cuadros", ok)
    pc("set", settings={"exposure_us": 10000, "gain": 0, "bandwidth": 60})
    vtel = Data(small)

    print("4) Montura compartida")
    raw = socket.create_connection((HOST, PTZ), timeout=5)   # el programa del PC
    rf = raw.makefile("rb")
    rf.readline()

    def line(x):
        raw.sendall((x + "\n").encode())
        while True:
            r = rf.readline().decode().strip()
            if r.startswith(("OK", "ERR", "PONG", "attX")):
                return r
    line("RATE 90")
    line("LIMY 833 2333")
    tel.ptz("RATEX 185")
    tel.ptz("RATEY 277")
    check("la velocidad del telefono no cambia la del PC", "rateX=90 rateY=90" in line("STATUS"), line("STATUS"))
    tel.ptz("WDT 1000")
    tel.ptz("X 2500")
    line("Y 1600")
    time.sleep(0.4)
    m = pc.mount()
    check("cada uno mueve un eje a la vez", m["X"]["cur"] > 1530 and m["Y"]["cur"] > 1515, (m["X"]["cur"], m["Y"]["cur"]))
    tel.close()                                           # se va el telefono mientras movia X
    time.sleep(0.2)
    a = pc.mount()
    time.sleep(0.3)
    b = pc.mount()
    check("se va el telefono: para lo suyo y sigue lo del PC", a["X"]["cur"] == b["X"]["cur"]
          and b["Y"]["cur"] > a["Y"]["cur"], (a["X"]["cur"], b["X"]["cur"], a["Y"]["cur"], b["Y"]["cur"]))
    line("STOP")
    line("PARK")
    raw.close()
    tel = Ctrl()
    tel.close()
    t0 = time.monotonic()
    while pc.mount()["park"] != "aparcada" and time.monotonic() - t0 < 20:
        time.sleep(0.2)
    check("Aparcar termina aunque se vaya quien lo pidio y entren otros", pc.mount()["park"] == "aparcada",
          "%.1f s" % (time.monotonic() - t0))
    check("otro usuario puede encender", pc.ptz("UNPARK") == "OK UNPARK")
    for x in (vpc, vtel, pc):
        x.close()


def main():
    unit()
    cfg = os.path.join(tempfile.mkdtemp(prefix="asicam-multi-"), "settings.json")
    proc = subprocess.Popen([sys.executable, os.path.join(PI, "asicam_server.py"), "--simulate", "--bind", HOST,
                             "--config", cfg, "--ptz", "on", "--ctrl-port", str(CTRL), "--data-port", str(DATA),
                             "--ptz-port", str(PTZ)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    try:
        run()
    finally:
        proc.terminate()
        proc.wait(10)
    bad = [n for n, ok in results if not ok]
    print("\nRESUMEN: %d pruebas, %d fallas%s" % (len(results), len(bad), (": " + "; ".join(bad)) if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
