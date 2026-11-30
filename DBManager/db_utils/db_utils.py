from qgis.core import QgsAbstractDatabaseProviderConnection

from ...utils import make_query, quote_identifier, quote_literal, \
    connection_for_database
from ...utils import database_name as connected_database

get_postgis_version_query = 'SELECT PostGIS_Lib_Version();'
get_postgis_version_extended_query = 'SELECT PostGIS_Full_Version();'
get_dbs_query = '''SELECT datname
                   FROM pg_database
                   WHERE datistemplate = false
                   ORDER BY datname;'''
server_version_query = "SELECT split_part(version(), ' on ', 1);"
database_info_query = '''
    SELECT pg_size_pretty(
               (SELECT sum(relpages)::bigint
                       * current_setting('block_size')::bigint
                FROM pg_class)),
           (SELECT string_agg(extname || ' ' || extversion, ', '
                              ORDER BY extname)
            FROM pg_extension WHERE extname <> 'plpgsql');
'''

sessions_query = '''
    SELECT pid, usename, datname, application_name,
           coalesce(client_hostname, client_addr::text, ''),
           coalesce(state, ''),
           date_trunc('second', now() - CASE WHEN state = 'active'
               THEN query_start ELSE coalesce(state_change, backend_start)
               END)::text,
           coalesce(wait_event_type || ': ' || wait_event, ''),
           array_to_string(pg_blocking_pids(pid), ', '),
           coalesce(query, ''), pid = pg_backend_pid()
    FROM pg_stat_activity
    WHERE backend_type = 'client backend'
    ORDER BY backend_start;
'''

activity_query = '''
    SELECT s.datname, s.xact_commit::float8, s.xact_rollback::float8,
           s.tup_returned::float8, s.tup_fetched::float8,
           s.tup_inserted::float8, s.tup_updated::float8,
           s.tup_deleted::float8, s.blks_read::float8, s.blks_hit::float8,
           s.temp_bytes::float8,
           extract(epoch FROM clock_timestamp())::float8
    FROM pg_stat_database AS s
    JOIN pg_database AS d ON d.oid = s.datid
    WHERE NOT d.datistemplate
    ORDER BY s.datname;
'''


def cancel_backend_query(pid: int) -> str:
    return f'SELECT pg_cancel_backend({int(pid)});'


def terminate_backend_query(pid: int) -> str:
    return f'SELECT pg_terminate_backend({int(pid)});'


def terminate_users_query(database_name: str) -> str:
    return f'''SELECT pg_terminate_backend(pg_stat_activity.pid)
               FROM pg_stat_activity
               WHERE pg_stat_activity.datname = {quote_literal(database_name)}
               AND pid <> pg_backend_pid();'''


def maintenance_connection(
        server_connection: QgsAbstractDatabaseProviderConnection,
        database_name: str) -> QgsAbstractDatabaseProviderConnection:
    if connected_database(server_connection) == database_name:
        return connection_for_database(server_connection, 'postgres')
    return server_connection


def create_db(server_connection: QgsAbstractDatabaseProviderConnection,
              name: str) -> bool:
    if make_query(server_connection,
                  f'CREATE DATABASE {quote_identifier(name)};') is None:
        return False
    db_connection = connection_for_database(server_connection, name)
    if make_query(db_connection,
                  'CREATE EXTENSION IF NOT EXISTS postgis;') is None:
        return False
    make_query(db_connection, 'CREATE EXTENSION IF NOT EXISTS postgis_raster;')
    return True


def create_schema(connection: QgsAbstractDatabaseProviderConnection,
                  name: str) -> bool:
    return make_query(
        connection,
        f'CREATE SCHEMA IF NOT EXISTS {quote_identifier(name)};') is not None


def alter_db(server_connection: QgsAbstractDatabaseProviderConnection,
             old_name: str, new_name: str) -> bool:
    connection = maintenance_connection(server_connection, old_name)
    make_query(connection, terminate_users_query(old_name))
    return make_query(
        connection,
        f'ALTER DATABASE {quote_identifier(old_name)} '
        f'RENAME TO {quote_identifier(new_name)};') is not None


def alter_schema(connection: QgsAbstractDatabaseProviderConnection,
                 old_name: str, new_name: str) -> bool:
    return make_query(
        connection,
        f'ALTER SCHEMA {quote_identifier(old_name)} '
        f'RENAME TO {quote_identifier(new_name)};') is not None


def remove_db(server_connection: QgsAbstractDatabaseProviderConnection,
              name: str) -> bool:
    connection = maintenance_connection(server_connection, name)
    make_query(connection, terminate_users_query(name))
    return make_query(
        connection,
        f'DROP DATABASE IF EXISTS {quote_identifier(name)};') is not None


def remove_schema(connection: QgsAbstractDatabaseProviderConnection,
                  name: str) -> bool:
    return make_query(
        connection,
        f'DROP SCHEMA IF EXISTS {quote_identifier(name)} CASCADE;') is not None


extensions_query = '''
    SELECT name, coalesce(installed_version, ''),
           coalesce(default_version, ''), coalesce(comment, '')
    FROM pg_available_extensions
    ORDER BY installed_version IS NULL, name;
'''


def create_extension(connection: QgsAbstractDatabaseProviderConnection,
                     name: str) -> bool:
    return make_query(
        connection,
        f'CREATE EXTENSION IF NOT EXISTS {quote_identifier(name)} CASCADE;'
    ) is not None


def update_extension(connection: QgsAbstractDatabaseProviderConnection,
                     name: str) -> bool:
    return make_query(
        connection,
        f'ALTER EXTENSION {quote_identifier(name)} UPDATE;') is not None


def drop_extension(connection: QgsAbstractDatabaseProviderConnection,
                   name: str) -> bool:
    return make_query(
        connection, f'DROP EXTENSION {quote_identifier(name)};') is not None
