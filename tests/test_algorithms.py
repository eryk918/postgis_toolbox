# -*- coding: utf-8 -*-
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from qgis.PyQt.QtWidgets import QWidget
from qgis.core import Qgis, QgsDataSourceUri, QgsProcessingException

import support

OUTPUT_TABLE, OUTPUT_VIEW, OUTPUT_MATERIALIZED_VIEW = range(3)
SELECT = '''
    SELECT 1 AS "id",
        geom
    FROM source AS input_table
'''


class FakeResult:
    def __init__(self, columns: list):
        self.names = columns

    def columns(self):
        return self.names


class FakeConnection:
    def __init__(self, columns: list):
        self.names = columns

    def execSql(self, sql: str):
        return FakeResult(self.names)


class FakeLayer:
    def __init__(self, source: str):
        self.text = source

    def source(self):
        return self.text

    def id(self):
        return 'layer'


class AlgorithmTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.algorithms = support.algorithms()
        cls.utils = support.plugin_module('utils')

    def algorithm(self, name: str):
        return next(item for item in self.algorithms if item.name() == name)

    def test_count_and_names(self):
        names = [algorithm.name() for algorithm in self.algorithms]
        self.assertEqual(len(names), 30)
        self.assertEqual(len(set(names)), 30)
        groups = [algorithm.groupId() for algorithm in self.algorithms]
        self.assertEqual(groups.count('vector'), 18)
        self.assertEqual(groups.count('raster'), 12)

    def test_help(self):
        for algorithm in self.algorithms:
            with self.subTest(algorithm=algorithm.name()):
                self.assertTrue(algorithm.displayName())
                self.assertTrue(algorithm.shortDescription())
                self.assertTrue(algorithm.help_text())
                self.assertIn(algorithm.help_text(),
                              algorithm.shortHelpString())
                self.assertTrue(algorithm.helpUrl().startswith((
                    'https://postgis.net/docs/',
                    'https://www.postgresql.org/docs/')))
                self.assertFalse(
                    algorithm.helpUrl().endswith('/reference.html'))
                self.assertTrue(os.path.isfile(algorithm.svgIconPath()))

    def test_output_parameters(self):
        with_type = 0
        for algorithm in self.algorithms:
            names = [definition.name()
                     for definition in algorithm.parameterDefinitions()]
            with self.subTest(algorithm=algorithm.name()):
                self.assertEqual(len(names), len(set(names)))
                if not algorithm.TABLE_OUTPUT:
                    continue
                for name in ('DEST_SCHEMA', 'DEST_TABLE', 'OVERWRITE',
                             'LOAD_TO_PROJECT'):
                    self.assertIn(name, names)
            if 'OUTPUT_TYPE' in names:
                with_type += 1
                self.assertEqual(len(algorithm.parameterDefinition(
                    'OUTPUT_TYPE').options()), 3)
        self.assertEqual(with_type, 21)

    def test_selected_parameter_follows_input(self):
        for algorithm in self.algorithms:
            names = [definition.name()
                     for definition in algorithm.parameterDefinitions()]
            if 'SELECTED' not in names:
                continue
            with self.subTest(algorithm=algorithm.name()):
                self.assertEqual(
                    names.index('SELECTED'), names.index('INPUT') + 1)

    def test_table_statement(self):
        algorithm = self.algorithm('vector_buffer')
        algorithm.output_kind = OUTPUT_TABLE
        statement = algorithm.output_statement('s', 't', SELECT)
        self.assertTrue(statement.startswith('CREATE TABLE "s"."t" AS ('))
        self.assertTrue(statement.endswith(');'))

    def test_view_statements(self):
        algorithm = self.algorithm('vector_buffer')
        algorithm.output_connection = FakeConnection(['id', 'geom'])
        for kind, keyword in ((OUTPUT_VIEW, 'CREATE VIEW "s"."t" AS'),
                              (OUTPUT_MATERIALIZED_VIEW,
                               'CREATE MATERIALIZED VIEW "s"."t" AS')):
            algorithm.output_kind = kind
            statement = algorithm.output_statement('s', 't', SELECT)
            with self.subTest(kind=kind):
                self.assertTrue(statement.startswith(keyword))
                self.assertIn('row_number() OVER () AS "row_id", result.*',
                              statement)
                self.assertTrue(statement.endswith(') AS result;'))
                self.assertEqual(algorithm.output_key, 'row_id')

    def test_view_key_is_free(self):
        algorithm = self.algorithm('vector_buffer')
        algorithm.output_kind = OUTPUT_VIEW
        algorithm.output_connection = FakeConnection(
            ['row_id', 'row_id_2', 'geom'])
        algorithm.output_statement('s', 't', SELECT)
        self.assertEqual(algorithm.output_key, 'row_id_3')

    def test_input_source(self):
        algorithm = self.algorithm('vector_buffer')
        algorithm.selection_filters = {}
        base = "dbname='db' host=localhost port=5432 " \
               "table=\"data\".\"roads\" (geom)"
        plain = FakeLayer(base)
        filtered = FakeLayer(base + ' sql="id" < 5')
        self.assertEqual(algorithm.input_source(plain),
                         ('"data"."roads"', 'geom'))
        self.assertEqual(
            algorithm.input_source(filtered)[0],
            '(SELECT * FROM "data"."roads" WHERE ("id" < 5))')
        algorithm.selection_filters = {'layer': '"id" IN (1, 2)'}
        self.assertEqual(
            algorithm.input_source(filtered)[0],
            '(SELECT * FROM "data"."roads" '
            'WHERE ("id" < 5) AND "id" IN (1, 2))')
        self.assertEqual(
            algorithm.input_source(filtered, False)[0],
            '(SELECT * FROM "data"."roads" WHERE ("id" < 5))')
        algorithm.selection_filters = {}

    def test_raster_source(self):
        algorithm = self.algorithm('raster_merge_tiles')
        base = "dbname='db' host=localhost port=5432 " \
               "table=\"data\".\"dem\" (rast)"
        self.assertEqual(algorithm.input_source(FakeLayer(base)),
                         ('"data"."dem"', 'rast'))
        self.assertEqual(
            algorithm.input_source(FakeLayer(base + ' sql="rid" < 5'))[0],
            '(SELECT * FROM "data"."dem" WHERE ("rid" < 5))')

    def test_other_database(self):
        algorithm = self.algorithm('vector_buffer')
        cases = [
            ("service='prod'", "service='prod'", False),
            ("service='prod'", "service='test'", True),
            ("service='prod' dbname='a'", "service='prod' dbname='b'", True),
            ("service='prod' dbname='a'", "service='prod'", False),
            ("service='prod'", "dbname='a' host=h", False),
            ("dbname='a' host=h", "dbname='a' host=h", False),
            ("dbname='a' host=h", "dbname='b' host=h", True),
            ("dbname='a' host=h", "dbname='a' host=other", True),
            ("dbname='a' host=h", "dbname='a'", False),
        ]
        for active, layer, expected in cases:
            with self.subTest(active=active, layer=layer):
                self.assertEqual(algorithm.other_database(
                    QgsDataSourceUri(active), QgsDataSourceUri(layer)),
                    expected)

    def test_cannot_run_without_database(self):
        support.plugin.db = None
        for algorithm in self.algorithms:
            with self.subTest(algorithm=algorithm.name()):
                self.assertFalse(algorithm.canExecute()[0])

    def without_database(self) -> None:
        self.addCleanup(setattr, support.plugin, 'db', support.plugin.db)
        support.plugin.db = None

    def test_algorithm_window(self):
        self.without_database()
        providers = {}
        for name in ('vector_buffer', 'raster_clip'):
            with self.subTest(algorithm=name):
                algorithm = self.algorithm(name)
                dialog = algorithm.createCustomParametersWidget(None)
                self.assertIsNotNone(dialog)
                self.assertFalse(dialog.windowIcon().isNull())
                combos = support.layer_combos(algorithm, dialog)
                providers[name] = {
                    key: found[0].excludedProviders()
                    for key, found in combos.items()}
                excluded = providers[name]['INPUT']
                for provider in ('ogr', 'gdal', 'memory'):
                    self.assertIn(provider, excluded)
                for provider in ('postgres', 'postgresraster'):
                    self.assertNotIn(provider, excluded)
                self.assertEqual(combos['INPUT'][0].exceptedLayerList(), [])
                dialog.deleteLater()
        for provider in ('ogr', 'gdal', 'memory'):
            self.assertNotIn(provider, providers['raster_clip']['INPUT_CLIP'])

    def test_algorithm_window_from_either_module(self):
        self.without_database()
        old = type('AlgorithmDialog', (QWidget,), {
            '__init__': lambda window, algorithm, in_place, parent:
            QWidget.__init__(window, parent)})
        new = type('AlgorithmWidget', (QWidget,), {
            '__init__': lambda window, algorithm, parent=None:
            QWidget.__init__(window, parent)})
        cases = (
            ({'processing.gui.AlgorithmDialog':
              SimpleNamespace(AlgorithmDialog=old)}, old),
            ({'processing.gui.AlgorithmDialog': None,
              'processing.gui.algorithm_widget':
                  SimpleNamespace(AlgorithmWidget=new)}, new))
        algorithm = self.algorithm('vector_buffer')
        for modules, expected in cases:
            with self.subTest(window=expected.__name__), mock.patch.dict(
                    sys.modules, modules):
                dialog = algorithm.createCustomParametersWidget(None)
                self.assertIsInstance(dialog, expected)
                self.assertFalse(dialog.windowIcon().isNull())

    def test_algorithm_window_without_processing_gui(self):
        missing = {'processing.gui.AlgorithmDialog': None,
                   'processing.gui.algorithm_widget': None}
        with mock.patch.dict(sys.modules, missing):
            self.assertIsNone(self.algorithm(
                'vector_buffer').createCustomParametersWidget(None))

    def test_panel_wrappers(self):
        algorithm = self.algorithm('vector_buffer')
        wrapper = SimpleNamespace(
            parameterDefinition=lambda: SimpleNamespace(name=lambda: 'INPUT'))
        self.assertEqual(algorithm.panel_wrappers(QWidget()), {})
        for wrappers in ({'INPUT': wrapper}, lambda: [wrapper]):
            panel = SimpleNamespace(wrappers=wrappers)
            dialog = SimpleNamespace(mainWidget=lambda panel=panel: panel)
            self.assertEqual(
                algorithm.panel_wrappers(dialog), {'INPUT': wrapper})

    def test_selection_filter_needs_a_key(self):
        self.without_database()
        algorithm = self.algorithm('vector_buffer')
        with self.assertRaises(QgsProcessingException):
            algorithm.selection_filter(support.memory_layer())
        self.assertEqual(algorithm.sql_literal(5), '5')
        self.assertEqual(algorithm.sql_literal("it's"), "'it''s'")
        self.assertEqual(algorithm.sql_literal(True), "'True'")
        self.assertEqual(algorithm.other_database_layers(), [])

    def test_merge_column_types(self):
        merge = self.algorithm('vector_merge')
        for types, expected in (
                ({'int4'}, 'int4'), ({'int2', 'int8'}, 'int8'),
                ({'int4', 'float8'}, 'numeric'), ({'int4', 'text'}, 'text')):
            with self.subTest(types=sorted(types)):
                self.assertEqual(merge.common_type(types), expected)
        first = support.memory_layer(
            'first', 'id:integer&field=name:string')
        second = support.memory_layer(
            'second', 'id:double&field=extra:string')
        types = merge.merged_columns([first, second])
        self.assertEqual(
            types, {'id': 'text', 'name': 'string', 'extra': 'string'})
        self.assertEqual(
            merge.column_expressions('g1', first, types),
            'g1."id"::text AS "id", g1."name", NULL::string AS "extra", ')
        self.assertEqual(
            merge.column_expressions('g2', second, types),
            'g2."id"::text AS "id", NULL::string AS "name", g2."extra", ')

    def test_groups(self):
        tr = self.utils.tr
        for algorithm in self.algorithms:
            with self.subTest(algorithm=algorithm.name()):
                self.assertEqual(
                    algorithm.group(),
                    tr('Raster') if algorithm.groupId() == 'raster'
                    else tr('Vector'))

    def test_base_class_defaults(self):
        base = support.plugin_module('postgis_toolbox_algorithm')
        algorithm = self.algorithm('vector_buffer')
        self.assertEqual(base.select_columns('g', []), '')
        self.assertEqual(
            base.select_columns('g', ['a', 'b']), 'g."a", g."b", ')
        self.assertEqual(
            base.PostGISToolboxAlgorithm.help_text(algorithm), '')
        self.without_database()
        with self.assertRaises(QgsProcessingException):
            algorithm.get_connection()

    def test_geometry_type_names(self):
        algorithm = self.algorithm('vector_buffer')
        geometry = Qgis.GeometryType
        for kind, name, collection in (
                (geometry.Point, 'POINT', 1),
                (geometry.Line, 'LINESTRING', 2),
                (geometry.Polygon, 'POLYGON', 3)):
            with self.subTest(geometry=name):
                layer = SimpleNamespace(geometryType=lambda kind=kind: kind)
                self.assertEqual(
                    algorithm.output_geometry_type(layer, True), name)
                self.assertEqual(
                    algorithm.output_geometry_type(layer, False),
                    f'MULTI{name}')
                self.assertEqual(algorithm.collection_type(layer), collection)
        reproject = self.algorithm('vector_reproject')
        wkb = Qgis.WkbType
        for wkb_type, name in ((wkb.Unknown, 'Geometry'),
                               (wkb.NoGeometry, 'Geometry'),
                               (wkb.MultiPolygon, 'MultiPolygon')):
            with self.subTest(wkb_type=name):
                layer = SimpleNamespace(
                    wkbType=lambda wkb_type=wkb_type: wkb_type)
                self.assertEqual(reproject.geometry_type_name(layer), name)

    def test_quoting(self):
        self.assertEqual(self.utils.quote_identifier('a"b'), '"a""b"')
        self.assertEqual(self.utils.quote_literal("it's"), "'it''s'")
        self.assertEqual(self.utils.qualified_name('s', 't'), '"s"."t"')


if __name__ == '__main__':
    unittest.main()
