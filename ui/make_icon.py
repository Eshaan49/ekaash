"""Generates ui/assets/ekaash.ico and ekaash.png from the orb design (the listening state),
so the icon always matches the orb. Re-run after changing the orb's look:

    .\\.venv\\Scripts\\python.exe -m ui.make_icon
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PyQt5.QtCore import QBuffer, QByteArray, QIODevice
from PyQt5.QtGui import QImage, QPainter
from PyQt5.QtWidgets import QApplication

from ui import branding
from ui.orb import paint_orb

SIZE = 256
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
ORB_EXTENT = 118.0   # radius that holds the outer dotted ring (56 + stroke) with a little margin
STILL_T = 0.9        # moment of the animation to freeze (core near full breath)


def render_png_bytes(size: int = SIZE) -> bytes:
    app = QApplication.instance() or QApplication([])  # noqa: F841
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    scale = size / ORB_EXTENT
    p.scale(scale, scale)
    paint_orb(p, "listening", STILL_T, ORB_EXTENT / 2, ORB_EXTENT / 2)
    p.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(data)


def main() -> None:
    import io
    branding.ASSETS.mkdir(parents=True, exist_ok=True)
    png = render_png_bytes()
    branding.PNG_PATH.write_bytes(png)
    Image.open(io.BytesIO(png)).save(branding.ICON_PATH, format="ICO", sizes=ICO_SIZES)
    print(branding.ICON_PATH)
    print(branding.PNG_PATH)


if __name__ == "__main__":
    main()
