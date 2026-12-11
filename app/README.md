# UFOMOUNT: montura y cámara en un solo programa

Programa único para usar la montura ufomount con la **Raspberry**: la Pi maneja los servos
(PWM por hardware) y transmite la cámara ZWO ASI220MM Mini. El Arduino queda como respaldo
con `UfomountPTZ.exe` (release `v4.1`).

Al abrir aparece un menú con tres modos (teclas 1, 2, 3):

| Modo | Qué muestra |
|---|---|
| **Montura** | Solo el control PTZ: velocidades, posición de los ejes X e Y (diales), ir a, aparcar, límites del tilt, mando. Se conecta solo si la Raspberry responde. Aquí irán mapas, calibración al norte, etc. |
| **Cámara** | Solo la cámara: vista en vivo, histograma, exposición, ganancia, formato, foto FITS/PGM y video `.ser`. |
| **Montura completa** | Cámara y montura en una ventana. Una sola barra: **Buscar** encuentra la Raspberry y conecta; **Conectar** / **Desconectar** manejan las dos. La montura funciona aunque la Pi no tenga la cámara enchufada; la cámara se reintenta sola cada 8 s. La división entre los paneles se arrastra. |

El botón **◂ Menú** vuelve al menú en cualquier modo; al salir de un modo la montura recibe STOP.

**Buscar** recorre la red local y también las redes donde ya se usó la Pi. Si la Pi está en
otra red (por ejemplo detrás de un router, en `192.168.201.x`), escribir una IP de esa red
(`192.168.201.0`) en el campo **Raspberry** (o **Puerto** en el modo Montura) y pulsar
**Buscar**: recorre esa red completa y conecta al encontrarla. Después la recuerda.

## Conexión directa, sin router

Si no hay un router que entregue IP por DHCP (cable directo del PC a la montura, o un switch
solo), usar **Conexión directa (sin router)** en el menú, o **Sin router…** en Montura completa:

1. Conectar el cable, abrir la ventana y elegir el puerto Ethernet que diga *listo*. Con el
   cable recién conectado, Windows tarda hasta un minuto en darse cuenta de que no hay DHCP.
2. **Activar** y aceptar el aviso de administrador de Windows. El programa le pone al puerto la
   IP `192.168.77.1` (u otra si choca) y le entrega una a la Raspberry (`192.168.77.10`…).
3. Cuando la Raspberry contesta, queda seleccionada; en Montura completa se conecta sola. Si
   en 45 s no aparece, desconectar y conectar el cable de la montura.
4. **Detener**, o cerrar UFOMOUNT, deja el puerto como estaba. Cerrar solo la ventana no detiene.

La montura se alimenta por el mismo cable (PoE de 24 V) y el PC no da corriente por la red: el
inyector PoE va en el medio, **PC → LAN del inyector → PoE del inyector → montura**. Con el
inyector pasivo de 2 pares la red queda en 100 Mbps (unos 5 fps a 1080p completo).

Solo le entrega IP a la montura (por el fabricante de su MAC: Raspberry Pi o la shield del
Arduino). No arranca si el puerto ya recibe IP de un router, tiene puerta de enlace o contesta
otro servidor DHCP: en ese caso se usa **Buscar**. Por ese cable no hay internet. En la Raspberry
no se cambia nada. La IP es temporal (se borra al reiniciar el PC); también se agrega una regla de
firewall para UDP 67, que se quita al detener. Si el PC se apaga de golpe, la regla queda hasta
la próxima vez que se use. Solo Windows.

Prueba (no cambia Windows ni usa la red):

```bash
python app/test_direct.py
```

## Aparcar y encender

El botón **Aparcar** (bajo *Ir* y *Centrar*) es el apagado correcto de la montura: X va al
centro, después Y sube a +90° (mirando al cielo) a 15 °/s y los servos se sueltan, con la cámara
apoyada sobre la PTZ. Ahí se puede cortar la energía. El botón pasa a **Encender**, que baja Y a
0° (horizonte) sin saltos. Mientras está aparcada, las flechas, el mando, *Ir* y *Centrar* no la
mueven (el log lo avisa) y en pantalla completa el panel dice *aparcada* donde va la velocidad.
**STOP** cancela el aparcado a mitad de camino.

La secuencia la hace la Raspberry: termina aunque se cierre el programa, y recuerda que quedó
aparcada aunque se reinicie. Fuera del aparcado el eje Y nunca se suelta solo (sostiene la
cámara); X sí, a los 3 s quieto. Detalles en [asicam/README.md](../asicam/README.md). Con el
Arduino de respaldo el botón queda gris: su firmware no sabe aparcar.

Teclado: las **flechas** mueven la montura y **Espacio** la detiene, salvo mientras se escribe
en un campo (exposición, puerto…). Un clic en cualquier otra parte devuelve las flechas a la
montura.

## Pantalla completa (modo Montura completa)

**Doble clic en la imagen** (o el botón *Pantalla completa*, o F11) muestra el video a
pantalla completa. Sobre la imagen va solo un panel chico, abajo a la izquierda (cerca del 2 %
de una pantalla 1080p):

| En el panel | Qué muestra |
|---|---|
| Dial naranja | Giro (X) visto desde arriba: hacia dónde apunta, en grados. Verde = recorrido de 270°, rojo = zona ciega de atrás |
| Semicírculo azul | Inclinación (Y) vista de costado. Verde = permitido, rojo = fuera de los límites del tilt |
| Red | Lo que llega de la cámara, en Mbit/s |
| FPS | Cuadros por segundo recibidos (0 si dejan de llegar) |
| Exposición, Ganancia | Los valores del último cuadro (*auto* si están en automático) |
| Velocidad | La de la montura en °/s, *sin montura* si no está conectada, o *aparcada* |
| Lupa | Prende y apaga el cuadro de zoom |

Las agujas se ponen grises si la montura no contesta. La montura se sigue manejando:

| Acción | Cómo |
|---|---|
| Mover | flechas del teclado o mando |
| Parar | Espacio, o B del mando (○ en el de PS4) |
| Velocidad | `+` / `−` (Fino 2 °/s, Normal 8 °/s, Avión 25 °/s) |
| Zoom | lupa del panel o tecla `Z` |
| Más o menos aumento | rueda del ratón sobre el zoom; un clic pasa al siguiente |
| Salir | Esc o doble clic en la imagen |

Al entrar, una línea abajo recuerda estas teclas y se va a los 6 segundos.

### Zoom del centro

La **lupa** del panel abre un cuadro arriba a la derecha, de un cuarto de la pantalla, con el
centro de la imagen ampliado: si aparece algo en el centro, se ve grande sin perder la vista
completa. Tiene una cruz en el medio, se actualiza con cada cuadro y estira el contraste del
recorte, así un objeto chico o tenue se distingue mejor. El aumento va de ×2 a ×8 píxeles del
sensor (el rótulo dice cuánto es respecto de la imagen grande). El cuadro no tapa el centro ni
el panel, y si estaba prendido vuelve a aparecer al entrar otra vez a pantalla completa.

## Uso

```bash
python app/ufomount.py
```

```bash
python app/ufomount.py --mode full --fullscreen
```

Opciones: `--mode ptz|cam|full` abre directo ese modo; `--host IP` elige la Raspberry;
`--fullscreen` (con `--mode full`) arranca en pantalla completa; `--simulate` levanta un
servidor simulado local (cámara y servos) para probar sin la Pi.

Necesita **numpy** y **pyserial**; el mando es opcional (**pygame**). Recuerda el último modo
en `~/.ufomount_app.json`; la cámara y la montura guardan sus ajustes como siempre
(`~/.asicam_gui.json`, `~/.ufomount_ptz.json`).

## Iconos

Los iconos de los botones y de la ventana se dibujan en `app/icons.py`, sin archivos de imagen.
El del `.exe` es `app/ufomount.ico`; si se cambia el logo, se rehace con:

```bash
python app/icons.py --ico app/ufomount.ico
```

`python app/icons.py --preview iconos.png` dibuja todos para revisarlos.

## Cómo está hecho

No modifica las interfaces existentes: `scripts/ptz_gui.py` (montura) y
`asicam/pc/asicam_gui.py` (cámara) se usan tal cual, cada una dentro de un contenedor de esta
ventana (`Embed`). Así los otros proyectos siguen funcionando solos y las mejoras de cada
interfaz llegan aquí sin copiar código. La montura se usa solo por red: en este programa no
hay puertos COM.

## Prueba automática

```bash
python app/ufomount.py --simulate --selftest
```

Recorre el menú y los tres modos como un usuario (39 pruebas): conexión, iconos, foco del teclado,
flechas, aparcar y encender (solo con el simulador), doble clic a pantalla completa, video y panel en pantalla completa (diales, red, FPS,
exposición, ganancia, velocidad y cuánto tapa), zoom del centro (lupa, tamaño, aumento, tecla Z),
velocidad, Esc. Sin
`--simulate` se prueba contra la Pi real: **mueve los servos** un poco y los deja centrados.

## Ejecutable

```bash
python -m PyInstaller --noconfirm --onefile --windowed --name Ufomount --icon app/ufomount.ico --paths scripts --paths asicam/pc --paths app app/ufomount.py
```
