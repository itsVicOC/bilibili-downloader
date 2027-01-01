from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QPixmap

from bilibili_downloader.gui.resources.styles import theme_palette
from bilibili_downloader.gui.widgets.glass_surface import GlassBackdrop
from bilibili_downloader.gui.widgets.workspace_background import background_pixmap


def test_image_cache_reloads_replaced_file(qapp, tmp_path):
    path = tmp_path / "wall.png"
    image = QPixmap(64, 48)
    image.fill(QColor("red"))
    assert image.save(str(path))
    first = background_pixmap(path)
    assert background_pixmap(path).cacheKey() == first.cacheKey()
    image.fill(QColor("blue"))
    assert image.save(str(path), "PNG", 1)
    assert background_pixmap(path).toImage().pixelColor(0, 0) == QColor("blue")


def test_glass_reuses_previous_material_and_invalidates_on_resize(qapp):
    glass = GlassBackdrop(history_limit=3)
    calls = []

    def render(painter, rect):
        calls.append(1)
        painter.fillRect(rect, QColor("blue"))

    colors = theme_palette(True, "star_trail")
    size = QSize(120, 90)
    glass.prepare("a", size, render, True, colors)
    first = glass.image.cacheKey()
    glass.prepare("b", size, render, True, colors)
    glass.prepare("a", size, render, True, colors)
    assert glass.image.cacheKey() == first
    assert len(calls) == 2
    glass.prepare("a", QSize(130, 90), render, True, colors)
    assert len(calls) == 3
