# Recipes

Short step lists for things people do most often. Every step is described
in detail in the chapter of its tool.

[Back to the guide](README.md)

## Put a shapefile into the database

1. *Manage databases*: connect, set the database as active, add a schema
   if there is none.
2. *Import vector data*: pick the file in **Vector file**, choose the
   schema, **Import**.
3. The table has a primary key `id` and a spatial index, and the layer is
   in the *Imported vectors* group.

## Load a folder of GeoTIFFs

1. *Import raster data*: in **Raster files** select all files at once.
2. Leave **Tiling** on, 256 x 256, and **Create overviews** on.
3. **Import**. Every file becomes its own table. Failed files are named
   in the message, the rest are loaded.

## Give someone read-only access to a schema

1. *Table registry*: select any table of that schema, **Privileges...**.
2. **Role**: the role that should read.
3. **Scope**: *All tables and views in the schema*, tick *Also tables
   created later in the schema*.
4. Tick `SELECT` only, **Apply**.

## Speed up a slow table

1. *Table registry → Health check...*.
2. Fix what it finds for that table: missing spatial index, dead rows,
   never analyzed.
3. Still slow: paste the query into the *Query editor* and click
   **Explain analyze**.

## Find out what blocks a query

1. *Manage databases → Tools → Sessions and statistics...*.
2. Find the waiting session and read **Blocked by**.
3. Find that PID, look at its query, then **Cancel query** or
   **Terminate session**.

## Copy a table to another database

1. *Table registry*: select the table, *Tools → Copy to another
   database...*.
2. Choose the connection, database, schema and name.
3. **Copy**. The registry is busy until it ends.

## Take a schema away in one file

1. *Table registry*: type the schema name in the filter, click the list
   and press **Ctrl+A**.
2. **Export...** and pick the file.
3. Vectors and plain tables are layers of the `.gpkg`, rasters are
   GeoTIFF files next to it.

## Fix a layer that shows up in the wrong place

The data was imported with a wrong SRID.

1. *Table registry*: select the table, *Tools → Update SRID...*.
2. Choose the system the coordinates are really in.

This changes only the label. To convert the data to another system run
the *Reproject* algorithm instead.

## Buffer only some features

1. Add the table to the project from the *Table registry*.
2. Select the features on the map.
3. *Processing Toolbox → PostGIS Spatial Functions → Vector → Buffer*,
   tick **Selected features only**.

The table needs a primary key. If it has none: *Table registry → Tools →
Add primary key*.

## Slope and statistics per parcel from a DEM

1. *Import raster data*: load the DEM with tiles of 256 x 256.
2. *Raster → Terrain analysis*: **Analysis** = slope.
3. *Raster → Zonal statistics*: the slope raster as input, parcels as
   **Zone layer**.
4. The result is the parcel layer with `_mean`, `_min`, `_max` and the
   rest.

## Turn an algorithm into a view

1. Open a vector algorithm, for example *Vector → Buffer*.
2. **Save result as**: *View*.
3. **Run**.

The view recalculates every time it is read, so it follows changes in the
source table. *Materialized view* keeps the rows and is faster to draw.

* With **Selected features only** the view holds the keys of the selected
  features, so it stays on that selection.
* Raster results are always tables.

## Same style for everyone

1. Add the table to the project and style the layer.
2. *Table registry*: *Tools → Layer styles...*, **Save layer style...**,
   then **Set as default**.
3. Anyone who loads the table gets this style.

## Keep the project next to the data

1. *Projects in database*: choose the schema, **Save current
   project...**.
2. Others open it from the same window or from *Project → Open From →
   PostgreSQL*.
