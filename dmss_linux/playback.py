"""Modo «Reproducción»: búsqueda de grabaciones, línea de tiempo y reproducción sincronizada
de hasta 4 canales del mismo equipo."""
from __future__ import annotations

import os
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

from PyQt6.QtCore import QDate, QPointF, QRectF, QStandardPaths, QThread, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (
    QComboBox, QDateEdit, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from .config import CONN_P2P, KIND_CUSTOM, Config, Device
from .player import VideoTile
from .recordings import AuthError, Segment, find_recordings, playback_url

MAX_CHANNELS = 4
KIND_COLORS = {
    "motion": QColor("#f0a020"),
    "alarm": QColor("#e04040"),
    "continuous": QColor("#3a8ee6"),
    "event": QColor("#b070e0"),
}
KIND_NAMES = {"motion": "Movimiento", "alarm": "Alarma", "continuous": "Continua", "event": "Evento"}
WEEKDAYS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")


def media_dir(kind: str) -> Path:
    loc = (QStandardPaths.StandardLocation.MoviesLocation if kind == "video"
           else QStandardPaths.StandardLocation.PicturesLocation)
    p = Path(QStandardPaths.writableLocation(loc)) / "DMSS"
    p.mkdir(parents=True, exist_ok=True)
    return p


def safe_name(text: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in text)


# ---------------------------------------------------------------------------
class SearchThread(QThread):
    partial = pyqtSignal(int, list)  # canal, segmentos encontrados hasta ahora
    done = pyqtSignal(dict, str)     # {canal: [Segment]}, error

    def __init__(self, dev: Device, host: str, channels: list[int], day: date, parent=None):
        super().__init__(parent)
        self.dev, self.host, self.channels, self.day = dev, host, channels, day

    def run(self):
        from concurrent.futures import ThreadPoolExecutor
        start = datetime.combine(self.day, dtime.min)
        end = datetime.combine(self.day, dtime(23, 59, 59))
        result, errors = {}, []

        def one(ch):
            try:
                result[ch] = find_recordings(self.dev, self.host, ch, start, end,
                                             on_progress=lambda segs: self.partial.emit(ch, segs))
            except AuthError as e:
                errors.append(str(e))
            except Exception as e:  # red, formato inesperado, equipo sin la API…
                errors.append(f"No se pudo buscar en el canal {ch}: {e}")
            result.setdefault(ch, [])

        with ThreadPoolExecutor(max_workers=len(self.channels) or 1) as ex:
            list(ex.map(one, self.channels))
        self.done.emit(result, errors[0] if errors else "")


# Caché de búsquedas: los días pasados no cambian. Clave (device_id, canal, fecha).
_CACHE: dict[tuple, list[Segment]] = {}


# ---------------------------------------------------------------------------
class Timeline(QWidget):
    """Línea de tiempo de un día. Rueda = zoom, arrastrar = desplazar, clic = ir a ese momento."""
    seek_requested = pyqtSignal(datetime)

    ROW_H = 16
    TOP = 22

    def __init__(self, parent=None):
        super().__init__(parent)
        self.day_start = datetime.combine(date.today(), dtime.min)
        self.view_start = 0.0          # segundos desde day_start
        self.view_len = 86400.0
        self.segments: dict[int, list[Segment]] = {}
        self.cursor: datetime | None = None
        self._drag_x: float | None = None
        self._dragged = False
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._update_height()

    def set_day(self, day: date):
        self.day_start = datetime.combine(day, dtime.min)
        self.view_start, self.view_len = 0.0, 86400.0
        self.segments = {}
        self.update()

    def set_segments(self, segs: dict[int, list[Segment]]):
        self.segments = dict(sorted(segs.items()))
        self._update_height()
        self.update()

    def set_cursor(self, t: datetime | None):
        self.cursor = t
        # Mantener el cursor visible cuando hay zoom.
        if t and self.view_len < 86400:
            sec = (t - self.day_start).total_seconds()
            if not (self.view_start <= sec <= self.view_start + self.view_len):
                self.view_start = max(0.0, min(86400 - self.view_len, sec - self.view_len * 0.1))
        self.update()

    def _update_height(self):
        rows = max(1, len(self.segments))
        self.setFixedHeight(self.TOP + rows * (self.ROW_H + 4) + 6)

    # ---- coordenadas ----
    def _label_w(self) -> int:
        return 52

    def _x(self, sec: float) -> float:
        w = self.width() - self._label_w() - 8
        return self._label_w() + (sec - self.view_start) / self.view_len * w

    def _sec(self, x: float) -> float:
        w = self.width() - self._label_w() - 8
        return self.view_start + (x - self._label_w()) / max(1, w) * self.view_len

    # ---- pintura ----
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1b1c1f"))
        p.setFont(QFont(self.font().family(), 8))
        # Marcas de tiempo
        steps = (60, 300, 600, 1800, 3600, 7200, 10800)
        step = next((s for s in steps if self.view_len / s <= 12), 10800)
        first = int(self.view_start // step + 1) * step
        p.setPen(QColor("#555"))
        sec = first - step
        while sec <= self.view_start + self.view_len:
            x = self._x(sec)
            if x >= self._label_w():
                p.drawLine(QPointF(x, self.TOP - 4), QPointF(x, self.height()))
                hh, mm = divmod(int(sec) // 60, 60)
                p.setPen(QColor("#aaa"))
                p.drawText(QPointF(x + 3, 13), f"{hh:02d}:{mm:02d}")
                p.setPen(QColor("#555"))
            sec += step
        # Filas por canal
        for row, (ch, segs) in enumerate(self.segments.items()):
            y = self.TOP + row * (self.ROW_H + 4)
            p.setPen(QColor("#ccc"))
            p.drawText(QRectF(4, y, self._label_w() - 6, self.ROW_H),
                       Qt.AlignmentFlag.AlignVCenter, f"Canal {ch}")
            p.fillRect(QRectF(self._label_w(), y, self.width() - self._label_w() - 8, self.ROW_H),
                       QColor("#2a2c31"))
            for s in segs:
                a = self._x((s.start - self.day_start).total_seconds())
                b = self._x((s.end - self.day_start).total_seconds())
                if b < self._label_w() or a > self.width():
                    continue
                a = max(a, self._label_w())
                p.fillRect(QRectF(a, y, max(1.0, b - a), self.ROW_H), KIND_COLORS.get(s.kind))
        if not self.segments:
            p.setPen(QColor("#777"))
            p.drawText(self.rect().adjusted(self._label_w(), self.TOP, 0, 0),
                       Qt.AlignmentFlag.AlignCenter, "Sin datos de grabaciones")
        # Cursor
        if self.cursor:
            x = self._x((self.cursor - self.day_start).total_seconds())
            if self._label_w() <= x <= self.width():
                p.setPen(QPen(QColor("#ff4040"), 2))
                p.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    # ---- interacción ----
    def wheelEvent(self, ev):
        anchor = self._sec(ev.position().x())
        factor = 0.7 if ev.angleDelta().y() > 0 else 1 / 0.7
        new_len = max(600.0, min(86400.0, self.view_len * factor))
        rel = (anchor - self.view_start) / self.view_len
        self.view_len = new_len
        self.view_start = max(0.0, min(86400 - new_len, anchor - rel * new_len))
        self.update()

    def mousePressEvent(self, ev):
        self._drag_x = ev.position().x()
        self._dragged = False

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        if self._drag_x is not None and ev.buttons() & Qt.MouseButton.LeftButton:
            dx = x - self._drag_x
            if abs(dx) > 3 or self._dragged:
                self._dragged = True
                w = self.width() - self._label_w() - 8
                self.view_start = max(0.0, min(86400 - self.view_len,
                                               self.view_start - dx / max(1, w) * self.view_len))
                self._drag_x = x
                self.update()
        sec = self._sec(x)
        if 0 <= sec < 86400 and x >= self._label_w():
            t = self.day_start + timedelta(seconds=sec)
            tip = t.strftime("%H:%M:%S")
            for ch, segs in self.segments.items():
                for s in segs:
                    if s.start <= t <= s.end:
                        tip += f"\nCanal {ch}: {KIND_NAMES.get(s.kind, s.kind)} " \
                               f"{s.start:%H:%M:%S}–{s.end:%H:%M:%S}"
            self.setToolTip(tip)

    def mouseReleaseEvent(self, ev):
        if not self._dragged and ev.position().x() >= self._label_w():
            sec = max(0.0, min(86399.0, self._sec(ev.position().x())))
            self.seek_requested.emit(self.day_start + timedelta(seconds=sec))
        self._drag_x = None


# ---------------------------------------------------------------------------
class PlaybackView(QWidget):
    status_message = pyqtSignal(str, int)

    def __init__(self, cfg: Config, resolver, parent=None):
        super().__init__(parent)
        self.cfg, self.resolver = cfg, resolver
        self.dev: Device | None = None
        self.channels: list[int] = []
        self.segments: dict[int, list[Segment]] = {}
        self.play_start: datetime | None = None   # momento en que arrancó el stream actual
        self.current: datetime | None = None
        self.playing = False
        self.selected: VideoTile | None = None
        self._search: SearchThread | None = None
        self._pending_seek: datetime | None = None
        self._search_pending = False
        self._clock_tile: VideoTile | None = None

        # ---- barra superior ----
        self.device = QComboBox()
        self.device.setMinimumWidth(180)
        self.device.currentIndexChanged.connect(self._device_changed)
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("ddd dd/MM/yyyy")
        self.date.setMaximumDate(QDate.currentDate())
        self.date.dateChanged.connect(lambda _: self.search())
        prev_day = QToolButton(text="◀")
        prev_day.setToolTip("Día anterior")
        prev_day.clicked.connect(lambda: self.date.setDate(self.date.date().addDays(-1)))
        next_day = QToolButton(text="▶")
        next_day.setToolTip("Día siguiente")
        next_day.clicked.connect(lambda: self.date.setDate(self.date.date().addDays(1)))
        self.ch_box = QHBoxLayout()
        self.ch_box.setSpacing(2)
        self.ch_buttons: list[QToolButton] = []

        top = QHBoxLayout()
        top.addWidget(QLabel("Equipo:"))
        top.addWidget(self.device)
        top.addSpacing(10)
        top.addWidget(QLabel("Canales:"))
        top.addLayout(self.ch_box)
        top.addSpacing(10)
        top.addWidget(prev_day)
        top.addWidget(self.date)
        top.addWidget(next_day)
        top.addStretch()
        legend = QLabel("  ".join(
            f"<span style='color:{KIND_COLORS[k].name()}'>■</span> {KIND_NAMES[k]}"
            for k in ("continuous", "motion", "alarm")))
        top.addWidget(legend)

        # ---- video ----
        self.grid_host = QWidget()
        self.grid_host.setStyleSheet("background:#000;")
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(2, 2, 2, 2)
        self.grid.setSpacing(2)
        self.tiles = []
        for i in range(MAX_CHANNELS):
            t = VideoTile(i)
            t.end_is_error = False
            t.placeholder.setText("Elegí canales y hacé clic en la línea de tiempo")
            t.clicked.connect(self._select_tile)
            t.position_changed.connect(self._on_position)
            t.recording_changed.connect(self._on_recording)
            self.tiles.append(t)

        # ---- línea de tiempo y controles ----
        self.timeline = Timeline()
        self.timeline.seek_requested.connect(self.seek)

        def btn(text, tip, slot, shortcut=None):
            b = QPushButton(text)
            b.setToolTip(tip + (f" ({shortcut})" if shortcut else ""))
            b.clicked.connect(slot)
            if shortcut:
                QShortcut(QKeySequence(shortcut), self, activated=slot,
                          context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
            return b

        self.clock = QLabel("--:--:--")
        self.clock.setStyleSheet("font-size:18px; font-weight:bold; padding:0 12px;")
        self.play_btn = btn("▶ Reproducir", "Reproducir / pausar", self.toggle_play, "Space")
        self.rec_btn = btn("● Grabar clip", "Guardar en MP4 lo que se está reproduciendo",
                           self.toggle_recording, "Ctrl+R")
        controls = QHBoxLayout()
        controls.addWidget(btn("⏮ Evento", "Ir al evento anterior", self.prev_event, "Ctrl+Left"))
        controls.addWidget(btn("−30 s", "Retroceder 30 segundos", lambda: self.step(-30), "Left"))
        controls.addWidget(self.play_btn)
        controls.addWidget(btn("+30 s", "Avanzar 30 segundos", lambda: self.step(30), "Right"))
        controls.addWidget(btn("Evento ⏭", "Ir al evento siguiente", self.next_event, "Ctrl+Right"))
        controls.addWidget(self.clock)
        controls.addStretch()
        controls.addWidget(btn("Captura", "Guardar imagen del canal seleccionado", self.snapshot, "Ctrl+S"))
        controls.addWidget(self.rec_btn)
        self.info = QLabel()
        self.info.setStyleSheet("color:#999; font-size:11px;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(top)
        lay.addWidget(self.grid_host, 1)
        lay.addWidget(self.timeline)
        lay.addLayout(controls)
        lay.addWidget(self.info)

        self.resolver.changed.connect(self._resolver_changed)
        self.reload_devices()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._search_pending:
            self.search()

    # ================= selección de equipo / canales =================
    def reload_devices(self, prefer: tuple[str, int] | None = None):
        current = prefer[0] if prefer else (self.dev.id if self.dev else None)
        self.device.blockSignals(True)
        self.device.clear()
        for d in self.cfg.devices:
            if d.kind != KIND_CUSTOM:  # las URLs genéricas no tienen grabaciones Dahua
                self.device.addItem(d.name, d.id)
        idx = self.device.findData(current)
        self.device.setCurrentIndex(max(0, idx))
        self.device.blockSignals(False)
        self._device_changed(prefer_channel=prefer[1] if prefer else None)

    def _device_changed(self, *_a, prefer_channel: int | None = None):
        self.stop_all()
        self.dev = self.cfg.device(self.device.currentData()) if self.device.count() else None
        for b in self.ch_buttons:
            self.ch_box.removeWidget(b)
            b.deleteLater()
        self.ch_buttons = []
        if not self.dev:
            self.channels = []
            self._layout_tiles()
            self.info.setText("Agregá un NVR/XVR o cámara Dahua para ver grabaciones.")
            return
        keep = [c for c in self.channels if c <= self.dev.channel_count] or [prefer_channel or 1]
        if prefer_channel and prefer_channel not in keep:
            keep = [prefer_channel]
        self.channels = keep[:MAX_CHANNELS]
        for ch in range(1, self.dev.channel_count + 1):
            b = QToolButton(text=str(ch))
            b.setCheckable(True)
            b.setChecked(ch in self.channels)
            b.setToolTip(f"Canal {ch} (hasta {MAX_CHANNELS} a la vez)")
            b.toggled.connect(lambda on, ch=ch: self._toggle_channel(ch, on))
            self.ch_box.addWidget(b)
            self.ch_buttons.append(b)
        self._layout_tiles()
        self.search()

    def _toggle_channel(self, ch: int, on: bool):
        if on and ch not in self.channels:
            if len(self.channels) >= MAX_CHANNELS:
                self.ch_buttons[ch - 1].blockSignals(True)
                self.ch_buttons[ch - 1].setChecked(False)
                self.ch_buttons[ch - 1].blockSignals(False)
                self.status_message.emit(f"Máximo {MAX_CHANNELS} canales a la vez", 3000)
                return
            self.channels.append(ch)
        elif not on and ch in self.channels:
            if len(self.channels) == 1:  # siempre al menos uno
                self.ch_buttons[ch - 1].blockSignals(True)
                self.ch_buttons[ch - 1].setChecked(True)
                self.ch_buttons[ch - 1].blockSignals(False)
                return
            self.channels.remove(ch)
        self.channels.sort()
        was_playing, at = self.playing, self.current
        self.stop_all()
        self._layout_tiles()
        self.search()
        if was_playing and at:
            self.seek(at)

    def _layout_tiles(self):
        for t in self.tiles:
            self.grid.removeWidget(t)
            t.hide()
        n = len(self.channels)
        cols = 1 if n <= 1 else 2
        for i, ch in enumerate(self.channels):
            t = self.tiles[i]
            self.grid.addWidget(t, i // cols, i % cols)
            t.show()
        if self.selected not in self.tiles[:n] and n:
            self._select_tile(self.tiles[0])

    def _select_tile(self, tile: VideoTile):
        if self.selected:
            self.selected.set_selected(False)
        self.selected = tile
        tile.set_selected(True)

    # ================= búsqueda =================
    def _http_host(self) -> str | None:
        d = self.dev
        if d.connection == CONN_P2P:
            return None
        return d.host or self.resolver.sn_ip.get(d.sn)

    def search(self):
        if not self.dev:
            return
        if not self.isVisible():  # buscar recién cuando se abre la pestaña
            self._search_pending = True
            return
        self._search_pending = False
        day = self.date.date().toPyDate()
        self.timeline.set_day(day)
        self.segments = {}
        host = self._http_host()
        if not host:
            self.info.setText("La búsqueda de grabaciones necesita acceso por IP. "
                              "Igual podés hacer clic en la línea de tiempo para reproducir.")
            return
        if self._search and self._search.isRunning():
            self._search.done.disconnect()
            self._search.partial.disconnect()
        cached = {ch: _CACHE[(self.dev.id, ch, day)] for ch in self.channels
                  if (self.dev.id, ch, day) in _CACHE}
        missing = [ch for ch in self.channels if ch not in cached]
        self.segments = dict(cached)
        self.timeline.set_segments({ch: cached.get(ch, []) for ch in self.channels})
        if not missing:
            self._search_done({}, "", day)
            return
        self.info.setText(f"Buscando grabaciones del {day:%d/%m/%Y}… "
                          "(podés hacer clic en la línea de tiempo mientras tanto)")
        self._search = SearchThread(self.dev, host, missing, day, self)
        self._search.partial.connect(self._search_partial)
        self._search.done.connect(lambda res, err, d=day: self._search_done(res, err, d))
        self._search.start()

    def _search_partial(self, ch: int, segs: list):
        self.segments[ch] = segs
        self.timeline.set_segments({c: self.segments.get(c, []) for c in self.channels})

    def _search_done(self, result: dict, error: str, day: date | None = None):
        self.segments.update(result)
        if day and not error and day < date.today():
            for ch, segs in result.items():
                _CACHE[(self.dev.id, ch, day)] = segs
        result = {c: self.segments.get(c, []) for c in self.channels}
        self.timeline.set_segments(result)
        total = sum(len(v) for v in result.values())
        if error:
            self.info.setText(f"⚠ {error}")
        elif total == 0:
            self.info.setText("No hay grabaciones ese día en los canales elegidos.")
        else:
            first = min(s.start for v in result.values() for s in v)
            last = max(s.end for v in result.values() for s in v)
            last_txt = "24:00" if last.date() > first.date() else f"{last:%H:%M}"
            self.info.setText(f"{total} segmento(s) grabados entre {first:%H:%M} y {last_txt}. "
                              "Clic en la línea para reproducir · rueda = zoom · arrastrar = mover.")
            if not self.playing and self.current is None:
                self.timeline.set_cursor(first)

    # ================= reproducción =================
    def _snap(self, t: datetime) -> datetime:
        """Si t cae en un hueco sin grabación, salta al próximo segmento."""
        segs = [s for v in self.segments.values() for s in v]
        if not segs or any(s.start <= t < s.end for s in segs):
            return t
        after = [s.start for s in segs if s.start > t]
        return min(after) if after else t

    def seek(self, t: datetime):
        if not self.dev or not self.channels:
            return
        t = self._snap(t)
        day_end = datetime.combine(t.date(), dtime(23, 59, 59))
        self.play_start = self.current = t
        self.playing = True
        self.play_btn.setText("⏸ Pausa")
        self.timeline.set_cursor(t)
        self._update_clock()
        self._pending_seek = None
        self._clock_tile = None
        for i, ch in enumerate(self.channels):
            tile = self.tiles[i]
            endpoint = self.resolver.endpoint(self.dev, ch)
            title = f"{self.dev.channel_label(ch)} · grabación"
            if endpoint is None:
                tile.wait(self.dev.id, ch, title, self.resolver.status(self.dev, ch))
                self._pending_seek = t
                continue
            tile.play(self.dev.id, ch, playback_url(self.dev, ch, t, day_end, endpoint),
                      title, self.cfg.network_caching)

    def _resolver_changed(self, dev_id: str):
        if self._pending_seek and self.dev and dev_id == self.dev.id:
            self.seek(self._pending_seek)

    def _on_position(self, tile: VideoTile, sec: float):
        if not self.playing or not self.play_start:
            return
        if self._clock_tile is None:
            self._clock_tile = tile  # el primer canal con video marca la hora
        if tile is not self._clock_tile:
            return
        self.current = self.play_start + timedelta(seconds=sec)
        self.timeline.set_cursor(self.current)
        self._update_clock()

    def _update_clock(self):
        t = self.current
        self.clock.setText(f"{WEEKDAYS[t.weekday()]} {t:%d/%m %H:%M:%S}" if t else "--:--:--")

    def toggle_play(self):
        if self.playing:
            self.pause()
        else:
            target = self.current
            if target is None:
                segs = [s for v in self.segments.values() for s in v]
                target = min((s.start for s in segs), default=None)
            if target is None:
                self.status_message.emit("Elegí un momento en la línea de tiempo", 3000)
                return
            self.seek(target)

    def pause(self):
        for t in self.tiles:
            t.stop()
        self.playing = False
        self.play_btn.setText("▶ Reproducir")
        self._update_rec_button()

    def stop_all(self):
        self.pause()
        for t in self.tiles:
            t.clear()
        self.current = self.play_start = None
        self._update_clock()

    def step(self, seconds: int):
        if self.current:
            self.seek(self.current + timedelta(seconds=seconds))

    def _event_starts(self) -> list[datetime]:
        return sorted({s.start for v in self.segments.values() for s in v})

    def next_event(self):
        ref = self.current or self.timeline.day_start
        nxt = [t for t in self._event_starts() if t > ref + timedelta(seconds=1)]
        if nxt:
            self.seek(nxt[0])
        else:
            self.status_message.emit("No hay más eventos ese día", 3000)

    def prev_event(self):
        ref = self.current or self.timeline.day_start + timedelta(days=1)
        prev = [t for t in self._event_starts() if t < ref - timedelta(seconds=3)]
        if prev:
            self.seek(prev[-1])
        else:
            self.status_message.emit("No hay eventos anteriores ese día", 3000)

    # ================= captura y clips =================
    def snapshot(self):
        t = self.selected
        if not t or not t.is_assigned():
            return
        when = self.current or datetime.now()
        path = media_dir("image") / f"{safe_name(t.title_text)}_{when:%Y%m%d_%H%M%S}.png"
        ok = t.snapshot(str(path))
        self.status_message.emit(f"Captura guardada: {path}" if ok else "No hay imagen para capturar", 5000)

    def toggle_recording(self):
        active = [t for t in self.tiles[:len(self.channels)] if t.is_recording()]
        if active:
            for t in active:
                t.stop_recording()
            return
        when = self.current or datetime.now()
        started = 0
        for i, ch in enumerate(self.channels):
            t = self.tiles[i]
            path = media_dir("video") / f"{safe_name(self.dev.name)}_canal{ch}_{when:%Y%m%d_%H%M%S}.mp4"
            started += t.start_recording(str(path))
        if not started:
            self.status_message.emit("Primero reproducí una grabación", 3000)
        else:
            self.rec_btn.setText("■ Detener clip")

    def _on_recording(self, tile: VideoTile, path: str, status: str):
        if status.startswith("error"):
            QMessageBox.warning(self, "Grabar clip", f"No se pudo grabar {os.path.basename(path)}:\n{status}")
        elif status == "stopped":
            self.status_message.emit(f"Clip guardado: {path}", 6000)
        self._update_rec_button()

    def _update_rec_button(self):
        active = any(t.is_recording() for t in self.tiles)
        self.rec_btn.setText("■ Detener clip" if active else "● Grabar clip")

    def shutdown(self):
        if self._search and self._search.isRunning():
            self._search.wait(5000)
        for t in self.tiles:
            t.release()
