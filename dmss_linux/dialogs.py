"""Diálogos: alta/edición de dispositivo y búsqueda ONVIF en la red."""
from __future__ import annotations

from urllib.parse import quote

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox,
    QVBoxLayout,
)

from .config import CONN_IP, CONN_P2P, KIND_CAMERA, KIND_CUSTOM, KIND_LABELS, KIND_NVR, Device
from .discovery import tcp_check


class DeviceDialog(QDialog):
    def __init__(self, parent=None, device: Device | None = None):
        super().__init__(parent)
        self.setWindowTitle("Editar dispositivo" if device else "Agregar dispositivo")
        self.setMinimumWidth(460)
        self._device = device

        self.name = QLineEdit()
        self.kind = QComboBox()
        for k, label in KIND_LABELS.items():
            self.kind.addItem(label, k)
        self.connection = QComboBox()
        self.connection.addItem("IP / red local", CONN_IP)
        self.connection.addItem("P2P por número de serie (remoto)", CONN_P2P)
        self.sn = QLineEdit()
        self.sn.setPlaceholderText("Número de serie (etiqueta del equipo)")
        self.host = QLineEdit()
        self.host.setPlaceholderText("192.168.1.108  (vacío = buscar el SN en la LAN)")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(554)
        self.user = QLineEdit("admin")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.channels = QSpinBox()
        self.channels.setRange(1, 128)
        self.channels.setValue(4)
        self.url = QLineEdit()
        self.url.setPlaceholderText("rtsp://usuario:clave@host:554/ruta")

        form = QFormLayout()
        form.addRow("Nombre:", self.name)
        form.addRow("Tipo:", self.kind)
        form.addRow("Conexión:", self.connection)
        form.addRow("Nº de serie:", self.sn)
        form.addRow("IP / Host:", self.host)
        form.addRow("Puerto RTSP:", self.port)
        form.addRow("Usuario:", self.user)
        form.addRow("Contraseña:", self.password)
        form.addRow("Canales:", self.channels)
        form.addRow("URL RTSP:", self.url)
        self.form = form

        self.test_btn = QPushButton("Probar conexión")
        self.test_btn.clicked.connect(self._test)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("color:gray; font-size:11px;")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.preview)
        row = QHBoxLayout()
        row.addWidget(self.test_btn)
        row.addStretch()
        row.addWidget(buttons)
        lay.addLayout(row)

        if device:
            self.name.setText(device.name)
            self.kind.setCurrentIndex(self.kind.findData(device.kind))
            self.host.setText(device.host)
            self.port.setValue(device.port)
            self.user.setText(device.user)
            self.password.setText(device.password)
            self.channels.setValue(device.channels)
            self.url.setText(device.url)
            self.sn.setText(device.sn)
            self.connection.setCurrentIndex(max(0, self.connection.findData(device.connection)))

        self.kind.currentIndexChanged.connect(self._sync)
        self.connection.currentIndexChanged.connect(self._sync)
        for w in (self.host, self.user, self.url, self.sn):
            w.textChanged.connect(self._sync)
        self.port.valueChanged.connect(self._sync)
        self._sync()

    def prefill(self, host: str, name: str = ""):
        self.host.setText(host)
        if name:
            self.name.setText(name)

    def _sync(self):
        kind = self.kind.currentData()
        custom = kind == KIND_CUSTOM
        p2p = self.connection.currentData() == CONN_P2P
        for w in (self.port, self.user, self.password, self.connection, self.sn):
            self.form.setRowVisible(w, not custom)
        self.form.setRowVisible(self.host, not custom and not p2p)
        self.form.setRowVisible(self.channels, kind == KIND_NVR)
        self.form.setRowVisible(self.url, custom)
        dev = self._build()
        endpoint = ("127.0.0.1", "<túnel>") if dev.connection == CONN_P2P else (
            (dev.host or "<IP del SN>", dev.port))
        shown = dev.rtsp_url(1, 0, endpoint)
        if dev.password:
            shown = shown.replace(f":{quote(dev.password, safe='')}@", ":****@")
        self.preview.setText(f"Stream: {shown}" if not custom else "")

    def _build(self) -> Device:
        kwargs = dict(
            name=self.name.text().strip() or self.host.text().strip() or "Dispositivo",
            kind=self.kind.currentData(),
            host=self.host.text().strip(),
            port=self.port.value(),
            user=self.user.text().strip(),
            password=self.password.text(),
            channels=self.channels.value() if self.kind.currentData() == KIND_NVR else 1,
            url=self.url.text().strip(),
            sn=self.sn.text().strip().upper(),
            connection=self.connection.currentData(),
        )
        if self._device:
            kwargs["id"] = self._device.id
        return Device(**kwargs)

    def _test(self):
        dev = self._build()
        if dev.kind == KIND_CUSTOM:
            from urllib.parse import urlparse
            u = urlparse(dev.url)
            host, port = u.hostname, u.port or 554
        elif dev.connection == CONN_P2P:
            QMessageBox.information(self, "Probar", "La conexión P2P se prueba al abrir un canal.")
            return
        else:
            host, port = dev.host, dev.port
        if not host:
            QMessageBox.warning(self, "Probar", "Falta la IP / host.")
            return
        ok, msg = tcp_check(host, port)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Probar conexión", msg)

    def _accept(self):
        dev = self._build()
        if dev.kind == KIND_CUSTOM and not dev.url.startswith(("rtsp://", "rtsps://", "http://", "https://")):
            QMessageBox.warning(self, "Error", "Ingresá una URL válida (rtsp://…).")
            return
        if dev.kind != KIND_CUSTOM:
            if dev.connection == CONN_P2P and not dev.sn:
                QMessageBox.warning(self, "Error", "Para P2P hace falta el número de serie.")
                return
            if dev.connection == CONN_IP and not (dev.host or dev.sn):
                QMessageBox.warning(self, "Error", "Ingresá la IP/host o el número de serie.")
                return
        self.result_device = dev
        self.accept()


class ScanThread(QThread):
    done = pyqtSignal(list)

    def run(self):
        from .autodiscover import discover_all
        self.done.emit(discover_all(3.0))


class _AddThread(QThread):
    progress = pyqtSignal(int, object, str)  # fila, Device|None, nota

    def __init__(self, items, user, password, parent=None):
        super().__init__(parent)
        self.items, self.user, self.password = items, user, password

    def run(self):
        from concurrent.futures import ThreadPoolExecutor
        from .autodiscover import build_device

        def work(item):
            row, found = item
            dev, note = build_device(found, self.user, self.password)
            self.progress.emit(row, dev, note)

        with ThreadPoolExecutor(6) as ex:
            list(ex.map(work, self.items))


class AutoDiscoverDialog(QDialog):
    """Busca equipos (ONVIF + Dahua), marca los ya agregados, prueba credenciales,
    detecta canales y agrega los seleccionados de una vez."""

    COLS = ("Equipo", "IP", "Nº de serie", "Modelo", "Estado")

    def __init__(self, known_hosts: set, known_sns: set, parent=None, results=None,
                 auto_scan: bool = True):
        super().__init__(parent)
        from PyQt6.QtWidgets import QAbstractItemView, QCheckBox, QHeaderView, QTableWidget

        self.setWindowTitle("Auto-descubrir cámaras y grabadores")
        self.setMinimumSize(820, 460)
        self.known_hosts, self.known_sns = known_hosts, known_sns
        self.found = []
        self.added: list[Device] = []
        self._scan = self._adder = None

        self.info = QLabel()
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setStretchLastSection(True)

        self.user = QLineEdit("admin")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("contraseña de los equipos")
        cred = QHBoxLayout()
        cred.addWidget(QLabel("Usuario:"))
        cred.addWidget(self.user)
        cred.addWidget(QLabel("Contraseña:"))
        cred.addWidget(self.password, 1)

        self.auto_scan = QCheckBox("Buscar equipos nuevos automáticamente en segundo plano")
        self.auto_scan.setChecked(auto_scan)

        self.rescan_btn = QPushButton("Buscar de nuevo")
        self.rescan_btn.clicked.connect(self.scan)
        self.add_btn = QPushButton("Probar y agregar seleccionados")
        self.add_btn.setDefault(True)
        self.add_btn.clicked.connect(self._add_selected)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)

        hint = QLabel("Se usa el mismo usuario/contraseña para todos los seleccionados; los que fallen "
                      "quedan marcados para reintentar con otras credenciales. Si un equipo no aparece, "
                      "habilitá ONVIF en él o agregalo a mano por IP.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:gray; font-size:11px;")

        lay = QVBoxLayout(self)
        lay.addWidget(self.info)
        lay.addWidget(self.table, 1)
        lay.addLayout(cred)
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addWidget(self.auto_scan)
        row.addStretch()
        row.addWidget(self.rescan_btn)
        row.addWidget(self.add_btn)
        row.addWidget(close)
        lay.addLayout(row)

        if results is not None:
            self._show(results)
        else:
            self.scan()

    def is_known(self, f) -> bool:
        return f.ip in self.known_hosts or (f.sn and f.sn in self.known_sns)

    def scan(self):
        self.table.setRowCount(0)
        self.info.setText("Buscando en la red local (ONVIF + Dahua)…")
        self.rescan_btn.setEnabled(False)
        self.add_btn.setEnabled(False)
        self._scan = ScanThread(self)
        self._scan.done.connect(self._show)
        self._scan.start()

    def _show(self, results: list):
        from PyQt6.QtWidgets import QTableWidgetItem
        self.found = results
        self.rescan_btn.setEnabled(True)
        self.table.setRowCount(len(results))
        new = 0
        for r, f in enumerate(results):
            known = self.is_known(f)
            new += not known
            first = QTableWidgetItem(f.label())
            first.setFlags(first.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            first.setCheckState(Qt.CheckState.Unchecked if known else Qt.CheckState.Checked)
            if known:
                first.setFlags(first.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 0, first)
            for c, text in enumerate((f.ip, f.sn or "—", f.model or "—",
                                      "ya agregado" if known else "nuevo"), start=1):
                it = QTableWidgetItem(text)
                if known:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(r, c, it)
        self.info.setText(f"{len(results)} equipo(s) en la red · {new} nuevo(s)")
        self.add_btn.setEnabled(new > 0)

    def _add_selected(self):
        items = [(r, f) for r, f in enumerate(self.found)
                 if self.table.item(r, 0).checkState() == Qt.CheckState.Checked]
        if not items:
            QMessageBox.information(self, "Agregar", "Marcá al menos un equipo.")
            return
        for r, _ in items:
            self._set_state(r, "probando…", "#e0b000")
        self.add_btn.setEnabled(False)
        self.rescan_btn.setEnabled(False)
        self._pending = len(items)
        self._adder = _AddThread(items, self.user.text().strip(), self.password.text(), self)
        self._adder.progress.connect(self._on_progress)
        self._adder.start()

    def _on_progress(self, row: int, dev, note: str):
        item = self.table.item(row, 0)
        if dev is not None:
            self.added.append(dev)
            f = self.found[row]
            self.known_hosts.add(f.ip)
            if f.sn:
                self.known_sns.add(f.sn)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            self._set_state(row, "✔ " + note, "#3c3")
        else:
            self._set_state(row, "✘ " + note, "#e44")
        self._pending -= 1
        if self._pending == 0:
            self.add_btn.setEnabled(True)
            self.rescan_btn.setEnabled(True)
            self.info.setText(f"{len(self.added)} equipo(s) agregado(s). Cerrá para verlos en la lista.")

    def _set_state(self, row: int, text: str, color: str):
        from PyQt6.QtGui import QColor
        it = self.table.item(row, 4)
        it.setText(text)
        it.setForeground(QColor(color))

    def done(self, r):
        for t in (self._scan, self._adder):
            if t and t.isRunning():
                t.wait(8000)
        super().done(r)


class ImportDialog(QDialog):
    """Importa dispositivos desde el QR de «Compartir dispositivo» de DMSS o desde un SN."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PyQt6.QtGui import QKeySequence, QShortcut
        from PyQt6.QtWidgets import QPlainTextEdit

        self.setWindowTitle("Importar desde QR o número de serie")
        self.setMinimumSize(560, 520)
        self.setAcceptDrops(True)
        self.devices: list[Device] = []

        intro = QLabel(
            "En DMSS (celular): Dispositivo → ⋮ → <b>Compartir</b> → capturá la pantalla del QR.<br>"
            "Luego abrí la imagen, pegala (Ctrl+V) o arrastrala aquí. También podés escribir "
            "el número de serie que figura en la etiqueta del equipo.")
        intro.setWordWrap(True)

        open_btn = QPushButton("Abrir imagen…")
        open_btn.clicked.connect(self._open_image)
        paste_btn = QPushButton("Pegar (Ctrl+V)")
        paste_btn.clicked.connect(self._paste)
        QShortcut(QKeySequence.StandardKey.Paste, self, activated=self._paste)

        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Contenido del QR o número de serie (ej. 5E0431…)")
        self.text.setFixedHeight(70)
        self.text.textChanged.connect(self._parse)

        self.connection = QComboBox()
        self.connection.addItem("P2P por número de serie (remoto)", CONN_P2P)
        self.connection.addItem("Red local (buscar el SN en la LAN)", CONN_IP)
        self.connection.currentIndexChanged.connect(self._parse)

        # Solo para SN suelto (el QR de DMSS ya trae usuario/clave/canales)
        self.user = QLineEdit("admin")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.channels = QSpinBox()
        self.channels.setRange(1, 128)
        self.channels.setValue(4)
        self.cred_form = QFormLayout()
        self.cred_form.addRow("Conexión:", self.connection)
        self.cred_form.addRow("Usuario:", self.user)
        self.cred_form.addRow("Contraseña:", self.password)
        self.cred_form.addRow("Canales:", self.channels)

        self.list = QListWidget()
        self.msg = QLabel()
        self.msg.setWordWrap(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Importar")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        row = QHBoxLayout()
        row.addWidget(open_btn)
        row.addWidget(paste_btn)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(self.text)
        lay.addLayout(self.cred_form)
        lay.addWidget(QLabel("Dispositivos encontrados:"))
        lay.addWidget(self.list, 1)
        lay.addWidget(self.msg)
        lay.addWidget(buttons)
        self._set_sn_mode(False)

    # ---------- entradas ----------
    def _open_image(self):
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "Imagen con el QR", "", "Imágenes (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self._from_image(path)

    def _paste(self):
        from PyQt6.QtWidgets import QApplication
        md = QApplication.clipboard().mimeData()
        if md.hasImage():
            self._from_image(QApplication.clipboard().image())
        elif md.hasUrls() and md.urls()[0].isLocalFile():
            self._from_image(md.urls()[0].toLocalFile())
        elif md.hasText():
            self.text.setPlainText(md.text().strip())

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls() or ev.mimeData().hasImage():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        md = ev.mimeData()
        if md.hasUrls() and md.urls()[0].isLocalFile():
            self._from_image(md.urls()[0].toLocalFile())
        elif md.hasImage():
            self._from_image(md.imageData())

    def _from_image(self, image):
        from .qrimport import decode_qr_image
        try:
            texts = decode_qr_image(image)
        except Exception as e:  # imagen ilegible, formato no soportado, etc.
            self._error(f"No se pudo leer la imagen: {e}")
            return
        if not texts:
            self._error("No se encontró ningún QR en la imagen. Probá con una captura más nítida.")
            return
        self.text.setPlainText(texts[0])

    # ---------- interpretación ----------
    def _set_sn_mode(self, sn_mode: bool):
        self._sn_mode = sn_mode
        for w in (self.user, self.password, self.channels):
            self.cred_form.setRowVisible(w, sn_mode)

    def _error(self, text: str):
        self.devices = []
        self.list.clear()
        self.msg.setText(f"<span style='color:#e66'>{text}</span>")

    def _parse(self):
        from .qrimport import ImportErrorMsg, _decode_dmss, devices_from_payload
        raw = self.text.toPlainText().strip()
        self.list.clear()
        self.devices = []
        if not raw:
            self.msg.setText("")
            self._set_sn_mode(False)
            return
        try:
            devs = devices_from_payload(raw, self.connection.currentData())
        except ImportErrorMsg as e:
            self._set_sn_mode(False)
            self._error(str(e))
            return
        from_qr = _decode_dmss(raw) is not None or raw.startswith(("[", "{"))
        self._set_sn_mode(not from_qr)
        for d in devs:
            where = f"SN {d.sn}" if d.sn else d.host
            it = QListWidgetItem(f"{d.name}  —  {where} · {d.channel_count} canal(es) · usuario «{d.user}»")
            it.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(it)
        self.devices = devs
        note = ("<span style='color:#e0b000'>Atención: el QR de DMSS lleva la contraseña sin cifrar; "
                "no compartas esa imagen.</span>") if from_qr and any(d.password for d in devs) else ""
        self.msg.setText(note)

    def _accept(self):
        chosen = [d for i, d in enumerate(self.devices)
                  if self.list.item(i).checkState() == Qt.CheckState.Checked]
        if not chosen:
            QMessageBox.warning(self, "Importar", "No hay dispositivos para importar.")
            return
        if self._sn_mode:  # SN suelto: completar con los datos ingresados
            for d in chosen:
                d.user = self.user.text().strip()
                d.password = self.password.text()
                d.channels = self.channels.value()
                d.kind = KIND_NVR if d.channels > 1 else KIND_CAMERA
        self.devices = chosen
        self.accept()
