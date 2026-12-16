package com.ufomount.foco.core;

import java.io.IOException;

/**
 * Mueve la montura mientras se mantiene apretada una direccion, en un hilo propio (la red
 * nunca bloquea la pantalla).
 *
 * set(dx, dy) dice hacia donde se quiere ir (-1, 0, +1 por eje; dy +1 = arriba). El hilo manda
 * solo los cambios, y mientras algo se mueve manda un PING cada 300 ms: si el telefono pierde la
 * red, el watchdog de la Pi (1 s) para la montura solo. Tambien consulta la posicion dos veces
 * por segundo para mostrarla.
 */
public final class Jogger {
    public interface Listener {
        /** Estado nuevo (null = la Pi no tiene montura). Llega desde el hilo del jogger. */
        void onMountState(Mount.State s, String error);
    }

    private static final long KEEPALIVE_MS = 300;
    private static final long STATE_MS = 500;

    private final Mount mount;
    private final Listener listener;
    private final Thread thread;
    private boolean running = true;
    private boolean dirty;
    private int wantX;
    private int wantY;
    private double speed;
    private boolean stopNow;
    private Boolean parkNow;                  // true = aparcar, false = encender

    // solo el hilo del jogger
    private int sentX;
    private int sentY;
    private double sentSpeed = -1;
    private int sentGen;
    private long lastCmd;
    private long lastState;

    public Jogger(Mount mount, double speed, Listener listener) {
        this.mount = mount;
        this.speed = speed;
        this.listener = listener;
        thread = new Thread(new Runnable() {
            @Override
            public void run() {
                loop();
            }
        }, "montura");
        thread.setDaemon(true);
        thread.start();
    }

    public synchronized void set(int dx, int dy) {
        if (dx != wantX || dy != wantY) {
            wantX = dx;
            wantY = dy;
            dirty = true;
            notifyAll();
        }
    }

    public synchronized void setSpeed(double degPerS) {
        speed = degPerS;
        dirty = true;
        notifyAll();
    }

    /** Para la montura ya (STOP) y suelta las direcciones. */
    public synchronized void stopAll() {
        wantX = 0;
        wantY = 0;
        stopNow = true;
        dirty = true;
        notifyAll();
    }

    /** Aparcar (true) o encender (false). */
    public synchronized void park(boolean on) {
        wantX = 0;
        wantY = 0;
        parkNow = on;
        dirty = true;
        notifyAll();
    }

    /** Termina el hilo; antes para los ejes que movia este telefono (no los de otro usuario,
     *  ni un aparcado en curso). Espera hasta 1 s. */
    public void close() {
        synchronized (this) {
            wantX = 0;
            wantY = 0;
            running = false;
            notifyAll();
        }
        try {
            thread.join(1000);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private void loop() {
        while (true) {
            int wx;
            int wy;
            double sp;
            boolean stop;
            boolean alive;
            Boolean park;
            synchronized (this) {
                if (running && !dirty) {
                    try {
                        wait(100);
                    } catch (InterruptedException e) {
                        running = false;
                    }
                }
                dirty = false;
                wx = wantX;
                wy = wantY;
                sp = speed;
                stop = stopNow;
                stopNow = false;
                park = parkNow;
                parkNow = null;
                alive = running;
            }
            long now = System.currentTimeMillis();
            try {
                if (!alive) {
                    if (sentX != 0) mount.jog('X', 0);
                    if (sentY != 0) mount.jog('Y', 0);
                    return;
                }
                if (mount.generation() != sentGen) {
                    sentX = sentY = 0;           // conexion nueva: la Pi ya paro lo anterior
                }
                boolean sent = false;
                if (stop) {
                    mount.stop();
                    sentX = sentY = 0;
                    sent = true;
                }
                if ((wx != 0 || wy != 0) && (sentX == 0 && sentY == 0 || sp != sentSpeed)) {
                    mount.prepare(sp);           // al empezar a mover, o si cambio la velocidad
                    sentSpeed = sp;
                    sent = true;
                }
                if (wx != sentX) {
                    mount.jog('X', wx);
                    sentX = wx;
                    sent = true;
                }
                if (wy != sentY) {
                    mount.jog('Y', wy);
                    sentY = wy;
                    sent = true;
                }
                if (park != null) {
                    mount.park(park);
                    lastState = 0;               // mostrar el cambio enseguida
                    sent = true;
                }
                if (sent) {
                    sentGen = mount.generation();
                    lastCmd = now;
                } else if ((sentX != 0 || sentY != 0) && now - lastCmd >= KEEPALIVE_MS) {
                    mount.line("PING");          // mantiene vivo el watchdog mientras se aprieta
                    lastCmd = now;
                }
                if (now - lastState >= STATE_MS) {
                    lastState = now;
                    listener.onMountState(mount.state(), null);
                }
            } catch (AsiCamLink.ServerError e) {
                lastState = now;
                sentX = sentY = 0;
                listener.onMountState(null, e.getMessage());
                pause(1000);
            } catch (IOException e) {
                // sin red: la Pi para sola por el watchdog; se reintenta lo que falte
                sentX = sentY = 0;
                sentSpeed = -1;
                lastState = now;
                listener.onMountState(null, e.getMessage());
                pause(500);
            }
        }
    }

    private void pause(long ms) {
        synchronized (this) {
            if (!running) return;
            try {
                wait(ms);
            } catch (InterruptedException e) {
                running = false;
            }
        }
    }
}
