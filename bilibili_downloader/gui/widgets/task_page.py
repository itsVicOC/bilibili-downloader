"""Task center: durable downloads, current recordings and finalized segments."""

import sqlite3
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bilibili_downloader.core.live_models import LIVE_CODEC_LABELS
from bilibili_downloader.core.media_policy import ARTIFACT_LABELS
from bilibili_downloader.core.models import TaskStatus
from bilibili_downloader.core.progress import transfer_summary
from bilibili_downloader.gui.resources.styles import UI_METRICS
from bilibili_downloader.gui.widgets.combo_box import ComboBox
from bilibili_downloader.gui.widgets.components import (
    ActionBar,
    ActionButton,
    CommandBar,
    ElidedLabel,
    EmptyState,
    FlowLayout,
    MessageBox,
    Notice,
    PageHeader,
    PopupMenu,
    ResponsiveActions,
    SectionCard,
    StatusBadge,
    TaskDetailPanel,
    WorkspaceTabs,
    repolish,
    tabular_font,
)
from bilibili_downloader.gui.widgets.download_list import (
    STATUS_TONE_ROLE,
    _StatusDelegate,
)
from bilibili_downloader.gui.widgets.live_page import _duration, _size, live_tone
from bilibili_downloader.gui.widgets.row_hover import RowHoverTable, RowHoverTree
from bilibili_downloader.gui.widgets.selection import SelectionBar

CURRENT_STATES = {
    "preparing",
    "queued",
    "recording",
    "reconnecting",
    "finalizing",
    "error",
}


def _local_time(value):
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return value


class _DownloadPanels(QWidget):
    """Move the existing task details between a side pane and a summary row."""

    def __init__(self, table, stack, detail):
        super().__init__()
        self.table = table
        self.detail = detail
        self._docked = False
        self._row = QBoxLayout(QBoxLayout.TopToBottom, self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(12)
        self._row.addWidget(stack, 1)
        self._row.addWidget(detail)
        self.table.horizontalHeader().sectionResized.connect(self._column_resized)

    def _column_resized(self, column, _old, _new):
        if column == 4:
            self._reflow()

    def set_details_visible(self, visible):
        if visible == self.detail.isHidden():
            self.detail.setVisible(visible)
            self._reflow()

    def _reflow(self):
        metrics = UI_METRICS
        available = self.width() - metrics.queue_detail_width - metrics.queue_detail_gap
        docked = (not self.detail.isHidden() and self.width() >= metrics.queue_detail_breakpoint
                  and self.table.fits_detail_layout(available))
        if docked == self._docked:
            return
        self._docked = docked
        scroll = self.table.verticalScrollBar()
        position = scroll.value()
        self._row.setDirection(QBoxLayout.LeftToRight if docked else QBoxLayout.TopToBottom)
        self._row.setSpacing(metrics.queue_detail_gap if docked else 12)
        self.detail.set_docked(docked)
        self._row.activate()
        scroll.setValue(position)

    def resizeEvent(self, event):
        self._reflow()
        super().resizeEvent(event)


class _DownloadDetailPanel(TaskDetailPanel):
    def __init__(self):
        super().__init__()
        self.cover = QLabel()
        self.cover.setAccessibleName("所选作品封面")
        self.cover.setAlignment(Qt.AlignCenter)
        self._heading_layout.insertWidget(0, self.cover)
        self._metric_grid = QGridLayout()
        self._metric_tiles = []
        self.values = []
        for index, caption in enumerate(("目标规格", "实时速率", "传输体积", "预计剩余")):
            tile = QWidget()
            tile.setObjectName("TaskMetric")
            tile.setAttribute(Qt.WA_StyledBackground, True)
            tile.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
            layout = QVBoxLayout(tile)
            layout.setContentsMargins(6, 3, 6, 3)
            layout.setSpacing(2)
            heading = QLabel(caption)
            heading.setObjectName("MetaLabel")
            layout.addWidget(heading)
            value = ElidedLabel()
            if index:
                value.setFont(tabular_font(value.font()))
            layout.addWidget(value)
            self.values.append(value)
            self._metric_tiles.append(tile)
            self._metric_grid.addWidget(tile, 0, index)
        self.body.insertLayout(2, self._metric_grid)
        self.attachments = QWidget()
        badges = FlowLayout(self.attachments)
        badges.setContentsMargins(0, 0, 0, 0)
        badges.setSpacing(4)
        self._attachment_badges = {}
        for kind in ARTIFACT_LABELS:
            badge = StatusBadge()
            self._attachment_badges[kind] = badge
            badges.addWidget(badge)
        self.body.insertWidget(3, self.attachments)
        self._docked = False
        self._cover_pixmap = None
        self._cover_key = None
        self.cover.hide()

    def set_docked(self, docked):
        super().set_docked(docked)
        self._docked = docked
        if docked:
            self._heading_layout.removeWidget(self.cover)
            self.body.insertWidget(0, self.cover)
        else:
            self.body.removeWidget(self.cover)
            self._heading_layout.insertWidget(0, self.cover)
        columns = 2 if docked else 4
        for index, tile in enumerate(self._metric_tiles):
            self._metric_grid.removeWidget(tile)
            self._metric_grid.addWidget(tile, index // columns, index % columns)
        self._render_cover()

    def _render_cover(self):
        self.cover.setVisible(self._cover_pixmap is not None)
        if self._cover_pixmap is not None:
            key = self._cover_pixmap.cacheKey(), self._docked
            if key != self._cover_key:
                width, height = (240, 135) if self._docked else (96, 54)
                self.cover.setPixmap(self._cover_pixmap.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self._cover_key = key

    def set_transfer(self, item, specs, metrics, outcome, thumbnails, active):
        cover = thumbnails.resolve((item.video_info.cover_url,)) if item and thumbnails and self.parentWidget().isVisible() else None
        self._cover_pixmap = cover
        self._render_cover()
        downloaded = metrics.downloaded_bytes if metrics else 0
        total = metrics.total_bytes if metrics else 0
        if total:
            unit, factor = ("GB", 1024**3) if total >= 1024**3 else ("MB", 1024**2)
            precision = 0 if total / factor >= 100 else 1
            volume = f"{downloaded / factor:.{precision}f} / {total / factor:.{precision}f} {unit}"
        elif downloaded:
            volume = f"{_size(downloaded)} / —"
        else:
            volume = "待确认"
        speed = transfer_summary(metrics.speed_bytes_per_second, None) if metrics and active else ""
        eta = _duration(metrics.eta_seconds) if active and metrics and metrics.eta_seconds is not None else ""
        for value, text in zip(self.values, (specs or "待确认", speed or "—", volume, eta or "待确认")):
            value.set_full_text(text)
        requested = [kind for kind in ARTIFACT_LABELS if item and (
            getattr(item, f"download_{kind}") or kind == "subtitle" and item.download_all_subtitles
        )]
        for kind, badge in self._attachment_badges.items():
            badge.setVisible(kind in requested)
            if kind not in requested:
                continue
            if not outcome:
                state = "待处理"
            elif kind in outcome.missing_artifacts:
                state = "待补全"
            else:
                saved = outcome.subtitle_paths if kind == "subtitle" else getattr(outcome, f"{kind}_path")
                state = "已保存" if saved else "待确认"
            badge.setText(f"{ARTIFACT_LABELS[kind]} {state}")
        self.attachments.setVisible(bool(requested))


class TaskPage(QWidget):
    room_requested = Signal(int)
    download_requested = Signal()
    pause_all_requested = Signal()
    resume_all_requested = Signal()
    clear_completed_requested = Signal()
    clear_cache_requested = Signal()
    undo_remove_requested = Signal()
    remove_selected_requested = Signal()
    remove_all_requested = Signal()
    pause_entire_requested = Signal()
    resume_entire_requested = Signal()
    recovery_requested = Signal(int, str)

    def __init__(self, downloads, controller, parent=None):
        super().__init__(parent)
        self.downloads = downloads
        self.controller = controller
        self._live_rows = []
        self.removing_busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        self.header = PageHeader("任务中心", "管理下载、当前录制与文件")
        layout.addWidget(self.header)
        self.tabs = WorkspaceTabs()
        layout.addWidget(self.tabs, 1)
        self._download_tab()
        self._current_tab()
        self._history_tab()
        self.undo_notice = Notice(action="撤销", callback=self.undo_remove_requested.emit)
        layout.addWidget(self.undo_notice)
        self.notice = Notice()
        layout.addWidget(self.notice)
        downloads.content_state_changed.connect(self.refresh_downloads)
        downloads.itemChanged.connect(self.refresh_downloads)
        downloads.itemSelectionChanged.connect(self._download_selection)
        downloads.itemSelectionChanged.connect(self._selection_actions)
        controller.snapshot_changed.connect(self.update_recordings)
        controller.history_changed.connect(self.update_history)
        controller.message_changed.connect(self.notice.set_message)
        controller.export_changed.connect(self._export_changed)
        controller.history_undo_changed.connect(self.undo_history_action.setEnabled)
        controller.history_focus_requested.connect(self._focus_history)
        self.refresh_downloads()
        self.update_recordings(controller.rows)
        self.update_history(controller.sessions)
        self.notice.set_message(controller.message, controller.message_tone)

    def _download_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self._download_tools = CommandBar()
        toolbar = self._download_tools.filters
        actions = self._download_tools.actions
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索标题、BV 号、作者或文件名")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(150)
        self.search.textChanged.connect(self.refresh_downloads)
        toolbar.addWidget(self.search)
        self.filter = ComboBox()
        for text, key in (
            ("全部任务", "all"),
            ("进行中", "active"),
            ("已暂停", "paused"),
            ("已完成", "completed"),
            ("需要处理", "attention"),
        ):
            self.filter.addItem(text, key)
        self.filter.setFixedWidth(132)
        self.filter.currentIndexChanged.connect(self.refresh_downloads)
        toolbar.addWidget(self.filter)
        self._download_count = QLabel("0 项")
        self._download_count.setObjectName("MetaLabel")
        toolbar.addWidget(self._download_count)
        self._download_count.hide()
        toolbar.addStretch()
        self._bulk_buttons = []
        for text, signal in (
            ("暂停", self.pause_all_requested),
            ("继续", self.resume_all_requested),
        ):
            button = ActionButton(text)
            button.setObjectName("TableSubtleButton")
            button.clicked.connect(signal.emit)
            self._bulk_buttons.append(button)
            actions.addWidget(button)
        more = QPushButton("任务管理")
        more.setObjectName("TableSubtleButton")
        more.setProperty("menuButton", True)
        menu = PopupMenu(more)
        self._select_all_action = menu.addAction("全选当前列表", self.downloads.select_visible)
        self._deselect_action = menu.addAction("取消选择", self.downloads.clear_checked)
        self._remove_selected_action = menu.addAction("移除所选", self.remove_selected_requested.emit)
        self._clear_completed_action = menu.addAction("移除完成", self.clear_completed_requested.emit)
        self._bulk_buttons.append(self._clear_completed_action)
        self._visible_bulk_actions = [
            menu.addAction("暂停当前列表", self.pause_all_requested.emit),
            menu.addAction("继续当前列表", self.resume_all_requested.emit),
        ]
        menu.addSeparator()
        self._pause_entire_action = menu.addAction("暂停全部任务", self.pause_entire_requested.emit)
        self._resume_entire_action = menu.addAction("继续全部任务", self.resume_entire_requested.emit)
        self._remove_all_action = menu.addAction("移除全部任务…", self.remove_all_requested.emit)
        menu.addSeparator()
        menu.addAction("清理下载缓存", self.clear_cache_requested.emit)
        self.undo_action = menu.addAction("撤销移除", self.undo_remove_requested.emit)
        self.undo_action.setEnabled(False)
        more.setMenu(menu)
        self.header.actions.addWidget(more)
        remove = ActionButton("移除所选")
        remove.setObjectName("TableSubtleButton")
        remove.clicked.connect(self.remove_selected_requested.emit)
        actions.addWidget(remove)
        self._context_buttons = [*self._bulk_buttons[:2], remove]
        layout.addWidget(self._download_tools)
        self.selection_bar = SelectionBar(contextual=True)
        self.selection_bar.select_visible.connect(self.downloads.select_visible)
        self.selection_bar.clear_requested.connect(self.downloads.clear_checked)
        self.selection_bar.review_requested.connect(self.downloads.selection.toggle_review)
        self.downloads.selection.changed.connect(self._download_checked_changed)
        self.downloads.selection.focus_changed.connect(self._download_selection)
        self._download_tools.set_context(self.selection_bar)
        self._download_stack = QStackedWidget()
        self._download_stack.addWidget(self.downloads)
        self._download_stack.addWidget(
            EmptyState(
                "暂无下载任务", action="去下载", callback=self.download_requested.emit, scene="downloads_empty",
            )
        )
        self._download_stack.addWidget(
            EmptyState(
                "没有匹配的任务", action="清除筛选", callback=self.clear_download_filters, scene="downloads_filtered",
            )
        )
        self.download_detail = _DownloadDetailPanel()
        if self.downloads.thumbnails is not None:
            self.downloads.thumbnails.changed.connect(lambda _url: self._download_selection())
        self.download_detail.hide()
        self._download_panels = _DownloadPanels(self.downloads, self._download_stack, self.download_detail)
        layout.addWidget(self._download_panels, 1)
        self.recovery_action = QPushButton()
        self.recovery_action.setObjectName("TextButton")
        self.recovery_action.clicked.connect(self._request_recovery)
        self.recovery_action.hide()
        layout.addWidget(self.recovery_action, alignment=Qt.AlignLeft)
        self.tabs.addTab(tab, "下载队列")

    def clear_download_filters(self):
        self.downloads.selection.state.reviewing = False
        self.search.clear()
        self.filter.setCurrentIndex(0)
        self.refresh_downloads()

    def _download_checked_changed(self):
        selection = self.downloads.selection.state
        if selection.reviewing or selection.reviewing != getattr(self, "_download_reviewing", False):
            self.refresh_downloads()
        else:
            self.selection_bar.update_state(selection)
            self._download_selection()
            self._selection_actions()

    def refresh_downloads(self, *_args):
        key = self.filter.currentData()
        query = self.search.text().strip().casefold()
        count = 0
        visible_ids = []
        selection = self.downloads.selection.state
        self._download_reviewing = selection.reviewing
        self.search.setEnabled(not selection.reviewing)
        self.filter.setEnabled(not selection.reviewing)
        for task_id, state in self.downloads._states.items():
            row = self.downloads._row_for(task_id)
            if row is None:
                continue
            status_item = self.downloads.item(row, 3)
            warning = status_item and status_item.data(STATUS_TONE_ROLE) == "warning"
            visible = (
                key == "all"
                or (
                    key == "active"
                    and state
                    in {TaskStatus.QUEUED, TaskStatus.DOWNLOADING, TaskStatus.MERGING}
                )
                or (key == "paused" and state == TaskStatus.PAUSED)
                or (key == "completed" and state == TaskStatus.COMPLETED)
                or (key == "attention" and (state == TaskStatus.FAILED or warning))
            )
            item = self.downloads.get_item(task_id)
            if query and item:
                info = item.video_info
                haystack = " ".join((item.display_title, info.bvid, info.author, info.owner_name,
                                     info.collection_title, item.filename,
                                     self.downloads._output_paths.get(task_id, ""))).casefold()
                visible = visible and query in haystack
            if selection.reviewing:
                visible = task_id in selection.selected
            self.downloads.setRowHidden(row, not visible)
            if visible:
                visible_ids.append(task_id)
            count += bool(visible)
        total = len(self.downloads._states)
        self._download_stack.setCurrentIndex(1 if not total else 0 if count else 2)
        self.downloads.selection.set_visible(visible_ids)
        self.selection_bar.update_state(selection)
        self._download_selection()
        self._selection_actions()

    def _selection_actions(self):
        selected = self.downloads.selected_ids()
        self._download_tools._filters.setVisible(not selected)
        self._download_tools._actions.setVisible(bool(selected))
        for button in self._context_buttons:
            button.setVisible(bool(selected))
        self._context_buttons[-1].setEnabled(bool(selected) and not self.removing_busy)
        visible = len(self.downloads.selection.state.visible)
        total = len(self.downloads._states)
        self._download_count.setText(f"已选 {len(selected)} 项" if selected else f"显示 {visible} / {total} 项")
        self._select_all_action.setEnabled(visible > 0)
        self._deselect_action.setEnabled(bool(selected))
        self._remove_selected_action.setText(f"移除所选（{len(selected)}）")
        self._remove_selected_action.setEnabled(bool(selected) and not self.removing_busy)
        self._remove_all_action.setText(f"移除全部任务（{total}）…")
        self._remove_all_action.setToolTip("包含当前列表隐藏的任务")
        self._remove_all_action.setEnabled(total > 0 and not self.removing_busy)
        target = "所选" if selected else "列表"
        for button, action, title in zip(self._bulk_buttons, ("pause", "resume", "clear"), ("暂停", "继续", "移除")):
            count = len(self.bulk_ids(action))
            button.setEnabled(count > 0 and not self.removing_busy)
            button.setText(f"{title}{target}（{count}）" if action != "clear" else f"移除{target}已完成（{count}）")
            button.setToolTip(f"仅处理{'所选任务' if selected else '当前列表'}中的 {count} 项" + ("，保留文件" if action == "clear" else ""))
        for menu_action, operation, title in zip(self._visible_bulk_actions, ("pause", "resume"), ("暂停", "继续")):
            count = len(self.bulk_ids(operation))
            menu_action.setText(f"{title}当前列表（{count}）")
            menu_action.setVisible(not selected)
            menu_action.setEnabled(count > 0 and not self.removing_busy)
        for button, action, title in ((self._pause_entire_action, "pause", "暂停"), (self._resume_entire_action, "resume", "继续")):
            count = len(self.bulk_ids(action, scope="all"))
            button.setText(f"{title}全部任务（{count}）")
            button.setToolTip("包含当前列表隐藏的任务")
            button.setEnabled(count > 0 and not self.removing_busy)
        self.undo_action.setEnabled(self.undo_action.isEnabled() and not self.removing_busy)

    def bulk_ids(self, action, *, scope="auto"):
        states = {
            "pause": {TaskStatus.QUEUED, TaskStatus.DOWNLOADING, TaskStatus.MERGING},
            "resume": {TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED},
            "clear": {TaskStatus.COMPLETED},
        }[action]
        selected = set(self.downloads.selected_ids())
        return [task_id for task_id, state in self.downloads._states.items()
                if state in states and task_id not in self.downloads.removing_ids
                and (scope == "all" or (task_id in selected if selected else
                     task_id in self.downloads.selection.state.visible))]

    def _download_selection(self):
        self.recovery_action.hide()
        focused = self.downloads.selection.state.focused
        selected = [focused] if focused in self.downloads._states else self.downloads.selected_ids()
        if len(selected) != 1:
            self._download_panels.set_details_visible(False)
            return
        row = self.downloads._row_for(selected[0])
        item = self.downloads.item(row, 0)
        if (
            item is None
            or item.data(Qt.UserRole) is None
            or self.downloads.isRowHidden(row)
        ):
            self._download_panels.set_details_visible(False)
            return
        task_id = item.data(Qt.UserRole)
        status = self.downloads.item(row, 3)
        specification = self.downloads.item(row, 1)
        progress = self.downloads._progress_at(row)
        state = status.text() if status else ""
        failed = self.downloads._states.get(task_id) == TaskStatus.FAILED
        detail = status.toolTip() if status and status.toolTip() != state else ""
        if not failed and progress and progress.property("stageCaption"):
            detail = state
        self.download_detail.set_details(
            item.text(), (progress.property("stageCaption") or state) if progress and not failed else state,
            specification.toolTip() if specification else "",
            self.downloads._output_paths.get(task_id, ""),
            detail,
            status.data(STATUS_TONE_ROLE) if status else "muted",
        )
        outcome = self.downloads._outcomes.get(task_id)
        task = self.downloads.get_item(task_id)
        active = self.downloads._states.get(task_id) in {TaskStatus.DOWNLOADING, TaskStatus.MERGING}
        self.download_detail.set_transfer(
            task, specification.text().replace("\n", " · ") if specification else "",
            self.downloads.transfer_metrics.get(task_id), outcome,
            self.downloads.thumbnails, active,
        )
        if outcome and not failed:
            repair = (lambda: self.downloads.supplement_requested.emit(task_id)) if outcome.missing_artifacts else None
            self.download_detail.set_result(task, outcome, supplement=repair)
            self.download_detail.status.setText("保存结果")
            secondary = ("补全附件…", repair) if repair else None
            self.download_detail.set_actions(("打开文件夹", lambda: self.downloads.open_requested.emit(task_id)), secondary)
        elif task and task.retry_at:
            self.download_detail.set_actions(("立即重试", lambda: self.downloads.retry_requested.emit(task_id)),
                                            ("停止等待", lambda: self.downloads._on_pause_clicked(task_id)), secondary_required=True)
        elif active:
            self.download_detail.set_actions(("暂停任务", lambda: self.downloads._on_pause_clicked(task_id)))
        elif self.downloads._states.get(task_id) in {TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
            self.download_detail.set_actions(("继续任务", lambda: self.downloads.retry_requested.emit(task_id)))
        self._download_panels.set_details_visible(True)
        label = {"authentication": "登录后重试…", "permission": "核对权限后重试…", "storage": "更换目录并重试…", "rate_limit": "查看冷却说明"}.get(task.error_category if task else "")
        if label and self.downloads._states.get(task_id) == TaskStatus.FAILED:
            self.recovery_action.setText(label)
            self.download_detail.set_actions((label, self._request_recovery),
                                             ("手动重试", lambda: self.downloads.retry_requested.emit(task_id)))

    def _request_recovery(self):
        focused = self.downloads.selection.state.focused
        selected = [focused] if focused in self.downloads._states else self.downloads.selected_ids()
        if len(selected) == 1:
            item = self.downloads.get_item(selected[0])
            if item:
                self.recovery_requested.emit(selected[0], item.error_category)

    def _current_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.current = RowHoverTable(0, 5)
        self.current.setAccessibleName("当前录制列表")
        self.current.setHorizontalHeaderLabels(
            ["直播间", "状态", "时长", "大小 / 速度", "操作"]
        )
        self.current.verticalHeader().hide()
        self.current.verticalHeader().setDefaultSectionSize(UI_METRICS.row_height)
        self.current.setEditTriggers(QTableWidget.NoEditTriggers)
        self.current.setSelectionBehavior(QTableWidget.SelectRows)
        self.current.setSelectionMode(QTableWidget.SingleSelection)
        header = self.current.horizontalHeader()
        header.setMinimumSectionSize(40)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column, width in ((1, 128), (2, 100), (3, 120), (4, 180)):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, width)
        self.current.setItemDelegateForColumn(1, _StatusDelegate(self.current))
        self.current.itemSelectionChanged.connect(self._recording_selection)
        self._current_stack = QStackedWidget()
        self._current_stack.addWidget(self.current)
        self._current_stack.addWidget(
            EmptyState("暂无录制任务", scene="recordings_empty")
        )
        layout.addWidget(self._current_stack, 1)
        self.current_detail = TaskDetailPanel()
        self.current_detail.hide()
        layout.addWidget(self.current_detail)
        self.tabs.addTab(tab, "当前录制")

    def update_recordings(self, rows):
        selected = self.current.item(self.current.currentRow(), 0)
        selected_id = selected.data(Qt.UserRole) if selected else None
        scroll = self.current.verticalScrollBar().value()
        self._live_rows = [
            row for row in rows if row["active"] or row["state"] in CURRENT_STATES
        ]
        self.current.blockSignals(True)
        self.current.setRowCount(len(self._live_rows))
        for index, row in enumerate(self._live_rows):
            values = [
                f"{row['author']} · {row['room_id']}",
                row["state_label"],
                _duration(row["duration"]),
                f"{_size(row['size'])}\n{_size(row['speed'])}/s",
            ]
            for column, value in enumerate(values):
                item = self.current.item(index, column)
                if item is None:
                    item = QTableWidgetItem()
                    self.current.setItem(index, column, item)
                item.setText(value)
                item.setToolTip(row["detail"] if column == 1 else value)
                if column > 0:
                    item.setTextAlignment(Qt.AlignCenter)
                if column == 0:
                    item.setData(Qt.UserRole, row["room_id"])
                if column == 1:
                    item.setData(STATUS_TONE_ROLE, live_tone(row["state"]))
            controls = self.current.cellWidget(index, 4)
            if controls is None or controls.property("roomId") != row["room_id"]:
                if controls is not None:
                    # Qt deletes replaced cell widgets on a later event-loop
                    # turn; hide immediately to avoid stale controls flashing.
                    controls.hide()
                controls = QWidget()
                controls.setProperty("roomId", row["room_id"])
                actions = QHBoxLayout(controls)
                actions.setContentsMargins(8, 0, 8, 0)
                actions.setSpacing(8)
                actions.setAlignment(Qt.AlignCenter)
                stop = QPushButton("停止本场")
                stop.setObjectName("TableDangerButton")
                stop.clicked.connect(
                    lambda _checked=False, rid=row["room_id"], button=stop: (
                        self._recording_action(rid, button)
                    )
                )
                view = QPushButton("查看房间")
                view.setObjectName("TableSubtleButton")
                view.clicked.connect(
                    lambda _checked=False, rid=row["room_id"]: self.room_requested.emit(
                        rid
                    )
                )
                actions.addWidget(stop)
                actions.addWidget(view)
                self.current.setCellWidget(index, 4, controls)
            stop, view = controls.findChildren(QPushButton)
            retry = row["state"] == "error"
            stop.setText("重试录制" if retry else "停止本场")
            button_style = "TablePrimaryButton" if retry else "TableDangerButton"
            if stop.objectName() != button_style:
                stop.setObjectName(button_style)
                repolish(stop)
            stop.setProperty("liveAction", "start" if retry else "stop")
            stop.setToolTip(
                "重新获取直播地址并尝试录制" if retry
                else "停止当前场次，保留监控，下次开播自动录制"
            )
            view.setToolTip("在直播页查看房间与完整状态")
            stop.setEnabled(
                row["state"] != "finalizing"
                and (
                    retry
                    or row["active"]
                    or row["state"]
                    in {"preparing", "queued", "reconnecting", "recording"}
                )
            )
            for button in (stop, view):
                button.ensurePolished()
                button.setFixedHeight(UI_METRICS.compact_button_height)
                button.setMinimumWidth(button.sizeHint().width())
                button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            self.current.horizontalHeader().resizeSection(
                4, max(180, controls.layout().minimumSize().width())
            )
            self.current.setRowHeight(
                index,
                max(
                    UI_METRICS.row_height, self.current.fontMetrics().height() * 2 + 20
                ),
            )
            if row["room_id"] == selected_id:
                self.current.selectRow(index)
        if not any(row["room_id"] == selected_id for row in self._live_rows):
            self.current.clearSelection()
            self.current.setCurrentCell(-1, -1)
        self.current.blockSignals(False)
        self.current.verticalScrollBar().setValue(scroll)
        self._current_stack.setCurrentIndex(0 if self._live_rows else 1)
        self._recording_selection()

    def _recording_action(self, room_id, button):
        button.setEnabled(False)
        self.controller.command(button.property("liveAction"), room_id=room_id)

    def _recording_selection(self):
        item = self.current.item(self.current.currentRow(), 0)
        row = next(
            (
                r
                for r in self._live_rows
                if item and r["room_id"] == item.data(Qt.UserRole)
            ),
            None,
        )
        self.current_detail.setVisible(row is not None)
        if row:
            quality = next((q["label"] for q in row["qualities"] if q["qn"] == row["quality"]), "当前最高画质")
            self.current_detail.set_details(
                f"{row['author']} · 房间 {row['room_id']}", row["state_label"],
                f"{quality} · 分段 {row['segment_seconds'] // 60} 分钟 · {'自动监控' if row['enabled'] else '监控关闭'}",
                row["output_dir"], row["detail"] if row["detail"] != row["state_label"] else "", live_tone(row["state"]),
            )
            self.current_detail._full_text += f"\n已录 {_duration(row['duration'])} · {_size(row['size'])} · {_size(row['speed'])}/s"

    def _history_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.history = RowHoverTree()
        self.history.setAccessibleName("录制历史列表")
        self.history.setHeaderLabels(["场次 / 文件", "状态 / 时长", "大小"])
        self.history.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.history.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.history.header().resizeSection(1, 150)
        self.history.header().setSectionResizeMode(2, QHeaderView.Fixed)
        self.history.header().resizeSection(2, 108)
        self.history.setSelectionMode(QTableWidget.SingleSelection)
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._history_context_menu)
        self.history.itemSelectionChanged.connect(self._history_selection)
        self._history_stack = QStackedWidget()
        self._history_stack.setMinimumHeight(120)
        self.history.setMinimumHeight(120)
        self._history_stack.addWidget(self.history)
        self._history_stack.addWidget(
            EmptyState("暂无录制历史", scene="recording_history_empty")
        )
        layout.addWidget(self._history_stack, 1)
        self._history_sessions = {}
        self.history_summary = SectionCard("")
        self.history_summary.body.setContentsMargins(16, 16, 16, 16)
        self.history_summary.body.setSpacing(8)
        self.history_summary.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        # The summary heading carries selected-session context, rather than a
        # fixed card title that repeats the tab name.
        self.history_summary.hide()
        summary_heading = QHBoxLayout()
        self.history_title = ElidedLabel()
        self.history_title.setObjectName("SectionTitle")
        summary_heading.addWidget(self.history_title, 1)
        self.history_diagnostics = QPushButton("详细提示")
        self.history_diagnostics.setObjectName("TextButton")
        self.history_diagnostics.clicked.connect(lambda: MessageBox(
            "录制提示", self.history_detail.toPlainText(), self, tone="warning"
        ).exec())
        summary_heading.addWidget(self.history_diagnostics)
        self.history_status = StatusBadge("未导出")
        summary_heading.addWidget(self.history_status)
        self.history_summary.body.addLayout(summary_heading)
        self.history_specs = ElidedLabel()
        self.history_specs.setObjectName("MetaLabel")
        self.history_summary.body.addWidget(self.history_specs)
        self.history_path = ElidedLabel()
        self.history_path.setObjectName("MetaLabel")
        self.history_summary.body.addWidget(self.history_path)
        self.history_stage = ElidedLabel()
        self.history_stage.setObjectName("MetaLabel")
        self.history_stage.hide()
        self.history_summary.body.addWidget(self.history_stage)
        self.history_progress = QProgressBar()
        self.history_progress.setRange(0, 0)
        self.history_progress.setTextVisible(False)
        self.history_progress.setObjectName("ImportProgress")
        self.history_progress.hide()
        self.history_summary.body.addWidget(self.history_progress)
        self.history_notice = Notice()
        self.history_summary.body.addWidget(self.history_notice)
        layout.addWidget(self.history_summary)
        self.history_detail = QPlainTextEdit()
        self.history_detail.setReadOnly(True)
        self.history_detail.setMaximumHeight(112)
        self.history_detail.hide()
        # Keep the complete recording diagnostics available without making every
        # selection consume a second details panel.
        self.history_detail.setParent(self.history_summary)
        self.history_summary.setToolTip("")
        self.history_actions = ActionBar()
        self._history_action_strip = ResponsiveActions()
        self.history_actions.row.addWidget(self._history_action_strip, 1)
        footer = self._history_action_strip.row
        self.open_button = ActionButton("打开目录")
        self.open_button.setProperty("actionPriority", 50)
        self.open_button.clicked.connect(self._open)
        footer.addWidget(self.open_button)
        self.copy_path_button = ActionButton("复制路径")
        self.copy_path_button.clicked.connect(lambda: QApplication.clipboard().setText(str(self._selected_path() or "")))
        footer.addWidget(self.copy_path_button)
        self.history_more = QPushButton("更多")
        self.history_more.setObjectName("TableSubtleButton")
        self.history_more.setProperty("menuButton", True)
        self.history_more.setAccessibleName("录制历史更多操作")
        self.history_menu = PopupMenu(self.history_more)
        self.history_menu.setToolTipsVisible(True)
        self.remove_history_action = self.history_menu.addAction("移除场次记录")
        self.remove_history_action.triggered.connect(
            lambda: self.controller.remove_history(self.remove_history_action.data())
        )
        self.undo_history_action = self.history_menu.addAction("撤销移除", self.controller.undo_remove_history)
        self.undo_history_action.setEnabled(False)
        self.history_menu.aboutToShow.connect(self._prepare_history_menu)
        self.history_more.setMenu(self.history_menu)
        footer.addWidget(self.history_more)
        footer.addStretch()
        self.export_button = ActionButton("合并导出 MP4")
        self.export_button.setProperty("alwaysVisible", True)
        self.export_button.setObjectName("PrimaryButton")
        self.export_button.clicked.connect(self._export_mp4)
        self.export_play = ActionButton("打开 MP4")
        self.export_play.setProperty("actionPriority", 30)
        self.export_play.clicked.connect(self._play_export)
        self.export_play.hide()
        footer.addWidget(self.export_play)
        self.export_location = ActionButton("所在目录")
        self.export_location.setObjectName("TextButton")
        self.export_location.clicked.connect(self._open_export)
        self.export_location.hide()
        footer.addWidget(self.export_location)
        footer.addWidget(self.export_button)
        layout.addWidget(self.history_actions)
        self.history_page = tab

    def update_history(self, sessions):
        self._history_sessions = {s.id: s for s in sessions}
        selected = self.history.currentItem()
        selected_parent = selected.parent() if selected and selected.parent() else selected
        previous_row = self.history.indexOfTopLevelItem(selected_parent) if selected_parent else -1
        key = selected.data(0, Qt.UserRole + 1) if selected else None
        expanded = {
            self.history.topLevelItem(i).data(0, Qt.UserRole + 1)
            for i in range(self.history.topLevelItemCount())
            if self.history.topLevelItem(i).isExpanded()
        }
        scroll = self.history.verticalScrollBar().value()
        self.history.blockSignals(True)
        self.history.clear()
        labels = {
            "recording": "录制中",
            "completed": "已结束",
            "stopped": "已停止",
            "failed": "失败",
            "interrupted": "中断",
        }
        for session in sessions:
            status = labels.get(session.status, session.status)
            if session.gaps or session.warnings:
                status += (
                    f"\n{len(session.gaps)} 处缺口 / {len(session.warnings)} 条提示"
                )
            if session.mp4_export:
                status += "\nMP4 · " + {"queued": "等待导出", "running": "导出中", "completed": "已导出", "failed": "失败"}[session.mp4_export.status]
            details = [
                f"{session.room.author} · {_local_time(session.started_at)}",
                f"保存目录：{session.directory}",
            ] + session.warnings
            details.extend(f"录制缺口：{gap}" for gap in session.gaps)
            parent = QTreeWidgetItem(
                [
                    f"{session.room.author} · {_local_time(session.started_at)}",
                    status,
                    _size(session.total_size),
                ]
            )
            parent.setData(0, Qt.UserRole, session.directory)
            parent.setData(0, Qt.UserRole + 1, f"session:{session.id}")
            parent.setData(0, Qt.UserRole + 2, "\n".join(details))
            parent.setData(0, Qt.UserRole + 3, session.id)
            parent.setToolTip(0, "\n".join(details))
            parent.setTextAlignment(2, Qt.AlignCenter)
            parent.setSizeHint(
                0,
                QSize(
                    0,
                    max(
                        UI_METRICS.row_height,
                        self.history.fontMetrics().height() * (status.count("\n") + 1) + 20,
                    ),
                ),
            )
            self.history.addTopLevelItem(parent)
            parent.setExpanded(parent.data(0, Qt.UserRole + 1) in expanded)
            if parent.data(0, Qt.UserRole + 1) == key:
                self.history.setCurrentItem(parent)
            for segment in session.segments:
                try:
                    name = str(Path(segment.path).relative_to(session.directory))
                except ValueError:
                    name = Path(segment.path).name
                child = QTreeWidgetItem(
                    [name, _duration(segment.duration), _size(segment.size)]
                )
                child.setTextAlignment(1, Qt.AlignCenter)
                child.setTextAlignment(2, Qt.AlignCenter)
                child.setData(0, Qt.UserRole, segment.path)
                child.setData(
                    0, Qt.UserRole + 1, f"segment:{session.id}:{segment.path}"
                )
                child.setData(
                    0, Qt.UserRole + 2, "\n".join(details + [f"片段：{segment.path}"])
                )
                child.setToolTip(0, segment.path)
                child.setSizeHint(0, QSize(0, UI_METRICS.row_height))
                parent.addChild(child)
                if child.data(0, Qt.UserRole + 1) == key:
                    self.history.setCurrentItem(child)
        self.history.blockSignals(False)
        if key is not None and self.history.currentItem() is None and self.history.topLevelItemCount():
            self.history.setCurrentItem(self.history.topLevelItem(min(max(0, previous_row), self.history.topLevelItemCount() - 1)))
        self.history.verticalScrollBar().setValue(scroll)
        self._history_stack.setCurrentIndex(0 if sessions else 1)
        self._history_selection()

    def _selected_path(self):
        item = self.history.currentItem()
        return Path(item.data(0, Qt.UserRole)) if item else None

    def _history_selection(self):
        item = self.history.currentItem()
        path = self._selected_path()
        segment = item is not None and item.parent() is not None
        self.open_button.setText("打开文件" if segment else "打开目录")
        self.open_button.setEnabled(path is not None and path.exists())
        session = self._selected_session()
        if not self.history_menu.isVisible():
            self._prepare_history_menu()
        export = session.mp4_export if session else None
        busy = bool(export and export.status in {"queued", "running"})
        eligible = bool(session and session.status != "recording" and session.segments)
        self.export_button.setText("导出片段 MP4" if segment else "重试合并 MP4" if export and export.status == "failed" else "合并导出 MP4")
        self.export_button.setEnabled(
            bool(path and path.is_file() and not self.controller.exporting) if segment
            else eligible and not busy
        )
        self.copy_path_button.setEnabled(path is not None)
        self.history_summary.setVisible(item is not None)
        self.history_detail.hide()
        if item:
            self.history_detail.setPlainText(item.data(0, Qt.UserRole + 2) or str(path))
        if session:
            self.history_diagnostics.setVisible(bool(session.gaps or session.warnings or (export and export.error)))
            self.history_summary.setToolTip(self.history_detail.toPlainText())
            self.history_title.set_full_text(f"{session.room.author or '未命名直播间'} · {_local_time(session.started_at)}")
            integrity = f"{len(session.gaps)} 处缺口 / {len(session.warnings)} 条提示" if session.gaps or session.warnings else "未记录缺口"
            codec = LIVE_CODEC_LABELS.get(session.codec, session.codec)
            self.history_specs.set_full_text(f"{codec} · {len(session.segments)} 个片段 · {_duration(sum(s.duration for s in session.segments))} · {_size(session.total_size)} · {integrity}")
            self.history_path.set_full_text(f"{'片段' if segment else '录制目录'}：{path}")
            text, tone = ("未导出", "muted")
            if export:
                text, tone = {"queued": ("等待导出", "warning"), "running": ("导出中", "active"), "completed": ("已导出 MP4", "success"), "failed": ("导出失败", "danger")}[export.status]
            self.history_status.setText(text)
            self.history_status.set_tone(tone)
            self.history_progress.setVisible(bool(export and export.status == "running"))
            message = "收尾后可合并导出，保留原始分段。" if session.status == "recording" else ""
            if export:
                message = export.error if export.status == "failed" else export.progress
                if export.error:
                    self.history_detail.appendPlainText(f"\n合并导出：{export.error}")
                if export.status == "completed":
                    self.history_path.set_full_text(f"MP4：{export.path}")
            if not message and (session.gaps or session.warnings):
                message = "录制有缺口或提示，合并仅衔接已保存内容。详情见场次提示。"
            failed = bool(export and export.status == "failed")
            self.history_stage.set_full_text(message if not failed else "")
            self.history_stage.setVisible(bool(message) and not failed)
            self.history_notice.set_message(message[:180] if failed else "", "danger")
            self.history_notice.setToolTip(message)
            notice_width = max(280, self.history_summary.width() - 40)
            notice_height = self.history_notice.layout().totalHeightForWidth(notice_width)
            self.history_notice.setMinimumHeight(max(44, notice_height))
            self.history_summary.setMinimumHeight(self.history_summary.body.sizeHint().height())
            self.history_summary.updateGeometry()
        exported = self._selected_export_path()
        self.export_play.setVisible(bool(exported and exported.is_file()))
        self.export_location.setVisible(bool(exported and exported.is_file()))

    def _history_remove_state(self, session):
        if session is None:
            return "请选择一场录制历史。"
        try:
            return self.controller.history_removal_reason(session.id)
        except (OSError, ValueError, sqlite3.Error):
            return "暂无法读取录制历史，请稍后重试。"

    def _prepare_history_menu(self):
        session = self._selected_session()
        child = self.history.currentItem() is not None and self.history.currentItem().parent() is not None
        self.remove_history_action.setText("移除所属场次记录" if child else "移除场次记录")
        reason = self._history_remove_state(session)
        self.remove_history_action.setData(session.id if session else None)
        self.remove_history_action.setEnabled(not reason)
        self.remove_history_action.setToolTip(reason or f"移除此场次及 {len(session.segments)} 条片段记录，保留录制文件、MP4 和 manifest。")
        self.history_more.setToolTip(self.remove_history_action.toolTip())

    def _history_context_menu(self, point):
        item = self.history.itemAt(point)
        if item is None:
            return
        self.history.setCurrentItem(item)
        session = self._selected_session()
        if session is None:
            return
        menu = PopupMenu(self.history)
        menu.setToolTipsVisible(True)
        label = "移除所属场次记录" if item.parent() else "移除场次记录"
        action = menu.addAction(label, lambda: self.controller.remove_history(session.id))
        reason = self._history_remove_state(session)
        action.setEnabled(not reason)
        action.setToolTip(reason or f"移除此场次及 {len(session.segments)} 条片段记录，所有文件保留。")
        undo = menu.addAction("撤销移除", self.controller.undo_remove_history)
        undo.setEnabled(self.undo_history_action.isEnabled())
        self.history._row_hover.pin(menu, self.history.indexFromItem(item))
        menu.exec(self.history.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _focus_history(self, session_id):
        for index in range(self.history.topLevelItemCount()):
            item = self.history.topLevelItem(index)
            if item.data(0, Qt.UserRole + 3) == session_id:
                self.history.setCurrentItem(item)
                self.history.scrollToItem(item)
                break

    def _selected_session(self):
        item = self.history.currentItem()
        if item and item.parent():
            item = item.parent()
        return self._history_sessions.get(item.data(0, Qt.UserRole + 3)) if item else None

    def _selected_export_path(self):
        session = self._selected_session()
        item = self.history.currentItem()
        if (item and item.parent() and self.controller.export_path and self.controller.export_source
                and self._selected_path().resolve() == Path(self.controller.export_source)):
            return Path(self.controller.export_path)
        if session and session.mp4_export and session.mp4_export.status == "completed":
            return Path(session.mp4_export.path)
        if (session and self.controller.export_path and self.controller.export_source
                and any(Path(s.path).resolve() == Path(self.controller.export_source)
                        for s in session.segments)):
            return Path(self.controller.export_path)
        return None

    def _open(self):
        path = self._selected_path()
        if path and path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            self.notice.set_message("文件已移动或删除，请检查保存位置。", "warning")

    def _export_mp4(self):
        path = self._selected_path()
        if not self.export_button.isEnabled() or not path:
            return
        session = self._selected_session()
        segment = self.history.currentItem().parent() is not None
        proposed = path.with_suffix(".mp4") if segment else Path(session.directory) / "整场直播.mp4"
        from bilibili_downloader.gui.dialogs.file_picker import file_picker

        def selected(output):
            if segment:
                self.controller.export(path, output)
            else:
                self.controller.export_session(session.id, output)
        file_picker(self).save_file(
            self.export_button.text(), str(proposed), "MP4 (*.mp4)", selected, suffix="mp4",
        )

    def _export_changed(self, busy, path):
        self._history_selection()

    def _open_export(self):
        exported = self._selected_export_path()
        if exported:
            path = exported.parent
            if path.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _play_export(self):
        path = self._selected_export_path()
        if path and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
