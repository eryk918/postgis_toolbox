# Importing vectors and rasters

Two tools that load data into the active database: one for vector layers,
one for rasters. Both take layers from the project or files from disk.

[Back to the guide](README.md)

## Common parts

Both windows have the same top and bottom.

* **Connection parameters** shows the active database. **Change...** opens
  the database manager, so you can switch without closing the import.
* **Destination schema** lists the schemas of the active database, without
  `public`. Create the schema in the database manager first.
* **Destination table name** is filled in from the layer name, lower case.
  With one layer you can change it. With several it is locked and every
  layer gets a table named after itself.
* **Import** starts the job and closes the window.

The import runs in the background. The QGIS message bar shows the progress
and a cancel button. You can start another import before the first one
ends.

The schema and the options are remembered for next time.

## Vectors

Click **Import vector data**.

![Import vector dialog](img/import_vector_options.png)

### Input

* **Vector layer**: tick one or more layers of the project. Any vector
  layer works, also memory layers, WFS and delimited text. Unsaved edits
  are imported too.
* **Vector file**: pick a file that is not in the project. Supported:
  `shp`, `dbf`, `gpkg`, `xml`. A GeoPackage with many layers adds all of
  them to the list, ticked.

### Options

| Option | Default | Effect |
| --- | --- | --- |
| Add layer to project | on | loads the new table when the import ends |
| Overwrite table if exists | on | replaces a table with the same name, otherwise the import fails |
| Create spatial index | on | GiST index on the geometry column |
| Drop string length | off | text columns without a length limit |
| Force single part geometry | off | `Polygon` instead of `MultiPolygon` and so on |
| Lower case column names | on | column names in lower case |

### Result

* one table per layer, in the chosen schema
* geometry column `geom`, primary key `id`
* CRS of the source layer, text in UTF-8
* a layer without geometry becomes a plain table
* loaded layers go to the *Imported vectors* group

If the import fails, the message bar says so and the reason is in
*View → Panels → Log Messages*.

## Rasters

Click **Import raster data**. The database needs the `postgis_raster`
extension.

![Import raster dialog](img/import_raster.png)

### Input

* **Raster layers**: tick one or more raster layers of the project. Only
  layers read from files are listed, no WMS.
* **Raster files**: pick one or many `tif` / `tiff` files at once.

A raster without a coordinate system makes the plugin ask for one. The
answer is used for every such raster in this import.

### Options

| Option | Default | Effect |
| --- | --- | --- |
| Tiling | on | cuts the raster into tiles of the given size |
| Tile size | 256 x 256 | presets from 64 x 64 to 2048 x 2048, or **Custom** width and height |
| Compress tiles | on | LZW before sending to the server, less data over the network |
| Create overviews | on | reduced copies for fast display, levels 2 to 2048 |
| Overwrite table if exists | off | drops a table with the same name first, otherwise the import fails |
| Add raster to project | on | loads the raster when the import ends |

Files of 100 MB and more are always tiled; the switch cannot be turned
off for them.

Small tiles (64 to 256) are better for analysis in the database, big ones
for display only.

### Result

* one table per raster: `rid` as primary key, `rast` with the tiles
* spatial index and raster constraints
* overviews as separate tables, visible in the table registry under the
  raster
* loaded rasters go to the *Imported rasters* group; a 4-band 8-bit
  raster gets band 4 as transparency

With many files each one is imported on its own. If some fail, the rest
stay and the message names the failed ones. A cancelled or failed raster
leaves no half-filled table behind.
