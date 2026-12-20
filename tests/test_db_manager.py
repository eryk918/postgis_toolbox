# -*- coding: utf-8 -*-
import math
import unittest
from unittest import mock

from qgis.PyQt.QtWidgets import QComboBox, QPushButton

import support

DATABASES = ('toolbox_test_db_a', 'toolbox_test_db_b')
EXTENSION = 'pg_trgm'


class DBManagerSqlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_utils = support.plugin_module('DBManager.db_utils.db_utils')
        cls.chart = support.plugin_module('DBManager.UI.activity_chart')

    def test_backend_queries(self):
        self.assertEqual(
            self.db_utils.cancel_backend_query(5),
            'SELECT pg_cancel_backend(5);')
        self.assertEqual(
            self.db_utils.terminate_backend_query('7'),
            'SELECT pg_terminate_backend(7);')
        with self.assertRaises(ValueError):
            self.db_utils.cancel_backend_query('1; DROP TABLE x')
        self.assertIn(
            "datname = 'o''k'", self.db_utils.terminate_users_query("o'k"))

    def test_compact_number(self):
        cases = [
            ((0,), '0'), ((999,), '999'), ((0.5,), '0.5'), ((1500,), '1.5k'),
            ((25000, '/s'), '25k/s'), ((3000000,), '3.0M'),
            ((1536, 'B/s'), '1.5 kB/s'), ((12, 'B/s'), '12 B/s')]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                self.assertEqual(
                    self.chart.compact_number(*arguments), expected)

    def test_nice_maximum(self):
        cases = {0: 1.0, -5: 1.0, 7: 10, 12: 20, 45: 50, 100: 100, 0.3: 0.5}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertAlmostEqual(
                    self.chart.nice_maximum(value), expected)
        self.assertTrue(math.isnan(self.chart.nice_maximum(float('nan'))))

    def test_database_without_postgis(self):
        with mock.patch.object(
                self.db_utils, 'connection_for_database',
                return_value=None), mock.patch.object(
                self.db_utils, 'make_query', side_effect=[[], None]) as query:
            self.assertFalse(self.db_utils.create_db(None, 'fresh'))
        self.assertEqual(query.call_count, 2)

    def test_activity_chart(self):
        chart = self.chart.ActivityChart()
        chart.setup('Sessions', [('active', '#2ea043'), ('idle', '#6d97c4')],
                    '/s', 'Collecting data...')
        chart.resize(320, 200)
        self.assertEqual(
            chart.legend_items(),
            [('active', '#2ea043'), ('idle', '#6d97c4')])
        self.assertFalse(chart.grab().isNull())
        chart.set_samples([[1, 2000]], 1)
        self.assertEqual(chart.capacity, 2)
        self.assertFalse(chart.grab().isNull())
        chart.set_samples([[1, 2000], [3, 0], [0, 0]], 120)
        self.assertEqual(
            chart.legend_items(),
            [('active 0/s', '#2ea043'), ('idle 0/s', '#6d97c4')])
        self.assertFalse(chart.grab().isNull())
        chart.resize(20, 20)
        self.assertFalse(chart.grab().isNull())


class DBManagerDatabaseTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_manager'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db_utils = support.plugin_module('DBManager.db_utils.db_utils')
        cls.database = cls.utils.database_name(cls.connection)

    def database_names(self) -> list:
        return [row[0] for row in self.utils.make_query(
            self.connection, self.db_utils.get_dbs_query)]

    def test_information_queries(self):
        version = self.utils.make_query(
            self.connection, self.db_utils.get_postgis_version_query)
        self.assertRegex(version[0][0], r'^\d+\.\d+')
        extended = self.utils.make_query(
            self.connection, self.db_utils.get_postgis_version_extended_query)
        self.assertIn('POSTGIS=', extended[0][0])
        self.assertIn(self.database, self.database_names())
        server = self.utils.make_query(
            self.connection, self.db_utils.server_version_query)
        self.assertTrue(server[0][0].startswith('PostgreSQL'))
        size, extensions = self.utils.make_query(
            self.connection, self.db_utils.database_info_query)[0]
        self.assertTrue(size)
        self.assertIn('postgis', extensions)

    def test_sessions_query(self):
        rows = self.utils.make_query(
            self.connection, self.db_utils.sessions_query)
        self.assertTrue(rows)
        self.assertEqual({len(row) for row in rows}, {11})
        own = [row for row in rows if row[10]]
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0][2], self.database)
        self.assertEqual(own[0][5], 'active')
        self.assertIn('pg_stat_activity', own[0][9])

    def test_activity_query(self):
        rows = self.utils.make_query(
            self.connection, self.db_utils.activity_query)
        self.assertEqual({len(row) for row in rows}, {12})
        self.assertIn(self.database, [row[0] for row in rows])
        for value in rows[0][1:]:
            self.assertIsInstance(value, float)

    def test_backend_queries_run(self):
        for query in (self.db_utils.cancel_backend_query(2147483000),
                      self.db_utils.terminate_backend_query(2147483000)):
            self.assertEqual(
                self.utils.make_query(self.connection, query), [[False]])

    def test_schemas(self):
        first, second = f'{self.SCHEMA}_first', f'{self.SCHEMA}_second'
        self.execute(f'''
            DROP SCHEMA IF EXISTS {first} CASCADE;
            DROP SCHEMA IF EXISTS {second} CASCADE;
        ''')
        self.assertTrue(self.db_utils.create_schema(self.connection, first))
        self.assertTrue(self.db_utils.create_schema(self.connection, first))
        self.assertIn(first, self.utils.get_schema_names(self.connection))
        self.assertFalse(
            self.db_utils.alter_schema(self.connection, first, self.SCHEMA))
        self.assertTrue(
            self.db_utils.alter_schema(self.connection, first, second))
        names = self.utils.get_schema_names(self.connection)
        self.assertNotIn(first, names)
        self.assertIn(second, names)
        self.connection.executeSql(f'CREATE TABLE {second}.kept (id integer)')
        self.assertTrue(self.db_utils.remove_schema(self.connection, second))
        self.assertNotIn(second, self.utils.get_schema_names(self.connection))
        self.assertTrue(self.db_utils.remove_schema(self.connection, second))

    def test_databases(self):
        first, second = DATABASES
        for name in DATABASES:
            self.connection.executeSql(f'DROP DATABASE IF EXISTS {name}')
        try:
            self.assertTrue(self.db_utils.create_db(self.connection, first))
            self.assertIn(first, self.database_names())
            created = self.utils.connection_for_database(
                self.connection, first)
            self.assertTrue(self.utils.make_query(
                created, self.db_utils.get_postgis_version_query))
            self.assertFalse(self.db_utils.create_db(self.connection, first))
            self.assertTrue(
                self.db_utils.alter_db(self.connection, first, second))
            names = self.database_names()
            self.assertNotIn(first, names)
            self.assertIn(second, names)
            self.assertFalse(
                self.db_utils.alter_db(self.connection, first, second))
            self.assertTrue(self.db_utils.remove_db(self.connection, second))
            self.assertNotIn(second, self.database_names())
        finally:
            for name in DATABASES:
                self.connection.executeSql(f'DROP DATABASE IF EXISTS {name}')

    def test_maintenance_connection(self):
        self.assertIs(
            self.db_utils.maintenance_connection(self.connection, 'other'),
            self.connection)
        maintenance = self.db_utils.maintenance_connection(
            self.connection, self.database)
        self.assertEqual(self.utils.database_name(maintenance), 'postgres')

    def test_extensions(self):
        rows = self.utils.make_query(
            self.connection, self.db_utils.extensions_query)
        self.assertEqual({len(row) for row in rows}, {4})
        extensions = {row[0]: row for row in rows}
        self.assertTrue(extensions['postgis'][1])
        self.assertEqual(
            [bool(row[1]) for row in rows],
            sorted([bool(row[1]) for row in rows], reverse=True))
        if EXTENSION not in extensions:
            self.skipTest(f'{EXTENSION} is not available on the server')
        if extensions[EXTENSION][1]:
            self.skipTest(f'{EXTENSION} is already installed')
        try:
            self.assertTrue(
                self.db_utils.create_extension(self.connection, EXTENSION))
            installed = {row[0]: row[1] for row in self.utils.make_query(
                self.connection, self.db_utils.extensions_query)}
            self.assertTrue(installed[EXTENSION])
            self.assertTrue(
                self.db_utils.update_extension(self.connection, EXTENSION))
            self.assertTrue(
                self.db_utils.drop_extension(self.connection, EXTENSION))
            self.assertFalse(
                self.db_utils.drop_extension(self.connection, EXTENSION))
        finally:
            self.connection.executeSql(
                f'DROP EXTENSION IF EXISTS {EXTENSION}')
        self.assertFalse(self.db_utils.create_extension(
            self.connection, 'toolbox_missing_extension'))


class DBManagerToolTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_manager_tool'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.module = support.plugin_module('DBManager.DBManager')
        cls.menu = support.plugin_module('DBManager.UI.db_manager_menu')
        cls.db_utils = support.plugin_module('DBManager.db_utils.db_utils')
        cls.database = cls.utils.database_name(cls.connection)

    def setUp(self):
        support.plugin.db = self.connection
        support.plugin.connection_name = support.CONNECTION_NAME
        self.manager = self.module.DBManager(support.plugin)
        self.open_dialog()

    def tearDown(self):
        if self.manager.sessions_dialog is not None:
            self.manager.sessions_dialog.close()
        self.manager.dlg.close()
        support.plugin.db = self.connection
        support.plugin.connection_name = support.CONNECTION_NAME

    def open_dialog(self) -> None:
        self.manager.dlg = self.menu.DBManagerMenu_UI(self.manager)
        self.manager.dlg.setup_dialog()
        self.manager.fetch_connections()

    def top_items(self) -> list:
        tree = self.manager.dlg.db_obj_treeview
        return [tree.topLevelItem(index).text(0)
                for index in range(tree.topLevelItemCount())]

    def select_path(self, *path) -> None:
        dialog = self.manager.dlg
        for item in dialog.tree_items():
            if dialog.item_path(item) == path:
                dialog.db_obj_treeview.setCurrentItem(item)
                return
        self.fail(f'{path} is not in the tree')

    def test_connections_list(self):
        combo = self.manager.dlg.connection_cbbx
        self.assertEqual(combo.currentText(), support.CONNECTION_NAME)
        self.assertTrue(self.manager.dlg.disconnect_btn.isEnabled())
        self.assertIn(self.database, self.manager.dlg.active_db_label.text())

    def test_connect_server(self):
        self.manager.connect_server()
        self.assertEqual(self.manager.server_name, support.CONNECTION_NAME)
        self.assertIn('points', self.manager.fetched_dbs[
            self.database][self.SCHEMA])
        self.assertIn(self.database, self.top_items())
        info = self.manager.dlg.server_info_label.text()
        self.assertTrue(info.startswith('PostgreSQL'))
        self.assertIn(str(len(self.manager.fetched_dbs)), info)
        self.assertIn('postgis', self.manager.dlg.tooltips[self.database])
        self.assertEqual(self.manager.get_schema_list(self.database).count(
            self.SCHEMA), 1)
        self.assertIn(self.database, self.manager.get_db_list())

    def test_connect_server_failure(self):
        self.manager.dlg.connection_cbbx.clear()
        with support.Messages() as messages:
            self.manager.connect_server()
        self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(self.manager.server_connection)
        self.assertEqual(self.manager.fetched_dbs, {})

    def test_tree_filter_and_state(self):
        self.manager.connect_server()
        dialog = self.manager.dlg
        dialog.filter_lineedit.setValue('polygons')
        visible = [dialog.item_path(item) for item in dialog.tree_items()
                   if not item.isHidden()]
        self.assertIn((self.database, self.SCHEMA, 'polygons'), visible)
        self.assertNotIn((self.database, self.SCHEMA, 'points'), visible)
        self.select_path(self.database, self.SCHEMA)
        state = dialog.tree_state()
        self.assertEqual(state['filter'], 'polygons')
        self.assertEqual(state['selected'], (self.database, self.SCHEMA))
        self.manager.tree_state = state
        self.manager.dlg.close()
        self.open_dialog()
        self.utils.clear_sql_log()
        self.manager.restore_server()
        self.assertEqual(
            [entry['sql'] for entry in self.utils.sql_log], ['SELECT 1;'])
        self.assertEqual(self.manager.dlg.tree_state(), state)
        self.assertEqual(
            self.manager.selected_tree_path(), [self.SCHEMA, self.database])

    def test_restore_server_loads_active_database(self):
        self.manager.restore_server()
        self.assertEqual(self.manager.server_name, support.CONNECTION_NAME)
        self.assertEqual(self.manager.selected_tree_path(), [self.database])

    def test_restore_server_without_active_database(self):
        support.plugin.db = None
        self.manager.restore_server()
        self.assertIsNone(self.manager.server_connection)
        self.assertEqual(self.top_items(), [])

    def test_select_operative_database(self):
        self.manager.connect_server()
        support.plugin.db = None
        with support.Messages() as messages:
            self.manager.select_operative_database()
        self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(support.plugin.db)
        self.manager.dlg.select_database_item(self.database)
        with support.Messages() as messages:
            self.manager.select_operative_database()
        self.assertEqual(messages.errors(), [])
        self.assertEqual(len(messages.shown), 1)
        self.assertEqual(
            self.utils.database_name(support.plugin.db), self.database)
        self.assertEqual(
            support.plugin.connection_name, support.CONNECTION_NAME)
        self.assertTrue(self.manager.dlg.disconnect_btn.isEnabled())
        with support.Messages() as messages:
            self.manager.select_operative_database(True, 'postgres')
        self.assertEqual(messages.shown, [])
        self.assertEqual(
            self.utils.database_name(support.plugin.db), 'postgres')

    def test_disconnect(self):
        self.manager.disconnect_db()
        self.assertIsNone(support.plugin.db)
        self.manager.sync_active_db()
        self.assertFalse(self.manager.dlg.disconnect_btn.isEnabled())
        with support.Messages() as messages:
            self.manager.disconnect_db()
            self.manager.disconnect_db(True)
        self.assertEqual(len(messages.shown), 1)

    def test_reconnect_last(self):
        self.utils.save_setting('last/connection', '')
        self.utils.save_setting('last/database', '')
        with support.Messages() as messages:
            self.manager.reconnect_last()
        self.assertEqual(len(messages.shown), 1)
        self.utils.save_setting('last/connection', 'toolbox_missing')
        self.utils.save_setting('last/database', self.database)
        with support.Messages() as messages:
            self.manager.reconnect_last()
        self.assertEqual(len(messages.errors()), 1)
        self.utils.save_setting('last/connection', support.CONNECTION_NAME)
        self.utils.save_setting('last/database', 'toolbox_missing_database')
        with support.Messages() as messages:
            self.manager.reconnect_last()
        self.assertEqual(len(messages.errors()), 1)
        self.utils.save_setting('last/database', self.database)
        support.plugin.db = None
        with support.Messages() as messages:
            self.manager.reconnect_last()
        self.assertEqual(messages.errors(), [])
        self.assertEqual(
            self.utils.database_name(support.plugin.db), self.database)
        self.assertEqual(self.manager.selected_tree_path(), [self.database])

    def test_check_postgis(self):
        with support.Messages() as messages:
            self.manager.check_postgis_in_db()
        self.assertEqual(messages.errors(), [])
        self.assertIn('POSTGIS=', messages.shown[0][2])
        self.manager.db = None
        with support.Messages() as messages:
            self.manager.check_postgis_in_db()
        self.assertEqual(len(messages.errors()), 1)

    def test_schema_operations(self):
        first, second = f'{self.SCHEMA}_first', f'{self.SCHEMA}_second'
        self.execute(f'''
            DROP SCHEMA IF EXISTS {first} CASCADE;
            DROP SCHEMA IF EXISTS {second} CASCADE;
        ''')
        self.manager.connect_server()
        refreshed = support.plugin.refreshed
        self.manager.dlg.select_database_item(self.database)
        with support.Messages() as messages:
            self.manager.save_schema(first)
        self.assertEqual(messages.errors(), [])
        self.assertIn(first, self.manager.fetched_dbs[self.database])
        self.assertEqual(support.plugin.refreshed, refreshed + 1)
        self.select_path(self.database, first)
        self.manager.old_name = first
        with support.Messages() as messages:
            self.manager.rename_schema(second)
        self.assertEqual(messages.errors(), [])
        self.assertIn(second, self.manager.fetched_dbs[self.database])
        self.assertNotIn(first, self.manager.fetched_dbs[self.database])
        self.select_path(self.database, second)
        self.manager.old_name = second
        with support.Messages() as messages:
            self.manager.remove_schema()
        self.assertEqual(messages.errors(), [])
        self.assertNotIn(second, self.manager.fetched_dbs[self.database])
        self.assertEqual(support.plugin.refreshed, refreshed + 3)

    def test_schema_operation_without_selection(self):
        self.manager.connect_server()
        with support.Messages() as messages:
            self.manager.save_schema(f'{self.SCHEMA}_none')
        self.assertEqual(len(messages.errors()), 1)
        self.assertNotIn(
            f'{self.SCHEMA}_none',
            self.utils.get_schema_names(self.connection))

    def test_sessions(self):
        with support.Messages() as messages:
            self.manager.show_sessions()
        self.assertEqual(messages.shown, [])
        dialog = self.manager.sessions_dialog
        dialog.timer.stop()
        self.assertGreater(dialog.sessions_table.rowCount(), 0)
        self.assertEqual(len(dialog.activity), 1)
        self.manager.refresh_sessions()
        self.assertEqual(len(dialog.activity), 2)
        self.assertIn(self.database, [
            dialog.scope_cbbx.itemText(index)
            for index in range(dialog.scope_cbbx.count())])
        own = [session[0] for session in dialog.sessions if session[10]]
        self.assertEqual(len(own), 1)
        dialog.select_pid(own[0])
        self.assertFalse(dialog.cancel_btn.isEnabled())
        self.assertFalse(dialog.terminate_btn.isEnabled())
        with support.Messages(False) as messages:
            self.manager.cancel_query(2147483000)
            self.manager.terminate_session(2147483000)
        self.assertEqual(messages.errors(), [])
        self.assertEqual(len(messages.questions()), 1)

    def test_sessions_errors(self):
        with support.Messages():
            self.manager.show_sessions()
        dialog = self.manager.sessions_dialog
        dialog.timer.stop()
        dialog.auto_chkbox.setChecked(True)
        with mock.patch.object(self.module, 'make_query', return_value=None):
            with support.Messages() as messages:
                self.manager.refresh_sessions()
                self.assertFalse(dialog.auto_chkbox.isChecked())
                self.manager.cancel_query(2147483000)
                self.manager.terminate_session(2147483000)
        self.assertEqual(len(messages.errors()), 5)
        self.assertEqual(len(messages.questions()), 1)
        support.plugin.db = None
        self.manager.server_connection = None
        with support.Messages() as messages:
            self.manager.refresh_sessions()
            self.manager.cancel_query(2147483000)
            self.manager.terminate_session(2147483000)
        self.assertEqual(messages.shown, [])

    def test_sessions_need_a_connection(self):
        support.plugin.db = None
        with support.Messages() as messages:
            self.manager.show_sessions()
        self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(self.manager.sessions_dialog)

    def test_extensions(self):
        extensions = support.plugin_module('DBManager.UI.extensions_dialog')
        self.assertIs(self.manager.extensions_connection(), self.connection)
        dialog = extensions.ExtensionsDialog(self.database, self.manager.dlg)
        with support.Messages() as messages:
            self.manager.load_extensions(dialog, self.connection)
        self.assertEqual(messages.shown, [])
        names = [dialog.extensions_table.item(row, 0).text()
                 for row in range(dialog.extensions_table.rowCount())]
        self.assertIn('postgis', names)
        with support.Messages(False) as messages:
            self.manager.change_extension(
                dialog, self.connection, self.db_utils.create_extension,
                'failed', 'toolbox_missing_extension')
            self.manager.change_extension(
                dialog, self.connection, self.db_utils.create_extension,
                'failed', '')
            self.manager.remove_extension(dialog, self.connection, 'postgis')
        self.assertEqual(messages.errors(), ['failed'])
        self.assertEqual(len(messages.questions()), 1)
        self.manager.connect_server()
        self.manager.dlg.select_database_item('postgres')
        self.assertEqual(
            self.utils.database_name(self.manager.extensions_connection()),
            'postgres')

    def test_extensions_window(self):
        seen = []

        def run(dialog) -> int:
            table = dialog.extensions_table
            seen.append([table.item(row, 0).text()
                         for row in range(table.rowCount())])
            dialog.install_requested.emit('toolbox_missing_extension')
            dialog.update_requested.emit('toolbox_missing_extension')
            dialog.remove_requested.emit('postgis')
            return 0

        with mock.patch.object(self.module.ExtensionsDialog, 'exec', run):
            with support.Messages(False) as messages:
                self.manager.show_extensions()
            self.assertIn('postgis', seen[0])
            self.assertEqual(len(messages.errors()), 2)
            self.assertEqual(len(messages.questions()), 1)
            support.plugin.db = None
            with support.Messages() as messages:
                self.manager.show_extensions()
            self.assertEqual(len(messages.errors()), 1)
            self.assertEqual(len(seen), 1)
            with mock.patch.object(
                    self.module, 'make_query', return_value=None):
                with support.Messages() as messages:
                    self.manager.load_extensions(None, self.connection)
            self.assertEqual(len(messages.errors()), 1)

    def test_window(self):
        with mock.patch.object(
                self.menu.DBManagerMenu_UI, 'exec', return_value=0) as shown:
            self.manager.run()
            dialog = self.manager.dlg
            self.assertTrue(dialog.isVisible())
            self.assertEqual(
                self.manager.tree_state['selected'], (self.database,))
            self.manager.run()
        shown.assert_called_once_with()
        self.assertIs(self.manager.dlg, dialog)
        self.assertEqual(self.manager.server_name, support.CONNECTION_NAME)

    def test_connection_buttons(self):
        with mock.patch.object(self.module.QPushButton, 'click') as click:
            with support.Messages() as messages:
                self.manager.add_connection()
                self.assertEqual(click.call_count, 1)
                self.manager.edit_connection()
                self.assertEqual(click.call_count, 2)
                combo = self.manager.connection_widget().findChild(
                    QComboBox, 'cmbConnections')
                self.assertEqual(
                    combo.currentText(), support.CONNECTION_NAME)
                self.assertEqual(messages.shown, [])
                self.manager.click_connection_button('btnMissing')
                self.manager.dlg.connection_cbbx.clear()
                self.manager.edit_connection()
                self.manager.delete_connection()
                with mock.patch.object(
                        self.manager, 'connection_widget',
                        return_value=None):
                    self.manager.add_connection()
        self.assertEqual(click.call_count, 2)
        self.assertEqual(len(messages.errors()), 2)
        self.assertEqual(messages.questions(), [])

    def name_dialog(self, name: str):
        return mock.patch.object(
            self.module.DBManagerAdd_UI, 'run_dialog',
            lambda dialog, function, existing: function(name))

    def test_tree_actions_need_a_server(self):
        with mock.patch.object(
                self.module.DBManagerAdd_UI, 'run_dialog') as asked:
            with support.Messages() as messages:
                self.manager.add_db_object()
                self.manager.edit_db_object()
                self.manager.remove_db_object()
                self.manager.connect_server()
                self.manager.dlg.db_obj_treeview.clearSelection()
                self.manager.edit_db_object()
                self.manager.remove_db_object()
        asked.assert_not_called()
        self.assertEqual(messages.shown, [])

    def test_schema_actions_from_the_tree(self):
        first, second = f'{self.SCHEMA}_tree', f'{self.SCHEMA}_tree_b'
        self.execute(f'''
            DROP SCHEMA IF EXISTS {first} CASCADE;
            DROP SCHEMA IF EXISTS {second} CASCADE;
        ''')
        self.manager.connect_server()
        self.manager.dlg.select_database_item(self.database)
        with self.name_dialog(first), support.Messages() as messages:
            self.manager.add_db_object()
        self.assertEqual(messages.errors(), [])
        self.assertIn(first, self.manager.fetched_dbs[self.database])
        self.select_path(self.database, first)
        with self.name_dialog(second), support.Messages() as messages:
            self.manager.edit_db_object()
        self.assertEqual(messages.errors(), [])
        self.assertEqual(messages.questions(), [])
        self.assertIn(second, self.manager.fetched_dbs[self.database])
        self.select_path(self.database, second)
        with support.Messages(False) as messages:
            self.manager.remove_db_object()
        self.assertEqual(len(messages.shown), 1)
        self.assertIn(second, self.utils.get_schema_names(self.connection))
        with support.Messages() as messages:
            self.manager.remove_db_object()
        self.assertEqual(messages.errors(), [])
        self.assertNotIn(second, self.utils.get_schema_names(self.connection))
        self.select_path(self.database, self.SCHEMA)
        self.manager.old_name = 'toolbox_test_missing_schema'
        with support.Messages() as messages:
            self.manager.rename_schema(f'{self.SCHEMA}_renamed')
        self.assertEqual(len(messages.errors()), 1)

    def drop_databases(self, *names) -> None:
        for name in names:
            self.connection.executeSql(
                f'DROP DATABASE IF EXISTS {name} WITH (FORCE)')

    def test_database_actions_from_the_tree(self):
        first, second = 'toolbox_test_db_tree', 'toolbox_test_db_tree_b'
        self.drop_databases(first, second)
        self.addCleanup(self.drop_databases, first, second)
        self.manager.connect_server()
        self.manager.dlg.db_obj_treeview.clearSelection()
        with self.name_dialog(first), support.Messages() as messages:
            self.manager.add_db_object()
        self.assertEqual(messages.errors(), [])
        self.assertIn(first, self.manager.fetched_dbs)
        self.assertEqual(self.utils.database_name(support.plugin.db), first)
        with support.Messages() as messages:
            self.manager.save_database(first)
        self.assertEqual(len(messages.errors()), 1)
        self.manager.dlg.select_database_item(first)
        with self.name_dialog(second), support.Messages(False) as messages:
            self.manager.edit_db_object()
        self.assertEqual(len(messages.questions()), 1)
        self.assertIn(first, self.manager.get_db_list())
        with self.name_dialog(second), support.Messages() as messages:
            self.manager.edit_db_object()
        self.assertEqual(messages.errors(), [])
        self.assertIn(second, self.manager.fetched_dbs)
        self.assertNotIn(first, self.manager.fetched_dbs)
        self.assertEqual(self.utils.database_name(support.plugin.db), second)
        self.manager.old_name = first
        with support.Messages() as messages:
            self.manager.rename_database(second)
        self.assertEqual(len(messages.errors()), 1)
        self.manager.dlg.select_database_item(second)
        with support.Messages(False) as messages:
            self.manager.remove_db_object()
        self.assertEqual(len(messages.shown), 1)
        self.assertIn(second, self.manager.get_db_list())
        with support.Messages() as messages:
            self.manager.remove_db_object()
        self.assertEqual(messages.errors(), [])
        self.assertNotIn(second, self.manager.fetched_dbs)
        self.assertIsNone(support.plugin.db)

    def test_connection_widget_without_provider(self):
        with mock.patch.object(self.module, 'QgsGui') as gui:
            registry = gui.sourceSelectProviderRegistry.return_value
            registry.providerByName.return_value = None
            self.assertIsNone(self.manager.connection_widget())
        registry.providerByName.assert_called_once_with('postgres')

    def test_tree_without_server(self):
        self.manager.server_connection = None
        self.assertEqual(self.manager.dlg.load_server_structure(), {})
        with mock.patch.object(self.menu, 'make_query', return_value=None):
            self.assertEqual(
                self.manager.dlg.database_tooltip(self.connection), '')

    def test_connecting_resets_the_activity(self):
        with support.Messages():
            self.manager.show_sessions()
        dialog = self.manager.sessions_dialog
        dialog.timer.stop()
        with mock.patch.object(dialog, 'reset_activity') as reset:
            self.manager.connect_server()
        reset.assert_called_once_with()
        self.assertIs(
            self.manager.sessions_connection(),
            self.manager.server_connection)

    def test_extension_removal(self):
        extensions = support.plugin_module('DBManager.UI.extensions_dialog')
        dialog = extensions.ExtensionsDialog(self.database, self.manager.dlg)
        with mock.patch.object(
                self.module, 'drop_extension',
                return_value=True) as drop, support.Messages() as messages:
            self.manager.remove_extension(dialog, self.connection, 'postgis')
        drop.assert_called_once_with(self.connection, 'postgis')
        self.assertEqual(messages.errors(), [])
        self.assertEqual(len(messages.questions()), 1)

    def test_failed_steps_are_reported(self):
        manager = self.manager
        manager.connect_server()
        manager.dlg.select_database_item(self.database)
        self.utils.save_setting('last/connection', support.CONNECTION_NAME)
        self.utils.save_setting('last/database', self.database)
        with mock.patch.object(
                self.module, 'check_connection', return_value=False):
            with support.Messages() as messages:
                manager.select_operative_database()
                manager.select_operative_database(True)
            self.assertEqual(len(messages.errors()), 1)
            self.assertIsNone(manager.db)
            with support.Messages() as messages:
                manager.reconnect_last()
            self.assertEqual(len(messages.errors()), 1)
            self.assertIsNone(manager.server_connection)
        manager.connect_server()
        manager.db = self.connection
        with mock.patch.object(
                self.module, 'make_query',
                return_value=None), support.Messages() as messages:
            manager.check_postgis_in_db()
        self.assertEqual(len(messages.errors()), 1)
        manager.dlg.select_database_item(self.database)
        manager.old_name = 'toolbox_test_missing'
        with mock.patch.object(
                self.module, 'remove_schema',
                return_value=False), mock.patch.object(
                self.module, 'remove_db',
                return_value=False), support.Messages() as messages:
            manager.remove_schema()
            manager.remove_database()
        self.assertEqual(len(messages.errors()), 2)

    def test_delete_connection(self):
        name = 'toolbox_test_extra_connection'
        self.utils.postgres_metadata().saveConnection(self.connection, name)
        self.manager.fetch_connections(name)
        combo = self.manager.dlg.connection_cbbx
        self.assertEqual(combo.currentText(), name)
        with support.Messages(False):
            self.manager.delete_connection()
        self.assertIn(name, self.utils.get_connection_names())
        with support.Messages():
            self.manager.delete_connection()
        self.assertNotIn(name, self.utils.get_connection_names())
        self.assertEqual(combo.findText(name), -1)

    def test_qgis_connection_widget(self):
        widget = self.manager.connection_widget()
        self.assertIsNotNone(widget)
        self.assertIs(self.manager.connection_widget(), widget)
        self.assertFalse(widget.isVisible())
        self.assertIsNotNone(widget.findChild(QComboBox, 'cmbConnections'))
        for name in ('btnNew', 'btnEdit'):
            self.assertIsNotNone(widget.findChild(QPushButton, name))
        self.assertTrue(hasattr(widget, 'refresh'))
        self.assertTrue(hasattr(widget, 'connectionsChanged'))
        self.manager.connections_changed()


if __name__ == '__main__':
    unittest.main()
