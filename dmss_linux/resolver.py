"""Resuelve la dirección efectiva de un dispositivo:

- IP fija → directa.
- SN sin IP (modo «red local») → búsqueda DHIP en la LAN por número de serie.
- P2P → levanta un túnel `dh-p2p` por canal que expone RTSP en 127.0.0.1:<puerto libre>.
  dh-p2p atiende un solo cliente por túnel, por eso se usa un túnel por canal.
"""
from __future__ import annotations

import shutil
import socket
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, QThread, QTimer, pyqtSignal

from .config import CONN_P2P, Config, Device
from .discovery import discover_dahua

ROOT = Path(__file__).resolve().parent.parent
P2P_START_TIMEOUT_MS = 45_000


def find_p2p_binary(cfg: Config) -> str | None:
    for cand in (cfg.p2p_binary, str(ROOT / "bin" / "dh-p2p"), shutil.which("dh-p2p")):
        if cand and Path(cand).is_file():
            return cand
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


class _LanSearch(QThread):
    done = pyqtSignal(list)

    def run(self):
        try:
            self.done.emit(discover_dahua(3.0))
        except OSError:
            self.done.emit([])


class _Tunnel:
    def __init__(self, key, port: int, proc: QProcess):
        self.key, self.port, self.proc = key, port, proc
        self.ready = False
        self.elapsed = 0
        self.log: list[str] = []


class Resolver(QObject):
    changed = pyqtSignal(str)          # device_id: hay novedades (listo o falló)

    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.sn_ip: dict[str, str] = {}
        self.errors: dict[tuple, str] = {}
        self.tunnels: dict[tuple, _Tunnel] = {}
        self._search: _LanSearch | None = None
        self._searched_sns: set[str] = set()
        self._poll = QTimer(self)
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._check_tunnels)

    # ---------- API ----------
    def endpoint(self, dev: Device, channel: int) -> tuple[str, int] | None:
        """(host, puerto) si ya está disponible; si no, lo prepara y devuelve None."""
        if not dev.needs_resolution():
            return (dev.host, dev.port)
        if dev.connection == CONN_P2P:
            return self._p2p(dev, channel)
        return self._lan(dev)

    def status(self, dev: Device, channel: int) -> str:
        key = self._key(dev, channel)
        if key in self.errors:
            return self.errors[key]
        if dev.connection == CONN_P2P:
            return "Abriendo túnel P2P…"
        return f"Buscando {dev.sn} en la red local…"

    def error(self, dev: Device, channel: int) -> str | None:
        return self.errors.get(self._key(dev, channel))

    def retry(self, dev: Device, channel: int):
        key = self._key(dev, channel)
        self.errors.pop(key, None)
        if dev.connection != CONN_P2P:
            self._searched_sns.discard(dev.sn)
        else:
            self._kill(key)

    def release_unused(self, in_use: set[tuple]):
        for key in list(self.tunnels):
            if key not in in_use:
                self._kill(key)

    def shutdown(self):
        for key in list(self.tunnels):
            self._kill(key)
        if self._search and self._search.isRunning():
            self._search.wait(4000)

    # ---------- LAN por SN ----------
    def _lan(self, dev: Device):
        key = self._key(dev, 0)
        if dev.sn in self.sn_ip:
            return (self.sn_ip[dev.sn], dev.port)
        if dev.sn in self._searched_sns:
            self.errors.setdefault(key, f"{dev.sn} no respondió en la LAN (probá P2P)")
            return None
        if not (self._search and self._search.isRunning()):
            self._search = _LanSearch(self)
            self._search.done.connect(self._lan_done)
            self._search.start()
        return None

    def _lan_done(self, results: list):
        for r in results:
            self.sn_ip[r["sn"]] = r["ip"]
        for dev in self.cfg.devices:
            if dev.sn and dev.needs_resolution() and dev.connection != CONN_P2P:
                self._searched_sns.add(dev.sn)
                self.changed.emit(dev.id)

    # ---------- P2P ----------
    def _key(self, dev: Device, channel: int):
        return (dev.id, channel if dev.connection == CONN_P2P else 0)

    def _p2p(self, dev: Device, channel: int):
        key = self._key(dev, channel)
        if key in self.errors:
            return None
        t = self.tunnels.get(key)
        if t:
            return ("127.0.0.1", t.port) if t.ready else None
        binary = find_p2p_binary(self.cfg)
        if not binary:
            self.errors[key] = "Falta dh-p2p (ver README: tools/build-dh-p2p.sh)"
            return None
        if not dev.sn:
            self.errors[key] = "El dispositivo no tiene número de serie"
            return None
        port = _free_port()
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        tunnel = _Tunnel(key, port, proc)
        proc.readyRead.connect(lambda t=tunnel: self._read_log(t))
        proc.finished.connect(lambda *_, t=tunnel: self._finished(t))
        self.tunnels[key] = tunnel
        proc.start(binary, ["-p", f"127.0.0.1:{port}:{dev.port}", dev.sn])
        self._poll.start()
        return None

    def _read_log(self, t: _Tunnel):
        text = bytes(t.proc.readAll()).decode(errors="ignore")
        t.log = (t.log + [ln for ln in text.splitlines() if ln.strip()])[-20:]

    def _finished(self, t: _Tunnel):
        if self.tunnels.get(t.key) is t:
            del self.tunnels[t.key]
            last = t.log[-1] if t.log else f"código {t.proc.exitCode()}"
            self.errors[t.key] = f"P2P terminó: {last[:120]}"
            self.changed.emit(t.key[0])

    def _check_tunnels(self):
        pending = [t for t in self.tunnels.values() if not t.ready]
        if not pending:
            self._poll.stop()
            return
        for t in pending:
            t.elapsed += self._poll.interval()
            if _port_open(t.port):
                t.ready = True
                self.changed.emit(t.key[0])
            elif t.elapsed > P2P_START_TIMEOUT_MS:
                self._kill(t.key)
                self.errors[t.key] = "Tiempo de espera agotado abriendo P2P"
                self.changed.emit(t.key[0])

    def _kill(self, key):
        t = self.tunnels.pop(key, None)
        if t:
            t.proc.finished.disconnect()
            t.proc.kill()
            t.proc.waitForFinished(2000)
