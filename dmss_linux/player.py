"""Mosaico de video: cada VideoTile decodifica su stream con PyAV (FFmpeg) en un hilo
y Qt dibuja los cuadros. No depende de VLC ni de librerías del sistema, y funciona
nativo en X11 y Wayland."""
from __future__ import annotations

import threading
import time

import av
from PyQt6.QtCore import QRect, QSize, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

MIME_STREAM = "application/x-dmss-stream"
_WORKERS: set = set()


def shutdown_workers(timeout_ms: int = 3000):
    """Pide a todos los hilos que terminen y espera un poco (al cerrar la app)."""
    for w in list(_WORKERS):
        w.stop()
    deadline = time.monotonic() + timeout_ms / 1000
    for w in list(_WORKERS):
        w.wait(max(0, int((deadline - time.monotonic()) * 1000)))
    return all(not w.isRunning() for w in _WORKERS)


class AuthFailed(Exception):
    pass


class StreamWorker(QThread):
    frame = pyqtSignal(QImage)
    state = pyqtSignal(str, str)   # tipo (connecting|playing|error|auth|ended), texto
    position = pyqtSignal(float)   # segundos de video reproducidos desde el inicio del stream
    recording = pyqtSignal(str, str)  # (ruta, "started"|"stopped"|"error: …")

    def __init__(self, url: str, caching_ms: int):
        super().__init__()  # sin padre: puede sobrevivir unos segundos al recuadro
        _WORKERS.add(self)
        self.finished.connect(lambda: _WORKERS.discard(self))
        self.url = url
        self.caching_ms = caching_ms
        self._stop = threading.Event()
        self.target = QSize(640, 360)   # tamaño al que se escala (lo fija el widget)
        self.last_full: av.VideoFrame | None = None
        self.end_is_error = True        # en reproducción, el fin del stream no es un error
        self._rec_request: str | None = None   # ruta pedida desde el hilo de la interfaz
        self._rec_stop = threading.Event()

    def stop(self):
        self._stop.set()

    # Grabación a MP4 (copia los paquetes H.264/H.265 tal cual, sin recodificar)
    def start_recording(self, path: str):
        self._rec_stop.clear()
        self._rec_request = path

    def stop_recording(self):
        self._rec_stop.set()

    def run(self):
        self.state.emit("connecting", "Conectando…")
        try:
            container = av.open(
                self.url, timeout=(8.0, 8.0),
                # analyzeduration/probesize bajos: medido con un XVR, el arranque pasa de
                # ~5.5 s a ~2-3.5 s. "nobuffer" demoraba el primer cuadro, por eso no se usa.
                options={"rtsp_transport": "tcp", "flags": "low_delay",
                         "analyzeduration": "500000", "probesize": "200000",
                         "max_delay": str(self.caching_ms * 1000), "allowed_media_types": "video"})
        except av.error.FFmpegError as e:
            self._report(e)
            return
        try:
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            announced = False
            last_emit = last_pos = 0.0
            first_pts = None
            rec = None  # (contenedor, stream_salida, offset_pts, ruta)
            for packet in container.demux(stream):
                if self._stop.is_set():
                    break
                if packet.pts is not None:
                    if first_pts is None:
                        first_pts = packet.pts
                    now = time.monotonic()
                    if now - last_pos > 0.25:
                        last_pos = now
                        self.position.emit(float((packet.pts - first_pts) * stream.time_base))
                frames = packet.decode()  # decodificar antes: mux() modifica el paquete
                rec = self._handle_recording(rec, stream, packet)
                for fr in frames:
                    self.last_full = fr
                    if not announced:
                        self.state.emit("playing", f"● {fr.width}×{fr.height}")
                        announced = True
                    now = time.monotonic()
                    if now - last_emit < 1 / 30:  # tope de 30 fps por recuadro
                        continue
                    last_emit = now
                    self.frame.emit(self._to_qimage(fr))
            if not self._stop.is_set():
                if self.end_is_error:
                    self.state.emit("error", "Stream finalizado")
                else:
                    self.state.emit("ended", "Fin de la grabación")
        except av.error.FFmpegError as e:
            if not self._stop.is_set():
                self._report(e)
        finally:
            self._close_recording(rec)
            container.close()

    def _handle_recording(self, rec, stream, packet):
        if rec is None and self._rec_request and packet.is_keyframe and packet.pts is not None:
            path, self._rec_request = self._rec_request, None
            try:
                out = av.open(path, "w")
                vout = out.add_stream_from_template(stream)
                vout.time_base = stream.time_base
                rec = (out, vout, packet.pts, path)
                self.recording.emit(path, "started")
            except (av.error.FFmpegError, OSError, ValueError) as e:
                self.recording.emit(path, f"error: {e}")
                return None
        if rec is not None:
            if self._rec_stop.is_set():
                self._close_recording(rec)
                return None
            out, vout, offset, path = rec
            if packet.pts is not None:
                try:
                    packet.pts -= offset
                    packet.dts = packet.pts if packet.dts is None else packet.dts - offset
                    if packet.dts >= 0:
                        packet.stream = vout
                        out.mux(packet)
                except (av.error.FFmpegError, ValueError) as e:
                    self._close_recording(rec, f"error: {e}")
                    return None
        return rec

    def _close_recording(self, rec, status: str = "stopped"):
        if rec is None:
            return
        out, _vout, _off, path = rec
        try:
            out.close()
        except av.error.FFmpegError:
            pass
        self._rec_stop.clear()
        self.recording.emit(path, status)

    def _to_qimage(self, fr: av.VideoFrame) -> QImage:
        tw, th = self.target.width(), self.target.height()
        # Escalar con FFmpeg (rápido) manteniendo proporción, sin agrandar.
        scale = min(tw / fr.width, th / fr.height, 1.0)
        w, h = max(2, int(fr.width * scale) & ~1), max(2, int(fr.height * scale) & ~1)
        rgb = fr.reformat(width=w, height=h, format="rgb24")
        plane = rgb.planes[0]
        return QImage(bytes(plane), w, h, plane.line_size, QImage.Format.Format_RGB888).copy()

    def snapshot(self) -> QImage | None:
        fr = self.last_full
        if fr is None:
            return None
        rgb = fr.reformat(format="rgb24")
        plane = rgb.planes[0]
        return QImage(bytes(plane), rgb.width, rgb.height, plane.line_size,
                      QImage.Format.Format_RGB888).copy()

    def _report(self, e: Exception):
        text = str(e)
        if "401" in text or "Unauthorized" in text:
            self.state.emit("auth", "Usuario o contraseña incorrectos")
        elif "404" in text or "Not Found" in text:
            self.state.emit("error", "Canal inexistente o sin cámara")
        elif "timed out" in text.lower() or "Connection refused" in text:
            self.state.emit("error", "Sin respuesta del equipo")
        else:
            self.state.emit("error", text.split(":")[-1].strip()[:80] or "Error de conexión")


class VideoSurface(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image: QImage | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def set_image(self, img: QImage | None):
        self.image = img
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("black"))
        if self.image is not None and not self.image.isNull():
            sz = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            r = QRect(0, 0, sz.width(), sz.height())
            r.moveCenter(self.rect().center())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawImage(r, self.image)


class VideoTile(QFrame):
    clicked = pyqtSignal(object)
    double_clicked = pyqtSignal(object)
    dropped = pyqtSignal(object, str, int)
    position_changed = pyqtSignal(object, float)        # tile, segundos
    recording_changed = pyqtSignal(object, str, str)    # tile, ruta, estado
    ended = pyqtSignal(object)

    RETRY_MS = (2000, 4000, 8000, 15000, 30000)

    def __init__(self, index: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.device_id: str | None = None
        self.channel = 1
        self.url: str | None = None
        self.title_text = ""
        self.caching_ms = 300
        self._selected = False
        self._retries = 0
        self._live = False
        self._auth_failed = False
        self.worker: StreamWorker | None = None
        self.end_is_error = True   # False en reproducción: al terminar no se reintenta
        self._recording = False

        self.setAcceptDrops(True)
        self.header = QLabel()
        self.header.setFixedHeight(20)
        self.status = QLabel()
        for lbl in (self.header, self.status):
            lbl.setStyleSheet("color:#ddd; font-size:11px; padding:0 4px;")
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.header, 1)
        top.addWidget(self.status)

        self.surface = VideoSurface(self)
        self.placeholder = QLabel("Arrastrá un canal aquí\no hacé doble clic en la lista")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setStyleSheet("color:#666;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 0, 2, 2)
        lay.setSpacing(0)
        lay.addLayout(top)
        lay.addWidget(self.surface, 1)
        lay.addWidget(self.placeholder, 1)
        self.surface.hide()

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._start)
        self._update_style()

    # ---------- API ----------
    def play(self, device_id: str, channel: int, url: str, title: str, caching_ms: int):
        self.stop()
        self.device_id, self.channel, self.url = device_id, channel, url
        self.title_text, self.caching_ms = title, caching_ms
        self.header.setText(title)
        self.placeholder.hide()
        self.surface.show()
        self._retries = 0
        self._auth_failed = False
        self._start()

    def wait(self, device_id: str, channel: int, title: str, message: str, error: bool = False):
        self.stop()
        self.device_id, self.channel, self.url = device_id, channel, None
        self.title_text = title
        self.header.setText(title)
        self.placeholder.hide()
        self.surface.set_image(None)
        self.surface.show()
        self._set_status(message, "#e44" if error else "#e0b000")

    def stop(self):
        self._retry_timer.stop()
        self._live = False
        if self.worker:
            w = self.worker
            self.worker = None
            if self._recording:
                w.stop_recording()  # el hilo cierra el archivo al terminar
            w.frame.disconnect()
            w.state.disconnect()
            w.position.disconnect()
            w.stop()
            w.finished.connect(w.deleteLater)

    def clear(self):
        self.stop()
        self.device_id = self.url = None
        self.title_text = ""
        self.header.setText("")
        self.status.setText("")
        self.surface.set_image(None)
        self.surface.hide()
        self.placeholder.show()

    def is_assigned(self) -> bool:
        return self.device_id is not None

    def is_live(self) -> bool:
        """Reproduciendo o intentando conectar (no hace falta reiniciarlo)."""
        return self.worker is not None and self.worker.isRunning()

    def auth_failed(self) -> bool:
        return self._auth_failed

    def snapshot(self, path: str) -> bool:
        img = self.worker.snapshot() if self.worker else None
        return bool(img and img.save(path))

    def start_recording(self, path: str) -> bool:
        if not self.worker or not self.worker.isRunning():
            return False
        self.worker.start_recording(path)
        return True

    def stop_recording(self):
        if self.worker:
            self.worker.stop_recording()

    def is_recording(self) -> bool:
        return self._recording

    def _on_recording(self, path: str, status: str):
        self._recording = status == "started"
        self._update_style()
        self.recording_changed.emit(self, path, status)

    def set_selected(self, sel: bool):
        self._selected = sel
        self._update_style()

    def release(self):
        self.stop()

    # ---------- internos ----------
    def _start(self):
        if not self.url:
            return
        self.stop()
        w = StreamWorker(self.url, self.caching_ms)
        w.target = self.surface.size()
        w.end_is_error = self.end_is_error
        w.frame.connect(self.surface.set_image)
        w.state.connect(self._on_state)
        w.position.connect(lambda sec: self.position_changed.emit(self, sec))
        w.recording.connect(self._on_recording)
        self.worker = w
        w.start()

    def _on_state(self, kind: str, text: str):
        if kind == "connecting":
            self._set_status(text, "#e0b000")
        elif kind == "playing":
            self._retries = 0
            self._live = True
            self._set_status(text, "#3c3")
        elif kind == "ended":
            self._live = False
            self._set_status(text, "#aaa")
            self.ended.emit(self)
        elif kind == "auth":
            # No reintentar: insistir con una clave mala bloquea el usuario en el equipo.
            self._auth_failed = True
            self._live = False
            self._set_status(text + " · editá el dispositivo", "#e44")
        else:
            self._live = False
            delay = self.RETRY_MS[min(self._retries, len(self.RETRY_MS) - 1)]
            self._retries += 1
            self._set_status(f"{text} · reintento en {delay // 1000}s", "#e44")
            self._retry_timer.start(delay)

    def _set_status(self, text: str, color: str):
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{color}; font-size:11px; padding:0 4px;")

    def _update_style(self):
        color = "#e33" if self._recording else ("#2d8cf0" if self._selected else "#333")
        self.setStyleSheet(f"VideoTile {{ background:#111; border:2px solid {color}; }}")

    # ---------- eventos ----------
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.worker:
            self.worker.target = self.surface.size()

    def mousePressEvent(self, ev):
        self.clicked.emit(self)
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        self.double_clicked.emit(self)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME_STREAM):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        raw = bytes(ev.mimeData().data(MIME_STREAM)).decode()
        dev_id, ch = raw.rsplit(":", 1)
        self.dropped.emit(self, dev_id, int(ch))
        ev.acceptProposedAction()
