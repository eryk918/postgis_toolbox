# Manage databases

Choose the server and the database the plugin works on. Also: create,
rename and drop databases and schemas, watch sessions, install
extensions.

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

## Tools → Sessions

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

## Tools → Extensions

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

## Tools → Verify PostGIS

Checks the active database and shows the PostGIS version. **Show
Details...** lists the libraries it was built with (GEOS, PROJ, GDAL).
No PostGIS: install it in *Extensions...*.
