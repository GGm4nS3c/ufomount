# asicam: la Raspberry como relay de video de una cámara ZWO ASI

Parte de la Raspberry del proyecto ufomount. El programa del PC que la usa junto con la
montura está en [app/](../app/README.md).
La Raspberry captura los cuadros **crudos** de la cámara (RAW8/RAW16, sin comprimir)
y los reenvía por red. Todo el procesamiento se hace en el PC que se conecta.

El mismo servidor también **maneja los servos de la montura** con el PWM de la Pi, en lugar
del Arduino, con el mismo protocolo que el firmware v4.1: `scripts/ptz_gui.py` /
`UfomountPTZ.exe` funcionan sin cambios (ver [Control PTZ](#control-ptz-servos)).

Probado con una **ZWO ASI220MM Mini** en una Raspberry Pi 4 con Astroberry
(Raspbian Buster de 32 bits, Python 3.7) y el SDK de ZWO 1.39.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Servidor en la Pi: captura, control, datos, búsqueda | **hecha y verificada** |
| 2 | Librería cliente en el PC (cuadros como arreglos numpy) | **hecha y verificada** |
| 3 | Interfaz en el PC con ajustes tipo ASIStudio (`UfomountCam.exe`) | **hecha y verificada** |
| PTZ | Servos X/Y desde la Pi (reemplaza al Arduino), protocolo del firmware v4.1 | **hecho y verificado** |
| 4 | Robustez: driver 1.26 para exposiciones largas, prueba larga | pendiente |
| 5 | Servicio en la Pi (arranque automático, tiempo real) | **hecha y verificada** |

## Archivos

```
asicam/
  pi/asicam_server.py     servidor (corre en la Raspberry)
  pi/zwo_sdk.py           acceso al SDK de ZWO por ctypes
  pi/fake_camera.py       cámara simulada (--simulate), para probar sin hardware
  pi/ptz.py               control de los servos (firmware v4.1 pasado a Python)
  pi/asicam.service       servicio de systemd: arranque automático en la Pi
  pc/asicam_client.py     librería y línea de comandos para el PC
  pc/asicam_gui.py        interfaz: vista en vivo, histograma, ajustes, foto y video
  tools/check_server.py   verificación del servidor (protocolo crudo)
  tools/test_client.py    pruebas de la librería del PC
  tools/check_ptz.py      pruebas del control PTZ
  tools/check_multi.py    pruebas de varios usuarios a la vez (solo simulador)
```

El servidor solo usa la biblioteca estándar de Python (3.7 o más nuevo) y el SDK de ZWO
(`libASICamera2.so`). No instala nada. La librería del PC necesita **numpy**.

## Uso en la Raspberry

Copiar los archivos (desde la raíz del repositorio, en el PC):

```bash
scp asicam/pi/asicam_server.py asicam/pi/zwo_sdk.py asicam/pi/ptz.py asicam/pi/asicam.service astroberry@astroberry.local:asicam/
```

### Servicio: arranque automático

El servidor se instala una vez como servicio de systemd. Desde ahí **arranca solo al
encender la Pi** y, si se cae, systemd lo vuelve a lanzar a los 3 s. Corre como el usuario
`astroberry` (no root) con:
- **prioridad de tiempo real** en el hilo de captura (`--rt`, permitido por `LimitRTPRIO`);
- **la CPU a máxima frecuencia** mientras corre (gobernador `performance`; al detenerse
  vuelve a `ondemand`). Con eso la captura llega a 14 fps sin perder cuadros (ver
  Rendimiento).

Instalación, en la Pi:

```bash
sudo cp ~/asicam/asicam.service /etc/systemd/system/asicam.service
```

```bash
sudo systemctl daemon-reload
```

```bash
sudo systemctl enable --now asicam
```

Uso:

| Comando | Qué hace |
|---|---|
| `systemctl status asicam` | estado |
| `sudo systemctl restart asicam` | reinicia (p. ej. después de copiar una versión nueva) |
| `sudo systemctl stop asicam` | lo detiene; los servos quedan sueltos |
| `sudo systemctl disable asicam` | que no arranque más al encender |
| `tail -f ~/asicam/server.log` | registro |

Usa `--ptz on`: si al arrancar el PWM todavía no está listo, el servidor sale y systemd lo
vuelve a lanzar, en vez de quedar sin montura. Si la cámara no está enchufada al arrancar,
el servidor la sigue buscando cada 3 s y la usa en cuanto aparece.

Probado: con la Pi reiniciada el servicio arrancó solo en 1 s y la montura respondió desde
el PC; matando el proceso a la fuerza, systemd lo relanzó solo.

### A mano (para pruebas)

Con el servicio activo los puertos están ocupados: primero `sudo systemctl stop asicam`.

```bash
cd ~/asicam && python3 asicam_server.py
```

Con prioridad de tiempo real a mano hace falta root; usar un `--config` propio para que root
no se quede con el archivo de ajustes del usuario:

```bash
cd ~/asicam && sudo python3 asicam_server.py --rt --config /home/astroberry/.config/asicam/settings-rt.json
```

Opciones: `--simulate` usa una cámara simulada (ver más abajo). `--sdk RUTA` (o variable
`ASICAM_SDK`) elige la biblioteca de ZWO. Por defecto usa
la 1.39 de `~/scripts/ASI_linux_mac_SDK_V1.39/lib/armv7/` si existe, y si no, la del sistema.
Los ajustes se guardan en `~/.config/asicam/settings.json` y se recuperan al reiniciar.

**La cámara se abre solo mientras hay clientes de datos conectados.** Unos 5 s después de que
se va el último cliente, el servidor la suelta y queda libre para PHD2, KStars o INDI.

## Control PTZ (servos)

El servidor maneja los dos servos de la montura con el **PWM por hardware** de la Pi: los
pulsos los genera el chip, así que no tiemblan aunque la Pi esté ocupada con la cámara. Es el
firmware v4.1 del Arduino (`firmware/ptztest/ptztest.ino`) pasado a Python, con el mismo
protocolo, por eso la GUI PTZ (`scripts/ptz_gui.py`, `UfomountPTZ.exe`) lo encuentra con
**Buscar** y lo maneja sin cambios.

![Esquema de conexión con la Raspberry Pi 4](../docs/img/esquema-raspberry.svg)

Alimentación, en secuencia: fuente de 24 V DC → inyector PoE pasivo (le suma la red) → cable
de red → splitter PoE pasivo en la montura → XL4016 a 7,5 V (6 A) → servos X e Y. De la salida
del XL4016 sale también un MP1584 ajustado a 5,1–5,2 V (5,15 V) que alimenta la Pi, por USB-C
o por los pines 2/4.

Todo sale de los dos bornes del XL4016, cada cable por separado:

| Borne | Cables |
|---|---|
| OUT+ | 3 rojos: V+ del servo X, V+ del servo Y, IN+ del MP1584 |
| OUT− | 4 negros: GND del servo X, GND del servo Y, IN− del MP1584 y uno delgado al pin 14 de la Pi |

Así la corriente de los motores (hasta 3,6 A por servo en marcha, 5–7 A trabado) vuelve directo
al XL4016 y no pasa por la Pi. El cable al pin 14 no lleva esa corriente: solo da a la Pi la
referencia de tierra para las señales. Hoy la Pi ya tiene tierra por el MP1584 y el USB-C, pero
ese cable conviene dejarlo: es más directo y sigue sirviendo si la Pi se alimenta de otra forma.
Con tantos cables por borne, revisar que queden bien apretados (o usar terminales u horquillas). La Pi suma unos 1,5–2 A a los 7,5 V: si marca subtensión al mover los
servos (`vcgencmd get_throttled` distinto de `0x0`), conviene tomar la entrada del MP1584 de
los 24 V. Con un PoE pasivo de 2 pares la red queda en 100 Mbps (unos 5 fps a 1080p); para los
14 fps hace falta PoE pasivo gigabit o un cable de red aparte para la Pi.

Cables de cada servo (franja blanca = señal, central = V+, el restante = GND):

| Servo | Cable | Va a |
|---|---|---|
| X (pan) | señal | pin 12 de la Pi (GPIO18, PWM canal 0) |
| Y (tilt) | señal | pin 33 de la Pi (GPIO13, PWM canal 1) |
| ambos | V+ | OUT+ del XL4016, nunca a la Pi |
| ambos | GND | OUT− del XL4016, nunca solo a un pin de la Pi |
| (referencia) | cable delgado | de OUT− al pin 14 de la Pi (GND); el pin 34 queda libre |

Los GX3350 funcionan con la señal de 3,3 V de la Pi. Una resistencia de 470 Ω a 1 kΩ en serie
con cada señal protege el GPIO ante un cable mal puesto (opcional).

Hay que activar el PWM una vez en `/boot/config.txt` y reiniciar (desactiva el audio analógico):

```
dtoverlay=pwm-2chan,pin=18,func=2,pin2=13,func2=4
```

El usuario tiene que estar en el grupo `gpio` (en Astroberry ya lo está). El PTZ arranca solo
si existe `/sys/class/pwm/pwmchip0`; si algo falla, se avisa en el log y la cámara sigue
funcionando. Opciones: `--ptz off` lo desactiva, `--ptz on` hace que un fallo detenga el
servidor, `--ptz-port` cambia el puerto (5000), `--ptz-simulate` usa servos simulados con la
cámara real. Al cerrar el servidor, los servos quedan sueltos.

Diferencias con el Arduino: no hay canal USB (solo red), la Pi tarda unos 30 s en arrancar, la
búsqueda contesta `UFOMOUNT PTZ v5.2 ... raspberry`, **el eje Y no se suelta solo** y se puede
**aparcar** (abajo). El resto (comandos, respuestas, movimiento suave, límites, auto-detach de X,
watchdog) es igual. Ver el protocolo en `asicam/pi/ptz.py`.

### Varios usuarios a la vez

El PC y el teléfono (o varios PC) pueden estar conectados al mismo tiempo, hasta 8 por el 5000:

- **Montura:** cada conexión (al 5000 o al canal de control) tiene **su velocidad, sus límites y
  su watchdog**; STATUS le muestra los suyos, y quien no los fijó usa los últimos que fijó alguien.
  Cada eje obedece a la última orden. Si se va o se queda callado quien lo movía, se para ese eje
  y no lo que mueve otro. Conectarse o mandar límites no mueve lo que puso otro usuario.
- **`STOP` de cualquiera para todo**, también un aparcado en curso. `SX` / `SY` (soltar la flecha)
  solo paran lo que movía ese usuario.
- **Cámara:** exposición, ganancia y formato son **una sola configuración para todos**: si uno los
  cambia, los demás lo ven. El tamaño de la imagen no: cada uno puede pedir su vista (ver *Datos*).
- **Video:** cada usuario en cuadro completo son unos 230 Mbit/s por la red de la Pi. La vista
  reducida del teléfono, la cuarta parte. Si alguien tiene la red lenta, pierde cuadros solo él.

### Eje Y sostenido y aparcado

La cámara pesa unos 0,5 kg con el centro a unos 15 cm sobre el eje de inclinación: en 0° queda
en equilibrio, pero suelta y más arriba se cae hacia el cielo, y al volver a moverla el servo la
devolvía de golpe a donde estaba. Por eso:

- **Y se sostiene siempre** (`HOLDY 1`, por defecto): el auto-detach por inactividad solo suelta
  X, que no carga peso. Sostener cuesta poco: con el vatímetro en el enchufe, todo el equipo
  marca 5,6 W en reposo con los servos sueltos y unos 7,5 W moviendo Y (8,5 W de pico);
  sosteniendo quieto debería quedar en 1–2 W extra. `HOLDY 0` vuelve al comportamiento antiguo.
- **`PARK`** (botón *Aparcar* del programa): X al centro, luego Y a +90° (2500 µs, mirando al
  cielo) a 15 °/s, espera 0,6 s y suelta los dos servos: la cámara queda apoyada sobre la PTZ y
  la montura se puede apagar. Lo hace la Pi sola: sigue aunque el programa se cierre o se corte
  la red (el watchdog no lo para); `STOP` lo cancela. Va a +90° aunque los límites del tilt
  sean menores.
- **`UNPARK`** (botón *Encender*): acopla los servos en la posición de aparcado (sin salto) y
  lleva Y a 0° (horizonte) y X al centro, a 15 °/s.
- El aparcado se guarda en `ptz-state.json`, junto al archivo de ajustes
  (`~/.config/asicam/`): si la Pi se apaga aparcada, al arrancar sabe que está en +90° y
  *Encender* baja la cámara suave. **Apagar siempre aparcada**: si se corta la energía con la
  cámara arriba de 0°, se cae y al arrancar la Pi la cree en el centro (el servo no avisa su
  posición), así que el primer movimiento da un salto.
- STATUS suma al final ` holdX=0 holdY=1 park=no|aparcando|aparcada|encendiendo` (la GUI PTZ
  lee solo el comienzo) y el estado JSON trae `park` y `hold` por eje. Avisos: `PARKED X=.. Y=..`
  y `UNPARKED X=.. Y=..`. Un movimiento a mano (`X`, `Y`, `ATTACH`) sale del aparcado.
- **Apoyo con gomas** (montado el 11 de diciembre de 2026): +90° es el tope del servo, y sin
  apoyo la cámara caía 1–2° más al soltarse; al encender, el servo la levantaba de golpe (un
  tirón). Con gomas en el punto donde la cámara toca la PTZ queda apoyada justo en +90°: no cae
  al soltarse y enciende sin tirón. Por eso el límite del tilt para moverla a mano es
  **−60° a +75°** (se guarda en el PC, `~/.ufomount_ptz.json`, y se manda al conectar): así no
  toca las gomas; solo el aparcado llega a +90°.
- Si cambia el apoyo y la cámara toca antes de los 90°, bajar `PARK_Y_US` en `ptz.py` al ángulo
  donde se apoya (11,1 µs por grado), para que el servo no empuje contra el tope. Si toca
  después, la cámara cae al soltarse y vuelve el tirón al encender.

## Interfaz (UFOMOUNT CAM)

`UfomountCam.exe` (o `python asicam/pc/asicam_gui.py`). Arriba: servidor, **Buscar** y
**Conectar**. A la izquierda el video; a la derecha, como en ASIStudio:

| Sección | Qué tiene |
|---|---|
| Cámara | modelo, tamaño, bits, píxel, temperatura del sensor |
| Imagen | formato RAW8/RAW16, bin, resolución (recorte centrado) |
| Histograma | mín, máx, promedio y % saturado; escala log |
| Control | exposición (en ms, con rangos como ASIStudio y deslizador logarítmico) y ganancia, ambos con Auto |
| Avanzado | offset, ancho de banda USB (y Auto), High speed, voltear, límites del modo automático |
| Vista | estirado lineal o automático, zoom ajustar o 1:1 (doble clic; arrastrar para mover), cruz central |
| Captura | foto FITS o PGM, video `.ser` (sin límite, por segundos o por cuadros) |

Abajo: fps recibidos y mostrados, Mbit/s, huecos, descartes y reinicios del servidor, y el
valor del píxel bajo el mouse. Las fotos y videos van a `Imágenes\asicam` (se puede cambiar).
Recuerda el último servidor y las preferencias de vista en `~/.asicam_gui.json`.

El video `.ser` guarda los cuadros crudos (8 o 16 bits) con la hora de cada uno; lo abren
SER Player, PIPP, AutoStakkert, Siril, etc. Mientras se graba no se puede cambiar la geometría.

Para regenerar el ejecutable (desde la raíz del repositorio; queda en `dist/`):

```bash
python -m PyInstaller --noconfirm --onefile --windowed --name UfomountCam asicam/pc/asicam_gui.py
```

Prueba automática de la interfaz (maneja los controles como un usuario y sale con código 0 si
todo anda):

```bash
python asicam/pc/asicam_gui.py --simulate --selftest
```

```bash
python asicam/pc/asicam_gui.py --host 192.168.200.159 --selftest
```

## Uso desde el PC (librería)

```python
import sys; sys.path.insert(0, "asicam/pc")
from asicam_client import AsiCam, discover, save_fits

print(discover())                          # servidores en la red local
print(discover(targets=["192.168.201.0"])) # y en otra red /24 (detrás de un router)
with AsiCam("192.168.200.159") as cam:
    cam.info()                             # cámara y rangos de cada ajuste
    cam.set(exposure_us=27000, gain=0)     # en vivo; error -> AsiCamError
    cam.start()                            # recibe en segundo plano
    f = cam.get_frame(timeout=2)           # siguiente cuadro (o None)
    f.image                                # numpy (alto, ancho): uint8 o uint16
    f.pixels()                             # RAW16 -> valores reales 0..4095
    f.seq, f.timestamp, f.exposure_us, f.gain, f.temperature_c
    save_fits("foto.fits", f)              # también save_pgm(), o numpy.save()
    cam.stats()                            # fps, recibidos, huecos, descartes, reconexiones
```

- `get_frame()` entrega los cuadros en orden desde una cola corta (4 por defecto). Si el
  programa se atrasa, se descartan los más viejos (`stats()["dropped_local"]`) y el flujo sigue.
- `latest()` da el último cuadro sin esperar; `on_frame(fn)` llama a `fn(cuadro)` en el hilo
  receptor (debe ser rápida).
- Si el servidor se reinicia o se corta la red, el cliente se reconecta solo (control y datos).
- Después de un cambio de geometría, los cuadros que ya estaban en la cola llegan con el tamaño
  anterior: revisar `f.image.shape`.
- `f.latency` compara la hora de la Pi con la del PC: solo sirve si los dos relojes están en
  hora (en las pruebas, el PC iba 0,55 s atrasado y daba latencias negativas).

Línea de comandos:

```bash
python asicam/pc/asicam_client.py find
```

Si la Pi está en otra red (el broadcast no cruza routers), indicar una IP o la red, y se
recorre esa red /24 completa. Lo mismo vale para el campo **Servidor** de la interfaz y la
barra de `Ufomount.exe`: escribir `192.168.201.0` y pulsar **Buscar**.

```bash
python asicam/pc/asicam_client.py find 192.168.201.0
```

```bash
python asicam/pc/asicam_client.py --host 192.168.200.159 set exposure_us=27000 gain=0 auto_exposure=false
```

```bash
python asicam/pc/asicam_client.py --host 192.168.200.159 stream 10
```

```bash
python asicam/pc/asicam_client.py --host 192.168.200.159 snap foto.fits
```

Otros comandos: `info`, `status`, `get`. `snap` guarda `.fits`, `.pgm` o `.npy` según la extensión.

## Probar sin la Pi (cámara simulada)

```bash
python asicam/pi/asicam_server.py --simulate --bind 127.0.0.1 --config sim.json
```

Imita una ASI220MM Mini (mismos ajustes, ~14 fps a 1080p, RAW16 de 12 bits, punto que se
mueve, y se "traba" con ancho de banda ≥ 80 % como la real). Sirve para desarrollar la interfaz
y el procesamiento en el PC.

## Verificación

Librería del PC, con servidor simulado local (incluye reconexión):

```bash
python asicam/tools/test_client.py --simulate
```

Librería del PC contra la Pi real:

```bash
python asicam/tools/test_client.py 192.168.200.159
```

Servidor, a nivel de protocolo:

```bash
python asicam/tools/check_server.py
```

```bash
python asicam/tools/check_server.py 192.168.200.159 --stress
```

`check_server.py`: sin IP busca el servidor en la red; con IP va directo. `--quick` hace solo
lo básico; `--stress` además fuerza pérdidas de cuadros para probar la recuperación
automática. `test_client.py` acepta `--restart-cmd "programa args"` para probar la reconexión
contra la Pi. Todas las pruebas dejan los ajustes del servidor como estaban.

Control PTZ (61 pruebas: búsqueda, validación igual al firmware, movimiento suave, límites,
STOP, watchdog, auto-detach de X con Y sostenido, varios clientes, canal JSON, aparcar
y encender):

```bash
python asicam/tools/check_ptz.py --simulate
```

Contra la Pi **mueve los servos** (poco y despacio alrededor del centro, y aparca: Y sube a
+90° y vuelve) y deja X suelto e Y sostenido en el centro:

```bash
python asicam/tools/check_ptz.py 192.168.200.159
```

Varios usuarios a la vez, PC y teléfono (20 pruebas; levanta su propio simulador):

```bash
python asicam/tools/check_multi.py
```

## Protocolo

| Puerto | Uso |
|---|---|
| 5300/UDP | búsqueda: responde a `ASICAM?` |
| 5300/TCP | control: una línea JSON por pedido y una por respuesta |
| 5301/TCP | datos: cuadros crudos, cada uno con una cabecera binaria |
| 5000/TCP | PTZ: líneas de texto del firmware de la montura (`PING`, `X 1500`, `STATUS`...) |
| 5000/UDP | PTZ búsqueda: responde a `UFOMOUNT?` |

### Búsqueda (UDP 5300)

Mandar `ASICAM?` (broadcast o directo). Respuesta: `ASICAM ` seguido de un JSON:

```json
{"server": "asicam", "version": "0.1.0", "host": "astroberry", "camera": "ZWO ASI220MM Mini",
 "control": 5300, "data": 5301, "state": "inactiva"}
```

En Windows conviene mandarlo también al broadcast de la red (`192.168.200.255`), porque
`255.255.255.255` puede salir por una interfaz virtual (Hyper-V, WSL). Para otra subred,
`discover(targets=...)` pregunta a cada dirección de su /24: así también llega la respuesta
cuando la Pi contesta desde otra de sus IPs (el firewall de Windows solo deja pasar la
respuesta de una dirección a la que se preguntó).

### Control (TCP 5300)

Cada pedido es un objeto JSON en una línea, con `cmd` y opcionalmente `id` (se devuelve igual
en la respuesta). Toda respuesta trae `ok`; si es `false`, trae `error`. Una línea inválida no
corta la conexión.

| Comando | Qué hace |
|---|---|
| `{"cmd": "hello"}` | versión del servidor y del SDK, nombre del equipo, puertos y tamaño de la cabecera de cuadro |
| `{"cmd": "info"}` | datos de la cámara (tamaño, formatos, bins, bits) y rango de cada ajuste |
| `{"cmd": "get"}` | ajustes actuales |
| `{"cmd": "set", "settings": {...}}` | cambia uno o más ajustes; se valida todo antes de aplicar |
| `{"cmd": "status"}` | estado, fps, cuadros, descartes, reinicios, temperatura, clientes; `ptz` con la posición de los servos |
| `{"cmd": "ptz", "line": "X 1600"}` | un comando PTZ, igual que por el puerto 5000; responde `replies` con las líneas |

Ejemplo:

```
-> {"cmd": "set", "settings": {"exposure_us": 27000, "gain": 0}, "id": 7}
<- {"ok": true, "settings": {...todos los ajustes...}, "id": 7}
```

### Ajustes

Los cambios de exposición, ganancia y demás controles se aplican **en vivo** (en 0,2 s
aproximadamente). Los de geometría (formato, bin, tamaño, posición) reinician la captura
(menos de 1 s).

| Ajuste | Qué es | ASI220MM Mini |
|---|---|---|
| `image_type` | `RAW8` o `RAW16` | ambos |
| `bin` | agrupamiento de píxeles | 1 o 2 |
| `width`, `height` | tamaño del recorte; `0` = el máximo | ancho múltiplo de 8, alto par |
| `start_x`, `start_y` | esquina del recorte; `-1` = centrado | |
| `exposure_us`, `auto_exposure` | exposición en microsegundos | 32 µs a 10 s |
| `gain`, `auto_gain` | ganancia | 0 a 600 |
| `offset` | nivel de negro | 0 a 1500 |
| `bandwidth`, `auto_bandwidth` | ancho de banda USB en % | 40 a 100 |
| `high_speed` | modo High Speed (0/1) | **dejar en 0**: en 1 limita a ~10 fps |
| `flip` | 0 nada, 1 horizontal, 2 vertical, 3 ambos | |
| `auto_max_gain`, `auto_max_exp_ms`, `auto_target` | límites del modo automático | |
| `gamma`, `wb_r`, `wb_b`, `auto_wb` | solo cámaras que los tengan | no aplica (mono) |

`null` en un control significa "el valor por defecto de la cámara".

### Datos (TCP 5301)

El cliente se conecta y lee. Si no manda nada recibe el cuadro completo; si `hello` trae
`"views": true`, puede pedir **su propia vista** con una línea JSON por esta misma conexión, al
conectar o en cualquier momento, sin cambiarle la cámara a los demás:

| Línea | Recibe |
|---|---|
| `{"view": {"max_width": 960, "raw8": true}}` | la imagen reducida (promedio) hasta ese ancho, en 8 bits |
| `{"view": {"width": 640, "height": 480}}` | el recorte del centro a resolución real |
| `{"view": null}` | el cuadro completo |

Si todos los conectados piden el mismo recorte, la Pi lee solo esa parte del sensor (37 fps en
vez de 14) y vuelve sola al cuadro completo cuando entra alguien que lo necesita.

Cada cuadro es una cabecera de 48 bytes
(little-endian, `struct` de Python `"<4sHHIdIHHHBBIHHh2xI"`) seguida de los píxeles:

| Campo | Tipo | Contenido |
|---|---|---|
| magic | 4 bytes | `ASIF` |
| version | uint16 | 1 |
| header_size | uint16 | 48 |
| seq | uint32 | número de cuadro desde que arrancó el servidor (un salto = cuadro perdido en la red) |
| timestamp | float64 | hora Unix en que la Pi recibió el cuadro (reloj de la Pi, sincronizado por NTP) |
| exposure_us | uint32 | exposición del cuadro (la real si está en automático) |
| gain | uint16 | ganancia del cuadro |
| width, height | uint16 | tamaño en píxeles |
| bin | uint8 | bin |
| image_type | uint8 | 0 = RAW8, 2 = RAW16 |
| dropped | uint32 | cuadros que el SDK descartó en total |
| restarts | uint16 | reinicios automáticos de la captura |
| flags | uint16 | bit 0 = exposición automática, bit 1 = ganancia automática |
| temp10 | int16 | temperatura del sensor × 10 (−32768 = sin dato) |
| (relleno) | 2 bytes | |
| payload_size | uint32 | bytes de píxeles que siguen |

Píxeles: fila por fila, sin relleno. RAW8 = 1 byte por píxel. RAW16 = 2 bytes little-endian;
la ASI220 entrega 12 bits **alineados arriba** (valores múltiplos de 16: dividir por 16 para
tener 0 a 4095).

Si un cliente lee más lento que la cámara, se descartan cuadros solo para ese cliente (cola de
3); los demás no se afectan.

## Recuperación ante fallas

La ASI220 Mini no tiene memoria propia: si la Pi se atrasa al leer el USB, se pierde un cuadro
y la captura puede quedar trabada. Tras 3 lecturas fallidas seguidas, el servidor reinicia la
captura sola (menos de 1 s de corte) y lo cuenta en `restarts`. Si la cámara se desconecta,
reintenta abrirla cada 2 s.

## Rendimiento medido (1080p RAW8, Pi 4, red gigabit)

| Configuración | fps | Resultado |
|---|---|---|
| Prioridad normal, ancho de banda 60 % | 12,0 | 20 s sin huecos (1 reinicio automático, sin pérdida en el cliente) |
| Tiempo real, ancho de banda 70 % | 14,0 | 60 s sin huecos ni reinicios |
| RAW16 1080p | 6,1 | |
| Recorte 1280×720 / 640×480 | 25 / 37 | |
| Ancho de banda 90 % (forzado) | ~5 | pierde cuadros, el servidor se recupera solo |

El crudo 1080p a 14 fps ocupa unos 230 Mbit/s: necesita red **gigabit**. Un inyector PoE
pasivo de 2 pares limita a 100 Mbps (unos 5,5 fps a 1080p; con bin 2 caben los 14 fps).

Moviendo los servos de ida y vuelta mientras transmite 1080p RAW8 (15 s quietos y 15 s en
movimiento, con la GUI consultando STATUS cada 0,2 s): 14,0 fps en ambos casos, sin huecos,
sin descartes del SDK y sin subtensión en la Pi.

Exposiciones de 110 ms o más con el SDK 1.39: la exposición tiene que ser el último control que se
fija. Si después se fija el ancho de banda (aunque sea el mismo valor), la cámara deja de entregar
cuadros hasta reiniciar el video. El servidor lo hace así desde la versión 0.3.1.
