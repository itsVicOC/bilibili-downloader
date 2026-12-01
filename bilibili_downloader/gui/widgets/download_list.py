"""Download list table widget with cancel and retry support."""

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeySequence,
    QPainter,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from bilibili_downloader.core.models import (
    AUDIO_CODEC_MAP,
    VIDEO_CODEC_MAP,
    OutputMode,
    TaskStatus,
    VideoQuality,
)
from bilibili_downloader.core.progress import transfer_summary
from bilibili_downloader.gui.resources.styles import (
    UI_METRICS,
)
from bilibili_downloader.gui.widgets.components import (
    PopupMenu,
    line_icon,
    palette,
    tabular_font,
)
from bilibili_downloader.gui.widgets.motion import StateTransition
from bilibili_downloader.gui.widgets.row_hover import (
    RowDelegate,
    RowHoverTable,
    row_option,
)
from bilibili_downloader.gui.widgets.selection import SelectionItem, TableSelection

ACTION_BUTTON_MIN_WIDTH = 60
ACTION_BUTTON_GAP = 6
ACTION_CELL_PADDING = 12
STATUS_TONE_ROLE = Qt.UserRole + 1
STATUS_PHASE_ROLE = Qt.UserRole + 2
STATUS_METRICS_ROLE = Qt.UserRole + 3
COVER_URL_ROLE = Qt.UserRole + 4
QUEUE_SEARCH_ROLE = Qt.UserRole + 5

_TABLE_BUTTON_NAMES = {
    "SubtleButton": "TableSubtleButton",
    "PrimaryButton": "TablePrimaryButton",
    "DangerButton": "TableDangerButton",
    "RemoveButton": "TableRemoveButton",
}


def _split_line(text, font, widget, width):
    layout = QTextLayout(text, font, widget)
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(options)
    layout.beginLayout()
    line = layout.createLine()
    length = 0
    if line.isValid():
        line.setLineWidth(max(1, width))
        length = line.textLength()
    layout.endLayout()
    # QTextLine offsets count UTF-16 units, including surrogate pairs.
    encoded = text.encode("utf-16-le")
    return encoded[:length * 2].decode("utf-16-le").rstrip(), encoded[length * 2:].decode("utf-16-le").lstrip()


class _TitleDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        rect = opt.rect.adjusted(8, 2, -8, -2)
        if rect.isEmpty():
            return
        painter.save()
        painter.setClipRect(rect, Qt.IntersectClip)
        cover = index.data(COVER_URL_ROLE)
        thumbnails = self.parent().thumbnails
        if cover and thumbnails is not None and rect.width() >= 104:
            frame = QRect(rect.left(), rect.center().y() - 13, 48, 27)
            pixmap = thumbnails.resolve((cover,))
            painter.fillRect(frame, QColor(palette(opt.widget).control_fill))
            if pixmap:
                image = pixmap.scaled(frame.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                crop = QRect((image.width() - 48) // 2, (image.height() - 27) // 2, 48, 27)
                painter.drawPixmap(frame, image, crop)
            rect.adjust(56, 0, 0, 0)
        painter.setFont(opt.font)
        painter.setPen(QColor(palette(opt.widget).text))
        metrics = painter.fontMetrics()
        title = " ".join(opt.text.splitlines())
        lines = (title,)
        if rect.height() >= 2 * metrics.height() and metrics.horizontalAdvance(title) > rect.width():
            lines = _split_line(title, opt.font, opt.widget, rect.width())
        y = rect.top() + (rect.height() - len(lines) * metrics.height()) // 2 + metrics.ascent()
        for line in lines:
            painter.drawText(rect.left(), y, metrics.elidedText(line, Qt.ElideRight, rect.width()))
            y += metrics.height()
        painter.restore()


class _SpecificationDelegate(QStyledItemDelegate):
    """Paint compact media chips without adding widgets to every row."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        opt = row_option(opt, index)
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        p = palette(opt.widget)
        font = QFont(opt.font)
        font.setPointSizeF(font.pointSizeF() * .94)
        painter.setFont(font)
        lines = text.splitlines()[:2]
        metrics = painter.fontMetrics()
        height = metrics.height() + 4
        top = opt.rect.center().y() - (height * len(lines) + 3 * (len(lines) - 1)) // 2
        painter.setRenderHint(QPainter.Antialiasing)
        for line in lines:
            label = metrics.elidedText(line, Qt.ElideRight, max(0, opt.rect.width() - 12))
            width = metrics.horizontalAdvance(label) + 8
            badge = QRectF(opt.rect.center().x() - width / 2, top, width, height)
            if not opt.state & (QStyle.State_MouseOver | QStyle.State_Selected):
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(p.surface_raised))
                painter.drawRoundedRect(badge, height / 2, height / 2)
            painter.setPen(QColor(p.muted))
            painter.drawText(badge, Qt.AlignCenter, label)
            top += height + 3
        painter.restore()


class _ReadableProgressBar(QProgressBar):
    """Show the task's cumulative progress beside a stable-width percentage."""

    def __init__(self):
        super().__init__()
        self.setTextVisible(False)
        self.setProperty("captioned", True)
        self.setAccessibleName("下载总体进度")
        self._fill = StateTransition(self)

    def set_progress(self, percentage, *, animate=False):
        if percentage == self.value():
            return
        growing = percentage > self.value()
        self.setValue(percentage)
        if growing and animate and not self.visibleRegion().isEmpty():
            self._fill.to(percentage)
        else:
            self._fill.target = percentage
            self._fill.settle()

    def paintEvent(self, event):
        p = palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        text = f"{max(0, self.value())}%"
        painter.setPen(QColor(p.text))
        painter.setFont(tabular_font(self.font()))
        number_width = painter.fontMetrics().horizontalAdvance("100%") + 4
        number = self.rect().adjusted(self.width() - number_width, 0, 0, 0)
        painter.drawText(number, Qt.AlignRight | Qt.AlignVCenter, text)
        fill = {
            "CompletedProgress": p.success,
            "ErrorProgress": p.danger_border,
            "PausedProgress": p.border,
            "CancelledProgress": p.border,
        }.get(self.objectName(), p.accent)
        track = QRectF(0, (self.height() - 8) / 2, max(0, self.width() - number_width - 10), 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.control_border))
        painter.drawRoundedRect(track, 4, 4)
        groove = track.adjusted(1, 1, -1, -1)
        painter.setBrush(QColor(p.control_fill))
        painter.drawRoundedRect(groove, 3, 3)
        width = groove.width() * min(self._fill.value, self.value()) / 100
        if width > 0:
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(QRectF(groove.left(), groove.top(), width, groove.height()), 3, 3)
        painter.end()


class _ProgressCell(QWidget):
    """Center the fixed-height track in the table's full content rectangle."""

    def __init__(self, bar):
        super().__init__()
        self.bar = bar
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(bar, 1, Qt.AlignVCenter)


class _ActionCellDelegate(RowDelegate):
    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class _StatusDelegate(QStyledItemDelegate):
    """Paint semantic task tones from the live light/dark theme."""

    def paint(self, painter, option, index):
        tone = index.data(STATUS_TONE_ROLE)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else QApplication.style()
        content = style.subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget)
        text, opt.text = opt.text, ""
        stage = index.data(STATUS_PHASE_ROLE) if tone == "active" else None
        transfer = index.data(STATUS_METRICS_ROLE) if stage else None
        if stage:
            text = stage
        if transfer:
            if opt.fontMetrics.horizontalAdvance(transfer) > content.width():
                transfer = transfer.replace(" · 剩余 ", " · ")
            text += "\n" + transfer
        style.drawControl(QStyle.CE_ItemViewItem, row_option(opt, index), painter, opt.widget)
        p = palette(opt.widget)
        color = {"active": p.active_text, "success": p.success, "warning": p.warning,
                 "danger": p.danger, "muted": p.muted}.get(tone, p.text)
        painter.save()
        painter.setFont(opt.font)
        metrics = painter.fontMetrics()
        height = metrics.height()
        # CJK fonts can need slightly more than the style's padded height.
        # Use spare vertical padding when two full lines still fit in the row.
        if content.height() < height * 2 <= opt.rect.height():
            content = QRect(
                content.left(), content.center().y() - height + 1,
                content.width(), height * 2,
            ).intersected(opt.rect)
        painter.setClipRect(content, Qt.IntersectClip)
        paragraphs = text.replace(" · ", "\n", 1).splitlines() or [""]
        lines = [" · ".join(paragraphs)]
        if content.height() >= height * 2:
            first, remainder = _split_line(paragraphs[0], opt.font, opt.widget, content.width())
            lines = [first]
            remaining = " · ".join(filter(None, (remainder, *paragraphs[1:])))
            if remaining:
                lines.append(remaining)
        top = content.top() + (content.height() - len(lines) * height) // 2
        alignment = (opt.displayAlignment & Qt.AlignHorizontal_Mask) | Qt.AlignVCenter
        for position, line in enumerate(lines):
            # The measurement line belongs to the transfer, but does not carry its status color.
            line_color = p.muted if transfer and position == 1 else color
            if tone == "warning" and position == 0 and line == "媒体已保存" and len(lines) > 1:
                line_color = p.text
            painter.setPen(QColor(line_color))
            rect = QRect(content.left(), top, max(1, content.width()), height)
            painter.drawText(
                rect, alignment, metrics.elidedText(line, Qt.ElideRight, rect.width())
            )
            top += height
        painter.restore()


def _create_action_btn(text: str, object_name: str, download_id: int, handler):
    btn = QPushButton(text)
    btn.setObjectName(_TABLE_BUTTON_NAMES[object_name])
    btn.ensurePolished()
    btn.setMinimumWidth(max(ACTION_BUTTON_MIN_WIDTH, btn.sizeHint().width()))
    btn.setFixedHeight(UI_METRICS.compact_button_height)
    btn.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
    btn.clicked.connect(lambda checked, d=download_id: handler(d))
    return btn


def _create_pause_btn(download_id: int, handler):
    return _create_action_btn("暂停", "SubtleButton", download_id, handler)


def _create_delete_btn(download_id: int, handler):
    button = _create_action_btn("移除记录", "RemoveButton", download_id, handler)
    button.setToolTip("仅移除任务记录，保留媒体文件和断点")
    return button


def _create_retry_btn(download_id: int, handler, *, text="继续"):
    return _create_action_btn(text, "PrimaryButton", download_id, handler)


def _create_more_btn(download_id: int, handler, supplement=None, save_copy=None):
    button = QPushButton("更多")
    button.setObjectName("TableSubtleButton")
    button.setProperty("menuButton", True)
    button.setAccessibleName("任务更多操作")
    menu = PopupMenu(button)
    if supplement:
        menu.addAction("补全附件…", lambda: supplement(download_id))
    if save_copy:
        menu.addAction("另存一份媒体", lambda: save_copy(download_id))
    action = menu.addAction("移除记录")
    action.setToolTip("仅移除任务记录，保留媒体文件和断点")
    action.triggered.connect(lambda checked=False, task_id=download_id: handler(task_id))
    button.setMenu(menu)
    button.ensurePolished()
    button.setMinimumWidth(max(ACTION_BUTTON_MIN_WIDTH, button.sizeHint().width()))
    button.setFixedHeight(UI_METRICS.compact_button_height)
    button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
    return button


def _create_open_btn(download_id: int, handler):
    return _create_action_btn("打开目录", "SubtleButton", download_id, handler)


def _wrap_btn(widget):
    """Wrap a button widget in a centered container."""
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.addWidget(widget, alignment=Qt.AlignCenter)
    layout.setContentsMargins(6, 0, 6, 0)
    return container


def _wrap_btns(*widgets):
    """Wrap multiple buttons in a centered container."""
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setSpacing(ACTION_BUTTON_GAP)
    for w in widgets:
        layout.addWidget(w)
    layout.setContentsMargins(6, 0, 6, 0)
    return container


class DownloadListWidget(RowHoverTable):
    """Table showing download queue with progress bars and cancel buttons.

    Uses stable download IDs internally so row deletions do not corrupt
    the worker/item mappings.
    """

    # Signal emitted when user clicks retry (download_id)
    retry_requested = Signal(int)
    pause_requested = Signal(int)
    delete_requested = Signal(int)
    open_requested = Signal(int)
    supplement_requested = Signal(int)
    copy_requested = Signal(int)
    content_state_changed = Signal(bool)

    def __init__(self, thumbnails=None):
        super().__init__()
        self.thumbnails = thumbnails
        if thumbnails is not None:
            thumbnails.changed.connect(lambda _url: self.viewport().update())
        self._next_id = 0
        self._workers = {}  # download_id -> worker reference
        self._items = {}  # download_id -> DownloadItem snapshot
        self._id_to_row = {}  # download_id -> current row index
        self._states = {}  # download_id -> TaskStatus
        self._outcomes = {}
        self.transfer_metrics = {}
        self._output_paths = {}  # download_id -> completed media path
        self.removing_ids = set()
        self._placeholder_active = False
        self._setup_ui()
        self.selection = TableSelection(self, _TitleDelegate(self), paint_only=True, distinguish_focus=True)
        self.selection.changed.connect(self.itemSelectionChanged.emit)

    def _setup_ui(self):
        self.setObjectName("DownloadQueue")
        self.setAccessibleName("下载任务列表")
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(["作品", "规格", "进度", "状态", "操作"])
        self.horizontalHeaderItem(3).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.horizontalHeader().resizeSection(1, 110)
        self.horizontalHeader().setMinimumSectionSize(40)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.horizontalHeader().resizeSection(2, 210)
        # The operation column fits two localized action buttons without clipping.
        self.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        self._action_width = ACTION_BUTTON_MIN_WIDTH * 2 + ACTION_BUTTON_GAP + ACTION_CELL_PADDING * 2
        self.horizontalHeader().resizeSection(4, self._action_width)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(UI_METRICS.row_height)
        self.verticalHeader().setMinimumSectionSize(UI_METRICS.row_height)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setIconSize(QSize(20, 20))
        self.setTextElideMode(Qt.ElideRight)
        self.setItemDelegateForColumn(3, _StatusDelegate(self))
        self.setItemDelegateForColumn(1, _SpecificationDelegate(self))
        self.setItemDelegateForColumn(4, _ActionCellDelegate(self))
        self._show_placeholder()

    def add_item(
        self,
        item,
        download_id: int | None = None,
        status: TaskStatus = TaskStatus.QUEUED,
        progress: float = 0.0,
        status_text: str = "",
        output_path: str | None = None,
        warnings: list[str] | None = None,
        error: str | None = None,
    ) -> int:
        """Add a download item to the table. Returns a stable download ID."""
        self._clear_placeholder()
        if download_id is None:
            download_id = self._next_id
        self._next_id = max(self._next_id, download_id + 1)
        row = self.rowCount()
        self.insertRow(row)

        self._items[download_id] = item
        self._id_to_row[download_id] = row
        self._states[download_id] = status
        if output_path:
            self._output_paths[download_id] = output_path

        title = item.display_title
        relative_path = item.relative_output_path
        info = item.video_info
        title_item = SelectionItem(title, self.selection, download_id)
        title_item.setToolTip(title + f"\n{'仅音频' if item.output_mode == OutputMode.AUDIO else '视频'}\n" + str(Path(item.output_dir or "") / relative_path))
        title_item.setData(Qt.UserRole, download_id)
        title_item.setData(COVER_URL_ROLE, info.cover_url)
        title_item.setData(QUEUE_SEARCH_ROLE, " ".join((
            title, info.bvid, info.author, info.owner_name, info.collection_title, relative_path.name,
        )).casefold())
        self.selection.state.order.append(download_id)
        self.selection._keys.add(download_id)
        self.selection.state.visible.add(download_id)
        title_item.setFlags(title_item.flags() | Qt.ItemIsUserCheckable)
        title_item.setCheckState(Qt.Unchecked)
        self.setItem(row, 0, title_item)

        quality_label = (
            AUDIO_CODEC_MAP.get(
                item.selected_audio_quality, f"音频 {item.selected_audio_quality}"
            )
            if item.output_mode == OutputMode.AUDIO
            else f"{item.selected_quality.label} · {VIDEO_CODEC_MAP.get(item.selected_video_codec, item.selected_video_codec)}"
        )
        quality_item = QTableWidgetItem(quality_label)
        if item.output_mode == OutputMode.VIDEO:
            codec = {7: "AVC", 12: "HEVC", 13: "AV1"}.get(item.selected_video_codec, "自动")
            quality_item.setText(f"{item.selected_quality.label}\n{codec}")
        else:
            quality_item.setText("Hi-Res\nFLAC" if item.selected_audio_quality == 30251 else "音频\nM4A")
        quality_item.setToolTip(quality_label)
        quality_item.setData(Qt.UserRole, download_id)
        self.setItem(row, 1, quality_item)

        progress_bar = _ReadableProgressBar()
        progress_bar.setMinimum(0)
        progress_bar.setMaximum(100)
        progress_bar.set_progress(100 if status == TaskStatus.COMPLETED else _unfinished_percentage(progress))
        self.setCellWidget(row, 2, _ProgressCell(progress_bar))
        _set_progress_state(
            progress_bar,
            {
                TaskStatus.COMPLETED: "CompletedProgress",
                TaskStatus.FAILED: "ErrorProgress",
                TaskStatus.PAUSED: "PausedProgress",
                TaskStatus.CANCELLED: "CancelledProgress",
            }.get(status, ""),
        )

        status_item = QTableWidgetItem(status_text or _status_label(status))
        status_item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_item.setData(Qt.UserRole, download_id)
        status_item.setData(STATUS_TONE_ROLE, _status_tone(status, bool(warnings)))
        status_item.setToolTip(status_text or _status_label(status))
        if warnings:
            status_item.setToolTip("\n".join(warnings))
        if status == TaskStatus.FAILED and error:
            summary = error.split("\n", 1)[0]
            status_item.setText(f"失败：{summary}")
            status_item.setToolTip(error)
        self.setItem(row, 3, status_item)

        self._set_actions(download_id, status)
        return download_id

    def add_resolution_error(self, error: str) -> int:
        """Add a persistent batch-resolution error row without a modal dialog."""
        self._clear_placeholder()
        download_id = self._next_id
        self._next_id += 1
        row = self.rowCount()
        self.insertRow(row)
        self._id_to_row[download_id] = row

        title = QTableWidgetItem(error)
        title.setToolTip(error)
        title.setData(Qt.UserRole, download_id)
        self.setItem(row, 0, title)
        self.setItem(row, 1, QTableWidgetItem("解析失败"))
        progress = _ReadableProgressBar()
        progress.set_progress(0)
        _set_progress_state(progress, "ErrorProgress")
        self.setCellWidget(row, 2, _ProgressCell(progress))
        status = QTableWidgetItem("未加入队列")
        status.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status.setData(STATUS_TONE_ROLE, "danger")
        status.setToolTip(error)
        self.setItem(row, 3, status)
        self.setCellWidget(
            row,
            4,
            _wrap_btn(_create_delete_btn(download_id, self._on_delete_clicked)),
        )
        return download_id

    def _row_for(self, download_id: int) -> int | None:
        """Return the current row index for a download ID."""
        return self._id_to_row.get(download_id)

    def _progress_at(self, row: int) -> _ReadableProgressBar | None:
        cell = self.cellWidget(row, 2)
        return cell.bar if isinstance(cell, _ProgressCell) else None

    def _rebuild_row_mapping(self):
        """Rebuild id->row mapping after row insertion/deletion."""
        self._id_to_row = {}
        for row in range(self.rowCount()):
            item = self.item(row, 0)
            if item is not None:
                download_id = item.data(Qt.UserRole)
                if download_id is not None:
                    self._id_to_row[download_id] = row

    def _on_pause_clicked(self, download_id: int):
        """Request a resumable pause for an active or queued worker."""
        worker = self._workers.get(download_id)
        if worker:
            worker.pause()
            self.pause_requested.emit(download_id)
            row = self._row_for(download_id)
            if row is not None:
                status_item = self.item(row, 3)
                if status_item:
                    status_item.setText("暂停中...")
                    status_item.setToolTip("暂停中...")
                    status_item.setData(STATUS_TONE_ROLE, "warning")
        elif self._states.get(download_id) == TaskStatus.QUEUED:
            self.mark_paused(download_id)
            self.pause_requested.emit(download_id)

    def register_worker(self, download_id: int, worker):
        """Register a worker for a download ID (enables cancel)."""
        self._workers[download_id] = worker

    def get_item(self, download_id: int):
        """Get the DownloadItem for a download ID."""
        return self._items.get(download_id)

    def unregister_worker(self, download_id: int):
        """Unregister a worker after download completes."""
        self._workers.pop(download_id, None)

    def update_progress(
        self,
        download_id: int,
        progress: float,
        status_text: str,
        status=TaskStatus.DOWNLOADING,
    ):
        """Update progress bar and status for a download ID."""
        row = self._row_for(download_id)
        if row is None:
            return
        progress_bar = self._progress_at(row)
        if progress_bar and status == TaskStatus.QUEUED:
            _set_progress_state(progress_bar, "PausedProgress")
        if progress_bar:
            progress_bar.set_progress(_unfinished_percentage(progress), animate=status in {TaskStatus.DOWNLOADING, TaskStatus.MERGING})

        self._states[download_id] = status
        status_item = self.item(row, 3)
        if status_item:
            status_item.setData(STATUS_TONE_ROLE, _status_tone(status))
            status_item.setText(status_text)
            status_item.setToolTip(status_text)

    def update_phase(self, download_id, phase):
        row = self._row_for(download_id)
        if row is None:
            return
        item = self.item(row, 3)
        if item:
            label = f"{phase.label} · {phase.done}/{phase.total}" if phase.stage == "attachments" else phase.label
            if phase.stage != "transfer" or label != item.data(STATUS_PHASE_ROLE):
                item.setData(STATUS_METRICS_ROLE, None)
            item.setData(STATUS_PHASE_ROLE, label)

    def update_transfer_metrics(self, download_id, metrics):
        row = self._row_for(download_id)
        if row is not None and (item := self.item(row, 3)):
            self.transfer_metrics[download_id] = metrics
            item.setData(STATUS_METRICS_ROLE, transfer_summary(metrics.speed_bytes_per_second, metrics.eta_seconds))

    def mark_downloading(self, download_id: int):
        self.transfer_metrics.pop(download_id, None)
        self._states[download_id] = TaskStatus.DOWNLOADING
        row = self._row_for(download_id)
        if row is not None:
            _set_progress_state(self._progress_at(row), "")
            item = self.item(row, 3)
            item.setData(STATUS_PHASE_ROLE, None)
            item.setData(STATUS_METRICS_ROLE, None)
            item.setData(STATUS_TONE_ROLE, "active")
        self._set_actions(download_id, TaskStatus.DOWNLOADING)

    def mark_done(self, download_id: int, outcome=None):
        """Mark a download as complete."""
        self.unregister_worker(download_id)
        row = self._row_for(download_id)
        if row is None:
            return
        self._states[download_id] = TaskStatus.COMPLETED
        if outcome is not None:
            self._outcomes[download_id] = outcome
            self._output_paths[download_id] = outcome.video_path
        progress_bar = self._progress_at(row)
        if progress_bar:
            _set_progress_state(progress_bar, "CompletedProgress")
            progress_bar.set_progress(100)
        status_item = self.item(row, 3)
        if status_item:
            warnings = list(getattr(outcome, "warnings", []) or [])
            status_item.setText(getattr(outcome, "result_label", "部分完成" if warnings else "完成"))
            status_item.setData(STATUS_TONE_ROLE, "warning" if warnings or getattr(outcome, "missing_artifacts", None) or getattr(outcome, "spec_warnings", None) else "success")
            status_item.setToolTip("\n".join(warnings))

        if outcome is not None and outcome.actual_quality is not None:
            quality = next(
                (
                    entry.label
                    for entry in VideoQuality
                    if entry.value == outcome.actual_quality
                ),
                str(outcome.actual_quality),
            )
            codec = VIDEO_CODEC_MAP.get(
                outcome.actual_video_codec,
                str(outcome.actual_video_codec or ""),
            )
            spec_item = self.item(row, 1)
            if spec_item:
                short_codec = {7: "AVC", 12: "HEVC", 13: "AV1"}.get(outcome.actual_video_codec, codec)
                spec_item.setText(f"{quality}\n{short_codec}")
                spec_item.setToolTip(f"{quality} · {codec}")
        elif outcome is not None and outcome.actual_audio_quality is not None:
            audio = AUDIO_CODEC_MAP.get(
                outcome.actual_audio_quality,
                f"音频 {outcome.actual_audio_quality}",
            )
            spec_item = self.item(row, 1)
            if spec_item:
                spec_item.setText("Hi-Res\nFLAC" if outcome.actual_audio_quality == 30251 else "音频\nM4A")
                spec_item.setToolTip(audio)

        self._set_actions(download_id, TaskStatus.COMPLETED)

    def mark_failed(self, download_id: int, error: str):
        """Mark a download as failed."""
        self.unregister_worker(download_id)
        row = self._row_for(download_id)
        if row is None:
            return
        self._states[download_id] = TaskStatus.FAILED
        progress_bar = self._progress_at(row)
        if progress_bar:
            _set_progress_state(progress_bar, "ErrorProgress")

        status_item = self.item(row, 3)
        if status_item:
            summary = error.split("\n", 1)[0]
            status_item.setText(f"失败：{summary}")
            status_item.setData(STATUS_TONE_ROLE, "danger")
            status_item.setToolTip(error)

        self._set_actions(download_id, TaskStatus.FAILED)

    def mark_cancelled(self, download_id: int):
        """Mark a user-cancelled task without presenting it as a failure."""
        self.unregister_worker(download_id)
        row = self._row_for(download_id)
        if row is None:
            return
        self._states[download_id] = TaskStatus.CANCELLED
        _set_progress_state(self._progress_at(row), "CancelledProgress")
        status_item = self.item(row, 3)
        if status_item:
            status_item.setText("已取消")
            status_item.setToolTip("已取消")
            status_item.setData(STATUS_TONE_ROLE, "muted")
        self._set_actions(download_id, TaskStatus.CANCELLED)

    def mark_paused(self, download_id: int):
        self.unregister_worker(download_id)
        row = self._row_for(download_id)
        if row is None:
            return
        self._states[download_id] = TaskStatus.PAUSED
        _set_progress_state(self._progress_at(row), "PausedProgress")
        status_item = self.item(row, 3)
        if status_item:
            status_item.setText("已暂停，可继续")
            status_item.setToolTip("已暂停，可继续")
            status_item.setData(STATUS_TONE_ROLE, "muted")
        self._set_actions(download_id, TaskStatus.PAUSED)

    def mark_failed_retry_reset(self, download_id: int):
        """Reset a failed download for retry (clear error state)."""
        row = self._row_for(download_id)
        if row is None:
            return
        progress_bar = self._progress_at(row)
        if progress_bar:
            _set_progress_state(progress_bar, "")

        status_item = self.item(row, 3)
        if status_item:
            status_item.setText("重试中...")
            status_item.setToolTip("重试中...")
            status_item.setData(STATUS_TONE_ROLE, "warning")

        self._states[download_id] = TaskStatus.QUEUED
        self._set_actions(download_id, TaskStatus.QUEUED)

    def cancel_all_workers(self):
        """Cancel all active download workers."""
        for worker in self._workers.values():
            if worker is not None:
                worker.cancel()

    def pause_all_workers(self):
        for download_id, worker in list(self._workers.items()):
            if worker is not None:
                worker.pause()
                self.pause_requested.emit(download_id)

    @property
    def resumable_ids(self) -> list[int]:
        return [
            task_id
            for task_id, state in self._states.items()
            if state in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED)
        ]

    @property
    def completed_ids(self) -> list[int]:
        return [
            task_id
            for task_id, state in self._states.items()
            if state == TaskStatus.COMPLETED
        ]

    @property
    def has_active_workers(self) -> bool:
        return bool(self._workers)

    @property
    def running_workers(self):
        """Yield running worker references."""
        for worker in self._workers.values():
            if worker is not None and worker.is_running:
                yield worker

    def _on_delete_clicked(self, download_id: int):
        """Remove a download from the table."""
        self.delete_requested.emit(download_id)

    def remove_item(self, download_id: int):
        row = self._row_for(download_id)
        self._items.pop(download_id, None)
        self._workers.pop(download_id, None)
        self._states.pop(download_id, None)
        self._output_paths.pop(download_id, None)
        self._outcomes.pop(download_id, None)
        self.transfer_metrics.pop(download_id, None)
        self.removing_ids.discard(download_id)
        self.selection.state.selected.discard(download_id)
        self.selection._keys.discard(download_id)
        self.selection.state.visible.discard(download_id)
        self.selection.state.order = [key for key in self.selection.state.order if key != download_id]
        if row is not None:
            self.removeRow(row)
            self._rebuild_row_mapping()
            if not self._id_to_row:
                self._show_placeholder()

    def _set_actions(self, download_id: int, status: TaskStatus):
        row = self._row_for(download_id)
        if row is None:
            return
        if download_id in self.removing_ids:
            self.setCellWidget(row, 4, _wrap_btn(QPushButton("移除中…")))
            self.cellWidget(row, 4).setEnabled(False)
            return
        if status in (TaskStatus.QUEUED, TaskStatus.DOWNLOADING, TaskStatus.MERGING):
            buttons = (_create_pause_btn(download_id, self._on_pause_clicked),)
            controls = _wrap_btn(*buttons)
        elif status == TaskStatus.COMPLETED:
            buttons = (
                _create_open_btn(download_id, self.open_requested.emit),
                _create_more_btn(download_id, self._on_delete_clicked, self.supplement_requested.emit, self.copy_requested.emit),
            )
            controls = _wrap_btns(*buttons)
        else:
            buttons = (
                _create_retry_btn(download_id, self.retry_requested.emit,
                                  text="继续" if status == TaskStatus.PAUSED else "重试"),
                _create_more_btn(download_id, self._on_delete_clicked),
            )
            controls = _wrap_btns(*buttons)
        required_width = (
            sum(button.minimumWidth() for button in buttons)
            + ACTION_BUTTON_GAP * (len(buttons) - 1)
            + ACTION_CELL_PADDING
        )
        if self.horizontalHeader().sectionSize(4) < required_width:
            self.horizontalHeader().resizeSection(4, required_width)
        self.setCellWidget(row, 4, controls)

    def _show_placeholder(self):
        """Show a quiet empty-state row when the queue is empty."""
        if self._placeholder_active or self.rowCount() > 0:
            return
        self._placeholder_active = True
        self.insertRow(0)
        placeholder = QTableWidgetItem(
            "  暂无任务 · 在视频下载工作台解析作品后加入下载队列"
        )
        placeholder.setIcon(line_icon("star"))
        placeholder.setSizeHint(QSize(0, 54))
        placeholder.setTextAlignment(Qt.AlignCenter)
        placeholder.setForeground(Qt.gray)
        self.setItem(0, 0, placeholder)
        self.setSpan(0, 0, 1, self.columnCount())
        for col in range(1, self.columnCount()):
            item = QTableWidgetItem("")
            item.setFlags(Qt.NoItemFlags)
            self.setItem(0, col, item)
        self.content_state_changed.emit(False)

    def _clear_placeholder(self):
        """Remove the empty-state row before adding real items."""
        if self._placeholder_active:
            self.setSpan(0, 0, 1, 1)
            self.removeRow(0)
            self._placeholder_active = False
            self.content_state_changed.emit(True)

    def _column_widths(self, width):
        narrow = width < 900
        font = self.fontMetrics()
        spec = max(64 if narrow else 82, font.horizontalAdvance("1080P") + 14, font.horizontalAdvance("Hi-Res") + 14)
        return (spec, max(124, min(232, round(width * .17))), 146 if narrow else 186)

    def fits_detail_layout(self, width):
        header = self.horizontalHeader()
        # Reserve space for the scrollbar even when the current filter has few rows.
        title = max(184, self.fontMetrics().horizontalAdvance("作品标题作品标题作品") + 40)
        inset = self.frameWidth() * 2 + self.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, self)
        return width >= sum(self._column_widths(width)) + header.sectionSize(4) + title + inset

    def resizeEvent(self, event):
        """Keep progress useful without starving title text on compact windows."""
        header = self.horizontalHeader()
        current = header.sectionSize(4)
        action_width = max(ACTION_BUTTON_MIN_WIDTH * 2 + ACTION_BUTTON_GAP + ACTION_CELL_PADDING * 2,
                           self.fontMetrics().horizontalAdvance("打开目录更多") + 70)
        if current < action_width or current == self._action_width:
            self._action_width = action_width
            header.resizeSection(4, action_width)
        for index, width in enumerate(self._column_widths(event.size().width()), start=1):
            header.resizeSection(index, width)
        font_height = self.fontMetrics().height()
        self.verticalHeader().setDefaultSectionSize(max(UI_METRICS.row_height, font_height * 2 + 12))
        super().resizeEvent(event)

    def selected_ids(self):
        return self.selection.state.ids()

    def select_visible(self):
        self.selection.select_visible()

    def clear_checked(self):
        self.selection.clear()

    def selectRow(self, row):
        self.setCurrentCell(row, 0)
        if hasattr(self, "selection"):
            self.selection.select_only_row(row)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.SelectAll):
            self.select_visible()
            event.accept()
            return
        if event.key() == Qt.Key_Space and self.currentRow() >= 0:
            item = self.item(self.currentRow(), 0)
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
            event.accept()
            return
        super().keyPressEvent(event)


def _unfinished_percentage(progress):
    return max(0, min(99, int(progress * 100)))


def _set_progress_state(progress_bar: _ReadableProgressBar, object_name: str):
    progress_bar.setObjectName(object_name)
    progress_bar._fill.settle()


def _status_label(status: TaskStatus) -> str:
    return {
        TaskStatus.QUEUED: "等待中",
        TaskStatus.DOWNLOADING: "下载中",
        TaskStatus.PAUSED: "已暂停，可继续",
        TaskStatus.MERGING: "正在合并",
        TaskStatus.COMPLETED: "完成",
        TaskStatus.FAILED: "失败",
        TaskStatus.CANCELLED: "已取消",
    }[status]


def _status_tone(status: TaskStatus, has_warnings: bool = False) -> str:
    if status == TaskStatus.COMPLETED:
        return "warning" if has_warnings else "success"
    if status == TaskStatus.FAILED:
        return "danger"
    if status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
        return "muted"
    if status in (TaskStatus.MERGING, TaskStatus.DOWNLOADING):
        return "active"
    return "muted"
