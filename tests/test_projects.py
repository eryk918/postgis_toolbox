# -*- coding: utf-8 -*-
import unittest
from unittest import mock

from qgis.PyQt.QtCore import QUrl, QUrlQuery
from qgis.core import Qgis, QgsProject

import support


class ProjectUriTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.utils = support.plugin_module('utils')
        cls.project_utils = support.plugin_module(
            'Projects.utils.project_utils')

    def parts(self, uri: str, schema: str, name: str = '') -> tuple:
        connection = self.utils.create_connection_from_uri(uri)
        text = self.project_utils.project_uri(connection, schema, name)
        url = QUrl(text)
        return text, url, dict(QUrlQuery(url).queryItems(
            QUrl.ComponentFormattingOption.FullyDecoded))

    def test_host_connection(self):
        text, url, query = self.parts(
            "dbname='data' host=server port=5433 user='me' password='p w'",
            'my schema', 'first project')
        self.assertTrue(text.startswith('postgresql://'))
        self.assertNotIn(' ', text)
        self.assertEqual(url.host(), 'server')
        self.assertEqual(url.port(), 5433)
        self.assertEqual(url.userName(), 'me')
        self.assertEqual(url.password(), 'p w')
        self.assertEqual(query, {
            'dbname': 'data', 'schema': 'my schema',
            'project': 'first project'})

    def test_without_project(self):
        query = self.parts(
            "dbname='data' host=server port=5432 user='me'", 'public')[2]
        self.assertEqual(query, {'dbname': 'data', 'schema': 'public'})

    def test_service_connection(self):
        _, url, query = self.parts("service='office' dbname='data'", 'public')
        self.assertEqual(url.host(), '')
        self.assertEqual(query['service'], 'office')
        self.assertEqual(query['dbname'], 'data')

    def test_ssl_mode(self):
        query = self.parts(
            "dbname='data' host=server port=5432 sslmode=require",
            'public')[2]
        self.assertEqual(query['sslmode'], 'require')
        query = self.parts(
            "dbname='data' host=server port=5432 sslmode=prefer", 'public')[2]
        self.assertNotIn('sslmode', query)

    def test_storage(self):
        self.assertIsNotNone(self.project_utils.project_storage())

    def test_authentication_configuration(self):
        query = self.parts(
            "dbname='data' host=server port=5432 authcfg=abc1234",
            'public')[2]
        self.assertEqual(query['authcfg'], 'abc1234')

    def test_without_storage(self):
        with mock.patch.object(
                self.project_utils, 'project_storage', return_value=None):
            self.assertEqual(
                self.project_utils.list_projects(None, 'public'), [])
            self.assertFalse(
                self.project_utils.delete_project(None, 'public', 'name'))


class ProjectsDatabaseTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_projects'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.project_utils = support.plugin_module(
            'Projects.utils.project_utils')
        cls.module = support.plugin_module('Projects.Projects')

    def setUp(self):
        support.plugin.db = self.connection
        QgsProject.instance().clear()
        self.utils.iface.messageBar().clearWidgets()
        self.tool = self.module.Projects(support.plugin)

    def tearDown(self):
        self.tool.close()
        QgsProject.instance().clear()
        self.connection.executeSql(
            f'DROP TABLE IF EXISTS {self.SCHEMA}.qgis_projects')
        support.plugin.db = self.connection

    def project_names(self) -> list:
        return [name for name, _ in self.project_utils.list_projects(
            self.connection, self.SCHEMA)]

    def save(self, name: str, answer: bool = True):
        with support.Messages(answer) as messages, mock.patch.object(
                self.module.QInputDialog, 'getText',
                return_value=(name, True)):
            self.tool.save_project()
        return messages

    def open_tool(self) -> None:
        self.utils.save_setting(self.module.SCHEMA_SETTING, self.SCHEMA)
        with support.Messages() as messages:
            self.tool.run()
        self.assertEqual(messages.shown, [])

    def table_names(self) -> list:
        table = self.tool.dlg.projects_table
        return [table.item(row, 0).text() for row in range(table.rowCount())]

    def test_storage_functions(self):
        self.assertEqual(self.project_names(), [])
        self.assertEqual(self.relation_kind('qgis_projects'), '')
        QgsProject.instance().addMapLayer(self.vector_layer('points'))
        for name in ('second one', 'first'):
            self.assertTrue(QgsProject.instance().write(
                self.project_utils.project_uri(
                    self.connection, self.SCHEMA, name)))
        self.assertEqual(self.relation_kind('qgis_projects'), 'r')
        projects = self.project_utils.list_projects(
            self.connection, self.SCHEMA)
        self.assertEqual(
            sorted(name for name, _ in projects), ['first', 'second one'])
        for _, modified in projects:
            self.assertRegex(modified, r'^\d{4}-\d\d-\d\d \d\d:\d\d$')
        QgsProject.instance().clear()
        self.assertTrue(QgsProject.instance().read(
            self.project_utils.project_uri(
                self.connection, self.SCHEMA, 'second one')))
        self.assertEqual(
            [layer.name() for layer
             in QgsProject.instance().mapLayers().values()], ['points'])
        self.assertTrue(self.project_utils.delete_project(
            self.connection, self.SCHEMA, 'first'))
        self.assertEqual(self.project_names(), ['second one'])

    def test_project_schemas(self):
        schemas = self.project_utils.project_schemas(self.connection)
        self.assertIn(self.SCHEMA, schemas)
        self.assertIn('public', schemas)
        self.assertNotIn('pg_catalog', schemas)
        self.assertNotIn('information_schema', schemas)
        self.assertTrue(QgsProject.instance().write(
            self.project_utils.project_uri(
                self.connection, self.SCHEMA, 'stored')))
        with_table = self.scalar('''
            SELECT count(*) FROM pg_class
            WHERE relname = 'qgis_projects' AND relkind IN ('r', 'p')
        ''')
        schemas = self.project_utils.project_schemas(self.connection)
        self.assertIn(self.SCHEMA, schemas[:with_table])

    def test_run_needs_a_connection(self):
        support.plugin.db = None
        with support.Messages() as messages:
            self.tool.run()
        self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(self.tool.dlg)

    def test_run_needs_the_project_storage(self):
        with mock.patch.object(
                self.module, 'project_storage',
                return_value=None), support.Messages() as messages:
            self.tool.run()
        self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(self.tool.dlg)

    def test_tool_without_selection_or_connection(self):
        self.assertTrue(QgsProject.instance().write(
            self.project_utils.project_uri(
                self.connection, self.SCHEMA, 'listed')))
        self.open_tool()
        dialog = self.tool.dlg
        self.assertEqual(self.tool.selected(), '')
        with support.Messages() as messages, mock.patch.object(
                self.module.iface, 'addProject') as opened:
            self.tool.open_project()
            self.tool.delete_project()
        opened.assert_not_called()
        self.assertEqual(messages.shown, [])
        with mock.patch.object(
                self.module, 'check_connection',
                return_value=False), mock.patch.object(
                self.module.QInputDialog, 'getText') as asked:
            self.tool.load_projects()
            self.assertEqual(self.table_names(), [])
            self.tool.save_project()
        asked.assert_not_called()
        self.tool.load_projects()
        self.assertEqual(self.table_names(), ['listed'])
        support.plugin.db = None
        self.tool.refresh()
        self.assertEqual(self.table_names(), [])
        self.assertFalse(dialog.schema())

    def test_tool_reports_failures(self):
        self.assertTrue(QgsProject.instance().write(
            self.project_utils.project_uri(
                self.connection, self.SCHEMA, 'broken')))
        self.open_tool()
        with support.Messages() as messages, mock.patch.object(
                self.module.iface, 'addProject',
                return_value=False), mock.patch.object(
                self.module, 'delete_project', return_value=False):
            self.tool.dlg.select_project('broken')
            self.tool.open_project()
            self.tool.delete_project()
        self.assertEqual(len(messages.errors()), 2)
        self.assertEqual(self.project_names(), ['broken'])
        project = mock.Mock()
        project.title.return_value = 'unsaved'
        project.write.return_value = False
        with mock.patch.object(
                self.module.QgsProject, 'instance', return_value=project):
            messages = self.save('unsaved')
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(self.project_names(), ['broken'])

    def test_tool_lists_projects(self):
        self.assertTrue(QgsProject.instance().write(
            self.project_utils.project_uri(
                self.connection, self.SCHEMA, 'listed')))
        self.open_tool()
        dialog = self.tool.dlg
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.schema(), self.SCHEMA)
        self.assertEqual(dialog.schema_cbbx.itemText(0), self.SCHEMA)
        self.assertEqual(self.table_names(), ['listed'])
        self.assertEqual(dialog.info_label.text(), '')
        self.assertFalse(dialog.open_btn.isEnabled())
        dialog.select_project('listed')
        self.assertTrue(dialog.open_btn.isEnabled())
        self.assertTrue(dialog.delete_btn.isEnabled())
        dialog.schema_cbbx.setCurrentText('public')
        self.assertEqual(
            self.utils.read_setting(self.module.SCHEMA_SETTING), 'public')
        self.assertNotIn('listed', self.table_names())

    def test_tool_saves_opens_and_deletes(self):
        self.open_tool()
        dialog = self.tool.dlg
        self.assertEqual(self.table_names(), [])
        self.assertTrue(dialog.info_label.text())
        self.assertEqual(self.save('  ').shown, [])
        self.assertEqual(self.project_names(), [])
        QgsProject.instance().addMapLayer(self.vector_layer('points'))
        messages = self.save(' kept ')
        self.assertEqual(messages.shown, [])
        self.assertEqual(self.project_names(), ['kept'])
        self.assertEqual(dialog.selected_project(), 'kept')
        self.assertEqual(
            [item.level() for item in self.utils.iface.messageBar().items()],
            [Qgis.MessageLevel.Success])
        self.assertEqual(len(self.save('kept', False).questions()), 1)
        messages = self.save('kept')
        self.assertEqual(len(messages.questions()), 1)
        self.assertEqual(messages.errors(), [])
        self.assertEqual(self.project_names(), ['kept'])
        QgsProject.instance().clear()
        dialog.select_project('kept')
        with support.Messages() as messages:
            self.tool.open_project()
        self.assertEqual(messages.shown, [])
        self.assertEqual(
            [layer.name() for layer
             in QgsProject.instance().mapLayers().values()], ['points'])
        QgsProject.instance().setDirty(True)
        with support.Messages(False) as messages:
            self.tool.open_project()
            self.tool.delete_project()
        self.assertEqual(len(messages.questions()), 2)
        self.assertEqual(self.project_names(), ['kept'])
        dialog.select_project('kept')
        with support.Messages() as messages:
            self.tool.delete_project()
        self.assertEqual(messages.errors(), [])
        self.assertEqual(self.project_names(), [])
        self.assertEqual(self.table_names(), [])

    def test_default_name(self):
        project = QgsProject.instance()
        self.assertTrue(self.tool.default_name())
        project.setFileName(support.temp_path('street map.qgz'))
        self.assertEqual(self.tool.default_name(), 'street map')
        project.setTitle('Titled')
        self.assertEqual(self.tool.default_name(), 'Titled')

    def test_sync_active_db(self):
        self.tool.sync_active_db()
        self.open_tool()
        self.tool.sync_active_db()
        self.assertTrue(self.tool.dlg.isVisible())
        support.plugin.db = None
        self.tool.sync_active_db()
        self.assertFalse(self.tool.dlg.isVisible())


if __name__ == '__main__':
    unittest.main()
