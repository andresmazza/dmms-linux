# TODO

## Compatibilidad con Windows y macOS

Hoy la app funciona en Linux. Todas las dependencias (PyQt6, PyAV con FFmpeg, zxing-cpp,
Pillow) tienen versiones para Windows, macOS Intel y Apple Silicon, así que el trabajo
principal es armar los instaladores. Orden sugerido: primero Windows, después macOS.

### Ajustes de código (~1 día)

- [ ] **Carpeta de configuración**: `config.py:11` usa `~/.config` (XDG, solo Linux).
      Pasar a `QStandardPaths.AppConfigLocation`: `%APPDATA%` en Windows,
      `~/Library/Application Support` en macOS. Migrar la config existente si ya hay una.
- [ ] **Contraseñas en el llavero del sistema** (librería `keyring`): Credential Manager en
      Windows, Llavero en macOS, Secret Service en Linux. Hoy están en texto plano en el
      JSON, y `0o600` (`config.py:113`) no tiene efecto en Windows. Conviene en los 3 sistemas.
- [ ] **Íconos incluidos** (SVG dentro del paquete): `QIcon.fromTheme` solo funciona en
      Linux. En Windows y macOS la barra queda sin íconos.
- [ ] **Binario P2P**: `resolver.py:24` busca `dh-p2p`. En Windows tiene que buscar
      `dh-p2p.exe`.
- [ ] **Atajos en macOS**: F11 muestra el escritorio. Usar `QKeySequence.StandardKey.FullScreen`
      (⌃⌘F). Agregar Backspace para «Cerrar cámara», porque la tecla Delete del Mac es
      Backspace.
- [ ] **Señales**: SIGTERM/SIGINT (`app.py`) casi no existen en Windows. No rompe nada,
      pero hay que revisar que el cierre libere todo (túneles, hilos de video).
- [ ] **Renombrar**: paquete `dmss_linux`, «DMSS Linux», `setDesktopFileName`. «DMSS» es el
      nombre de la app de Dahua, así que si se va a distribuir conviene otro nombre.

### Instaladores (1–2 días)

- [ ] Empaquetar con **PyInstaller** (~150–200 MB por sistema):
  - [ ] Windows: `.exe` con instalador (Inno Setup).
  - [ ] macOS: `.app` dentro de un `.dmg`, en versión universal2 o una por arquitectura
        (arm64 / x86_64).
  - [ ] Linux: `.AppImage` (o seguir con `install.sh`).
- [ ] Reemplazar los scripts de shell (`install.sh`, `dmss-linux`,
      `tools/build-dh-p2p.sh`) por los instaladores, o agregar equivalentes `.ps1`.
- [ ] **GitHub Actions** con runners `windows-latest`, `macos-latest` y `ubuntu-latest`
      para compilar los 3 instaladores en cada cambio.

### Particularidades de macOS

- [ ] **Permiso de «Red local»** (macOS 15+): agregar `NSLocalNetworkUsageDescription` al
      `Info.plist`. Sin el permiso no funcionan ni el auto-descubrimiento ni la conexión
      al XVR por IP.
- [ ] **Gatekeeper**: decidir si se firma y certifica la app (Apple Developer, USD 99/año)
      o si se documenta «clic derecho → Abrir» la primera vez.

### Particularidades de Windows

- [ ] **Firewall**: Windows puede preguntar la primera vez que se buscan equipos.
      Documentarlo. Si el usuario lo rechaza, el auto-descubrimiento queda vacío, pero
      conectar por IP sigue funcionando.
- [ ] **SmartScreen**: un `.exe` sin firma muestra un aviso. Decidir si se compra un
      certificado de firma de código o se documenta «Más información → Ejecutar de todas
      formas».

### Pruebas

- [ ] Probar en un **Windows real** y en una **Mac real**, en vivo y en reproducción, con el
      XVR. No se puede probar desde la PC Linux.
- [ ] Verificar que **dh-p2p** (Rust) compile y funcione en Windows y macOS.

### Licencias (solo si se distribuye)

- [ ] **PyQt6 es GPL**: o se publica el código como GPL, o se migra a **PySide6** (LGPL).
      La migración es casi mecánica.
- [ ] Revisar con qué opciones está compilado el **FFmpeg** incluido en las wheels de PyAV.

## Otras mejoras pendientes

- [ ] **Decodificación por hardware** (PyAV hwaccel): VideoToolbox en macOS, D3D11VA en
      Windows, VAAPI en Linux. Bajaría mucho el uso de CPU con 9–16 cámaras.
- [ ] **Audio**: se perdió al pasar de VLC a PyAV. Reproducir el audio de la cámara
      seleccionada (en vivo y en reproducción).
- [ ] **P2P**: compilar dh-p2p (`./tools/build-dh-p2p.sh`) y probarlo con el SN del XVR
      desde fuera de la red. Si no anda bien, la alternativa es Tailscale o WireGuard.
- [ ] **Reproducción a más velocidad** (2×, 4×…): hoy es solo 1×. Investigar el encabezado
      RTSP `Scale` de Dahua (FFmpeg no lo envía).
- [ ] **XVR con 8 canales**: el DH-XVR1A08 tiene 8 canales y la configuración dice 4.
      Editar el dispositivo.
