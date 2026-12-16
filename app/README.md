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

El botón **◂ Menú** vuelve al menú en cualquier modo; al salir se para lo que
estaba moviendo este programa, no lo que mueve otro usuario ni un aparcado en curso.

**Varios a la vez:** el teléfono y otros PC pueden estar conectados al mismo tiempo (servidor v5.2
en la Raspberry). Cada uno tiene su velocidad y sus límites del tilt; **STOP** de cualquiera para
todo. La exposición y la ganancia son las mismas para todos: si otro las cambia, los controles de
este programa se actualizan solos a los 2 segundos.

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

## Exposición

El campo muestra el valor corto y con su unidad (`250 µs`, `63.9 ms`, `1.23 s`). Los botones
**−** y **+**, la rueda del ratón y el deslizador van por valores redondos (1, 1.2, 1.5, 2, 2.5,
3, 4, 5, 6, 8… por cada década: cada paso es cerca de un 25 % más de luz), y − / + pasan solos de
un rango al otro. Para un valor exacto, escribirlo y pulsar Enter: `20` (ms), `1.5 s`, `250us` o
`1/50`.

### Aviso de la toma en curso

Con exposiciones de 0,4 s o más, un recuadro abajo a la derecha de la imagen muestra el avance:
*Tomando cuadro 1.2 / 2 s*, *Leyendo el cuadro…* y *✓ Cuadro listo*. El avance se calcula en el PC
desde la llegada del cuadro anterior. Si dejan de llegar, dice hace cuánto. También avisa al guardar una foto.

## Live Stack

Suma las imágenes a medida que llegan, para ver objetos tenues con menos ruido (con 25 cuadros
reales de 2 s en RAW8 bajó a la mitad; el máximo teórico es 5 veces). **Iniciar** empieza,
**De cero** reinicia y **Detener** termina. **El resultado se guarda solo** al detener, al salir
o si empieza de nuevo (desde 3 y 10 imágenes); **Foto** guarda lo que va sin detener.

| Modo | Qué hace |
|---|---|
| **Estrellas (alinea)** | Promedio, corriendo cada imagen para que las estrellas calcen: la montura no las sigue. Corrige el desplazamiento, no el giro del cielo: en tomas de muchos minutos los bordes pierden nitidez. Necesita luces en al menos 3 zonas de la imagen |
| **Paisaje (quieto)** | Promedio sin mover nada: torres, cerros, edificios. Con la montura quieta vibra menos de 2 píxeles, no hace falta alinear |
| **Trazas (máximo)** | Queda lo más brillante que pasó por cada punto: satélites, meteoros, aviones u objetos que cruzan |

**Solo usa las imágenes buenas:**

1. **Montura en movimiento:** no entran (en ningún modo), la mueva quien la mueva; el aviso dice *en pausa*.
2. **Movidas o borrosas:** se descartan siempre las que tienen menos del 60 % de la nitidez
   habitual y las que no calzan con las anteriores. Con 5 seguidas, empieza de nuevo: la cámara
   apunta a otro lado.
3. **Usar las mejores … %:** de las que quedan, solo ese porcentaje (80 % de entrada, se recuerda).
   Menos porcentaje = más nítido, pero más ruido y más espera. Se compara con las últimas 100. Las
   primeras 8 se guardan para elegir la mejor como referencia. No se aplica a *Trazas*.

La nitidez se mide por lo concentrada que está la luz de las estrellas o luces; sin luces en al menos
3 zonas no hay con qué comparar: entran todas y solo se descartan los movimientos grandes. Un objeto que cruza no hace descartar la imagen. El
panel dice cuántas usó y por qué dejó fuera el resto. Si cambia la exposición o la ganancia,
empieza de nuevo solo.

**Realzar detalle tenue** saca los cambios amplios de luz y le da a cada zona un contraste parecido:
unas ramas oscuras o un resplandor dejan de aplastar el resto, y aparecen torres o crestas que en
un cuadro no se ven. Se marca sola en *Paisaje*; en el cielo aumenta el ruido. Cambia los brillos:
sirve para mirar, no para medir, y también resalta reflejos y suciedad del lente.

Se guardan dos archivos `livestack_…` en la carpeta de *Captura* (**Ver carpeta** la abre): el
`.png`, como se ve, y el `.fits`, el promedio real de 16 bits sin realzar (`NCOMBINE`, `NFRAMES`,
`BESTPCT`, `TOTALEXP`). Los videos graban los cuadros normales. Para ver lo más tenue, poner *Estirar* en
**Automático**. Se hace en el PC (`app/stacker.py`, unos 50 ms por cuadro); si no alcanza, salta cuadros.

```bash
python app/test_stacker.py
```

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

Recorre el menú y los tres modos como un usuario (55 pruebas): conexión, iconos, foco del teclado,
flechas, exposición, aviso de la toma, Live Stack, aparcar y encender y otro usuario a la vez (solo con el simulador), doble clic a pantalla completa, video y panel en pantalla completa (diales, red, FPS,
exposición, ganancia, velocidad y cuánto tapa), zoom del centro (lupa, tamaño, aumento, tecla Z),
velocidad, Esc. Sin
`--simulate` se prueba contra la Pi real: **mueve los servos** un poco y los deja centrados.

## Ejecutable

```bash
python -m PyInstaller --noconfirm --onefile --windowed --name Ufomount --icon app/ufomount.ico --paths scripts --paths asicam/pc --paths app app/ufomount.py
```
