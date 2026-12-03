"""Descubrimiento automático: combina ONVIF + DHIP (Dahua) y prueba cada equipo encontrado
(credenciales, cantidad de canales, URL RTSP para otras marcas vía ONVIF)."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

from .config import KIND_CAMERA, KIND_CUSTOM, KIND_NVR, Device
from .discovery import discover, discover_dahua

RECORDER_RE = re.compile(r"NVR|DVR|XVR|HCVR|HDCVI|IVSS", re.I)
DAHUA_HINT_RE = re.compile(r"dahua|^DH[I-]|^IPC-|^NVR|^XVR|^HCVR|imou|amcrest|lorex|kbvision|tiandy", re.I)


@dataclass
class Found:
    ip: str
    sn: str = ""
    model: str = ""
    name: str = ""
    onvif_xaddr: str = ""
    http_port: int = 80
    sources: set = field(default_factory=set)

    @property
    def is_dahua(self) -> bool:
        return "dahua" in self.sources or bool(DAHUA_HINT_RE.search(self.model or self.name or ""))

    @property
    def is_recorder(self) -> bool:
        return bool(RECORDER_RE.search(self.model or ""))

    def label(self) -> str:
        return self.name or self.model or self.ip


def discover_all(timeout: float = 3.0) -> list[Found]:
    """Lanza ONVIF y DHIP en paralelo y fusiona los resultados por IP."""
    with ThreadPoolExecutor(2) as ex:
        f_onvif = ex.submit(_safe, discover, timeout)
        f_dh = ex.submit(_safe, discover_dahua, timeout)
        onvif, dahua = f_onvif.result(), f_dh.result()
    found: dict[str, Found] = {}
    for d in dahua:
        f = found.setdefault(d["ip"], Found(ip=d["ip"]))
        f.sn = d["sn"]
        f.model = d.get("type") or f.model
        f.name = d.get("name") or f.name
        if d.get("http_port"):
            f.http_port = int(d["http_port"])
        f.sources.add("dahua")
    for d in onvif:
        f = found.setdefault(d["ip"], Found(ip=d["ip"]))
        f.onvif_xaddr = d.get("xaddr", "")
        f.model = f.model or d.get("hardware", "")
        f.name = f.name or d.get("name", "")
        f.sources.add("onvif")
    return sorted(found.values(), key=lambda f: tuple(int(x) for x in f.ip.split(".")) if f.ip.count(".") == 3 else (999,))


def _safe(fn, *a):
    try:
        return fn(*a)
    except OSError:
        return []


# ---------------------------------------------------------------------------
# Prueba de un equipo y armado del Device
# ---------------------------------------------------------------------------
class AuthError(Exception):
    pass


def _http_get(url: str, user: str, password: str, timeout: float = 4.0) -> str:
    mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    mgr.add_password(None, url, user, password)
    opener = urllib.request.build_opener(
        urllib.request.HTTPDigestAuthHandler(mgr), urllib.request.HTTPBasicAuthHandler(mgr))
    try:
        with opener.open(url, timeout=timeout) as r:
            return r.read(65536).decode(errors="ignore")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise AuthError("Usuario o contraseña incorrectos") from e
        raise


def _dahua_channels(f: Found, user: str, password: str) -> int | None:
    """Cantidad de canales vía la API CGI de Dahua (None si no se pudo saber)."""
    base = f"http://{f.ip}:{f.http_port}/cgi-bin/magicBox.cgi?action="
    for query in ("getProductDefinition&name=MaxRemoteInputChannels",
                  "getProductDefinition&name=VideoInputChannels"):
        try:
            text = _http_get(base + query, user, password)
        except AuthError:
            raise
        except (urllib.error.URLError, OSError, ValueError):
            continue
        m = re.search(r"=\s*(\d+)", text)
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    return None


def _wsse_header(user: str, password: str) -> str:
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return (
        '<s:Header><Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/wss/2004/01/'
        'oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken>'
        f"<Username>{user}</Username>"
        '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-'
        f'profile-1.0#PasswordDigest">{digest}</Password>'
        '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-'
        f'security-1.0#Base64Binary">{base64.b64encode(nonce).decode()}</Nonce>'
        '<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-'
        f'1.0.xsd">{created}</Created></UsernameToken></Security></s:Header>')


def _soap(url: str, body: str, user: str, password: str) -> str:
    env = ('<?xml version="1.0" encoding="UTF-8"?><s:Envelope '
           'xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
           'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
           'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
           'xmlns:tt="http://www.onvif.org/ver10/schema">'
           f"{_wsse_header(user, password)}<s:Body>{body}</s:Body></s:Envelope>")
    req = urllib.request.Request(url, data=env.encode(),
                                 headers={"Content-Type": "application/soap+xml; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.read().decode(errors="ignore")
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="ignore")
        if e.code in (400, 401) and re.search(r"NotAuthorized|FailedAuthentication|Sender", text):
            raise AuthError("Usuario o contraseña incorrectos (ONVIF)") from e
        raise


def _onvif_stream_uri(f: Found, user: str, password: str) -> str:
    caps = _soap(f.onvif_xaddr, '<tds:GetCapabilities><tds:Category>Media</tds:Category></tds:GetCapabilities>',
                 user, password)
    m = re.search(r"<[^>]*Media>.*?<[^>]*XAddr>([^<]+)<", caps, re.S)
    media = m.group(1).strip() if m else f.onvif_xaddr
    profiles = _soap(media, "<trt:GetProfiles/>", user, password)
    m = re.search(r'Profiles[^>]*token="([^"]+)"', profiles)
    if not m:
        raise ValueError("el equipo no informó perfiles de video")
    uri = _soap(media,
                "<trt:GetStreamUri><trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream>"
                "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport></trt:StreamSetup>"
                f"<trt:ProfileToken>{m.group(1)}</trt:ProfileToken></trt:GetStreamUri>",
                user, password)
    m = re.search(r"<[^>]*Uri>([^<]+)<", uri)
    if not m:
        raise ValueError("el equipo no devolvió la URL RTSP")
    u = urlparse(m.group(1).strip().replace("&amp;", "&"))
    cred = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""
    return u._replace(netloc=f"{cred}{u.hostname}:{u.port or 554}").geturl()


def build_device(f: Found, user: str, password: str) -> tuple[Device | None, str]:
    """Prueba el equipo y devuelve (Device, nota). Device=None si no se pudo agregar."""
    name = f.label()
    try:
        if f.is_dahua or not f.onvif_xaddr:
            channels = _dahua_channels(f, user, password)
            if channels is None:
                channels = 4 if f.is_recorder else 1
                note = "agregado (no se pudo leer la cantidad de canales; editalo si hace falta)"
            else:
                note = f"agregado · {channels} canal(es)"
            kind = KIND_NVR if (f.is_recorder or channels > 1) else KIND_CAMERA
            return Device(name=name, kind=kind, host=f.ip, user=user, password=password,
                          channels=channels, sn=f.sn), note
        url = _onvif_stream_uri(f, user, password)
        return Device(name=name, kind=KIND_CUSTOM, url=url, host=f.ip, user=user,
                      password=password, sn=f.sn), "agregado vía ONVIF"
    except AuthError as e:
        return None, str(e)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, f"sin respuesta: {getattr(e, 'reason', e)}"
