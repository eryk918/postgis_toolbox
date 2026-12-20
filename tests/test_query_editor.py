# -*- coding: utf-8 -*-
import unittest
from types import SimpleNamespace
from unittest import mock

from qgis.PyQt.QtWidgets import QDialog
from qgis.core import QgsDataSourceUri

import support


class QueryUtilsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.query_utils = support.plugin_module(
            'CustomQueryBuilder.utils.query_utils')

    def test_documentation_addresses(self):
        self.assertEqual(
            self.query_utils.function_doc_url('ST_Buffer'),
            'https://postgis.net/docs/ST_Buffer.html')
        self.assertEqual(
            self.query_utils.raster_function_doc_url('ST_Clip'),
            'https://postgis.net/docs/RT_ST_Clip.html')

    def test_function_names(self):
        names = self.query_utils.misspelled_functions_dict
        self.assertEqual(names['ST_Srid'], 'ST_SRID')
        for wrong, right in names.items():
            self.assertTrue(wrong.startswith('ST_'))
            self.assertRegex(right, r'^(ST|RT)_\w+$')
        self.assertIn('coalesce', self.query_utils.deprecated_functions)


@unittest.skipUnless(
    support.db_manager_available(), 'DB Manager is not installed')
class QueryEditorTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_editor'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.module = support.plugin_module(
            'CustomQueryBuilder.CustomQueryBuilder')
        cls.help_module = support.plugin_module(
            'CustomQueryBuilder.UI.PostGISHelpDialog')
        cls.database = cls.utils.database_name(cls.connection)
        cls.editor = cls.module.FilteredDBManagerPlugin(cls.utils.iface)
        cls.manager = cls.editor.run()
        cls.manager.select_connection(
            support.CONNECTION_NAME, cls.utils.connection_uri(cls.connection))
        cls.window = cls.manager.runSqlWindow()

    @classmethod
    def tearDownClass(cls):
        cls.editor.close()
        super().tearDownClass()

    def select(self, database: str = '') -> bool:
        connection = self.connection if not database \
            else self.utils.connection_for_database(self.connection, database)
        return self.manager.select_connection(
            support.CONNECTION_NAME, self.utils.connection_uri(connection))

    def test_package_lookup(self):
        self.assertIn(
            self.module.db_manager_package(),
            self.module.DB_MANAGER_PACKAGES)
        with mock.patch.object(
                self.module.importlib.util, 'find_spec',
                side_effect=ImportError):
            with self.assertRaises(ImportError):
                self.module.db_manager_package()

    def test_plugin_forgets_a_destroyed_window(self):
        plugin = self.module.FilteredDBManagerPlugin(self.utils.iface)
        plugin.close()
        plugin.dlg = self.manager
        plugin.on_destroyed()
        self.assertIsNone(plugin.dlg)

    def test_database_that_cannot_be_opened(self):
        index = self.manager.connection_index(support.CONNECTION_NAME)
        connection = self.manager.tree.model().getItem(index)
        uri = QgsDataSourceUri(self.connection.uri())
        uri.setDatabase('toolbox_test_other')
        answers = (False, self.module.BaseError('refused'))
        with mock.patch.object(self.module.DlgDbError, 'showError') as shown:
            for errors, answer in enumerate(answers):
                with self.subTest(errors=errors), mock.patch.object(
                        connection, 'connectToUri', side_effect=[answer]):
                    self.assertFalse(self.manager.select_connection(
                        support.CONNECTION_NAME, uri))
                self.assertEqual(shown.call_count, errors)

    def test_sql_window_needs_a_database(self):
        tabs = self.manager.tabs
        count = tabs.count()
        with mock.patch.object(
                self.manager.tree, 'currentDatabase', return_value=None):
            self.assertIsNone(self.manager.runSqlWindow())
        self.assertEqual(tabs.count(), count)
        self.assertEqual(tabs.currentIndex(), 0)

    def test_sql_window_errors(self):
        window = self.window
        with mock.patch.object(window.db, 'schemas', return_value=None):
            self.assertEqual(window.schema_names(), [])
        with mock.patch.object(self.module.DlgDbError, 'showError') as shown:
            window.execute_ddl('CREATE TABLE')
        shown.assert_called_once()
        self.assertIs(shown.call_args.args[1], window)

    def test_query_builder_tables(self):
        builder = self.builder()
        plain = SimpleNamespace(schema=lambda: None, name='plain')
        self.assertEqual(builder.table_label(plain), '"plain"')
        tables = builder.ui.tables
        label = f'"{self.SCHEMA}"."points"'
        position = tables.findText(label)
        tables.blockSignals(True)
        builder.ui.tab.setText('')
        builder.coltables = ['points']
        tables.setCurrentIndex(position)
        with support.Messages(False) as messages:
            builder.add_tables()
        self.assertEqual(len(messages.questions()), 1)
        self.assertEqual(builder.ui.tab.text(), '')
        self.assertEqual(tables.currentIndex(), 0)
        builder.ui.tab.setText('"first"')
        tables.setCurrentIndex(position)
        with support.Messages():
            builder.add_tables()
        self.assertEqual(builder.ui.tab.text(), f'"first", {label}')
        builder.tables = []
        tables.setCurrentIndex(position)
        builder.add_tables()
        self.assertEqual(tables.currentIndex(), position)

    def test_plugin_keeps_one_window(self):
        self.assertIs(self.editor.run(), self.manager)
        self.assertTrue(self.manager.isVisible())
        self.assertIn(self.utils.plugin_name, self.manager.windowTitle())
        self.assertFalse(self.manager.windowIcon().isNull())

    def test_tree_lists_only_postgis(self):
        items = self.manager.tree.model().rootItem.childItems
        self.assertEqual(
            [item.getItemData().typeName() for item in items], ['postgis'])

    def test_select_connection(self):
        self.assertTrue(self.select())
        current = self.manager.tree.currentDatabase()
        self.assertEqual(current.uri().database(), self.database)
        self.assertFalse(self.manager.select_connection('toolbox_missing'))
        self.assertTrue(
            self.manager.select_connection(support.CONNECTION_NAME))
        self.assertIs(self.manager.tree.currentDatabase(), current)

    def test_select_connection_switches_database(self):
        self.assertTrue(self.select('postgres'))
        self.assertEqual(
            self.manager.tree.currentDatabase().uri().database(), 'postgres')
        self.assertTrue(self.select())
        self.assertEqual(
            self.manager.tree.currentDatabase().uri().database(),
            self.database)

    def test_sql_window(self):
        self.select()
        tabs = self.manager.tabs
        count = tabs.count()
        window = self.manager.runSqlWindow()
        self.assertIsInstance(window, self.module.CustomDbSqlWindow)
        self.assertEqual(tabs.count(), count + 1)
        self.assertIs(tabs.currentWidget(), window)
        self.assertIn(
            f'{support.CONNECTION_NAME}, {self.database}',
            tabs.tabText(tabs.currentIndex()))
        layout = window.buttonLayout
        self.assertEqual(
            layout.indexOf(window.btnCreateTable),
            layout.indexOf(window.btnCreateView) + 1)
        self.assertEqual(
            layout.indexOf(window.btnExplain),
            layout.indexOf(window.btnExecute) + 1)
        self.assertIn(self.SCHEMA, window.schema_names())

    def test_explain(self):
        window = self.window
        executed = []

        def execute() -> None:
            executed.append(window._getExecutableSqlQuery())

        cases = [
            ('SELECT 1', True, ['EXPLAIN (ANALYZE, BUFFERS) SELECT 1'], 0),
            ('  with a AS (SELECT 1) SELECT * FROM a', True,
             ['EXPLAIN (ANALYZE, BUFFERS) '
              'with a AS (SELECT 1) SELECT * FROM a'], 0),
            ('explain SELECT 1', True, ['explain SELECT 1'], 0),
            ('', True, [], 0),
            ('DELETE FROM missing', False, [], 1),
            ('DELETE FROM missing', True,
             ['EXPLAIN (ANALYZE, BUFFERS) DELETE FROM missing'], 1)]
        for sql, answer, expected, questions in cases:
            with self.subTest(sql=sql, answer=answer):
                executed.clear()
                window.editSql.setText(sql)
                with support.Messages(answer) as messages, \
                        mock.patch.object(window, 'executeSql', execute):
                    window.explain_query()
                self.assertEqual(executed, expected)
                self.assertEqual(len(messages.questions()), questions)
                self.assertEqual(window.explain_prefix, '')

    def test_explain_prefix_is_cleared_after_an_error(self):
        window = self.window
        window.editSql.setText('SELECT 1')
        with mock.patch.object(
                window, 'executeSql', side_effect=RuntimeError('failed')):
            with self.assertRaises(RuntimeError):
                window.explain_query()
        self.assertEqual(window.explain_prefix, '')

    def test_create_table_and_view(self):
        window = self.window
        window.editSql.setText(
            f'SELECT id, name FROM {self.SCHEMA}.points WHERE id <= 5')
        with mock.patch.object(
                window, 'ask_object_name', return_value=(None, None)):
            window.create_table()
            window.createView()
        with mock.patch.object(
                window, 'ask_object_name',
                return_value=(self.SCHEMA, 'made table')):
            window.create_table()
        with mock.patch.object(
                window, 'ask_object_name',
                return_value=(self.SCHEMA, 'made_view')):
            window.createView()
        self.assertEqual(self.relation_kind('made table'), 'r')
        self.assertEqual(self.scalar(
            f'SELECT count(*) FROM {self.SCHEMA}."made table"'), 5)
        self.assertEqual(self.relation_kind('made_view'), 'v')
        self.assertEqual(self.rows('made_view'), 5)

    def test_object_name_dialog(self):
        window = self.window
        dialog_class = self.module.NewObjectDialog
        with mock.patch.object(
                dialog_class, 'exec',
                return_value=QDialog.DialogCode.Rejected):
            self.assertEqual(
                window.ask_object_name('Create a table', 'Table name'),
                (None, None))

        def accept(dialog) -> QDialog.DialogCode:
            dialog.schema_cbbx.setCurrentText(self.SCHEMA)
            dialog.name_lineedit.setText('typed')
            return QDialog.DialogCode.Accepted

        with mock.patch.object(dialog_class, 'exec', accept):
            self.assertEqual(
                window.ask_object_name('Create a table', 'Table name'),
                (self.SCHEMA, 'typed'))

    def builder(self):
        with mock.patch.object(
                self.help_module, 'create_web_view', return_value=None):
            return self.module.CustomQueryBuilder(
                self.utils.iface, self.window.db, self.window, reset=True)

    def test_query_builder(self):
        builder = self.builder()
        self.assertIn(self.utils.plugin_name, builder.windowTitle())
        self.assertTrue(builder.function_names())
        self.assertIs(
            builder.help_button.parentWidget(),
            builder.ui.functions.parentWidget())
        with mock.patch.object(builder.help_dialog, 'run') as shown:
            builder.help_button.click()
        shown.assert_called_once_with(builder.function_names())
        tables = builder.ui.tables
        labels = [tables.itemText(index) for index in range(tables.count())]
        label = f'"{self.SCHEMA}"."points"'
        self.assertIn(label, labels)
        self.assertEqual(labels.count(label), 1)
        tables.setCurrentIndex(labels.index(label))
        if not builder.ui.tab.text():
            builder.add_tables()
        self.assertEqual(
            builder.ui.tab.text(), f'"{self.SCHEMA}"."points"')
        self.assertEqual(tables.currentIndex(), 0)

    def test_query_builder_from_sql_window(self):
        window = self.window

        def accept(dialog) -> QDialog.DialogCode:
            dialog.query = 'SELECT 42'
            return QDialog.DialogCode.Accepted

        with mock.patch.object(
                self.help_module, 'create_web_view', return_value=None), \
                mock.patch.object(
                    self.module.CustomQueryBuilder, 'exec', accept):
            window.displayQueryBuilder()
        self.assertEqual(window.editSql.text(), 'SELECT 42')
        self.assertFalse(window.queryBuilderFirst)

    def test_plugin_opens_the_editor_on_the_active_database(self):
        plugin_module = support.plugin_module('postgis_toolbox')
        postgres = self.utils.connection_for_database(
            self.connection, 'postgres')
        plugin = SimpleNamespace(
            db=postgres, connection_name=support.CONNECTION_NAME,
            db_manager_plugin=self.editor,
            query_editor_plugin=lambda: self.editor)
        tabs = self.manager.tabs
        count = tabs.count()
        try:
            with support.Messages() as messages, mock.patch.object(
                    self.module.CustomDbSqlWindow,
                    'displayQueryBuilder') as shown:
                plugin_module.PostGISToolboxPlugin.run_query_editor(plugin)
            self.assertEqual(messages.shown, [])
            shown.assert_called_once_with()
            self.assertEqual(tabs.count(), count + 1)
            self.assertIn(
                f'{support.CONNECTION_NAME}, postgres',
                tabs.tabText(tabs.currentIndex()))
            self.assertEqual(
                tabs.currentWidget().db.uri().database(), 'postgres')
        finally:
            self.select()


if __name__ == '__main__':
    unittest.main()
