"""Búsqueda de grabaciones en NVR/XVR Dahua (API CGI mediaFileFind) y URLs de reproducción.

Verificado con un DH-XVR1A08: en la condición el canal es 1-based y en los resultados 0-based.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from .autodiscover import AuthError
from .config import Device

TS_FMT = "%Y-%m-%d %H:%M:%S"


@dataclass
class Segment:
    channel: int         # 1-based
    start: datetime
    end: datetime
    kind: str            # motion | alarm | continuous | event
    path: str = ""
    size: int = 0


def _kind(flags: list[str], events: list[str]) -> str:
    ev = " ".join(events).lower()
    if "motion" in ev:
        return "motion"
    if "alarm" in ev or any("alarm" in f.lower() for f in flags):
        return "alarm"
    if "Timing" in flags:
        return "continuous"
    return "event"


class DigestSession:
    """Cliente HTTP con conexión persistente y Digest reutilizado (urllib re-autentica en
    cada pedido, lo que duplica la latencia con equipos lentos)."""

    def __init__(self, host: str, port: int, user: str, password: str, timeout: float = 15):
        self.host, self.port, self.user, self.password, self.timeout = host, port, user, password, timeout
        self.conn: http.client.HTTPConnection | None = None
        self.chal: dict | None = None
        self.nc = 0

    def _auth(self, uri: str) -> str:
        c = self.chal
        md5 = lambda x: hashlib.md5(x.encode()).hexdigest()
        ha1 = md5(f"{self.user}:{c['realm']}:{self.password}")
        ha2 = md5(f"GET:{uri}")
        base = f'Digest username="{self.user}", realm="{c["realm"]}", nonce="{c["nonce"]}", uri="{uri}"'
        if "qop" in c:
            self.nc += 1
            nc, cnonce = f"{self.nc:08x}", os.urandom(8).hex()
            resp = md5(f"{ha1}:{c['nonce']}:{nc}:{cnonce}:auth:{ha2}")
            out = f'{base}, response="{resp}", qop=auth, nc={nc}, cnonce="{cnonce}"'
        else:
            out = f'{base}, response="{md5(f"{ha1}:{c["nonce"]}:{ha2}")}"'
        return out + (f', opaque="{c["opaque"]}"' if "opaque" in c else "")

    def get(self, uri: str) -> str:
        fresh_challenge = False
        for _attempt in range(3):
            if self.conn is None:
                self.conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            headers = {"Authorization": self._auth(uri)} if self.chal else {}
            try:
                self.conn.request("GET", uri, headers=headers)
                r = self.conn.getresponse()
                body = r.read().decode(errors="ignore")
            except (http.client.HTTPException, ConnectionError):
                self.close()  # el equipo cerró la conexión: reintentar con una nueva
                continue
            if (r.getheader("Connection") or "").lower() == "close":
                self.close()
            if r.status == 401:
                if fresh_challenge:  # ya respondimos a un desafío nuevo y lo rechazó
                    raise AuthError("Usuario o contraseña incorrectos")
                self.chal = dict(re.findall(r'(\w+)="?([^",]+)"?', r.getheader("WWW-Authenticate") or ""))
                self.nc = 0
                fresh_challenge = True
                continue
            if r.status >= 400:
                raise OSError(f"HTTP {r.status}")
            return body
        raise OSError("sin respuesta del equipo")

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None


def find_recordings(dev: Device, host: str, channel: int, start: datetime, end: datetime,
                    http_port: int = 80, on_progress=None) -> list[Segment]:
    """Lista los segmentos grabados de un canal entre start y end.
    on_progress(segmentos_hasta_ahora) se llama después de cada página (~1 s c/u en un XVR)."""
    session = DigestSession(host, http_port, dev.user, dev.password)
    base = "/cgi-bin/mediaFileFind.cgi?action="
    get = lambda q: session.get(base + q)

    m = re.search(r"result=(\d+)", get("factory.create"))
    if not m:
        raise ValueError("el equipo no permite buscar grabaciones")
    obj = m.group(1)
    segments: list[Segment] = []
    try:
        cond = (f"&condition.Channel={channel}"
                f"&condition.StartTime={quote(start.strftime(TS_FMT))}"
                f"&condition.EndTime={quote(end.strftime(TS_FMT))}"
                "&condition.Types[0]=dav")
        if "OK" not in get(f"findFile&object={obj}{cond}"):
            return []  # sin grabaciones en el rango
        while True:
            text = get(f"findNextFile&object={obj}&count=100")
            found = int((re.search(r"found=(\d+)", text) or [0, 0])[1])
            if not found:
                break
            items: dict[int, dict] = {}
            for line in text.splitlines():
                mm = re.match(r"items\[(\d+)\]\.([\w\[\]\.]+)=(.*)", line.strip())
                if mm:
                    items.setdefault(int(mm.group(1)), {})[mm.group(2)] = mm.group(3)
            for it in items.values():
                try:
                    segments.append(Segment(
                        channel=channel,
                        start=datetime.strptime(it["StartTime"], TS_FMT),
                        end=datetime.strptime(it["EndTime"], TS_FMT),
                        kind=_kind([v for k, v in it.items() if k.startswith("Flags")],
                                   [v for k, v in it.items() if k.startswith("Events")]),
                        path=it.get("FilePath", ""),
                        size=int(it.get("Length", 0) or 0)))
                except (KeyError, ValueError):
                    continue
            if on_progress:
                on_progress(sorted(segments, key=lambda s: s.start))
            if found < 100:
                break
    finally:
        for action in ("close", "destroy"):
            try:
                get(f"{action}&object={obj}")
            except Exception:  # limpieza: no importa si falla
                pass
        session.close()
    segments.sort(key=lambda s: s.start)
    return segments


def playback_url(dev: Device, channel: int, start: datetime, end: datetime,
                 endpoint: tuple[str, int] | None = None) -> str:
    """rtsp://…/cam/playback?channel=N&starttime=YYYY_MM_DD_HH_MM_SS&endtime=…"""
    live = dev.rtsp_url(channel, 0, endpoint)
    prefix = live.split("/cam/realmonitor")[0]
    f = "%Y_%m_%d_%H_%M_%S"
    return (f"{prefix}/cam/playback?channel={channel}"
            f"&starttime={start.strftime(f)}&endtime={end.strftime(f)}")


__all__ = ["Segment", "find_recordings", "playback_url", "AuthError"]
