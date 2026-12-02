package com.ufomount.foco;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;

/**
 * Cruz para mover la montura: apretar un borde la mueve hacia ese lado mientras se mantiene
 * apretado; en diagonal mueve los dos ejes. Se puede deslizar el dedo para cambiar de direccion.
 * Al soltar, se para. Un toque en el centro cambia la velocidad.
 */
public class DpadView extends View {
    public interface Listener {
        void onDirection(int dx, int dy);    // dy +1 = arriba

        void onCenterTap();
    }

    private static final float DEAD = 0.28f;   // centro (fraccion del radio): no mueve

    private final float d;
    private final Paint disc = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint arm = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint armOn = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint arrow = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint label = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();
    private Listener listener;
    private int dx;
    private int dy;
    private boolean centerDown;
    private boolean active = true;
    private String center = "";

    public DpadView(Context ctx) {
        super(ctx);
        d = ctx.getResources().getDisplayMetrics().density;
        disc.setColor(0x66000000);
        ring.setColor(0x55E4E9ED);
        ring.setStyle(Paint.Style.STROKE);
        ring.setStrokeWidth(1.2f * d);
        arm.setColor(0x40E4E9ED);
        armOn.setColor(0xCC64B5F6);
        arrow.setColor(0xEEE4E9ED);
        label.setColor(0xFFE4E9ED);
        label.setTextAlign(Paint.Align.CENTER);
        label.setTextSize(12 * d);
        label.setFakeBoldText(true);
        setHapticFeedbackEnabled(true);
        setContentDescription("Cruz para mover la montura");
    }

    public void setListener(Listener l) {
        listener = l;
    }

    /** Sin montura: se ve apagada y no responde. */
    public void setActive(boolean on) {
        if (on == active) return;
        active = on;
        if (!on) release();
        setAlpha(on ? 1f : 0.35f);
        invalidate();
    }

    public void setCenterText(String t) {
        if (t == null) t = "";
        if (!t.equals(center)) {
            center = t;
            invalidate();
        }
    }

    private void release() {
        centerDown = false;
        emit(0, 0);
    }

    private void emit(int x, int y) {
        if (x == dx && y == dy) return;
        dx = x;
        dy = y;
        if (x != 0 || y != 0) performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
        invalidate();
        if (listener != null) listener.onDirection(x, y);
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (!active) return false;
        float cx = getWidth() / 2f;
        float cy = getHeight() / 2f;
        float r = Math.min(cx, cy);
        float x = (e.getX() - cx) / r;
        float y = (cy - e.getY()) / r;
        float len = (float) Math.hypot(x, y);
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                getParent().requestDisallowInterceptTouchEvent(true);
                if (len > 1.05f) return false;          // fuera del circulo: para la imagen
                centerDown = len < DEAD;
                // fallthrough
            case MotionEvent.ACTION_MOVE:
                if (len < DEAD) {
                    emit(0, 0);
                } else {
                    centerDown = false;
                    // 8 sectores de 45°: bordes = un eje, esquinas = los dos
                    double a = Math.toDegrees(Math.atan2(y, x));
                    int sector = (int) Math.round(a / 45.0);
                    int[][] dirs = {{1, 0}, {1, 1}, {0, 1}, {-1, 1}, {-1, 0}, {-1, -1}, {0, -1}, {1, -1}};
                    int[] dir = dirs[(sector + 8) % 8];
                    emit(dir[0], dir[1]);
                }
                return true;
            case MotionEvent.ACTION_UP:
                boolean tap = centerDown && len < DEAD;
                release();
                if (tap && listener != null) listener.onCenterTap();
                return true;
            case MotionEvent.ACTION_CANCEL:
                release();
                return true;
            default:
                return true;
        }
    }

    @Override
    protected void onDraw(Canvas c) {
        float cx = getWidth() / 2f;
        float cy = getHeight() / 2f;
        float r = Math.min(cx, cy) - ring.getStrokeWidth();
        c.drawCircle(cx, cy, r, disc);
        c.drawCircle(cx, cy, r, ring);
        float w = r * 0.30f;                    // medio ancho de cada brazo
        // los cuatro brazos (derecha, arriba, izquierda, abajo) y las esquinas encendidas
        int[][] arms = {{1, 0}, {0, 1}, {-1, 0}, {0, -1}};
        for (int[] a : arms) {
            boolean on = (a[0] != 0 && a[0] == dx) || (a[1] != 0 && a[1] == dy);
            float ax = cx + a[0] * r * 0.62f;
            float ay = cy - a[1] * r * 0.62f;
            float hw = a[0] != 0 ? r * 0.34f : w;
            float hh = a[0] != 0 ? w : r * 0.34f;
            c.drawRoundRect(ax - hw, ay - hh, ax + hw, ay + hh, 6 * d, 6 * d, on ? armOn : arm);
            // flecha hacia afuera
            float tip = r * 0.86f;
            float base = r * 0.60f;
            float half = r * 0.16f;
            path.reset();
            if (a[0] != 0) {
                path.moveTo(cx + a[0] * tip, cy);
                path.lineTo(cx + a[0] * base, cy - half);
                path.lineTo(cx + a[0] * base, cy + half);
            } else {
                path.moveTo(cx, cy - a[1] * tip);
                path.lineTo(cx - half, cy - a[1] * base);
                path.lineTo(cx + half, cy - a[1] * base);
            }
            path.close();
            c.drawPath(path, arrow);
        }
        c.drawCircle(cx, cy, r * DEAD, centerDown ? armOn : arm);
        if (!center.isEmpty()) {
            c.drawText(center, cx, cy - (label.descent() + label.ascent()) / 2, label);
        }
    }
}
