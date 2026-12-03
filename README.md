# DMSS Linux

Visor de escritorio para cámaras y NVR/DVR Dahua (y cualquier cámara RTSP), inspirado en DMSS.
Hecho con PyQt6 + PyAV (FFmpeg incluido en el paquete pip; no requiere VLC ni FFmpeg del sistema).

![Vista en vivo: mosaico de 4 cámaras](docs/preview-live.png)

<details>
<summary>Reproducción de grabaciones con línea de tiempo</summary>

![Reproducción: 4 canales sincronizados y línea de tiempo por tipo de grabación](docs/preview-playback.png)

</details>

<sub>Capturas con datos de demostración, generadas con `.venv/bin/python tools/screenshot.py`.</sub>

## Instalación

```sh
sudo apt install python3-pyqt6 python3-venv       # Debian/Ubuntu
./install.sh                                      # crea .venv y el acceso en el menú
./dmss-linux
```

## Uso

- **Agregar** (Ctrl+N): elegí el tipo
  - *NVR / DVR*: IP, puerto RTSP (554), usuario, clave y cantidad de canales.
  - *Cámara IP*: igual, un solo canal.
  - *URL RTSP personalizada*: cualquier stream (otras marcas, túneles, etc.).
- **Importar QR / SN** (Ctrl+I): en DMSS, *Dispositivo → ⋮ → Compartir* muestra un QR; sacale
  captura y abrila, pegala (Ctrl+V) o arrastrala al diálogo. Se importan nombre, SN, usuario,
  contraseña y canales. También acepta un número de serie suelto (etiqueta del equipo).
  ⚠️ Ese QR lleva la contraseña **sin cifrar** (solo base64+gzip): no compartas la imagen.
- **Auto-descubrir** (Ctrl+F): busca cámaras y grabadores en la LAN (ONVIF + descubrimiento propio
  de Dahua), marca los que ya tenés, y con un usuario/contraseña prueba y agrega los seleccionados
  de una vez: detecta si es NVR o cámara y cuántos canales tiene (API de Dahua). Para otras marcas
  obtiene la URL RTSP por ONVIF. Los que fallan quedan marcados para reintentar con otra clave.
- **Búsqueda en segundo plano** (activable en Auto-descubrir): cada 5 minutos revisa la red y avisa
  en la barra inferior «🔔 N equipo(s) nuevo(s) — Agregar».
- Arrastrá un canal a un recuadro, o doble clic en él. Doble clic en un NVR abre todos sus canales.
- Vistas 1/4/9/16 (Ctrl+1…4). Doble clic en un recuadro lo maximiza; Esc vuelve.
- **Calidad Auto**: stream secundario (SD) en mosaico y principal (HD) en vista individual,
  igual que DMSS, para no saturar la red.
- Captura (Ctrl+S, en resolución completa) → `~/Imágenes/DMSS`. F11 pantalla completa. (Sin audio por ahora.)
- Reconexión automática con espera progresiva si se cae una cámara. Si el equipo rechaza la
  contraseña **no reintenta**, para no bloquear el usuario en el NVR.

### Reproducción (grabaciones)

Pestaña **⏵ Reproducción**, o clic derecho en un canal → «Ver grabaciones»:

- Elegí el equipo, hasta **4 canales** (se reproducen sincronizados) y el **día** (◀ ▶ o calendario).
- La **línea de tiempo** muestra lo grabado por canal: 🟦 continua, 🟧 movimiento, 🟥 alarma.
  Rueda del mouse = zoom, arrastrar = desplazar, clic = reproducir desde ese momento
  (si cae en un hueco, salta a la próxima grabación). Pasando el mouse se ve el detalle.
- Controles: **Espacio** reproducir/pausa · **← →** ±30 s · **Ctrl+← / Ctrl+→** evento anterior/siguiente.
- **Grabar clip** (Ctrl+R) guarda en `~/Vídeos/DMSS/*.mp4` lo que se está reproduciendo
  (sin recodificar). **Captura** (Ctrl+S) guarda la imagen en resolución completa.
- En **En vivo** también hay **Grabar** (Ctrl+R) para la cámara seleccionada.

Notas: la búsqueda usa la API CGI de Dahua (`mediaFileFind`) y necesita acceso por IP. Un XVR
devuelve ~100 segmentos por segundo, así que un día con grabación por movimiento puede tardar
10–25 s: la línea se va completando mientras tanto y ya se puede hacer clic. Los días anteriores
quedan en caché durante la sesión. La reproducción es a velocidad 1×.

La configuración se guarda en `~/.config/dmss-linux/config.json` (permisos 600, incluye contraseñas).

URL que se usa con Dahua:
`rtsp://usuario:clave@IP:554/cam/realmonitor?channel=N&subtype=0|1` (0 = principal, 1 = secundario)

## Conexión por número de serie

Cada dispositivo tiene un modo de conexión:

| Modo | Cómo llega al equipo |
|---|---|
| **IP / red local** con IP | RTSP directo a `IP:554`. |
| **IP / red local** sin IP, con SN | Busca el SN en la LAN con el descubrimiento Dahua (DHIP, UDP 37810) y usa la IP que responde. |
| **P2P** | Abre un túnel P2P por canal con [`dh-p2p`](https://github.com/khoanguyen-3fc/dh-p2p) y reproduce `rtsp://127.0.0.1:<puerto>`. |

Para habilitar P2P hay que compilar dh-p2p una vez (requiere Rust):

```sh
./tools/build-dh-p2p.sh     # deja el binario en ./bin/dh-p2p
```

dh-p2p es una **prueba de concepto de terceros** (ingeniería inversa del protocolo de Dahua vía la
nube Easy4IP). Su autor avisa que puede ser inestable y que atiende un cliente por túnel, por eso la
app abre un túnel por canal. Si el P2P falla, la alternativa robusta es una VPN (WireGuard/Tailscale)
a la red del NVR y usar el modo IP.

## Notas

- El VLC de Debian viene compilado **sin live555**, así que no puede abrir RTSP; por eso la app usa
  PyAV/FFmpeg para decodificar.
