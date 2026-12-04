# -*- coding: utf-8 -*-
import os
from typing import List, Optional, Tuple

from qgis.PyQt import uic
from qgis.PyQt.QtCore import QTimer, pyqtSignal
from qgis.PyQt.QtGui import QFontDatabase
from qgis.PyQt.QtWidgets import QDialog, QHeaderView, QTableWidgetItem, \
    QWidget

from ...utils import repair_dialog, tr, Qt, read_setting, save_setting, \
    read_bool_setting

FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'sessions_dialog.ui'))

PID_ROLE = Qt.ItemDataRole.UserRole
OWN_ROLE = Qt.ItemDataRole.UserRole + 1
QUERY_ROLE = Qt.ItemDataRole.UserRole + 2
QUERY_PREVIEW_LENGTH = 120
HISTORY = 120
GREEN = '#2ea043'
RED = '#e5534b'
BLUE = '#6d97c4'
ORANGE = '#e08a2e'


class SessionsDialog(QDialog, FORM_CLASS):
    refresh_requested = pyqtSignal()
    cancel_requested = pyqtSignal(int)
    terminate_requested = pyqtSignal(int)

    def __init__(self, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'manage_dbs.svg')
        self.setWindowFlags(Qt.WindowType.Window)
        self.query_text.setFont(
            QFontDatabase.systemFont(
                QFontDatabase.SystemFont.FixedFont))
        self.sessions_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.sessions_table.horizontalHeader().setStretchLastSection(True)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self.sessions = []
        self.activity = []
        self.setup_charts()
        self.scope_cbbx.addItem(tr('Whole server'), None)
        self.scope_cbbx.currentIndexChanged.connect(self.update_charts)
        self.restore_settings()
        self.timer = QTimer(self)
        self.timer.setInterval(self.interval_spin.value() * 1000)
        self.timer.timeout.connect(self.refresh_requested)
        self.interval_spin.valueChanged.connect(self.interval_changed)
        self.auto_chkbox.toggled.connect(self.toggle_timer)
        self.active_chkbox.toggled.connect(self.apply_filter)
        self.refresh_btn.clicked.connect(self.refresh_requested)
        self.cancel_btn.clicked.connect(self.request_cancel)
        self.terminate_btn.clicked.connect(self.request_terminate)
        self.sessions_table.itemSelectionChanged.connect(
            self.selection_changed)
        self.selection_changed()

    def restore_settings(self) -> None:
        try:
            seconds = int(read_setting(
                'sessions/interval', self.interval_spin.value()))
        except (TypeError, ValueError):
            seconds = self.interval_spin.value()
        self.interval_spin.setValue(seconds)
        self.auto_chkbox.setChecked(read_bool_setting(
            'sessions/auto_refresh', self.auto_chkbox.isChecked()))

    def toggle_timer(self, enabled: bool) -> None:
        save_setting('sessions/auto_refresh', enabled)
        if enabled:
            self.timer.start()
        else:
            self.timer.stop()

    def interval_changed(self, seconds: int) -> None:
        save_setting('sessions/interval', seconds)
        self.timer.setInterval(seconds * 1000)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not event.spontaneous():
            self.toggle_timer(self.auto_chkbox.isChecked())

    def hideEvent(self, event) -> None:
        if not event.spontaneous():
            self.timer.stop()
            self.reset_activity()
        super().hideEvent(event)

    def setup_charts(self) -> None:
        waiting = tr('Collecting data...')
        self.sessions_chart.setup(tr('Sessions'), [
            (tr('active'), GREEN), (tr('idle'), BLUE),
            (tr('idle in transaction'), ORANGE), (tr('waiting'), RED)],
            '', waiting)
        self.transactions_chart.setup(tr('Transactions per second'), [
            (tr('committed'), GREEN), (tr('rolled back'), RED)],
            '/s', waiting)
        self.read_chart.setup(tr('Rows read per second'), [
            (tr('scanned'), BLUE), (tr('fetched'), GREEN)], '/s', waiting)
        self.write_chart.setup(tr('Rows written per second'), [
            (tr('inserted'), GREEN), (tr('updated'), ORANGE),
            (tr('deleted'), RED)], '/s', waiting)
        self.blocks_chart.setup(tr('Blocks per second'), [
            (tr('from disk'), ORANGE), (tr('from cache'), GREEN)],
            '/s', waiting)
        self.temp_chart.setup(tr('Temporary files'), [
            (tr('written'), RED)], 'B/s', waiting)

    def reset_activity(self) -> None:
        self.activity = []
        self.update_charts()

    def session_counts(self) -> dict:
        counts = {}
        for session in self.sessions:
            row = counts.setdefault(session[2] or '', [0, 0, 0, 0])
            state = session[5] or ''
            if state == 'active':
                row[0] += 1
            elif state == 'idle':
                row[1] += 1
            elif state.startswith('idle in transaction'):
                row[2] += 1
            if session[8]:
                row[3] += 1
        return counts

    def add_activity(self, rows: List[Tuple]) -> None:
        if not rows:
            return
        counters = {row[0]: [float(value) for value in row[1:11]]
                    for row in rows}
        self.activity.append(
            (float(rows[0][11]), counters, self.session_counts()))
        del self.activity[:-HISTORY]
        self.fill_scopes(sorted(counters))
        self.update_charts()

    def fill_scopes(self, names: List[str]) -> None:
        combo = self.scope_cbbx
        if [combo.itemText(index)
                for index in range(1, combo.count())] == names:
            return
        current = combo.currentData()
        combo.blockSignals(True)
        while combo.count() > 1:
            combo.removeItem(1)
        for name in names:
            combo.addItem(name, name)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.blockSignals(False)

    def scope_total(self, values: dict, size: int) -> List[float]:
        scope = self.scope_cbbx.currentData()
        total = [0.0] * size
        for name, row in values.items():
            if scope is None or name == scope:
                total = [left + right for left, right in zip(total, row)]
        return total

    def scope_rates(self, previous: Tuple, current: Tuple) -> List[float]:
        elapsed = max(current[0] - previous[0], 0.001)
        changes = {
            name: [max(0.0, new - old) / elapsed
                   for new, old in zip(row, previous[1][name])]
            for name, row in current[1].items() if name in previous[1]}
        return self.scope_total(changes, 10)

    def update_charts(self) -> None:
        sessions = [self.scope_total(sample[2], 4)
                    for sample in self.activity]
        rates = [self.scope_rates(previous, current) for previous, current
                 in zip(self.activity, self.activity[1:])]
        self.sessions_chart.set_samples(sessions, HISTORY)
        self.transactions_chart.set_samples(
            [row[0:2] for row in rates], HISTORY)
        self.read_chart.set_samples([row[2:4] for row in rates], HISTORY)
        self.write_chart.set_samples([row[4:7] for row in rates], HISTORY)
        self.blocks_chart.set_samples([row[7:9] for row in rates], HISTORY)
        self.temp_chart.set_samples([row[9:10] for row in rates], HISTORY)

    def fill(self, sessions: List[Tuple]) -> None:
        self.sessions = sessions
        selected = self.selected_pid()
        self.sessions_table.setSortingEnabled(False)
        self.sessions_table.setRowCount(0)
        self.sessions_table.setRowCount(len(sessions))
        for row, session in enumerate(sessions):
            pid, user, database, application, client, state, duration, \
                waiting, blocked_by, query, own = session
            if own:
                application = f'{application} ({tr("this QGIS")})'
            preview = ' '.join((query or '').split())
            if len(preview) > QUERY_PREVIEW_LENGTH:
                preview = preview[:QUERY_PREVIEW_LENGTH] + '...'
            values = [str(pid), user or '', database or '',
                      application or '', client or '', state or '',
                      duration or '', waiting or '', blocked_by or '',
                      preview]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.DisplayRole, int(pid))
                    item.setData(PID_ROLE, int(pid))
                    item.setData(OWN_ROLE, bool(own))
                    item.setData(QUERY_ROLE, query or '')
                self.sessions_table.setItem(row, column, item)
        self.sessions_table.setSortingEnabled(True)
        self.apply_filter()
        if selected is not None:
            self.select_pid(selected)
        blocked = sum(1 for session in sessions if session[8])
        active = sum(1 for session in sessions if session[5] == 'active')
        self.summary_label.setText(
            tr('{0} session(s), {1} active, {2} blocked').format(
                len(sessions), active, blocked))
        self.selection_changed()

    def apply_filter(self) -> None:
        hide_idle = self.active_chkbox.isChecked()
        for row in range(self.sessions_table.rowCount()):
            state = self.sessions_table.item(row, 5).text()
            blocked = self.sessions_table.item(row, 8).text()
            hidden = hide_idle and state == 'idle' and not blocked
            self.sessions_table.setRowHidden(row, hidden)

    def selected_pid(self) -> Optional[int]:
        rows = self.sessions_table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.sessions_table.item(rows[0].row(), 0).data(PID_ROLE)

    def select_pid(self, pid: int) -> None:
        for row in range(self.sessions_table.rowCount()):
            if self.sessions_table.item(row, 0).data(PID_ROLE) == pid:
                self.sessions_table.selectRow(row)
                return

    def selection_changed(self) -> None:
        rows = self.sessions_table.selectionModel().selectedRows()
        item = self.sessions_table.item(rows[0].row(), 0) if rows else None
        own = bool(item.data(OWN_ROLE)) if item else False
        self.query_text.setPlainText(item.data(QUERY_ROLE) if item else '')
        self.cancel_btn.setEnabled(item is not None and not own)
        self.terminate_btn.setEnabled(item is not None and not own)

    def request_cancel(self) -> None:
        pid = self.selected_pid()
        if pid is not None:
            self.cancel_requested.emit(pid)

    def request_terminate(self) -> None:
        pid = self.selected_pid()
        if pid is not None:
            self.terminate_requested.emit(pid)
