package com.ufomount.foco.core;

import java.io.IOException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * La montura (servos X e Y) a traves del canal de control de asicam (5300, comando "ptz").
 *
 * Usa ese canal y no el puerto PTZ 5000 porque el 5000 acepta un solo cliente: si el telefono
 * se conectara ahi, el PC perderia la montura. Las lineas son las mismas del firmware
 * (X/Y pulso, SX/SY, STOP, RATEX/RATEY, WDT, PING). Los numeros son los de scripts/ptz_gui.py.
 */
public final class Mount {
    public static final int US_MIN = 500;
    public static final int US_MAX = 2500;
    public static final double X_US_PER_DEG = (US_MAX - US_MIN) / 270.0;   // ~7,41
    public static final double Y_US_PER_DEG = (US_MAX - US_MIN) / 180.0;   // ~11,1
    public static final boolean INVERT_X = true;    // el servo X gira al reves (subir el pulso = izquierda)
    public static final int WDT_MS = 1000;           // el mismo watchdog que pone el PC
    public static final String[] SPEED_NAMES = {"Fino", "Normal", "Avión"};
    public static final double[] SPEEDS = {2.0, 8.0, 25.0};               // grados/s

    private final AsiCamLink link;

    public Mount(AsiCamLink link) {
        this.link = link;
    }

    /** Posicion y estado de la montura (de "status"). */
    public static final class State {
        public final int x;
        public final int y;
        public final boolean moving;

        State(int x, int y, boolean moving) {
            this.x = x;
            this.y = y;
            this.moving = moving;
        }

        public double panDeg() {
            return usToDeg(x, 'X');
        }

        public double tiltDeg() {
            return usToDeg(y, 'Y');
        }
    }

    public static double usToDeg(int us, char axis) {
        if (axis == 'X') {
            double d = (us - (US_MIN + US_MAX) / 2.0) / X_US_PER_DEG;
            return INVERT_X ? -d : d;
        }
        return (us - (US_MIN + US_MAX) / 2.0) / Y_US_PER_DEG;
    }

    /** Una linea de comando; devuelve las respuestas. Lanza ServerError si la Pi no tiene montura. */
    @SuppressWarnings("unchecked")
    public List<String> line(String l) throws IOException {
        Map<String, Object> p = new HashMap<>();
        p.put("line", l);
        Object r = link.request("ptz", p).get("replies");
        List<String> out = new ArrayList<>();
        if (r instanceof List) {
            for (Object o : (List<Object>) r) out.add(String.valueOf(o));
        }
        return out;
    }

    /** Estado actual, o null si la Pi no tiene control de la montura. */
    public State state() throws IOException {
        Map<String, Object> p = MiniJson.getMap(link.status(), "ptz");
        if (p == null) return null;
        Map<String, Object> x = MiniJson.getMap(p, "X");
        Map<String, Object> y = MiniJson.getMap(p, "Y");
        if (x == null || y == null) return null;
        return new State((int) MiniJson.getLong(x, "cur", 1500), (int) MiniJson.getLong(y, "cur", 1500),
                MiniJson.getBool(p, "moving"));
    }

    /** Velocidad de los dos ejes y watchdog; antes de mover. */
    public void prepare(double degPerS) throws IOException {
        line("WDT " + WDT_MS);
        line("RATEX " + Math.max(5, (int) (degPerS * X_US_PER_DEG)));
        line("RATEY " + Math.max(5, (int) (degPerS * Y_US_PER_DEG)));
    }

    /**
     * Mueve un eje hacia un lado hasta que se pare (dir = +1 / -1) o lo para (dir = 0).
     * X: +1 = derecha. Y: +1 = arriba (cielo). La Pi respeta los limites del tilt.
     */
    public void jog(char axis, int dir) throws IOException {
        if (dir == 0) {
            line(axis == 'X' ? "SX" : "SY");
            return;
        }
        int d = axis == 'X' && INVERT_X ? -dir : dir;
        line(axis + " " + (d > 0 ? US_MAX : US_MIN));
    }

    public void stop() throws IOException {
        line("STOP");
    }
}
