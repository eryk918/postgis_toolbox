# -*- coding: utf-8 -*-
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from qgis.PyQt.QtCore import QItemSelectionModel
from qgis.PyQt.QtWidgets import QApplication, QDialog, QMessageBox
from qgis.core import QgsCoordinateReferenceSystem, QgsProject, \
    QgsVectorLayer

import support

ROLE = 'toolbox_test_tool_role'


class FakeCrsDialog:
    srid = 4326
    accepted = True

    def __init__(self, parent=None):
        self.selected = None

    def setCrs(self, crs) -> None:
        self.selected = crs

    def exec(self) -> int:
        return 1 if self.accepted else 0

    def crs(self) -> QgsCoordinateReferenceSystem:
        return QgsCoordinateReferenceSystem.fromEpsgId(self.srid)


class RegistryToolTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_tool'
    OTHER = 'toolbox_test_tool_b'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.module = support.plugin_module('TableRegistry.TableRegistry')
        cls.admin = support.plugin_module('TableRegistry.utils.admin_utils')
        cls.styles = support.plugin_module('TableRegistry.utils.style_utils')
        cls.registry_utils = support.plugin_module(
            'TableRegistry.utils.registry_utils')
        cls.execute(f'''
            DROP SCHEMA IF EXISTS {cls.OTHER} CASCADE;
            CREATE SCHEMA {cls.OTHER};
        ''')
        cls.drop_role()
        cls.connection.executeSql(f'CREATE ROLE {ROLE} NOLOGIN')
        cls.had_style_table = cls.styles.has_style_table(cls.connection)

    @classmethod
    def tearDownClass(cls):
        cls.execute(f'''
            DROP SCHEMA IF EXISTS {cls.OTHER} CASCADE;
            DROP SCHEMA IF EXISTS {cls.SCHEMA} CASCADE;
        ''')
        cls.drop_role()
        if cls.had_style_table:
            cls.connection.executeSql(f'''
                DELETE FROM {cls.styles.STYLE_TABLE}
                WHERE f_table_schema = '{cls.SCHEMA}'
            ''')
        else:
            cls.connection.executeSql(
                f'DROP TABLE IF EXISTS {cls.styles.STYLE_TABLE}')
        super().tearDownClass()

    @classmethod
    def drop_role(cls) -> None:
        if cls.connection.executeSql(
                f"SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}'"):
            cls.connection.executeSql(f'DROP OWNED BY {ROLE}')
            cls.connection.executeSql(f'DROP ROLE {ROLE}')

    def setUp(self):
        support.plugin.db = self.connection
        support.plugin.connection_name = support.CONNECTION_NAME
        self.registry = self.module.TableRegistry(support.plugin)
        with support.Messages() as messages:
            self.registry.run()
        self.assertEqual(messages.shown, [])
        self.dialog = self.registry.dlg

    def tearDown(self):
        self.wait()
        self.registry.close()
        QgsProject.instance().clear()
        support.plugin.db = self.connection

    def wait(self) -> None:
        self.assertTrue(support.wait_for(
            lambda: self.registry.task is None
            and not self.registry.health_refresh_needed))

    def copy(self, source: str, name: str, keys: bool = True) -> None:
        target = f'{self.SCHEMA}.{name}'
        if keys:
            self.execute(f'''
                CREATE TABLE {target}
                    (LIKE {self.SCHEMA}.{source} INCLUDING ALL);
                INSERT INTO {target} SELECT * FROM {self.SCHEMA}.{source};
            ''')
        else:
            self.execute(f'''
                CREATE TABLE {target} AS SELECT * FROM {self.SCHEMA}.{source};
            ''')
        self.registry.refresh()

    def select(self, *names, schema: str = '') -> None:
        table = self.dialog.tables_table
        table.clearSelection()
        flags = QItemSelectionModel.SelectionFlag.Select \
            | QItemSelectionModel.SelectionFlag.Rows
        for name in names:
            rows = [row for row in range(table.rowCount())
                    if table.item(row, 0).text() == (schema or self.SCHEMA)
                    and table.item(row, 1).text() == name]
            self.assertEqual(len(rows), 1, name)
            table.selectionModel().select(
                table.model().index(rows[0], 0), flags)
        self.assertEqual(len(self.dialog.selected_tables()), len(names))

    def run_action(self, action, *args, answer: bool = True):
        with support.Messages(answer) as messages:
            action(*args)
            self.wait()
        return messages

    def statements(self) -> list:
        return [entry['sql'] for entry in self.utils.sql_log
                if entry['sql'] != 'SELECT 1;']

    def infos(self, messages) -> list:
        return messages.texts(QMessageBox.Icon.Information)

    def details(self) -> dict:
        tree = self.dialog.details_tree
        sections = {}
        for index in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(index)
            sections[item.text(0)] = (item.text(1), [
                (item.child(row).text(0), item.child(row).text(1))
                for row in range(item.childCount())])
        return sections

    def section(self, key: str) -> tuple:
        dialog_module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        return self.details()[self.utils.tr(dialog_module.DETAIL_LABELS[key])]

    def names(self, schema: str = '') -> list:
        return [row[0] for row in self.query(f'''
            SELECT relname FROM pg_class AS relations
            JOIN pg_namespace AS namespaces
                ON namespaces.oid = relations.relnamespace
            WHERE namespaces.nspname = '{schema or self.SCHEMA}'
                AND relations.relkind IN ('r', 'v', 'm')
        ''')]

    def info(self, name: str, schema: str = ''):
        for info in self.registry_utils.load_tables(self.connection):
            if (info.schema, info.name) == (schema or self.SCHEMA, name):
                return info
        self.fail(f'{name} is not in the registry')

    def test_run_needs_a_connection(self):
        support.plugin.db = None
        registry = self.module.TableRegistry(support.plugin)
        with support.Messages() as messages:
            registry.run()
        self.assertEqual(len(messages.errors()), 1)
        self.assertIsNone(registry.dlg)
        registry.close()

    def test_actions_need_a_selected_table(self):
        registry = self.registry
        self.dialog.tables_table.clearSelection()
        self.utils.clear_sql_log()
        for action in (
                registry.export_table, registry.rename_table,
                registry.delete_table, registry.bulk_move,
                registry.bulk_export,
                registry.count_rows, registry.vacuum, registry.refresh_view,
                registry.add_primary_key, registry.create_spatial_index,
                registry.move_table, registry.copy_table,
                registry.copy_to_database, registry.edit_privileges,
                registry.manage_styles, registry.edit_comment,
                registry.edit_columns, registry.copy_ddl):
            with self.subTest(action=action.__name__):
                self.assertEqual(self.run_action(action).shown, [])
        self.assertEqual(self.statements(), [])

    def test_steps_need_their_dialogs(self):
        info = self.info('points')
        registry = self.registry
        self.utils.clear_sql_log()
        with support.Messages() as messages:
            registry.load_bulk_privileges([info], ROLE)
            registry.apply_bulk_privileges([info])
            registry.load_role_privileges(info, ROLE)
            registry.apply_privileges(info)
            registry.health_finished({})
            registry.apply_style(info, 1)
            registry.save_style(info)
            support.plugin.db = None
            registry.show_details(info)
        self.assertEqual(messages.shown, [])
        self.assertEqual(self.statements(), [])

    def test_layers_that_cannot_be_loaded(self):
        self.select('points')
        with mock.patch.object(
                self.registry, 'valid_layers',
                return_value=[]), mock.patch.object(
                self.module, 'export_vector') as export:
            self.run_action(self.registry.add_layer)
            self.run_action(self.registry.export_table)
        export.assert_not_called()
        self.assertEqual(QgsProject.instance().mapLayers(), {})

    def test_failed_tasks_are_reported(self):
        self.copy('points', 'failing')
        self.select('failing')
        with mock.patch.object(
                self.admin, 'vacuum_analyze', return_value=False):
            messages = self.run_action(self.registry.bulk_vacuum)
        self.assertIn('failing', messages.errors()[0])
        for action, function in (
                (self.registry.count_rows, 'count_rows'),
                (self.registry.check_geometries, 'invalid_geometries')):
            with self.subTest(function=function):
                self.select('failing')
                with mock.patch.object(
                        self.admin, function, return_value=None):
                    messages = self.run_action(action)
                self.assertEqual(len(messages.errors()), 1)
        self.select('failing')
        with mock.patch.object(
                self.admin, 'invalid_geometries',
                return_value=(5, [('1', 'reason')])):
            self.run_action(self.registry.check_geometries)
        self.assertEqual(
            [row[1] for row in self.section('invalid')[1]],
            ['5', '1', 'reason'])

    def test_schema_of_the_table_is_always_offered(self):
        self.copy('points', 'offered')
        self.select('offered')
        info = self.info('offered')
        offered = []

        def choose(parent, title, label, items, current, editable) -> tuple:
            offered.extend(items)
            return '', False

        with mock.patch.object(
                self.module, 'get_schema_names',
                lambda connection, public: ['public']):
            with mock.patch.object(
                    self.module.QInputDialog, 'getItem', choose):
                self.run_action(self.registry.bulk_move)
            with mock.patch.object(self.module, 'NewObjectDialog') as dialog:
                self.assertEqual(
                    self.registry.ask_target(info, 'title', 'name'),
                    (None, None))
        self.assertEqual(offered, [self.SCHEMA, 'public'])
        self.assertEqual(dialog.call_args.args[2], [self.SCHEMA, 'public'])

    def test_copy_to_unreachable_database(self):
        self.select('points')
        with mock.patch.object(
                self.module, 'check_connection',
                lambda connection: connection is self.connection):
            messages = self.copy_to(self.OTHER, 'unreachable')
        self.assertEqual(len(messages.errors()), 1)
        self.assertNotIn('unreachable', self.names(self.OTHER))

    def test_update_srid_needs_a_postgis_crs(self):
        self.copy('points', 'custom_crs')
        self.select('custom_crs')
        custom = QgsCoordinateReferenceSystem.fromProj(
            '+proj=tmerc +lat_0=1 +lon_0=2 +k=1 +x_0=3 +y_0=4 +ellps=GRS80 '
            '+units=m +no_defs')
        self.assertTrue(custom.isValid())
        self.assertFalse(custom.postgisSrid())
        dialog_class = type(
            'CrsDialog', (FakeCrsDialog,), {'crs': lambda dialog: custom})
        with mock.patch.object(
                self.module, 'QgsProjectionSelectionDialog', dialog_class):
            messages = self.run_action(self.registry.update_srid)
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(
            self.info('custom_crs').geometry_columns,
            [('geom', 'POINT', 3857, 2)])

    def test_privileges_failures(self):
        self.copy('points', 'denied_a')
        self.copy('points', 'denied_b')

        def grant(dialog) -> None:
            dialog.role_cbbx.setCurrentText(ROLE)
            dialog.checkboxes['SELECT'].setChecked(True)
            dialog.apply_requested.emit()

        with mock.patch.object(
                self.admin, 'apply_privileges', return_value=False):
            self.select('denied_a')
            messages = self.edit_privileges(grant)
            self.assertEqual(len(messages.errors()), 1)
            self.select('denied_a', 'denied_b')
            messages = self.edit_privileges(grant)
        self.assertEqual(len(messages.errors()), 1)
        self.assertIn('denied_a, denied_b', messages.errors()[0])

    def test_health_check_needs_a_connection(self):
        with mock.patch.object(
                self.module, 'check_connection', return_value=False):
            self.run_action(self.registry.health_check)
        self.assertIsNone(self.registry.health_dialog)

    def test_fix_that_starts_no_task(self):
        messages = self.run_action(
            self.registry.fix_finding, 'no_primary_key', self.SCHEMA,
            'points')
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertFalse(self.registry.health_refresh_needed)

    def test_style_failures(self):
        info = self.info('points')
        registry = self.registry
        failing = SimpleNamespace(
            name=lambda: 'layer',
            importNamedStyle=lambda document: (False, 'broken'),
            saveStyleToDatabaseV2=lambda *values: (object(), ''))
        old = SimpleNamespace(
            name=lambda: 'layer',
            saveStyleToDatabase=lambda *values: 'not saved')
        with support.Messages() as messages, mock.patch.object(
                self.module.QInputDialog, 'getText',
                return_value=('style', True)), mock.patch.object(
                self.module, 'QgsMapLayer',
                SimpleNamespace(SaveStyleResults=object)):
            registry.styles_dialog = SimpleNamespace(
                selected_layer=lambda: failing)
            with mock.patch.object(
                    self.styles, 'style_qml', return_value='<qgis/>'):
                registry.apply_style(info, 1)
            registry.save_style(info)
            registry.styles_dialog = SimpleNamespace(
                selected_layer=lambda: old)
            registry.save_style(info)
            registry.styles_dialog = None
            with mock.patch.object(
                    self.styles, 'set_default_style',
                    return_value=False), mock.patch.object(
                    self.styles, 'rename_style',
                    return_value=False), mock.patch.object(
                    self.styles, 'delete_style', return_value=False):
                registry.set_default_style(info, 1, 'geom')
                registry.rename_style(info, 1, 'old')
                registry.delete_style(info, 1, 'old')
        errors = messages.errors()
        self.assertEqual(len(errors), 6)
        self.assertIn('broken', errors[0])
        self.assertIn(self.utils.tr('Unknown error'), errors[1])
        self.assertIn('not saved', errors[2])
        self.assertEqual(len(messages.questions()), 1)

    def test_column_failures(self):
        self.copy('points', 'stubborn')
        self.select('stubborn')

        def steps(dialog) -> None:
            dialog.edit_requested.emit('name')
            dialog.delete_requested.emit('geom')
            dialog.delete_requested.emit('name')

        with mock.patch.object(
                self.admin, 'alter_column',
                return_value=False), mock.patch.object(
                self.admin, 'drop_column', return_value=False):
            messages = self.edit_columns(
                steps, [('name', 'text', True, '')], [True, False, True])
        self.assertEqual(len(messages.errors()), 2)
        self.assertEqual(len(messages.questions()), 3)
        self.assertEqual(self.columns('stubborn'), ['id', 'name', 'geom'])

    def test_lists_tables_and_details(self):
        self.assertTrue(self.dialog.isVisible())
        self.assertIn(
            self.utils.database_name(self.connection),
            self.dialog.active_db_label.text())
        self.assertIsNone(self.registry.selected())
        self.assertEqual(self.registry.selected_many(), [])
        self.select('points')
        self.assertEqual(self.registry.selected().name, 'points')
        for key in ('size', 'index_size', 'maintenance', 'owner',
                    'primary_key', 'geometry', 'columns', 'indexes'):
            with self.subTest(key=key):
                self.section(key)
        self.assertEqual(self.section('primary_key')[0], 'id')
        self.assertEqual(len(self.section('columns')[1]), 3)
        self.select('dem')
        self.assertEqual(len(self.section('raster')[1]), 4)
        self.select('points', 'dem')
        self.assertIsNone(self.registry.selected())
        self.assertEqual(len(self.registry.selected_many()), 2)
        self.assertEqual(self.section('selection')[0], '2')

    def test_layer_uris(self):
        uris = self.registry.layer_uris(self.info('points'))
        self.assertEqual(
            [(provider, name) for provider, _, name in uris],
            [('postgres', 'points')])
        self.assertIn(f'table="{self.SCHEMA}"."points" (geom)', uris[0][1])
        provider, uri, _ = self.registry.layer_uris(self.info('dem'))[0]
        self.assertEqual(provider, 'postgresraster')
        self.assertIn(f'table="{self.SCHEMA}"."dem"', uri)
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.two_geometries AS
                SELECT id, geom, ST_Buffer(geom, 1)::geometry(Polygon, 3857)
                    AS area FROM {self.SCHEMA}.points;
        ''')
        info = self.info('two_geometries')
        self.assertEqual(
            sorted(name for _, _, name in self.registry.layer_uris(info)),
            ['two_geometries (area)', 'two_geometries (geom)'])
        self.assertEqual(
            [layer.isValid() for layer in self.registry.build_layers(info)],
            [True, True])

    def test_add_layers(self):
        self.execute(
            f'CREATE TABLE {self.SCHEMA}.plain (id serial PRIMARY KEY)')
        self.registry.refresh()
        self.select('points', 'dem', 'plain')
        messages = self.run_action(self.registry.add_layer)
        self.assertEqual(messages.shown, [])
        root = QgsProject.instance().layerTreeRoot()
        vectors = root.findGroup(self.utils.VECTORS_LAYERS_GROUP)
        rasters = root.findGroup(self.utils.RASTERS_LAYERS_GROUP)
        self.assertEqual(
            sorted(node.name() for node in vectors.findLayers()),
            ['plain', 'points'])
        self.assertEqual(
            [node.name() for node in rasters.findLayers()], ['dem'])
        missing = self.registry_utils.TableInfo(self.SCHEMA, 'missing', 'r', 0)
        missing.geometry_columns = [('geom', 'POINT', 3857, 2)]
        with support.Messages() as messages:
            self.assertEqual(self.registry.valid_layers(missing), [])
        self.assertEqual(len(messages.errors()), 1)

    def test_export(self):
        self.select('points')
        for result, infos, errors in (
                ((None, '', None), 0, 0), ((False, 'reason', None), 0, 1),
                ((True, 'file.gpkg', None), 1, 0),
                ((True, 'file.gpkg', support.memory_layer('exported')), 1, 0)):
            with self.subTest(result=result[:2]), mock.patch.object(
                    self.module, 'export_vector',
                    return_value=result) as export:
                messages = self.run_action(self.registry.export_table)
                self.assertEqual(export.call_args[0][0].name(), 'points')
                self.assertEqual(len(self.infos(messages)), infos)
                self.assertEqual(len(messages.errors()), errors)
        self.assertEqual(
            [layer.name() for layer
             in QgsProject.instance().mapLayers().values()], ['exported'])
        self.select('dem')
        with mock.patch.object(
                self.module, 'export_raster',
                return_value=(None, '', None)) as export:
            self.run_action(self.registry.export_table)
        export.assert_called_once()

    def test_rename(self):
        self.copy('points', 'to_rename')
        self.select('to_rename')
        asked = []

        def run_dialog(dialog, function, existing) -> None:
            asked.append(existing)
            function('renamed')

        with mock.patch.object(
                self.module.DBManagerAdd_UI, 'run_dialog', run_dialog):
            messages = self.run_action(self.registry.rename_table)
        self.assertIn('points', asked[0])
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertIn('renamed', self.names())
        self.assertNotIn('to_rename', self.names())
        self.select('renamed')
        with mock.patch.object(
                self.module.DBManagerAdd_UI, 'run_dialog',
                lambda dialog, function, existing: function('points')):
            messages = self.run_action(self.registry.rename_table)
        self.assertEqual(len(messages.errors()), 1)

    def test_delete(self):
        self.copy('points', 'to_delete')
        self.select('to_delete')
        messages = self.run_action(self.registry.delete_table, answer=False)
        self.assertEqual(len(messages.shown), 1)
        self.assertIn('to_delete', self.names())
        messages = self.run_action(self.registry.delete_table)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertNotIn('to_delete', self.names())

    def test_delete_many(self):
        names = [f'to_delete_{number}' for number in range(12)]
        self.execute(''.join(
            f'CREATE TABLE {self.SCHEMA}.{name} (id integer);'
            for name in names))
        self.registry.refresh()
        self.select(*names)
        messages = self.run_action(self.registry.delete_table)
        question = messages.questions()[0]
        self.assertIn(
            self.utils.tr('and {0} more').format(2), question)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(
            [name for name in self.names() if name in names], [])
        self.assertFalse(self.dialog.busy)

    def test_bulk_report(self):
        with support.Messages() as messages:
            self.registry.report_bulk(3, ['first', 'second'], 'done')
            self.registry.report_bulk(3, [], 'done')
        self.assertIn('first, second', messages.errors()[0])
        self.assertEqual(self.infos(messages), ['done'])

    def test_bulk_vacuum(self):
        self.copy('points', 'vacuum_a')
        self.copy('points', 'vacuum_b')
        self.execute(f'''
            CREATE VIEW {self.SCHEMA}.vacuum_view AS
                SELECT * FROM {self.SCHEMA}.points;
        ''')
        self.registry.refresh()
        self.select('vacuum_view')
        messages = self.run_action(self.registry.bulk_vacuum)
        self.assertEqual(len(self.infos(messages)), 1)
        self.select('vacuum_a', 'vacuum_b', 'vacuum_view')
        self.utils.clear_sql_log()
        messages = self.run_action(self.registry.bulk_vacuum)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(messages.errors(), [])
        self.assertIn('2', self.infos(messages)[0])

    def test_bulk_move(self):
        self.copy('points', 'move_a')
        self.copy('points', 'move_b')
        self.select('move_a', 'move_b')
        offered = []

        def choose(parent, title, label, items, current, editable) -> tuple:
            offered.extend(items)
            return self.OTHER, True

        with mock.patch.object(
                self.module.QInputDialog, 'getItem',
                return_value=('', False)):
            self.run_action(self.registry.bulk_move)
        self.assertIn('move_a', self.names())
        with mock.patch.object(self.module.QInputDialog, 'getItem', choose):
            messages = self.run_action(self.registry.bulk_move)
        self.assertIn('public', offered)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(
            sorted(name for name in self.names(self.OTHER)
                   if name.startswith('move_')), ['move_a', 'move_b'])
        self.select('move_a', 'move_b', schema=self.OTHER)
        with mock.patch.object(self.module.QInputDialog, 'getItem', choose):
            messages = self.run_action(self.registry.bulk_move)
        self.assertEqual(messages.shown, [])

    def geopackage_layers(self, path: str) -> dict:
        layer = QgsVectorLayer(path, 'exported', 'ogr')
        layers = {}
        for sublayer in layer.dataProvider().subLayers():
            name = sublayer.split('!!::!!')[1]
            layers[name] = QgsVectorLayer(
                f'{path}|layername={name}', name, 'ogr').featureCount()
        return layers

    def test_bulk_export(self):
        export = support.plugin_module('TableRegistry.utils.export_utils')
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.export_plain AS
                SELECT id, name FROM {self.SCHEMA}.points;
            CREATE TABLE {self.SCHEMA}.export_two AS
                SELECT id, geom, ST_Buffer(geom, 1)::geometry(Polygon, 3857)
                    AS area FROM {self.SCHEMA}.points;
            ALTER TABLE {self.SCHEMA}.export_two ADD PRIMARY KEY (id);
            CREATE TABLE {self.SCHEMA}.export_twin AS
                SELECT * FROM {self.SCHEMA}.polygons;
            CREATE TABLE {self.OTHER}.export_twin AS
                SELECT * FROM {self.SCHEMA}.points;
        ''')
        self.addCleanup(
            self.execute, f'DROP TABLE {self.OTHER}.export_twin')
        self.registry.refresh()
        path = support.temp_path('exported')
        file_name = mock.patch.object(
            self.module.QFileDialog, 'getSaveFileName',
            return_value=(path, ''))
        self.select('points', 'export_plain')
        with mock.patch.object(
                self.module.QFileDialog, 'getSaveFileName',
                return_value=('', '')):
            messages = self.run_action(self.registry.export_table)
        self.assertEqual(messages.shown, [])
        with file_name:
            messages = self.run_action(self.registry.export_table)
        path += '.gpkg'
        self.assertEqual(messages.errors(), [])
        self.assertIn(path, self.infos(messages)[0])
        self.assertNotIn('GeoTIFF', self.infos(messages)[0])
        self.assertEqual(
            self.geopackage_layers(path), {'points': 36, 'export_plain': 36})
        self.assertEqual(
            self.utils.read_setting('registry/export_path'), path)
        self.select('export_two', 'export_twin', 'dem')
        table = self.dialog.tables_table
        flags = QItemSelectionModel.SelectionFlag.Select \
            | QItemSelectionModel.SelectionFlag.Rows
        for row in range(table.rowCount()):
            if (table.item(row, 0).text(), table.item(row, 1).text()) \
                    == (self.OTHER, 'export_twin'):
                table.selectionModel().select(
                    table.model().index(row, 0), flags)
        with mock.patch.object(
                self.module.QFileDialog, 'getSaveFileName',
                return_value=(path, '')):
            with mock.patch.object(
                    self.module.os, 'remove', side_effect=OSError):
                messages = self.run_action(self.registry.export_table)
            self.assertEqual(len(messages.errors()), 1)
            self.assertIn('points', self.geopackage_layers(path))
            messages = self.run_action(self.registry.export_table)
        self.assertEqual(messages.errors(), [])
        self.assertIn('GeoTIFF', self.infos(messages)[0])
        self.assertEqual(self.geopackage_layers(path), {
            'export_two (geom)': 36, 'export_two (area)': 36,
            f'{self.SCHEMA}.export_twin': 4, f'{self.OTHER}.export_twin': 36})
        raster = export.raster_file_path(path, 'dem')
        self.assertTrue(os.path.isfile(raster))
        self.assertEqual(
            export.raster_file_path('C:/out/all.gpkg', 'a b/c'),
            'C:/out/all_a_b_c.tif')
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.export_fid AS
                SELECT 'same'::text AS fid, 7 AS "FID_2", name, geom
                FROM {self.SCHEMA}.points;
            CREATE VIEW {self.SCHEMA}.export_view AS
                SELECT name, geom FROM {self.SCHEMA}.polygons;
        ''')
        self.registry.refresh()
        special = support.temp_path('special.gpkg')
        for name in ('export_fid', 'export_view'):
            self.assertTrue(export.export_to_geopackage(
                self.connection, self.info(name), special, name))
        self.assertEqual(
            self.geopackage_layers(special),
            {'export_fid': 36, 'export_view': 4})
        written = QgsVectorLayer(
            f'{special}|layername=export_fid', 'written', 'ogr')
        self.assertEqual(
            written.fields().names(), ['fid_3', 'fid', 'FID_2', 'name'])
        self.assertEqual(
            {feature['fid'] for feature in written.getFeatures()}, {'same'})
        self.assertEqual(
            QgsVectorLayer(f'{special}|layername=export_view', 'written',
                           'ogr').fields().names(), ['fid', 'name'])
        self.assertEqual(export.free_feature_id(['id', 'name']), 'fid')
        missing = self.info('points')
        missing.name = 'export_missing'
        self.assertFalse(export.export_to_geopackage(
            self.connection, missing, path, 'export_missing'))
        missing_raster = self.info('dem')
        missing_raster.name = 'export_missing'
        self.assertFalse(export.export_to_geopackage(
            self.connection, missing_raster, path, 'export_missing'))
        blocked = os.path.join(support.temp_path('no_folder'), 'file.gpkg')
        self.assertFalse(export.export_to_geopackage(
            self.connection, self.info('points'), blocked, 'points'))
        self.assertFalse(export.export_to_geopackage(
            self.connection, self.info('dem'), blocked, 'dem'))
        self.select('points', 'export_plain')
        with mock.patch.object(
                self.module.QFileDialog, 'getSaveFileName',
                return_value=(blocked, '')):
            messages = self.run_action(self.registry.export_table)
        self.assertEqual(len(messages.errors()), 1)
        self.assertIn('export_plain', messages.errors()[0])

    def test_count_rows(self):
        self.select('points')
        messages = self.run_action(self.registry.count_rows)
        self.assertEqual(messages.shown, [])
        self.assertEqual(self.section('exact_rows')[0], '36')
        self.assertEqual(
            self.dialog.details_tree.topLevelItem(0).text(1), '36')

    def test_vacuum_and_refresh_view(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.matview_source AS
                SELECT * FROM {self.SCHEMA}.points;
            CREATE MATERIALIZED VIEW {self.SCHEMA}.stored AS
                SELECT * FROM {self.SCHEMA}.matview_source;
            DELETE FROM {self.SCHEMA}.matview_source WHERE id > 10;
        ''')
        self.registry.refresh()
        self.select('matview_source')
        messages = self.run_action(self.registry.vacuum)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertFalse(self.registry.progress_timer.isActive())
        self.select('stored')
        messages = self.run_action(self.registry.refresh_view)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.rows('stored'), 10)
        self.select('points')
        messages = self.run_action(self.registry.refresh_view)
        self.assertEqual(len(messages.errors()), 1)

    def test_primary_key_and_spatial_index(self):
        self.copy('points', 'bare', False)
        self.select('bare')
        info = self.info('bare')
        messages = self.run_action(self.registry.add_primary_key)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertIn('pk_id', self.infos(messages)[0])
        self.assertEqual(
            self.admin.primary_key_columns(self.connection, info), ['pk_id'])
        self.select('bare')
        self.utils.clear_sql_log()
        messages = self.run_action(self.registry.add_primary_key)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertFalse(any(
            'ADD COLUMN' in entry['sql'] for entry in self.utils.sql_log))
        messages = self.run_action(self.registry.create_spatial_index)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertTrue(
            self.admin.has_spatial_index(self.connection, info, 'geom'))
        self.select('bare')
        self.utils.clear_sql_log()
        messages = self.run_action(self.registry.create_spatial_index)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertFalse(any(
            'CREATE INDEX' in entry['sql'] for entry in self.utils.sql_log))

    def test_ask_target(self):
        info = self.info('points')
        dialog_class = self.module.NewObjectDialog
        seen = []

        def accept(dialog) -> QDialog.DialogCode:
            seen.append((dialog.schema_name(), dialog.object_name(), [
                dialog.schema_cbbx.itemText(index)
                for index in range(dialog.schema_cbbx.count())]))
            return QDialog.DialogCode.Accepted

        with mock.patch.object(dialog_class, 'exec', accept):
            self.assertEqual(
                self.registry.ask_target(info, 'Copy', 'points_copy'),
                (self.SCHEMA, 'points_copy'))
        self.assertEqual(seen[0][:2], (self.SCHEMA, 'points_copy'))
        self.assertIn('public', seen[0][2])
        self.assertIn(self.OTHER, seen[0][2])
        with mock.patch.object(
                dialog_class, 'exec',
                return_value=QDialog.DialogCode.Rejected):
            self.assertEqual(
                self.registry.ask_target(info, 'Copy', 'points_copy'),
                (None, None))

    def test_move_and_copy(self):
        self.copy('points', 'single')
        self.select('single')
        for target in ((None, None), (self.SCHEMA, 'single')):
            with mock.patch.object(
                    self.registry, 'ask_target', return_value=target):
                messages = self.run_action(self.registry.move_table)
                self.assertEqual(messages.shown, [])
                messages = self.run_action(self.registry.copy_table) \
                    if target[0] is None else messages
                self.assertEqual(messages.shown, [])
        with mock.patch.object(
                self.registry, 'ask_target',
                return_value=(self.SCHEMA, 'single_copy')):
            messages = self.run_action(self.registry.copy_table)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.rows('single_copy'), 36)
        self.select('single')
        with mock.patch.object(
                self.registry, 'ask_target',
                return_value=(self.SCHEMA, 'single_copy')):
            messages = self.run_action(self.registry.copy_table)
            self.assertEqual(len(messages.errors()), 1)
            self.select('single')
            messages = self.run_action(self.registry.move_table)
            self.assertEqual(len(messages.errors()), 1)
        self.select('single')
        with mock.patch.object(
                self.registry, 'ask_target',
                return_value=(self.OTHER, 'single_moved')):
            messages = self.run_action(self.registry.move_table)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertIn('single_moved', self.names(self.OTHER))
        self.assertNotIn('single', self.names())

    def test_copy_dialog_lists(self):
        dialog = self.module.CopyDialog(
            'object', [support.CONNECTION_NAME], 'copied')
        self.assertIsNone(self.registry.target_connection(''))
        self.registry.fill_copy_databases(dialog, '')
        self.assertEqual(dialog.database(), '')
        dialog.database_changed.connect(
            lambda name, database: self.registry.fill_copy_schemas(
                dialog, name, database))
        self.registry.fill_copy_databases(dialog, support.CONNECTION_NAME)
        self.assertEqual(
            dialog.database(), self.utils.database_name(self.connection))
        self.assertEqual(dialog.schema(), 'public')
        self.assertNotEqual(dialog.schema_cbbx.findText(self.OTHER), -1)
        target = self.registry.target_connection(
            support.CONNECTION_NAME, 'postgres')
        self.assertEqual(self.utils.database_name(target), 'postgres')

    def copy_to(self, schema: str, name: str, overwrite: bool = False):
        def accept(dialog) -> QDialog.DialogCode:
            dialog.schema_cbbx.setCurrentText(schema)
            dialog.name_lineedit.setText(name)
            dialog.overwrite_chkbox.setChecked(overwrite)
            return QDialog.DialogCode.Accepted

        with mock.patch.object(self.module.CopyDialog, 'exec', accept):
            return self.run_action(self.registry.copy_to_database)

    def test_copy_to_database(self):
        self.select('points')
        with mock.patch.object(
                self.module.CopyDialog, 'exec',
                return_value=QDialog.DialogCode.Rejected):
            messages = self.run_action(self.registry.copy_to_database)
        self.assertEqual(messages.shown, [])
        messages = self.copy_to(self.SCHEMA, 'points')
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(self.rows('points'), 36)
        messages = self.copy_to(self.OTHER, 'points_copied')
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.scalar(
            f'SELECT count(*) FROM {self.OTHER}.points_copied'), 36)
        self.select('points')
        messages = self.copy_to(self.OTHER, 'points_copied')
        self.assertEqual(len(messages.errors()), 1)
        self.select('points')
        messages = self.copy_to(self.OTHER, 'points_copied', True)
        self.assertEqual(len(self.infos(messages)), 1)
        self.select('dem')
        messages = self.copy_to(self.OTHER, 'dem_copied')
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.scalar(
            f'SELECT count(*) FROM {self.OTHER}.dem_copied'), 4)
        with mock.patch.object(
                self.module, 'get_connection_names', return_value=[]):
            self.select('points')
            messages = self.run_action(self.registry.copy_to_database)
        self.assertEqual(len(messages.errors()), 1)

    def test_check_geometries(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.broken (
                id serial PRIMARY KEY, geom geometry(Polygon, 3857));
            INSERT INTO {self.SCHEMA}.broken (geom) VALUES
                (ST_GeomFromText(
                    'POLYGON((0 0, 10 10, 10 0, 0 10, 0 0))', 3857)),
                (ST_MakeEnvelope(0, 0, 1, 1, 3857));
        ''')
        self.registry.refresh()
        self.select('polygons')
        messages = self.run_action(self.registry.check_geometries)
        self.assertEqual(messages.shown, [])
        text, rows = self.section('invalid')
        self.assertTrue(text)
        self.assertEqual(rows, [])
        self.select('broken')
        self.run_action(self.registry.check_geometries)
        rows = self.section('invalid')[1]
        self.assertEqual(rows[0][1], '1')
        self.assertEqual(rows[1][0], '1')
        self.assertIn('Self-intersection', rows[1][1])
        self.select('dem')
        self.utils.clear_sql_log()
        self.run_action(self.registry.check_geometries)
        self.run_action(self.registry.update_srid)
        self.run_action(self.registry.force_geometry_type, 'POINT')
        self.assertFalse(any(
            'ST_IsValid' in entry['sql'] or 'ALTER' in entry['sql']
            for entry in self.utils.sql_log))

    def test_update_srid(self):
        self.copy('points', 'srid_points')
        self.select('srid_points')
        dialog_class = type('CrsDialog', (FakeCrsDialog,), {})
        with mock.patch.object(
                self.module, 'QgsProjectionSelectionDialog', dialog_class):
            dialog_class.accepted = False
            messages = self.run_action(self.registry.update_srid)
            self.assertEqual(messages.shown, [])
            dialog_class.accepted = True
            messages = self.run_action(self.registry.update_srid)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertIn('4326', self.infos(messages)[0])
        self.assertEqual(
            self.info('srid_points').geometry_columns,
            [('geom', 'POINT', 4326, 2)])

    def test_force_geometry_type(self):
        self.copy('polygons', 'forced')
        self.select('forced')
        messages = self.run_action(
            self.registry.force_geometry_type, 'MULTIPOLYGON', answer=False)
        self.assertEqual(len(messages.shown), 1)
        self.assertEqual(
            self.info('forced').geometry_columns[0][1], 'POLYGON')
        messages = self.run_action(
            self.registry.force_geometry_type, 'MULTIPOLYGON')
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(
            self.info('forced').geometry_columns[0][1], 'MULTIPOLYGON')
        self.select('forced')
        messages = self.run_action(self.registry.force_geometry_type, 'POINT')
        self.assertEqual(len(messages.errors()), 1)

    def test_raster_tools(self):
        self.copy('dem', 'raw', False)
        self.select('raw')
        self.assertEqual(self.info('raw').raster_srid, 0)
        messages = self.run_action(self.registry.add_raster_constraints)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.info('raw').raster_srid, 3857)
        self.select('raw')
        messages = self.run_action(self.registry.build_overviews, 8)
        self.assertEqual(len(messages.questions()), 0)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(
            [name for _, name, _ in self.info('raw').overviews],
            ['o_2_raw', 'o_4_raw', 'o_8_raw'])
        self.select('raw')
        self.assertEqual(len(self.section('overviews')[1]), 3)
        self.utils.clear_sql_log()
        messages = self.run_action(
            self.registry.build_overviews, 8, answer=False)
        self.assertEqual(len(messages.shown), 1)
        self.assertEqual(self.statements(), [])
        messages = self.run_action(self.registry.retile, 64)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.rows('raw_64'), 1)
        self.select('raw')
        messages = self.run_action(self.registry.retile, 64)
        self.assertEqual(len(messages.errors()), 1)
        self.select('points')
        self.utils.clear_sql_log()
        self.run_action(self.registry.build_overviews, 8)
        self.run_action(self.registry.add_raster_constraints)
        self.run_action(self.registry.retile, 64)
        self.assertEqual(self.statements(), [])

    def edit_privileges(self, steps) -> list:
        seen = []

        def run(dialog) -> int:
            seen.append(dialog)
            steps(dialog)
            return 0

        with mock.patch.object(self.module.PrivilegesDialog, 'exec', run):
            messages = self.run_action(self.registry.edit_privileges)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(self.registry.privileges_dialog)
        return messages

    def test_privileges(self):
        self.copy('points', 'granted')
        self.select('granted')
        info = self.info('granted')
        user = self.admin.table_owner(self.connection, info)

        def grant(dialog) -> None:
            self.assertEqual(dialog.selected_owner(), user)
            self.assertFalse(dialog.schema_scope())
            dialog.role_cbbx.setCurrentText(ROLE)
            self.assertEqual(dialog.checked_privileges(), set())
            dialog.set_privileges({'SELECT', 'INSERT'})
            dialog.apply_requested.emit()
            self.assertEqual(
                dialog.checked_privileges(), {'SELECT', 'INSERT'})
            dialog.set_privileges({'SELECT'})
            dialog.apply_requested.emit()

        messages = self.edit_privileges(grant)
        self.assertEqual(len(self.infos(messages)), 2)
        self.assertEqual(
            self.admin.role_privileges(self.connection, info, ROLE),
            {'SELECT'})
        self.assertIn((ROLE, 'SELECT'), self.section('privileges')[1])

        def change_owner(dialog) -> None:
            dialog.role_cbbx.setCurrentText(ROLE)
            self.assertEqual(dialog.checked_privileges(), {'SELECT'})
            dialog.owner_cbbx.setCurrentText(ROLE)
            dialog.apply_requested.emit()

        messages = self.edit_privileges(change_owner)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(self.admin.table_owner(self.connection, info), ROLE)
        self.assertEqual(self.section('owner')[0], ROLE)

    def test_schema_privileges(self):
        schema = f'{self.SCHEMA}_p'
        self.execute(f'''
            DROP SCHEMA IF EXISTS {schema} CASCADE;
            CREATE SCHEMA {schema};
            CREATE TABLE {schema}.first (id integer);
            CREATE TABLE {schema}.second (id integer);
            GRANT UPDATE ON {schema}.first TO {ROLE};
        ''')
        self.registry.refresh()
        self.select('first', schema=schema)

        def grant(dialog) -> None:
            dialog.role_cbbx.setCurrentText(ROLE)
            dialog.schema_radio.setChecked(True)
            self.assertEqual(dialog.checked_privileges(), set())
            self.assertNotIn('UPDATE', dialog.unchecked_privileges())
            dialog.checkboxes['SELECT'].setChecked(True)
            dialog.default_chkbox.setChecked(True)
            dialog.apply_requested.emit()
            self.assertEqual(dialog.checked_privileges(), {'SELECT'})

        try:
            messages = self.edit_privileges(grant)
            self.assertEqual(len(self.infos(messages)), 1)
            self.assertEqual(
                self.admin.schema_role_privileges(
                    self.connection, schema, ROLE), ({'SELECT'}, {'UPDATE'}))
            self.connection.executeSql(
                f'CREATE TABLE {schema}.third (id integer)')
            third = self.registry_utils.TableInfo(schema, 'third', 'r', 0)
            self.assertEqual(
                self.admin.role_privileges(self.connection, third, ROLE),
                {'SELECT'})
        finally:
            self.connection.executeSql(f'DROP SCHEMA {schema} CASCADE')

    def test_bulk_privileges(self):
        self.copy('points', 'bulk_a')
        self.copy('points', 'bulk_b')
        self.connection.executeSql(
            f'GRANT DELETE ON {self.SCHEMA}.bulk_a TO {ROLE}')
        self.select('bulk_a', 'bulk_b')

        def grant(dialog) -> None:
            self.assertFalse(dialog.scope_groupbox.isEnabled())
            dialog.role_cbbx.setCurrentText(ROLE)
            self.assertEqual(dialog.checked_privileges(), set())
            self.assertNotIn('DELETE', dialog.unchecked_privileges())
            dialog.checkboxes['SELECT'].setChecked(True)
            dialog.apply_requested.emit()

        messages = self.edit_privileges(grant)
        self.assertEqual(len(self.infos(messages)), 1)
        self.assertEqual(
            [self.admin.role_privileges(
                self.connection, self.info(name), ROLE)
             for name in ('bulk_a', 'bulk_b')],
            [{'DELETE', 'SELECT'}, {'SELECT'}])

    def findings(self) -> list:
        tree = self.registry.health_dialog.findings_tree
        return [(tree.topLevelItem(index).data(0, 0x0100),
                 tree.topLevelItem(index).child(row).text(0))
                for index in range(tree.topLevelItemCount())
                for row in range(tree.topLevelItem(index).childCount())]

    def test_health_check_and_fixes(self):
        self.copy('points', 'unhealthy', False)
        self.copy('dem', 'unhealthy_raster', False)
        name = f'{self.SCHEMA}.unhealthy'
        messages = self.run_action(self.registry.health_check)
        self.assertEqual(messages.shown, [])
        health = self.registry.health_dialog
        self.assertTrue(health.isVisible())
        self.assertTrue(health.refresh_btn.isEnabled())
        for check in ('no_primary_key', 'no_spatial_index'):
            self.assertIn((check, name), self.findings())
        self.assertIn(
            ('raster_no_constraints', f'{name}_raster'), self.findings())
        self.assertTrue(self.registry.show_finding(self.SCHEMA, 'unhealthy'))
        self.assertEqual(self.registry.selected().name, 'unhealthy')
        with support.Messages() as messages:
            self.assertFalse(
                self.registry.show_finding(self.SCHEMA, 'missing'))
            self.registry.fix_finding(
                'no_primary_key', self.SCHEMA, 'missing')
        self.assertEqual(len(messages.errors()), 2)
        fixes = (('no_primary_key', 'unhealthy'),
                 ('no_spatial_index', 'unhealthy'),
                 ('never_analyzed', 'unhealthy'),
                 ('raster_no_constraints', 'unhealthy_raster'))
        for check, table in fixes:
            with self.subTest(check=check):
                messages = self.run_action(
                    self.registry.fix_finding, check, self.SCHEMA, table)
                self.assertEqual(len(self.infos(messages)), 1)
                self.assertEqual(messages.errors(), [])
                self.assertNotIn(
                    (check, f'{self.SCHEMA}.{table}'), self.findings())
                self.assertFalse(self.registry.health_refresh_needed)
        with support.Messages() as messages:
            self.registry.fix_finding(
                'unused_indexes', self.SCHEMA, 'unhealthy')
            self.assertIsNone(self.registry.task)
        self.assertFalse(self.registry.health_refresh_needed)
        self.assertEqual(messages.shown, [])
        health.refresh_requested.emit()
        self.assertFalse(health.refresh_btn.isEnabled())
        self.wait()
        self.assertTrue(health.refresh_btn.isEnabled())
        with support.Messages() as messages:
            self.registry.health_finished(None)
        self.assertEqual(len(messages.errors()), 1)
        self.registry.close()
        self.assertFalse(health.isVisible())

    def manage_styles(self, steps, answer: bool = True):
        def run(dialog) -> int:
            steps(dialog)
            return 0

        with mock.patch.object(self.module.StylesDialog, 'exec', run):
            return self.run_action(self.registry.manage_styles, answer=answer)

    def test_styles(self):
        self.copy('points', 'styled')
        layer = self.vector_layer('styled')
        QgsProject.instance().addMapLayer(layer)
        self.select('styled')
        info = self.info('styled')
        self.assertEqual(self.registry.table_layers(info), [layer])
        self.assertEqual(
            self.registry.table_layers(self.info('points')), [])
        get_text = self.module.QInputDialog

        def names() -> list:
            return [style[1] for style
                    in self.styles.table_styles(self.connection, info)]

        def steps(dialog) -> None:
            table = dialog.styles_table
            self.assertIs(dialog.selected_layer(), layer)
            self.assertEqual(table.rowCount(), 0)
            for name in (' first ', 'second', '  '):
                with mock.patch.object(
                        get_text, 'getText', return_value=(name, True)):
                    dialog.save_btn.click()
            with mock.patch.object(
                    get_text, 'getText', return_value=('third', False)):
                dialog.save_btn.click()
            self.assertEqual(names(), ['first', 'second'])
            self.assertEqual(table.rowCount(), 2)
            table.selectRow(1)
            style_id = dialog.selected_style()[0]
            dialog.default_btn.click()
            self.assertEqual(names(), ['second', 'first'])
            table.selectRow(0)
            self.assertEqual(dialog.selected_style()[0], style_id)
            layer.setOpacity(0.5)
            dialog.apply_btn.click()
            self.assertEqual(layer.opacity(), 1.0)
            with mock.patch.object(
                    get_text, 'getText', return_value=('renamed', True)):
                dialog.rename_btn.click()
            self.assertEqual(names(), ['renamed', 'first'])
            table.selectRow(0)
            with mock.patch.object(
                    get_text, 'getText', return_value=('renamed', True)):
                dialog.rename_btn.click()
            dialog.delete_btn.click()
            self.assertEqual(names(), ['first'])

        messages = self.manage_styles(steps)
        self.assertEqual(messages.errors(), [])
        self.assertEqual(len(messages.questions()), 1)
        self.assertEqual(self.section('styles')[1][0][0], 'first')
        self.assertIsNone(self.registry.styles_dialog)

        def keep(dialog) -> None:
            dialog.styles_table.selectRow(0)
            dialog.delete_btn.click()
            self.registry.apply_style(info, -1)

        messages = self.manage_styles(keep, False)
        self.assertEqual(len(messages.questions()), 1)
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(names(), ['first'])

    def test_comment(self):
        self.copy('points', 'commented')
        self.select('commented')
        dialog = self.module.QInputDialog
        with mock.patch.object(
                dialog, 'getMultiLineText', return_value=('ignored', False)):
            messages = self.run_action(self.registry.edit_comment)
        self.assertEqual(messages.shown, [])
        with mock.patch.object(
                dialog, 'getMultiLineText',
                return_value=(" it's a comment ", True)) as asked:
            messages = self.run_action(self.registry.edit_comment)
        self.assertEqual(asked.call_args[0][3], '')
        self.assertEqual(len(self.infos(messages)), 1)
        info = self.info('commented')
        self.assertEqual(
            self.registry_utils.table_comment(self.connection, info),
            "it's a comment")
        self.select('commented')
        self.assertEqual(self.section('comment')[0], "it's a comment")
        with mock.patch.object(
                dialog, 'getMultiLineText',
                return_value=("it's a comment", True)) as asked:
            messages = self.run_action(self.registry.edit_comment)
        self.assertEqual(asked.call_args[0][3], "it's a comment")
        self.assertEqual(messages.shown, [])

    def edit_columns(self, steps, definitions: list, answer: bool = True):
        def run(dialog) -> int:
            steps(dialog)
            return 0

        def fill(dialog) -> QDialog.DialogCode:
            definition = definitions.pop(0)
            if definition is None:
                return QDialog.DialogCode.Rejected
            name, column_type, not_null, default = definition
            if dialog.name_lineedit.isEnabled():
                dialog.name_lineedit.setText(name)
                dialog.type_cbbx.setEditText(column_type)
                dialog.default_lineedit.setText(default)
            dialog.not_null_chkbox.setChecked(not_null)
            return QDialog.DialogCode.Accepted

        with mock.patch.object(self.module.ColumnsDialog, 'exec', run), \
                mock.patch.object(self.module.ColumnDialog, 'exec', fill):
            messages = self.run_action(
                self.registry.edit_columns, answer=answer)
        self.assertEqual(definitions, [])
        return messages

    def test_columns(self):
        self.copy('points', 'edited')
        self.select('edited')

        def listed(dialog) -> list:
            table = dialog.columns_table
            return [table.item(row, 0).text()
                    for row in range(table.rowCount())]

        def steps(dialog) -> None:
            self.assertEqual(listed(dialog), ['id', 'name', 'geom'])
            dialog.add_requested.emit()
            dialog.add_requested.emit()
            dialog.add_requested.emit()
            self.assertEqual(listed(dialog), ['id', 'name', 'geom', 'note'])
            dialog.edit_requested.emit('note')
            dialog.edit_requested.emit('note')
            dialog.edit_requested.emit('missing')
            self.assertEqual(listed(dialog), ['id', 'name', 'geom', 'label'])
            dialog.edit_requested.emit('geom')
            dialog.delete_requested.emit('missing')
            dialog.delete_requested.emit('name')
            dialog.delete_requested.emit('geom')
            self.assertEqual(listed(dialog), ['id', 'label'])

        messages = self.edit_columns(steps, [
            None, ('note', 'text', True, 'none'),
            ('note', 'text', False, ''), None,
            ('label', 'character varying(10)', False, ''),
            ('ignored', 'text', True, 'ignored')])
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(len(messages.questions()), 3)
        info = self.info('edited')
        self.assertEqual(
            self.admin.column_definitions(self.connection, info)[1:],
            [('label', 'character varying(10)', False, '')])
        self.assertEqual(info.geometry_columns, [])
        self.assertEqual(self.registry.selected().name, 'edited')
        self.assertIsNone(self.registry.columns_dialog)

    def test_columns_are_kept_without_confirmation(self):
        self.copy('points', 'kept_columns')
        self.copy('dem', 'kept_raster')
        self.select('kept_columns')

        def steps(dialog) -> None:
            dialog.delete_requested.emit('name')

        messages = self.edit_columns(steps, [], False)
        self.assertEqual(len(messages.questions()), 1)
        self.assertEqual(
            self.columns('kept_columns'), ['id', 'name', 'geom'])
        self.select('kept_raster')
        messages = self.edit_columns(
            lambda dialog: dialog.delete_requested.emit('rast'), [])
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(messages.questions(), [])
        self.assertEqual(self.columns('kept_raster'), ['rid', 'rast'])

    def test_copy_ddl(self):
        self.select('points')
        messages = self.run_action(self.registry.copy_ddl)
        self.assertEqual(len(messages.shown), 1)
        ddl = messages.shown[0][2]
        self.assertTrue(
            ddl.startswith(f'CREATE TABLE "{self.SCHEMA}"."points"'))
        self.assertEqual(QApplication.clipboard().text(), ddl)
        with mock.patch.object(
                self.admin, 'table_ddl', return_value=None):
            messages = self.run_action(self.registry.copy_ddl)
        self.assertEqual(len(messages.errors()), 1)

    def test_preview(self):
        dialog = self.dialog
        dialog.details_tabs.setCurrentWidget(dialog.preview_tab)
        self.assertEqual(dialog.preview_table.rowCount(), 0)
        self.assertIsNone(dialog.preview_key)
        self.select('points')
        self.assertEqual(dialog.preview_key, (self.SCHEMA, 'points'))
        self.assertTrue(dialog.busy)
        self.wait()
        table = dialog.preview_table
        self.assertEqual(table.rowCount(), 36)
        self.assertEqual(
            [table.horizontalHeaderItem(column).text()
             for column in range(table.columnCount())],
            ['id', 'name', 'geom'])
        self.assertTrue(table.item(0, 2).text().startswith('POINT('))
        self.assertIn('36', dialog.preview_label.text())
        self.utils.clear_sql_log()
        dialog.update_preview()
        self.assertIsNone(self.registry.task)
        self.select('dem')
        self.wait()
        self.assertEqual(table.rowCount(), 4)
        self.select('points', 'dem')
        self.assertEqual(table.rowCount(), 0)
        label = dialog.preview_label.text()
        self.registry.preview_finished(self.info('points'), (['id'], [[1]]))
        self.assertEqual(table.rowCount(), 0)
        dialog.start_preview(self.info('points'))
        self.registry.preview_finished(self.info('points'), None)
        self.assertNotEqual(dialog.preview_label.text(), label)

    def test_busy_registry_ignores_new_tasks(self):
        self.select('points')
        with support.Messages() as messages:
            self.registry.count_rows()
            task = self.registry.task
            self.assertIsNotNone(task)
            self.assertTrue(self.dialog.busy)
            self.assertFalse(self.dialog.refresh_btn.isEnabled())
            self.registry.vacuum()
            self.registry.run_health_check()
            self.registry.show_preview(self.info('points'))
            self.assertIs(self.registry.task, task)
            self.wait()
        self.assertFalse(self.dialog.busy)
        self.assertTrue(self.dialog.refresh_btn.isEnabled())
        self.assertEqual(messages.shown, [])
        self.assertEqual(self.section('exact_rows')[0], '36')

    def test_progress(self):
        self.registry.poll_progress()
        self.assertFalse(self.registry.progress_timer.isActive())
        task = mock.Mock()
        self.registry.task = task
        try:
            self.registry.progress_sql = 'SELECT 5, 20;'
            self.registry.poll_progress()
            task.setProgress.assert_called_once_with(25)
            self.assertEqual(self.dialog.progress_bar.value(), 25)
            self.registry.progress_sql = 'SELECT 5, 0;'
            self.registry.poll_progress()
            self.registry.progress_sql = 'SELECT 1 WHERE false;'
            self.registry.poll_progress()
            self.assertEqual(task.setProgress.call_count, 1)
            self.registry.bulk_progress(task, 'Dropping', 12, 25.0)
            self.assertEqual(
                self.dialog.progress_label.text(), 'Dropping (3/12)')
            self.registry.bulk_progress(mock.Mock(), 'Other', 12, 50.0)
            self.assertEqual(
                self.dialog.progress_label.text(), 'Dropping (3/12)')
            self.registry.progress_timer.start()
            self.registry.progress_sql = 'SELECT broken;'
            self.registry.poll_progress()
            self.assertFalse(self.registry.progress_timer.isActive())
        finally:
            self.registry.task = None
            self.registry.progress_sql = None

    def test_window_follows_the_active_database(self):
        self.registry.sync_active_db()
        self.assertTrue(self.dialog.isVisible())
        self.connection.executeSql(
            f'CREATE TABLE {self.SCHEMA}.added_later (id integer)')
        self.registry.sync_active_db()
        self.select('added_later')
        support.plugin.db = None
        self.registry.sync_active_db()
        self.assertFalse(self.dialog.isVisible())
        self.registry.refresh()
        self.assertEqual(self.dialog.tables_table.rowCount(), 0)


if __name__ == '__main__':
    unittest.main()
