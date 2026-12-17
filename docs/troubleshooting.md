# Troubleshooting

[Back to the guide](README.md)

## Where to look first

* **SQL log** on the toolbar: every statement the plugin ran, with the
  answer of the server. Tick **Errors only**.
* *View → Panels → Log Messages*, tab **PostGIS Toolbox**: errors of
  imports and connections.
* **Log** tab of the algorithm window: SQL and errors of Processing
  algorithms.

## Connecting

**"Failed to connect."**
Open the connection with **Edit...** and use *Test Connection* there. If
QGIS cannot connect, the plugin cannot either.

**"Selection failed - db user permission error."**
The role cannot connect to that database. Ask the administrator for
`CONNECT`.

**The password is asked again.**
It is asked once per server in a QGIS session. To stop it, save
the password in the connection or use a QGIS authentication config.

**"No connection to a PostGIS database."**
No active database. *Manage databases*, select one, **Set as active**. Or
Ctrl + click the button to reconnect to the last one.

**The tree does not show a new table or schema.**
The tree is remembered until QGIS closes. Click **Connect** again.

**`public` is missing in the tree or in the destination schema list.**
On purpose. The database manager and the imports skip `public`. The table
registry shows it and can move tables into it.

## Importing

**"An error occurred while importing the vector."**
The reason is in the Log Messages panel. Usual ones: the table exists and
**Overwrite table if exists** is off, no right to create tables in the
schema, a broken source file.

**The imported layer is in the wrong place on the map.**
The source had a wrong or missing coordinate system. *Table registry →
Tools → Update SRID...*.

**"An error occurred while importing the raster."**
Check that the database has `postgis_raster` (*Manage databases → Tools →
Extensions...*) and that the table does not exist already.

**Tiling cannot be turned off.**
The file is 100 MB or more. Such rasters are always tiled.

**The plugin asks for a coordinate system.**
The raster has none. Choose the right one; it is used for all rasters
without one in this import.

## Table registry

**A table is missing.**
Click **Refresh**. Check the type filter and the search box. System
schemas, `topology`, `tiger` and raster overviews are not listed.

**The buttons are greyed out.**
An operation is running, see the progress bar at the bottom. Or nothing is
selected. **Export...** and **Rename...** need exactly one object.

**An operation failed without details.**
Open the **SQL log**. The usual reason is a missing privilege or
ownership: most changes need the owner of the table.

**Update SRID did not move the data.**
It only changes the label. Use the *Reproject* algorithm to convert.

**Force geometry type failed.**
Some rows do not fit the type. Nothing was changed. Check what is in the
column with *Check geometries* or in the **Data** tab.

**Layer styles: Apply and Save are greyed out.**
The table has to be in the project. Add it and open the window again.

## Algorithms

**"Set an active database in PostGIS Toolbox first."**
The algorithms need an active database.

**The layer list is empty.**
Only PostGIS layers of the active database are listed. Add the table to
the project from the table registry.

**"Layer ... is not a PostGIS layer"** or **"is not stored in the active
database"**
The message says where the layer comes from. Import it first, or switch
the active database.

**"Layer ... has no primary key, so its selection cannot be used."**
*Table registry → Tools → Add primary key*, then reload the layer.

**"Table or view ... already exists."**
Tick **Overwrite table or view if exists** or change the name.

**The buffer is huge or tiny.**
The size is in layer units. In a geographic system that is degrees.
Reproject the layer to a metric system first.

**The algorithm is slow.**
Run the health check: a missing spatial index on the input is the usual
reason. For rasters, tiles of 256 x 256 or smaller help a lot.

## Query editor

**"The query editor needs the DB Manager (community) plugin..."**
QGIS 4.4 and newer do not ship DB Manager. Install *DB Manager
(community)* from the plugin manager.

**Explain analyze asks for confirmation.**
The statement is not a `SELECT`. `EXPLAIN ANALYZE` really runs it.

## Sessions and extensions

**The charts do not move.**
Auto refresh is off. Tick **Refresh every**.

**A long query is not on the charts.**
PostgreSQL reports rows and blocks when the transaction ends. Watch it on
the **Sessions** tab.

**Cancel or Terminate does nothing.**
You need to be a superuser, a member of `pg_signal_backend` or the same
role as the session.

**An extension cannot be installed or removed.**
Installing usually needs a superuser. Removing fails while other objects
depend on the extension. The SQL log has the exact answer.

## Reporting a bug

[github.com/eryk918/postgis_toolbox/issues](https://github.com/eryk918/postgis_toolbox/issues)

Add the QGIS version, the PostgreSQL and PostGIS versions (*Manage
databases → Tools → Verify PostGIS*), what you clicked and the SQL log
saved to a file.
