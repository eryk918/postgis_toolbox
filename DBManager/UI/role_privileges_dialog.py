# -*- coding: utf-8 -*-
import os
from typing import List

from qgis.PyQt import uic
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QDialog, QHeaderView, QTableWidgetItem, \
    QWidget

from ..db_utils.role_utils import RolePrivilege
from ...utils import repair_dialog, tr, Qt

FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'role_privileges_dialog.ui'))

PRIVILEGE_ROLE = Qt.ItemDataRole.UserRole
KIND_LABELS = {
    'database': 'Database',
    'schema': 'Schema',
    'table': 'Table',
    'view': 'View',
    'materialized view': 'Materialized view',
    'foreign table': 'Foreign table',
    'sequence': 'Sequence',
    'default': 'Default privileges',
}
DEFAULT_LABELS = {
    'TABLES': 'New tables of {0}',
    'SEQUENCES': 'New sequences of {0}',
    'FUNCTIONS': 'New functions of {0}',
    'TYPES': 'New types of {0}',
    'SCHEMAS': 'New schemas of {0}',
}


class RolePrivilegesDialog(QDialog, FORM_CLASS):
    load_requested = pyqtSignal()
    revoke_requested = pyqtSignal(list)

    def __init__(self, role: str, databases: List[str], database: str,
                 parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'manage_dbs.svg')
        self.role = role
        self.role_name_label.setText(role)
        self.database_cbbx.addItems(databases)
        self.database_cbbx.setCurrentText(database)
        self.filter_lineedit.setShowSearchIcon(True)
        self.filter_lineedit.setPlaceholderText(tr('Filter objects'))
        self.privileges_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.privileges_table.horizontalHeader().setStretchLastSection(True)
        self.filter_lineedit.valueChanged.connect(self.apply_filter)
        self.database_cbbx.currentIndexChanged.connect(
            lambda index: self.load_requested.emit())
        self.groups_chkbox.toggled.connect(
            lambda checked: self.load_requested.emit())
        self.revoke_btn.clicked.connect(
            lambda: self.revoke_requested.emit(self.selected_privileges()))
        self.privileges_table.itemSelectionChanged.connect(
            self.selection_changed)
        self.selection_changed()

    def database(self) -> str:
        return self.database_cbbx.currentText()

    def with_groups(self) -> bool:
        return self.groups_chkbox.isChecked()

    def object_text(self, privilege: RolePrivilege) -> str:
        if privilege.kind != 'default':
            return privilege.name
        return tr(DEFAULT_LABELS[privilege.name]).format(privilege.creator)

    def privileges_text(self, privilege: RolePrivilege) -> str:
        return tr('owner') if privilege.owner else privilege.privileges

    def fill(self, privileges: List[RolePrivilege]) -> None:
        table = self.privileges_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(privileges))
        for row, privilege in enumerate(privileges):
            values = [
                tr(KIND_LABELS[privilege.kind]), privilege.schema,
                self.object_text(privilege), privilege.grantee,
                self.privileges_text(privilege)]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                table.setItem(row, column, item)
            table.item(row, 0).setData(PRIVILEGE_ROLE, privilege)
        table.setSortingEnabled(True)
        self.apply_filter()

    def apply_filter(self, *args) -> None:
        pattern = (self.filter_lineedit.value() or '').strip().lower()
        table = self.privileges_table
        shown = 0
        for row in range(table.rowCount()):
            texts = ' '.join(
                table.item(row, column).text().lower()
                for column in range(table.columnCount()))
            visible = not pattern or pattern in texts
            shown += visible
            table.setRowHidden(row, not visible)
        self.summary_label.setText(
            tr('Shown: {0} of {1}').format(shown, table.rowCount()))
        self.selection_changed()

    def selected_privileges(self) -> List[RolePrivilege]:
        table = self.privileges_table
        selected = [
            table.item(index.row(), 0).data(PRIVILEGE_ROLE)
            for index in table.selectionModel().selectedRows()
            if not table.isRowHidden(index.row())]
        return [privilege for privilege in selected
                if privilege.privileges and not privilege.owner]

    def selection_changed(self) -> None:
        self.revoke_btn.setEnabled(bool(self.selected_privileges()))
