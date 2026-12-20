# -*- coding: utf-8 -*-
import re
from typing import List, Optional, Set, Tuple

from qgis.core import QgsAbstractDatabaseProviderConnection, Qgis, \
    QgsDataSourceUri, QgsVectorLayerExporter

from .registry_utils import TableInfo
from ...ImportRaster.utils.raster_utils import create_raster_overviews, \
    make_sql_add_raster_constraints, make_sql_create_raster_gist, \
    make_sql_create_raster_table, iter_tile_batches
from ...utils import make_query, quote_literal, quote_identifier, \
    qualified_name, create_connection_from_uri, create_postgis_vector_layer, \
    log

TABLE_PRIVILEGES = ['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                    'REFERENCES', 'TRIGGER']
GEOMETRY_TYPES = ['POINT', 'MULTIPOINT', 'LINESTRING', 'MULTILINESTRING',
                  'POLYGON', 'MULTIPOLYGON', 'GEOMETRY']
OVERVIEW_LIMITS = [8, 32, 256, 2048]
TILE_SIZES = [64, 128, 256, 512]
INVALID_LIMIT = 100
RASTER_COPY_PAGE = 200
COLUMN_TYPES = ['integer', 'bigint', 'smallint', 'numeric',
                'double precision', 'real', 'text',
                'character varying(255)', 'boolean', 'date',
                'timestamp without time zone',
                'timestamp with time zone', 'uuid', 'jsonb']
NUMBER_PATTERN = re.compile(r'^[+-]?\d+(\.\d+)?$')
DEFAULT_KEYWORDS = ('NULL', 'TRUE', 'FALSE', 'CURRENT_DATE', 'CURRENT_TIME',
                    'CURRENT_TIMESTAMP', 'CURRENT_USER', 'LOCALTIME',
                    'LOCALTIMESTAMP', 'SESSION_USER')
TYPE_PATTERN = re.compile(r'^[A-Za-z_][A-Za-z0-9_ ,()\[\]."]*$')


def regclass(info: TableInfo) -> str:
    return f'{quote_literal(info.qualified_name())}::regclass'


def table_size(connection: QgsAbstractDatabaseProviderConnection,
               info: TableInfo) -> Optional[str]:
    rows = make_query(connection, f'''
        SELECT pg_size_pretty(pg_total_relation_size({regclass(info)}));
    ''')
    return rows[0][0] if rows else None


def table_maintenance(connection: QgsAbstractDatabaseProviderConnection,
                      info: TableInfo) -> List[Tuple[str, str]]:
    rows = make_query(connection, f'''
        SELECT to_char(GREATEST(last_vacuum, last_autovacuum),
                       'YYYY-MM-DD HH24:MI'),
               to_char(GREATEST(last_analyze, last_autoanalyze),
                       'YYYY-MM-DD HH24:MI'),
               n_live_tup, n_dead_tup
        FROM pg_stat_user_tables
        WHERE schemaname = {quote_literal(info.schema)}
            AND relname = {quote_literal(info.name)};
    ''')
    if not rows:
        return []
    vacuum, analyze, live, dead = rows[0]
    return [('last_vacuum', vacuum or '-'), ('last_analyze', analyze or '-'),
            ('dead_rows', str(dead))]


def table_owner(connection: QgsAbstractDatabaseProviderConnection,
                info: TableInfo) -> Optional[str]:
    rows = make_query(connection, f'''
        SELECT pg_get_userbyid(relowner) FROM pg_class
        WHERE oid = {regclass(info)};
    ''')
    return rows[0][0] if rows else None


def table_privileges(connection: QgsAbstractDatabaseProviderConnection,
                     info: TableInfo) -> List[Tuple[str, str]]:
    rows = make_query(connection, f'''
        SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC'
                    ELSE pg_get_userbyid(a.grantee) END,
               string_agg(a.privilege_type, ', ' ORDER BY a.privilege_type)
        FROM pg_class c, aclexplode(c.relacl) a
        WHERE c.oid = {regclass(info)}
        GROUP BY 1
        ORDER BY 1;
    ''')
    return [(row[0], row[1]) for row in rows or []]


def role_privileges(connection: QgsAbstractDatabaseProviderConnection,
                    info: TableInfo, role: str) -> Set[str]:
    grantee = '0' if role == 'PUBLIC' else \
        f'{quote_literal(role)}::regrole::oid'
    rows = make_query(connection, f'''
        SELECT a.privilege_type
        FROM pg_class c, aclexplode(c.relacl) a
        WHERE c.oid = {regclass(info)} AND a.grantee = {grantee};
    ''')
    return {row[0] for row in rows or []}


def schema_role_privileges(
        connection: QgsAbstractDatabaseProviderConnection, schema: str,
        role: str) -> Tuple[Set[str], Set[str]]:
    grantee = '0' if role == 'PUBLIC' else \
        f'{quote_literal(role)}::regrole::oid'
    total = make_query(connection, f'''
        SELECT count(*)
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = {quote_literal(schema)}
            AND c.relkind IN ('r', 'p', 'v', 'm', 'f');
    ''')
    rows = make_query(connection, f'''
        SELECT a.privilege_type, count(*)
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace,
            aclexplode(c.relacl) a
        WHERE n.nspname = {quote_literal(schema)}
            AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
            AND a.grantee = {grantee}
        GROUP BY 1;
    ''')
    count = total[0][0] if total else 0
    full = {row[0] for row in rows or [] if row[1] >= count}
    partial = {row[0] for row in rows or [] if row[1] < count}
    return full, partial


def role_names(connection: QgsAbstractDatabaseProviderConnection) -> List[str]:
    rows = make_query(connection, '''
        SELECT rolname FROM pg_roles
        WHERE position('pg_' IN rolname) <> 1
        ORDER BY rolname;
    ''')
    return [row[0] for row in rows or []]


def count_rows(connection: QgsAbstractDatabaseProviderConnection,
               info: TableInfo) -> Optional[int]:
    rows = make_query(connection,
                      f'SELECT count(*) FROM {info.qualified_name()};')
    return rows[0][0] if rows else None


def has_spatial_index(connection: QgsAbstractDatabaseProviderConnection,
                      info: TableInfo, column: str) -> bool:
    rows = make_query(connection, f'''
        SELECT 1
        FROM pg_index i
        JOIN pg_class ic ON ic.oid = i.indexrelid
        JOIN pg_am am ON am.oid = ic.relam
        WHERE i.indrelid = {regclass(info)} AND am.amname = 'gist'
            AND EXISTS (
                SELECT 1 FROM generate_series(1, i.indnatts) AS position
                WHERE pg_get_indexdef(i.indexrelid, position, true) IN (
                    quote_ident({quote_literal(column)}),
                    'st_convexhull(' || quote_ident({quote_literal(column)})
                    || ')'));
    ''')
    return bool(rows)


def column_names(connection: QgsAbstractDatabaseProviderConnection,
                 info: TableInfo) -> List[str]:
    rows = make_query(connection, f'''
        SELECT attname FROM pg_attribute
        WHERE attrelid = {regclass(info)} AND attnum > 0 AND NOT attisdropped;
    ''')
    return [row[0] for row in rows or []]


def primary_key_columns(connection: QgsAbstractDatabaseProviderConnection,
                        info: TableInfo) -> List[str]:
    rows = make_query(connection, f'''
        SELECT a.attname
        FROM pg_index i
        JOIN pg_attribute a
            ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
        WHERE i.indrelid = {regclass(info)} AND i.indisprimary
        ORDER BY a.attnum;
    ''')
    return [row[0] for row in rows or []]


def invalid_geometries(
        connection: QgsAbstractDatabaseProviderConnection, info: TableInfo,
        column: str) -> Tuple[Optional[int], List[Tuple[str, str]]]:
    keys = primary_key_columns(connection, info)
    key = quote_identifier(keys[0]) if len(keys) == 1 else 'ctid'
    geometry = quote_identifier(column)
    count = make_query(connection, f'''
        SELECT count(*) FROM {info.qualified_name()}
        WHERE NOT ST_IsValid({geometry});
    ''')
    if not count:
        return None, []
    rows = make_query(connection, f'''
        SELECT {key}::text, ST_IsValidReason({geometry})
        FROM {info.qualified_name()}
        WHERE NOT ST_IsValid({geometry})
        LIMIT {INVALID_LIMIT};
    ''')
    return count[0][0], [(row[0], row[1]) for row in rows or []]


def vacuum_progress_sql(info: TableInfo) -> str:
    return f'''
        SELECT heap_blks_scanned, heap_blks_total
        FROM pg_stat_progress_vacuum
        WHERE relid = {regclass(info)};
    '''


def index_progress_sql(info: TableInfo) -> str:
    return f'''
        SELECT CASE WHEN blocks_total > 0 THEN blocks_done
                    ELSE tuples_done END,
               CASE WHEN blocks_total > 0 THEN blocks_total
                    ELSE tuples_total END
        FROM pg_stat_progress_create_index
        WHERE relid = {regclass(info)};
    '''


def vacuum_analyze(connection: QgsAbstractDatabaseProviderConnection,
                   info: TableInfo) -> bool:
    return make_query(
        connection, f'VACUUM ANALYZE {info.qualified_name()};') is not None


def create_spatial_index(connection: QgsAbstractDatabaseProviderConnection,
                         info: TableInfo, column: str) -> bool:
    if info.is_raster():
        sql = make_sql_create_raster_gist(info.schema, info.name, column)
    else:
        sql = f'''
            CREATE INDEX {quote_identifier(f'{info.name}_{column}_idx')}
            ON {info.qualified_name()}
            USING GIST ({quote_identifier(column)});
        '''
    return make_query(connection, sql) is not None


def add_primary_key(connection: QgsAbstractDatabaseProviderConnection,
                    info: TableInfo) -> Optional[str]:
    columns = column_names(connection, info)
    column = 'id' if 'id' not in columns else 'pk_id'
    result = make_query(connection, f'''
        ALTER TABLE {info.qualified_name()}
        ADD COLUMN {quote_identifier(column)} bigserial PRIMARY KEY;
    ''')
    return column if result is not None else None


def refresh_materialized_view(
        connection: QgsAbstractDatabaseProviderConnection,
        info: TableInfo) -> bool:
    return make_query(
        connection,
        f'REFRESH MATERIALIZED VIEW {info.qualified_name()};') is not None


def relocate_sql(info: TableInfo, schema: str, name: str) -> str:
    statements = []
    if schema != info.schema:
        statements.append(
            f'ALTER {info.keyword()} {info.qualified_name()} '
            f'SET SCHEMA {quote_identifier(schema)};')
    if name != info.name:
        statements.append(
            f'ALTER {info.keyword()} {qualified_name(schema, info.name)} '
            f'RENAME TO {quote_identifier(name)};')
    for overview_schema, table, factor in info.overviews:
        new_overview = f'o_{factor}_{name}'
        statements.append(f'''
            SELECT DropOverviewConstraints(
                {quote_literal(overview_schema)}, {quote_literal(table)},
                {quote_literal(info.raster_column)});
            ALTER TABLE {qualified_name(overview_schema, table)}
            SET SCHEMA {quote_identifier(schema)};
            ALTER TABLE {qualified_name(schema, table)}
            RENAME TO {quote_identifier(new_overview)};
            SELECT AddOverviewConstraints(
                {quote_literal(schema)}, {quote_literal(new_overview)},
                {quote_literal(info.raster_column)},
                {quote_literal(schema)}, {quote_literal(name)},
                {quote_literal(info.raster_column)}, {factor});
        ''' if overview_schema != schema else f'''
            SELECT DropOverviewConstraints(
                {quote_literal(overview_schema)}, {quote_literal(table)},
                {quote_literal(info.raster_column)});
            ALTER TABLE {qualified_name(overview_schema, table)}
            RENAME TO {quote_identifier(new_overview)};
            SELECT AddOverviewConstraints(
                {quote_literal(schema)}, {quote_literal(new_overview)},
                {quote_literal(info.raster_column)},
                {quote_literal(schema)}, {quote_literal(name)},
                {quote_literal(info.raster_column)}, {factor});
        ''')
    return '\n'.join(statements)


def relocate_table(connection: QgsAbstractDatabaseProviderConnection,
                   info: TableInfo, schema: str, name: str) -> bool:
    sql = relocate_sql(info, schema, name)
    if not sql:
        return True
    return make_query(connection, sql) is not None


def copy_table(connection: QgsAbstractDatabaseProviderConnection,
               info: TableInfo, schema: str, name: str) -> bool:
    target = qualified_name(schema, name)
    if info.relkind in ('r', 'p'):
        sql = f'''
            CREATE TABLE {target} (LIKE {info.qualified_name()} INCLUDING ALL);
            INSERT INTO {target} SELECT * FROM {info.qualified_name()};
        '''
    else:
        sql = f'CREATE TABLE {target} AS ' \
              f'SELECT * FROM {info.qualified_name()};'
    return make_query(connection, sql) is not None


def copy_vector_to_database(
        connection: QgsAbstractDatabaseProviderConnection, info: TableInfo,
        target_uri: str, schema: str, name: str, overwrite: bool,
        spatial_index: bool) -> bool:
    geometry_column = info.geometry_columns[0][0] \
        if info.geometry_columns else ''
    layer = create_postgis_vector_layer(
        connection, info.schema, info.name, geometry_column, info.name)
    if not layer.isValid():
        log(f'Source layer is not valid: {info.qualified_name()}',
            Qgis.MessageLevel.Critical)
        return False
    fields = layer.fields()
    keys = [fields[index].name() for index in layer.primaryKeyAttributes()]
    uri = QgsDataSourceUri(target_uri)
    uri.setDataSource(schema, name, 'geom' if geometry_column else '', '',
                      keys[0] if len(keys) == 1 else '')
    result, message = QgsVectorLayerExporter.exportLayer(
        layer, uri.uri(False), 'postgres', layer.crs(), False,
        {'overwrite': overwrite})
    if result != Qgis.VectorExportResult.Success:
        log(f'{message}\n{info.qualified_name()}', Qgis.MessageLevel.Critical)
        return False
    if not spatial_index or not geometry_column:
        return True
    target = create_connection_from_uri(target_uri)
    return make_query(target, f'''
        CREATE INDEX {quote_identifier(f'{name}_geom_idx')}
        ON {qualified_name(schema, name)} USING GIST ("geom");
    ''') is not None


def copy_raster_to_database(
        connection: QgsAbstractDatabaseProviderConnection, info: TableInfo,
        target_uri: str, schema: str, name: str, overwrite: bool,
        spatial_index: bool) -> bool:
    target = create_connection_from_uri(target_uri)
    if target is None:
        return False
    statements = [make_sql_create_raster_table(schema, name)]
    if overwrite:
        statements.insert(
            0, f'DROP TABLE IF EXISTS {qualified_name(schema, name)};')
    if make_query(target, '\n'.join(statements)) is None:
        return False
    column = quote_identifier(info.raster_column)
    keys = primary_key_columns(connection, info)
    order = quote_identifier(keys[0]) if len(keys) == 1 else 'ctid'
    offset = 0
    while True:
        rows = make_query(connection, f'''
            SELECT {column}::text FROM {info.qualified_name()}
            WHERE {column} IS NOT NULL
            ORDER BY {order} LIMIT {RASTER_COPY_PAGE} OFFSET {offset};
        ''')
        if rows is None:
            return False
        if not rows:
            break
        for batch in iter_tile_batches(row[0].encode() for row in rows):
            values = ',\n'.join(
                f"('{tile.decode()}'::raster)" for tile in batch)
            if make_query(target, f'''
                INSERT INTO {qualified_name(schema, name)} ("rast")
                VALUES {values};
            ''') is None:
                return False
        offset += len(rows)
    sql = make_sql_add_raster_constraints(schema, name, 'rast')
    if spatial_index:
        sql = make_sql_create_raster_gist(schema, name, 'rast') + sql
    return make_query(target, sql) is not None


def copy_to_database(connection: QgsAbstractDatabaseProviderConnection,
                     info: TableInfo, target_uri: str, schema: str,
                     name: str, overwrite: bool, spatial_index: bool) -> bool:
    if info.is_raster():
        return copy_raster_to_database(
            connection, info, target_uri, schema, name, overwrite,
            spatial_index)
    return copy_vector_to_database(
        connection, info, target_uri, schema, name, overwrite, spatial_index)


def update_srid(connection: QgsAbstractDatabaseProviderConnection,
                info: TableInfo, column: str, srid: int) -> bool:
    return make_query(connection, f'''
        SELECT UpdateGeometrySRID(
            {quote_literal(info.schema)}, {quote_literal(info.name)},
            {quote_literal(column)}, {int(srid)});
    ''') is not None


def force_geometry_type(connection: QgsAbstractDatabaseProviderConnection,
                        info: TableInfo, column: str, geometry_type: str,
                        srid: int) -> bool:
    geometry = quote_identifier(column)
    using = f'ST_Multi({geometry})' if geometry_type.startswith('MULTI') \
        else geometry
    return make_query(connection, f'''
        ALTER TABLE {info.qualified_name()}
        ALTER COLUMN {geometry}
        TYPE geometry({geometry_type}, {int(srid)})
        USING {using};
    ''') is not None


def build_overviews(connection: QgsAbstractDatabaseProviderConnection,
                    info: TableInfo, max_level: int) -> bool:
    levels = [level for level in [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024,
                                  2048] if level <= max_level]
    for schema, table, _ in info.overviews:
        if make_query(connection,
                      f'DROP TABLE IF EXISTS {qualified_name(schema, table)};'
                      ) is None:
            return False
    return create_raster_overviews(
        connection, info.schema, info.name, info.raster_column, levels)


def add_raster_constraints(connection: QgsAbstractDatabaseProviderConnection,
                           info: TableInfo) -> bool:
    return make_query(connection, make_sql_add_raster_constraints(
        info.schema, info.name, info.raster_column)) is not None


def retile(connection: QgsAbstractDatabaseProviderConnection,
           info: TableInfo, tile_size: int, name: str) -> bool:
    target = qualified_name(info.schema, name)
    column = quote_identifier(info.raster_column)
    sql = f'''
        CREATE TABLE {target} ("rid" serial PRIMARY KEY, {column} raster);
        INSERT INTO {target} ({column})
        SELECT ST_Tile(ST_Union({column}), {tile_size}, {tile_size})
        FROM {info.qualified_name()};
        {make_sql_create_raster_gist(info.schema, name, info.raster_column)}
        {make_sql_add_raster_constraints(
            info.schema, name, info.raster_column)}
    '''
    return make_query(connection, sql) is not None


def set_table_comment(connection: QgsAbstractDatabaseProviderConnection,
                      info: TableInfo, comment: str) -> bool:
    value = quote_literal(comment) if comment else 'NULL'
    return make_query(connection, f'''
        COMMENT ON {info.keyword()} {info.qualified_name()} IS {value};
    ''') is not None


def view_ddl(connection: QgsAbstractDatabaseProviderConnection,
             info: TableInfo) -> Optional[str]:
    rows = make_query(connection, f'''
        SELECT pg_get_viewdef({regclass(info)}, true);
    ''')
    if not rows or not rows[0][0]:
        return None
    body = rows[0][0].rstrip().rstrip(';')
    return f'CREATE {info.keyword()} {info.qualified_name()} AS\n{body};\n'


def comment_ddl(connection: QgsAbstractDatabaseProviderConnection,
                info: TableInfo) -> List[str]:
    rows = make_query(connection, f'''
        SELECT NULL, obj_description({regclass(info)}, 'pg_class')
        UNION ALL
        SELECT a.attname, col_description(a.attrelid, a.attnum)
        FROM pg_attribute a
        WHERE a.attrelid = {regclass(info)} AND a.attnum > 0
            AND NOT a.attisdropped
        ORDER BY 1 NULLS FIRST;
    ''')
    statements = []
    for column, comment in rows or []:
        if not comment:
            continue
        if column is None:
            statements.append(
                f'COMMENT ON {info.keyword()} {info.qualified_name()} '
                f'IS {quote_literal(comment)};')
        else:
            statements.append(
                f'COMMENT ON COLUMN {info.qualified_name()}.'
                f'{quote_identifier(column)} IS {quote_literal(comment)};')
    return statements


def table_ddl(connection: QgsAbstractDatabaseProviderConnection,
              info: TableInfo) -> Optional[str]:
    if info.relkind in ('v', 'm'):
        ddl = view_ddl(connection, info)
    elif info.relkind in ('r', 'p'):
        columns = make_query(connection, f'''
            SELECT a.attname, format_type(a.atttypid, a.atttypmod),
                   a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
            FROM pg_attribute a
            LEFT JOIN pg_attrdef d
                ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE a.attrelid = {regclass(info)} AND a.attnum > 0
                AND NOT a.attisdropped
            ORDER BY a.attnum;
        ''')
        constraints = make_query(connection, f'''
            SELECT conname, pg_get_constraintdef(oid, true)
            FROM pg_constraint
            WHERE conrelid = {regclass(info)}
            ORDER BY CASE contype WHEN 'p' THEN 0 WHEN 'u' THEN 1
                     WHEN 'f' THEN 2 ELSE 3 END, conname;
        ''')
        indexes = make_query(connection, f'''
            SELECT pg_get_indexdef(i.indexrelid, 0, true)
            FROM pg_index i
            WHERE i.indrelid = {regclass(info)}
                AND NOT EXISTS (SELECT 1 FROM pg_constraint
                                WHERE conindid = i.indexrelid)
            ORDER BY 1;
        ''')
        if not columns or constraints is None or indexes is None:
            return None
        lines = []
        for name, data_type, not_null, default in columns:
            line = f'    {quote_identifier(name)} {data_type}'
            if not_null:
                line += ' NOT NULL'
            if default:
                line += f' DEFAULT {default}'
            lines.append(line)
        for name, definition in constraints:
            lines.append(
                f'    CONSTRAINT {quote_identifier(name)} {definition}')
        ddl = f'CREATE TABLE {info.qualified_name()} (\n' + \
            ',\n'.join(lines) + '\n);\n'
        ddl += ''.join(f'{definition};\n' for definition, in indexes)
    else:
        return None
    if ddl is None:
        return None
    comments = comment_ddl(connection, info)
    if comments:
        ddl += '\n'.join(comments) + '\n'
    return ddl


def role_sql(role: str) -> str:
    return 'PUBLIC' if role == 'PUBLIC' else quote_identifier(role)


def apply_privileges(connection: QgsAbstractDatabaseProviderConnection,
                     info: TableInfo, role: str, grant: List[str],
                     revoke: List[str]) -> bool:
    statements = []
    if grant:
        statements.append(
            f'GRANT {", ".join(grant)} ON {info.qualified_name()} '
            f'TO {role_sql(role)};')
    if revoke:
        statements.append(
            f'REVOKE {", ".join(revoke)} ON {info.qualified_name()} '
            f'FROM {role_sql(role)};')
    if not statements:
        return True
    return make_query(connection, '\n'.join(statements)) is not None


def apply_schema_privileges(
        connection: QgsAbstractDatabaseProviderConnection, schema: str,
        role: str, grant: List[str], revoke: List[str],
        default_privileges: bool) -> bool:
    target = quote_identifier(schema)
    statements = []
    if grant:
        statements.append(
            f'GRANT USAGE ON SCHEMA {target} TO {role_sql(role)};')
        statements.append(
            f'GRANT {", ".join(grant)} ON ALL TABLES IN SCHEMA {target} '
            f'TO {role_sql(role)};')
    if revoke:
        statements.append(
            f'REVOKE {", ".join(revoke)} ON ALL TABLES IN SCHEMA {target} '
            f'FROM {role_sql(role)};')
    if default_privileges and grant:
        statements.append(
            f'ALTER DEFAULT PRIVILEGES IN SCHEMA {target} '
            f'GRANT {", ".join(grant)} ON TABLES TO {role_sql(role)};')
    if default_privileges and revoke:
        statements.append(
            f'ALTER DEFAULT PRIVILEGES IN SCHEMA {target} '
            f'REVOKE {", ".join(revoke)} ON TABLES FROM {role_sql(role)};')
    if not statements:
        return True
    return make_query(connection, '\n'.join(statements)) is not None


def change_owner(connection: QgsAbstractDatabaseProviderConnection,
                 info: TableInfo, role: str) -> bool:
    return make_query(connection, f'''
        ALTER {info.keyword()} {info.qualified_name()}
        OWNER TO {quote_identifier(role)};
    ''') is not None


def column_definitions(
        connection: QgsAbstractDatabaseProviderConnection,
        info: TableInfo) -> List[Tuple[str, str, bool, str]]:
    rows = make_query(connection, f'''
        SELECT a.attname, format_type(a.atttypid, a.atttypmod),
               a.attnotnull, coalesce(pg_get_expr(d.adbin, d.adrelid), '')
        FROM pg_attribute a
        LEFT JOIN pg_attrdef d
            ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = {regclass(info)}
            AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY a.attnum;
    ''')
    return [(row[0], row[1], bool(row[2]), row[3]) for row in rows or []]


def valid_column_type(column_type: str) -> bool:
    return bool(TYPE_PATTERN.match(column_type))


def default_expression(value: str) -> str:
    if NUMBER_PATTERN.match(value) or value.upper() in DEFAULT_KEYWORDS \
            or value.startswith("'") or '(' in value or '::' in value:
        return value
    return quote_literal(value)


def add_column_sql(info: TableInfo, name: str, column_type: str,
                   not_null: bool, default: str) -> str:
    sql = f'ALTER TABLE {info.qualified_name()} ' \
          f'ADD COLUMN {quote_identifier(name)} {column_type}'
    if default:
        sql += f' DEFAULT {default_expression(default)}'
    if not_null:
        sql += ' NOT NULL'
    return sql + ';'


def add_column(connection: QgsAbstractDatabaseProviderConnection,
               info: TableInfo, name: str, column_type: str, not_null: bool,
               default: str) -> bool:
    return make_query(connection, add_column_sql(
        info, name, column_type, not_null, default)) is not None


def alter_column_sql(info: TableInfo, old: Tuple[str, str, bool, str],
                     new: Tuple[str, str, bool, str]) -> str:
    table = info.qualified_name()
    column = quote_identifier(old[0])
    alter = f'ALTER TABLE {table} ALTER COLUMN {column}'
    statements = []
    if old[3] != new[3] and old[3]:
        statements.append(f'{alter} DROP DEFAULT;')
    if old[1] != new[1]:
        statements.append(
            f'{alter} TYPE {new[1]} USING {column}::{new[1]};')
    if old[3] != new[3] and new[3]:
        statements.append(
            f'{alter} SET DEFAULT {default_expression(new[3])};')
    if old[2] != new[2]:
        action = 'SET' if new[2] else 'DROP'
        statements.append(f'{alter} {action} NOT NULL;')
    if old[0] != new[0]:
        statements.append(
            f'ALTER TABLE {table} RENAME COLUMN {column} '
            f'TO {quote_identifier(new[0])};')
    return '\n'.join(statements)


def alter_column(connection: QgsAbstractDatabaseProviderConnection,
                 info: TableInfo, old: Tuple[str, str, bool, str],
                 new: Tuple[str, str, bool, str]) -> bool:
    sql = alter_column_sql(info, old, new)
    if not sql:
        return True
    return make_query(connection, sql) is not None


def drop_column(connection: QgsAbstractDatabaseProviderConnection,
                info: TableInfo, name: str) -> bool:
    return make_query(connection, f'''
        ALTER TABLE {info.qualified_name()}
        DROP COLUMN {quote_identifier(name)};
    ''') is not None
