"""Ventana principal: lista de dispositivos + mosaico de cámaras en vivo."""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QMimeData, QStandardPaths, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPalette
from PyQt6.QtWidgets import (
    QTabWidget,
    QPushButton,
    QApplication, QComboBox, QDockWidget, QGridLayout, QLabel, QMainWindow, QMenu,
    QMessageBox, QToolBar, QTreeWidget, QTreeWidgetItem, QWidget,
)

from .config import KIND_CUSTOM, KIND_NVR, SUBTYPE_MAIN, SUBTYPE_SUB, Config, Device
from .dialogs import AutoDiscoverDialog, DeviceDialog, ImportDialog, ScanThread
from .resolver import Resolver
from .player import MIME_STREAM, VideoTile, shutdown_workers
from .playback import PlaybackView, media_dir, safe_name

MAX_TILES = 16
ROLE = Qt.ItemDataRole.UserRole


class DeviceTree(QTreeWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def mimeData(self, items):
        md = QMimeData()
        data = items[0].data(0, ROLE) if items else None
        if data and data[1]:
            md.setData(MIME_STREAM, f"{data[0]}:{data[1]}".encode())
        return md

    def mimeTypes(self):
        return [MIME_STREAM]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("DMSS Linux")
        self.resize(1280, 800)
        self.cfg = Config.load()
        self.resolver = Resolver(self.cfg, self)
        self.resolver.changed.connect(lambda dev_id: self.refresh_streams(dev_id))
        self.maximized_tile: VideoTile | None = None
        self.selected: VideoTile | None = None

        # ----- mosaico -----
        self.grid_host = QWidget()
        self.grid_host.setStyleSheet("background:#000;")
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(2, 2, 2, 2)
        self.grid.setSpacing(2)
        self.tiles = [VideoTile(i) for i in range(MAX_TILES)]
        for t in self.tiles:
            t.clicked.connect(self.select_tile)
            t.double_clicked.connect(self.toggle_maximize)
            t.dropped.connect(lambda tile, dev, ch: self.assign(tile, dev, ch))
            t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            t.customContextMenuRequested.connect(lambda pos, tile=t: self.tile_menu(tile, pos))
            t.recording_changed.connect(self._live_recording_changed)
        self.playback = PlaybackView(self.cfg, self.resolver)
        self.playback.status_message.connect(lambda m, ms: self.statusBar().showMessage(m, ms))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.grid_host, "● En vivo")
        self.tabs.addTab(self.playback, "⏵ Reproducción")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.setCentralWidget(self.tabs)

        # ----- dispositivos -----
        self.tree = DeviceTree()
        self.tree.itemDoubleClicked.connect(self.tree_double_click)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        dock = QDockWidget("Dispositivos", self)
        dock.setObjectName("devices")
        dock.setWidget(self.tree)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.dock = dock

        self._build_toolbar()
        self.status = QLabel()
        self.statusBar().addPermanentWidget(self.status)
        self.new_found_btn = QPushButton()
        self.new_found_btn.setFlat(True)
        self.new_found_btn.setStyleSheet("color:#e0b000; font-weight:bold;")
        self.new_found_btn.clicked.connect(lambda: self.discover(self._last_scan))
        self.new_found_btn.hide()
        self.statusBar().addWidget(self.new_found_btn)
        self._bg_scan = None
        self._last_scan: list = []
        self._ignored_ips: set = set()
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(5 * 60 * 1000)
        self._scan_timer.timeout.connect(self._background_scan)
        if self.cfg.auto_scan:
            QTimer.singleShot(3000, self._background_scan)
        self._setup_auto_scan()

        self.refresh_tree()
        self.select_tile(self.tiles[0])
        self.restore_tiles()
        self.apply_layout(self.cfg.layout if self.cfg.layout in (1, 4, 9, 16) else 4)
        if not self.cfg.devices:
            self.statusBar().showMessage("Agregá un dispositivo (Ctrl+N) o buscá en la red para empezar.")

    # ================= toolbar =================
    def _build_toolbar(self):
        tb = QToolBar("Principal")
        tb.setObjectName("main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(tb)

        def act(text, slot, shortcut=None, icon=None, tip=None):
            a = QAction(QIcon.fromTheme(icon) if icon else QIcon(), text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
            tb.addAction(a)
            return a

        act("Agregar", self.add_device, "Ctrl+N", "list-add", "Agregar dispositivo")
        act("Importar QR / SN", self.import_devices, "Ctrl+I", "view-barcode-qr",
            "Importar desde el QR de «Compartir» de DMSS o un número de serie")
        act("Auto-descubrir", self.discover, "Ctrl+F", "edit-find",
            "Buscar cámaras y grabadores en la red y agregarlos automáticamente")
        tb.addSeparator()

        self.live_actions = []
        group = QActionGroup(self)
        self.layout_actions = {}
        for n in (1, 4, 9, 16):
            a = QAction(f"{n}", self, checkable=True)
            a.setToolTip(f"Vista de {n} cámara(s)")
            a.setShortcut(QKeySequence(f"Ctrl+{ {1: 1, 4: 2, 9: 3, 16: 4}[n] }"))
            a.triggered.connect(lambda _, n=n: self.apply_layout(n))
            group.addAction(a)
            tb.addAction(a)
            self.layout_actions[n] = a
            self.live_actions.append(a)
        tb.addSeparator()

        tb.addWidget(QLabel(" Calidad: "))
        self.quality = QComboBox()
        self.quality.addItem("Auto", "auto")
        self.quality.addItem("Principal (HD)", "main")
        self.quality.addItem("Secundaria (SD)", "sub")
        self.quality.setCurrentIndex(max(0, self.quality.findData(self.cfg.quality)))
        self.quality.setToolTip("Auto: secundaria en mosaico, principal en vista individual")
        self.quality.currentIndexChanged.connect(self.quality_changed)
        tb.addWidget(self.quality)
        tb.addSeparator()

        self.live_actions += [
            act("Captura", self.snapshot, "Ctrl+S", "camera-photo", "Guardar captura de la cámara seleccionada"),
            act("Grabar", self.toggle_live_recording, "Ctrl+R", "media-record",
                "Grabar en MP4 la cámara seleccionada (otra vez para detener)"),
            act("Cerrar", self.close_selected, "Delete", "media-playback-stop", "Cerrar la cámara seleccionada"),
            act("Cerrar todas", self.close_all, "Ctrl+Shift+Delete", "edit-clear-all"),
        ]
        tb.addSeparator()
        act("Pantalla completa", self.toggle_fullscreen, "F11", "view-fullscreen")

        esc = QAction(self)
        esc.setShortcut(QKeySequence("Escape"))
        esc.triggered.connect(self.escape)
        self.addAction(esc)

    # ================= dispositivos =================
    def refresh_tree(self):
        if hasattr(self, "playback"):
            self.playback.reload_devices()
        self.tree.clear()
        for dev in self.cfg.devices:
            top = QTreeWidgetItem([f"{dev.name}  ({dev.address_label()})"])
            top.setData(0, ROLE, (dev.id, 0 if dev.kind == KIND_NVR else 1))
            top.setIcon(0, QIcon.fromTheme("network-server" if dev.kind == KIND_NVR else "camera-web"))
            if dev.kind == KIND_NVR:
                for ch in range(1, dev.channel_count + 1):
                    it = QTreeWidgetItem([f"Canal {ch}"])
                    it.setData(0, ROLE, (dev.id, ch))
                    it.setIcon(0, QIcon.fromTheme("camera-video"))
                    top.addChild(it)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)

    def add_device(self, host: str = "", name: str = ""):
        dlg = DeviceDialog(self)
        if host:
            dlg.prefill(host, name)
        if dlg.exec():
            self.cfg.devices.append(dlg.result_device)
            self.save()
            self.refresh_tree()

    def import_devices(self):
        dlg = ImportDialog(self)
        if dlg.exec() and dlg.devices:
            existing = {d.sn for d in self.cfg.devices if d.sn}
            added = [d for d in dlg.devices if not (d.sn and d.sn in existing)]
            self.cfg.devices.extend(added)
            self.save()
            self.refresh_tree()
            skipped = len(dlg.devices) - len(added)
            msg = f"{len(added)} dispositivo(s) importado(s)"
            if skipped:
                msg += f", {skipped} ya existían"
            self.statusBar().showMessage(msg, 6000)
            if len(added) == 1:
                self.open_all(added[0])

    def edit_device(self, dev: Device):
        dlg = DeviceDialog(self, dev)
        if dlg.exec():
            idx = self.cfg.devices.index(dev)
            self.cfg.devices[idx] = dlg.result_device
            for ch in range(0, dlg.result_device.channel_count + 1):
                self.resolver.retry(dlg.result_device, ch)
            self.save()
            self.refresh_tree()
            for t in self.tiles:  # reiniciar los streams de ese equipo con los datos nuevos
                if t.device_id == dev.id:
                    if t.channel > dlg.result_device.channel_count:
                        t.clear()
                    else:
                        self.assign(t, dev.id, t.channel)

    def delete_device(self, dev: Device):
        if QMessageBox.question(self, "Eliminar", f"¿Eliminar «{dev.name}»?") != QMessageBox.StandardButton.Yes:
            return
        for t in self.tiles:
            if t.device_id == dev.id:
                t.clear()
        self.cfg.devices.remove(dev)
        self.save()
        self.refresh_tree()

    def known_addresses(self) -> tuple[set, set]:
        hosts = {d.host for d in self.cfg.devices if d.host}
        sns = {d.sn for d in self.cfg.devices if d.sn}
        return hosts, sns

    def discover(self, results=None):
        if not isinstance(results, list):  # QAction.triggered pasa un bool
            results = None
        self.new_found_btn.hide()
        hosts, sns = self.known_addresses()
        dlg = AutoDiscoverDialog(hosts, sns, self, results=results, auto_scan=self.cfg.auto_scan)
        dlg.exec()
        self.cfg.auto_scan = dlg.auto_scan.isChecked()
        self._ignored_ips |= {f.ip for f in dlg.found}  # no volver a avisar por lo ya visto
        if dlg.added:
            self.cfg.devices.extend(dlg.added)
            self.refresh_tree()
            self.statusBar().showMessage(f"{len(dlg.added)} equipo(s) agregado(s)", 6000)
            if len(dlg.added) == 1:
                self.open_all(dlg.added[0])
        self.save()
        self._setup_auto_scan()

    # ---------- búsqueda automática en segundo plano ----------
    def _setup_auto_scan(self):
        if self.cfg.auto_scan:
            if not self._scan_timer.isActive():
                self._scan_timer.start()
        else:
            self._scan_timer.stop()

    def _background_scan(self):
        if self._bg_scan and self._bg_scan.isRunning():
            return
        self._bg_scan = ScanThread(self)
        self._bg_scan.done.connect(self._background_done)
        self._bg_scan.start()

    def _background_done(self, results: list):
        hosts, sns = self.known_addresses()
        new = [f for f in results if f.ip not in hosts and not (f.sn and f.sn in sns)
               and f.ip not in self._ignored_ips]
        self._last_scan = results
        if new:
            self.new_found_btn.setText(f"🔔 {len(new)} equipo(s) nuevo(s) en la red — Agregar")
            self.new_found_btn.show()
        else:
            self.new_found_btn.hide()

    def tree_double_click(self, item, _col):
        dev_id, ch = item.data(0, ROLE)
        if ch == 0:  # doble clic en el NVR: abre todos sus canales
            self.open_all(self.cfg.device(dev_id))
            return
        target = self.selected if self.selected and not self.selected.is_assigned() else None
        target = target or self.next_free_tile() or self.selected
        self.assign(target, dev_id, ch)

    def tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        if not item:
            m = QMenu(self)
            m.addAction("Agregar dispositivo…", self.add_device)
            m.addAction("Auto-descubrir…", self.discover)
            m.exec(self.tree.viewport().mapToGlobal(pos))
            return
        dev_id, ch = item.data(0, ROLE)
        dev = self.cfg.device(dev_id)
        m = QMenu(self)
        if ch:
            m.addAction("Ver en recuadro seleccionado", lambda: self.assign(self.selected, dev_id, ch))
        if dev.kind != KIND_CUSTOM:
            m.addAction("Ver grabaciones…", lambda: self.open_playback(dev_id, ch or 1))
        if dev.kind == KIND_NVR:
            m.addAction("Ver todos los canales", lambda: self.open_all(dev))
        m.addSeparator()
        m.addAction("Editar…", lambda: self.edit_device(dev))
        m.addAction("Eliminar", lambda: self.delete_device(dev))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def open_all(self, dev: Device):
        n = dev.channel_count
        layout = next((l for l in (1, 4, 9, 16) if l >= n), 16)
        self.apply_layout(layout)
        for t in self.tiles:
            t.clear()
        for ch in range(1, min(n, 16) + 1):
            self.assign(self.tiles[ch - 1], dev.id, ch)

    # ================= mosaico =================
    def visible_tiles(self) -> list[VideoTile]:
        if self.maximized_tile:
            return [self.maximized_tile]
        return self.tiles[: self.cfg.layout]

    def apply_layout(self, n: int):
        self.maximized_tile = None
        self.cfg.layout = n
        self.layout_actions[n].setChecked(True)
        self._relayout()
        self.save()

    def _relayout(self):
        for t in self.tiles:
            self.grid.removeWidget(t)
            t.hide()
        visible = self.visible_tiles()
        cols = {1: 1, 4: 2, 9: 3, 16: 4}.get(len(visible), 1)
        for i, t in enumerate(visible):
            self.grid.addWidget(t, i // cols, i % cols)
            t.show()
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
            self.grid.setRowStretch(c, 1 if c < cols else 0)
        # Los recuadros ocultos no consumen ancho de banda.
        for t in self.tiles:
            if t not in visible:
                t.stop()
        self.refresh_streams()
        if self.selected not in visible:
            self.select_tile(visible[0])

    def subtype(self) -> int:
        q = self.quality.currentData() if hasattr(self, "quality") else self.cfg.quality
        if q == "main":
            return SUBTYPE_MAIN
        if q == "sub":
            return SUBTYPE_SUB
        return SUBTYPE_MAIN if len(self.visible_tiles()) == 1 else SUBTYPE_SUB

    def refresh_streams(self, only_device: str | None = None):
        """(Re)inicia los recuadros visibles con la calidad que corresponde."""
        for t in self.visible_tiles():
            if not t.is_assigned() or (only_device and t.device_id != only_device):
                continue
            dev = self.cfg.device(t.device_id)
            if not dev:
                t.clear()
                continue
            self.start_tile(t, dev, t.channel)
        in_use = {(t.device_id, t.channel) for t in self.visible_tiles() if t.is_assigned()}
        self.resolver.release_unused(in_use)
        self.update_status()

    def start_tile(self, t: VideoTile, dev: Device, ch: int, force: bool = False):
        title = dev.channel_label(ch)
        endpoint = self.resolver.endpoint(dev, ch)
        if endpoint is None:
            err = self.resolver.error(dev, ch)
            t.wait(dev.id, ch, title, err or self.resolver.status(dev, ch), error=bool(err))
            return
        url = dev.rtsp_url(ch, self.subtype(), endpoint)
        if not force and t.device_id == dev.id and t.url == url and (t.is_live() or t.auth_failed()):
            return
        t.play(dev.id, ch, url, title, self.cfg.network_caching)

    def assign(self, tile: VideoTile | None, dev_id: str, ch: int, force: bool = True):
        dev = self.cfg.device(dev_id)
        if not tile or not dev:
            return
        self.start_tile(tile, dev, ch, force)
        self.select_tile(tile)
        self.save()
        self.update_status()

    def reconnect(self, tile: VideoTile):
        dev = self.cfg.device(tile.device_id)
        if dev:
            self.resolver.retry(dev, tile.channel)
            self.assign(tile, dev.id, tile.channel)

    def next_free_tile(self) -> VideoTile | None:
        return next((t for t in self.visible_tiles() if not t.is_assigned()), None)

    def select_tile(self, tile: VideoTile):
        if self.selected:
            self.selected.set_selected(False)
        self.selected = tile
        tile.set_selected(True)

    def toggle_maximize(self, tile: VideoTile):
        self.select_tile(tile)
        self.maximized_tile = None if self.maximized_tile else tile
        self._relayout()

    def tile_menu(self, tile: VideoTile, pos):
        self.select_tile(tile)
        m = QMenu(self)
        m.addAction("Restaurar mosaico" if self.maximized_tile else "Maximizar",
                    lambda: self.toggle_maximize(tile))
        if tile.is_assigned():
            m.addAction("Captura", self.snapshot)
            m.addAction("Detener grabación" if tile.is_recording() else "Grabar en MP4",
                        self.toggle_live_recording)
            dev = self.cfg.device(tile.device_id)
            if dev and dev.kind != KIND_CUSTOM:
                m.addAction("Ver grabaciones de este canal",
                            lambda: self.open_playback(tile.device_id, tile.channel))
            m.addAction("Reconectar", lambda: self.reconnect(tile))
            m.addSeparator()
            m.addAction("Cerrar", self.close_selected)
        m.exec(tile.mapToGlobal(pos))

    def quality_changed(self):
        self.cfg.quality = self.quality.currentData()
        self.save()
        self.refresh_streams()

    def snapshot(self):
        t = self.selected
        if not t or not t.is_assigned():
            self.statusBar().showMessage("Seleccioná una cámara con video.", 3000)
            return
        base = self.cfg.snapshot_dir or os.path.join(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation), "DMSS")
        Path(base).mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in t.title_text)
        path = os.path.join(base, f"{safe}_{datetime.now():%Y%m%d_%H%M%S}.png")
        if t.snapshot(path):
            self.statusBar().showMessage(f"Captura guardada: {path}", 5000)
        else:
            self.statusBar().showMessage("No se pudo tomar la captura (¿hay video?).", 4000)

    def toggle_live_recording(self):
        t = self.selected
        if not t or not t.is_assigned():
            self.statusBar().showMessage("Seleccioná una cámara con video.", 3000)
            return
        if t.is_recording():
            t.stop_recording()
            return
        path = media_dir("video") / f"{safe_name(t.title_text)}_{datetime.now():%Y%m%d_%H%M%S}.mp4"
        if not t.start_recording(str(path)):
            self.statusBar().showMessage("La cámara todavía no tiene video.", 3000)
        else:
            self.statusBar().showMessage("Grabando… (Ctrl+R para detener)", 4000)

    def _live_recording_changed(self, tile, path: str, status: str):
        if status == "stopped":
            self.statusBar().showMessage(f"Video guardado: {path}", 8000)
        elif status.startswith("error"):
            QMessageBox.warning(self, "Grabar", f"No se pudo grabar:\n{status}")

    # ================= reproducción =================
    def open_playback(self, dev_id: str, channel: int):
        self.playback.reload_devices(prefer=(dev_id, channel))
        self.tabs.setCurrentWidget(self.playback)

    def _tab_changed(self, idx: int):
        in_playback = self.tabs.widget(idx) is self.playback
        for a in self.live_actions:
            a.setEnabled(not in_playback)
        self.quality.setEnabled(not in_playback)
        if in_playback:
            for t in self.tiles:  # liberar ancho de banda mientras se reproduce
                if not t.is_recording():
                    t.stop()
            self.playback.setFocus()
        else:
            self.playback.pause()
            self.refresh_streams()

    def close_selected(self):
        if self.selected:
            self.selected.clear()
            self.save()
            self.update_status()

    def close_all(self):
        for t in self.tiles:
            t.clear()
        self.save()
        self.update_status()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self.dock.show()
            self.findChild(QToolBar).show()
            self.statusBar().show()
        else:
            self.dock.hide()
            self.findChild(QToolBar).hide()
            self.statusBar().hide()
            self.showFullScreen()

    def escape(self):
        if self.isFullScreen():
            self.toggle_fullscreen()
        elif self.maximized_tile:
            self.toggle_maximize(self.maximized_tile)

    def update_status(self):
        active = sum(1 for t in self.visible_tiles() if t.is_assigned())
        q = "HD" if self.subtype() == SUBTYPE_MAIN else "SD"
        self.status.setText(f"{active} cámara(s) activas · stream {q}")

    # ================= persistencia =================
    def restore_tiles(self):
        for t, entry in zip(self.tiles, self.cfg.tiles):
            if entry and self.cfg.device(entry[0]):
                t.device_id, t.channel = entry[0], int(entry[1])
                t.url = ""  # se completa en refresh_streams (vía apply_layout)

    def save(self):
        self.cfg.tiles = [[t.device_id, t.channel] if t.is_assigned() else None for t in self.tiles]
        self.cfg.save()

    def closeEvent(self, ev):
        self.save()
        self.resolver.shutdown()
        if self._bg_scan and self._bg_scan.isRunning():
            self._bg_scan.wait(5000)
        for t in self.tiles:
            t.release()
        self.playback.shutdown()
        shutdown_workers(3000)
        super().closeEvent(ev)


def apply_dark_theme(app: QApplication):
    """Bajo XWayland no siempre se carga el tema de KDE: usamos Fusion oscuro propio."""
    app.setStyle("Fusion")
    p = QPalette()
    base, text, accent = QColor(30, 31, 34), QColor(225, 225, 225), QColor(45, 140, 240)
    for role, color in {
        QPalette.ColorRole.Window: QColor(40, 42, 46), QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: base, QPalette.ColorRole.AlternateBase: QColor(45, 47, 52),
        QPalette.ColorRole.Text: text, QPalette.ColorRole.Button: QColor(50, 52, 57),
        QPalette.ColorRole.ButtonText: text, QPalette.ColorRole.Highlight: accent,
        QPalette.ColorRole.HighlightedText: QColor("white"), QPalette.ColorRole.ToolTipBase: base,
        QPalette.ColorRole.ToolTipText: text, QPalette.ColorRole.PlaceholderText: QColor(130, 130, 130),
    }.items():
        p.setColor(role, color)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(110, 110, 110))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(110, 110, 110))
    app.setPalette(p)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("DMSS Linux")
    app.setDesktopFileName("dmss-linux")
    app.setWindowIcon(QIcon.fromTheme("camera-video"))
    apply_dark_theme(app)
    w = MainWindow()
    w.show()
    # Ctrl+C / SIGTERM: cerrar ordenadamente (incluye los túneles P2P).
    import signal
    from PyQt6.QtCore import QTimer
    signal.signal(signal.SIGINT, lambda *_: w.close())
    signal.signal(signal.SIGTERM, lambda *_: w.close())
    tick = QTimer()
    tick.timeout.connect(lambda: None)  # deja que Python atienda las señales
    tick.start(300)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
