# -*- coding: utf-8 -*-
import os
import unittest
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

from osgeo import gdal
from qgis.core import Qgis, QgsApplication, QgsProject, \
    QgsVectorFileWriter, QgsVectorLayer

import support


def flat(sql: str) -> str:
    return ' '.join(sql.split())


def tile_size(tile: bytes) -> tuple:
    path = f'/vsimem/{uuid4().hex}.tif'
    gdal.FileFromMemBuffer(path, tile)
    dataset = gdal.Open(path)
    size = dataset.RasterXSize, dataset.RasterYSize
    del dataset
    gdal.Unlink(path)
    return size


class ImportUtilsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raster = support.plugin_module('ImportRaster.utils.raster_utils')
        cls.vector = support.plugin_module('ImportVector.utils.vector_utils')
        cls.raster_path = support.raster_file('source')

    def test_tile_batches(self):
        tiles = [b'x' * 10] * 5
        self.assertEqual(
            [len(batch) for batch
             in self.raster.iter_tile_batches(iter(tiles), 25)], [3, 2])
        self.assertEqual(
            [len(batch) for batch
             in self.raster.iter_tile_batches(iter(tiles), 1)], [1] * 5)
        self.assertEqual(
            [len(batch) for batch
             in self.raster.iter_tile_batches(iter(tiles))], [5])
        self.assertEqual(list(self.raster.iter_tile_batches(iter([]))), [])

    def test_count_tiles(self):
        self.assertEqual(
            self.raster.count_raster_tiles(self.raster_path, 32, 32), 4)
        self.assertEqual(
            self.raster.count_raster_tiles(self.raster_path, 30, 30), 9)
        self.assertEqual(
            self.raster.count_raster_tiles(self.raster_path, 256, 256), 1)
        self.assertEqual(
            self.raster.count_raster_tiles('missing.tif', 32, 32), 0)

    def test_tiles(self):
        tiles = list(self.raster.iter_raster_tiles(self.raster_path, 32, 32))
        self.assertEqual([tile_size(tile) for tile in tiles], [(32, 32)] * 4)
        uneven = self.raster.iter_raster_tiles(
            self.raster_path, 48, 48, False)
        self.assertEqual(
            [tile_size(tile) for tile in uneven],
            [(48, 48), (16, 48), (48, 16), (16, 16)])
        self.assertEqual(
            list(self.raster.iter_raster_tiles('missing.tif', 32, 32)), [])

    def test_compression_makes_tiles_smaller(self):
        compressed = next(self.raster.iter_raster_tiles(
            self.raster_path, 64, 64, True))
        plain = next(self.raster.iter_raster_tiles(
            self.raster_path, 64, 64, False))
        self.assertLess(len(compressed), len(plain))

    def test_whole_raster(self):
        with open(self.raster_path, 'rb') as raster_file:
            content = raster_file.read()
        self.assertEqual(
            list(self.raster.iter_whole_raster(self.raster_path)), [content])

    def test_raster_sql(self):
        self.assertEqual(
            flat(self.raster.make_sql_create_raster_table('s', 't')),
            'CREATE TABLE "s"."t" ("rid" serial PRIMARY KEY, "rast" raster);')
        self.assertEqual(
            flat(self.raster.make_sql_create_raster_gist('s', 't')),
            'CREATE INDEX "t_rast_gist_idx" ON "s"."t" '
            'USING GIST (ST_ConvexHull("rast"));')
        self.assertEqual(
            flat(self.raster.make_sql_insert_rasters(
                's', 't', 3857, [b'\x01\x02', b'\xff'])),
            'INSERT INTO "s"."t" ("rast") VALUES '
            "(ST_FromGDALRaster('\\x0102'::bytea, 3857)), "
            "(ST_FromGDALRaster('\\xff'::bytea, 3857));")
        self.assertIn(
            "AddRasterConstraints( 's', 't', 'rast',",
            flat(self.raster.make_sql_add_raster_constraints('s', 't')))

    def test_temporary_copy(self):
        path = self.vector.save_temporary_copy(support.memory_layer('copied'))
        self.assertTrue(path.endswith('.gpkg'))
        layer = QgsVectorLayer(path, 'copied', 'ogr')
        self.assertTrue(layer.isValid())
        self.assertEqual(layer.featureCount(), 3)
        self.assertNotEqual(layer.fields().lookupField('fid'), -1)

    def test_temporary_copy_failure(self):
        failure = (QgsVectorFileWriter.WriterError.ErrCreateDataSource, 'no')
        with mock.patch.object(
                self.vector.QgsVectorFileWriter, 'writeAsVectorFormatV3',
                return_value=failure):
            self.assertIsNone(self.vector.save_temporary_copy(
                support.memory_layer('not_copied')))

    def test_gdal_drivers_are_enabled_when_missing(self):
        with mock.patch.object(
                self.raster, 'make_query',
                side_effect=[[['PNG']], []]) as query:
            self.assertTrue(self.raster.ensure_gdal_drivers(None))
        self.assertEqual(
            query.call_args.args[1], self.raster.enable_gdal_drivers_query)
        with mock.patch.object(
                self.raster, 'make_query', side_effect=[[[None]], None]):
            self.assertFalse(self.raster.ensure_gdal_drivers(None))

    def test_tile_that_cannot_be_cut(self):
        with mock.patch.object(
                self.raster.gdal, 'Translate',
                side_effect=RuntimeError('no tile')), mock.patch.object(
                self.raster, 'log') as log:
            self.assertEqual(list(self.raster.iter_raster_tiles(
                self.raster_path, 32, 32)), [])
        log.assert_called_once()

    def test_drop_raster_table_failures(self):
        self.assertFalse(self.raster.drop_raster_table(None, 's', 't'))
        with mock.patch.object(
                self.raster, 'make_query',
                side_effect=[[['s', 'o_2_t']], None]) as query:
            self.assertFalse(self.raster.drop_raster_table(None, 's', 't'))
        self.assertEqual(query.call_count, 2)

    def test_overviews_steps(self):
        with mock.patch.object(
                self.raster, 'make_query', return_value=[]) as query:
            self.assertTrue(
                self.raster.create_raster_overviews(None, 's', 't'))
            self.assertEqual(query.call_count, 44)
            self.assertIn('2048', query.call_args_list[-3].args[1])
        with mock.patch.object(
                self.raster, 'make_query', side_effect=[[], None]):
            self.assertFalse(self.raster.create_raster_overviews(
                None, 's', 't', levels=[2]))
        for answers, queries in (([True], 0), ([False, True], 4)):
            with self.subTest(answers=answers):
                task = SimpleNamespace(
                    cancel_detection=mock.Mock(side_effect=answers))
                with mock.patch.object(
                        self.raster, 'make_query', return_value=[]) as query:
                    self.assertFalse(self.raster.create_raster_overviews(
                        None, 's', 't', levels=[2, 4], base_class=task))
                self.assertEqual(query.call_count, queries)

    def test_duplicate_id_column(self):
        plain = support.vector_file('plain')
        self.assertEqual(
            self.vector.check_for_duplicate_id_column(plain), plain)
        for field in ('id', 'ID'):
            with self.subTest(field=field):
                source = support.vector_file(
                    f'with_{field}', f'{field}:integer&field=name:string')
                path = self.vector.check_for_duplicate_id_column(source)
                self.assertNotEqual(path, source)
                names = QgsVectorLayer(path, 'x', 'ogr').fields().names()
                self.assertIn(f'old_{field}', names)
                self.assertNotIn(field, names)

    def test_none_geometry_types(self):
        layer = support.memory_layer('table', geometry='None')
        self.assertIn(layer.wkbType(), self.vector.none_geometry_types)
        self.assertNotIn(
            Qgis.WkbType.Point, self.vector.none_geometry_types)


class ImportDatabaseTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_import'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.raster = support.plugin_module('ImportRaster.utils.raster_utils')
        cls.raster_tool = support.plugin_module('ImportRaster.ImportRaster')
        cls.vector_tool = support.plugin_module('ImportVector.ImportVector')
        cls.registry = support.plugin_module(
            'TableRegistry.utils.registry_utils')

    def setUp(self):
        self.utils.iface.messageBar().clearWidgets()

    def tearDown(self):
        QgsProject.instance().clear()

    def raster_task(self, jobs: list, **options):
        parameters = {
            'jobs': jobs, 'tile_width': 32, 'tile_height': 32,
            'destination_schema': self.SCHEMA, 'q_overwrite': False,
            'q_pyramids': False, 'q_make_tiles': True, 'q_compress': True,
            'q_add_to_project': False, 'checked_overview': [2]}
        parameters.update(options)
        return self.raster_tool.RasterImporter(
            'raster import', support.plugin, parameters)

    def raster_job(self, table: str, **options) -> dict:
        return {
            'input_file': support.raster_file(table, **options),
            'srid': 3857, 'layer_name': table, 'destination_table': table}

    def vector_task(self, files: list, tables: list, **options):
        parameters = {
            'input_files': files, 'drop_fid': [False] * len(files),
            'layer_names': tables,
            'layer_types': [int(Qgis.WkbType.Point)] * len(files),
            'destination_schema': self.SCHEMA, 'destination_tables': tables,
            'q_add_to_project': False, 'q_create_index': True,
            'q_lower_case': True, 'q_drop_length': False,
            'q_overwrite': False, 'q_force_singlepart': False}
        parameters.update(options)
        return self.vector_tool.VectorImporter(
            'vector import', support.plugin, parameters)

    def table_info(self, name: str):
        for info in self.registry.load_tables(self.connection):
            if (info.schema, info.name) == (self.SCHEMA, name):
                return info
        self.fail(f'{name} was not imported')

    def group_layers(self, group_name: str) -> list:
        group = QgsProject.instance().layerTreeRoot().findGroup(group_name)
        return [] if group is None \
            else [node.layer() for node in group.findLayers()]

    def message_levels(self) -> list:
        return [item.level() for item
                in self.utils.iface.messageBar().items()]

    def test_gdal_drivers(self):
        self.assertTrue(self.raster.ensure_gdal_drivers(self.connection))
        self.assertFalse(self.raster.ensure_gdal_drivers(None))

    def test_raster_table_without_raster_column(self):
        with mock.patch.object(self.raster, 'log') as log:
            self.raster.log_raster_table_info(
                self.connection, self.SCHEMA, 'points')
        self.assertEqual(log.call_args.args[1], Qgis.MessageLevel.Warning)

    def test_raster_import_stops_without_connection(self):
        task = self.raster_task([self.raster_job('unreachable')])
        for name in ('create_connection_from_uri', 'ensure_gdal_drivers'):
            with self.subTest(step=name), mock.patch.object(
                    self.raster_tool, name, return_value=None):
                self.assertFalse(task.run())
        self.assertEqual(self.relation_kind('unreachable'), '')

    def test_raster_import_failing_steps(self):
        broken = 'SELECT missing_column'
        for step in ('make_sql_insert_rasters', 'make_sql_create_raster_gist',
                     'make_sql_add_raster_constraints'):
            with self.subTest(step=step), mock.patch.object(
                    self.raster_tool, step, return_value=broken):
                task = self.raster_task([self.raster_job('half_done')])
                self.assertFalse(task.run())
                self.assertEqual(len(task.failed), 1)
                self.assertEqual(self.relation_kind('half_done'), '')
        with mock.patch.object(
                self.raster_tool, 'drop_raster_table', return_value=False):
            task = self.raster_task(
                [self.raster_job('half_done')], q_overwrite=True)
            self.assertFalse(task.run())
        self.assertEqual(self.relation_kind('half_done'), '')

    def test_raster_import_cancelled(self):
        task = self.raster_task([self.raster_job('cancelled')])
        task.cancel()
        self.assertFalse(task.run())
        self.assertEqual(self.relation_kind('cancelled'), '')
        insert = self.raster_tool.make_sql_insert_rasters
        for step in ('raster_insert', 'make_sql_insert_rasters'):
            with self.subTest(step=step):
                task = self.raster_task([self.raster_job('cancelled')])

                def cancel(*values, task=task, step=step):
                    task.cancel()
                    return insert(*values) if values else False

                target = task if step == 'raster_insert' else self.raster_tool
                with mock.patch.object(target, step, cancel):
                    self.assertFalse(task.run())
                self.assertEqual(task.failed, [])
                self.assertEqual(self.relation_kind('cancelled'), '')
        task.finished(False)
        self.assertEqual(self.message_levels(), [Qgis.MessageLevel.Info])

    def test_raster_import_of_two_files(self):
        task = self.raster_task(
            [self.raster_job('pair_a'), self.raster_job('pair_b')])
        self.assertTrue(task.run())
        task.finished(True)
        self.assertEqual(self.message_levels(), [Qgis.MessageLevel.Success])
        self.assertIn('2', self.utils.iface.messageBar().items()[0].text())

    def test_vector_import_cancelled(self):
        path = support.vector_file('stopped')
        task = self.vector_task([path], ['stopped'])
        with mock.patch.object(
                self.vector_tool, 'create_connection_from_uri',
                return_value=None):
            self.assertFalse(task.run())
        task = self.vector_task([path], ['stopped'])
        export = task.export_layer

        def cancel(*values) -> bool:
            done = export(*values)
            task.cancel()
            return done

        with mock.patch.object(task, 'export_layer', cancel):
            self.assertFalse(task.run())
        self.assertEqual(self.rows('stopped'), 3)
        self.assertFalse(task.run())
        task.finished(False)
        self.assertEqual(self.message_levels(), [Qgis.MessageLevel.Info])

    def test_raster_import_tiled(self):
        task = self.raster_task([self.raster_job('tiled')])
        self.assertTrue(task.run())
        self.assertEqual(task.progress(), 100)
        info = self.table_info('tiled')
        self.assertEqual(self.rows('tiled'), 4)
        self.assertEqual(info.raster_srid, 3857)
        self.assertEqual(tuple(info.block_size), (32, 32))
        self.assertEqual(info.num_bands, 1)
        self.assertEqual(self.scalar(f'''
            SELECT (ST_SummaryStatsAgg(rast, 1, true)).mean
            FROM {self.SCHEMA}.tiled
        '''), 10)
        self.assertIn(
            'tiled_rast_gist_idx',
            dict(self.registry.table_indexes(self.connection, info)))
        task.finished(True)
        self.assertEqual(
            self.group_layers(self.utils.RASTERS_LAYERS_GROUP), [])
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Success])

    def test_raster_import_untiled_without_compression(self):
        task = self.raster_task(
            [self.raster_job('whole')], q_make_tiles=False, q_compress=False)
        self.assertTrue(task.run())
        self.assertEqual(self.rows('whole'), 1)
        self.assertEqual(
            tuple(self.table_info('whole').block_size), (64, 64))

    def test_raster_import_with_overviews(self):
        task = self.raster_task(
            [self.raster_job('pyramid')], q_pyramids=True,
            checked_overview=[2, 4])
        self.assertTrue(task.run())
        self.assertEqual(
            [name for _, name, _ in self.table_info('pyramid').overviews],
            ['o_2_pyramid', 'o_4_pyramid'])
        again = self.raster_task(
            [self.raster_job('pyramid')], q_overwrite=True)
        self.assertTrue(again.run())
        self.assertEqual(self.table_info('pyramid').overviews, [])
        self.assertEqual(self.relation_kind('o_2_pyramid'), '')

    def test_raster_import_keeps_existing_table(self):
        self.assertTrue(self.raster_task([self.raster_job('kept')]).run())
        task = self.raster_task([self.raster_job('kept')], tile_width=16)
        self.assertFalse(task.run())
        self.assertEqual(len(task.failed), 1)
        self.assertEqual(self.rows('kept'), 4)
        task.finished(False)
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Critical])

    def test_raster_import_of_several_files(self):
        broken = {'input_file': 'missing.tif', 'srid': 3857,
                  'layer_name': 'broken', 'destination_table': 'broken'}
        jobs = [self.raster_job('first'), broken,
                self.raster_job('rgba', bands=4)]
        task = self.raster_task(jobs, q_add_to_project=True)
        self.assertTrue(task.run())
        self.assertEqual(
            [job['layer_name'] for job in task.imported], ['first', 'rgba'])
        self.assertEqual(
            [job['layer_name'] for job in task.failed], ['broken'])
        self.assertEqual(self.relation_kind('broken'), '')
        self.assertEqual(self.table_info('rgba').num_bands, 4)
        task.finished(True)
        layers = {layer.name(): layer for layer
                  in self.group_layers(self.utils.RASTERS_LAYERS_GROUP)}
        self.assertEqual(sorted(layers), ['first', 'rgba'])
        self.assertEqual(layers['rgba'].renderer().alphaBand(), 4)
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Warning])

    def test_vector_import(self):
        task = self.vector_task(
            [support.vector_file('Imported', 'Name:string')], ['imported'],
            q_add_to_project=True)
        self.assertTrue(task.run())
        info = self.table_info('imported')
        self.assertEqual(self.rows('imported'), 3)
        self.assertEqual(info.geometry_columns, [('geom', 'POINT', 3857, 2)])
        self.assertEqual(
            self.registry.primary_key(self.connection, info), 'id')
        self.assertIn('name', self.columns('imported'))
        self.assertNotIn('Name', self.columns('imported'))
        self.assertIn(
            'imported_geom_idx',
            dict(self.registry.table_indexes(self.connection, info)))
        task.finished(True)
        layers = self.group_layers(self.utils.VECTORS_LAYERS_GROUP)
        self.assertEqual([layer.name() for layer in layers], ['imported'])
        self.assertEqual(layers[0].featureCount(), 3)
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Success])

    def test_vector_import_options(self):
        task = self.vector_task(
            [support.vector_file('Options', 'Name:string')], ['options'],
            q_create_index=False, q_lower_case=False)
        self.assertTrue(task.run())
        info = self.table_info('options')
        self.assertIn('Name', self.columns('options'))
        self.assertNotIn(
            'options_geom_idx',
            dict(self.registry.table_indexes(self.connection, info)))

    def test_vector_import_renames_id_column(self):
        task = self.vector_task(
            [support.vector_file('ids', 'id:integer&field=name:string')],
            ['with_id'])
        self.assertTrue(task.run())
        self.assertIn('old_id', self.columns('with_id'))
        self.assertEqual(
            self.registry.primary_key(
                self.connection, self.table_info('with_id')), 'id')

    def test_vector_import_of_project_layer(self):
        vector = support.plugin_module('ImportVector.utils.vector_utils')
        path = vector.save_temporary_copy(support.memory_layer('temporary'))
        task = self.vector_task([path], ['temporary'], drop_fid=[True])
        self.assertTrue(task.run())
        self.assertEqual(self.rows('temporary'), 3)
        self.assertNotIn('fid', self.columns('temporary'))

    def test_vector_import_without_geometry(self):
        path = support.vector_file('plain', geometry='None')
        task = self.vector_task(
            [path], ['plain_table'],
            layer_types=[int(Qgis.WkbType.NoGeometry)],
            q_add_to_project=True)
        self.assertTrue(task.run())
        self.assertEqual(self.rows('plain_table'), 3)
        self.assertNotIn('geom', self.columns('plain_table'))
        task.finished(True)
        layers = self.group_layers(self.utils.VECTORS_LAYERS_GROUP)
        self.assertEqual([layer.isValid() for layer in layers], [True])

    def test_vector_import_of_several_files(self):
        files = [support.vector_file('one'), support.vector_file('two')]
        task = self.vector_task(files, ['one', 'two'])
        self.assertTrue(task.run())
        self.assertEqual((self.rows('one'), self.rows('two')), (3, 3))
        self.assertEqual(task.progress(), 100)

    def test_vector_import_overwrite(self):
        path = support.vector_file('twice', count=5)
        self.assertTrue(self.vector_task([path], ['twice']).run())
        task = self.vector_task([support.vector_file('twice')], ['twice'])
        self.assertFalse(task.run())
        self.assertEqual(self.rows('twice'), 5)
        task.finished(False)
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Critical])
        task = self.vector_task(
            [support.vector_file('twice')], ['twice'], q_overwrite=True)
        self.assertTrue(task.run())
        self.assertEqual(self.rows('twice'), 3)

    def wait_for_tasks(self) -> None:
        self.assertTrue(support.wait_for(
            lambda: QgsApplication.taskManager().countActiveTasks() == 0))

    def test_dialogs_follow_a_changed_database(self):
        self.addCleanup(
            support.plugin.set_active_db, self.connection,
            support.CONNECTION_NAME)
        cases = (
            ('ImportVector.UI.import_vector_ui', 'ImportVector_UI',
             self.vector_tool.ImportVector),
            ('ImportRaster.UI.import_raster_ui', 'ImportRaster_UI',
             self.raster_tool.ImportRaster))
        for module_name, class_name, tool in cases:
            with self.subTest(dialog=class_name):
                support.plugin.db = None
                module = support.plugin_module(module_name)
                dialog = getattr(module, class_name)(tool(support.plugin))
                dialog.setup_dialog()
                self.assertFalse(dialog.destination_groupbox.isEnabled())
                with mock.patch.object(
                        support.plugin, 'run_db_config',
                        lambda parent: setattr(
                            support.plugin, 'db', self.connection),
                        create=True):
                    dialog.change_db()
                self.assertTrue(dialog.destination_groupbox.isEnabled())
                self.assertNotEqual(
                    dialog.schema_cbbx.findText(self.SCHEMA), -1)
                with mock.patch.object(
                        support.plugin, 'run_db_config',
                        lambda parent: support.plugin.disconnect_db(),
                        create=True):
                    dialog.change_db()
                self.assertFalse(dialog.destination_groupbox.isEnabled())

    def test_vector_dialog_runs_the_import(self):
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        support.plugin.db = self.connection
        project = QgsProject.instance()
        project.addMapLayer(support.memory_layer('Scratch Layer'))
        dialog = module.ImportVector_UI(
            self.vector_tool.ImportVector(support.plugin))
        dialog.setup_dialog()
        self.assertTrue(dialog.destination_groupbox.isEnabled())
        self.assertIn(self.SCHEMA, [
            dialog.schema_cbbx.itemText(index)
            for index in range(dialog.schema_cbbx.count())])
        self.assertEqual(dialog.schema_cbbx.findText('public'), -1)
        dialog.select_vector_file(support.vector_file('From File'))
        dialog.vector_layer_cbbx.setCheckedItems(list(dialog.vector_dict))
        dialog.schema_cbbx.setCurrentText(self.SCHEMA)
        dialog.add_project_chkbox.setChecked(True)
        dialog.overwrite_chkbox.setChecked(False)
        dialog.validate_fields()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.wait_for_tasks()
        tables = dialog.param_dict['destination_tables']
        self.assertEqual(len(tables), 2)
        for table in tables:
            with self.subTest(table=table):
                self.assertEqual(self.rows(table), 3)
        self.assertEqual(
            dict(zip(dialog.param_dict['layer_names'],
                     ['fid' in self.columns(table) for table in tables])),
            {'Scratch Layer': False, 'From File': True})
        self.assertEqual(
            self.utils.read_setting('import_vector/schema'), self.SCHEMA)
        self.assertEqual(
            len(self.group_layers(self.utils.VECTORS_LAYERS_GROUP)), 2)
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Success])

    def test_raster_dialog_runs_the_import(self):
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        support.plugin.db = self.connection
        dialog = module.ImportRaster_UI(
            self.raster_tool.ImportRaster(support.plugin))
        dialog.setup_dialog()
        dialog.select_raster_files(support.raster_file('From Dialog'))
        dialog.schema_cbbx.setCurrentText(self.SCHEMA)
        dialog.tiling_groupbox.setChecked(True)
        dialog.tile_preset_cbbx.setCurrentIndex(0)
        dialog.pyramids_chkbox.setChecked(True)
        dialog.overview_combobox.deselectAllOptions()
        dialog.validate_fields()
        self.assertEqual(len(dialog.bar.items()), 1)
        dialog.overview_combobox.setCheckedItems(['2'])
        dialog.overwrite_chkbox.setChecked(False)
        dialog.add_project_chkbox.setChecked(True)
        table = dialog.tablename_lineedit.text()
        dialog.validate_fields()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.wait_for_tasks()
        info = self.table_info(table)
        self.assertEqual(self.rows(table), 1)
        self.assertEqual(tuple(info.block_size), (64, 64))
        self.assertEqual(
            [name for _, name, _ in info.overviews], [f'o_2_{table}'])
        self.assertEqual(
            [layer.name() for layer
             in self.group_layers(self.utils.RASTERS_LAYERS_GROUP)],
            ['From Dialog'])
        self.assertEqual(
            self.message_levels(), [Qgis.MessageLevel.Success])
        self.assertEqual(
            self.utils.read_setting('import_raster/overview_levels'), ['2'])

    def test_vector_import_of_invalid_file(self):
        path = os.path.join(support.PROFILE_DIR, 'missing.gpkg')
        self.assertFalse(self.vector_task([path], ['missing']).run())
        self.assertEqual(self.relation_kind('missing'), '')


if __name__ == '__main__':
    unittest.main()
