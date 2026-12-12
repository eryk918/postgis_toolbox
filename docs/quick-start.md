# Quick start

From a fresh install to a first result: connect to a server, pick
a database, import a layer, run a buffer in PostGIS. About ten minutes.

[Back to the guide](README.md)

## The toolbar

After the plugin is enabled, QGIS gets a new toolbar. The same commands
are in *Database → PostGIS Toolbox*.

![PostGIS Toolbox toolbar](img/toolbar.png)

| Button | Opens |
| --- | --- |
| Manage databases | server connections, databases and schemas |
| Import vector data | import of vector layers and files |
| Import raster data | import of rasters, with tiles and overviews |
| Table registry | every table, view and raster of the active database |
| Query editor | SQL window with PostGIS help |
| Projects in database | QGIS projects stored in PostgreSQL |
| SQL log | every statement the plugin has run |
| Active database | label with the database the plugin works on |
| Disconnect from database | clears the active database |

Everything except *Manage databases* needs an **active database**, so
start there.

## 1. Connect and pick a database

Click **Manage databases**.

![Database manager](img/db_manager.png)

1. **Server connections**: choose a saved PostgreSQL connection. No
   connections yet? **Add...** opens the standard QGIS dialog.
2. **Connect**. The tree fills with databases, schemas and tables.
3. Select a database, **Set as active**.

The label at the bottom and on the toolbar now shows
`host:port, database`. Close the window.

Not sure the database has PostGIS? *Tools → Verify PostGIS*.

## 2. Import a layer

Open any vector layer in QGIS, then click **Import vector data**.

![Import vector dialog](img/import_vector.png)

1. **Vector layer**: tick the layer.
2. **Destination schema**: choose one. The table name is filled in from
   the layer name.
3. **Import**.

The import runs in the background, with progress on the QGIS message bar.
When it ends, the new PostGIS layer is in the *Imported vectors* group.

## 3. See what is in the database

Click **Table registry**.

![Table registry](img/table_registry.png)

The imported table is on the list. Select it: **Details** shows size,
columns, keys and indexes, **Data** shows the first 100 rows.

## 4. Run an algorithm in the database

*Processing → Toolbox → PostGIS Spatial Functions → Vector → Buffer*.

![Buffer algorithm](img/algorithm_buffer.png)

1. **Input layer**: the layer from step 2.
2. **Buffer size**: distance in the units of the layer.
3. **Output schema** and **Output table name**.
4. **Run**.

The result is a new table, loaded into the *Processing results* group.
QGIS sent one SQL statement and PostGIS did the work. The statement is in
the **Log** tab.

## Next

* [Manage databases](database-manager.md): sessions, activity charts,
  extensions
* [Importing vectors and rasters](import.md): all options
* [Table registry](table-registry.md): maintenance, privileges, styles,
  health check
* [Processing algorithms](algorithms.md): all 26
* [Recipes](recipes.md): step lists for common tasks
