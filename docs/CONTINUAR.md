# Continuar ufomount en otro equipo

Punto de partida para usar o seguir desarrollando el proyecto sin contexto previo. Estado al
**16 de diciembre de 2026** (programa del PC 0.8.1, servidor asicam 0.3.1 con PTZ v5.2, app Android
0.3.1). Publicado: beta 6 (programa 0.5.0, app 0.2.0).

## Qué es y dónde está cada parte

Una montura PTZ (dos servos GX3350) con una cámara ZWO ASI220MM Mini. Una **Raspberry Pi 4**
mueve los servos y transmite la cámara; el PC muestra y controla todo por red.

Todo está en la rama **`main`**:

| Carpeta | Qué tiene |
|---|---|
| `app/` | Programa UFOMOUNT del PC: montura, cámara y conexión sin router |
| `asicam/` | Servidor de la Raspberry (`pi/`), librería e interfaz de cámara del PC (`pc/`), pruebas |
| `android/` | App Android UFOMOUNT Foco: enfocar la cámara y mover la montura desde el teléfono |
| `firmware/`, `scripts/` | Arduino y su interfaz PTZ: **solo respaldo**, no se trabaja |
| `docs/` | Esta guía, el esquema de la Raspberry e informes |

Es la única rama: las anteriores (`fusion`, `modulo-asicam`, `apk-foco`) se unieron a `main` y se
borraron. Los ejecutables están en [Releases](https://github.com/GGm4nS3c/ufomount/releases), no en el
repo: las `v5.0-beta` son de la Raspberry y la `v4.1` del Arduino.

## Solo usar el programa

1. Descargar `Ufomount.exe` de la beta más nueva en Releases. No hace falta Python. No está
   firmado: si SmartScreen avisa, *Más información → Ejecutar de todas formas*.
2. La montura toma su IP por **DHCP** (por cable es solo cliente):
   - con router: **Buscar**. Si la Pi está en otra red, escribir una IP de esa red;
   - sin router: **Conexión directa (sin router)**, ver [app/README.md](../app/README.md).
3. La montura y la cámara **no piden clave**: usarlas solo en una red de confianza, con una clave
   propia en la Raspberry y en su hotspot.

## Preparar un PC para desarrollar

Windows 10/11, [Git](https://git-scm.com) y **Python 3.12** (probado con 3.12.10).

```bash
git clone https://github.com/GGm4nS3c/ufomount.git
```

```bash
cd ufomount
```

```bash
python -m pip install numpy pyserial pygame pyinstaller
```

Versiones con las que se compiló: numpy 2.5.4, pyserial 3.5, pygame 2.6.1, PyInstaller 6.22.0.

Comprobar que todo funciona, **sin la montura**:

```bash
python app/ufomount.py --simulate --selftest
```

```bash
python app/test_direct.py
```

Deben dar `33 pruebas, 0 fallas` y `0 fallas`. Compilar:

```bash
python -m PyInstaller --noconfirm --onefile --windowed --name Ufomount --icon app/ufomount.ico --paths scripts --paths asicam/pc --paths app app/ufomount.py
```

El `.exe` no admite `--simulate` (intenta lanzar el simulador con Python). Se prueba contra un
simulador aparte, en dos terminales:

```bash
python asicam/pi/asicam_server.py --simulate --bind 127.0.0.1
```

```bash
dist/Ufomount.exe --selftest --host 127.0.0.1
```

Sin `--simulate` y con la IP de la Pi, `--selftest` **mueve los servos**.

La app Android necesita además el JDK 17 y el SDK de Android: ver [android/README.md](../android/README.md).
Su prueba del núcleo, con la cruz de la montura, va contra el simulador (30 pruebas):

```bash
python android/foco/build.py --test 127.0.0.1 --montura
```

### Pruebas que mueven la montura: solo con el simulador

La búsqueda (UDP) encuentra también la Pi real si está en la red, y puede contestar primero. El
1 de diciembre una prueba eligió así la Pi real y movió la montura sin querer. Por eso:

- dar siempre la IP exacta del simulador (`127.0.0.1`), no una red;
- la prueba de la cruz de la app solo mueve servos si la cámara se llama "Simulador…";
- `status` no alimenta el watchdog de la montura (1 s): para esperar un movimiento largo por el
  canal de control hay que mandar `PING` (comando `ptz`).

### Lo que no está en el repo

- **Llave de firma de la APK** (`ufomount-foco.keystore`): copiarla a mano. Sin ella la app
  instalada no se puede actualizar sin desinstalarla. No subirla: el repo es público.
- **Acceso SSH a la Raspberry**: cada PC usa su propia llave o la clave de la Pi.
- **SDK de ZWO** (`libASICamera2.so`): ya está en la Raspberry; no se distribuye aquí.
- `scripts/led_web.py`: prueba del LED del Arduino, nunca se subió.

## La Raspberry

- Pi 4 con Astroberry (Raspbian Buster de 32 bits, **Python 3.7**): el código de `asicam/pi` debe
  servir en 3.7.
- Cableado y esquema: [asicam/README.md](../asicam/README.md) y `docs/img/esquema-raspberry.svg`.
  Todo sale de los bornes del XL4016: 3 rojos de OUT+ (servos y MP1584) y 4 negros de OUT−
  (servos, MP1584 y un cable delgado de referencia al pin 14). La Pi solo recibe las señales
  (pines 12 y 33), esa referencia y sus 5,15 V por USB-C.
- El servicio `asicam` arranca solo. Puertos: PTZ TCP/UDP **5000**, control TCP/UDP **5300**, datos
  TCP **5301**. Instalación, cableado y protocolo: [asicam/README.md](../asicam/README.md).
- Puede responder en **dos IP** con la misma MAC: tiene dos clientes DHCP (dhcpcd y NetworkManager).
- El hotspot WiFi de Astroberry reparte sus propias IP (10.42.0.x); no afecta a la red por cable.
- Mientras se transmite, PHD2 e INDI no pueden abrir la cámara.
- **Eje Y sostenido y aparcado (v5.1)**: la cámara (~0,5 kg, centro ~15 cm sobre el eje) se cae
  hacia el cielo si Y se suelta arriba de 0°. Desde v5.1 Y no se suelta solo (X sí), y *Aparcar*
  la deja en +90° apoyada en unas gomas sobre la PTZ con los servos sueltos: así se apaga y se
  transporta. A mano el tilt va de −60° a +75°, para no tocar las gomas. Lo recuerda en
  `~/.config/asicam/ptz-state.json`. Detalles en [asicam/README.md](../asicam/README.md).

Después de cambiar `asicam/pi`, copiarlo a la Pi y reiniciar el servicio:

```bash
scp asicam/pi/asicam_server.py asicam/pi/zwo_sdk.py asicam/pi/ptz.py astroberry@astroberry.local:asicam/
```

```bash
ssh -t astroberry@astroberry.local "sudo systemctl restart asicam"
```

## Estado

| Parte | Estado |
|---|---|
| Servidor de la Pi: cámara, servos, servicio (hasta v5.0) | Probado con la montura real |
| **Y sostenido, Aparcar / Encender (servidor v5.1, programa 0.5.0)** | Instalado en la Pi y probado con la montura el 11 de diciembre (respaldo `ptz.py.v50` y `asicam_server.py.v50`). Con el simulador: protocolo 56/56, autotest 39/39 |
| **Varios usuarios a la vez (servidor v5.2, programa 0.6.0, app 0.3.0)** | Con el simulador: protocolo 61/61, varios usuarios 20/20, programa 55/55, app 41/41. Instalado en la Pi el 15 de diciembre (respaldo `*.v51`) y visto con dos espectadores. **Falta mover la montura con el PC y el teléfono a la vez** |
| **Aviso de la toma y Live Stack (programa 0.8.1)** | Escenas sintéticas 24/24, autotest 55/55; probado con 40 y 60 cuadros reales de 1,5 s de un cerro con torres, de noche. **Falta un cielo estrellado real** |
| Programa UFOMOUNT, tres modos y Buscar en otras redes | Probado con la montura real y con el simulador |
| Pantalla completa con panel chico, íconos y zoom del centro (0.3.0 y 0.4.0) | Solo con el simulador (autotest 33/33). **Falta la cámara real** |
| App Android: enfoque (0.1.0) | Probada por WiFi en un teléfono real (14 fps completa, 37 fps enfoque) |
| **App Android: cruz de la montura y pantalla completa al girar (0.2.0)** | Núcleo 30/30 con el simulador. **Falta probarla en un teléfono** |
| **Conexión directa sin router (sin cambios desde 0.2.1)** | Solo con clientes DHCP falsos. **Falta la montura real** |
| Mando de Switch | Probado con la montura (Arduino) |
| Mando de PS4 | Se detecta sin drivers; el que se probó manda lecturas falsas (ver abajo) |

### Conexión directa: dónde quedó

- **Beta 1 (0.2.0)** falló en otro PC con `WinError 10013` al escuchar en el UDP 67. Ese error se
  reproduce cuando otro programa tiene reservado para sí el puerto en todas las IP.
- **Beta 2 (0.2.1)** usa entonces una segunda vía (lee los pedidos DHCP desde los paquetes IP, con
  permisos de administrador) y muestra qué programa tiene el puerto. **No se ha probado**: ni la
  segunda vía, ni el cambio de IP con `netsh`, ni el permiso de Windows con la montura.
- Si falla, el texto del recuadro de la ventana dice en qué paso. Código: `app/direct_link.py`.
- El notebook no da corriente por el cable de red: la montura (PoE de 24 V) necesita el inyector
  en el medio, **notebook → LAN del inyector → PoE del inyector → montura**. Con el inyector pasivo
  de 2 pares la red queda en 100 Mbps (unos 5 fps a 1080p completo).
- Por ese cable el teléfono no llega a la montura (el teléfono está en el WiFi).

### La cruz de la app Android

- Va por el canal de control de la cámara (5300, comando `ptz`). Desde v5.2 cada conexión es un
  usuario aparte (y el 5000 acepta hasta 8).
- Mientras se aprieta manda `PING` cada 300 ms y fija `WDT 1000`: si se corta la WiFi, la Pi para
  sola en 1 s. Código: `android/foco/src/com/ufomount/foco/core/Mount.java` y `Jogger.java`.
- La velocidad, los límites y el watchdog son de cada usuario (`Ptz.own` en `asicam/pi/ptz.py`).
- La vista del teléfono la prepara la Pi (`apply_view` en `asicam_server.py`); la app ya no cambia
  el modo de la cámara.

### Mando de PS4

- No necesita driver: Windows lo reconoce y el programa lo lee directo (SDL, dentro del `.exe`).
  Por Bluetooth tiene que estar **conectado** (luz fija), no solo emparejado. No usar DS4Windows ni
  Steam Input: crean un segundo mando virtual.
- El DualShock 4 probado (modelo 05C4) se conectó, pero manda las cuatro palancas entre −0,4 y
  −0,6 y L2/R2 medio apretados sin tocarlo, igual por SDL que por la lectura directa de Windows,
  y también cargando: es el mando. **Con un mando así el programa movería la montura solo**: no
  abrirlo con la montura conectada y ese mando encendido (o desmarcar *Usar mando*).
- Para revisar un mando sin mover nada: un script con `pygame._sdl2.controller` que imprima los
  ejes; en reposo tienen que dar 0,00.

## Pendientes

1. Medir con el vatímetro cuánto gasta el equipo con Y sosteniendo quieto (antes: 5,6 W con los
   servos sueltos). Al reiniciar el servicio de la Pi los servos se sueltan: hacerlo aparcada.
2. Probar el PC y el teléfono conectados a la vez (video de
   los dos, la cruz, Aparcar desde el teléfono).
3. Probar la conexión directa con la montura.
4. Probar la app Android 0.3.0 en el teléfono: la cruz con la montura real y la pantalla completa
   al girar. Enfocar una escena con luz, y buscar desde el teléfono con la Pi en otra red.
5. Probar con la cámara real el panel de pantalla completa y el zoom del centro.
6. Idea: que el programa ignore un mando cuyas palancas no estén al centro al conectarlo (por
   mandos como el de PS4 de arriba). `scripts/ptz_gui.py` no se modifica: iría en `app/`.
7. Exposiciones largas: con el SDK 1.39, fijar el ancho de banda **después** de la exposición (aunque
   sea el mismo valor) deja a la ASI220 sin entregar cuadros de ~110 ms o más; era lo que pasaba. El
   servidor 0.3.1 pone la exposición al final, manda solo lo que cambia y reinicia el video si cambia
   el ancho de banda. Comprobado con la cámara (0,3 a 2,5 s) e instalado en la
   Pi el 16 de diciembre (respaldo `asicam_server.py.v030`). Falta una prueba larga de estabilidad.
8. La Pi puede contestar la búsqueda UDP desde su otra IP y el firewall de Windows descarta esa
   respuesta; por eso la conexión automática prueba TCP 5300. Falta que conteste desde la misma IP.
9. Enfoque motorizado (idea): 28BYJ-48 con ULN2003 y correa GT2. Falta saber qué lente es y cuánto
   gira el anillo. Los dos canales de PWM por hardware ya están ocupados.
10. Más adelante: mapas y calibración al norte en el modo Montura.

## Si la montura anda pero la cámara no conecta

Los comandos de la montura son mínimos y pasan por una red mala; el video no. Pasó el 24 de
noviembre, con la Pi detrás de un switch a unos 10 m:

| Síntoma | Medida |
|---|---|
| Enlace de la Pi | 50 cortes en 40 min; a 1 Gbps duraba 1 s |
| Paquetes grandes (1472 bytes) | 10–25 % perdidos; los chicos, 0 % |
| Sentido de la pérdida | Solo lo que la Pi envía |
| Voltaje y duplex de la Pi | Bien (`throttled=0x0`, full) |

Tras reiniciar todo quedó a 1 Gbps, 0 % de pérdida y 11 MB/s. Se supuso que era el cable, pero se
reinició todo a la vez: **no está demostrado**. Si vuelve, cambiar una sola cosa cada vez: primero
la Pi con un cable corto y sin PoE, después el cable entre switches, después el PoE.

Cómo mirar (solo lectura):

```bash
ping -n 50 -l 1472 IP_DE_LA_PI
```

```bash
ssh astroberry@astroberry.local "vcgencmd get_throttled; cat /sys/class/net/eth0/speed /sys/class/net/eth0/carrier_changes; dmesg | grep 'eth0: Link' | tail"
```

- El inyector PoE pasivo de 2 pares deja la red en **100 Mbps** (unos 5 fps a 1080p completo). Los
  14 fps necesitan 1 Gbps **en todo el camino**, incluido el PC.
- Orden del PoE pasivo: **switch → inyector → cable → splitter → Pi**. Los 24 V nunca deben llegar a
  un switch.

## Acuerdos de trabajo

- Se trabaja por fases y cada una se aprueba antes de empezar; no se sube nada a GitHub sin permiso.
- No mover los servos reales sin permiso: las pruebas que mueven van contra el simulador.
- Todo se trabaja en `main`.
- El Arduino solo se conserva. En `app/` no se agregan puertos COM ni opciones de Arduino.
- `app/` reutiliza `scripts/ptz_gui.py` y `asicam/pc/asicam_gui.py` **sin modificarlos**.
- Commits y documentación en español.
