"""Persistencia de dispositivos y preferencias en ~/.config/dmss-linux/config.json."""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import quote

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "dmss-linux"
CONFIG_FILE = CONFIG_DIR / "config.json"

KIND_NVR = "nvr"        # NVR / DVR / XVR con varios canales
KIND_CAMERA = "camera"  # Cámara IP Dahua individual
KIND_CUSTOM = "custom"  # URL RTSP arbitraria (otras marcas, túnel P2P, etc.)

KIND_LABELS = {
    KIND_NVR: "NVR / DVR (Dahua)",
    KIND_CAMERA: "Cámara IP (Dahua)",
    KIND_CUSTOM: "URL RTSP personalizada",
}

CONN_IP = "ip"    # conexión directa a host:puerto (o SN resuelto en la LAN)
CONN_P2P = "p2p"  # túnel P2P por número de serie (dh-p2p)

SUBTYPE_MAIN = 0
SUBTYPE_SUB = 1


@dataclass
class Device:
    name: str
    kind: str = KIND_NVR
    host: str = ""
    port: int = 554
    user: str = "admin"
    password: str = ""
    channels: int = 4
    url: str = ""  # solo para KIND_CUSTOM
    sn: str = ""   # número de serie Dahua (para P2P o búsqueda en la LAN)
    connection: str = CONN_IP
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])

    @property
    def channel_count(self) -> int:
        return max(1, self.channels) if self.kind == KIND_NVR else 1

    def rtsp_url(self, channel: int = 1, subtype: int = SUBTYPE_SUB,
                 endpoint: tuple[str, int] | None = None) -> str:
        """endpoint: (host, puerto) efectivo si difiere del configurado (túnel P2P / IP resuelta)."""
        if self.kind == KIND_CUSTOM:
            return self.url
        host, port = endpoint or (self.host, self.port)
        cred = ""
        if self.user:
            cred = f"{quote(self.user, safe='')}:{quote(self.password, safe='')}@"
        return (f"rtsp://{cred}{host}:{port}"
                f"/cam/realmonitor?channel={channel}&subtype={subtype}")

    def needs_resolution(self) -> bool:
        """True si la dirección se obtiene en tiempo de ejecución (P2P o SN sin IP)."""
        if self.kind == KIND_CUSTOM:
            return False
        return self.connection == CONN_P2P or (not self.host and bool(self.sn))

    def address_label(self) -> str:
        if self.kind == KIND_CUSTOM:
            return "URL"
        if self.connection == CONN_P2P:
            return f"P2P {self.sn}"
        return self.host or f"SN {self.sn}"

    def channel_label(self, channel: int) -> str:
        if self.kind == KIND_NVR:
            return f"{self.name} · Canal {channel}"
        return self.name


@dataclass
class Config:
    devices: list[Device] = field(default_factory=list)
    layout: int = 4                         # 1, 4, 9 o 16
    tiles: list[list] = field(default_factory=list)  # [[device_id, channel] | None, ...]
    quality: str = "auto"                   # auto | main | sub
    network_caching: int = 300               # ms
    snapshot_dir: str = ""                  # vacío = <Imágenes>/DMSS
    p2p_binary: str = ""                     # ruta a dh-p2p; vacío = buscar en ./bin y PATH
    p2p_cloud: str = "easy4ip"               # easy4ip | amcrest
    auto_scan: bool = True                   # buscar equipos nuevos en segundo plano

    def device(self, dev_id: str) -> Device | None:
        return next((d for d in self.devices if d.id == dev_id), None)

    @classmethod
    def load(cls) -> "Config":
        if not CONFIG_FILE.exists():
            return cls()
        try:
            data = json.loads(CONFIG_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            return cls()
        fields = Device.__dataclass_fields__
        devices = [Device(**{k: v for k, v in d.items() if k in fields})
                   for d in data.pop("devices", [])]
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(devices=devices, **known)

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        # El archivo contiene contraseñas: solo legible por el usuario.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(self), f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_FILE)
