# -*- coding: utf-8 -*-
import hashlib
import hmac
import os
import stringprep
import unicodedata
from base64 import b64encode
from typing import List, Optional, Tuple

from qgis.core import QgsAbstractDatabaseProviderConnection

from ...utils import make_query, qualified_name, quote_identifier, \
    quote_literal

ROLE_FLAGS = (
    ('login', 'LOGIN'),
    ('superuser', 'SUPERUSER'),
    ('create_db', 'CREATEDB'),
    ('create_role', 'CREATEROLE'),
)
VALID_UNTIL_FORMAT = 'yyyy-MM-dd HH:mm:ss'
SCRAM_ITERATIONS = 4096
SCRAM_SERVER_VERSION = 100000
PROHIBITED_TABLES = (
    stringprep.in_table_a1, stringprep.in_table_c12,
    stringprep.in_table_c21_c22, stringprep.in_table_c3,
    stringprep.in_table_c4, stringprep.in_table_c5, stringprep.in_table_c6,
    stringprep.in_table_c7, stringprep.in_table_c8, stringprep.in_table_c9)

roles_query = '''
    SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolcreatedb,
           r.rolcreaterole, r.rolconnlimit,
           CASE WHEN isfinite(r.rolvaliduntil)
                THEN to_char(r.rolvaliduntil, 'YYYY-MM-DD HH24:MI:SS')
                ELSE '' END,
           array_to_string(ARRAY(
               SELECT DISTINCT g.rolname
               FROM pg_auth_members AS m
               JOIN pg_roles AS g ON g.oid = m.roleid
               WHERE m.member = r.oid
               ORDER BY g.rolname), chr(10)),
           coalesce(shobj_description(r.oid, 'pg_authid'), ''),
           r.rolname = current_user
    FROM pg_roles AS r
    WHERE r.rolname !~ '^pg_'
    ORDER BY r.rolname;
'''


class Role:
    def __init__(self, name: str = '', login: bool = False,
                 superuser: bool = False, create_db: bool = False,
                 create_role: bool = False, connection_limit: int = -1,
                 valid_until: str = '', member_of: Optional[List[str]] = None,
                 comment: str = '', current: bool = False) -> None:
        self.name = name
        self.login = login
        self.superuser = superuser
        self.create_db = create_db
        self.create_role = create_role
        self.connection_limit = connection_limit
        self.valid_until = valid_until
        self.member_of = list(member_of or [])
        self.comment = comment
        self.current = current


def load_roles(connection: QgsAbstractDatabaseProviderConnection
               ) -> Optional[List[Role]]:
    rows = make_query(connection, roles_query)
    if rows is None:
        return None
    return [Role(row[0], bool(row[1]), bool(row[2]), bool(row[3]),
                 bool(row[4]), int(row[5]), row[6] or '',
                 row[7].split('\n') if row[7] else [], row[8] or '',
                 bool(row[9]))
            for row in rows]


def role_options(role: Role, base: Role, password: str) -> List[str]:
    options = []
    for attribute, keyword in ROLE_FLAGS:
        if getattr(role, attribute) != getattr(base, attribute):
            options.append(
                keyword if getattr(role, attribute) else f'NO{keyword}')
    if role.connection_limit != base.connection_limit:
        options.append(f'CONNECTION LIMIT {int(role.connection_limit)}')
    if role.valid_until != base.valid_until:
        options.append(
            f'VALID UNTIL {quote_literal(role.valid_until or "infinity")}')
    if password:
        options.append(f'PASSWORD {quote_literal(password)}')
    return options


def comment_statement(role: Role) -> str:
    comment = quote_literal(role.comment) if role.comment else 'NULL'
    return f'COMMENT ON ROLE {quote_identifier(role.name)} IS {comment};'


def create_role_statements(role: Role, password: str) -> List[str]:
    name = quote_identifier(role.name)
    options = role_options(role, Role(), password)
    statements = [
        f'CREATE ROLE {name} WITH {" ".join(options)};' if options
        else f'CREATE ROLE {name};']
    statements += [f'GRANT {quote_identifier(group)} TO {name};'
                   for group in role.member_of]
    if role.comment:
        statements.append(comment_statement(role))
    return statements


def alter_role_statements(old: Role, role: Role,
                          password: str) -> List[str]:
    name = quote_identifier(role.name)
    statements = []
    if role.name != old.name:
        statements.append(
            f'ALTER ROLE {quote_identifier(old.name)} RENAME TO {name};')
    options = role_options(role, old, password)
    if options:
        statements.append(f'ALTER ROLE {name} WITH {" ".join(options)};')
    statements += [
        f'GRANT {quote_identifier(group)} TO {name};'
        for group in sorted(set(role.member_of) - set(old.member_of))]
    statements += [
        f'REVOKE {quote_identifier(group)} FROM {name};'
        for group in sorted(set(old.member_of) - set(role.member_of))]
    if role.comment != old.comment:
        statements.append(comment_statement(role))
    return statements


def saslprep(password: str) -> str:
    mapped = ''.join(
        ' ' if stringprep.in_table_c12(char) else char
        for char in password if not stringprep.in_table_b1(char))
    prepared = unicodedata.normalize('NFKC', mapped)
    if not prepared or any(
            table(char) for char in prepared for table in PROHIBITED_TABLES):
        return password
    if any(stringprep.in_table_d1(char) for char in prepared) and (
            any(stringprep.in_table_d2(char) for char in prepared)
            or not stringprep.in_table_d1(prepared[0])
            or not stringprep.in_table_d1(prepared[-1])):
        return password
    return prepared


def scram_verifier(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or os.urandom(16)
    salted = hashlib.pbkdf2_hmac(
        'sha256', saslprep(password).encode('utf-8'), salt, SCRAM_ITERATIONS)
    client_key = hmac.new(salted, b'Client Key', hashlib.sha256).digest()
    server_key = hmac.new(salted, b'Server Key', hashlib.sha256).digest()
    parts = [b64encode(value).decode('ascii') for value in (
        salt, hashlib.sha256(client_key).digest(), server_key)]
    return 'SCRAM-SHA-256${0}:{1}${2}:{3}'.format(SCRAM_ITERATIONS, *parts)


def encoded_password(connection: QgsAbstractDatabaseProviderConnection,
                     password: str) -> str:
    if not password:
        return ''
    rows = make_query(connection, 'SHOW server_version_num;')
    if rows and int(rows[0][0]) >= SCRAM_SERVER_VERSION:
        return scram_verifier(password)
    return password


def run_statements(connection: QgsAbstractDatabaseProviderConnection,
                   statements: List[str]) -> bool:
    if not statements:
        return True
    return make_query(connection, '\n'.join(statements)) is not None


def create_role(connection: QgsAbstractDatabaseProviderConnection,
                role: Role, password: str) -> bool:
    return run_statements(connection, create_role_statements(
        role, encoded_password(connection, password)))


def alter_role(connection: QgsAbstractDatabaseProviderConnection,
               old: Role, role: Role, password: str) -> bool:
    return run_statements(connection, alter_role_statements(
        old, role, encoded_password(connection, password)))


def role_dependencies_query(name: str) -> str:
    return f'''
        SELECT coalesce(d.datname, ''), count(*)
        FROM pg_shdepend AS s
        LEFT JOIN pg_database AS d ON d.oid = s.dbid
        WHERE s.refclassid = 'pg_authid'::regclass
          AND s.refobjid = (SELECT oid FROM pg_roles
                            WHERE rolname = {quote_literal(name)})
        GROUP BY 1
        ORDER BY 1;
    '''


def role_dependencies(connection: QgsAbstractDatabaseProviderConnection,
                      name: str) -> Optional[List[Tuple[str, int]]]:
    rows = make_query(connection, role_dependencies_query(name))
    if rows is None:
        return None
    return [(row[0], int(row[1])) for row in rows]


class RolePrivilege:
    def __init__(self, kind: str, schema: str, name: str, grantee: str,
                 owner: bool, privileges: str, creator: str = '') -> None:
        self.kind = kind
        self.schema = schema
        self.name = name
        self.grantee = grantee
        self.owner = owner
        self.privileges = privileges
        self.creator = creator


def role_privileges_query(role: str, with_groups: bool) -> str:
    groups = '''
            UNION
            SELECT g.oid, g.rolname
            FROM pg_auth_members AS m
            JOIN grantees AS s ON s.oid = m.member
            JOIN pg_roles AS g ON g.oid = m.roleid''' if with_groups else ''
    return f'''
        WITH RECURSIVE grantees AS (
            SELECT r.oid, r.rolname
            FROM pg_roles AS r
            WHERE r.rolname = {quote_literal(role)}{groups}
        ), objects AS (
            SELECT 'database' AS kind, 0 AS position, '' AS schema_name,
                   d.datname AS object_name, d.datdba AS owner,
                   d.datacl AS acl, '' AS creator
            FROM pg_database AS d
            WHERE d.datname = current_database()
            UNION ALL
            SELECT 'schema', 1, '', n.nspname, n.nspowner, n.nspacl, ''
            FROM pg_namespace AS n
            WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
            UNION ALL
            SELECT CASE c.relkind WHEN 'v' THEN 'view'
                                  WHEN 'm' THEN 'materialized view'
                                  WHEN 'f' THEN 'foreign table'
                                  WHEN 'S' THEN 'sequence'
                                  ELSE 'table' END,
                   2, n.nspname, c.relname, c.relowner, c.relacl, ''
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
                AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
            UNION ALL
            SELECT 'default', 3, coalesce(n.nspname, ''),
                   CASE a.defaclobjtype WHEN 'r' THEN 'TABLES'
                                        WHEN 'S' THEN 'SEQUENCES'
                                        WHEN 'f' THEN 'FUNCTIONS'
                                        WHEN 'T' THEN 'TYPES'
                                        ELSE 'SCHEMAS' END,
                   0::oid, a.defaclacl, pg_get_userbyid(a.defaclrole)
            FROM pg_default_acl AS a
            LEFT JOIN pg_namespace AS n ON n.oid = a.defaclnamespace
        )
        SELECT o.kind, o.schema_name, o.object_name, g.rolname,
               o.owner = g.oid,
               coalesce((
                   SELECT string_agg(DISTINCT e.privilege_type, ', '
                                     ORDER BY e.privilege_type)
                   FROM aclexplode(o.acl) AS e
                   WHERE e.grantee = g.oid), ''),
               o.creator
        FROM objects AS o
        CROSS JOIN grantees AS g
        WHERE o.owner = g.oid OR EXISTS (
            SELECT 1 FROM aclexplode(o.acl) AS e WHERE e.grantee = g.oid)
        ORDER BY o.position, o.schema_name, o.object_name, g.rolname;
    '''


def role_privileges(connection: QgsAbstractDatabaseProviderConnection,
                    role: str,
                    with_groups: bool) -> Optional[List[RolePrivilege]]:
    rows = make_query(connection, role_privileges_query(role, with_groups))
    if rows is None:
        return None
    return [RolePrivilege(row[0], row[1], row[2], row[3], bool(row[4]),
                          row[5], row[6]) for row in rows]


def revoke_statement(privilege: RolePrivilege) -> str:
    grantee = quote_identifier(privilege.grantee)
    if privilege.kind == 'default':
        scope = f' IN SCHEMA {quote_identifier(privilege.schema)}' \
            if privilege.schema else ''
        return (f'ALTER DEFAULT PRIVILEGES FOR ROLE '
                f'{quote_identifier(privilege.creator)}{scope} '
                f'REVOKE ALL ON {privilege.name} FROM {grantee};')
    if privilege.kind in ('database', 'schema'):
        target = f'{privilege.kind.upper()} ' \
                 f'{quote_identifier(privilege.name)}'
    else:
        keyword = 'SEQUENCE' if privilege.kind == 'sequence' else 'TABLE'
        target = f'{keyword} ' \
                 f'{qualified_name(privilege.schema, privilege.name)}'
    return f'REVOKE ALL ON {target} FROM {grantee};'


def revoke_privileges(connection: QgsAbstractDatabaseProviderConnection,
                      privileges: List[RolePrivilege]) -> bool:
    return run_statements(
        connection, [revoke_statement(privilege) for privilege in privileges])


def release_role_statements(name: str, new_owner: str) -> List[str]:
    return [
        f'REASSIGN OWNED BY {quote_identifier(name)} '
        f'TO {quote_identifier(new_owner)};',
        f'DROP OWNED BY {quote_identifier(name)};']


def release_role(connection: QgsAbstractDatabaseProviderConnection,
                 name: str, new_owner: str) -> bool:
    return run_statements(
        connection, release_role_statements(name, new_owner))


def drop_role(connection: QgsAbstractDatabaseProviderConnection,
              name: str) -> bool:
    return make_query(
        connection, f'DROP ROLE {quote_identifier(name)};') is not None
