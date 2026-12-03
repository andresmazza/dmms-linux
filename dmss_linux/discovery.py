"""Descubrimiento de cámaras/NVR en la LAN vía ONVIF WS-Discovery (multicast UDP 3702)."""
from __future__ import annotations

import re
import socket
import time
import uuid
from urllib.parse import urlparse

PROBE = """<?xml version="1.0" encoding="UTF-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"
 xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"
 xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
 xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
<e:Header>
<w:MessageID>uuid:{uid}</w:MessageID>
<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>
<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>
</e:Header>
<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body>
</e:Envelope>"""


def discover(timeout: float = 3.0) -> list[dict]:
    """Devuelve [{ip, name, hardware, xaddr}] de los equipos ONVIF que respondan."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.settimeout(0.5)
    msg = PROBE.format(uid=uuid.uuid4()).encode()
    for _ in range(2):
        sock.sendto(msg, ("239.255.255.250", 3702))

    found: dict[str, dict] = {}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            data, addr = sock.recvfrom(65535)
        except socket.timeout:
            continue
        except OSError:
            break
        text = data.decode(errors="ignore")
        xaddrs = re.search(r"<[^>]*XAddrs>([^<]+)<", text)
        scopes = re.search(r"<[^>]*Scopes>([^<]+)<", text)
        xaddr = xaddrs.group(1).split()[0] if xaddrs else ""
        ip = urlparse(xaddr).hostname or addr[0]
        name = hardware = ""
        if scopes:
            for s in scopes.group(1).split():
                if "/name/" in s:
                    name = _unquote(s.rsplit("/", 1)[-1])
                elif "/hardware/" in s:
                    hardware = _unquote(s.rsplit("/", 1)[-1])
        found[ip] = {"ip": ip, "name": name, "hardware": hardware, "xaddr": xaddr}
    sock.close()
    return sorted(found.values(), key=lambda d: socket.inet_aton(d["ip"]) if _is_ipv4(d["ip"]) else b"")


def _unquote(s: str) -> str:
    from urllib.parse import unquote
    return unquote(s)


def _is_ipv4(s: str) -> bool:
    try:
        socket.inet_aton(s)
        return True
    except OSError:
        return False


def tcp_check(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"Puerto {port} abierto en {host}"
    except OSError as e:
        return False, f"No se pudo conectar a {host}:{port} — {e}"


# ---------------------------------------------------------------------------
# Descubrimiento propietario de Dahua (DHIP, UDP 37810): devuelve el número de serie,
# lo que permite encontrar en la LAN un equipo importado por SN/QR.
# Formato obtenido de implementaciones públicas; no verificado contra todos los modelos.
# ---------------------------------------------------------------------------
import json as _json
import struct as _struct

DHIP_PORT = 37810


def _dhip_packet(body: dict) -> bytes:
    data = _json.dumps(body).encode()
    return _struct.pack("<I4sIIIIII", 0x20, b"DHIP", 0, 0, len(data), 0, len(data), 0) + data


def discover_dahua(timeout: float = 3.0) -> list[dict]:
    """[{sn, ip, port, http_port, type, name}] de los equipos Dahua que respondan."""
    pkt = _dhip_packet({"method": "DHDiscover.search", "params": {"mac": "", "uni": 1}})
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.5)
    sock.bind(("", 0))
    for dst in (("239.255.255.251", DHIP_PORT), ("255.255.255.255", DHIP_PORT)):
        try:
            sock.sendto(pkt, dst)
        except OSError:
            pass
    found: dict[str, dict] = {}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            data, addr = sock.recvfrom(65535)
        except socket.timeout:
            continue
        except OSError:
            break
        start = data.find(b"{")
        if start < 0:
            continue
        try:
            info = _json.loads(data[start:].rstrip(b"\x00").decode(errors="ignore"))
            info = info.get("params", {}).get("deviceInfo", {})
        except (ValueError, AttributeError):
            continue
        sn = str(info.get("SerialNo", "")).upper()
        ip = (info.get("IPv4Address") or {}).get("IPAddress") or addr[0]
        if sn:
            found[sn] = {"sn": sn, "ip": ip, "port": info.get("Port"),
                         "http_port": info.get("HttpPort"),
                         "type": info.get("DeviceType", ""), "name": info.get("MachineName", "")}
    sock.close()
    return list(found.values())
