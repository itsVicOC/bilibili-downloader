"""Fixed status feedback with a single optional contextual action."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QPushButton, QStatusBar

from bilibili_downloader.gui.widgets.glass_surface import paint_widget_glass


class FeedbackBar(QStatusBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("glassSurface", True)
        self.setProperty("clearGlass", True)
        self.setProperty("glassEdge", Qt.TopEdge)
        self.setFixedHeight(36)
        self._callback = None
        self._message_widgets = []
        self.action = QPushButton()
        self.action.setObjectName("TableSubtleButton")
        self.action.setFixedHeight(32)
        self.action.hide()
        self.action.clicked.connect(self._activate)
        self.addPermanentWidget(self.action)
        self.messageChanged.connect(self._message_changed)
        self.messageChanged.connect(self._sync_message_widgets)

    def addWidget(self, widget, stretch=0):
        self._message_widgets.append(widget)
        super().addWidget(widget, stretch)

    def _sync_message_widgets(self, *_args):
        # QStatusBar can briefly show its ordinary widgets again after a style or
        # visibility change while a temporary message is still displayed.
        visible = not self.currentMessage()
        for widget in self._message_widgets:
            widget.setVisible(visible)

    def _message_changed(self, message):
        if not message:
            self.action.hide()
            self._callback = None

    def showMessage(self, message, timeout=8000):
        self.action.hide()
        self._callback = None
        super().showMessage(message, timeout)
        self._sync_message_widgets()

    def show_feedback(self, message, action="", callback=None):
        self.showMessage(message)
        self._callback = callback
        self.action.setText(action)
        self.action.setVisible(bool(action and callback))

    def _activate(self):
        callback = self._callback
        if callback:
            callback()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and hasattr(self, "action"):
            self.setFixedHeight(max(36, self.fontMetrics().height() + 16))
            self.action.setFixedHeight(max(32, self.action.fontMetrics().height() + 12))
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._sync_message_widgets()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_message_widgets()

    def paintEvent(self, event):
        paint_widget_glass(self)
        super().paintEvent(event)
