"""Local history for the video download workspace."""

import json
import logging
import re

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from bilibili_downloader.core.update_protocol import atomic_json
from bilibili_downloader.gui.widgets.components import ElidedLabel

logger = logging.getLogger(__name__)
_CANONICAL_SOURCE = re.compile(
    r"https://www\.bilibili\.com/(?:video/(?:BV[0-9A-Za-z]{10}|av[0-9]+)|bangumi/play/ep[0-9]+)"
)


class RecentSources(QWidget):
    parse_requested = Signal(str)
    discover_requested = Signal()

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self._path = path
        self._entries = {}
        try:
            entries = json.loads(path.read_text(encoding="utf-8")).get("entries", [])
            for entry in entries[:10]:
                url, title = entry["url"], entry["title"]
                if isinstance(title, str) and _CANONICAL_SOURCE.fullmatch(url):
                    self._entries.setdefault(url, title[:240])
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            pass

        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        label = QLabel("粘贴链接即可开始解析")
        label.setObjectName("SectionTitle")
        heading.addWidget(label, 1)
        discover = QPushButton("发现榜单")
        discover.setObjectName("OutputSecondaryButton")
        discover.clicked.connect(self.discover_requested.emit)
        heading.addWidget(discover)
        layout.addLayout(heading)
        self._history = QWidget()
        history = QVBoxLayout(self._history)
        history.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        actions.addWidget(QLabel("最近解析"), 1)
        clear = QPushButton("清空历史")
        clear.setObjectName("TextButton")
        clear.clicked.connect(self._clear)
        actions.addWidget(clear)
        history.addLayout(actions)
        self._rows = QVBoxLayout()
        history.addLayout(self._rows)
        layout.addWidget(self._history)
        self._render()

    def remember(self, info):
        url = info.canonical_url
        if info.aid and not _CANONICAL_SOURCE.fullmatch(url):
            url = f"https://www.bilibili.com/video/av{info.aid}"
        if not _CANONICAL_SOURCE.fullmatch(url):
            return
        self._entries.pop(url, None)
        self._entries = dict(list({url: info.title[:240] or url, **self._entries}.items())[:10])
        self._save()

    def _clear(self):
        self._entries.clear()
        self._save()

    def _save(self):
        try:
            atomic_json(self._path, {"entries": [
                {"url": url, "title": title} for url, title in self._entries.items()
            ]})
        except OSError:
            logger.warning("Could not save recent video sources")
        self._render()

    def _render(self):
        while self._rows.count():
            row = self._rows.takeAt(0).widget()
            row.hide()
            row.deleteLater()
        self._history.setVisible(bool(self._entries))
        for url, title in self._entries.items():
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            name = ElidedLabel()
            name.set_full_text(title)
            layout.addWidget(name, 1)
            button = QPushButton("重新解析")
            button.setAccessibleName(f"重新解析 {title}")
            button.setObjectName("OutputSecondaryButton")
            button.clicked.connect(lambda checked=False, source=url: self.parse_requested.emit(source))
            layout.addWidget(button)
            self._rows.addWidget(row)
