"""Genera las capturas de docs/ para el README con datos de demostración.

No se conecta a ningún equipo: usa una configuración temporal con dispositivos ficticios y
cuadros de video sintéticos, así las imágenes no muestran cámaras ni direcciones reales.

    .venv/bin/python tools/screenshot.py            # deja docs/preview-*.png
"""
from __future__ import annotations

import json
import os
import random
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs"

# Configuración aislada: nunca leer ni pisar ~/.config/dmss-linux.
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="dmss-shot-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

DEMO = {
    "layout": 4,
    "auto_scan": False,
    "devices": [
        {"id": "nvr1", "name": "Casa", "kind": "nvr", "host": "192.168.1.108",
         "password": "demo", "channels": 8},
        {"id": "cam1", "name": "Local", "kind": "camera", "host": "192.168.1.120",
         "password": "demo"},
    ],
    "tiles": [],
}
cfg_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "dmss-linux"
cfg_dir.mkdir(parents=True)
(cfg_dir / "config.json").write_text(json.dumps(DEMO))

from PyQt6.QtCore import QDate, QPointF, QRectF, Qt  # noqa: E402
from PyQt6.QtGui import (QBrush, QColor, QFont, QImage, QLinearGradient, QPainter,  # noqa: E402
                         QPolygonF)
from PyQt6.QtWidgets import QApplication  # noqa: E402

from dmss_linux import playback as pb  # noqa: E402
from dmss_linux.app import MainWindow, apply_dark_theme  # noqa: E402
from dmss_linux.recordings import Segment  # noqa: E402

pb.PlaybackView.search = lambda self: None  # sin red


def fake_frame(seed: int, label: str, when: datetime, w=704, h=480) -> QImage:
    """Escena sintética tipo cámara de seguridad con OSD de fecha y nombre."""
    rnd = random.Random(seed)
    img = QImage(w, h, QImage.Format.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    night = seed % 4 == 3
    sky = QLinearGradient(0, 0, 0, h * 0.55)
    if night:
        sky.setColorAt(0, QColor(20, 24, 32)); sky.setColorAt(1, QColor(55, 60, 70))
    else:
        sky.setColorAt(0, QColor(120, 160, 205)); sky.setColorAt(1, QColor(200, 215, 225))
    p.fillRect(0, 0, w, h, sky)
    # edificios / pared del fondo
    x = 0
    while x < w:
        bw, bh = rnd.randint(70, 160), rnd.randint(int(h * .25), int(h * .5))
        shade = rnd.randint(70, 140) if not night else rnd.randint(35, 60)
        p.fillRect(QRectF(x, h * .55 - bh, bw, bh), QColor(shade, shade - 5, shade - 12))
        for wy in range(int(h * .55 - bh) + 12, int(h * .55) - 20, 28):
            for wx in range(x + 10, x + bw - 16, 24):
                lit = night and rnd.random() < .35
                p.fillRect(QRectF(wx, wy, 12, 16), QColor(230, 200, 120) if lit else QColor(60, 70, 85))
        x += bw + rnd.randint(0, 12)
    # piso en perspectiva
    ground = QLinearGradient(0, h * .55, 0, h)
    g = 70 if not night else 32
    ground.setColorAt(0, QColor(g + 30, g + 30, g + 28)); ground.setColorAt(1, QColor(g, g, g - 4))
    p.fillRect(QRectF(0, h * .55, w, h * .45), ground)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(200, 190, 90) if not night else QColor(120, 115, 60))
    for i in range(6):
        y0 = h * .58 + i * i * 9
        p.drawPolygon(QPolygonF([QPointF(w * .5 - 3 - i, y0), QPointF(w * .5 + 3 + i, y0),
                                 QPointF(w * .5 + 5 + i * 2, y0 + 14 + i * 4),
                                 QPointF(w * .5 - 5 - i * 2, y0 + 14 + i * 4)]))
    # un auto
    cx, cy = rnd.randint(60, w - 260), h * .72
    p.setBrush(QColor(*rnd.choice([(170, 30, 30), (30, 60, 140), (210, 210, 215), (40, 40, 45)])))
    p.drawRoundedRect(QRectF(cx, cy, 200, 55), 12, 12)
    p.drawRoundedRect(QRectF(cx + 35, cy - 35, 120, 45), 14, 14)
    p.setBrush(QColor(140, 170, 190, 200))
    p.drawRoundedRect(QRectF(cx + 45, cy - 28, 48, 30), 5, 5)
    p.drawRoundedRect(QRectF(cx + 98, cy - 28, 48, 30), 5, 5)
    p.setBrush(QColor(20, 20, 20))
    p.drawEllipse(QRectF(cx + 25, cy + 38, 38, 38))
    p.drawEllipse(QRectF(cx + 137, cy + 38, 38, 38))
    if night:  # leve ruido de cámara nocturna
        for _ in range(2500):
            v = rnd.randint(0, 60)
            img.setPixelColor(rnd.randrange(w), rnd.randrange(h), QColor(v, v, v))
    # OSD
    p.setFont(QFont("DejaVu Sans Mono", 15, QFont.Weight.Bold))
    p.setPen(QColor(255, 255, 255))
    p.drawText(14, 28, when.strftime("%d-%m-%Y %H:%M:%S"))
    p.drawText(QRectF(0, h - 34, w - 14, 26), Qt.AlignmentFlag.AlignRight, label)
    p.end()
    return img


def show_frame(tile, title: str, img: QImage, status="En vivo · 704×480", color="#3c3"):
    tile.device_id, tile.title_text = "demo", title
    tile.header.setText(title)
    tile.placeholder.hide()
    tile.surface.show()
    tile.surface.set_image(img)
    tile._set_status(status, color)


def fake_segments(day: date, channels: list[int]) -> dict[int, list[Segment]]:
    out = {}
    base = datetime.combine(day, datetime.min.time())
    for ch in channels:
        rnd = random.Random(ch * 7)
        segs, t = [], base
        if ch == 1:  # continua todo el día
            while t < base + timedelta(days=1):
                segs.append(Segment(ch, t, t + timedelta(hours=1), "continuous"))
                t += timedelta(hours=1)
        while True:
            t += timedelta(minutes=rnd.randint(8, 70))
            if t >= base + timedelta(hours=23, minutes=50):
                break
            kind = "alarm" if rnd.random() < .08 else "motion"
            segs.append(Segment(ch, t, t + timedelta(minutes=rnd.randint(1, 6)), kind))
        out[ch] = segs
    return out


def settle(app, ms=300):
    """Deja que Qt procese layouts y deleteLater pendientes antes de capturar."""
    from PyQt6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def main():
    OUT.mkdir(exist_ok=True)
    app = QApplication(sys.argv)
    apply_dark_theme(app)
    w = MainWindow()
    w.resize(1280, 800)
    w.show()
    now = datetime.now().replace(microsecond=0)

    # ---- En vivo: mosaico de 4 ----
    names = ["Entrada", "Cochera", "Patio", "Calle"]
    for i, tile in enumerate(w.tiles[:4]):
        show_frame(tile, f"Casa · Canal {i + 1}", fake_frame(i, names[i], now))
    w.select_tile(w.tiles[0])
    w.status.setText("4 cámara(s) activas · stream SD")
    w.statusBar().showMessage("4 cámaras en vivo · Calidad Auto (secundaria en mosaico)")
    settle(app)
    w.grab().save(str(OUT / "preview-live.png"))

    # ---- Reproducción ----
    w.tabs.setCurrentIndex(1)
    settle(app)
    v = w.playback
    for ch in (2, 3, 4):
        v.ch_buttons[ch - 1].setChecked(True)
    day = date.today() - timedelta(days=1)
    v.date.blockSignals(True)
    v.date.setDate(QDate(day.year, day.month, day.day))
    v.date.blockSignals(False)
    v.timeline.set_day(day)
    v.segments = fake_segments(day, v.channels)
    v.timeline.set_segments(v.segments)
    at = datetime.combine(day, datetime.min.time()) + timedelta(hours=14, minutes=37, seconds=12)
    v.timeline.set_cursor(at)
    for i, ch in enumerate(v.channels):
        show_frame(v.tiles[i], f"Casa · Canal {ch}", fake_frame(ch - 1, names[ch - 1], at),
                   "Reproduciendo", "#3c3")
    v.clock.setText(at.strftime("%H:%M:%S"))
    v.play_btn.setText("⏸ Pausa")
    n = sum(len(s) for s in v.segments.values())
    v.info.setText(f"{n} grabaciones encontradas el {day:%d/%m/%Y}")
    w.statusBar().clearMessage()
    settle(app)
    w.grab().save(str(OUT / "preview-playback.png"))
    print("\n".join(str(p) for p in sorted(OUT.glob("preview-*.png"))), flush=True)
    os._exit(0)  # sin cerrar ordenadamente: no hay streams reales


if __name__ == "__main__":
    main()
