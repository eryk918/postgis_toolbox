# -*- coding: utf-8 -*-
import os
from functools import partial
from typing import List, Optional

from qgis.PyQt.QtWidgets import QComboBox, QDialog, QInputDialog, \
    QPushButton, QWidget
from qgis.core import QgsProviderRegistry
from qgis.gui import QgsGui

from .UI.db_manager_add import DBManagerAdd_UI
from .UI.db_manager_menu import DBManagerMenu_UI
from .UI.extensions_dialog import ExtensionsDialog
from .UI.role_privileges_dialog import RolePrivilegesDialog
from .UI.roles_dialog import RoleDialog, RolesDialog
from .UI.sessions_dialog import SessionsDialog
from .db_utils import role_utils, stats_utils
from .db_utils.db_utils import get_postgis_version_extended_query, \
    get_postgis_version_query, create_schema, create_db, alter_schema, \
    alter_db, remove_schema, remove_db, get_dbs_query, sessions_query, \
    cancel_backend_query, terminate_backend_query, extensions_query, \
    activity_query, \
    create_extension, update_extension, drop_extension
from ..utils import project, iface, make_query, ask_question, \
    show_error, show_info, create_progress_bar, \
    get_active_db_info, \
    check_connection, tr, get_schema_names, \
    delete_item_from_combo, get_connection_names, create_connection, \
    connection_for_database, postgres_metadata, read_setting, Qt, \
    database_name, plugin_name


class DBManager:
    def __init__(self, parent, dialog_parent: Optional[QWidget] = None):
        self.main = parent
        self.dialog_parent = dialog_parent
        self.iface = iface
        self.project_path = os.path.dirname(
            os.path.abspath(project.fileName()))
        self.actual_crs = project.crs().postgisSrid()
        self.plugin_dir = self.main.plugin_dir
        self.db = self.main.db
        self.server_connection = None
        self.server_name = ''
        self.fetched_dbs = {}
        self.tree_state = {}
        self.source_widget = None
        self.sessions_dialog = None
        self.dlg = None

    def run(self) -> None:
        if self.dlg is not None and self.dlg.isVisible():
            self.dlg.raise_()
            self.dlg.activateWindow()
            return
        self.source_widget = None
        self.sessions_dialog = None
        self.db = self.main.db
        self.dlg = DBManagerMenu_UI(self, self.dialog_parent)
        self.dlg.setup_dialog()
        self.fetch_connections()
        self.dlg.show()
        self.restore_server()
        self.dlg.exec()
        self.tree_state = self.dlg.tree_state()

    def restore_server(self) -> None:
        combo = self.dlg.connection_cbbx
        index = combo.findText(self.server_name) if self.server_name else -1
        if index != -1 and check_connection(self.server_connection):
            combo.setCurrentIndex(index)
            self.dlg.restore_tree(self.fetched_dbs, self.tree_state)
            return
        self.server_connection = None
        self.server_name = ''
        self.fetched_dbs = {}
        if self.main.db is None or not self.main.connection_name \
                or combo.currentText() != self.main.connection_name:
            return
        self.connect_server()
        if self.server_connection:
            self.dlg.select_database_item(database_name(self.main.db))

    def fetch_connections(self, selected_name: str = None) -> None:
        self.dlg.connection_cbbx.clear()
        self.dlg.connection_cbbx.addItems(get_connection_names())
        current_name = selected_name or self.main.connection_name
        if current_name:
            index = self.dlg.connection_cbbx.findText(current_name)
            if index != -1:
                self.dlg.connection_cbbx.setCurrentIndex(index)

    def connection_widget(self) -> Optional[QWidget]:
        if self.source_widget is None:
            provider = QgsGui.sourceSelectProviderRegistry().providerByName(
                'postgres')
            if provider is None:
                return None
            self.source_widget = provider.createDataSourceWidget(
                self.dlg, Qt.WindowType.Widget,
                QgsProviderRegistry.WidgetMode.Embedded)
            self.source_widget.hide()
            self.source_widget.connectionsChanged.connect(
                self.connections_changed)
        return self.source_widget

    def click_connection_button(self, button_name: str,
                                connection_name: str = '') -> None:
        widget = self.connection_widget()
        combo = widget.findChild(QComboBox, 'cmbConnections') \
            if widget is not None else None
        button = widget.findChild(QPushButton, button_name) \
            if widget is not None else None
        if combo is None or button is None:
            show_error(
                self.dlg,
                tr('The QGIS PostgreSQL connection dialog is not available.'))
            return
        widget.refresh()
        if connection_name:
            combo.setCurrentIndex(combo.findText(connection_name))
        button.click()

    def connections_changed(self) -> None:
        combo = self.source_widget.findChild(QComboBox, 'cmbConnections')
        self.fetch_connections(combo.currentText() if combo else None)

    def add_connection(self) -> None:
        self.click_connection_button('btnNew')

    def edit_connection(self) -> None:
        connection_name = self.dlg.connection_cbbx.currentText()
        if connection_name:
            self.click_connection_button('btnEdit', connection_name)

    def delete_connection(self) -> None:
        conn_name = self.dlg.connection_cbbx.currentText()
        if not conn_name:
            return
        question = ask_question(
            self.dlg,
            tr('Should this connection be deleted?'))
        if question:
            postgres_metadata().deleteConnection(conn_name)
            delete_item_from_combo(conn_name, self.dlg.connection_cbbx)

    def connect_server(self) -> None:
        progressbar = create_progress_bar(0, txt=tr('Trying to connect...'),
                                          parent=self.dlg)
        progressbar.open()
        self.fetched_dbs = {}
        current_server = self.dlg.connection_cbbx.currentText()
        self.server_connection = create_connection(current_server) \
            if current_server else None
        if check_connection(self.server_connection):
            progressbar.close()
            self.server_name = current_server
            if self.sessions_dialog is not None:
                self.sessions_dialog.reset_activity()
            self.fetched_dbs = self.dlg.load_server_structure()
        else:
            progressbar.close()
            self.server_connection = None
            self.server_name = ''
            show_error(
                self.dlg,
                tr('Failed to connect.'))

    def reconnect_last(self) -> None:
        connection_name = read_setting('last/connection', '') or ''
        db_name = read_setting('last/database', '') or ''
        if not connection_name or not db_name:
            show_info(self.dlg, tr('No previous connection was recorded.'))
            return
        index = self.dlg.connection_cbbx.findText(connection_name)
        if index == -1:
            show_error(
                self.dlg,
                tr('Connection "{0}" no longer exists.').format(
                    connection_name))
            return
        self.dlg.connection_cbbx.setCurrentIndex(index)
        self.connect_server()
        if not self.server_connection:
            return
        if db_name not in self.fetched_dbs:
            show_error(
                self.dlg,
                tr('Database "{0}" was not found on the server.').format(
                    db_name))
            return
        self.dlg.select_database_item(db_name)
        self.select_operative_database(db_name=db_name)

    def selected_tree_path(self) -> List[str]:
        path = []
        if self.dlg is None:
            return path
        selection = self.dlg.db_obj_treeview.selectionModel()
        selected_items = selection.selectedRows()
        if selected_items and selected_items[0]:
            index = selected_items[0]
            path.append(index.data())
            while index.parent().data():
                index = index.parent()
                path.append(index.data())
        return path

    def select_operative_database(
            self, silent: bool = False, db_name: str = None) -> None:
        self.db = None
        if not db_name:
            path = self.selected_tree_path()
            db_name = path[-1] if path else None
        if self.server_connection and db_name in self.fetched_dbs:
            self.db = connection_for_database(self.server_connection, db_name)
            if check_connection(self.db):
                if not silent:
                    show_info(
                        self.dlg,
                        tr('Successfully selected "{0}" as '
                           'active database.').format(db_name))
                self.main.set_active_db(
                    self.db, self.dlg.connection_cbbx.currentText())
                get_active_db_info(self.main.db, self.dlg.active_db_label)
            else:
                self.db = None
                if not silent:
                    show_error(
                        self.dlg,
                        tr('Selection failed - db user permission error.'))
        elif not silent:
            show_error(
                self.dlg,
                tr('Selection failed - '
                   'connect to correct PostgreSQL server or '
                   'no databases detected in server.'))
        self.dlg.disconnect_btn.setEnabled(
            tr('Not connected.') not in self.dlg.active_db_label.text())

    def sync_active_db(self) -> None:
        self.db = self.main.db
        get_active_db_info(self.main.db, self.dlg.active_db_label)
        self.dlg.disconnect_btn.setEnabled(self.main.db is not None)

    def disconnect_db(self, silent: bool = False):
        if self.main.db:
            self.main.disconnect_db()
        elif not silent:
            show_info(
                self.dlg,
                tr('Already disconnected.'))

    def check_postgis_in_db(self) -> None:
        if not check_connection(self.db):
            show_error(
                self.dlg,
                tr('PostGIS version check failed.\n'
                   'Connect to a PostgreSQL server with PostGIS and try '
                   'again.'))
            return
        simple_pg_ver = make_query(self.db, get_postgis_version_query)
        extended_pg_ver = make_query(
            self.db, get_postgis_version_extended_query)
        if simple_pg_ver and extended_pg_ver:
            show_info(
                self.dlg,
                tr('PostGIS extension was detected, version is: {0}').format(
                    simple_pg_ver[0][0]),
                str(extended_pg_ver[0][0]))
        else:
            show_error(
                self.dlg,
                tr('No PostGIS extension was '
                   'detected in the selected database.'))

    def sessions_connection(self):
        if check_connection(self.server_connection):
            return self.server_connection
        if check_connection(self.main.db):
            return self.main.db
        return None

    def show_sessions(self) -> None:
        if self.sessions_connection() is None:
            show_error(
                self.dlg,
                tr('Connect to a server first.'))
            return
        if self.sessions_dialog is None:
            self.sessions_dialog = SessionsDialog(self.dlg)
            self.sessions_dialog.refresh_requested.connect(
                self.refresh_sessions)
            self.sessions_dialog.cancel_requested.connect(self.cancel_query)
            self.sessions_dialog.terminate_requested.connect(
                self.terminate_session)
            self.sessions_dialog.statements_requested.connect(
                self.refresh_statements)
            self.sessions_dialog.statements_reset_requested.connect(
                self.reset_statements)
        self.refresh_sessions()
        self.sessions_dialog.show()
        self.sessions_dialog.raise_()
        self.sessions_dialog.activateWindow()

    def refresh_sessions(self) -> None:
        connection = self.sessions_connection()
        if connection is None or self.sessions_dialog is None:
            return
        rows = make_query(connection, sessions_query)
        if rows is None:
            self.sessions_dialog.auto_chkbox.setChecked(False)
            show_error(self.sessions_dialog,
                       tr('Reading the sessions failed.'))
            return
        self.sessions_dialog.fill([tuple(row) for row in rows])
        stats = make_query(connection, activity_query)
        if stats is not None:
            self.sessions_dialog.add_activity([tuple(row) for row in stats])

    def cancel_query(self, pid: int) -> None:
        connection = self.sessions_connection()
        if connection is None:
            return
        if make_query(connection, cancel_backend_query(pid)) is None:
            show_error(self.sessions_dialog,
                       tr('Cancelling the query failed.'))
        self.refresh_sessions()

    def terminate_session(self, pid: int) -> None:
        connection = self.sessions_connection()
        if connection is None:
            return
        if not ask_question(
                self.sessions_dialog,
                tr('Terminate session {0}?\n'
                   'Its open transaction will be rolled back.').format(pid)):
            return
        if make_query(connection, terminate_backend_query(pid)) is None:
            show_error(self.sessions_dialog,
                       tr('Terminating the session failed.'))
        self.refresh_sessions()

    def statements_source(self) -> Optional[tuple]:
        dialog = self.sessions_dialog
        connection = self.extensions_connection()
        if not check_connection(connection):
            dialog.show_statements_hint(
                tr('Select a database in the tree or set an active '
                   'database first.'))
            return None
        state = stats_utils.statements_state(connection)
        if state is None:
            dialog.show_statements_hint(
                tr('Reading the query statistics failed. '
                   'The SQL log has the details.'))
            return None
        if not state.ready():
            dialog.show_statements_hint(
                self.statements_hint(state, database_name(connection)))
            return None
        return connection, state

    def statements_hint(self, state, database: str) -> str:
        if not state.loaded:
            return tr('The server does not collect query statistics. '
                      'Add pg_stat_statements to shared_preload_libraries '
                      'in postgresql.conf and restart the server.')
        return tr('pg_stat_statements is not installed in the database '
                  '"{0}". Install it in the extensions window.').format(
            database)

    def refresh_statements(self) -> None:
        source = self.statements_source()
        if source is None:
            return
        connection, state = source
        dialog = self.sessions_dialog
        statements = stats_utils.load_statements(
            connection, state, dialog.statements_database_only())
        if statements is None:
            dialog.show_statements_hint(
                tr('Reading the query statistics failed. '
                   'The SQL log has the details.'))
            return
        dialog.fill_statements(database_name(connection), statements)

    def reset_statements(self) -> None:
        source = self.statements_source()
        if source is None or not ask_question(
                self.sessions_dialog,
                tr('Clear the query statistics of the whole server?')):
            return
        if not stats_utils.reset_statements(*source):
            show_error(
                self.sessions_dialog,
                tr('Clearing the query statistics failed. '
                   'The SQL log has the details.'))
        self.refresh_statements()

    def load_settings(self, dialog: ExtensionsDialog, connection) -> None:
        settings = stats_utils.load_settings(connection)
        if settings is None:
            show_error(dialog, tr('Reading the server settings failed.'))
            return
        dialog.fill_settings(settings)

    def show_roles(self) -> None:
        connection = self.sessions_connection()
        if connection is None:
            show_error(
                self.dlg,
                tr('Connect to a server first.'))
            return
        dialog = RolesDialog(
            self.server_name or self.main.connection_name or '', self.dlg)
        dialog.add_requested.connect(
            partial(self.add_role, dialog, connection))
        dialog.edit_requested.connect(
            partial(self.edit_role, dialog, connection))
        dialog.remove_requested.connect(
            partial(self.remove_role, dialog, connection))
        dialog.privileges_requested.connect(
            partial(self.show_role_privileges, dialog, connection))
        self.load_roles(dialog, connection)
        dialog.exec()

    def load_roles(self, dialog: RolesDialog, connection) -> list:
        roles = role_utils.load_roles(connection)
        if roles is None:
            show_error(dialog, tr('Reading the roles failed.'))
            return []
        dialog.fill(roles)
        return roles

    def add_role(self, dialog: RolesDialog, connection) -> None:
        names = [role.name for role in self.load_roles(dialog, connection)]
        role_dialog = RoleDialog(names, names, parent=dialog)
        if role_dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not role_utils.create_role(
                connection, role_dialog.role(), role_dialog.password()):
            show_error(dialog, tr('Adding the role failed. '
                                  'The SQL log has the details.'))
        self.load_roles(dialog, connection)

    def edit_role(self, dialog: RolesDialog, connection, name: str) -> None:
        roles = self.load_roles(dialog, connection)
        current = next((role for role in roles if role.name == name), None)
        if current is None:
            return
        names = [role.name for role in roles if role.name != name]
        role_dialog = RoleDialog(names, names, current, dialog)
        if role_dialog.exec() != QDialog.DialogCode.Accepted:
            return
        password = role_dialog.password()
        if not role_utils.alter_role(
                connection, current, role_dialog.role(), password):
            show_error(dialog, tr('Changing the role failed. '
                                  'The SQL log has the details.'))
        elif current.current and password:
            show_info(dialog, tr(
                'The password of the role this connection uses was '
                'changed. Update the password saved in the QGIS '
                'connection.'))
        self.load_roles(dialog, connection)

    def remove_role(self, dialog: RolesDialog, connection,
                    name: str) -> None:
        if not name:
            return
        dependencies = role_utils.role_dependencies(connection, name)
        if dependencies is None:
            show_error(dialog, tr('Reading the objects of the role failed.'))
            return
        if dependencies:
            if not self.reassign_role_objects(
                    dialog, connection, name, dependencies):
                return
        elif not ask_question(
                dialog, tr('Remove the role "{0}"?').format(name)):
            return
        if not role_utils.drop_role(connection, name):
            show_error(dialog, tr('Removing the role failed. '
                                  'The SQL log has the details.'))
        self.load_roles(dialog, connection)

    def reassign_role_objects(self, dialog: RolesDialog, connection,
                              name: str, dependencies: list) -> bool:
        roles = self.load_roles(dialog, connection)
        owners = [role.name for role in roles if role.name != name]
        current = [role.name for role in roles
                   if role.current and role.name != name]
        places = ', '.join(
            '{0} ({1})'.format(database or tr('shared objects'), count)
            for database, count in dependencies)
        new_owner, accepted = QInputDialog.getItem(
            dialog, plugin_name,
            tr('The role "{0}" owns objects or has privileges in: {1}.\n'
               'Before it can be removed its objects need a new owner.\n'
               'New owner:').format(name, places),
            owners, owners.index(current[0]) if current else 0, False)
        if not accepted or not new_owner:
            return False
        if not ask_question(
                dialog,
                tr('Give every object of "{0}" to "{1}", revoke its '
                   'privileges and remove the role?\n'
                   'This cannot be undone.').format(name, new_owner)):
            return False
        databases = [database for database, _ in dependencies if database] \
            or [database_name(connection)]
        failed = [
            database for database in databases
            if not role_utils.release_role(
                connection_for_database(connection, database),
                name, new_owner)]
        if failed:
            show_error(dialog, tr(
                'Changing the owner failed in: {0}. '
                'The SQL log has the details.').format(', '.join(failed)))
        return not failed

    def show_role_privileges(self, dialog: RolesDialog, connection,
                             name: str) -> None:
        if not name:
            return
        rows = make_query(connection, get_dbs_query)
        if rows is None:
            show_error(dialog, tr('Reading the privileges failed. '
                                  'The SQL log has the details.'))
            return
        privileges_dialog = RolePrivilegesDialog(
            name, [row[0] for row in rows], database_name(connection),
            dialog)
        privileges_dialog.load_requested.connect(
            partial(self.load_role_privileges, privileges_dialog, connection))
        privileges_dialog.revoke_requested.connect(partial(
            self.revoke_role_privileges, privileges_dialog, connection))
        self.load_role_privileges(privileges_dialog, connection)
        privileges_dialog.exec()

    def load_role_privileges(self, dialog: RolePrivilegesDialog,
                             connection) -> None:
        privileges = role_utils.role_privileges(
            connection_for_database(connection, dialog.database()),
            dialog.role, dialog.with_groups())
        if privileges is None:
            show_error(dialog, tr('Reading the privileges failed. '
                                  'The SQL log has the details.'))
        dialog.fill(privileges or [])

    def revoke_role_privileges(self, dialog: RolePrivilegesDialog,
                               connection, privileges: list) -> None:
        if not privileges or not ask_question(
                dialog,
                tr('Revoke the privileges on {0} selected objects?\n'
                   'Revoking from a group takes them away from all its '
                   'members.').format(len(privileges))):
            return
        if not role_utils.revoke_privileges(
                connection_for_database(connection, dialog.database()),
                privileges):
            show_error(dialog, tr('Revoking the privileges failed. '
                                  'The SQL log has the details.'))
        self.load_role_privileges(dialog, connection)

    def extensions_connection(self):
        path = self.selected_tree_path()
        if self.server_connection and path and path[-1] in self.fetched_dbs:
            return connection_for_database(self.server_connection, path[-1])
        return self.main.db

    def show_extensions(self) -> None:
        connection = self.extensions_connection()
        if not check_connection(connection):
            show_error(
                self.dlg,
                tr('Select a database in the tree or set an active '
                   'database first.'))
            return
        dialog = ExtensionsDialog(database_name(connection), self.dlg)
        dialog.install_requested.connect(partial(
            self.change_extension, dialog, connection, create_extension,
            tr('Installing the extension failed. '
               'The SQL log has the details.')))
        dialog.update_requested.connect(partial(
            self.change_extension, dialog, connection, update_extension,
            tr('Updating the extension failed. '
               'The SQL log has the details.')))
        dialog.remove_requested.connect(
            partial(self.remove_extension, dialog, connection))
        self.load_extensions(dialog, connection)
        self.load_settings(dialog, connection)
        dialog.exec()

    def load_extensions(self, dialog: ExtensionsDialog, connection) -> None:
        rows = make_query(connection, extensions_query)
        if rows is None:
            show_error(dialog, tr('Reading the extensions failed.'))
            return
        dialog.fill([tuple(row) for row in rows])

    def change_extension(self, dialog: ExtensionsDialog, connection,
                         operation, error: str, name: str) -> None:
        if not name:
            return
        if not operation(connection, name):
            show_error(dialog, error)
        self.load_extensions(dialog, connection)

    def remove_extension(self, dialog: ExtensionsDialog, connection,
                         name: str) -> None:
        if not name or not ask_question(
                dialog,
                tr('Remove the extension "{0}" from this database?\n'
                   'Its functions and types will be gone.').format(name)):
            return
        self.change_extension(
            dialog, connection, drop_extension,
            tr('Removing the extension failed, most likely because other '
               'objects depend on it. The SQL log has the details.'), name)

    def add_db_object(self) -> None:
        path = self.selected_tree_path()
        if not check_connection(self.server_connection):
            return
        add_dialog = DBManagerAdd_UI(self)
        if path:
            add_dialog.setup_dialog(
                tr('Enter a name for the new schema'),
                tr('Schema name...')
            )
            add_dialog.run_dialog(
                self.save_schema, self.get_schema_list(path[-1]))
        else:
            add_dialog.setup_dialog(
                tr('Enter a name for the new database'),
                tr('Database name...')
            )
            add_dialog.run_dialog(self.save_database, self.get_db_list())

    def edit_db_object(self) -> None:
        path = self.selected_tree_path()
        if not check_connection(self.server_connection) or not path:
            return
        self.old_name = path[0]
        add_dialog = DBManagerAdd_UI(self)
        if len(path) == 2:
            add_dialog.setup_dialog(
                tr('Enter a name for schema'),
                tr('Schema name...')
            )
            add_dialog.run_dialog(
                self.rename_schema, self.get_schema_list(path[-1]))
        elif len(path) == 1:
            add_dialog.setup_dialog(
                tr('Enter a name for database'),
                tr('Database name...')
            )
            response = ask_question(
                self.dlg,
                tr('Rename database disconnects from her all active users.\n'
                   'Do you want to continue?'))
            if response:
                add_dialog.run_dialog(self.rename_database, self.get_db_list())

    def remove_db_object(self) -> None:
        path = self.selected_tree_path()
        if not check_connection(self.server_connection) or not path:
            return
        self.old_name = path[0]
        if len(path) == 2:
            response = ask_question(
                self.dlg,
                tr('Deletion of the "%s" schema is irreversible.\n'
                   'Do you want to continue?') % self.old_name)
            if response:
                self.remove_schema()
        elif len(path) == 1:
            response = ask_question(
                self.dlg,
                tr('Deletion of the "%s" database is irreversible.\n'
                   'Do you want to continue?') % self.old_name)
            if response:
                self.remove_database()

    def get_db_list(self) -> List[str]:
        rows = make_query(self.server_connection, get_dbs_query)
        return [row[0] for row in rows] if rows else []

    def get_schema_list(self, db_name: str) -> List[str]:
        return get_schema_names(
            connection_for_database(self.server_connection, db_name))

    def save_database(self, db_name: str) -> None:
        if create_db(self.server_connection, db_name) \
                and db_name in self.get_db_list():
            show_info(
                self.dlg,
                tr('Successfully added "%s".') % db_name)
            self.connect_server()
            self.select_operative_database(True, db_name)
        else:
            show_error(
                self.dlg,
                tr('An error occurred while adding a database.'))

    def save_schema(self, schema_name: str) -> None:
        self.select_operative_database(True)
        if self.db and create_schema(self.db, schema_name) \
                and schema_name in get_schema_names(self.db):
            show_info(
                self.dlg,
                tr('Successfully added "%s".') % schema_name)
            self.connect_server()
            self.main.refresh_algorithms()
        else:
            show_error(
                self.dlg,
                tr('An error occurred while adding a schema.'))

    def rename_database(self, db_name: str) -> None:
        if self.main.db and self.main.connection_name and \
                self.old_name in self.fetched_dbs:
            self.disconnect_db(True)
        if alter_db(self.server_connection, self.old_name, db_name) \
                and db_name in self.get_db_list():
            show_info(
                self.dlg,
                tr('Successfully renamed "{0}" to "{1}".').format(
                    self.old_name, db_name))
            self.connect_server()
            self.select_operative_database(True, db_name)
        else:
            show_error(
                self.dlg,
                tr('An error occurred while renaming the database.'))

    def rename_schema(self, schema_name: str) -> None:
        self.select_operative_database(True)
        if self.db and alter_schema(self.db, self.old_name, schema_name) \
                and schema_name in get_schema_names(self.db):
            show_info(
                self.dlg,
                tr('Successfully renamed "{0}" to "{1}".').format(
                    self.old_name, schema_name))
            self.connect_server()
            self.main.refresh_algorithms()
        else:
            show_error(
                self.dlg,
                tr('An error occurred while renaming the schema.'))

    def remove_database(self) -> None:
        self.disconnect_db(True)
        if remove_db(self.server_connection, self.old_name) \
                and self.old_name not in self.get_db_list():
            show_info(
                self.dlg,
                tr('Successfully removed "%s" database.') % self.old_name)
            self.connect_server()
        else:
            show_error(
                self.dlg,
                tr('An error occurred while removing the database.'))

    def remove_schema(self) -> None:
        self.select_operative_database(True)
        if self.db and remove_schema(self.db, self.old_name) \
                and self.old_name not in get_schema_names(self.db):
            show_info(
                self.dlg,
                tr('Successfully removed "%s" schema.') % self.old_name)
            self.connect_server()
            self.main.refresh_algorithms()
        else:
            show_error(
                self.dlg,
                tr('An error occurred while removing the schema.'))
