# -*- coding: utf-8 -*-
import os
from typing import List, Optional

from qgis.PyQt import uic
from qgis.PyQt.QtCore import QDateTime, pyqtSignal
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, \
    QListWidgetItem, QTableWidgetItem, QWidget

from ..db_utils.role_utils import Role, VALID_UNTIL_FORMAT
from ...utils import repair_dialog, tr, Qt

ROLES_FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'roles_dialog.ui'))
ROLE_FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'role_dialog.ui'))

LOGIN_COLUMN = 1


class RolesDialog(QDialog, ROLES_FORM_CLASS):
    add_requested = pyqtSignal()
    edit_requested = pyqtSignal(str)
    remove_requested = pyqtSignal(str)
    privileges_requested = pyqtSignal(str)

    def __init__(self, server: str, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'manage_dbs.svg')
        self.server_name_label.setText(server)
        self.current_role = ''
        self.filter_lineedit.setShowSearchIcon(True)
        self.filter_lineedit.setPlaceholderText(tr('Filter roles'))
        self.roles_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.roles_table.horizontalHeader().setStretchLastSection(True)
        self.filter_lineedit.valueChanged.connect(self.apply_filter)
        self.login_chkbox.toggled.connect(self.apply_filter)
        self.add_btn.clicked.connect(self.add_requested)
        self.edit_btn.clicked.connect(
            lambda: self.edit_requested.emit(self.selected_name()))
        self.remove_btn.clicked.connect(
            lambda: self.remove_requested.emit(self.selected_name()))
        self.privileges_btn.clicked.connect(
            lambda: self.privileges_requested.emit(self.selected_name()))
        self.roles_table.itemDoubleClicked.connect(
            lambda item: self.edit_requested.emit(self.selected_name()))
        self.roles_table.itemSelectionChanged.connect(self.selection_changed)
        self.selection_changed()

    def fill(self, roles: List[Role]) -> None:
        selected = self.selected_name()
        table = self.roles_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(roles))
        self.current_role = ''
        for row, role in enumerate(roles):
            if role.current:
                self.current_role = role.name
            values = [
                role.name,
                tr('Yes') if role.login else '',
                tr('Yes') if role.superuser else '',
                tr('Yes') if role.create_db else '',
                tr('Yes') if role.create_role else '',
                '' if role.connection_limit < 0
                else str(role.connection_limit),
                role.valid_until[:16],
                ', '.join(role.member_of),
                role.comment]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if role.current:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(row, column, item)
            if role.current:
                table.item(row, 0).setToolTip(
                    tr('The role this connection uses'))
        table.setSortingEnabled(True)
        self.apply_filter()
        for row in range(table.rowCount()):
            if selected and table.item(row, 0).text() == selected:
                table.selectRow(row)
        self.selection_changed()

    def apply_filter(self, *args) -> None:
        pattern = (self.filter_lineedit.value() or '').strip().lower()
        login_only = self.login_chkbox.isChecked()
        table = self.roles_table
        for row in range(table.rowCount()):
            texts = ' '.join(
                table.item(row, column).text().lower()
                for column in (0, 7, 8))
            visible = (not pattern or pattern in texts) and (
                not login_only
                or bool(table.item(row, LOGIN_COLUMN).text()))
            table.setRowHidden(row, not visible)
        self.selection_changed()

    def selected_name(self) -> str:
        rows = self.roles_table.selectionModel().selectedRows()
        if not rows or self.roles_table.isRowHidden(rows[0].row()):
            return ''
        return self.roles_table.item(rows[0].row(), 0).text()

    def selection_changed(self) -> None:
        name = self.selected_name()
        self.edit_btn.setEnabled(bool(name))
        self.privileges_btn.setEnabled(bool(name))
        self.remove_btn.setEnabled(
            bool(name) and name != self.current_role)


class RoleDialog(QDialog, ROLE_FORM_CLASS):
    def __init__(self, existing_names: List[str], groups: List[str],
                 role: Optional[Role] = None,
                 parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        repair_dialog(self, 'manage_dbs.svg')
        self.existing_names = existing_names
        self.edited = role
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setText(
            tr('Save') if role else tr('Add'))
        self.button_box.accepted.connect(self.validate)
        self.valid_edit.setNullRepresentation(tr('Never'))
        self.valid_edit.clear()
        role = role or Role(login=True)
        if self.edited:
            self.password_lineedit.setPlaceholderText(
                tr('Leave empty to keep the current password'))
        self.name_lineedit.setText(role.name)
        self.name_lineedit.setEnabled(not role.current)
        self.comment_lineedit.setText(role.comment)
        self.login_chkbox.setChecked(role.login)
        self.superuser_chkbox.setChecked(role.superuser)
        self.create_db_chkbox.setChecked(role.create_db)
        self.create_role_chkbox.setChecked(role.create_role)
        self.limit_spin.setValue(role.connection_limit)
        if role.valid_until:
            self.valid_edit.setDateTime(QDateTime.fromString(
                role.valid_until, VALID_UNTIL_FORMAT))
        for group in groups:
            item = QListWidgetItem(group, self.groups_list)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if group in role.member_of
                else Qt.CheckState.Unchecked)

    def checked_groups(self) -> List[str]:
        items = [self.groups_list.item(row)
                 for row in range(self.groups_list.count())]
        return [item.text() for item in items
                if item.checkState() == Qt.CheckState.Checked]

    def valid_until(self) -> str:
        value = self.valid_edit.dateTime()
        return value.toString(VALID_UNTIL_FORMAT) if value.isValid() else ''

    def role(self) -> Role:
        return Role(
            self.name_lineedit.text().strip(),
            self.login_chkbox.isChecked(),
            self.superuser_chkbox.isChecked(),
            self.create_db_chkbox.isChecked(),
            self.create_role_chkbox.isChecked(),
            self.limit_spin.value(),
            self.valid_until(),
            self.checked_groups(),
            self.comment_lineedit.text().strip())

    def password(self) -> str:
        return self.password_lineedit.text()

    def validate(self) -> None:
        name = self.name_lineedit.text().strip()
        if not name:
            self.bar.pushWarning(tr('Role'), tr('Enter the role name.'))
            return
        if name in self.existing_names:
            self.bar.pushWarning(
                tr('Role'), tr('Role "{0}" already exists.').format(name))
            return
        self.accept()
