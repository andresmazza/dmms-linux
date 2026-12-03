"""Importación de dispositivos desde el QR de «Compartir dispositivo» de DMSS o desde un SN.

El QR de DMSS contiene base64(gzip(JSON)), con una lista de dispositivos:
  [{"ip": "<SN o IP>", "port": "37777", "deviceName": "...", "userName": "...",
    "passWord": "...", "channelCount": 8, ...}]
Ojo: la contraseña viaja en texto plano (solo comprimida).
"""
from __future__ import annotations

import base64
import binascii
import gzip
import ipaddress
import json
import re

from .config import CONN_IP, CONN_P2P, KIND_CAMERA, KIND_NVR, Device

SN_RE = re.compile(r"^[A-Z0-9]{10,24}$")


class ImportErrorMsg(Exception):
    pass


def looks_like_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return "." in value  # nombre DNS / DDNS


def _decode_dmss(text: str) -> list[dict] | None:
    raw = text.strip()
    try:
        data = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    try:
        data = gzip.decompress(data)
    except (OSError, EOFError):
        pass  # algunas versiones podrían no comprimir
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(obj, dict):
        obj = [obj]
    return obj if isinstance(obj, list) else None


def devices_from_payload(text: str, default_connection: str = CONN_P2P) -> list[Device]:
    """Interpreta el contenido de un QR (DMSS, JSON, o un SN suelto)."""
    text = (text or "").strip()
    if not text:
        raise ImportErrorMsg("No hay datos para importar.")

    entries = _decode_dmss(text)
    if entries is None and text.startswith(("[", "{")):
        try:
            obj = json.loads(text)
            entries = obj if isinstance(obj, list) else [obj]
        except json.JSONDecodeError:
            entries = None

    if entries is None:
        # SN suelto (etiqueta del equipo, o QR que solo contiene el SN)
        sn = re.sub(r"^(SN[:\s]*)", "", text, flags=re.I).strip().upper()
        if SN_RE.match(sn):
            return [Device(name=f"Equipo {sn[-4:]}", kind=KIND_NVR, sn=sn,
                           connection=default_connection, channels=4)]
        raise ImportErrorMsg("No se reconoce el formato (ni QR de DMSS ni número de serie).")

    devices = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        ident = str(e.get("ip") or e.get("sn") or e.get("SN") or "").strip()
        if not ident:
            continue
        channels = int(e.get("channelCount") or 1)
        dev = Device(
            name=str(e.get("deviceName") or ident),
            kind=KIND_NVR if channels > 1 else KIND_CAMERA,
            user=str(e.get("userName") or "admin"),
            password=str(e.get("passWord") or ""),
            channels=max(1, channels),
        )
        if looks_like_address(ident):
            dev.host, dev.connection = ident, CONN_IP
        else:
            dev.sn, dev.connection = ident.upper(), default_connection
        devices.append(dev)
    if not devices:
        raise ImportErrorMsg("El QR no contiene dispositivos.")
    return devices


def decode_qr_image(image) -> list[str]:
    """Decodifica los QR de una imagen (ruta, PIL.Image o QImage). Devuelve los textos."""
    import zxingcpp
    from PIL import Image

    if isinstance(image, str):
        img = Image.open(image)
    elif hasattr(image, "convertToFormat"):  # QImage
        from PyQt6.QtGui import QImage
        q = image.convertToFormat(QImage.Format.Format_RGBA8888)
        ptr = q.constBits()
        ptr.setsize(q.sizeInBytes())
        img = Image.frombuffer("RGBA", (q.width(), q.height()), bytes(ptr), "raw", "RGBA",
                               q.bytesPerLine(), 1)
    else:
        img = image
    img = img.convert("L")
    # Las capturas de pantalla pequeñas a veces necesitan ampliarse.
    for scale in (1, 2, 3):
        im = img if scale == 1 else img.resize((img.width * scale, img.height * scale), Image.NEAREST)
        found = [b.text for b in zxingcpp.read_barcodes(im) if b.text]
        if found:
            return found
    return []
