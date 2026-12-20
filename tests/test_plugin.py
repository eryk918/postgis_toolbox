# -*- coding: utf-8 -*-
import sys
import unittest
from unittest import mock

import qgis.utils
from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtWidgets import QLabel, QMessageBox
from qgis.core import Qgis, QgsApplication

import support


class PluginCase:
    @classmethod
    def start_plugin(cls) -> None:
        cls.utils = support.plugin_module('utils')
        cls.module = support.plugin_module('postgis_toolbox')
        cls.plugin = cls.module.PostGISToolboxPlugin()
        qgis.utils.plugins[support.PACKAGE] = cls.plugin
        cls.plugin.initGui()

    @classmethod
    def stop_plugin(cls) -> None:
        cls.plugin.unload()
        qgis.utils.plugins[support.PACKAGE] = support.plugin

    def message_levels(self) -> list:
        return [item.level() for item
                in self.utils.iface.messageBar().items()]


class PluginTest(PluginCase, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.start_plugin()

    @classmethod
    def tearDownClass(cls):
        cls.stop_plugin()

    def setUp(self):
        self.utils.iface.messageBar().clearWidgets()

    def test_actions(self):
        plugin = self.plugin
        self.assertEqual(len(plugin.actions), 8)
        for action in plugin.actions:
            with self.subTest(action=action.text()):
                self.assertTrue(action.text())
                self.assertFalse(action.icon().isNull())
                self.assertIn(action, plugin.toolbar.actions())
                self.assertIn(action, self.utils.iface.menu_actions)
        self.assertEqual(
            [action.isEnabled() for action in plugin.actions],
            [True] * 7 + [False])
        self.assertIs(plugin.actions[-1], plugin.disconnect_action)
        self.assertIn('\n', plugin.actions[0].toolTip())
        self.assertIn(
            plugin.connection_label, plugin.toolbar.findChildren(QLabel))
        self.assertTrue(plugin.connection_label.text())

    def test_class_factory(self):
        plugin = sys.modules[support.PACKAGE].classFactory(self.utils.iface)
        self.addCleanup(plugin.toolbar.deleteLater)
        self.assertIsInstance(plugin, self.module.PostGISToolboxPlugin)
        self.assertEqual(plugin.actions, [])

    def test_plugin_folder_is_put_on_the_path(self):
        folder = self.module.cmd_folder
        paths = [path for path in sys.path if path != folder]
        with mock.patch.object(sys, 'path', paths):
            support.module_copy(self.module, 'postgis_toolbox_copy')
            self.assertEqual(sys.path[0], folder)

    def test_translator(self):
        plugin = self.plugin
        with mock.patch.object(self.module, 'QSettings') as settings:
            settings.return_value.value.return_value = 'pl_PL'
            plugin._install_translator()
        try:
            self.assertFalse(plugin.translator.isEmpty())
            self.assertNotEqual(
                self.utils.tr('Manage databases'), 'Manage databases')
        finally:
            QCoreApplication.removeTranslator(plugin.translator)
        self.assertEqual(self.utils.tr('Manage databases'), 'Manage databases')
        with mock.patch.object(
                self.module, 'QSettings', side_effect=RuntimeError):
            plugin._install_translator()
        self.assertEqual(self.utils.tr('Manage databases'), 'Manage databases')

    def test_action_tips(self):
        plugin = self.plugin
        action = plugin._add_action(
            '', 'Tips', lambda: None, add_to_menu=False,
            add_to_toolbar=False, status_tip='status', whats_this='what')
        plugin.actions.remove(action)
        self.assertEqual(action.statusTip(), 'status')
        self.assertEqual(action.whatsThis(), 'what')
        self.assertNotIn(action, plugin.toolbar.actions())

    def test_query_editor_cannot_be_imported(self):
        name = f'{support.PACKAGE}.CustomQueryBuilder.CustomQueryBuilder'
        with mock.patch.object(
                self.plugin, 'db_manager_plugin', None), mock.patch.dict(
                sys.modules, {name: None}):
            self.assertIsNone(self.plugin.query_editor_plugin())

    def test_initial_state(self):
        plugin = self.plugin
        self.assertIsNone(plugin.db)
        self.assertIsNone(plugin.db_manager)
        self.assertEqual(plugin.schema_names, [])
        self.assertIs(self.utils.get_plugin_object(), plugin)

    def test_provider(self):
        provider = self.plugin.provider
        registry = QgsApplication.processingRegistry()
        self.assertIs(registry.providerById(provider.id()), provider)
        self.assertTrue(provider.name())
        self.assertEqual(provider.longName(), provider.name())
        self.assertFalse(provider.icon().isNull())
        registered = sorted(
            type(algorithm).__name__ for algorithm in provider.algorithms())
        expected = sorted(
            algorithm.__name__ for algorithm in support.algorithm_classes())
        self.assertEqual(registered, expected)
        for algorithm in provider.algorithms():
            self.assertFalse(algorithm.canExecute()[0])

    def test_connect_last_db_without_history(self):
        connection = self.utils.read_setting('last/connection', '')
        database = self.utils.read_setting('last/database', '')
        try:
            self.utils.save_setting('last/connection', '')
            self.utils.save_setting('last/database', '')
            self.plugin.connect_last_db()
            self.utils.save_setting('last/connection', 'toolbox_missing')
            self.utils.save_setting('last/database', 'data')
            self.plugin.connect_last_db()
        finally:
            self.utils.save_setting('last/connection', connection)
            self.utils.save_setting('last/database', database)
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Warning] * 2)
        self.assertIsNone(self.plugin.db)

    def test_database_manager_action(self):
        plugin = self.plugin
        with mock.patch.object(plugin, 'connect_last_db') as last, \
                mock.patch.object(plugin, 'run_db_config') as manager:
            plugin.open_db_manager()
            with mock.patch.object(
                    self.module.QgsApplication, 'keyboardModifiers',
                    return_value=Qt.KeyboardModifier.ControlModifier):
                plugin.open_db_manager()
        manager.assert_called_once_with()
        last.assert_called_once_with()

    def test_database_manager_is_created_once(self):
        plugin = self.plugin
        parent = self.utils.iface.mainWindow()
        with mock.patch.object(self.module, 'DBManager') as manager_class:
            plugin.run_db_config()
            plugin.run_db_config(parent)
        try:
            manager_class.assert_called_once_with(plugin, None)
            self.assertIs(plugin.db_manager, manager_class.return_value)
            self.assertEqual(plugin.db_manager.run.call_count, 2)
            self.assertIs(plugin.db_manager.dialog_parent, parent)
        finally:
            plugin.db_manager = None

    def test_import_actions(self):
        for name, method in (('ImportVector', 'run_import_vector'),
                             ('ImportRaster', 'run_import_raster')):
            with self.subTest(name=name), \
                    mock.patch.object(self.module, name) as tool_class:
                getattr(self.plugin, method)()
                tool_class.assert_called_once_with(self.plugin)
                tool_class.return_value.run.assert_called_once_with()

    def test_tools_need_a_connection(self):
        plugin = self.plugin
        for tool in (plugin.run_query_editor, plugin.run_table_registry,
                     plugin.db_projects.run):
            with self.subTest(tool=tool.__name__), \
                    support.Messages() as messages:
                tool()
                self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(plugin.table_registry.dlg)
        self.assertIsNone(plugin.db_projects.dlg)

    def test_disconnect_without_database(self):
        self.plugin.disconnect_db()
        self.assertEqual(self.message_levels(), [])

    def test_sql_log_action(self):
        self.plugin.sql_log.run()
        self.assertTrue(self.plugin.sql_log.dlg.isVisible())
        self.plugin.sql_log.close()
        self.assertFalse(self.plugin.sql_log.dlg.isVisible())


class PluginDatabaseTest(PluginCase, support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_plugin'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.start_plugin()
        cls.database = cls.utils.database_name(cls.connection)

    @classmethod
    def tearDownClass(cls):
        cls.stop_plugin()
        super().tearDownClass()

    def setUp(self):
        self.utils.iface.messageBar().clearWidgets()

    def tearDown(self):
        self.plugin.table_registry.close()
        self.plugin.db_projects.close()
        self.plugin.set_active_db(None, None)

    def connect(self) -> None:
        self.plugin.set_active_db(self.connection, support.CONNECTION_NAME)

    def test_set_active_db(self):
        plugin = self.plugin
        self.utils.save_setting('last/connection', '')
        self.utils.save_setting('last/database', '')
        disconnected = plugin.connection_label.text()
        self.connect()
        self.assertIs(plugin.db, self.connection)
        self.assertEqual(plugin.connection_name, support.CONNECTION_NAME)
        self.assertIn(self.SCHEMA, plugin.schema_names)
        self.assertIn('public', plugin.schema_names)
        self.assertTrue(plugin.disconnect_action.isEnabled())
        self.assertIn(self.database, plugin.connection_label.text())
        self.assertEqual(
            self.utils.read_setting('last/connection'),
            support.CONNECTION_NAME)
        self.assertEqual(
            self.utils.read_setting('last/database'), self.database)
        for algorithm in plugin.provider.algorithms():
            self.assertTrue(algorithm.canExecute()[0])
        plugin.disconnect_db()
        self.assertIsNone(plugin.db)
        self.assertIsNone(plugin.connection_name)
        self.assertEqual(plugin.schema_names, [])
        self.assertFalse(plugin.disconnect_action.isEnabled())
        self.assertEqual(plugin.connection_label.text(), disconnected)
        self.assertEqual(self.message_levels(), [Qgis.MessageLevel.Info])
        self.assertEqual(
            self.utils.read_setting('last/database'), self.database)
        for algorithm in plugin.provider.algorithms():
            self.assertFalse(algorithm.canExecute()[0])

    def test_refresh_algorithms(self):
        schema = f'{self.SCHEMA}_added'
        self.connect()
        self.assertNotIn(schema, self.plugin.schema_names)
        self.connection.executeSql(f'CREATE SCHEMA {schema}')
        try:
            self.plugin.refresh_algorithms()
            self.assertIn(schema, self.plugin.schema_names)
        finally:
            self.connection.executeSql(f'DROP SCHEMA {schema}')

    def test_connect_last_db(self):
        plugin = self.plugin
        self.connect()
        plugin.disconnect_db()
        self.utils.iface.messageBar().clearWidgets()
        plugin.db_manager = mock.Mock()
        try:
            plugin.connect_last_db()
            plugin.db_manager.sync_active_db.assert_called_once_with()
            self.assertEqual(
                self.utils.database_name(plugin.db), self.database)
            self.assertEqual(plugin.connection_name, support.CONNECTION_NAME)
            self.assertEqual(
                self.message_levels(), [Qgis.MessageLevel.Success])
            plugin.disconnect_db()
            self.assertEqual(plugin.db_manager.sync_active_db.call_count, 2)
            self.utils.iface.messageBar().clearWidgets()
            self.utils.save_setting('last/database', 'toolbox_missing_db')
            plugin.connect_last_db()
            self.assertIsNone(plugin.db)
            self.assertEqual(
                self.message_levels(), [Qgis.MessageLevel.Warning])
        finally:
            plugin.db_manager = None

    def test_tool_windows_follow_the_active_database(self):
        plugin = self.plugin
        self.connect()
        with support.Messages() as messages:
            plugin.run_table_registry()
            plugin.db_projects.run()
        self.assertEqual(messages.shown, [])
        registry, projects = plugin.table_registry.dlg, plugin.db_projects.dlg
        self.assertTrue(registry.isVisible())
        self.assertTrue(projects.isVisible())
        self.assertTrue(registry.select_table(self.SCHEMA, 'points'))
        self.assertIn(self.database, registry.active_db_label.text())
        self.connection.executeSql(
            f'CREATE TABLE {self.SCHEMA}.added_later (id integer)')
        self.connect()
        self.assertTrue(registry.select_table(self.SCHEMA, 'added_later'))
        plugin.disconnect_db()
        self.assertFalse(registry.isVisible())
        self.assertFalse(projects.isVisible())

    def test_query_editor_without_database_manager(self):
        self.connect()
        with support.Messages() as messages, mock.patch.object(
                self.plugin, 'query_editor_plugin', return_value=None):
            self.plugin.run_query_editor()
        self.assertEqual(len(messages.texts(QMessageBox.Icon.Warning)), 1)

    def test_query_editor_without_the_connection(self):
        self.connect()
        editor = mock.Mock()
        editor.run.return_value.select_connection.return_value = False
        with support.Messages() as messages, mock.patch.object(
                self.plugin, 'db_manager_plugin', editor):
            self.plugin.run_query_editor()
        editor.close.assert_called_once_with()
        editor.run.return_value.runSqlWindow.assert_not_called()
        self.assertEqual(len(messages.errors()), 1)

    def test_query_editor_plugin(self):
        editor = self.plugin.query_editor_plugin()
        if support.db_manager_available():
            self.assertIsNotNone(editor)
            self.assertIs(self.plugin.query_editor_plugin(), editor)
        else:
            self.assertIsNone(editor)


if __name__ == '__main__':
    unittest.main()
