# -*- coding: utf-8 -*-
import hashlib
import hmac
import math
import unittest
from base64 import b64decode, b64encode
from unittest import mock

from qgis.PyQt.QtWidgets import QComboBox, QDialog, QMessageBox, \
    QPushButton
from qgis.PyQt.QtCore import Qt
from qgis.core import QgsDataSourceUri

import support

DATABASES = ('toolbox_test_db_a', 'toolbox_test_db_b')
EXTENSION = 'pg_trgm'
ROLES = ('toolbox_test_role', 'toolbox_test_role_b', 'toolbox_test_group')
ACCEPTED = QDialog.DialogCode.Accepted
REJECTED = QDialog.DialogCode.Rejected


def drop_roles(connection) -> None:
    for name in ROLES:
        if connection.executeSql(
                f"SELECT 1 FROM pg_roles WHERE rolname = '{name}'"):
            connection.executeSql(f'DROP OWNED BY "{name}"')
            connection.executeSql(f'DROP ROLE "{name}"')


class DBManagerSqlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_utils = support.plugin_module('DBManager.db_utils.db_utils')
        cls.role_utils = support.plugin_module(
            'DBManager.db_utils.role_utils')
        cls.chart = support.plugin_module('DBManager.UI.activity_chart')
        cls.stats_utils = support.plugin_module(
            'DBManager.db_utils.stats_utils')

    def test_statement_queries(self):
        stats = self.stats_utils
        old = stats.statements_query(
            stats.StatementsState('my schema', True, 120000), False)
        self.assertIn('"my schema".pg_stat_statements', old)
        self.assertIn('s.total_time', old)
        self.assertNotIn('exec_time', old)
        self.assertNotIn('WHERE', old)
        new = stats.statements_query(
            stats.StatementsState('public', True, 130000), True)
        self.assertIn('s.total_exec_time', new)
        self.assertIn('s.mean_exec_time', new)
        self.assertIn('WHERE d.datname = current_database()', new)
        self.assertIn(f'LIMIT {stats.STATEMENTS_LIMIT}', new)
        states = {
            (None, False): (False, False), (None, True): (False, False),
            ('public', False): (True, False), ('public', True): (True, True)}
        for (schema, loaded), expected in states.items():
            state = stats.StatementsState(schema, loaded, 180000)
            with self.subTest(schema=schema, loaded=loaded):
                self.assertEqual(
                    (state.installed(), state.ready()), expected)

    def test_statistics_results(self):
        stats = self.stats_utils
        state = stats.StatementsState('public', True, 180000)
        with mock.patch.object(stats, 'make_query') as query:
            query.return_value = None
            self.assertIsNone(stats.load_settings(None))
            self.assertIsNone(stats.statements_state(None))
            self.assertIsNone(stats.load_statements(None, state, True))
            self.assertFalse(stats.reset_statements(None, state))
            query.return_value = []
            self.assertIsNone(stats.statements_state(None))
            self.assertEqual(stats.load_statements(None, state, True), [])
            self.assertTrue(stats.reset_statements(None, state))
            self.assertEqual(
                query.call_args.args[1],
                'SELECT "public".pg_stat_statements_reset();')
            query.return_value = [['public', 1, '180001']]
            found = stats.statements_state(None)
            self.assertEqual(
                (found.schema, found.loaded, found.version),
                ('public', True, 180001))
            query.return_value = [
                ['SELECT 1', 3, 1.5, 0.5, 1, 3, None, 0, 'data', 'anna'],
                [None, 1, 2, 2, 2, 0, 50, 4, '', '']]
            first, second = stats.load_statements(None, state, False)
            self.assertEqual(
                (first.query, first.calls, first.total_time, first.mean_time,
                 first.max_time, first.rows, first.hit_percent,
                 first.temp_blocks, first.database, first.user),
                ('SELECT 1', 3, 1.5, 0.5, 1.0, 3, None, 0, 'data', 'anna'))
            self.assertEqual(
                (second.query, second.hit_percent, second.temp_blocks),
                ('', 50.0, 4))
            query.return_value = [
                ['work_mem', '4MB', '4096 kB', 'default', 'Memory', 'Sort',
                 False, False],
                ['port', '5433', '5432', 'configuration file', 'Connections',
                 'Port', True, True]]
            first, second = stats.load_settings(None)
            self.assertEqual(
                (first.name, first.value, first.default, first.source,
                 first.category, first.description, first.pending_restart,
                 first.changed),
                ('work_mem', '4MB', '4096 kB', 'default', 'Memory', 'Sort',
                 False, False))
            self.assertEqual(
                (second.pending_restart, second.changed), (True, True))

    def test_role_statements(self):
        roles = self.role_utils
        plain = roles.Role('reader')
        self.assertEqual(
            roles.create_role_statements(plain, ''),
            ['CREATE ROLE "reader";'])
        user = roles.Role(
            'new "user"', True, True, True, True, 5, '2030-01-02 03:04:05',
            ['editors', 'readers'], "it's")
        self.assertEqual(roles.create_role_statements(user, "p'w"), [
            'CREATE ROLE "new ""user""" WITH LOGIN SUPERUSER CREATEDB '
            'CREATEROLE CONNECTION LIMIT 5 '
            "VALID UNTIL '2030-01-02 03:04:05' PASSWORD 'p''w';",
            'GRANT "editors" TO "new ""user""";',
            'GRANT "readers" TO "new ""user""";',
            'COMMENT ON ROLE "new ""user""" IS \'it\'\'s\';'])
        self.assertEqual(roles.alter_role_statements(user, user, ''), [])
        changed = roles.Role(
            'renamed', False, False, True, True, -1, '',
            ['readers', 'writers'], '')
        self.assertEqual(roles.alter_role_statements(user, changed, ''), [
            'ALTER ROLE "new ""user""" RENAME TO "renamed";',
            'ALTER ROLE "renamed" WITH NOLOGIN NOSUPERUSER '
            "CONNECTION LIMIT -1 VALID UNTIL 'infinity';",
            'GRANT "writers" TO "renamed";',
            'REVOKE "editors" FROM "renamed";',
            'COMMENT ON ROLE "renamed" IS NULL;'])
        self.assertEqual(
            roles.alter_role_statements(plain, plain, 'new'),
            ['ALTER ROLE "reader" WITH PASSWORD \'new\';'])
        self.assertEqual(roles.release_role_statements('old', 'new owner'), [
            'REASSIGN OWNED BY "old" TO "new owner";',
            'DROP OWNED BY "old";'])
        self.assertIn(
            "rolname = 'o''k'", roles.role_dependencies_query("o'k"))

    def test_scram_verifier(self):
        roles = self.role_utils
        salt = 'W22ZaJ0SNY7soEsUEjb6gQ=='
        verifier = roles.scram_verifier('pencil', b64decode(salt))
        self.assertTrue(verifier.startswith(f'SCRAM-SHA-256$4096:{salt}$'))
        server_key = b64decode(verifier.split('$')[2].split(':')[1])
        nonce = 'rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0'
        message = (f'n=user,r=rOprNGfwEbeRWgbNEkqO,r={nonce},s={salt},i=4096,'
                   f'c=biws,r={nonce}')
        signature = hmac.new(
            server_key, message.encode('ascii'), hashlib.sha256).digest()
        self.assertEqual(
            b64encode(signature).decode('ascii'),
            '6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4=')
        first, second = roles.scram_verifier('x'), roles.scram_verifier('x')
        self.assertNotEqual(first, second)
        self.assertRegex(
            first, r'^SCRAM-SHA-256\$4096:[^$:]{24}\$[^$:]{44}:[^$:]{44}$')
        self.assertEqual(
            roles.scram_verifier('\u00aa', b'salt'),
            roles.scram_verifier('a', b'salt'))

    def test_saslprep(self):
        cases = {
            'plain': 'plain', 'I\u00adX': 'IX', '\u00aa': 'a',
            '\u2168': 'IX', 'a\u00a0b': 'a b', 'bad\u0007': 'bad\u0007',
            '\u00ad': '\u00ad', '\u06271': '\u06271',
            '\u0627\u0628': '\u0627\u0628', 'a\u0627': 'a\u0627',
            'za\u017c\u00f3\u0142\u0107': 'za\u017c\u00f3\u0142\u0107'}
        for password, expected in cases.items():
            with self.subTest(password=ascii(password)):
                self.assertEqual(self.role_utils.saslprep(password), expected)

    def test_encoded_password(self):
        roles = self.role_utils
        with mock.patch.object(roles, 'make_query') as query:
            self.assertEqual(roles.encoded_password(None, ''), '')
            query.assert_not_called()
            for answer, hashed in (([['180001']], True), ([[90600]], False),
                                   (None, False), ([], False)):
                query.return_value = answer
                with self.subTest(answer=answer):
                    encoded = roles.encoded_password(None, 'secret')
                    self.assertEqual(
                        encoded.startswith('SCRAM-SHA-256$'), hashed)
                    self.assertEqual(encoded == 'secret', not hashed)

    def test_role_privilege_statements(self):
        roles = self.role_utils
        direct = roles.role_privileges_query("o'k", False)
        self.assertIn("r.rolname = 'o''k'", direct)
        self.assertNotIn('pg_auth_members', direct)
        self.assertIn(
            'pg_auth_members', roles.role_privileges_query('role', True))
        cases = (
            (('database', '', 'my db'), 'REVOKE ALL ON DATABASE "my db" '),
            (('schema', '', 'data'), 'REVOKE ALL ON SCHEMA "data" '),
            (('table', 'data', 'roads'),
             'REVOKE ALL ON TABLE "data"."roads" '),
            (('view', 'data', 'v'), 'REVOKE ALL ON TABLE "data"."v" '),
            (('sequence', 'data', 'seq'),
             'REVOKE ALL ON SEQUENCE "data"."seq" '))
        for (kind, schema, name), expected in cases:
            with self.subTest(kind=kind):
                self.assertEqual(
                    roles.revoke_statement(roles.RolePrivilege(
                        kind, schema, name, 'the role', False, 'SELECT')),
                    expected + 'FROM "the role";')
        self.assertEqual(
            roles.revoke_statement(roles.RolePrivilege(
                'default', 'data', 'TABLES', 'reader', False, 'SELECT',
                'the owner')),
            'ALTER DEFAULT PRIVILEGES FOR ROLE "the owner" IN SCHEMA "data" '
            'REVOKE ALL ON TABLES FROM "reader";')
        self.assertEqual(
            roles.revoke_statement(roles.RolePrivilege(
                'default', '', 'SEQUENCES', 'reader', False, 'USAGE',
                'owner')),
            'ALTER DEFAULT PRIVILEGES FOR ROLE "owner" '
            'REVOKE ALL ON SEQUENCES FROM "reader";')
        with mock.patch.object(
                roles, 'make_query', return_value=None) as query:
            self.assertIsNone(roles.role_privileges(None, 'role', True))
            self.assertEqual(query.call_count, 1)
            self.assertTrue(roles.revoke_privileges(None, []))
            self.assertEqual(query.call_count, 1)

    def test_role_queries_that_fail(self):
        roles = self.role_utils
        role = roles.Role('role')
        with mock.patch.object(
                roles, 'make_query', return_value=None) as query:
            self.assertIsNone(roles.load_roles(None))
            self.assertIsNone(roles.role_dependencies(None, 'role'))
            self.assertFalse(roles.create_role(None, role, ''))
            self.assertFalse(roles.drop_role(None, 'role'))
            self.assertFalse(roles.release_role(None, 'role', 'owner'))
            self.assertEqual(query.call_count, 5)
            self.assertTrue(
                roles.alter_role(None, role, roles.Role('role'), ''))
            self.assertEqual(query.call_count, 5)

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
        cls.role_utils = support.plugin_module(
            'DBManager.db_utils.role_utils')
        cls.stats_utils = support.plugin_module(
            'DBManager.db_utils.stats_utils')
        cls.database = cls.utils.database_name(cls.connection)

    def can_log_in(self, user: str, password: str) -> bool:
        uri = QgsDataSourceUri(self.connection.uri())
        psycopg2 = self.utils.psycopg2
        try:
            psycopg2.connect(
                host=uri.host(), port=uri.port(), dbname=uri.database(),
                user=user, password=password, connect_timeout=5).close()
        except (psycopg2.OperationalError, UnicodeDecodeError):
            return False
        return True

    def role(self, name: str):
        return next(
            (role for role in self.role_utils.load_roles(self.connection)
             if role.name == name), None)

    def test_roles(self):
        roles = self.role_utils
        user, renamed, group = ROLES
        drop_roles(self.connection)
        self.addCleanup(drop_roles, self.connection)
        listed = roles.load_roles(self.connection)
        current = [role.name for role in listed if role.current]
        self.assertEqual(len(current), 1)
        self.assertFalse(
            [role.name for role in listed if role.name.startswith('pg_')])
        password = 'pass\u00aaword \u017c\u00f3\u0142w'
        self.utils.clear_sql_log()
        self.assertTrue(
            roles.create_role(self.connection, roles.Role(group), ''))
        self.assertTrue(roles.create_role(self.connection, roles.Role(
            user, True, False, True, False, 3, '2035-01-02 03:04:05',
            [group], 'test user'), password))
        self.assertFalse(
            roles.create_role(self.connection, roles.Role(user), ''))
        logged = '\n'.join(
            entry['sql'] + entry['error'] for entry in self.utils.sql_log)
        self.assertNotIn(password, logged)
        self.assertNotIn('SCRAM-SHA-256', logged)
        self.assertIn("PASSWORD '***'", logged)
        self.assertTrue(self.connection.executeSql(
            "SELECT rolpassword LIKE 'SCRAM-SHA-256$4096:%' FROM pg_authid "
            f"WHERE rolname = '{user}'")[0][0])
        if self.utils.psycopg2 is not None:
            self.assertTrue(self.can_log_in(user, password))
            if not self.can_log_in(user, 'wrong'):
                self.assertTrue(self.can_log_in(
                    user, password.replace('\u00aa', 'a')))
        created = self.role(user)
        self.assertEqual(
            (created.login, created.superuser, created.create_db,
             created.create_role, created.connection_limit,
             created.valid_until, created.member_of, created.comment,
             created.current),
            (True, False, True, False, 3, '2035-01-02 03:04:05', [group],
             'test user', False))
        self.assertEqual(
            (self.role(group).login, self.role(group).member_of),
            (False, []))
        changed = roles.Role(renamed, False, False, False, True, -1, '', [])
        self.assertTrue(
            roles.alter_role(self.connection, created, changed, 'other'))
        self.assertIsNone(self.role(user))
        altered = self.role(renamed)
        self.assertEqual(
            (altered.login, altered.create_db, altered.create_role,
             altered.connection_limit, altered.valid_until,
             altered.member_of, altered.comment),
            (False, False, True, -1, '', [], ''))
        self.assertFalse(roles.alter_role(
            self.connection, altered,
            roles.Role(renamed, member_of=['toolbox_missing_group']), ''))
        self.assertEqual(
            roles.role_dependencies(self.connection, renamed), [])
        table = self.utils.qualified_name(self.SCHEMA, 'role_owned')
        points = self.utils.qualified_name(self.SCHEMA, 'points')
        self.connection.executeSql(f'CREATE TABLE {table} (id integer)')
        self.connection.executeSql(
            f'ALTER TABLE {table} OWNER TO "{renamed}"')
        self.connection.executeSql(
            f'GRANT SELECT ON {points} TO "{renamed}"')
        dependencies = dict(
            roles.role_dependencies(self.connection, renamed))
        self.assertEqual(list(dependencies), [self.database])
        self.assertGreaterEqual(dependencies[self.database], 2)
        self.assertFalse(roles.drop_role(self.connection, renamed))
        self.assertTrue(
            roles.release_role(self.connection, renamed, current[0]))
        self.assertEqual(
            roles.role_dependencies(self.connection, renamed), [])
        self.assertEqual(self.connection.executeSql(
            'SELECT tableowner FROM pg_tables '
            f"WHERE schemaname = '{self.SCHEMA}' "
            "AND tablename = 'role_owned'")[0][0], current[0])
        self.assertTrue(roles.drop_role(self.connection, renamed))
        self.assertIsNone(self.role(renamed))
        self.assertFalse(roles.drop_role(self.connection, renamed))

    def test_server_settings(self):
        settings = {
            setting.name: setting
            for setting in self.stats_utils.load_settings(self.connection)}
        self.assertGreater(len(settings), 200)
        memory = settings['shared_buffers']
        self.assertRegex(memory.value, r'^\d+[kMG]B$')
        self.assertRegex(memory.default, r'^\d+ 8kB$')
        self.assertTrue(memory.category and memory.description)
        self.assertFalse(settings['server_version'].changed)
        self.assertTrue(
            [setting for setting in settings.values() if setting.changed])
        for setting in settings.values():
            self.assertIsInstance(setting.value, str)
            self.assertIsInstance(setting.default, str)
            self.assertIsInstance(setting.pending_restart, bool)

    def test_query_statistics(self):
        stats = self.stats_utils
        extension = stats.STATEMENTS_EXTENSION
        if not self.connection.executeSql(
                'SELECT 1 FROM pg_available_extensions '
                f"WHERE name = '{extension}'"):
            self.skipTest(f'{extension} is not available on the server')
        state = stats.statements_state(self.connection)
        self.assertGreaterEqual(state.version, 100000)
        if not state.installed():
            self.assertEqual((state.schema, state.ready()), (None, False))
            self.connection.executeSql(f'CREATE EXTENSION {extension}')
            self.addCleanup(
                self.connection.executeSql, f'DROP EXTENSION {extension}')
            state = stats.statements_state(self.connection)
        self.assertTrue(state.installed())
        self.assertEqual(state.ready(), state.loaded)
        for database_only in (True, False):
            self.assertTrue(self.connection.executeSql(
                'EXPLAIN ' + stats.statements_query(state, database_only)))
        statements = stats.load_statements(self.connection, state, True)
        if state.loaded:
            self.assertTrue(statements)
            self.assertTrue(
                all(item.database == self.database for item in statements))
            self.assertTrue(stats.reset_statements(self.connection, state))
        else:
            self.assertIsNone(statements)
            self.assertFalse(stats.reset_statements(self.connection, state))

    def privileges(self, role: str, with_groups: bool) -> list:
        return sorted(
            (item.kind, item.schema, item.name, item.grantee, item.owner,
             item.privileges, item.creator)
            for item in self.role_utils.role_privileges(
                self.connection, role, with_groups))

    def test_role_privileges(self):
        roles = self.role_utils
        user, _, group = ROLES
        drop_roles(self.connection)
        self.addCleanup(drop_roles, self.connection)
        current = self.connection.executeSql('SELECT current_user')[0][0]
        schema = self.utils.quote_identifier(self.SCHEMA)
        database = self.utils.quote_identifier(self.database)
        points = self.utils.qualified_name(self.SCHEMA, 'points')
        owned = self.utils.qualified_name(self.SCHEMA, 'privileges_owned')
        sequence = self.utils.qualified_name(self.SCHEMA, 'privileges_seq')
        for statement in (
                f'CREATE ROLE "{group}"',
                f'CREATE ROLE "{user}" IN ROLE "{group}"',
                f'GRANT CONNECT ON DATABASE {database} TO "{user}"',
                f'GRANT USAGE ON SCHEMA {schema} TO "{group}"',
                f'GRANT SELECT, UPDATE ON {points} TO "{user}"',
                f'GRANT SELECT ON {points} TO "{group}"',
                f'CREATE SEQUENCE {sequence}',
                f'GRANT USAGE ON SEQUENCE {sequence} TO "{user}"',
                f'CREATE TABLE {owned} (id integer)',
                f'ALTER TABLE {owned} OWNER TO "{user}"',
                f'ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} '
                f'GRANT SELECT ON TABLES TO "{user}"',
                'ALTER DEFAULT PRIVILEGES '
                f'GRANT USAGE ON SEQUENCES TO "{user}"'):
            self.connection.executeSql(statement)
        owner_row = (
            'table', self.SCHEMA, 'privileges_owned', user, True, '', '')
        direct = sorted([
            ('database', '', self.database, user, False, 'CONNECT', ''),
            ('table', self.SCHEMA, 'points', user, False, 'SELECT, UPDATE',
             ''),
            ('sequence', self.SCHEMA, 'privileges_seq', user, False, 'USAGE',
             ''),
            owner_row,
            ('default', self.SCHEMA, 'TABLES', user, False, 'SELECT',
             current),
            ('default', '', 'SEQUENCES', user, False, 'USAGE', current)])
        through_group = [
            ('schema', '', self.SCHEMA, group, False, 'USAGE', ''),
            ('table', self.SCHEMA, 'points', group, False, 'SELECT', '')]
        self.assertEqual(self.privileges(user, False), direct)
        self.assertEqual(
            self.privileges(user, True), sorted(direct + through_group))
        self.assertEqual(self.privileges(group, True), through_group)
        self.assertEqual(self.privileges('toolbox_missing_role', True), [])
        revoked = [
            item for item in roles.role_privileges(
                self.connection, user, True) if not item.owner]
        self.assertEqual(len(revoked), 7)
        self.assertTrue(roles.revoke_privileges(self.connection, revoked))
        self.assertEqual(self.privileges(user, True), [owner_row])
        self.assertFalse(roles.revoke_privileges(self.connection, [
            roles.RolePrivilege(
                'table', self.SCHEMA, 'missing_table', user, False,
                'SELECT')]))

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

    def test_roles_need_a_connection(self):
        support.plugin.db = None
        with support.Messages() as messages, mock.patch.object(
                self.module.RolesDialog, 'exec') as shown:
            self.manager.show_roles()
        self.assertEqual(len(messages.errors()), 1)
        shown.assert_not_called()

    def test_roles_window(self):
        roles = self.module.role_utils
        user, renamed, group = ROLES
        drop_roles(self.connection)
        self.addCleanup(drop_roles, self.connection)
        current = self.connection.executeSql('SELECT current_user')[0][0]
        table = self.utils.qualified_name(self.SCHEMA, 'role_owned_window')
        seen = []

        def names() -> list:
            return sorted(
                role.name for role in roles.load_roles(self.connection))

        def new_group(form) -> int:
            self.assertTrue(form.login_chkbox.isChecked())
            form.name_lineedit.setText(group)
            form.login_chkbox.setChecked(False)
            return ACCEPTED

        def new_user(form) -> int:
            self.assertEqual(sorted(form.existing_names), names())
            form.name_lineedit.setText(user)
            form.password_lineedit.setText('secret')
            item = form.groups_list.findItems(
                group, Qt.MatchFlag.MatchExactly)[0]
            item.setCheckState(Qt.CheckState.Checked)
            return ACCEPTED

        def rename(form) -> int:
            self.assertEqual(form.name_lineedit.text(), user)
            self.assertEqual(form.checked_groups(), [group])
            self.assertNotIn(user, form.existing_names)
            form.name_lineedit.setText(renamed)
            form.comment_lineedit.setText('renamed')
            return ACCEPTED

        forms = [new_group, new_user, lambda form: REJECTED,
                 lambda form: REJECTED, rename]

        def run(dialog) -> int:
            seen.append(dialog.server_name_label.text())
            self.assertEqual(dialog.current_role, current)
            dialog.add_requested.emit()
            dialog.add_requested.emit()
            dialog.add_requested.emit()
            self.assertEqual(self.role_names(dialog), names())
            dialog.edit_requested.emit('toolbox_missing_role')
            dialog.edit_requested.emit(user)
            dialog.edit_requested.emit(user)
            self.assertIn(renamed, self.role_names(dialog))
            self.assertNotIn(user, self.role_names(dialog))
            dialog.remove_requested.emit('')
            dialog.remove_requested.emit(group)
            self.connection.executeSql(f'CREATE TABLE {table} (id integer)')
            self.connection.executeSql(
                f'ALTER TABLE {table} OWNER TO "{renamed}"')
            dialog.remove_requested.emit(renamed)
            seen.append(self.role_names(dialog))
            return 0

        self.assertIn(self.utils.tr('Roles...'), [
            action.text()
            for action in self.manager.dlg.tools_btn.menu().actions()])
        with mock.patch.object(
                self.module.RolesDialog, 'exec', run), mock.patch.object(
                self.module.RoleDialog, 'exec',
                lambda form: forms.pop(0)(form)), mock.patch.object(
                self.module.QInputDialog, 'getItem',
                return_value=(current, True)) as asked, \
                support.Messages() as messages:
            self.manager.show_roles()
        self.assertEqual(forms, [])
        self.assertEqual(seen[0], support.CONNECTION_NAME)
        self.assertEqual(seen[1], names())
        for name in ROLES:
            self.assertNotIn(name, names())
        self.assertEqual(messages.errors(), [])
        self.assertEqual(len(messages.questions()), 2)
        owners, index = asked.call_args.args[3:5]
        self.assertNotIn(renamed, owners)
        self.assertEqual(owners[index], current)
        self.assertIn(self.database, asked.call_args.args[2])
        self.assertEqual(self.connection.executeSql(
            'SELECT tableowner FROM pg_tables '
            f"WHERE schemaname = '{self.SCHEMA}' "
            "AND tablename = 'role_owned_window'")[0][0], current)

    def role_names(self, dialog) -> list:
        table = dialog.roles_table
        return sorted(
            table.item(row, 0).text() for row in range(table.rowCount()))

    def test_role_failures(self):
        roles = self.module.role_utils
        dialogs = support.plugin_module('DBManager.UI.roles_dialog')
        dialog = dialogs.RolesDialog('server', self.manager.dlg)
        own = roles.Role('me', True, current=True)
        other = roles.Role('other')
        manager = self.manager
        with mock.patch.object(
                roles, 'load_roles',
                return_value=None), support.Messages() as messages:
            self.assertEqual(manager.load_roles(dialog, self.connection), [])
        self.assertEqual(len(messages.errors()), 1)

        def set_password(form) -> int:
            form.password_lineedit.setText('new')
            return ACCEPTED

        with mock.patch.object(
                roles, 'load_roles',
                return_value=[own, other]), mock.patch.object(
                self.module.RoleDialog, 'exec', set_password):
            with mock.patch.object(
                    roles, 'create_role',
                    return_value=False), mock.patch.object(
                    roles, 'alter_role',
                    return_value=False), support.Messages() as messages:
                manager.add_role(dialog, self.connection)
                manager.edit_role(dialog, self.connection, 'me')
            self.assertEqual(len(messages.shown), 2)
            self.assertEqual(len(messages.errors()), 2)
            with mock.patch.object(
                    roles, 'alter_role',
                    return_value=True) as altered, \
                    support.Messages() as messages:
                manager.edit_role(dialog, self.connection, 'me')
                manager.edit_role(dialog, self.connection, 'other')
            self.assertEqual(
                [call.args[3] for call in altered.call_args_list],
                ['new', 'new'])
            self.assertEqual(
                len(messages.texts(QMessageBox.Icon.Information)), 1)
            self.assertEqual(len(messages.shown), 1)

    def test_role_removal_failures(self):
        roles = self.module.role_utils
        dialogs = support.plugin_module('DBManager.UI.roles_dialog')
        dialog = dialogs.RolesDialog('server', self.manager.dlg)
        own = roles.Role('me', True, current=True)
        other = roles.Role('other')
        third = roles.Role('third')
        target = object()
        manager = self.manager

        def remove(dependencies, answer=True, owner=('me', True),
                   released=True, dropped=True, listed=(own, other)):
            with mock.patch.object(
                    roles, 'load_roles',
                    return_value=list(listed)), mock.patch.object(
                    roles, 'role_dependencies',
                    return_value=dependencies), mock.patch.object(
                    roles, 'release_role',
                    return_value=released) as release, mock.patch.object(
                    roles, 'drop_role',
                    return_value=dropped) as drop, mock.patch.object(
                    self.module.QInputDialog, 'getItem',
                    return_value=owner) as asked, mock.patch.object(
                    self.module, 'connection_for_database',
                    return_value=target) as connect, \
                    support.Messages(answer) as messages:
                manager.remove_role(dialog, self.connection, 'other')
            return messages, release, drop, asked, connect

        messages, release, drop, asked, _ = remove(None)
        self.assertEqual(len(messages.errors()), 1)
        drop.assert_not_called()
        messages, release, drop, asked, _ = remove([], answer=False)
        self.assertEqual(len(messages.questions()), 1)
        drop.assert_not_called()
        messages, release, drop, asked, _ = remove([], dropped=False)
        self.assertEqual(len(messages.errors()), 1)
        drop.assert_called_once_with(self.connection, 'other')
        asked.assert_not_called()
        release.assert_not_called()
        shared = [('', 1)]
        several = [('', 1), ('data', 2), ('other_data', 3)]
        messages, release, drop, asked, _ = remove(shared, owner=('', False))
        self.assertEqual(messages.shown, [])
        self.assertIn(self.utils.tr('shared objects'), asked.call_args.args[2])
        self.assertEqual(asked.call_args.args[3:5], (['me'], 0))
        drop.assert_not_called()
        messages, release, drop, asked, _ = remove(shared, answer=False)
        self.assertEqual(len(messages.questions()), 1)
        release.assert_not_called()
        drop.assert_not_called()
        messages, release, drop, asked, connect = remove(
            several, released=False)
        self.assertIn('data, other_data', messages.errors()[0])
        self.assertEqual(
            [call.args for call in connect.call_args_list],
            [(self.connection, 'data'), (self.connection, 'other_data')])
        release.assert_called_with(target, 'other', 'me')
        drop.assert_not_called()
        messages, release, drop, asked, connect = remove(
            shared, owner=('third', True), listed=(other, third))
        self.assertEqual(asked.call_args.args[3:5], (['third'], 0))
        connect.assert_called_once_with(self.connection, self.database)
        release.assert_called_once_with(target, 'other', 'third')
        drop.assert_called_once_with(self.connection, 'other')
        self.assertEqual(messages.errors(), [])

    def test_statements_tab(self):
        stats = self.module.stats_utils
        ready = stats.StatementsState('public', True, 180000)
        statement = stats.Statement(
            'SELECT 1', 3, 1.5, 0.5, 1.0, 3, 99.0, 0, self.database, 'anna')
        self.manager.show_sessions()
        dialog = self.manager.sessions_dialog
        hint = dialog.statements_hint_label
        table = dialog.statements_table
        hints = []
        for state in (None, stats.StatementsState(None, False, 180000),
                      stats.StatementsState('public', False, 180000),
                      stats.StatementsState(None, True, 180000)):
            with self.subTest(state=state), mock.patch.object(
                    stats, 'statements_state',
                    return_value=state), support.Messages() as messages:
                self.manager.refresh_statements()
                self.assertFalse(hint.isHidden())
                self.assertEqual(messages.shown, [])
                hints.append(hint.text())
        self.assertEqual(len(set(hints)), 3)
        self.assertEqual(hints[1], hints[2])
        self.assertIn(self.database, hints[3])
        with mock.patch.object(
                stats, 'statements_state',
                return_value=ready), mock.patch.object(
                stats, 'load_statements',
                side_effect=[[statement], [statement], None]) as load, \
                mock.patch.object(
                    stats, 'reset_statements',
                    return_value=False) as reset, \
                support.Messages([False, True]) as messages:
            dialog.tabs.setCurrentWidget(dialog.statements_tab)
            self.assertTrue(hint.isHidden())
            self.assertEqual(table.rowCount(), 1)
            self.assertIn(
                self.database, dialog.statements_summary_label.text())
            dialog.statements_reset_btn.click()
            reset.assert_not_called()
            dialog.statements_reset_btn.click()
            self.assertTrue(hint.isHidden())
            self.assertEqual(table.rowCount(), 1)
            dialog.refresh_btn.click()
            self.assertFalse(hint.isHidden())
            self.assertEqual(table.rowCount(), 0)
            self.assertFalse(dialog.statements_reset_btn.isEnabled())
        self.assertEqual(
            [call.args[1:] for call in load.call_args_list],
            [(ready, True)] * 3)
        reset.assert_called_once()
        self.assertIs(reset.call_args.args[1], ready)
        self.assertEqual(len(messages.questions()), 2)
        self.assertEqual(len(messages.errors()), 1)
        window = self.manager.dlg
        self.manager.dlg = None
        with mock.patch.object(
                stats, 'statements_state', return_value=ready), \
                mock.patch.object(
                    stats, 'load_statements',
                    return_value=[statement, statement]):
            self.assertEqual(self.manager.selected_tree_path(), [])
            self.manager.refresh_statements()
        self.assertEqual(table.rowCount(), 2)
        self.manager.dlg = window
        support.plugin.db = None
        with support.Messages() as messages:
            self.manager.refresh_statements()
            self.manager.reset_statements()
        self.assertEqual(messages.shown, [])
        self.assertFalse(hint.isHidden())
        self.assertNotIn(hint.text(), hints)

    def test_extension_settings(self):
        tr = self.utils.tr
        actions = [
            action.text()
            for action in self.manager.dlg.tools_btn.menu().actions()]
        self.assertEqual(len(actions), 4)
        self.assertIn(tr('Sessions and statistics...'), actions)
        self.assertIn(tr('Extensions and settings...'), actions)
        seen = []

        def run(dialog) -> int:
            seen.append(dialog.settings_table.rowCount())
            return 0

        with mock.patch.object(self.module.ExtensionsDialog, 'exec', run):
            with support.Messages() as messages:
                self.manager.show_extensions()
            self.assertEqual(messages.shown, [])
            with mock.patch.object(
                    self.module.stats_utils, 'load_settings',
                    return_value=None), support.Messages() as messages:
                self.manager.show_extensions()
            self.assertEqual(len(messages.errors()), 1)
        self.assertGreater(seen[0], 200)
        self.assertEqual(seen[1], 0)

    def grantees(self, dialog) -> list:
        table = dialog.privileges_table
        return sorted(
            table.item(row, 3).text() for row in range(table.rowCount()))

    def test_role_privileges_window(self):
        dialogs = support.plugin_module('DBManager.UI.roles_dialog')
        user, _, group = ROLES
        drop_roles(self.connection)
        self.addCleanup(drop_roles, self.connection)
        points = self.utils.qualified_name(self.SCHEMA, 'points')
        for statement in (
                f'CREATE ROLE "{group}"',
                f'CREATE ROLE "{user}" IN ROLE "{group}"',
                f'GRANT SELECT ON {points} TO "{user}"',
                f'GRANT UPDATE ON {points} TO "{group}"'):
            self.connection.executeSql(statement)
        parent = dialogs.RolesDialog('server', self.manager.dlg)
        seen = []

        def run(dialog) -> int:
            seen.append((dialog.role, dialog.database()))
            self.assertIn(self.database, [
                dialog.database_cbbx.itemText(index)
                for index in range(dialog.database_cbbx.count())])
            seen.append(self.grantees(dialog))
            dialog.groups_chkbox.setChecked(True)
            seen.append(self.grantees(dialog))
            dialog.privileges_table.selectAll()
            dialog.revoke_btn.click()
            seen.append(self.grantees(dialog))
            dialog.privileges_table.selectAll()
            dialog.revoke_btn.click()
            seen.append(self.grantees(dialog))
            return 0

        with mock.patch.object(
                self.module.RolePrivilegesDialog, 'exec', run), \
                support.Messages([False, True]) as messages:
            self.manager.show_role_privileges(parent, self.connection, '')
            self.manager.show_role_privileges(parent, self.connection, user)
        self.assertEqual(seen, [
            (user, self.database), [user], [group, user], [group, user], []])
        self.assertEqual(len(messages.questions()), 2)
        self.assertEqual(messages.errors(), [])

    def test_role_privilege_failures(self):
        roles = self.module.role_utils
        dialogs = support.plugin_module('DBManager.UI.role_privileges_dialog')
        parent = support.plugin_module(
            'DBManager.UI.roles_dialog').RolesDialog(
            'server', self.manager.dlg)
        manager = self.manager
        with mock.patch.object(
                self.module, 'make_query',
                return_value=None), mock.patch.object(
                self.module.RolePrivilegesDialog, 'exec') as shown, \
                support.Messages() as messages:
            manager.show_role_privileges(parent, self.connection, 'role')
        self.assertEqual(len(messages.errors()), 1)
        shown.assert_not_called()
        dialog = dialogs.RolePrivilegesDialog(
            'role', [self.database], self.database, self.manager.dlg)
        privilege = roles.RolePrivilege(
            'table', 'data', 'roads', 'role', False, 'SELECT')
        with mock.patch.object(
                roles, 'role_privileges',
                return_value=None), support.Messages() as messages:
            manager.load_role_privileges(dialog, self.connection)
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(dialog.privileges_table.rowCount(), 0)
        with mock.patch.object(
                roles, 'role_privileges',
                return_value=[privilege]), mock.patch.object(
                roles, 'revoke_privileges',
                return_value=False) as revoke, \
                support.Messages([False, True]) as messages:
            manager.revoke_role_privileges(dialog, self.connection, [])
            manager.revoke_role_privileges(
                dialog, self.connection, [privilege])
            revoke.assert_not_called()
            manager.revoke_role_privileges(
                dialog, self.connection, [privilege])
        revoke.assert_called_once()
        self.assertEqual(revoke.call_args.args[1], [privilege])
        self.assertEqual(len(messages.questions()), 2)
        self.assertEqual(len(messages.errors()), 1)
        self.assertEqual(dialog.privileges_table.rowCount(), 1)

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
