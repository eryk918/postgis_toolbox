# Manage databases

Choose the server and the database the plugin works on. Also: create,
rename and drop databases and schemas, watch sessions, find slow
queries, read server settings, manage roles,
install extensions.

[Back to the guide](README.md)

## The window

Click **Manage databases** on the toolbar.

![Database manager](img/db_manager.png)

* **Server connections**: pick a connection and read the server
* **Database objects**: databases, schemas and tables of that server
* bottom row: the active database, **Tools**, **Disconnect**

## Server connections

The list has every PostgreSQL connection saved in QGIS.

| Button | Effect |
| --- | --- |
| Connect | reads databases, schemas and tables of the server |
| Last used | connects to the database used last time and sets it as active |
| Add... | standard QGIS dialog for a new PostgreSQL connection |
| Edit... | the same dialog for the selected connection |
| Remove | deletes the connection from QGIS, after a confirmation |

* **Remove** deletes the connection for all of QGIS. The server and the
  data are not touched.
* After **Connect** the line below shows the PostgreSQL version and the
  number of databases.
* A missing password is asked once per server, not once per database.
* Connections through a service from `pg_service.conf` work the same.

## Database objects

A tree of databases, schemas and tables (tables, views, foreign tables).

* hover over a database: approximate size and installed extensions
* the filter box matches databases, schemas and tables
* `public`, `topology` and system schemas are not listed; tables from
  `public` are in the table registry
* the tree is read-only; tables are managed in the table registry

The server, the tree and the filter are remembered until QGIS closes, so
the window opens at once. Changes made elsewhere do not show up on their
own: click **Connect** to re-read.

## Active database

Select a database, or anything inside it, and click **Set as active**.

The label at the bottom and on the toolbar shows `host:port, database`.
Imports, table registry, query editor, projects and algorithms work on
this database.

* **Disconnect** clears the active database. Same as the toolbar button.
* **Last used** reconnects to the previous one.
* **Ctrl** + click on *Manage databases* on the toolbar does the same
  without opening the window.

## Add, edit, remove

The buttons under the tree act on what is selected.

| Selected | Add... | Edit... | Remove |
| --- | --- | --- | --- |
| nothing | new database | – | – |
| database | new schema in it | rename the database | drop the database |
| schema | new schema in the same database | rename the schema | drop the schema |
| table | new schema in the same database | – | – |

* Right-click in the tree clears the selection.
* Names: letters, digits, underscores. A name already in use is refused.
* A new database gets `postgis` and, if the server has it,
  `postgis_raster`.
* Renaming or dropping a database disconnects everyone from it. The
  plugin asks first.
* Dropping a schema drops all its tables. No undo.
* After a change to a schema its database becomes the active one. So
  does a new or renamed database. Dropping a database clears the active
  database.
* Needed rights: `CREATEDB` to create a database, ownership to rename or
  drop.

## Tools → Sessions and statistics

Who is connected to the server and what they run. Uses the server
connected in the manager, or the server of the active database.

![Sessions and locks](img/sessions.png)

One row per client connection, without PostgreSQL background processes.

| Column | Meaning |
| --- | --- |
| PID | process number of the session |
| User, Database | who and where |
| Application | program that opened the session; yours has *(this QGIS)* |
| Client | host name or address |
| State | `active`, `idle`, `idle in transaction` and so on |
| Duration | how long the query runs, or how long the session is in this state |
| Waiting on | what the session waits for, e.g. a lock |
| Blocked by | PIDs of the sessions holding that lock |
| Query | start of the last query; the full text is below the table |

| Control | Effect |
| --- | --- |
| Hide idle sessions | hides idle sessions, except blocked ones |
| Refresh every | reloads on its own every 1 to 300 seconds |
| Refresh | reloads now |
| Cancel query | stops the running query, the session stays |
| Terminate session | disconnects the session and rolls back its transaction |

* The line above the table counts all, active and blocked sessions.
* The interval and the auto refresh switch are remembered.
* A hanging query: **Blocked by** has the PID of the session to look at.
* Your own session cannot be cancelled or terminated here.
* For other sessions you need to be a superuser, a member of
  `pg_signal_backend` or the same role.

## Tools → Sessions → Activity

The **Activity** tab draws what the server has been doing since the
window was opened.

![Activity charts](img/sessions_activity.png)

| Chart | Lines |
| --- | --- |
| Sessions | active, idle, idle in transaction, waiting |
| Transactions per second | committed, rolled back |
| Blocks per second | from disk, from cache |
| Rows read per second | scanned, fetched |
| Rows written per second | inserted, updated, deleted |
| Temporary files | bytes written per second |

* **Scope**: whole server or one database.
* One point per refresh. With auto refresh off the charts stand still.
* History: last 120 refreshes, 10 minutes at 5 seconds. Starts from zero
  when the window opens or the server changes.
* Rows, blocks and temporary files are reported by PostgreSQL when
  a transaction ends, so a long query shows up after it finishes.
* Many blocks from disk: the data does not fit in memory. Temporary
  files: sorts or joins that did not fit in `work_mem`.

## Tools → Sessions → Query statistics

The third tab of the sessions window: which queries cost the server
the most. Reads `pg_stat_statements` in the database selected in the
tree, or the active one; its name is under the table.

![Query statistics](img/statements.png)

One row per kind of query (constants are replaced with `$1`), the 200
with the longest total time.

| Column | Meaning |
| --- | --- |
| Query | start of the query; the full text is below the table |
| Calls | how many times it ran |
| Total time | time spent in all calls together |
| Mean time, Max time | per call |
| Rows | rows returned or changed, in all calls |
| Cache hits | share of blocks found in memory instead of read from disk |
| Temporary blocks | blocks written to temporary files, a sign of a small `work_mem` |
| Database, User | where and who |

| Control | Effect |
| --- | --- |
| filter box | searches the query text, database and user |
| This database only | off: queries of every database of the server |
| Refresh | reads the statistics again; they do not refresh on their own |
| Reset statistics | clears them for the whole server, after a confirmation |

* Click a column header to sort: by **Total time** for the heaviest
  queries, by **Mean time** for the slow ones.
* The tab stays empty until the server collects the statistics: add
  `pg_stat_statements` to `shared_preload_libraries` in
  `postgresql.conf`, restart the server, then install the extension in
  **Extensions and settings**. The tab says which of the two is missing.
* Without the `pg_read_all_stats` role you see the text of your own
  queries only.

## Tools → Roles

Users and groups of the server; in PostgreSQL both are roles. Uses the
server connected in the manager, or the server of the active database.

![Roles](img/roles.png)

One row per role, without the built-in `pg_*` ones. The role of your
connection is in bold.

| Column | Meaning |
| --- | --- |
| Name | name of the role |
| Login | the role can log in, so it is a user and not only a group |
| Superuser, Create databases, Create roles | rights on the whole server |
| Connection limit | sessions allowed at once; empty means no limit |
| Password valid until | when the password stops working; empty means never |
| Member of | groups the role belongs to |
| Comment | description stored on the server |

| Control | Effect |
| --- | --- |
| filter box | searches names, groups and comments |
| Login roles only | hides roles that cannot log in |
| Add | new role: name, password, attributes, groups |
| Edit | the same dialog for the selected role; double click works too |
| Remove | removes the role, after a confirmation |
| Privileges | what the selected role can access, see below |

* A group is a role without **Can log in**. Check it under **Member of**
  in another role and that role gets its privileges.
* Editing: an empty password keeps the current one. Clearing **Password
  valid until** removes the expiry date.
* Your own role cannot be renamed or removed. After changing its
  password, update the password saved in the QGIS connection.
* A role that owns objects or has privileges cannot be removed as it is.
  The plugin lists the databases where it has them and asks for a new
  owner: that role gets every object, the privileges are revoked and the
  role is removed. This cannot be undone.
* The password goes to the server already hashed (SCRAM-SHA-256) and the
  **SQL log** shows `PASSWORD '***'`.
* Needed rights: `CREATEROLE` or a superuser. Only a superuser can create
  or change another superuser.
* On failure the **SQL log** has the statement and the answer of the
  server.

### Privileges of a role

**Privileges** answers "what can this role access": everything granted to
the role in one database, and what it owns there.

![Privileges of a role](img/role_privileges.png)

| Column | Meaning |
| --- | --- |
| Type | database, schema, table, view, sequence or default privileges |
| Schema, Object | where it is |
| Granted to | the role itself, or the group it got the privilege through |
| Privileges | `SELECT`, `USAGE` and so on; *owner* for objects of the role |

| Control | Effect |
| --- | --- |
| Database | privileges are kept per database, pick the one to read |
| filter box | searches all columns |
| With privileges of its groups | adds what the role gets as a member of other roles |
| Revoke | takes away everything granted on the selected rows, after a confirmation |

* Default privileges are the ones future objects get (*New tables
  of ...*): the role named there creates the objects.
* Rows with *owner* cannot be revoked. Change the owner in the table
  registry, or hand over everything when removing the role.
* **Revoke** on a row granted to a group takes the privilege away from
  the group, so from all its members.
* Privileges granted to everybody (`PUBLIC`) are not listed.

## Tools → Extensions and settings

Extensions available on the server and installed in one database: the one
selected in the tree, or the active one. Its name is at the top.

![Extensions](img/extensions.png)

Installed ones come first. **Installed** is the version in this database,
**Available** the version the server offers.

| Control | Effect |
| --- | --- |
| filter box | searches names and descriptions |
| Installed only | hides the rest |
| Install | installs the extension with the ones it requires |
| Update | moves it to the available version; active when the versions differ |
| Remove | removes it from this database, after a confirmation |

* **Remove** fails while tables, columns or views depend on the
  extension. Data is not dropped along the way.
* Most extensions need a superuser to install.
* On failure the **SQL log** has the statement and the answer of the
  server.
* After a PostGIS upgrade on the server: **Update** `postgis` and
  `postgis_raster` in every database that uses them.

### Server settings

The second tab of the same window: the configuration of the server,
read-only, as this database sees it.

![Server settings](img/server_settings.png)

| Column | Meaning |
| --- | --- |
| Name | name of the setting |
| Value | current value; *(restart pending)* when a change waits for a restart |
| Default | value the server starts with when nothing sets it |
| Source | where the value comes from: default, configuration file, database, session |
| Category, Description | from the server |

| Control | Effect |
| --- | --- |
| filter box | searches all columns |
| Changed only | leaves the settings set by something other than the default, in bold |

* Changing a setting is not possible here: edit `postgresql.conf` or use
  `ALTER SYSTEM` in the query editor.

## Tools → Verify PostGIS

Checks the active database and shows the PostGIS version. **Show
Details...** lists the libraries it was built with (GEOS, PROJ, GDAL).
No PostGIS: install it in *Extensions and settings...*.
