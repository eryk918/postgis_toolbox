# -*- coding: utf-8 -*-
import os
import sys
import unittest
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest import mock

from qgis.PyQt.QtWidgets import QComboBox, QDialog, QLabel, QMessageBox, \
    QPushButton, QTreeWidgetItem
from osgeo import gdal
from qgis.core import QgsDataSourceUri, QgsLayerTreeLayer, QgsProject, \
    QgsProviderConnectionException, QgsRasterLayer, QgsTask, QgsVectorLayer

import support


class FakeBox(QMessageBox):
    created = []
    result = QMessageBox.StandardButton.Ok

    def exec(self):
        FakeBox.created.append(self)
        return FakeBox.result


class FakeProgress:
    def __init__(self):
        self.value = 0

    def setProgress(self, value: float) -> None:
        self.value = value


class QuickTask(QgsTask):
    def run(self) -> bool:
        return True


class WaitingTask(QgsTask):
    def run(self) -> bool:
        while not self.isCanceled():
            sleep(0.01)
        return False


class UtilsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.utils = support.plugin_module('utils')

    def tearDown(self):
        QgsProject.instance().clear()

    def test_quoting(self):
        self.assertEqual(self.utils.quote_identifier('a"b'), '"a""b"')
        self.assertEqual(self.utils.quote_literal("o'k"), "'o''k'")
        self.assertEqual(
            self.utils.qualified_name('my schema', 'Table'),
            '"my schema"."Table"')

    def test_remove_unsupported_chars(self):
        self.assertEqual(
            self.utils.remove_unsupported_chars('new table-1.shp'),
            'newtable1shp')
        self.assertEqual(
            self.utils.remove_unsupported_chars('roads_2024'), 'roads_2024')
        self.assertEqual(self.utils.remove_unsupported_chars('"; --'), '')

    def test_standardize_path(self):
        self.assertEqual(
            self.utils.standardize_path('a/b\\c'),
            os.path.join('a', 'b', 'c'))

    def test_sql_log(self):
        self.utils.clear_sql_log()
        self.utils.record_sql('  SELECT 1\n\n   FROM x  ', perf_counter())
        entry = self.utils.sql_log[-1]
        self.assertEqual(entry['sql'], 'SELECT 1\nFROM x')
        self.assertEqual(entry['error'], '')
        self.assertGreaterEqual(entry['duration'], 0)
        for position in range(self.utils.SQL_LOG_LIMIT + 20):
            self.utils.record_sql(
                f'SELECT {position}', perf_counter(), 'failed')
        self.assertEqual(len(self.utils.sql_log), self.utils.SQL_LOG_LIMIT)
        self.assertEqual(
            self.utils.sql_log[-1]['sql'],
            f'SELECT {self.utils.SQL_LOG_LIMIT + 19}')
        self.utils.clear_sql_log()
        self.assertEqual(self.utils.sql_log, [])

    def test_passwords_are_hidden(self):
        hide = self.utils.hide_passwords
        self.assertEqual(
            hide("CREATE ROLE a WITH LOGIN PASSWORD 'se''cret';"),
            "CREATE ROLE a WITH LOGIN PASSWORD '***';")
        self.assertEqual(
            hide("alter role a password  'x' valid until 'infinity'"),
            "alter role a password  '***' valid until 'infinity'")
        self.assertEqual(hide('SELECT 1'), 'SELECT 1')
        connection = mock.Mock()
        connection.executeSql.side_effect = QgsProviderConnectionException(
            "syntax error near PASSWORD 'secret'")
        self.utils.clear_sql_log()
        with mock.patch.object(self.utils, 'log') as logged:
            self.assertIsNone(self.utils.make_query(
                connection, "ALTER ROLE a PASSWORD 'secret';"))
        entry = self.utils.sql_log[-1]
        self.assertEqual(entry['sql'], "ALTER ROLE a PASSWORD '***';")
        self.assertTrue(entry['error'])
        self.assertNotIn('secret', entry['error'])
        self.assertNotIn('secret', logged.call_args.args[0])
        self.utils.clear_sql_log()

    def test_make_query_without_connection(self):
        self.assertIsNone(self.utils.make_query(None, 'SELECT 1'))
        self.assertFalse(self.utils.check_connection(None))
        self.assertEqual(self.utils.get_schema_names(None), [])

    def test_settings(self):
        self.utils.save_setting('tests/text', 'value')
        self.utils.save_setting('tests/flag', True)
        self.assertEqual(self.utils.read_setting('tests/text'), 'value')
        self.assertTrue(self.utils.read_bool_setting('tests/flag', False))
        self.assertEqual(
            self.utils.read_setting('tests/missing', 'fallback'), 'fallback')
        self.assertFalse(self.utils.read_bool_setting('tests/none', False))

    def test_change_alg_progress(self):
        progress = FakeProgress()
        self.assertEqual(
            self.utils.change_alg_progress(progress, 10, 15), 25)
        self.assertEqual(progress.value, 25)
        self.assertEqual(
            self.utils.change_alg_progress(progress, 90, 30), 120)
        self.assertEqual(progress.value, 100)

    def test_fill_item(self):
        root = QTreeWidgetItem(['root'])
        self.utils.fill_item(root, {'b': ['y', 'x'], 'a': None})
        self.assertEqual(
            [root.child(index).text(0) for index in range(2)], ['a', 'b'])
        tables = root.child(1)
        self.assertEqual(
            [tables.child(index).text(0) for index in range(2)], ['x', 'y'])
        leaf = QTreeWidgetItem(['leaf'])
        self.utils.fill_item(leaf, 5)
        self.assertEqual(leaf.child(0).text(0), '5')

    def test_dialog_labels(self):
        label = QLabel('Source')
        self.assertEqual(self.utils.get_dialog_label_values(label), 'Source')
        self.utils.set_dialog_labels(label, 'Changed')
        self.assertEqual(label.text(), 'Changed')
        self.utils.set_dialog_labels(label, 'NULL')
        self.assertEqual(label.text(), 'Changed')
        self.assertIsNone(self.utils.get_dialog_label_values(QComboBox()))

    def test_repair_dialog(self):
        dialog = QDialog()
        dialog.label = QLabel('Cancel', dialog)
        dialog.button = QPushButton('Cancel', dialog)
        self.utils.repair_dialog(dialog, 'sql_log.svg')
        self.assertFalse(dialog.windowIcon().isNull())
        self.assertEqual(dialog.label.text(), self.utils.tr('Cancel'))
        self.utils.repair_dialog(dialog)
        self.assertFalse(dialog.windowIcon().isNull())

    def test_delete_item_from_combo(self):
        combo = QComboBox()
        combo.addItems(['a', 'b'])
        self.utils.delete_item_from_combo('a', combo)
        self.utils.delete_item_from_combo('missing', combo)
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())], ['b'])

    def test_message_helpers(self):
        FakeBox.created = []
        with mock.patch.object(self.utils, 'QMessageBox', FakeBox):
            FakeBox.result = QMessageBox.StandardButton.Yes
            self.assertTrue(self.utils.ask_question(None, 'Question'))
            FakeBox.result = QMessageBox.StandardButton.No
            self.assertFalse(self.utils.ask_question(None, 'Question'))
            self.utils.show_info(None, 'Info', 'Details')
            self.utils.show_warning(None, 'Warning')
            self.utils.show_error(None, 'Error')
        icons = [box.icon() for box in FakeBox.created]
        self.assertEqual(icons, [
            QMessageBox.Icon.Question, QMessageBox.Icon.Question,
            QMessageBox.Icon.Information, QMessageBox.Icon.Warning,
            QMessageBox.Icon.Critical])
        question, info = FakeBox.created[0], FakeBox.created[2]
        self.assertEqual(question.windowTitle(), self.utils.plugin_name)
        self.assertFalse(question.windowIcon().isNull())
        self.assertEqual(
            question.defaultButton(),
            question.button(QMessageBox.StandardButton.No))
        self.assertEqual(info.detailedText(), 'Details')

    def test_message_box_uses_dialog_icon(self):
        FakeBox.created = []
        dialog = QDialog()
        self.utils.repair_dialog(dialog, 'sql_log.svg')
        with mock.patch.object(self.utils, 'QMessageBox', FakeBox):
            self.utils.show_info(dialog, 'Info')
            self.utils.show_info(self.utils.iface.mainWindow(), 'Info')
        self.assertEqual(
            FakeBox.created[0].windowIcon().cacheKey(),
            dialog.windowIcon().cacheKey())
        self.assertEqual(
            FakeBox.created[1].windowIcon().cacheKey(),
            self.utils.main_plugin_icon.cacheKey())

    def test_active_db_label_without_connection(self):
        label = QLabel()
        self.assertFalse(self.utils.get_active_db_info(None, label, True))
        self.assertIn(self.utils.tr('Not connected.'), label.text())
        self.assertNotIn('<span', label.text())
        self.assertFalse(self.utils.get_active_db_info(None, label))
        self.assertIn('#e5534b', label.text())

    def test_layer_groups(self):
        root = QgsProject.instance().layerTreeRoot()
        root.addGroup('other')
        group = self.utils.ensure_layer_group('Imported')
        self.assertEqual(root.children()[0].name(), 'Imported')
        self.assertIs(self.utils.ensure_layer_group('Imported'), group)
        self.assertIsNone(self.utils.ensure_layer_group(''))
        self.utils.add_layer_into_map(support.memory_layer('loose'), '')
        self.assertIn('loose', [node.name() for node in root.children()])

    def test_layers_get_the_given_style(self):
        vector_style = support.temp_path('vector.qml')
        styled = support.memory_layer('styled')
        styled.setOpacity(0.5)
        styled.saveNamedStyle(vector_style)
        raster_style = support.temp_path('raster.qml')
        path = support.raster_file('styled_raster')
        styled = QgsRasterLayer(path, 'styled')
        styled.renderer().setOpacity(0.25)
        styled.saveNamedStyle(raster_style)
        self.utils.add_vectors_to_project(
            'Styled', [support.memory_layer('vector')], vector_style)
        self.utils.add_rasters_to_project('Styled', [path], raster_style)
        group = QgsProject.instance().layerTreeRoot().findGroup('Styled')
        raster, vector = [node.layer() for node in group.findLayers()]
        self.assertEqual(vector.opacity(), 0.5)
        self.assertEqual(raster.renderer().opacity(), 0.25)

    def test_add_vectors_to_project(self):
        valid = support.memory_layer('valid')
        invalid = QgsVectorLayer('missing.gpkg', 'invalid', 'ogr')
        self.utils.add_vectors_to_project('Vectors', [valid, invalid])
        group = QgsProject.instance().layerTreeRoot().findGroup('Vectors')
        self.assertEqual(
            [node.layer().name() for node in group.findLayers()], ['valid'])
        self.utils.add_vectors_to_project(
            'Vectors', [support.vector_file('from_file')])
        self.assertEqual(len(group.findLayers()), 2)

    def test_add_rasters_to_project(self):
        path = support.raster_file('rgba', bands=4)
        self.utils.add_rasters_to_project('Rasters', [path, 'missing.tif'])
        group = QgsProject.instance().layerTreeRoot().findGroup('Rasters')
        layers = [node.layer() for node in group.findLayers()]
        self.assertEqual(len(layers), 1)
        self.assertEqual(layers[0].renderer().alphaBand(), 4)

    def test_alpha_band_only_for_four_byte_bands(self):
        layer = QgsRasterLayer(support.raster_file('rgb', bands=3), 'rgb')
        self.utils.set_raster_alpha_band(layer)
        self.assertEqual(layer.renderer().alphaBand(), -1)
        layer = QgsRasterLayer(support.raster_file(
            'wide', bands=4, data_type=gdal.GDT_Int16), 'wide')
        self.utils.set_raster_alpha_band(layer)
        self.assertEqual(layer.renderer().alphaBand(), -1)

    def test_project_layer_lists(self):
        memory = support.memory_layer('memory')
        file_layer = QgsVectorLayer(
            support.vector_file('file'), 'file', 'ogr')
        raster = QgsRasterLayer(support.raster_file('raster'), 'raster')
        QgsProject.instance().addMapLayers([memory, file_layer, raster])
        vectors = self.utils.get_all_vectors_from_project()
        self.assertEqual(sorted(vectors), ['file', 'memory'])
        self.assertEqual(vectors['memory'][2], memory.id())
        self.assertEqual(vectors['file'][2], '')
        self.assertEqual(vectors['file'][0], file_layer.source())
        self.assertEqual(self.utils.get_all_vectors_from_project(True), {})
        rasters = self.utils.get_all_rasters_from_project()
        self.assertEqual(list(rasters.values()), [raster.source()])
        self.assertTrue(list(rasters)[0].startswith('raster     ||  '))
        self.assertEqual(self.utils.get_all_rasters_from_project(True), {})
        QgsProject.instance().clear()
        QgsProject.instance().layerTreeRoot().addChildNode(
            QgsLayerTreeLayer('missing', 'missing'))
        self.assertEqual(self.utils.get_all_vectors_from_project(), {})
        self.assertEqual(self.utils.get_all_rasters_from_project(), {})

    def test_clean_after_analysis(self):
        folder = os.path.dirname(support.temp_path('file'))
        self.utils.clean_after_analysis(SimpleNamespace(temp_dir=folder))
        self.assertFalse(os.path.isdir(folder))
        self.utils.clean_after_analysis(SimpleNamespace())

    def test_connection_errors_are_logged(self):
        metadata = mock.Mock()
        metadata.createConnection.side_effect = \
            QgsProviderConnectionException('refused')
        with mock.patch.object(
                self.utils, 'postgres_metadata',
                return_value=metadata), mock.patch.object(
                self.utils, 'log') as log:
            self.assertIsNone(self.utils.create_connection('name'))
            self.assertIsNone(self.utils.create_connection_from_uri('uri'))
        self.assertEqual(log.call_count, 2)

    def test_connection_for_database_passes_credentials(self):
        stored = []
        credentials = SimpleNamespace(
            put=lambda *values: stored.append(values))
        connection = SimpleNamespace(
            uri=lambda: "dbname='first' host=toolbox.invalid user='user'")
        with mock.patch.object(
                self.utils, 'server_credentials',
                return_value=('user', 'secret')), mock.patch.object(
                self.utils.QgsCredentials, 'instance',
                return_value=credentials), mock.patch.object(
                self.utils, 'create_connection_from_uri',
                side_effect=lambda uri: uri):
            uri = self.utils.connection_for_database(connection, 'second')
        self.assertIn("dbname='second'", uri)
        self.assertEqual(len(stored), 1)
        self.assertIn("dbname='second'", stored[0][0])
        self.assertEqual(stored[0][1:], ('user', 'secret'))

    def test_server_port_from_the_server(self):
        connection = SimpleNamespace(uri=lambda: "service='toolbox_service'")
        with mock.patch.dict(
                self.utils.server_info_cache,
                {connection.uri(): ('data', '5444', 'start')}):
            self.assertEqual(self.utils.server_port(connection), '5444')
            self.assertEqual(self.utils.database_name(connection), 'data')
        with mock.patch.object(self.utils, 'make_query', return_value=None):
            self.assertEqual(self.utils.server_port(connection), '')

    def test_password_required_with_unreadable_server_message(self):
        error = UnicodeDecodeError('utf-8', b'\xb3', 0, 1, 'invalid start')
        fake = SimpleNamespace(
            Error=RuntimeError, connect=mock.Mock(side_effect=error))
        with mock.patch.object(self.utils, 'psycopg2', fake):
            self.assertTrue(
                self.utils.password_required("service='toolbox_service'"))
        fake.connect.assert_called_once()

    def test_missing_psycopg2(self):
        with mock.patch.dict(sys.modules, {'psycopg2': None}):
            copy = support.module_copy(self.utils, 'utils_copy')
        self.assertIsNone(copy.psycopg2)
        self.assertTrue(copy.password_required("service='toolbox_service'"))

    def test_new_thread_alg(self):
        bar = self.utils.iface.messageBar()
        bar.clearWidgets()
        task = QuickTask('quick')
        thread = self.utils.NewThreadAlg(
            {'plugin_name': 'plugin', 'alg_name': 'algorithm'}, task, True)
        thread.start()
        self.assertTrue(support.wait_for(
            lambda: task.status() == QgsTask.TaskStatus.Complete))
        self.assertTrue(support.wait_for(lambda: bar.currentItem() is None))
        thread.task_ended_info()
        thread.update_progress()

    def test_new_thread_alg_cancel(self):
        bar = self.utils.iface.messageBar()
        bar.clearWidgets()
        task = WaitingTask('waiting')
        thread = self.utils.NewThreadAlg(
            {'plugin_name': 'plugin', 'alg_name': 'algorithm'}, task)
        thread.start()
        self.assertEqual(thread.prog.maximum(), 0)
        self.assertTrue(support.wait_for(
            lambda: task.status() == QgsTask.TaskStatus.Running))
        thread.btn_cancel.click()
        self.assertTrue(support.wait_for(
            lambda: task.status() == QgsTask.TaskStatus.Terminated))
        self.assertTrue(support.wait_for(lambda: bar.currentItem() is None))

    def test_progress_dialog(self):
        parent = QDialog()
        progress = self.utils.create_progress_bar(
            10, txt='Working', start_val=4, silent=True, parent=parent,
            width=320)
        self.assertEqual(progress.width(), 320)
        self.assertEqual(progress.labelText(), 'Working')
        self.assertEqual(progress.maximum(), 10)
        self.assertIn(self.utils.plugin_name, progress.windowTitle())
        self.assertFalse(progress.isVisible())
        self.assertFalse(
            self.utils.create_progress_bar(0, silent=True).isVisible())

    def test_server_credentials(self):
        asked = []
        stored = []
        answers = [(True, 'user', 'secret'), (False, 'user', '')]

        def get(realm: str, user: str, password: str) -> tuple:
            asked.append(realm)
            return answers[len(asked) - 1]

        credentials = SimpleNamespace(
            get=get, put=lambda *values: stored.append(values))
        uris = []
        for host in ('toolbox-first.invalid', 'toolbox-second.invalid'):
            uri = QgsDataSourceUri()
            uri.setConnection(host, '5432', 'data', 'user', '')
            uris.append(uri)
        service = QgsDataSourceUri()
        service.setConnection('toolbox_missing_service', 'data', 'user', '')
        with_password = QgsDataSourceUri()
        with_password.setConnection('host', '5432', 'data', 'user', 'secret')
        cache = self.utils.credentials_cache
        self.addCleanup(cache.clear)
        cache.clear()
        with mock.patch.object(
                self.utils.QgsCredentials, 'instance',
                return_value=credentials), mock.patch.object(
                self.utils, 'password_required', return_value=False):
            self.assertIsNone(self.utils.server_credentials(with_password))
            self.assertIsNone(self.utils.server_credentials(service))
            self.assertEqual(asked, [])
            for _ in range(2):
                self.assertEqual(
                    self.utils.server_credentials(uris[0]),
                    ('user', 'secret'))
            self.assertIsNone(self.utils.server_credentials(uris[1]))
        self.assertEqual(
            asked, [uri.connectionInfo(False) for uri in uris])
        self.assertEqual(stored, [(asked[0], 'user', 'secret')])

    def test_plugin_object(self):
        self.assertIs(self.utils.get_plugin_object(), support.plugin)


class UtilsDatabaseTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_utils'

    def tearDown(self):
        QgsProject.instance().clear()

    def test_check_connection(self):
        self.assertTrue(self.utils.check_connection(self.connection))
        uri = QgsDataSourceUri(support.TEST_URI)
        uri.setDatabase('toolbox_test_missing_database')
        missing = self.utils.create_connection_from_uri(uri.uri(False))
        self.assertFalse(self.utils.check_connection(missing))

    def test_make_query_logs_errors(self):
        self.utils.clear_sql_log()
        self.assertEqual(
            self.utils.make_query(self.connection, 'SELECT 1'), [[1]])
        self.assertIsNone(
            self.utils.make_query(self.connection, 'SELECT missing_column'))
        self.assertEqual(
            [bool(entry['error']) for entry in self.utils.sql_log],
            [False, True])
        self.assertIn('missing_column', self.utils.sql_log[1]['error'])

    def test_schema_names(self):
        names = self.utils.get_schema_names(self.connection)
        self.assertIn(self.SCHEMA, names)
        self.assertNotIn('public', names)
        self.assertNotIn('pg_catalog', names)
        self.assertIn(
            'public', self.utils.get_schema_names(self.connection, True))

    def test_schema_tables(self):
        self.execute(f'''
            CREATE VIEW {self.SCHEMA}.points_view AS
                SELECT * FROM {self.SCHEMA}.points;
            CREATE SCHEMA IF NOT EXISTS {self.SCHEMA}_empty;
        ''')
        try:
            tables = self.utils.get_schema_tables(self.connection)
        finally:
            self.execute(f'DROP SCHEMA {self.SCHEMA}_empty;\n')
        self.assertEqual(
            tables[self.SCHEMA],
            ['dem', 'mask', 'points', 'points_view', 'polygons'])
        self.assertEqual(tables[f'{self.SCHEMA}_empty'], [])
        self.assertNotIn('public', tables)

    def test_database_identity(self):
        uri = QgsDataSourceUri(support.TEST_URI)
        self.assertEqual(
            self.utils.database_name(self.connection), uri.database())
        self.assertEqual(self.utils.server_port(self.connection), uri.port())
        info = self.utils.server_info(self.connection)
        self.assertEqual(info[0], uri.database())
        self.assertEqual(
            self.utils.connection_uri(self.connection).database(),
            uri.database())

    def test_same_database(self):
        again = self.utils.create_connection_from_uri(support.TEST_URI)
        self.assertTrue(self.utils.same_database(self.connection, again))
        other = self.utils.connection_for_database(
            self.connection, 'postgres')
        self.assertTrue(self.utils.check_connection(other))
        self.assertEqual(self.utils.database_name(other), 'postgres')
        self.assertFalse(self.utils.same_database(self.connection, other))

    def test_database_identity_without_database_in_uri(self):
        uri = QgsDataSourceUri(support.TEST_URI)
        uri.setDatabase('')
        unnamed = self.utils.create_connection_from_uri(uri.uri(False))
        if not self.utils.check_connection(unnamed):
            self.skipTest('no default database for the test user')
        name = unnamed.executeSql('SELECT current_database()')[0][0]
        self.assertEqual(self.utils.database_name(unnamed), name)
        self.assertEqual(self.utils.server_port(unnamed), uri.port())
        self.assertTrue(self.utils.same_database(unnamed, unnamed))
        self.assertEqual(
            self.utils.same_database(unnamed, self.connection),
            name == self.utils.database_name(self.connection))

    def test_unreachable_server(self):
        uri = QgsDataSourceUri(support.TEST_URI)
        uri.setConnection(
            uri.host(), '1', '', uri.username(), uri.password())
        broken = self.utils.create_connection_from_uri(uri.uri(False))
        self.assertEqual(self.utils.database_name(broken), '')
        self.assertTrue(self.utils.same_database(broken, self.connection))
        self.assertEqual(self.utils.get_schema_names(broken), [])
        self.assertEqual(self.utils.get_schema_names(None), [])

    def test_saved_connections(self):
        self.assertIn(
            support.CONNECTION_NAME, self.utils.get_connection_names())
        saved = self.utils.create_connection(support.CONNECTION_NAME)
        self.assertTrue(self.utils.check_connection(saved))
        self.assertTrue(self.utils.same_database(self.connection, saved))

    def test_password_required(self):
        uri = QgsDataSourceUri(support.TEST_URI)
        info = uri.connectionInfo(True)
        if self.utils.psycopg2 is None:
            self.assertTrue(self.utils.password_required(info))
            return
        self.assertFalse(self.utils.password_required(info))
        uri.setDatabase('toolbox_test_missing_database')
        self.assertTrue(
            self.utils.password_required(uri.connectionInfo(True)))

    def test_postgis_layers(self):
        vector = self.utils.create_postgis_vector_layer(
            self.connection, self.SCHEMA, 'points', 'geom', 'named')
        self.assertTrue(vector.isValid())
        self.assertEqual(vector.name(), 'named')
        self.assertEqual(vector.featureCount(), 36)
        plain = self.utils.create_postgis_vector_layer(
            self.connection, self.SCHEMA, 'points')
        self.assertEqual(plain.name(), 'points')
        raster = self.utils.create_postgis_raster_layer(
            self.connection, self.SCHEMA, 'dem', 'dem     ||  x.y')
        self.assertTrue(raster.isValid())
        self.assertEqual(raster.name(), 'dem')
        self.assertEqual((raster.width(), raster.height()), (64, 64))

    def test_postgis_layers_in_project(self):
        vector = self.utils.create_postgis_vector_layer(
            self.connection, self.SCHEMA, 'points', 'geom')
        raster = self.utils.create_postgis_raster_layer(
            self.connection, self.SCHEMA, 'dem', 'dem')
        self.utils.add_vectors_to_project('Vectors', [vector])
        self.utils.add_rasters_to_project(
            'Rasters', [raster], postgis_raster=True)
        vectors = self.utils.get_all_vectors_from_project(True, True)
        self.assertEqual(list(vectors), ['points [Point] [EPSG:3857]'])
        self.assertEqual(self.utils.get_all_vectors_from_project(), {})
        rasters = self.utils.get_all_rasters_from_project(True)
        self.assertEqual(
            list(rasters), [f'dem     ||  {self.SCHEMA}.dem'])

    def test_active_db_label(self):
        label = QLabel()
        self.assertTrue(
            self.utils.get_active_db_info(self.connection, label, True))
        uri = QgsDataSourceUri(support.TEST_URI)
        self.assertIn(
            f'{uri.host()}:{uri.port()}, {uri.database()}', label.text())
        self.assertTrue(self.utils.get_active_db_info(self.connection, label))
        self.assertIn('#2ea043', label.text())


if __name__ == '__main__':
    unittest.main()
