# -*- coding: utf-8 -*-
import os
import tempfile
import unittest
from unittest import mock

from qgis.core import QgsCoordinateReferenceSystem, QgsDataSourceUri, \
    QgsProcessingContext, QgsProcessingException, \
    QgsProcessingFeedback, QgsProject, QgsVectorLayer

import support

SCHEMA = 'toolbox_test'
OUTPUT_TABLE, OUTPUT_VIEW, OUTPUT_MATERIALIZED_VIEW = range(3)


class Feedback(QgsProcessingFeedback):
    def __init__(self, cancel_at: int = 0):
        super().__init__()
        self.errors = []
        self.cancel_at = cancel_at
        self.checks = 0
        self.stopped = False

    def reportError(self, error, fatalError=False):
        self.errors.append(error)

    def isCanceled(self) -> bool:
        self.checks += 1
        if self.checks == self.cancel_at:
            self.stopped = True
        return self.checks == self.cancel_at


class DatabaseTest(support.DatabaseTestCase):
    SCHEMA = SCHEMA

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.algorithms = {
            algorithm.name(): algorithm
            for algorithm in support.algorithms()}
        cls.points = cls.vector_layer('points')
        cls.polygons = cls.vector_layer('polygons')
        cls.mask = cls.vector_layer('mask')
        cls.dem = cls.raster_layer()
        for table, kind in (('mask', 'Polygon'), ('polygons', 'Polygon'),
                            ('points', 'Point')):
            cls.execute(f'''
                CREATE TABLE {SCHEMA}.{table}_wgs AS
                    SELECT id, name, ST_Transform(geom, 4326)
                        ::geometry({kind}, 4326) AS geom
                    FROM {SCHEMA}.{table};
                ALTER TABLE {SCHEMA}.{table}_wgs ADD PRIMARY KEY (id);
            ''')
        cls.mask_wgs = cls.vector_layer('mask_wgs')
        cls.polygons_wgs = cls.vector_layer('polygons_wgs')
        cls.points_wgs = cls.vector_layer('points_wgs')

    def cases(self) -> dict:
        path = os.path.join(tempfile.mkdtemp(), 'summary.html')
        return {
            'vector_aggregate': {
                'INPUT': self.polygons, 'GROUP_FIELD': 'name'},
            'vector_buffer': {'INPUT': self.points, 'BUFFER_SIZE': 2},
            'vector_centroids': {'INPUT': self.polygons},
            'vector_clip': {'INPUT': self.points, 'INPUT_CLIP': self.mask},
            'vector_cluster': {
                'INPUT': self.points, 'DISTANCE': 15, 'MIN_POINTS': 2},
            'vector_cluster_kmeans': {'INPUT': self.points, 'CLUSTERS': 3},
            'vector_difference': {
                'INPUT': self.polygons, 'INPUT_DIFF': self.mask},
            'vector_dissolve': {'INPUT': self.polygons},
            'vector_generate_points': {
                'INPUT': self.polygons, 'POINT_COUNT': 5},
            'vector_polygon_from_points': {'INPUT': self.points},
            'vector_intersect': {
                'INPUT': self.polygons, 'INPUT_MASK': self.mask},
            'repair_geometry': {'INPUT': self.polygons},
            'vector_merge': {'INPUT': [self.polygons, self.mask]},
            'vector_nearest_neighbor': {
                'INPUT': self.polygons, 'INPUT_NEIGHBOR': self.points},
            'vector_reproject': {
                'INPUT': self.points, 'OUTPUTCRS': 'EPSG:4326'},
            'vector_simplify': {'INPUT': self.polygons, 'TOLERANCE': 1},
            'vector_smooth': {'INPUT': self.polygons},
            'vector_voronoi': {'INPUT': self.points},
            'raster_map_algebra': {
                'INPUT': self.dem, 'BAND': 1, 'CREATE_OVERVIEWS': False},
            'raster_reclassify': {
                'INPUT': self.dem, 'BAND': 1, 'CREATE_OVERVIEWS': False},
            'raster_clip': {
                'INPUT': self.dem, 'INPUT_CLIP': self.mask,
                'CREATE_OVERVIEWS': False},
            'raster_merge_tiles': {'INPUT': self.dem, 'OVERVIEWS': False},
            'raster_reproject': {
                'INPUT': self.dem, 'OUTPUTCRS': 'EPSG:4326',
                'CREATE_OVERVIEWS': False},
            'raster_resample': {
                'INPUT': self.dem, 'SCALE_VALUE': 2, 'OVERVIEWS': False},
            'raster_sample': {
                'INPUT': self.points, 'RASTER': self.dem, 'BAND': 1},
            'raster_summary': {'INPUT': self.dem, 'BAND': 1, 'SAVE': path},
            'raster_terrain': {
                'INPUT': self.dem, 'BAND': 1, 'METHOD': 0,
                'CREATE_OVERVIEWS': False},
            'raster_tiles': {
                'INPUT': self.dem, 'SIZE_X': 16, 'SIZE_Y': 16,
                'OVERVIEWS': False},
            'raster_vectorize': {'INPUT': self.dem, 'BAND': 1},
            'raster_zonal_statistics': {
                'INPUT': self.dem, 'BAND': 1, 'ZONES': self.polygons},
        }

    def run_algorithm(self, name: str, table: str, feedback=None,
                      **parameters) -> tuple:
        values = {
            'DEST_SCHEMA': SCHEMA, 'DEST_TABLE': table, 'OVERWRITE': True,
            'LOAD_TO_PROJECT': False}
        values.update(parameters)
        self.context = QgsProcessingContext()
        self.context.setProject(QgsProject.instance())
        feedback = feedback or Feedback()
        results, success = self.algorithms[name].create().run(
            values, self.context, feedback)
        return success, feedback.errors, results

    def assert_runs(self, name: str, table: str, **parameters) -> dict:
        success, errors, results = self.run_algorithm(
            name, table, **parameters)
        self.assertTrue(success, '\n'.join(errors))
        return results

    def test_vector_aggregate(self):
        self.assert_runs('vector_aggregate', 'out_aggregate',
                         INPUT=self.polygons, GROUP_FIELD='name')
        self.assertEqual(self.rows('out_aggregate'), 2)

    def test_vector_buffer(self):
        self.assert_runs('vector_buffer', 'out_buffer', INPUT=self.points,
                         BUFFER_SIZE=2)
        self.assertEqual(self.rows('out_buffer'), 36)
        self.assertIn('name', self.columns('out_buffer'))

    def test_vector_buffer_chosen_columns(self):
        self.assert_runs('vector_buffer', 'out_buffer_columns',
                         INPUT=self.points, FIELDS=['id'], BUFFER_SIZE=2)
        self.assertEqual(sorted(self.columns('out_buffer_columns')),
                         ['geom', 'id'])

    def test_vector_centroids(self):
        for method in (0, 1):
            with self.subTest(method=method):
                self.assert_runs('vector_centroids', 'out_centroids',
                                 INPUT=self.polygons, METHOD=method)
                self.assertEqual(self.rows('out_centroids'), 4)

    def test_vector_clip(self):
        self.assert_runs('vector_clip', 'out_clip', INPUT=self.points,
                         INPUT_CLIP=self.mask)
        self.assertGreater(self.rows('out_clip'), 0)
        self.assertLess(self.rows('out_clip'), 36)

    def test_vector_cluster(self):
        self.assert_runs('vector_cluster', 'out_cluster', INPUT=self.points,
                         DISTANCE=15, MIN_POINTS=2)
        self.assertEqual(self.rows('out_cluster'), 36)

    def test_vector_cluster_kmeans(self):
        self.assert_runs('vector_cluster_kmeans', 'out_kmeans',
                         INPUT=self.points, CLUSTERS=3)
        clusters = self.connection.executeSql(f'''
            SELECT count(*), count(DISTINCT cluster_id)
            FROM {SCHEMA}.out_kmeans''')
        self.assertEqual(clusters, [[36, 3]])

    def test_vector_smooth(self):
        vertices = self.connection.executeSql(
            f'SELECT sum(ST_NPoints(geom)) FROM {SCHEMA}.polygons')[0][0]
        counts = []
        for keep in (False, True):
            with self.subTest(keep=keep):
                self.assert_runs('vector_smooth', 'out_smooth',
                                 INPUT=self.polygons, ITERATIONS=2,
                                 PRESERVE_END_POINTS=keep)
                self.assertEqual(self.rows('out_smooth'), 4)
                counts.append(self.connection.executeSql(f'''
                    SELECT sum(ST_NPoints(geom))
                    FROM {SCHEMA}.out_smooth''')[0][0])
        self.assertGreater(min(counts), vertices)
        self.assertNotEqual(counts[0], counts[1])

    def test_raster_reclassify(self):
        self.assert_runs('raster_reclassify', 'out_reclass', INPUT=self.dem,
                         BAND=1, EXPRESSION='[0-64]:1, (64-200]:2',
                         PIXEL_TYPE=0, NODATA=0, CREATE_OVERVIEWS=False)
        self.assertEqual(self.rows('out_reclass'), 4)
        values = self.connection.executeSql(f'''
            SELECT min((stats).min), max((stats).max),
                min(ST_BandPixelType(rast, 1))
            FROM (SELECT rast, ST_SummaryStats(rast) AS stats
                  FROM {SCHEMA}.out_reclass) AS tiles''')
        self.assertEqual(values, [[1, 2, '8BUI']])
        for expression in ('nothing', '', '[0-64]:1;(64-200]:2', '1-2'):
            with self.subTest(expression=expression):
                success, errors, results = self.run_algorithm(
                    'raster_reclassify', 'out_reclass_invalid',
                    INPUT=self.dem, BAND=1, EXPRESSION=expression,
                    CREATE_OVERVIEWS=False)
                self.assertFalse(success)
        self.assertEqual(self.relation_kind('out_reclass_invalid'), '')
        self.assert_runs('raster_reclassify', 'out_reclass', INPUT=self.dem,
                         BAND=1, EXPRESSION=' -5 - 64.5 : 10 , 64.5-200:20-30',
                         PIXEL_TYPE=5, NODATA=-1, CREATE_OVERVIEWS=False)
        self.assertEqual(self.rows('out_reclass'), 4)

    def test_raster_map_algebra(self):
        expected = {(0, None): [[4, 256, '32BF']],
                    (1, 7): [[4, 255, '8BUI']]}
        for (pixel_type, nodata), result in expected.items():
            with self.subTest(pixel_type=pixel_type):
                parameters = {} if nodata is None else {'NODATA': nodata}
                self.assert_runs(
                    'raster_map_algebra', 'out_algebra', INPUT=self.dem,
                    BAND=1, EXPRESSION='[rast] * 2', PIXEL_TYPE=pixel_type,
                    CREATE_OVERVIEWS=False, **parameters)
                self.assertEqual(self.rows('out_algebra'), 4)
                values = self.connection.executeSql(f'''
                    SELECT min((stats).min), max((stats).max),
                        min(ST_BandPixelType(rast, 1))
                    FROM (SELECT rast, ST_SummaryStats(rast) AS stats
                          FROM {SCHEMA}.out_algebra) AS tiles''')
                self.assertEqual(values, result)

    def test_vector_difference(self):
        self.assert_runs('vector_difference', 'out_difference',
                         INPUT=self.polygons, INPUT_DIFF=self.mask)
        self.assertGreater(self.rows('out_difference'), 0)

    def test_vector_dissolve(self):
        self.assert_runs('vector_dissolve', 'out_dissolve',
                         INPUT=self.polygons)
        self.assertEqual(self.rows('out_dissolve'), 1)
        self.assert_runs('vector_dissolve', 'out_dissolve',
                         INPUT=self.polygons, GROUP_FIELD='name')
        self.assertEqual(self.rows('out_dissolve'), 2)

    def test_vector_generate_points(self):
        self.assert_runs('vector_generate_points', 'out_points',
                         INPUT=self.polygons, POINT_COUNT=5, SEPARATE=True)
        self.assertEqual(self.rows('out_points'), 5)
        self.assert_runs('vector_generate_points', 'out_points',
                         INPUT=self.polygons, POINT_COUNT=5, SEPARATE=False)
        self.assertEqual(self.rows('out_points'), 1)

    def test_vector_polygon_from_points(self):
        self.assert_runs('vector_polygon_from_points', 'out_hull',
                         INPUT=self.points)
        self.assertEqual(self.rows('out_hull'), 1)

    def test_vector_intersect(self):
        self.assert_runs('vector_intersect', 'out_intersect',
                         INPUT=self.polygons, INPUT_MASK=self.mask)
        self.assertGreater(self.rows('out_intersect'), 0)

    def test_repair_geometry(self):
        self.assert_runs('repair_geometry', 'out_repair',
                         INPUT=self.polygons)
        self.assertEqual(self.rows('out_repair'), 4)

    def test_vector_merge(self):
        self.assert_runs('vector_merge', 'out_merge',
                         INPUT=[self.polygons, self.mask])
        self.assertEqual(self.rows('out_merge'), 5)

    def test_vector_merge_needs_matching_layers(self):
        for layers in ([], [self.points, self.polygons]):
            with self.subTest(layers=len(layers)):
                success, errors, results = self.run_algorithm(
                    'vector_merge', 'out_merge_bad', INPUT=layers)
                self.assertFalse(success)
        self.assertEqual(self.relation_kind('out_merge_bad'), '')

    def test_vector_merge_of_different_columns(self):
        self.execute(f'''
            CREATE TABLE {SCHEMA}.merge_other AS
                SELECT id::bigint AS id, 'x'::text AS label, geom
                FROM {SCHEMA}.points WHERE id <= 5;
            ALTER TABLE {SCHEMA}.merge_other ADD PRIMARY KEY (id);
        ''')
        self.assert_runs('vector_merge', 'out_merge_columns',
                         INPUT=[self.points, self.vector_layer('merge_other')])
        self.assertEqual(self.rows('out_merge_columns'), 41)
        for column in ('id', 'name', 'label', 'geom'):
            self.assertIn(column, self.columns('out_merge_columns'))
        self.assertEqual(self.scalar(f'''
            SELECT count(*) FROM {SCHEMA}.out_merge_columns
            WHERE label IS NULL
        '''), 36)
        self.assertEqual(self.scalar(f'''
            SELECT format_type(atttypid, atttypmod) FROM pg_attribute
            WHERE attrelid = '{SCHEMA}.out_merge_columns'::regclass
                AND attname = 'id'
        '''), 'bigint')

    def test_vector_nearest_neighbor(self):
        self.assert_runs('vector_nearest_neighbor', 'out_neighbor',
                         INPUT=self.polygons, INPUT_NEIGHBOR=self.points,
                         NEIGHBOR_COUNT=2)
        self.assertEqual(self.rows('out_neighbor'), 8)

    def test_vector_reproject(self):
        self.assert_runs('vector_reproject', 'out_reproject',
                         INPUT=self.points, OUTPUTCRS='EPSG:4326')
        self.assertEqual(self.rows('out_reproject'), 36)
        srid = self.connection.executeSql(
            f'SELECT DISTINCT ST_SRID(geom) FROM {SCHEMA}.out_reproject')
        self.assertEqual(srid, [[4326]])

    def test_vector_simplify(self):
        for preserve in (False, True):
            with self.subTest(preserve=preserve):
                self.assert_runs('vector_simplify', 'out_simplify',
                                 INPUT=self.polygons, TOLERANCE=1,
                                 PRESERVE_TOPOLOGY=preserve)
                self.assertEqual(self.rows('out_simplify'), 4)

    def test_vector_voronoi(self):
        self.assert_runs('vector_voronoi', 'out_voronoi', INPUT=self.points)
        self.assertGreater(self.rows('out_voronoi'), 0)

    def test_raster_clip(self):
        self.assert_runs('raster_clip', 'out_raster_clip', INPUT=self.dem,
                         INPUT_CLIP=self.mask, CREATE_OVERVIEWS=False)
        self.assertGreater(self.rows('out_raster_clip'), 0)

    def test_raster_merge(self):
        self.assert_runs('raster_merge_tiles', 'out_raster_merge',
                         INPUT=self.dem, OVERVIEWS=False)
        self.assertEqual(self.rows('out_raster_merge'), 1)

    def test_raster_reproject(self):
        self.assert_runs('raster_reproject', 'out_raster_reproject',
                         INPUT=self.dem, OUTPUTCRS='EPSG:4326',
                         CREATE_OVERVIEWS=False)
        self.assertEqual(self.rows('out_raster_reproject'), 4)

    def test_raster_resample(self):
        self.assert_runs('raster_resample', 'out_raster_resample',
                         INPUT=self.dem, SCALE_VALUE=2, OVERVIEWS=False)
        self.assertEqual(self.rows('out_raster_resample'), 4)

    def test_raster_sample(self):
        self.assert_runs('raster_sample', 'out_sample', INPUT=self.points,
                         RASTER=self.dem, BAND=1)
        self.assertEqual(self.rows('out_sample'), 36)
        values = self.connection.executeSql(
            f'SELECT count("value") FROM {SCHEMA}.out_sample')[0][0]
        self.assertEqual(values, 36)

    def test_raster_summary(self):
        path = os.path.join(tempfile.mkdtemp(), 'summary.html')
        success, errors, results = self.run_algorithm(
            'raster_summary', '', INPUT=self.dem, BAND=1, SAVE=path)
        self.assertTrue(success, '\n'.join(errors))
        self.assertTrue(os.path.isfile(results['SAVE']))

    def test_raster_terrain(self):
        for method in (0, 1, 2):
            with self.subTest(method=method):
                self.assert_runs('raster_terrain', 'out_terrain',
                                 INPUT=self.dem, BAND=1, METHOD=method,
                                 CREATE_OVERVIEWS=False)
                self.assertEqual(self.rows('out_terrain'), 4)

    def test_raster_tiles(self):
        self.assert_runs('raster_tiles', 'out_tiles', INPUT=self.dem,
                         SIZE_X=16, SIZE_Y=16, OVERVIEWS=False)
        self.assertEqual(self.rows('out_tiles'), 16)

    def test_raster_overviews(self):
        self.assert_runs('raster_tiles', 'out_overviews', INPUT=self.dem,
                         SIZE_X=32, SIZE_Y=32, OVERVIEWS=True)
        overviews = self.connection.executeSql(f'''
            SELECT count(*) FROM raster_overviews
            WHERE r_table_schema = '{SCHEMA}'
                AND r_table_name = 'out_overviews'
        ''')[0][0]
        self.assertGreater(overviews, 0)

    def test_raster_vectorize(self):
        self.assert_runs('raster_vectorize', 'out_vectorize',
                         INPUT=self.dem, BAND=1)
        self.assertGreater(self.rows('out_vectorize'), 0)

    def test_raster_zonal_statistics(self):
        self.assert_runs('raster_zonal_statistics', 'out_zonal',
                         INPUT=self.dem, BAND=1, ZONES=self.polygons)
        self.assertEqual(self.rows('out_zonal'), 4)
        columns = self.columns('out_zonal')
        for name in ('_count', '_sum', '_mean', '_stddev', '_min', '_max'):
            self.assertIn(name, columns)
        means = self.connection.executeSql(
            f'SELECT count("_mean") FROM {SCHEMA}.out_zonal')[0][0]
        self.assertEqual(means, 4)

    def test_output_kinds(self):
        for kind, relkind in ((OUTPUT_VIEW, 'v'),
                              (OUTPUT_MATERIALIZED_VIEW, 'm'),
                              (OUTPUT_TABLE, 'r')):
            with self.subTest(kind=kind):
                self.assert_runs('vector_buffer', 'out_kind',
                                 INPUT=self.points, BUFFER_SIZE=2,
                                 OUTPUT_TYPE=kind)
                self.assertEqual(self.relation_kind('out_kind'), relkind)
                self.assertEqual(self.rows('out_kind'), 36)
                self.assertEqual('row_id' in self.columns('out_kind'),
                                 kind != OUTPUT_TABLE)

    def test_view_key_on_view_input(self):
        self.assert_runs('vector_buffer', 'out_view_source',
                         INPUT=self.points, BUFFER_SIZE=2,
                         OUTPUT_TYPE=OUTPUT_VIEW)
        uri = QgsDataSourceUri(support.TEST_URI)
        uri.setDataSource(SCHEMA, 'out_view_source', 'geom', '', 'row_id')
        layer = QgsVectorLayer(uri.uri(False), 'view', 'postgres')
        self.assertTrue(layer.isValid())
        self.assert_runs('vector_centroids', 'out_view_target', INPUT=layer,
                         OUTPUT_TYPE=OUTPUT_VIEW)
        self.assertIn('row_id_2', self.columns('out_view_target'))

    def test_views_for_other_algorithms(self):
        cases = {
            'vector_intersect': {
                'INPUT': self.polygons, 'INPUT_MASK': self.mask},
            'vector_dissolve': {'INPUT': self.polygons},
            'raster_sample': {
                'INPUT': self.points, 'RASTER': self.dem, 'BAND': 1},
            'raster_zonal_statistics': {
                'INPUT': self.dem, 'BAND': 1, 'ZONES': self.polygons},
            'raster_vectorize': {'INPUT': self.dem, 'BAND': 1},
        }
        for name, parameters in cases.items():
            with self.subTest(algorithm=name):
                self.assert_runs(name, f'view_{name}',
                                 OUTPUT_TYPE=OUTPUT_VIEW, **parameters)
                self.assertEqual(self.relation_kind(f'view_{name}'), 'v')
                self.assertGreater(self.rows(f'view_{name}'), 0)

    def test_overwrite_disabled(self):
        self.assert_runs('vector_buffer', 'out_existing', INPUT=self.points)
        success, errors, results = self.run_algorithm(
            'vector_buffer', 'out_existing', INPUT=self.points,
            OVERWRITE=False)
        self.assertFalse(success)

    def test_selected_features(self):
        layer = self.vector_layer('points')
        layer.selectByExpression('"id" <= 3')
        self.assertEqual(layer.selectedFeatureCount(), 3)
        self.assert_runs('vector_buffer', 'out_selected', INPUT=layer,
                         SELECTED=True)
        self.assertEqual(self.rows('out_selected'), 3)

    def test_selected_features_need_selection(self):
        layer = self.vector_layer('points')
        success, errors, results = self.run_algorithm(
            'vector_buffer', 'out_no_selection', INPUT=layer, SELECTED=True)
        self.assertFalse(success)

    def test_selected_features_with_composite_key(self):
        self.execute(f'''
            CREATE TABLE {SCHEMA}.composite AS
                SELECT id AS part, id::text AS code, geom
                FROM {SCHEMA}.points;
            ALTER TABLE {SCHEMA}.composite ADD PRIMARY KEY (part, code);
        ''')
        layer = self.vector_layer('composite', key='')
        self.assertEqual(len(layer.primaryKeyAttributes()), 2)
        layer.selectByExpression('"part" <= 4')
        self.assert_runs('vector_buffer', 'out_composite', INPUT=layer,
                         SELECTED=True)
        self.assertEqual(self.rows('out_composite'), 4)

    def test_layer_lists_hide_other_databases(self):
        uri = QgsDataSourceUri(support.TEST_URI)
        uri.setDatabase('postgres')
        uri.setDataSource('public', 'toolbox_missing', 'geom')
        other = QgsVectorLayer(uri.uri(False), 'other', 'postgres')
        same = self.vector_layer('points')
        project = QgsProject.instance()
        project.addMapLayers([other, same], False)
        self.addCleanup(project.removeMapLayers, [other.id(), same.id()])
        algorithm = self.algorithms['vector_buffer']
        self.assertEqual(algorithm.other_database_layers(), [other])
        dialog = algorithm.createCustomParametersWidget(None)
        combo = support.layer_combos(algorithm, dialog)['INPUT'][0]
        self.assertEqual(combo.exceptedLayerList(), [other])
        self.assertIn('ogr', combo.excludedProviders())
        dialog.deleteLater()

    def test_cancelling_stops_every_algorithm(self):
        cases = self.cases()
        self.assertEqual(sorted(cases), sorted(self.algorithms))
        for name, parameters in cases.items():
            with self.subTest(algorithm=name):
                stops = 0
                for cancel_at in range(1, 6):
                    feedback = Feedback(cancel_at)
                    success, errors, results = self.run_algorithm(
                        name, 'out_cancelled', feedback, **parameters)
                    self.assertTrue(success, '\n'.join(errors))
                    if not feedback.stopped:
                        break
                    self.assertEqual(results, {})
                    stops += 1
                self.assertGreater(stops, 0)
        feedback = Feedback(2)
        self.run_algorithm(
            'raster_tiles', 'out_cancelled_overviews', feedback,
            INPUT=self.dem, SIZE_X=32, SIZE_Y=32, OVERVIEWS=True)
        self.assertTrue(feedback.stopped)
        self.assertEqual(self.scalar(f'''
            SELECT count(*) FROM raster_overviews
            WHERE r_table_schema = '{SCHEMA}'
                AND r_table_name = 'out_cancelled_overviews'
        '''), 0)

    def test_layers_in_other_crs(self):
        cases = (
            ('vector_clip', {'INPUT': self.points, 'RELATION': 1},
             'INPUT_CLIP', self.mask, self.mask_wgs),
            ('vector_difference', {'INPUT': self.polygons},
             'INPUT_DIFF', self.mask, self.mask_wgs),
            ('vector_intersect', {'INPUT': self.polygons},
             'INPUT_MASK', self.mask, self.mask_wgs),
            ('raster_zonal_statistics', {'INPUT': self.dem, 'BAND': 1},
             'ZONES', self.polygons, self.polygons_wgs),
            ('raster_sample', {'RASTER': self.dem, 'BAND': 1},
             'INPUT', self.points, self.points_wgs),
            ('vector_nearest_neighbor',
             {'INPUT': self.polygons, 'NEIGHBOR_ID': 'id', 'MIN_DISTANCE': 1,
              'MAX_DISTANCE': 100, 'SINGLE': True},
             'INPUT_NEIGHBOR', self.points, self.points_wgs),
            ('vector_merge', {'SINGLE': True},
             'INPUT', [self.polygons, self.mask],
             [self.polygons, self.mask_wgs]))
        for name, parameters, key, same, other in cases:
            with self.subTest(algorithm=name):
                counts = []
                for layer in (same, other):
                    parameters[key] = layer
                    self.assert_runs(name, 'out_other_crs', **parameters)
                    counts.append(self.rows('out_other_crs'))
                self.assertGreater(counts[0], 0)
                self.assertEqual(counts[0], counts[1])

    def test_vector_merge_of_selected_features(self):
        polygons = self.vector_layer('polygons')
        mask = self.vector_layer('mask')
        polygons.selectByExpression('"id" <= 2')
        mask.selectAll()
        self.assert_runs('vector_merge', 'out_merge_selected',
                         INPUT=[polygons, mask], SELECTED=True)
        self.assertEqual(self.rows('out_merge_selected'), 3)

    def test_repair_geometry_with_make_valid(self):
        self.assert_runs('repair_geometry', 'out_make_valid',
                         INPUT=self.polygons, METHOD=1)
        self.assertEqual(self.rows('out_make_valid'), 4)

    def test_raster_clip_with_raster_mask(self):
        self.assert_runs('raster_clip', 'out_raster_mask', INPUT=self.dem,
                         INPUT_CLIP=self.dem, CREATE_OVERVIEWS=False)
        self.assertEqual(self.rows('out_raster_mask'), 4)

    def test_invalid_parameters(self):
        invalid = QgsCoordinateReferenceSystem()
        sample = {'INPUT': self.points, 'RASTER': self.dem, 'BAND': 1}
        cases = (
            ('vector_reproject', {'INPUT': self.points, 'OUTPUTCRS': invalid}),
            ('raster_reproject', {'INPUT': self.dem, 'OUTPUTCRS': invalid}),
            ('vector_generate_points', {'INPUT': self.points}),
            ('raster_clip', {'INPUT': self.dem}),
            ('raster_clip', {
                'INPUT': self.dem,
                'INPUT_CLIP': self.vector_layer('mask', '"id" < 0')}),
            ('raster_sample', dict(sample, VALUE_COLUMN='!!!')),
            ('raster_sample', dict(sample, VALUE_COLUMN='name')),
            ('vector_buffer', {}),
            ('vector_buffer', {'INPUT': self.points, 'DEST_TABLE': '!!!'}))
        for name, parameters in cases:
            with self.subTest(algorithm=name, parameters=sorted(parameters)):
                success, errors, results = self.run_algorithm(
                    name, 'out_invalid', **parameters)
                self.assertFalse(success)
                self.assertTrue(errors)
        self.assertEqual(self.relation_kind('out_invalid'), '')

    def test_raster_summary_without_statistics(self):
        summary = type(self.algorithms['raster_summary'])
        with mock.patch.object(summary, 'execute_sql', return_value=[]):
            success, errors, results = self.run_algorithm(
                'raster_summary', '', **self.cases()['raster_summary'])
        self.assertFalse(success)

    def test_base_class_errors(self):
        algorithm = self.algorithms['vector_buffer']
        algorithm.output_connection = self.connection
        algorithm.output_kind = OUTPUT_TABLE
        uri = QgsDataSourceUri(support.TEST_URI)
        uri.setDatabase('postgres')
        uri.setDataSource('public', 'toolbox_missing', 'geom')
        other = QgsVectorLayer(uri.uri(False), 'other', 'postgres')
        calls = (
            (algorithm.execute_sql,
             (self.connection, 'SELECT missing_column', Feedback())),
            (algorithm.free_column_name, ('SELECT missing_column',)),
            (algorithm.create_output_vector_layer,
             (self.connection, SCHEMA, 'toolbox_missing', 'missing')),
            (algorithm.create_output_raster_layer,
             (self.connection, SCHEMA, 'toolbox_missing', 'missing')),
            (algorithm.check_postgis_layer, (other, self.connection)))
        for function, arguments in calls:
            with self.subTest(function=function.__name__):
                with self.assertRaises(QgsProcessingException):
                    function(*arguments)

    def test_result_is_loaded_into_the_project(self):
        results = self.assert_runs(
            'vector_buffer', 'out_loaded', INPUT=self.points,
            LOAD_TO_PROJECT=True)
        self.assertIn(
            results['OUTPUT'], self.context.layersToLoadOnCompletion())

    def test_overwriting_a_raster_drops_its_overviews(self):
        counts = []
        for _ in range(2):
            self.assert_runs('raster_tiles', 'out_overwritten',
                             INPUT=self.dem, SIZE_X=32, SIZE_Y=32,
                             OVERVIEWS=True)
            counts.append(self.scalar(f'''
                SELECT count(*) FROM raster_overviews
                WHERE r_table_schema = '{SCHEMA}'
                    AND r_table_name = 'out_overwritten'
            '''))
        self.assertGreater(counts[0], 0)
        self.assertEqual(counts[0], counts[1])

    def test_vector_filter(self):
        layer = self.vector_layer('points', '"id" <= 10')
        self.assert_runs('vector_buffer', 'out_filtered', INPUT=layer)
        self.assertEqual(self.rows('out_filtered'), 10)

    def test_raster_filter(self):
        layer = self.raster_layer('"rid" <= 2')
        self.assert_runs('raster_resample', 'out_raster_filtered',
                         INPUT=layer, SCALE_VALUE=2, OVERVIEWS=False)
        self.assertEqual(self.rows('out_raster_filtered'), 2)

    def test_other_provider_rejected(self):
        layer = QgsVectorLayer('Point?crs=EPSG:3857', 'memory', 'memory')
        success, errors, results = self.run_algorithm(
            'vector_buffer', 'out_memory', INPUT=layer)
        self.assertFalse(success)
        self.assertEqual(self.relation_kind('out_memory'), '')

    def test_schema_listing(self):
        self.assertIn(SCHEMA, self.utils.get_schema_names(self.connection))
        tables = self.utils.get_schema_tables(self.connection)
        self.assertIn('points', tables[SCHEMA])

    def test_make_query(self):
        self.assertEqual(
            self.utils.make_query(self.connection, 'SELECT 1'), [[1]])
        self.assertIsNone(
            self.utils.make_query(self.connection, 'SELECT missing_column'))
        self.assertTrue(self.utils.sql_log)

    def test_same_database(self):
        other = self.utils.create_connection_from_uri(support.TEST_URI)
        self.assertTrue(self.utils.same_database(self.connection, other))


if __name__ == '__main__':
    unittest.main()
