# -*- coding: utf-8 -*-
import os
import unittest
from unittest import mock

from qgis.core import QgsCoordinateReferenceSystem, \
    QgsCoordinateTransform, QgsProject, QgsRasterLayer

import support

ROLE = 'toolbox_test_role'


def flat(sql: str) -> str:
    return ' '.join(sql.split())


class RegistrySqlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = support.plugin_module(
            'TableRegistry.utils.registry_utils')
        cls.admin = support.plugin_module('TableRegistry.utils.admin_utils')
        cls.health = support.plugin_module('TableRegistry.utils.health_utils')
        cls.styles = support.plugin_module('TableRegistry.utils.style_utils')

    def info(self, name: str = 'roads', relkind: str = 'r'):
        return self.registry.TableInfo('data', name, relkind, 10)

    def raster_info(self):
        info = self.info('dem')
        info.raster_column = 'rast'
        info.overviews = [('data', 'o_2_dem', 2)]
        return info

    def test_failing_queries(self):
        registry, admin = self.registry, self.admin
        raster = self.raster_info()
        with mock.patch.object(registry, 'make_query', return_value=None):
            self.assertEqual(registry.load_tables(None), [])
            self.assertIsNone(registry.raster_resolution(None, raster))
            self.assertEqual(registry.srid_unit(None, 0), '')
            self.assertEqual(registry.srid_unit(None, 3857), '')
        with mock.patch.object(
                registry, 'make_query',
                return_value=[['+proj=longlat +datum=WGS84']]):
            self.assertEqual(registry.srid_unit(None, 4326), '\xb0')
        with mock.patch.object(
                registry, 'column_types',
                return_value=[('id', 'integer')]), mock.patch.object(
                registry, 'make_query', return_value=None):
            self.assertIsNone(registry.preview_rows(None, self.info()))
        with mock.patch.object(
                registry, 'make_query',
                lambda connection, sql: [['none', 'none', 'rast']]
                if sql == registry.raster_columns_query else []):
            self.assertEqual(registry.load_tables(None), [])
        with mock.patch.object(admin, 'make_query', return_value=None):
            self.assertFalse(admin.build_overviews(None, raster, 4))
        with mock.patch.object(admin, 'make_query', return_value=[]):
            self.assertIsNone(admin.table_ddl(None, self.info('seen', 'v')))

    def test_raster_copy_failures(self):
        admin = self.admin
        raster = self.raster_info()
        with mock.patch.object(
                admin, 'create_connection_from_uri', return_value=None):
            self.assertFalse(admin.copy_raster_to_database(
                None, raster, 'uri', 'data', 'copy', False, False))
        for answers in ([[], None], [[], [['0100']], None]):
            with self.subTest(queries=len(answers)), mock.patch.object(
                    admin, 'create_connection_from_uri',
                    return_value=object()), mock.patch.object(
                    admin, 'primary_key_columns',
                    return_value=['rid']), mock.patch.object(
                    admin, 'make_query', side_effect=answers) as query:
                self.assertFalse(admin.copy_raster_to_database(
                    None, raster, 'uri', 'data', 'copy', False, False))
                self.assertEqual(query.call_count, len(answers))

    def test_health_check_failures(self):
        health = self.health
        with mock.patch.object(health, 'make_query', return_value=[]):
            findings = health.run_health_check(None)
        self.assertEqual(
            sorted(list(findings) + ['raster_no_constraints']),
            sorted(health.health_queries()))
        with mock.patch.object(health, 'make_query', return_value=None):
            self.assertIsNone(health.run_health_check(None))

    def test_task_without_connection(self):
        tasks = support.plugin_module('TableRegistry.utils.task_utils')
        task = tasks.RegistryTask('description', 'uri', lambda connection: 1)
        with mock.patch.object(
                tasks, 'create_connection_from_uri', return_value=None):
            self.assertFalse(task.run())
        self.assertIsNone(task.result)

    def test_table_info(self):
        info = self.info()
        self.assertEqual(info.qualified_name(), '"data"."roads"')
        self.assertFalse(info.is_vector())
        self.assertFalse(info.is_raster())
        self.assertEqual(self.registry.kind_key(info), 'r')
        info.geometry_columns = [('geom', 'POINT', 4326, 2)]
        self.assertEqual(self.registry.kind_key(info), 'vector')
        self.assertEqual(self.registry.kind_key(self.raster_info()), 'raster')
        keywords = {kind: self.info('x', kind).keyword() for kind in 'rpvmfx'}
        self.assertEqual(keywords, {
            'r': 'TABLE', 'p': 'TABLE', 'v': 'VIEW',
            'm': 'MATERIALIZED VIEW', 'f': 'FOREIGN TABLE', 'x': 'TABLE'})

    def test_rename_sql(self):
        self.assertEqual(
            self.registry.rename_sql(self.info(), 'streets'),
            'ALTER TABLE "data"."roads" RENAME TO "streets";')
        self.assertEqual(
            self.registry.rename_sql(self.info('seen', 'v'), 'new'),
            'ALTER VIEW "data"."seen" RENAME TO "new";')
        sql = flat(self.registry.rename_sql(self.raster_info(), 'terrain'))
        self.assertIn(
            "DropOverviewConstraints( 'data', 'o_2_dem', 'rast')", sql)
        self.assertIn(
            'ALTER TABLE "data"."o_2_dem" RENAME TO "o_2_terrain";', sql)
        self.assertIn(
            "AddOverviewConstraints( 'data', 'o_2_terrain', 'rast', "
            "'data', 'terrain', 'rast', 2)", sql)

    def test_drop_sql(self):
        self.assertEqual(
            self.registry.drop_sql(self.raster_info()).splitlines(),
            ['DROP TABLE "data"."o_2_dem";', 'DROP TABLE "data"."dem";'])
        self.assertEqual(
            self.registry.drop_sql(self.info('seen', 'm')),
            'DROP MATERIALIZED VIEW "data"."seen";')

    def test_relocate_sql(self):
        info = self.info()
        self.assertEqual(self.admin.relocate_sql(info, 'data', 'roads'), '')
        self.assertEqual(
            self.admin.relocate_sql(info, 'other', 'roads'),
            'ALTER TABLE "data"."roads" SET SCHEMA "other";')
        self.assertEqual(
            self.admin.relocate_sql(info, 'data', 'new'),
            'ALTER TABLE "data"."roads" RENAME TO "new";')
        self.assertEqual(
            self.admin.relocate_sql(info, 'other', 'new').splitlines(),
            ['ALTER TABLE "data"."roads" SET SCHEMA "other";',
             'ALTER TABLE "other"."roads" RENAME TO "new";'])
        self.assertTrue(self.admin.relocate_table(None, info, 'data', 'roads'))

    def test_relocate_sql_with_overviews(self):
        moved = flat(self.admin.relocate_sql(
            self.raster_info(), 'other', 'dem'))
        self.assertIn(
            'ALTER TABLE "data"."o_2_dem" SET SCHEMA "other";', moved)
        self.assertIn(
            "AddOverviewConstraints( 'other', 'o_2_dem', 'rast', "
            "'other', 'dem', 'rast', 2)", moved)
        renamed = flat(self.admin.relocate_sql(
            self.raster_info(), 'data', 'terrain'))
        self.assertNotIn('SET SCHEMA', renamed)
        self.assertIn(
            'ALTER TABLE "data"."o_2_dem" RENAME TO "o_2_terrain";', renamed)

    def test_table_names_in_schema(self):
        other = self.registry.TableInfo('other', 'x', 'r', 0)
        self.assertEqual(
            self.registry.table_names_in_schema(
                [self.info(), self.raster_info(), other], 'data'),
            ['roads', 'dem', 'o_2_dem'])

    def test_labels(self):
        info = self.raster_info()
        info.pixel_types = ['8BUI', '8BUI']
        self.assertEqual(self.registry.pixel_types_label(info), '8BUI, 8BUI')
        info.pixel_types = '{8BUI,16BSI}'
        self.assertEqual(self.registry.pixel_types_label(info), '8BUI, 16BSI')
        info.pixel_types = None
        self.assertEqual(self.registry.pixel_types_label(info), '')
        self.assertEqual(self.registry.format_size(0.5), '0.5')
        self.assertEqual(self.registry.format_size(-2.0), '2')
        self.assertEqual(self.registry.format_size(10), '10')

    def test_base_type(self):
        self.assertEqual(
            self.registry.base_type('geometry(Point,3857)'), 'geometry')
        self.assertEqual(self.registry.base_type('public.raster'), 'raster')
        self.assertEqual(
            self.registry.base_type('character varying(20)'),
            'character varying')

    def test_preview_query(self):
        self.assertEqual(
            self.registry.preview_expression('geom', 'geometry(Point,3857)'),
            'left(ST_AsText("geom"), 200)')
        self.assertIn(
            'ST_Width("rast")',
            self.registry.preview_expression('rast', 'raster'))
        self.assertIn(
            'octet_length("data")',
            self.registry.preview_expression('data', 'bytea'))
        self.assertEqual(
            self.registry.preview_expression('name', 'text'),
            'left("name"::text, 200)')
        sql = flat(self.registry.preview_query(
            self.info(), [('id', 'integer'), ('geom', 'geometry')]))
        self.assertEqual(
            sql, 'SELECT left("id"::text, 200), left(ST_AsText("geom"), 200) '
                 'FROM "data"."roads" LIMIT 100;')

    def test_relations_query(self):
        sql = self.registry.relations_query()
        for name in ('spatial_ref_sys', 'raster_overviews', 'topology'):
            self.assertIn(f"'{name}'", sql)

    def test_default_expression(self):
        cases = {
            '5': '5', '-1.5': '-1.5', 'null': 'null', 'now()': 'now()',
            "'x'": "'x'", '1::text': '1::text', 'abc': "'abc'",
            "o'k": "'o''k'", 'current_date': 'current_date'}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(
                    self.admin.default_expression(value), expected)

    def test_valid_column_type(self):
        for column_type in self.admin.COLUMN_TYPES + [
                'numeric(10, 2)', 'integer[]', 'geometry(Point, 4326)',
                'public.my_type', 'my_schema."My Type"']:
            with self.subTest(column_type=column_type):
                self.assertTrue(self.admin.valid_column_type(column_type))
        for column_type in ('', '1abc', 'text; DROP TABLE x', "text'",
                            'text -- comment'):
            with self.subTest(column_type=column_type):
                self.assertFalse(self.admin.valid_column_type(column_type))

    def test_add_column_sql(self):
        self.assertEqual(
            self.admin.add_column_sql(self.info(), 'note', 'text', True, 'x'),
            'ALTER TABLE "data"."roads" ADD COLUMN "note" text '
            "DEFAULT 'x' NOT NULL;")
        self.assertEqual(
            self.admin.add_column_sql(
                self.info(), 'size', 'integer', False, ''),
            'ALTER TABLE "data"."roads" ADD COLUMN "size" integer;')

    def test_alter_column_sql(self):
        alter = 'ALTER TABLE "data"."roads" ALTER COLUMN "a"'
        old = ('a', 'integer', False, '1')
        self.assertEqual(
            self.admin.alter_column_sql(self.info(), old, old), '')
        self.assertTrue(self.admin.alter_column(None, self.info(), old, old))
        self.assertEqual(
            self.admin.alter_column_sql(
                self.info(), old, ('b', 'bigint', True, '2')).splitlines(),
            [f'{alter} DROP DEFAULT;',
             f'{alter} TYPE bigint USING "a"::bigint;',
             f'{alter} SET DEFAULT 2;',
             f'{alter} SET NOT NULL;',
             'ALTER TABLE "data"."roads" RENAME COLUMN "a" TO "b";'])
        self.assertEqual(
            self.admin.alter_column_sql(
                self.info(), ('a', 'text', True, ''),
                ('a', 'text', False, '')),
            f'{alter} DROP NOT NULL;')

    def test_privilege_sql_helpers(self):
        self.assertEqual(self.admin.role_sql('PUBLIC'), 'PUBLIC')
        self.assertEqual(self.admin.role_sql('my role'), '"my role"')
        self.assertEqual(
            self.admin.regclass(self.info()), '\'"data"."roads"\'::regclass')
        self.assertTrue(
            self.admin.apply_privileges(None, self.info(), 'role', [], []))
        self.assertTrue(self.admin.apply_schema_privileges(
            None, 'data', 'role', [], [], True))

    def test_progress_sql(self):
        self.assertIn(
            'pg_stat_progress_vacuum',
            self.admin.vacuum_progress_sql(self.info()))
        self.assertIn(
            'pg_stat_progress_create_index',
            self.admin.index_progress_sql(self.info()))

    def test_health_checks_are_complete(self):
        dialog = support.plugin_module('TableRegistry.UI.health_dialog')
        checks = set(self.health.HEALTH_CHECKS)
        self.assertEqual(set(self.health.health_queries()), checks)
        self.assertEqual(set(dialog.CHECK_LABELS), checks)
        self.assertEqual(set(dialog.CHECK_HINTS), checks)
        self.assertLessEqual(set(self.health.FIXABLE_CHECKS), checks)
        source = support.read_text('TableRegistry/TableRegistry.py')
        actions = source[source.index('def fix_finding'):
                         source.index('def table_layers')]
        for check in self.health.FIXABLE_CHECKS:
            with self.subTest(check=check):
                self.assertIn(f"'{check}':", actions)

    def test_detail_labels_are_complete(self):
        dialog = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        for kind in ('vector', 'raster', 'r', 'p', 'v', 'm', 'f'):
            self.assertIn(kind, dialog.KIND_LABELS)
        for key in ('selection', 'comment', 'rows', 'exact_rows', 'size',
                    'index_size', 'maintenance', 'owner', 'privileges',
                    'styles', 'primary_key', 'geometry', 'raster',
                    'overviews', 'columns', 'indexes', 'invalid'):
            self.assertIn(key, dialog.DETAIL_LABELS)
        for key in ('bands', 'scale', 'block_size', 'last_vacuum',
                    'last_analyze', 'dead_rows'):
            self.assertIn(key, dialog.SUB_LABELS)

    def test_styles_helpers(self):
        self.assertEqual(
            flat(self.styles.style_filter(self.info("o'k"))),
            "f_table_schema = 'data' AND f_table_name = 'o''k'")
        self.assertFalse(self.styles.layer_matches_table(
            support.memory_layer('roads'), self.info(), 'database'))


class RegistryDatabaseTest(support.DatabaseTestCase):
    SCHEMA = 'toolbox_test_registry'
    OTHER = 'toolbox_test_registry_b'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.registry = support.plugin_module(
            'TableRegistry.utils.registry_utils')
        cls.admin = support.plugin_module('TableRegistry.utils.admin_utils')
        cls.health = support.plugin_module('TableRegistry.utils.health_utils')
        cls.styles = support.plugin_module('TableRegistry.utils.style_utils')
        cls.execute(f'''
            DROP SCHEMA IF EXISTS {cls.OTHER} CASCADE;
            CREATE SCHEMA {cls.OTHER};
        ''')
        cls.drop_role()
        cls.connection.executeSql(f'CREATE ROLE {ROLE} NOLOGIN')
        cls.user = cls.connection.executeSql('SELECT current_user')[0][0]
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

    def info(self, name: str, schema: str = ''):
        for info in self.registry.load_tables(self.connection):
            if (info.schema, info.name) == (schema or self.SCHEMA, name):
                return info
        self.fail(f'{name} is not in the registry')

    def names(self, schema: str = '') -> list:
        return [row[0] for row in self.query(f'''
            SELECT relname FROM pg_class AS relations
            JOIN pg_namespace AS namespaces
                ON namespaces.oid = relations.relnamespace
            WHERE namespaces.nspname = '{schema or self.SCHEMA}'
                AND relations.relkind IN ('r', 'v', 'm')
        ''')]

    def test_load_tables(self):
        self.execute(f'''
            CREATE VIEW {self.SCHEMA}.listed_view AS
                SELECT * FROM {self.SCHEMA}.points;
            CREATE MATERIALIZED VIEW {self.SCHEMA}.listed_matview AS
                SELECT * FROM {self.SCHEMA}.points;
        ''')
        tables = {(info.schema, info.name): info
                  for info in self.registry.load_tables(self.connection)}
        points = tables[(self.SCHEMA, 'points')]
        self.assertEqual(points.relkind, 'r')
        self.assertEqual(points.geometry_columns, [('geom', 'POINT', 3857, 2)])
        self.assertEqual(self.registry.kind_key(points), 'vector')
        self.assertIsNotNone(points.index_size)
        self.assertTrue(points.index_size_label)
        dem = tables[(self.SCHEMA, 'dem')]
        self.assertTrue(dem.is_raster())
        self.assertEqual(dem.raster_column, 'rast')
        self.assertEqual(dem.raster_srid, 3857)
        self.assertEqual(dem.num_bands, 1)
        self.assertEqual(tuple(dem.block_size), (32, 32))
        self.assertEqual(self.registry.pixel_types_label(dem), '32BF')
        view = tables[(self.SCHEMA, 'listed_view')]
        self.assertEqual(view.relkind, 'v')
        self.assertTrue(view.is_vector())
        self.assertIsNone(view.index_size)
        self.assertEqual(
            tables[(self.SCHEMA, 'listed_matview')].relkind, 'm')
        self.assertNotIn(('public', 'spatial_ref_sys'), tables)

    def test_details(self):
        details = self.registry.details_rows(
            self.connection, self.info('points'))
        self.assertEqual(details['primary_key'], [('', 'id')])
        self.assertEqual(
            details['geometry'], [('geom', 'POINT, SRID 3857, 2D')])
        self.assertEqual(details['columns'], [
            ('id', 'integer'), ('name', 'text'),
            ('geom', 'geometry(Point,3857)')])
        self.assertIn('points_pkey', dict(details['indexes']))
        raster = dict(self.registry.details_rows(
            self.connection, self.info('dem'))['raster'])
        self.assertEqual(raster, {
            'rast': 'SRID 3857', 'bands': '1 (32BF)', 'scale': '1 x 1 m',
            'block_size': '32 x 32'})

    def test_comments(self):
        self.copy('points', 'commented')
        info = self.info('commented')
        self.assertEqual(
            self.registry.table_comment(self.connection, info), '')
        self.assertTrue(
            self.admin.set_table_comment(self.connection, info, "it's here"))
        self.assertEqual(
            self.registry.table_comment(self.connection, info), "it's here")
        self.connection.executeSql(f'''
            COMMENT ON COLUMN {self.SCHEMA}.commented.name IS 'label'
        ''')
        details = self.registry.details_rows(self.connection, info)
        self.assertEqual(details['comment'], [('', "it's here")])
        self.assertIn(('name', 'text - label'), details['columns'])
        self.assertEqual(self.admin.comment_ddl(self.connection, info), [
            f'COMMENT ON TABLE "{self.SCHEMA}"."commented" '
            "IS 'it''s here';",
            f'COMMENT ON COLUMN "{self.SCHEMA}"."commented"."name" '
            "IS 'label';"])
        self.assertTrue(
            self.admin.set_table_comment(self.connection, info, ''))
        self.assertEqual(
            self.registry.table_comment(self.connection, info), '')

    def test_rename_and_drop(self):
        self.copy('points', 'to_rename')
        info = self.info('to_rename')
        self.assertFalse(
            self.registry.rename_table(self.connection, info, 'points'))
        self.assertTrue(
            self.registry.rename_table(self.connection, info, 'renamed'))
        self.assertNotIn('to_rename', self.names())
        renamed = self.info('renamed')
        self.assertTrue(self.registry.drop_table(self.connection, renamed))
        self.assertNotIn('renamed', self.names())
        self.assertFalse(self.registry.drop_table(self.connection, renamed))

    def test_views_rename_and_drop(self):
        self.execute(f'''
            CREATE VIEW {self.SCHEMA}.plain_view AS
                SELECT * FROM {self.SCHEMA}.points;
            CREATE MATERIALIZED VIEW {self.SCHEMA}.plain_matview AS
                SELECT * FROM {self.SCHEMA}.points;
        ''')
        for name in ('plain_view', 'plain_matview'):
            with self.subTest(name=name):
                self.assertTrue(self.registry.rename_table(
                    self.connection, self.info(name), f'{name}_2'))
                self.assertTrue(self.admin.relocate_table(
                    self.connection, self.info(f'{name}_2'), self.OTHER,
                    name))
                self.assertTrue(self.registry.drop_table(
                    self.connection, self.info(name, self.OTHER)))
                self.assertNotIn(name, self.names(self.OTHER))

    def test_raster_with_overviews(self):
        self.copy('dem', 'terrain')
        self.assertTrue(self.admin.build_overviews(
            self.connection, self.info('terrain'), 4))
        info = self.info('terrain')
        self.assertEqual(info.overviews, [
            (self.SCHEMA, 'o_2_terrain', 2), (self.SCHEMA, 'o_4_terrain', 4)])
        self.assertNotIn('o_2_terrain', [
            table.name for table
            in self.registry.load_tables(self.connection)])
        self.assertEqual(
            [row[0] for row in self.registry.details_rows(
                self.connection, info)['overviews']], ['1:2', '1:4'])
        self.assertTrue(self.admin.build_overviews(self.connection, info, 2))
        self.assertEqual(
            self.info('terrain').overviews, [(self.SCHEMA, 'o_2_terrain', 2)])
        self.assertTrue(self.registry.rename_table(
            self.connection, self.info('terrain'), 'relief'))
        self.assertEqual(
            self.info('relief').overviews, [(self.SCHEMA, 'o_2_relief', 2)])
        self.assertTrue(self.admin.relocate_table(
            self.connection, self.info('relief'), self.OTHER, 'moved'))
        moved = self.info('moved', self.OTHER)
        self.assertEqual(moved.overviews, [(self.OTHER, 'o_2_moved', 2)])
        self.assertTrue(self.registry.drop_table(self.connection, moved))
        self.assertEqual(
            [name for name in self.names(self.OTHER) if 'moved' in name], [])

    def test_relocate_table(self):
        self.copy('points', 'to_move')
        self.assertTrue(self.admin.relocate_table(
            self.connection, self.info('to_move'), self.OTHER, 'to_move'))
        self.assertIn('to_move', self.names(self.OTHER))
        self.assertTrue(self.admin.relocate_table(
            self.connection, self.info('to_move', self.OTHER), self.OTHER,
            'moved_table'))
        self.assertTrue(self.admin.relocate_table(
            self.connection, self.info('moved_table', self.OTHER),
            self.SCHEMA, 'moved_back'))
        self.assertIn('moved_back', self.names())
        self.assertFalse(self.admin.relocate_table(
            self.connection, self.info('moved_back'), self.SCHEMA, 'points'))

    def test_copy_table(self):
        self.execute(f'''
            CREATE VIEW {self.SCHEMA}.copied_view AS
                SELECT * FROM {self.SCHEMA}.points WHERE id <= 5;
        ''')
        self.assertTrue(self.admin.copy_table(
            self.connection, self.info('points'), self.OTHER, 'points_copy'))
        copied = self.info('points_copy', self.OTHER)
        self.assertEqual(self.admin.count_rows(self.connection, copied), 36)
        self.assertEqual(
            self.admin.primary_key_columns(self.connection, copied), ['id'])
        self.assertTrue(self.admin.copy_table(
            self.connection, self.info('copied_view'), self.SCHEMA,
            'view_copy'))
        self.assertEqual(self.relation_kind('view_copy'), 'r')
        self.assertEqual(self.rows('view_copy'), 5)
        self.assertFalse(self.admin.copy_table(
            self.connection, self.info('points'), self.SCHEMA, 'view_copy'))

    def test_copy_vector_to_database(self):
        uri = self.connection.uri()
        info = self.info('points')
        self.assertTrue(self.admin.copy_to_database(
            self.connection, info, uri, self.OTHER, 'points_db', False, True))
        copied = self.info('points_db', self.OTHER)
        self.assertEqual(self.admin.count_rows(self.connection, copied), 36)
        self.assertEqual(copied.geometry_columns, [('geom', 'POINT', 3857, 2)])
        self.assertEqual(
            self.admin.primary_key_columns(self.connection, copied), ['id'])
        self.assertEqual(
            [name for name, _ in self.registry.table_indexes(
                self.connection, copied) if name == 'points_db_geom_idx'],
            ['points_db_geom_idx'])
        self.assertFalse(self.admin.copy_to_database(
            self.connection, info, uri, self.OTHER, 'points_db', False, False))
        self.assertTrue(self.admin.copy_to_database(
            self.connection, info, uri, self.OTHER, 'points_db', True, False))
        self.assertEqual(
            self.admin.count_rows(
                self.connection, self.info('points_db', self.OTHER)), 36)

    def test_copy_of_missing_table_to_database(self):
        missing = self.registry.TableInfo(
            self.SCHEMA, 'toolbox_missing', 'r', 0)
        self.assertFalse(self.admin.copy_to_database(
            self.connection, missing, self.connection.uri(), self.OTHER,
            'never_copied', False, False))
        self.assertNotIn('never_copied', self.names(self.OTHER))

    def test_copy_plain_table_to_database(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.plain
                (id serial PRIMARY KEY, name text);
            INSERT INTO {self.SCHEMA}.plain (name) VALUES ('a'), ('b');
        ''')
        self.assertTrue(self.admin.copy_to_database(
            self.connection, self.info('plain'), self.connection.uri(),
            self.OTHER, 'plain_db', False, True))
        copied = self.info('plain_db', self.OTHER)
        self.assertEqual(self.admin.count_rows(self.connection, copied), 2)
        self.assertFalse(copied.is_vector())

    def test_copy_raster_to_database(self):
        uri = self.connection.uri()
        info = self.info('dem')
        self.assertTrue(self.admin.copy_to_database(
            self.connection, info, uri, self.OTHER, 'dem_db', False, True))
        copied = self.info('dem_db', self.OTHER)
        self.assertEqual(self.admin.count_rows(self.connection, copied), 4)
        self.assertEqual(copied.raster_srid, 3857)
        self.assertEqual(tuple(copied.block_size), (32, 32))
        self.assertEqual(self.scalar(f'''
            SELECT (ST_SummaryStatsAgg(rast, 1, true)).sum
            FROM {self.OTHER}.dem_db
        '''), self.scalar(f'''
            SELECT (ST_SummaryStatsAgg(rast, 1, true)).sum
            FROM {self.SCHEMA}.dem
        '''))
        self.assertFalse(self.admin.copy_to_database(
            self.connection, info, uri, self.OTHER, 'dem_db', False, True))
        self.assertTrue(self.admin.copy_to_database(
            self.connection, info, uri, self.OTHER, 'dem_db', True, True))
        self.assertEqual(self.admin.count_rows(self.connection, copied), 4)

    def test_statistics(self):
        info = self.info('points')
        self.assertEqual(self.admin.count_rows(self.connection, info), 36)
        self.assertTrue(self.admin.table_size(self.connection, info))
        self.assertEqual(
            self.admin.table_owner(self.connection, info), self.user)
        self.assertEqual(
            [name for name, _ in self.admin.table_maintenance(
                self.connection, info)],
            ['last_vacuum', 'last_analyze', 'dead_rows'])
        self.assertEqual(
            self.admin.column_names(self.connection, info),
            ['id', 'name', 'geom'])
        missing = self.registry.TableInfo(self.SCHEMA, 'missing', 'r', 0)
        self.assertIsNone(self.admin.count_rows(self.connection, missing))
        self.assertIsNone(self.admin.table_size(self.connection, missing))

    def test_spatial_index(self):
        self.copy('points', 'no_index', False)
        info = self.info('no_index')
        self.assertFalse(
            self.admin.has_spatial_index(self.connection, info, 'geom'))
        self.assertTrue(
            self.admin.create_spatial_index(self.connection, info, 'geom'))
        self.assertTrue(
            self.admin.has_spatial_index(self.connection, info, 'geom'))
        self.assertFalse(
            self.admin.create_spatial_index(self.connection, info, 'geom'))

    def test_spatial_index_on_quoted_column(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.quoted AS
                SELECT id, geom AS "The Geom" FROM {self.SCHEMA}.points;
        ''')
        info = self.info('quoted')
        self.assertFalse(
            self.admin.has_spatial_index(self.connection, info, 'The Geom'))
        self.assertTrue(self.admin.create_spatial_index(
            self.connection, info, 'The Geom'))
        self.assertTrue(
            self.admin.has_spatial_index(self.connection, info, 'The Geom'))

    def test_raster_spatial_index(self):
        self.copy('dem', 'no_index_raster', False)
        info = self.info('no_index_raster')
        self.assertFalse(
            self.admin.has_spatial_index(self.connection, info, 'rast'))
        self.assertTrue(
            self.admin.create_spatial_index(self.connection, info, 'rast'))
        self.assertTrue(
            self.admin.has_spatial_index(self.connection, info, 'rast'))

    def test_primary_key(self):
        self.copy('points', 'no_key', False)
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.no_id AS
                SELECT name, geom FROM {self.SCHEMA}.points;
            CREATE TABLE {self.SCHEMA}.two_keys
                (a integer, b integer, PRIMARY KEY (a, b));
        ''')
        info = self.info('no_key')
        self.assertEqual(
            self.admin.primary_key_columns(self.connection, info), [])
        self.assertIsNone(self.registry.primary_key(self.connection, info))
        self.assertEqual(
            self.admin.add_primary_key(self.connection, info), 'pk_id')
        self.assertEqual(
            self.registry.primary_key(self.connection, info), 'pk_id')
        self.assertIsNone(self.admin.add_primary_key(self.connection, info))
        self.assertEqual(
            self.admin.add_primary_key(self.connection, self.info('no_id')),
            'id')
        two = self.info('two_keys')
        self.assertEqual(
            self.registry.primary_key(self.connection, two), 'a, b')
        self.assertEqual(
            self.admin.primary_key_columns(self.connection, two), ['a', 'b'])

    def test_invalid_geometries(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.broken (
                id serial PRIMARY KEY, geom geometry(Polygon, 3857));
            INSERT INTO {self.SCHEMA}.broken (geom) VALUES
                (ST_GeomFromText(
                    'POLYGON((0 0, 10 10, 10 0, 0 10, 0 0))', 3857)),
                (ST_MakeEnvelope(0, 0, 1, 1, 3857));
            CREATE TABLE {self.SCHEMA}.broken_no_key AS
                SELECT geom FROM {self.SCHEMA}.broken;
        ''')
        count, rows = self.admin.invalid_geometries(
            self.connection, self.info('broken'), 'geom')
        self.assertEqual(count, 1)
        self.assertEqual(rows[0][0], '1')
        self.assertIn('Self-intersection', rows[0][1])
        count, rows = self.admin.invalid_geometries(
            self.connection, self.info('broken_no_key'), 'geom')
        self.assertEqual((count, rows[0][0]), (1, '(0,1)'))
        self.assertEqual(
            self.admin.invalid_geometries(
                self.connection, self.info('polygons'), 'geom'), (0, []))
        self.assertEqual(
            self.admin.invalid_geometries(
                self.connection, self.info('polygons'), 'missing'),
            (None, []))

    def test_vacuum_and_refresh(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.refreshed_source AS
                SELECT * FROM {self.SCHEMA}.points;
            CREATE MATERIALIZED VIEW {self.SCHEMA}.refreshed AS
                SELECT * FROM {self.SCHEMA}.refreshed_source;
            DELETE FROM {self.SCHEMA}.refreshed_source WHERE id > 10;
        ''')
        self.assertTrue(self.admin.vacuum_analyze(
            self.connection, self.info('refreshed_source')))
        info = self.info('refreshed')
        self.assertEqual(self.admin.count_rows(self.connection, info), 36)
        self.assertTrue(
            self.admin.refresh_materialized_view(self.connection, info))
        self.assertEqual(self.admin.count_rows(self.connection, info), 10)
        self.assertFalse(self.admin.refresh_materialized_view(
            self.connection, self.info('points')))

    def test_update_srid(self):
        self.copy('points', 'srid_points')
        self.assertTrue(self.admin.update_srid(
            self.connection, self.info('srid_points'), 'geom', 4326))
        self.assertEqual(
            self.info('srid_points').geometry_columns,
            [('geom', 'POINT', 4326, 2)])
        self.assertEqual(self.scalar(f'''
            SELECT DISTINCT ST_SRID(geom) FROM {self.SCHEMA}.srid_points
        '''), 4326)

    def test_force_geometry_type(self):
        self.copy('polygons', 'multi')
        info = self.info('multi')
        self.assertTrue(self.admin.force_geometry_type(
            self.connection, info, 'geom', 'MULTIPOLYGON', 3857))
        self.assertEqual(
            self.info('multi').geometry_columns,
            [('geom', 'MULTIPOLYGON', 3857, 2)])
        self.assertFalse(self.admin.force_geometry_type(
            self.connection, info, 'geom', 'POINT', 3857))
        self.assertTrue(self.admin.force_geometry_type(
            self.connection, info, 'geom', 'GEOMETRY', 3857))

    def test_raster_constraints_and_retile(self):
        self.copy('dem', 'raw', False)
        info = self.info('raw')
        self.assertEqual(info.raster_srid, 0)
        self.assertEqual(
            self.registry.raster_resolution(self.connection, info), '1 x 1 m')
        self.assertTrue(
            self.admin.add_raster_constraints(self.connection, info))
        info = self.info('raw')
        self.assertEqual(info.raster_srid, 3857)
        self.assertTrue(self.admin.retile(self.connection, info, 16, 'raw_16'))
        tiles = self.info('raw_16')
        self.assertEqual(self.admin.count_rows(self.connection, tiles), 16)
        self.assertEqual(tuple(tiles.block_size), (16, 16))
        self.assertTrue(
            self.admin.has_spatial_index(self.connection, tiles, 'rast'))
        self.assertFalse(
            self.admin.retile(self.connection, info, 16, 'raw_16'))

    def test_ddl(self):
        self.copy('points', 'described')
        self.execute(f'''
            CREATE INDEX described_name_idx
                ON {self.SCHEMA}.described (name);
            COMMENT ON TABLE {self.SCHEMA}.described IS 'described table';
            CREATE VIEW {self.SCHEMA}.described_view AS
                SELECT id, name FROM {self.SCHEMA}.described WHERE id < 3;
            CREATE MATERIALIZED VIEW {self.SCHEMA}.described_matview AS
                SELECT id FROM {self.SCHEMA}.described;
        ''')
        ddl = self.admin.table_ddl(self.connection, self.info('described'))
        self.assertTrue(ddl.startswith(
            f'CREATE TABLE "{self.SCHEMA}"."described" (\n'))
        self.assertIn('    "id" integer NOT NULL DEFAULT nextval(', ddl)
        self.assertIn('    "geom" geometry(Point,3857)', ddl)
        self.assertIn(
            'CONSTRAINT "described_pkey" PRIMARY KEY (id)', ddl)
        self.assertIn('CREATE INDEX described_name_idx', ddl)
        self.assertNotIn('CREATE UNIQUE INDEX described_pkey', ddl)
        self.assertIn("IS 'described table';", ddl)
        for name, keyword in (('described_view', 'VIEW'),
                              ('described_matview', 'MATERIALIZED VIEW')):
            with self.subTest(name=name):
                info = self.info(name)
                ddl = self.admin.table_ddl(self.connection, info)
                self.assertTrue(ddl.startswith(
                    f'CREATE {keyword} "{self.SCHEMA}"."{name}" AS\n'))
                self.assertTrue(
                    self.registry.drop_table(self.connection, info))
                self.connection.executeSql(ddl)
                self.assertIn(name, self.names())
        missing = self.registry.TableInfo(self.SCHEMA, 'missing', 'r', 0)
        self.assertIsNone(self.admin.table_ddl(self.connection, missing))
        foreign = self.registry.TableInfo(self.SCHEMA, 'points', 'f', 0)
        self.assertIsNone(self.admin.table_ddl(self.connection, foreign))

    def test_privileges(self):
        self.copy('points', 'granted')
        info = self.info('granted')
        self.assertIn(ROLE, self.admin.role_names(self.connection))
        self.assertEqual(
            self.admin.role_privileges(self.connection, info, ROLE), set())
        self.assertTrue(self.admin.apply_privileges(
            self.connection, info, ROLE, ['INSERT', 'SELECT'], []))
        self.assertEqual(
            self.admin.role_privileges(self.connection, info, ROLE),
            {'INSERT', 'SELECT'})
        self.assertIn(
            (ROLE, 'INSERT, SELECT'),
            self.admin.table_privileges(self.connection, info))
        self.assertTrue(self.admin.apply_privileges(
            self.connection, info, ROLE, ['UPDATE'], ['INSERT']))
        self.assertEqual(
            self.admin.role_privileges(self.connection, info, ROLE),
            {'SELECT', 'UPDATE'})
        self.assertTrue(self.admin.apply_privileges(
            self.connection, info, 'PUBLIC', ['SELECT'], []))
        self.assertEqual(
            self.admin.role_privileges(self.connection, info, 'PUBLIC'),
            {'SELECT'})
        self.assertFalse(self.admin.apply_privileges(
            self.connection, info, 'toolbox_missing_role', ['SELECT'], []))

    def test_schema_privileges(self):
        schema = f'{self.SCHEMA}_p'
        self.execute(f'''
            DROP SCHEMA IF EXISTS {schema} CASCADE;
            CREATE SCHEMA {schema};
            CREATE TABLE {schema}.first (id integer);
            CREATE TABLE {schema}.second (id integer);
            GRANT SELECT ON {schema}.first TO {ROLE};
        ''')
        try:
            self.assertEqual(
                self.admin.schema_role_privileges(
                    self.connection, schema, ROLE), (set(), {'SELECT'}))
            self.assertTrue(self.admin.apply_schema_privileges(
                self.connection, schema, ROLE, ['INSERT', 'SELECT'], [],
                True))
            self.assertEqual(
                self.admin.schema_role_privileges(
                    self.connection, schema, ROLE),
                ({'INSERT', 'SELECT'}, set()))
            self.assertTrue(self.scalar(
                f"SELECT has_schema_privilege('{ROLE}', '{schema}', 'USAGE')"))
            self.connection.executeSql(
                f'CREATE TABLE {schema}.third (id integer)')
            third = self.registry.TableInfo(schema, 'third', 'r', 0)
            self.assertEqual(
                self.admin.role_privileges(self.connection, third, ROLE),
                {'INSERT', 'SELECT'})
            self.assertTrue(self.admin.apply_schema_privileges(
                self.connection, schema, ROLE, [], ['INSERT'], False))
            self.assertEqual(
                self.admin.schema_role_privileges(
                    self.connection, schema, ROLE), ({'SELECT'}, set()))
        finally:
            self.connection.executeSql(f'DROP SCHEMA {schema} CASCADE')

    def test_change_owner(self):
        self.copy('points', 'owned')
        info = self.info('owned')
        self.assertTrue(self.admin.change_owner(self.connection, info, ROLE))
        self.assertEqual(self.admin.table_owner(self.connection, info), ROLE)
        self.assertTrue(
            self.admin.change_owner(self.connection, info, self.user))
        self.assertEqual(
            self.admin.table_owner(self.connection, info), self.user)
        self.assertFalse(self.admin.change_owner(
            self.connection, info, 'toolbox_missing_role'))

    def test_columns(self):
        self.copy('points', 'edited')
        info = self.info('edited')
        definitions = self.admin.column_definitions(self.connection, info)
        self.assertEqual(
            [column[:3] for column in definitions],
            [('id', 'integer', True), ('name', 'text', False),
             ('geom', 'geometry(Point,3857)', False)])
        self.assertTrue(definitions[0][3].startswith('nextval('))
        self.assertTrue(self.admin.add_column(
            self.connection, info, 'note', 'text', True, 'none'))
        self.assertTrue(self.admin.add_column(
            self.connection, info, 'size', 'integer', False, ''))
        self.assertFalse(self.admin.add_column(
            self.connection, info, 'size', 'integer', False, ''))
        columns = {column[0]: column for column
                   in self.admin.column_definitions(self.connection, info)}
        self.assertEqual(
            columns['note'], ('note', 'text', True, "'none'::text"))
        self.assertEqual(columns['size'], ('size', 'integer', False, ''))
        self.assertEqual(self.scalar(
            f'SELECT DISTINCT note FROM {self.SCHEMA}.edited'), 'none')
        self.assertFalse(self.admin.alter_column(
            self.connection, info, columns['size'],
            ('size', 'integer', True, '')))
        self.connection.executeSql(
            f'UPDATE {self.SCHEMA}.edited SET size = 1')
        self.assertTrue(self.admin.alter_column(
            self.connection, info, columns['size'],
            ('amount', 'bigint', True, '7')))
        self.assertFalse(self.admin.alter_column(
            self.connection, info, columns['note'],
            ('note', 'integer', True, "'none'::text")))
        columns = {column[0]: column for column
                   in self.admin.column_definitions(self.connection, info)}
        self.assertEqual(columns['amount'], ('amount', 'bigint', True, '7'))
        self.assertTrue(
            self.admin.drop_column(self.connection, info, 'amount'))
        self.assertFalse(
            self.admin.drop_column(self.connection, info, 'amount'))
        self.assertEqual(
            self.columns('edited'), ['id', 'name', 'geom', 'note'])

    def test_preview(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.previewed AS
                SELECT id, repeat('x', 500) AS long_text, NULL::text AS empty,
                    'abc'::bytea AS data, geom
                FROM {self.SCHEMA}.points, generate_series(1, 4);
        ''')
        columns, rows = self.registry.preview_rows(
            self.connection, self.info('previewed'))
        self.assertEqual(
            columns, ['id', 'long_text', 'empty', 'data', 'geom'])
        self.assertEqual(len(rows), self.registry.PREVIEW_LIMIT)
        self.assertEqual(len(rows[0][1]), self.registry.PREVIEW_TEXT_LIMIT)
        self.assertIsNone(rows[0][2])
        self.assertEqual(rows[0][3], 'bytea, 3 B')
        self.assertTrue(rows[0][4].startswith('POINT('))
        columns, rows = self.registry.preview_rows(
            self.connection, self.info('dem'))
        self.assertEqual(columns, ['rid', 'rast'])
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0][1], 'raster 32 x 32')
        missing = self.registry.TableInfo(self.SCHEMA, 'missing', 'r', 0)
        self.assertIsNone(self.registry.preview_rows(self.connection, missing))

    def test_health_check(self):
        self.execute(f'''
            CREATE TABLE {self.SCHEMA}.unhealthy AS
                SELECT * FROM {self.SCHEMA}.points;
            CREATE TABLE {self.SCHEMA}.unhealthy_raster AS
                SELECT * FROM {self.SCHEMA}.dem;
        ''')
        findings = self.health.run_health_check(self.connection)
        self.assertEqual(set(findings), set(self.health.HEALTH_CHECKS))
        self.assertIn(
            (self.SCHEMA, 'unhealthy', ''), findings['no_primary_key'])
        self.assertIn(
            (self.SCHEMA, 'unhealthy', 'geom'), findings['no_spatial_index'])
        self.assertIn(
            (self.SCHEMA, 'unhealthy_raster', 'rast'),
            findings['raster_no_constraints'])
        self.assertNotIn(
            (self.SCHEMA, 'points', ''), findings['no_primary_key'])
        self.assertNotIn(
            (self.SCHEMA, 'dem', 'rast'), findings['raster_no_constraints'])
        self.assertTrue(self.admin.add_primary_key(
            self.connection, self.info('unhealthy')))
        self.assertTrue(self.admin.create_spatial_index(
            self.connection, self.info('unhealthy'), 'geom'))
        self.assertTrue(self.admin.add_raster_constraints(
            self.connection, self.info('unhealthy_raster')))
        findings = self.health.run_health_check(self.connection)
        self.assertNotIn(
            (self.SCHEMA, 'unhealthy', ''), findings['no_primary_key'])
        self.assertNotIn(
            (self.SCHEMA, 'unhealthy', 'geom'), findings['no_spatial_index'])
        self.assertNotIn(
            (self.SCHEMA, 'unhealthy_raster', 'rast'),
            findings['raster_no_constraints'])

    def test_health_queries_run(self):
        self.assertTrue(self.health.has_raster_support(self.connection))
        for check, sql in self.health.health_queries().items():
            with self.subTest(check=check):
                rows = self.utils.make_query(self.connection, sql)
                self.assertIsNotNone(rows)
                for row in rows:
                    self.assertEqual(len(row), 3)

    def test_progress_queries_run(self):
        info = self.info('points')
        for sql in (self.admin.vacuum_progress_sql(info),
                    self.admin.index_progress_sql(info)):
            self.assertEqual(self.utils.make_query(self.connection, sql), [])

    def test_styles(self):
        self.copy('points', 'styled')
        info = self.info('styled')
        layer = self.vector_layer('styled')
        database = self.utils.database_name(self.connection)
        self.assertTrue(self.styles.layer_matches_table(layer, info, database))
        self.assertFalse(
            self.styles.layer_matches_table(layer, info, 'other_database'))
        self.assertFalse(self.styles.layer_matches_table(
            layer, self.info('points'), database))
        self.assertEqual(self.styles.table_styles(self.connection, info), [])
        for name in ('first', 'second'):
            if hasattr(layer, 'saveStyleToDatabaseV2'):
                error = layer.saveStyleToDatabaseV2(name, '', False, '')[1]
            else:
                error = layer.saveStyleToDatabase(name, '', False, '')
            self.assertFalse(error)
        self.assertTrue(self.styles.has_style_table(self.connection))
        styles = self.styles.table_styles(self.connection, info)
        self.assertEqual([style[1] for style in styles], ['first', 'second'])
        self.assertEqual({style[2] for style in styles}, {'geom'})
        self.assertEqual([len(style) for style in styles], [8, 8])
        first, second = styles[0][0], styles[1][0]
        self.assertIn('<qgis', self.styles.style_qml(self.connection, first))
        self.assertIsNone(self.styles.style_qml(self.connection, -1))
        self.assertTrue(self.styles.set_default_style(
            self.connection, info, second, 'geom'))
        styles = self.styles.table_styles(self.connection, info)
        self.assertEqual(
            [(style[1], bool(style[3])) for style in styles],
            [('second', True), ('first', False)])
        self.assertTrue(
            self.styles.rename_style(self.connection, first, "it's first"))
        self.assertTrue(self.styles.delete_style(self.connection, second))
        self.assertEqual(
            [style[1] for style
             in self.styles.table_styles(self.connection, info)],
            ["it's first"])


class ExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.export = support.plugin_module('TableRegistry.utils.export_utils')
        cls.target = QgsCoordinateReferenceSystem('EPSG:4326')

    def run_export(self, function: str, name: str, layer, answers: dict):
        base = getattr(self.export, name)
        methods = {
            method: (lambda dialog, value=value: value)
            for method, value in answers.items()}
        with mock.patch.object(
                self.export, name, type(name, (base,), methods)):
            return getattr(self.export, function)(layer, None)

    def export_vector(self, layer, **answers) -> tuple:
        return self.run_export(
            'export_vector', 'QgsVectorLayerSaveAsDialog', layer, answers)

    def export_raster(self, layer, **answers) -> tuple:
        return self.run_export(
            'export_raster', 'QgsRasterLayerSaveAsDialog', layer, answers)

    def transformed(self, layer):
        return QgsCoordinateTransform(
            layer.crs(), self.target,
            QgsProject.instance()).transformBoundingBox(layer.extent())

    def missing_path(self, name: str) -> str:
        return os.path.join(support.PROFILE_DIR, 'missing_directory', name)

    def test_vector_export(self):
        layer = support.memory_layer('to export')
        self.assertEqual(self.export_vector(layer, exec=0), (None, '', None))
        answers = {
            'exec': 1, 'fileName': support.temp_path('exported.gpkg'),
            'format': 'GPKG', 'layerName': 'saved', 'addToCanvas': True}
        done, written, exported = self.export_vector(layer, **answers)
        self.assertTrue(done)
        self.assertTrue(os.path.isfile(written))
        self.assertTrue(exported.isValid())
        self.assertEqual(
            (exported.name(), exported.featureCount()), ('saved', 3))
        self.assertEqual(exported.crs().authid(), 'EPSG:3857')
        answers.update(
            fileName=support.temp_path('quiet.gpkg'), addToCanvas=False)
        done, written, exported = self.export_vector(layer, **answers)
        self.assertTrue(done)
        self.assertTrue(os.path.isfile(written))
        self.assertIsNone(exported)

    def test_vector_export_options(self):
        layer = support.memory_layer('to export')
        extent = self.transformed(layer)
        extent.grow(0.001)
        done, written, exported = self.export_vector(
            layer, exec=1, fileName=support.temp_path('options.gpkg'),
            format='GPKG', layerName='', addToCanvas=True, crs=self.target,
            hasFilterExtent=True, filterExtent=extent, persistMetadata=False)
        self.assertTrue(done)
        self.assertTrue(exported.isValid())
        self.assertEqual(exported.name(), 'to export')
        self.assertEqual(exported.crs().authid(), 'EPSG:4326')
        self.assertEqual(exported.featureCount(), 3)

    def test_vector_export_failure(self):
        done, message, exported = self.export_vector(
            support.memory_layer('to export'), exec=1,
            fileName=self.missing_path('failed.gpkg'), format='GPKG',
            layerName='saved', addToCanvas=True)
        self.assertIs(done, False)
        self.assertTrue(message)
        self.assertIsNone(exported)

    def test_raster_export(self):
        layer = QgsRasterLayer(support.raster_file('to export'), 'to export')
        self.assertEqual(self.export_raster(layer, exec=0), (None, '', None))
        path = support.temp_path('exported.tif')
        answers = {'exec': 1, 'outputFileName': path, 'outputFormat': 'GTiff',
                   'addToCanvas': True}
        done, written, exported = self.export_raster(layer, **answers)
        self.assertTrue(done)
        self.assertEqual(written, path)
        self.assertTrue(exported.isValid())
        self.assertEqual(
            (exported.name(), exported.width(), exported.height()),
            ('to export', 64, 64))
        modes = self.export.QgsRasterLayerSaveAsDialog.Mode
        answers.update(
            outputFileName=support.temp_path('rendered.tif'),
            mode=modes.RenderedImageMode, addToCanvas=False)
        done, written, exported = self.export_raster(layer, **answers)
        self.assertTrue(done)
        self.assertIsNone(exported)
        rendered = QgsRasterLayer(written, 'rendered')
        self.assertTrue(rendered.isValid())
        self.assertEqual(rendered.bandCount(), 4)

    def test_raster_export_as_tiles(self):
        layer = QgsRasterLayer(support.raster_file('to tile'), 'to tile')
        folder = support.temp_path('tiles')
        done, written, exported = self.export_raster(
            layer, exec=1, outputFileName=folder, outputFormat='GTiff',
            addToCanvas=False, tileMode=True, maximumTileSizeX=32,
            maximumTileSizeY=32)
        self.assertTrue(done, written)
        names = os.listdir(folder)
        self.assertEqual(
            len([name for name in names if name.endswith('.tif')]), 4)
        self.assertEqual(
            len([name for name in names if name.endswith('.vrt')]), 1)

    def test_raster_export_to_other_crs(self):
        layer = QgsRasterLayer(support.raster_file('to export'), 'to export')
        modes = self.export.QgsRasterLayerSaveAsDialog.Mode
        for mode in (modes.RawDataMode, modes.RenderedImageMode):
            with self.subTest(mode=mode):
                done, written, exported = self.export_raster(
                    layer, exec=1, mode=mode,
                    outputFileName=support.temp_path('warped.tif'),
                    outputFormat='GTiff', addToCanvas=True,
                    outputCrs=self.target,
                    outputRectangle=self.transformed(layer))
                self.assertTrue(done)
                self.assertTrue(exported.isValid())
                self.assertEqual(exported.crs().authid(), 'EPSG:4326')

    def test_raster_export_failure(self):
        layer = QgsRasterLayer(support.raster_file('to export'), 'to export')
        done, message, exported = self.export_raster(
            layer, exec=1, outputFileName=self.missing_path('failed.tif'),
            outputFormat='GTiff', addToCanvas=True)
        self.assertIs(done, False)
        self.assertTrue(message)
        self.assertIsNone(exported)


if __name__ == '__main__':
    unittest.main()
