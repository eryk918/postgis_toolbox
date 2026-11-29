# -*- coding: utf-8 -*-
import os
from typing import List, Optional, Tuple

from qgis.PyQt import uic
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, \
    QTableWidgetItem, QWidget

from ..utils.admin_utils import COLUMN_TYPES, valid_column_type
from ...utils import repair_dialog, tr, Qt

COLUMNS_FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'columns_dialog.ui'))
COLUMN_FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'column_dialog.ui'))


class ColumnsDialog(QDialog, COLUMNS_FORM_CLASS):
    add_requested = pyqtSignal()
    edit_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(self, object_name: str, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'table_registry.svg')
        self.object_name_label.setText(object_name)
        self.columns_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.add_btn.clicked.connect(self.add_requested)
        self.edit_btn.clicked.connect(
            lambda: self.edit_requested.emit(self.selected_column()))
        self.delete_btn.clicked.connect(
            lambda: self.delete_requested.emit(self.selected_column()))
        self.columns_table.itemDoubleClicked.connect(
            lambda item: self.edit_requested.emit(self.selected_column()))
        self.columns_table.itemSelectionChanged.connect(
            self.selection_changed)
        self.selection_changed()

    def fill(self, columns: List[Tuple[str, str, bool, str]]) -> None:
        self.columns_table.setRowCount(0)
        self.columns_table.setRowCount(len(columns))
        for row, (name, column_type, not_null, default) in enumerate(columns):
            values = [name, column_type, tr('Yes') if not_null else '',
                      default]
            for column, value in enumerate(values):
                self.columns_table.setItem(
                    row, column, QTableWidgetItem(value))
        self.selection_changed()

    def selected_column(self) -> Optional[str]:
        rows = self.columns_table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.columns_table.item(rows[0].row(), 0).text()

    def selection_changed(self) -> None:
        selected = self.selected_column() is not None
        self.edit_btn.setEnabled(selected)
        self.delete_btn.setEnabled(selected)


class ColumnDialog(QDialog, COLUMN_FORM_CLASS):
    def __init__(self, existing_names: List[str],
                 definition: Optional[Tuple[str, str, bool, str]] = None,
                 spatial: bool = False, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'table_registry.svg')
        self.existing_names = existing_names
        self.type_cbbx.addItems(COLUMN_TYPES)
        self.type_cbbx.setCurrentIndex(
            self.type_cbbx.findText('text', Qt.MatchFlag.MatchExactly))
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setText(
            tr('Save') if definition else tr('Add'))
        self.button_box.accepted.connect(self.validate)
        if definition:
            name, column_type, not_null, default = definition
            self.name_lineedit.setText(name)
            self.type_cbbx.setCurrentText(column_type)
            self.not_null_chkbox.setChecked(not_null)
            self.default_lineedit.setText(default)
        for widget in (self.name_lineedit, self.type_cbbx,
                       self.default_lineedit):
            widget.setEnabled(not spatial)
        self.spatial = spatial

    def definition(self) -> Tuple[str, str, bool, str]:
        return (self.name_lineedit.text().strip(),
                self.type_cbbx.currentText().strip(),
                self.not_null_chkbox.isChecked(),
                self.default_lineedit.text().strip())

    def validate(self) -> None:
        name, column_type, _, _ = self.definition()
        if not name or not column_type:
            self.bar.pushWarning(
                tr('Column'), tr('Fill in the required fields.'))
            return
        if name in self.existing_names:
            self.bar.pushWarning(
                tr('Column'),
                tr('Column "{0}" already exists.').format(name))
            return
        if not self.spatial and not valid_column_type(column_type):
            self.bar.pushWarning(
                tr('Column'), tr('The column type is not valid.'))
            return
        self.accept()
