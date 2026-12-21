# -*- coding: utf-8 -*-
import os
from typing import List, Optional, Tuple

from qgis.PyQt import uic
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QDialog, QHeaderView, QTableWidgetItem, \
    QWidget

from ..db_utils.stats_utils import Setting
from ...utils import repair_dialog, tr, Qt

FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'extensions_dialog.ui'))

CHANGED_ROLE = Qt.ItemDataRole.UserRole
SETTINGS_WIDTHS = {1: 140, 2: 110, 3: 120, 4: 150}


class ExtensionsDialog(QDialog, FORM_CLASS):
    install_requested = pyqtSignal(str)
    update_requested = pyqtSignal(str)
    remove_requested = pyqtSignal(str)

    def __init__(self, database: str, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'manage_dbs.svg')
        self.database_name_label.setText(database)
        self.filter_lineedit.setShowSearchIcon(True)
        self.filter_lineedit.setPlaceholderText(tr('Filter extensions'))
        self.extensions_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.extensions_table.horizontalHeader().setStretchLastSection(True)
        self.filter_lineedit.valueChanged.connect(self.apply_filter)
        self.installed_chkbox.toggled.connect(self.apply_filter)
        self.install_btn.clicked.connect(
            lambda: self.install_requested.emit(self.selected_name()))
        self.update_btn.clicked.connect(
            lambda: self.update_requested.emit(self.selected_name()))
        self.remove_btn.clicked.connect(
            lambda: self.remove_requested.emit(self.selected_name()))
        self.extensions_table.itemSelectionChanged.connect(
            self.selection_changed)
        self.settings_filter.setShowSearchIcon(True)
        self.settings_filter.setPlaceholderText(tr('Filter settings'))
        header = self.settings_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        for column, width in SETTINGS_WIDTHS.items():
            header.resizeSection(column, width)
        header.setStretchLastSection(True)
        self.settings_filter.valueChanged.connect(self.apply_settings_filter)
        self.changed_chkbox.toggled.connect(self.apply_settings_filter)
        self.tabs.currentChanged.connect(self.tab_changed)
        self.selection_changed()

    def tab_changed(self, *args) -> None:
        extensions = self.tabs.currentWidget() is self.extensions_tab
        for button in (self.install_btn, self.update_btn, self.remove_btn):
            button.setVisible(extensions)

    def fill_settings(self, settings: List[Setting]) -> None:
        table = self.settings_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(settings))
        for row, setting in enumerate(settings):
            value = setting.value
            if setting.pending_restart:
                value = tr('{0} (restart pending)').format(value)
            values = [setting.name, value, setting.default, setting.source,
                      setting.category, setting.description]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if setting.changed:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(row, column, item)
            table.item(row, 0).setData(CHANGED_ROLE, setting.changed)
        table.setSortingEnabled(True)
        self.apply_settings_filter()

    def apply_settings_filter(self, *args) -> None:
        pattern = (self.settings_filter.value() or '').strip().lower()
        changed_only = self.changed_chkbox.isChecked()
        table = self.settings_table
        shown = 0
        for row in range(table.rowCount()):
            texts = ' '.join(
                table.item(row, column).text().lower()
                for column in range(table.columnCount()))
            visible = (not pattern or pattern in texts) and (
                not changed_only
                or bool(table.item(row, 0).data(CHANGED_ROLE)))
            shown += visible
            table.setRowHidden(row, not visible)
        self.settings_summary_label.setText(
            tr('Shown: {0} of {1}').format(shown, table.rowCount()))

    def fill(self, extensions: List[Tuple[str, str, str, str]]) -> None:
        selected = self.selected_name()
        table = self.extensions_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(extensions))
        for row, values in enumerate(extensions):
            for column, value in enumerate(values):
                item = QTableWidgetItem(value or '')
                item.setToolTip(value or '')
                table.setItem(row, column, item)
        table.setSortingEnabled(True)
        self.apply_filter()
        for row in range(table.rowCount()):
            if selected and table.item(row, 0).text() == selected:
                table.selectRow(row)
        self.selection_changed()

    def apply_filter(self, *args) -> None:
        pattern = (self.filter_lineedit.value() or '').strip().lower()
        installed_only = self.installed_chkbox.isChecked()
        table = self.extensions_table
        for row in range(table.rowCount()):
            name = table.item(row, 0).text().lower()
            description = table.item(row, 3).text().lower()
            visible = (not pattern or pattern in name
                       or pattern in description) and (
                not installed_only or bool(table.item(row, 1).text()))
            table.setRowHidden(row, not visible)
        self.selection_changed()

    def selected_row(self) -> Optional[int]:
        rows = self.extensions_table.selectionModel().selectedRows()
        if not rows or self.extensions_table.isRowHidden(rows[0].row()):
            return None
        return rows[0].row()

    def selected_name(self) -> str:
        row = self.selected_row()
        return '' if row is None \
            else self.extensions_table.item(row, 0).text()

    def selection_changed(self) -> None:
        row = self.selected_row()
        installed = '' if row is None \
            else self.extensions_table.item(row, 1).text()
        available = '' if row is None \
            else self.extensions_table.item(row, 2).text()
        self.install_btn.setEnabled(row is not None and not installed)
        self.update_btn.setEnabled(
            bool(installed) and installed != available)
        self.remove_btn.setEnabled(bool(installed))
