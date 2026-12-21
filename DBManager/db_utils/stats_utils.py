# -*- coding: utf-8 -*-
from typing import List, Optional

from qgis.core import QgsAbstractDatabaseProviderConnection

from ...utils import make_query, quote_identifier

STATEMENTS_EXTENSION = 'pg_stat_statements'
STATEMENTS_LIMIT = 200
EXEC_TIME_VERSION = 130000

settings_query = '''
    SELECT name, coalesce(current_setting(name, true), ''),
           coalesce(boot_val || coalesce(' ' || unit, ''), ''),
           source, category, coalesce(short_desc, ''), pending_restart,
           source NOT IN ('default', 'override')
    FROM pg_settings
    ORDER BY name;
'''

statements_state_query = f'''
    SELECT (SELECT n.nspname
            FROM pg_extension AS e
            JOIN pg_namespace AS n ON n.oid = e.extnamespace
            WHERE e.extname = '{STATEMENTS_EXTENSION}'),
           current_setting('shared_preload_libraries')
               ~ '{STATEMENTS_EXTENSION}',
           current_setting('server_version_num')::integer;
'''

reset_statements_query = 'SELECT {0}.pg_stat_statements_reset();'


class Setting:
    def __init__(self, name: str, value: str, default: str, source: str,
                 category: str, description: str, pending_restart: bool,
                 changed: bool) -> None:
        self.name = name
        self.value = value
        self.default = default
        self.source = source
        self.category = category
        self.description = description
        self.pending_restart = pending_restart
        self.changed = changed


class Statement:
    def __init__(self, query: str, calls: int, total_time: float,
                 mean_time: float, max_time: float, rows: int,
                 hit_percent: Optional[float], temp_blocks: int,
                 database: str, user: str) -> None:
        self.query = query
        self.calls = calls
        self.total_time = total_time
        self.mean_time = mean_time
        self.max_time = max_time
        self.rows = rows
        self.hit_percent = hit_percent
        self.temp_blocks = temp_blocks
        self.database = database
        self.user = user


class StatementsState:
    def __init__(self, schema: Optional[str], loaded: bool,
                 version: int) -> None:
        self.schema = schema
        self.loaded = loaded
        self.version = version

    def installed(self) -> bool:
        return bool(self.schema)

    def ready(self) -> bool:
        return self.installed() and self.loaded


def load_settings(
        connection: QgsAbstractDatabaseProviderConnection
) -> Optional[List[Setting]]:
    rows = make_query(connection, settings_query)
    if rows is None:
        return None
    return [Setting(row[0], row[1], row[2], row[3], row[4], row[5],
                    bool(row[6]), bool(row[7])) for row in rows]


def statements_state(
        connection: QgsAbstractDatabaseProviderConnection
) -> Optional[StatementsState]:
    rows = make_query(connection, statements_state_query)
    if not rows:
        return None
    return StatementsState(rows[0][0], bool(rows[0][1]), int(rows[0][2]))


def statements_query(state: StatementsState, database_only: bool) -> str:
    suffix = 'exec_time' if state.version >= EXEC_TIME_VERSION else 'time'
    where = 'WHERE d.datname = current_database()' if database_only else ''
    return f'''
        SELECT s.query, s.calls::bigint,
               s.total_{suffix}::double precision,
               s.mean_{suffix}::double precision,
               s.max_{suffix}::double precision,
               s.rows::bigint,
               CASE WHEN s.shared_blks_hit + s.shared_blks_read > 0
                    THEN (100.0 * s.shared_blks_hit
                          / (s.shared_blks_hit + s.shared_blks_read)
                         )::double precision END,
               s.temp_blks_written::bigint,
               coalesce(d.datname, ''), coalesce(r.rolname, '')
        FROM {quote_identifier(state.schema)}.pg_stat_statements AS s
        LEFT JOIN pg_database AS d ON d.oid = s.dbid
        LEFT JOIN pg_roles AS r ON r.oid = s.userid
        {where}
        ORDER BY s.total_{suffix} DESC
        LIMIT {STATEMENTS_LIMIT};
    '''


def load_statements(connection: QgsAbstractDatabaseProviderConnection,
                    state: StatementsState,
                    database_only: bool) -> Optional[List[Statement]]:
    rows = make_query(connection, statements_query(state, database_only))
    if rows is None:
        return None
    return [Statement(row[0] or '', int(row[1]), float(row[2]),
                      float(row[3]), float(row[4]), int(row[5]),
                      None if row[6] is None else float(row[6]),
                      int(row[7]), row[8], row[9]) for row in rows]


def reset_statements(connection: QgsAbstractDatabaseProviderConnection,
                     state: StatementsState) -> bool:
    return make_query(connection, reset_statements_query.format(
        quote_identifier(state.schema))) is not None
