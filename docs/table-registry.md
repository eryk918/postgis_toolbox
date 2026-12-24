# Table registry

Every table, view and raster of the active database in one list. Load,
export, rename, move, copy, drop, fix and grant without writing SQL.

[Back to the guide](README.md)

## The window

Click **Table registry** on the toolbar. Needs an active database.

![Table registry](img/table_registry.png)

* left: the list
* right: **Details** and **Data** of the selected object
* bottom: buttons that act on the selection

The window can stay open while you work in QGIS. It reloads when the
active database changes and closes on disconnect. **Refresh** re-reads
the list.

## The list

| Column | Meaning |
| --- | --- |
| Schema, Name | where the object is and its name |
| Type | Vector, Raster, Table, View, Materialized view or Foreign table |
| Geometry | geometry type, or number of bands for a raster |
| SRID | coordinate system of the geometry or raster |
| Index size | disk space of all indexes of the table |

* click a header to sort; **Index size** sorts by real size
* the filter box matches the schema, the name or `schema.name`
* the combo next to it: vector data, raster data, plain tables or views
* tables from `public` are listed
* not listed: system schemas, `topology`, `tiger`, PostGIS helper tables
  such as `spatial_ref_sys`
* raster overviews are not separate rows, they are in the details of
  their raster

## Details

Select one object.

| Section | Shows |
| --- | --- |
| Comment | comment stored with the object |
| Estimated rows | row count kept by PostgreSQL, as fresh as the last analyze |
| Size on disk, Index size | space used by the table and its indexes |
| Maintenance | last vacuum, last analyze, dead rows |
| Owner, Privileges | owner and what each role can do |
| Styles | layer styles saved in the database for this table |
| Primary key | key columns |
| Geometry columns | column, type, SRID |
| Raster | bands, resolution, block size |
| Overviews | overview tables of a raster |
| Columns | name, type and comment of every column |
| Indexes | index definitions |

**Privileges**, **Styles**, **Columns** and **Indexes** start collapsed.

## Data

First 100 rows of the selected table.

![Data preview](img/table_registry_data.png)

* values are cut to 200 characters
* geometries as text (WKT), rasters and binary columns as a size
* empty values show as grey `NULL`
* rows load only when the tab is open

To filter, sort or edit, add the table to the project.

## The buttons

| Button | Effect |
| --- | --- |
| Add to project | loads the selected objects as layers |
| Export... | saves the object to a file; several objects go into one GeoPackage |
| Rename... | new name for the object |
| Delete | drops the selected objects |
| Privileges... | privileges of the selection |
| Tools | everything else, depends on the type of the object |

The same commands are in the right-click menu of the list.

**Add to project**

* the button, a double-click on the row, or drag the row onto the map or
  the layer tree
* button and double-click: vectors and plain tables go to *Imported
  vectors*, rasters to *Imported rasters*
* a dragged layer goes where it is dropped
* several geometry columns: one layer per column
* no geometry: attribute-only layer

**Export...**

With one object selected it opens the standard QGIS *Save Layer As*
dialog, for vectors or rasters. With several it asks only for a file and
writes them all into one GeoPackage, see *Many tables at once*.
The table does not have to be in the project.

**Rename...** and **Delete**

* overviews of a raster stay attached after a rename and are dropped
  with the raster
* **Delete** asks first and lists what will go. The **Delete** key does
  the same. No undo.

## Many tables at once

Select several rows with **Ctrl** or **Shift**. The details show only how
many are selected.

| Command | With several objects |
| --- | --- |
| Add to project | loads all |
| Export... | all into one `.gpkg` file |
| Delete | drops all after one confirmation |
| Privileges... | same privileges on all |
| Tools → Vacuum and analyze | every table in the selection, views skipped |
| Tools → Move to schema... | all to one schema |

* **Rename...** needs exactly one object.
* **Export...** writes every selected table and view as
  a layer of one file; tables without geometry go in as attribute
  tables. A table with several geometry columns gives one layer per
  column. When two schemas have a table of the same name, the layers are
  named `schema.table`. Rasters do not go into the GeoPackage: each is
  a GeoTIFF next to it, named `<file>_<table>.tif`. An existing file is
  replaced. Views without a key are exported too. When a table has
  its own `fid` column, the feature id of the file is named `fid_2`.
  For a whole schema type its name in the filter and press
  **Ctrl+A**; with an empty filter that is the whole database.
* Bulk operations run in the background, the progress bar shows e.g.
  *(3/12)*.
* Objects that failed are named in the message at the end. The rest are
  done.

## Tools

The menu depends on the object: a view has no *Vacuum*, a raster has no
*Check geometries*.

### Maintenance

| Command | Effect |
| --- | --- |
| Count rows | exact count, added to the details as **Row count** |
| Vacuum and analyze | reclaims space of dead rows, refreshes planner statistics |
| Refresh materialized view | recalculates a materialized view |
| Add primary key | adds a numbered column `id` as the primary key, `pk_id` if `id` is taken |
| Create spatial index | GiST index on every spatial column without one |

QGIS needs a primary key to edit a table. So does *Selected features
only* in the algorithms.

### Move and copy

| Command | Effect |
| --- | --- |
| Move or rename... | changes the schema, the name or both |
| Copy to schema... | copy in this database, suggested name `<name>_copy` |
| Copy to another database... | copy to any database with a QGIS connection |

*Copy to schema* copies data, indexes, constraints and default values.
A view is copied as a plain table with its current rows.

![Copy to another database](img/copy_database.png)

*Copy to another database*: choose **Connection**, **Database**,
**Schema** and **Table name**. **Overwrite table if exists** replaces
a table with the same name, **Create spatial index** builds the index on
the copy. Rasters are copied tile by tile, then indexed and registered on
the other side.

### Definition

| Command | Effect |
| --- | --- |
| Edit comment... | sets or clears the comment |
| Edit columns... | adds, changes and drops columns, tables only |
| Copy CREATE statement | SQL that recreates the object, to the clipboard |
| Layer styles... | styles saved in the database for this table |

### Vector tools

| Command | Effect |
| --- | --- |
| Check geometries | lists invalid geometries in the details, with the reason |
| Update SRID... | changes the SRID recorded for the geometry column |
| Force geometry type | changes the column to one geometry type |

* **Check geometries**: up to 100 rows with their primary key value, plus
  the total count.
* **Update SRID** only changes the label, coordinates stay as they are.
  For a layer imported with a wrong or missing SRID. To convert the data
  use the *Reproject* algorithm.
* **Force geometry type**: single geometries become multi for a `MULTI...`
  type. Any other mismatch, e.g. a line in a column forced to `POLYGON`,
  fails and nothing is changed.
* With several geometry columns these three work on the first one.

### Raster tools

| Command | Effect |
| --- | --- |
| Build overviews | reduced copies of the raster for fast display, up to 1:8, 1:32, 1:256 or 1:2048 |
| Add raster constraints | registers SRID, resolution, block size and bands |
| Retile into a new table | writes the raster again with tiles of 64, 128, 256 or 512 pixels |

* **Build overviews** drops the existing overviews first. The plugin
  asks.
* **Retile** leaves the original. The new table is in the same schema,
  named `<name>_<tile size>`, with an index and constraints.

## Long operations

Counting rows, vacuum, indexes, copies, geometry checks and raster tools
run in the background. The registry shows a progress bar and its buttons
are off; the rest of QGIS works.

*Vacuum* and *Create spatial index* show percentages. The others show
a moving bar, PostgreSQL does not report their progress.

## Edit columns

*Tools → Edit columns...*

![Columns](img/columns.png)

**Add...** and **Edit...** (or a double-click) open a form:

| Field | Meaning |
| --- | --- |
| Name | column name |
| Type | from the list, or any PostgreSQL type, e.g. `numeric(10,2)` |
| Default | a number, a text or an SQL expression such as `now()` |
| Not null | every row must have a value |

* Changing the type converts existing values. If some cannot be
  converted, the server refuses and nothing changes.
* **Not null** fails while the column has empty values.
* Geometry and raster columns: only **Not null** can be changed. SRID
  and geometry type are in the vector tools.
* **Delete** drops the column with its data. A geometry column needs
  a second confirmation. A raster column cannot be dropped, drop the
  table.
* On a refusal the **SQL log** has the statement and the reason.

## Privileges

**Privileges...** shows who can do what with the selected object.

![Privileges](img/privileges.png)

1. **Role**: choose one. `PUBLIC` is everyone.
2. Tick the privileges: `SELECT`, `INSERT`, `UPDATE`, `DELETE`,
   `TRUNCATE`, `REFERENCES`, `TRIGGER`. **All** and **None** set them at
   once.
3. **Apply**. Then choose another role and go on.

**Owner** changes the owner, applied with the privileges. One object
only.

| Scope | Effect |
| --- | --- |
| Only this object | the selected table or view |
| All tables and views in the schema | every table and view of its schema; the role also gets access to the schema |

* **Also tables created later in the schema** (schema scope): future
  tables get the same privileges. Covers tables created by your role.
* A half-ticked box: the role has the privilege on some objects, not all.
  Leave it to keep things as they are, tick to grant on all, clear to
  revoke on all. Shows up with the schema scope and with several objects
  selected.

## Layer styles

*Tools → Layer styles...*: styles kept in the database for a table. The
same ones QGIS saves with *Save Style → In Database*.

![Layer styles](img/styles.png)

**Project layer** lists the project layers that point at this table.
Applying and saving need one of them.

| Button | Effect |
| --- | --- |
| Apply to layer | puts the selected style on the project layer; double-click does the same |
| Save layer style... | stores the current look of the project layer as a new style |
| Set as default | QGIS uses this style when the table is loaded |
| Rename... | new name for the style |
| Delete | removes the style from the database |

## Health check

**Health check...** at the top of the registry checks the whole
database.

![Database health](img/health.png)

| Check | Problem | Fix |
| --- | --- | --- |
| Tables without a primary key | QGIS cannot edit them | adds a primary key |
| Spatial columns without an index | spatial queries read the whole table | creates the index |
| Tables with many dead rows | over 1000 dead rows and more than 20% of the live ones | vacuum and analyze |
| Tables never analyzed | the planner has no statistics | vacuum and analyze |
| Unused indexes | over 1 MB and never used; they take space and slow down writes | – |
| Rasters without constraints | QGIS does not know the SRID, resolution or bands | adds raster constraints |

* **Fix**: selects the table in the registry, runs the tool, repeats the
  check.
* **Show in registry** or a double-click: only selects the table.
* **Run again**: repeats the check.
* Unused indexes have no fix button. The counter starts from zero when
  server statistics are reset, so check before dropping one in the query
  editor.
