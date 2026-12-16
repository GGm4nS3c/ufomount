import com.ufomount.foco.core.AsiCamLink;
import com.ufomount.foco.core.Discovery;
import com.ufomount.foco.core.Focus;
import com.ufomount.foco.core.Frame;
import com.ufomount.foco.core.Jogger;
import com.ufomount.foco.core.MiniJson;
import com.ufomount.foco.core.Mount;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Prueba en el PC del nucleo de la app (el mismo codigo que corre en Android).
 *  Uso: java -cp build/desktop DesktopTest [IP o red, p. ej. 192.168.201.0] [montura]
 *  Cambia ajustes de la camara un momento y al final los deja como estaban. Con "montura"
 *  tambien prueba la cruz: MUEVE LOS SERVOS (pensado para el simulador). */
public class DesktopTest {
    static int total;
    static int fails;

    static void check(String name, boolean ok, String detail) {
        total++;
        if (!ok) fails++;
        System.out.println("  [" + (ok ? "OK " : "FALLA") + "] " + name
                + (detail == null || detail.isEmpty() ? "" : " - " + detail));
    }

    static boolean moveMount;

    public static void main(String[] args) throws Exception {
        String target = args.length > 0 ? args[0] : "";
        moveMount = args.length > 1 && "montura".equals(args[1]);

        System.out.println("1) JSON y redes");
        String js = "{\"a\":1,\"b\":[true,null,\"x\\\"y\"],\"c\":2.5,\"d\":{\"e\":-3}}";
        check("JSON ida y vuelta", MiniJson.stringify(MiniJson.parse(js)).equals(js), null);
        check("192.168.201.0 recorre 254 direcciones",
                Discovery.expandTargets(Arrays.asList("192.168.201.0")).size() == 254, null);
        check("IP:puerto recorre su red", Discovery.expandTargets(Arrays.asList("192.168.201.46:5000")).size() == 254, null);
        check("nombre de equipo tal cual",
                Discovery.expandTargets(Arrays.asList("astroberry.local")).equals(Arrays.asList("astroberry.local")), null);
        check("IP invalida se ignora", Discovery.expandTargets(Arrays.asList("300.1.1.1")).isEmpty(), null);

        System.out.println("2) Busqueda");
        long t0 = System.currentTimeMillis();
        List<Discovery.Server> found = Discovery.find(
                target.isEmpty() ? Collections.<String>emptyList() : Arrays.asList(target), 1500, true);
        check("encuentra el servidor", !found.isEmpty(),
                found + String.format(" en %.1f s", (System.currentTimeMillis() - t0) / 1000.0));
        if (found.isEmpty()) {
            end();
            return;
        }
        Discovery.Server sv = found.get(0);
        for (Discovery.Server s : found) {
            if (s.ip.equals(target)) sv = s;   // si se dio una IP exacta, esa (no otra que contesto)
        }
        System.out.println("     servidor elegido: " + sv);

        System.out.println("3) Control");
        AsiCamLink link = new AsiCamLink(sv.ip);
        Map<String, Object> h = link.hello();
        check("hello", "asicam".equals(h.get("server")), "version " + h.get("version") + ", equipo " + h.get("host"));
        Map<String, Object> cam = MiniJson.getMap(link.info(), "camera");
        check("info de la camara", cam != null, cam == null ? "" : cam.get("name") + " " + cam.get("max_width") + "x" + cam.get("max_height"));
        if (cam == null) {
            link.close();
            end();
            return;
        }
        int maxW = (int) MiniJson.getLong(cam, "max_width", 1920);
        int maxH = (int) MiniJson.getLong(cam, "max_height", 1080);
        Map<String, Object> original = link.settings();
        try {
            Map<String, Object> bad = new HashMap<>();
            bad.put("gain", -1L);
            link.set(bad);
            check("valor invalido -> error del servidor", false, null);
        } catch (AsiCamLink.ServerError e) {
            check("valor invalido -> error del servidor", true, e.getMessage());
        }

        final List<Frame> frames = Collections.synchronizedList(new ArrayList<Frame>());
        link.startStream(new AsiCamLink.Listener() {
            @Override
            public void onFrame(Frame f) {
                frames.add(f);
                if (frames.size() > 60) frames.remove(0);
            }

            @Override
            public void onStream(boolean connected, String detail) {
                System.out.println("     flujo: " + (connected ? "conectado" : "cortado (" + detail + ")"));
            }
        });
        try {
            System.out.println("4) Modo Completa (bin 2)");
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("image_type", "RAW8");
            m.put("bin", 2L);
            m.put("width", 0L);
            m.put("height", 0L);
            m.put("start_x", -1L);
            m.put("start_y", -1L);
            m.put("exposure_us", 10000L);
            m.put("auto_exposure", false);
            link.set(m);
            Frame f = waitFrame(frames, maxW / 2, maxH / 2, 10000);
            check("cuadros de " + maxW / 2 + "x" + maxH / 2, f != null,
                    f == null ? "" : "exposicion " + f.exposureUs + " us, " + f.payloadSize + " bytes");
            if (f != null) {
                byte[] g = f.gray8();
                long sum = 0;
                for (byte b : g) sum += b & 0xff;
                System.out.println(String.format("     imagen real: brillo medio %.1f, nitidez %.2f",
                        sum / (double) g.length, Focus.sharpness(g, f.width, f.height)));
                int[] lut = Focus.lut(g, f.width, f.height, true);
                check("tabla de grises estirada", lut.length == 256 && (lut[255] & 0xff) == 255, null);
            }
            // la imagen real puede estar negra (de noche): la nitidez se prueba con bordes sinteticos
            byte[] syn = synthetic(640, 480);
            double s0 = Focus.sharpness(syn, 640, 480);
            double s1 = Focus.sharpness(boxBlur(syn, 640, 480, 1), 640, 480);
            double s2 = Focus.sharpness(boxBlur(syn, 640, 480, 3), 640, 480);
            check("la nitidez baja al desenfocar, y baja mas cuanto mas borroso", s0 > s1 && s1 > s2,
                    String.format("%.1f -> %.1f -> %.1f", s0, s1, s2));
            byte[] darker = new byte[syn.length];
            for (int i = 0; i < syn.length; i++) darker[i] = (byte) ((syn[i] & 0xff) / 2);
            double sd = Focus.sharpness(darker, 640, 480);
            check("casi no cambia con la exposicion (misma imagen, mitad de brillo)", Math.abs(sd - s0) / s0 < 0.15,
                    String.format("%.1f vs %.1f", s0, sd));

            System.out.println("5) Modo Enfoque (recorte central 640x480 a resolucion real)");
            m = new LinkedHashMap<>();
            m.put("bin", 1L);
            m.put("width", 640L);
            m.put("height", 480L);
            m.put("start_x", -1L);
            m.put("start_y", -1L);
            link.set(m);
            f = waitFrame(frames, 640, 480, 10000);
            check("cuadros de 640x480", f != null, null);
            if (f != null) {
                long seq0 = f.seq;
                Thread.sleep(3000);
                Frame last = lastFrame(frames);
                double fps = (last.seq - seq0) / 3.0;
                check("fps del recorte", fps > 5, String.format("%.1f fps, %.0f Mbit/s", fps, fps * 640 * 480 * 8 / 1e6));
                check("nitidez medida en el recorte", Focus.sharpness(last.gray8(), last.width, last.height) > 0, null);
            }

            if (MiniJson.getBool(h, "views")) {
                System.out.println("5b) Vista propia (sin cambiar la camara a los demas)");
                link.set(original);
                Map<String, Object> vw = new LinkedHashMap<>();
                vw.put("max_width", 960L);
                vw.put("raw8", true);
                link.setView(vw);
                f = waitFrame(frames, maxW / 2, maxH / 2, 8000);
                check("imagen reducida por la Pi", f != null, null);
                vw = new LinkedHashMap<>();
                vw.put("width", 640L);
                vw.put("height", 480L);
                link.setView(vw);
                f = waitFrame(frames, 640, 480, 8000);
                check("recorte del centro por la Pi", f != null, null);
                check("los ajustes de la camara no cambian", MiniJson.stringify(link.settings()).equals(
                        MiniJson.stringify(original)), null);
                link.setView(null);
            }

            System.out.println("6) Exposicion y ganancia");
            m = new LinkedHashMap<>();
            m.put("exposure_us", 5000L);
            m.put("gain", 50L);
            m.put("auto_exposure", false);
            m.put("auto_gain", false);
            link.set(m);
            f = null;
            long t1 = System.currentTimeMillis();
            while (System.currentTimeMillis() - t1 < 6000) {
                Frame x = lastFrame(frames);
                if (x != null && x.exposureUs == 5000 && x.gain == 50) {
                    f = x;
                    break;
                }
                Thread.sleep(50);
            }
            check("exposicion 5 ms y ganancia 50 llegan en los cuadros", f != null, null);
        } finally {
            link.stopStream();
            Map<String, Object> back = link.set(original);
            boolean same = true;
            for (String k : original.keySet()) {
                Object x = original.get(k);
                Object y = back.get(k);
                if (x == null ? y != null : !x.equals(y)) {
                    same = false;
                    System.out.println("     distinto: " + k + " " + x + " -> " + y);
                }
            }
            check("ajustes originales restaurados", same, null);
            if (moveMount) testMount(link);
            link.close();
        }
        end();
    }

    /** La cruz de la app: mover mientras se aprieta, parar al soltar, watchdog si se corta la red.
     *  MUEVE LA MONTURA: solo con "montura" como segundo argumento (pensado para el simulador). */
    static void testMount(AsiCamLink link) throws Exception {
        System.out.println("6) Montura (cruz)");
        // la busqueda tambien encuentra la Pi real: solo se mueve la montura del simulador
        Map<String, Object> cam = MiniJson.getMap(link.info(), "camera");
        String name = cam == null ? "" : MiniJson.getString(cam, "name", "");
        boolean sim = name.startsWith("Simulador");
        check("la montura de prueba es la del simulador", sim, sim ? name : name + " en " + link.host
                + ": NO se mueve (la cruz se prueba solo contra asicam_server.py --simulate)");
        if (!sim) return;
        Mount m = new Mount(link);
        Mount.State s0 = m.state();
        check("la Raspberry tiene montura", s0 != null, s0 == null ? "" : String.format("giro %+.1f°, incl. %+.1f°",
                s0.panDeg(), s0.tiltDeg()));
        if (s0 == null) return;
        m.line("X 1500");
        m.line("Y 1500");
        waitStill(m, 8000);
        final List<Mount.State> states = Collections.synchronizedList(new ArrayList<Mount.State>());
        Jogger j = new Jogger(m, 25.0, new Jogger.Listener() {
            @Override
            public void onMountState(Mount.State s, String error) {
                if (s != null) states.add(s);
            }
        });
        Mount.State a = m.state();
        j.set(1, 0);                                   // borde derecho
        Thread.sleep(1500);
        Mount.State b = m.state();
        check("derecha: el giro aumenta mientras se aprieta", b.panDeg() > a.panDeg() + 10 && b.moving,
                String.format("%+.1f° -> %+.1f°", a.panDeg(), b.panDeg()));
        j.set(0, 0);                                   // soltar
        Thread.sleep(400);
        Mount.State c = m.state();
        Thread.sleep(500);
        Mount.State d = m.state();
        check("al soltar se para", !c.moving && c.x == d.x, String.format("%+.1f°", d.panDeg()));
        j.set(0, 1);                                   // borde de arriba
        Thread.sleep(1000);
        Mount.State e = m.state();
        check("arriba: la inclinacion aumenta", e.tiltDeg() > d.tiltDeg() + 8, String.format("%+.1f° -> %+.1f°",
                d.tiltDeg(), e.tiltDeg()));
        j.set(-1, -1);                                 // esquina de abajo a la izquierda: los dos ejes
        Thread.sleep(800);
        Mount.State f = m.state();
        check("diagonal mueve los dos ejes", f.panDeg() < e.panDeg() - 5 && f.tiltDeg() < e.tiltDeg() - 5,
                String.format("giro %+.1f° -> %+.1f°, incl. %+.1f° -> %+.1f°", e.panDeg(), f.panDeg(),
                        e.tiltDeg(), f.tiltDeg()));
        j.set(1, 0);
        Thread.sleep(2500);                            // mas que el watchdog: los PING lo mantienen vivo
        Mount.State g = m.state();
        check("mantener apretado mas de 1 s sigue moviendo (PING)", g.moving, String.format("%+.1f°", g.panDeg()));
        j.stopAll();
        Thread.sleep(400);
        check("STOP para todo", !m.state().moving, null);
        int seen = states.size();
        check("la posicion llega sola dos veces por segundo", seen >= 10, seen + " lecturas");
        j.set(-1, 0);
        Thread.sleep(500);
        j.close();                                     // como salir de la app moviendo
        Thread.sleep(300);
        check("al cerrar la app moviendo, se para", !m.state().moving, null);
        // watchdog: empieza a mover y deja de mandar (como si se cortara la WiFi)
        m.prepare(25.0);
        m.jog('X', 1);
        Thread.sleep(1800);
        check("sin señal del telefono, la Pi para sola (watchdog 1 s)", !m.state().moving, null);
        testShared(link, m);
        m.line("X 1500");
        m.line("Y 1500");
        waitStill(m, 15000);
        Mount.State z = m.state();
        check("vuelve al centro", z.x == 1500 && z.y == 1500, null);
    }

    static String waitPark(Mount m, String want, long ms) throws Exception {
        long t0 = System.currentTimeMillis();
        while (System.currentTimeMillis() - t0 < ms && !want.equals(m.state().park)) Thread.sleep(100);
        return m.state().park;
    }

    /** Aparcar / Encender y la convivencia con otro usuario (el PC). Solo simulador. */
    static void testShared(AsiCamLink link, Mount m) throws Exception {
        System.out.println("7) Aparcar y otro usuario a la vez");
        final List<Mount.State> seen = Collections.synchronizedList(new ArrayList<Mount.State>());
        Jogger j = new Jogger(m, 25.0, new Jogger.Listener() {
            @Override
            public void onMountState(Mount.State s, String error) {
                if (s != null) seen.add(s);
            }
        });
        AsiCamLink pcLink = new AsiCamLink(link.host);
        Mount pc = new Mount(pcLink);
        pc.prepare(8.0);
        j.set(1, 0);
        Thread.sleep(300);
        pc.jog('Y', 1);
        int x0 = m.state().x;
        int y0 = m.state().y;
        Thread.sleep(600);
        Mount.State s = m.state();
        check("el PC y el telefono mueven un eje cada uno", s.x != x0 && s.y > y0, "X " + x0 + "->" + s.x + ", Y " + y0 + "->" + s.y);
        double v = Math.abs(s.x - x0) / Mount.X_US_PER_DEG / 0.6;
        check("cada uno con su velocidad (telefono 25°/s)", v > 18 && v < 40, String.format("%.0f°/s", v));
        j.close();                                     // se cierra la app
        Mount.State a = m.state();
        Thread.sleep(300);
        Mount.State b = m.state();
        check("al cerrar la app sigue lo que mueve el PC", a.x == b.x && b.y > a.y, "Y " + a.y + "->" + b.y);
        pc.stop();

        j = new Jogger(m, 25.0, new Jogger.Listener() {
            @Override
            public void onMountState(Mount.State st, String error) {
            }
        });
        j.park(true);
        Thread.sleep(700);
        check("Aparcar desde el telefono", "aparcando".equals(m.state().park), m.state().park);
        j.stopAll();
        Thread.sleep(400);
        check("Parar lo cancela", "no".equals(m.state().park), m.state().park);
        j.park(true);
        Thread.sleep(700);
        j.close();                                     // salir de la app a medio aparcar
        check("aparcar termina aunque se cierre la app", "aparcada".equals(waitPark(m, "aparcada", 25000)),
                String.format("incl. %+.0f°", m.state().tiltDeg()));
        check("aparcada: la cruz queda bloqueada", m.state().parked(), null);
        j = new Jogger(m, 25.0, new Jogger.Listener() {
            @Override
            public void onMountState(Mount.State st, String error) {
            }
        });
        j.park(false);
        Thread.sleep(500);
        waitPark(m, "no", 20000);
        check("Encender: mira al horizonte", Math.abs(m.state().tiltDeg()) < 0.5, String.format("%+.1f°", m.state().tiltDeg()));
        j.close();
        pcLink.close();
    }

    static void waitStill(Mount m, long ms) throws Exception {
        long t0 = System.currentTimeMillis();
        while (System.currentTimeMillis() - t0 < ms) {
            m.line("PING");          // "status" no alimenta el watchdog: sin esto para a mitad de camino
            if (!m.state().moving) return;
            Thread.sleep(100);
        }
    }

    static Frame lastFrame(List<Frame> frames) {
        synchronized (frames) {
            return frames.isEmpty() ? null : frames.get(frames.size() - 1);
        }
    }

    static Frame waitFrame(List<Frame> frames, int w, int h, long ms) throws InterruptedException {
        long t0 = System.currentTimeMillis();
        while (System.currentTimeMillis() - t0 < ms) {
            Frame f = lastFrame(frames);
            if (f != null && f.width == w && f.height == h) return f;
            Thread.sleep(50);
        }
        return null;
    }

    /** Escena con bordes: rectangulos de distintos grises (sin aleatoriedad). */
    static byte[] synthetic(int w, int h) {
        byte[] g = new byte[w * h];
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                int v = 60 + ((x / 23) * 37 + (y / 17) * 53) % 150;
                g[y * w + x] = (byte) v;
            }
        }
        return g;
    }

    static byte[] boxBlur(byte[] g, int w, int h, int r) {
        byte[] o = new byte[g.length];
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                int s = 0;
                int n = 0;
                for (int dy = -r; dy <= r; dy++) {
                    int yy = y + dy;
                    if (yy < 0 || yy >= h) continue;
                    for (int dx = -r; dx <= r; dx++) {
                        int xx = x + dx;
                        if (xx < 0 || xx >= w) continue;
                        s += g[yy * w + xx] & 0xff;
                        n++;
                    }
                }
                o[y * w + x] = (byte) (s / n);
            }
        }
        return o;
    }

    static void end() {
        System.out.println("\nRESUMEN: " + total + " pruebas, " + fails + " fallas");
        System.exit(fails == 0 ? 0 : 1);
    }
}
