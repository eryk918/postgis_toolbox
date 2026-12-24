# Processing algorithms

30 algorithms that run inside the database: 18 for vectors, 12 for
rasters. QGIS sends SQL, PostGIS does the work, the result is a new table
or view.

[Back to the guide](README.md)

## Where they are

*Processing → Toolbox → PostGIS Spatial Functions*, groups **Vector** and
**Raster**.

![PostGIS algorithms in the Processing Toolbox](img/processing_toolbox.png)

## Rules for all of them

* They work on the active database. There is no connection to choose.
  Without an active database the algorithm does not open.
* Input layers have to be PostGIS layers of that database. The layer lists
  show only those. Add tables to the project from the table registry.
* The result is a new table, for vector results also a view or a
  materialized view. A layer made from it goes to the *Processing results*
  group.
* Distances, sizes and tolerances are in the units of the layer coordinate
  system: metres for most projected systems, degrees for geographic ones.

![Buffer algorithm](img/algorithm_buffer.png)

Parameters that repeat:

| Parameter | Effect |
| --- | --- |
| Selected features only | uses only the features selected in the input layer; the layer needs a primary key |
| Choose columns from input layer | columns copied to the result, empty means all |
| Output schema | schema of the active database for the result |
| Output table name | name of the new table or view |
| Save result as | vector results only: *Table*, *View* or *Materialized view* |
| Overwrite table or view if exists | drops a table or view with the same name first, otherwise the algorithm stops |
| Add result layer to the project | loads the result when the algorithm ends |
| Create raster overviews | raster results only: builds overviews for the new raster |

Also:

* A filter set on an input layer (*Layer → Filter...*) is respected, for
  vectors and rasters.
* The **Log** tab prints every SQL statement before it runs. Copy it to
  the query editor to change it.
* The panel on the right describes the algorithm. **Help** opens the page
  of the PostGIS function on postgis.net.
* Batch mode and the model designer work. There the layer lists are not
  filtered, so a wrong layer is reported when the algorithm starts.

Views:

* A **View** stores only the query. It is calculated again on every read,
  so it follows the source table and is slower to draw. No index.
* A **Materialized view** stores the rows, with a spatial index. Update it
  with `REFRESH MATERIALIZED VIEW`.
* Both get a `row_id` column with the row number, QGIS uses it as the key.
* With **Selected features only** the keys of the selected features are
  written into the view, so it stays on that selection. The same goes for
  a layer filter.
* A view depends on its source table. The table cannot be dropped without
  dropping the view.
* **Generate points** as a view gives other points on every read. Use a
  table or a materialized view.

## Vector

| Algorithm | What it does | PostGIS |
| --- | --- | --- |
| Aggregate | merges features with the same value in a column into one; other columns keep the distinct values as text | `ST_Union` |
| Buffer | polygon around every feature | `ST_Buffer` |
| Centroids | one point per feature: centroid, or point on surface that always lies on the feature | `ST_Centroid`, `ST_PointOnSurface` |
| Clip | cuts features to the shape of another layer | `ST_Intersection` |
| Cluster (DBSCAN) | adds `cluster_id` to features lying close together | `ST_ClusterDBSCAN` |
| Cluster (K-means) | splits features into a given number of clusters, numbered in `cluster_id` | `ST_ClusterKMeans` |
| Difference | removes from features the area covered by another layer | `ST_Difference` |
| Dissolve | merges all features, or features with the same value, into one geometry; other columns are dropped | `ST_Union` |
| Generate points | random points inside polygons | `ST_GeneratePoints` |
| Generate polygon from points | concave hull around points | `ST_ConcaveHull` |
| Intersection | common parts of features of two layers | `ST_Intersection` |
| Merge | several layers into one table | `UNION` |
| Nearest Neighbor | nearest points of another layer for every feature, with distance | `<->` |
| Repair geometry | fixes invalid geometries | `ST_MakeValid`, `ST_Buffer` |
| Reproject | transforms geometries to another coordinate system | `ST_Transform` |
| Simplify | removes vertices | `ST_SimplifyPreserveTopology`, `ST_Simplify` |
| Smooth | rounds the corners of lines and polygons | `ST_ChaikinSmoothing` |
| Voronoi polygons | polygon around every point covering the area closest to it | `ST_VoronoiPolygons` |

Notes:

* **Clip**: *Spatial relation* decides which pairs are cut. *Intersects*
  takes everything that shares any space with the second layer, also
  lines crossing a polygon. *Contains or overlaps* is stricter and skips
  those lines.
* **Cluster**: *Maximum distance between cluster members* and *Minimum
  cluster size*. Features outside any cluster get an empty `cluster_id`.
* **Cluster (K-means)**: you give the *Number of clusters*, every
  feature lands in one. Use DBSCAN when the number is not known and
  outliers should stay outside.
* **Difference**, **Merge**: a layer in another coordinate system is
  transformed to the system of the first one.
* **Intersection**: tick *Transform mask layer to the input layer
  coordinate system* when the two differ, otherwise the database reports
  an error.
* **Generate points**: polygons of the layer are merged first, so the
  number of points is for the whole layer. By default every point is
  a separate feature.
* **Generate polygon from points**: *Concavity ratio* from 0 (tightest
  shape) to 1 (convex hull).
* **Merge**: layers need the same geometry type. Columns are matched by
  name; a column missing in one layer stays empty. Identical rows are
  written once.
* **Nearest Neighbor**: the feature is written once per neighbor found,
  with `distance` and `neighbor_id`. *Maximum distance* 0 means no limit.
* **Repair geometry**: `ST_MakeValid` keeps all vertices. The buffer
  method is for polygons only.
* **Reproject**: creates a new table. To only correct a wrong SRID label
  use *Update SRID* in the table registry.
* **Smooth**: every iteration doubles the number of vertices, 1 to 5.
  The shape shrinks a little at corners. *Keep polygon start points*
  leaves the first vertex of every ring in place.
* **Voronoi polygons**: the result has only an `id` column.

## Raster

| Algorithm | What it does | PostGIS |
| --- | --- | --- |
| Clip | clips a raster to a mask layer | `ST_Clip` |
| Map algebra | new pixel values from an expression | `ST_MapAlgebra` |
| Merge tiles | all tiles into one raster in one row | `ST_Union` |
| Raster to polygons | polygons from neighboring pixels with the same value | `ST_DumpAsPolygons` |
| Reclassify | replaces ranges of pixel values with new values | `ST_Reclass` |
| Reproject | transforms a raster to another coordinate system | `ST_Transform` |
| Resample | changes the pixel size | `ST_Rescale` |
| Sample raster values | raster value at every point of a point layer | `ST_Value` |
| Summary | min, max, range, sum, mean and standard deviation of a band, as an HTML report | `ST_SummaryStats` |
| Terrain analysis | slope, aspect or hillshade from an elevation raster | `ST_Slope`, `ST_Aspect`, `ST_HillShade` |
| Tiles | splits a raster into tiles of a given size in pixels | `ST_Tile` |
| Zonal statistics | raster statistics inside polygons | `ST_SummaryStatsAgg` |

Notes:

* **Clip**: the mask can be any layer of the project, also one that is
  not in the database. A vector mask is merged into one shape, for
  a raster mask its extent is used.
* **Map algebra**: in the *Expression* `[rast]` is the pixel value,
  `[rast.x]` and `[rast.y]` its column and row in the tile. SQL
  operators and functions work, e.g. `[rast] * 0.3048` or
  `CASE WHEN [rast] > 100 THEN 1 ELSE 0 END`. Nodata pixels stay nodata
  unless *Value for nodata pixels* is set. One band in the result.
* **Merge tiles**: needs a lot of server memory and time on big rasters.
* **Raster to polygons**: the value goes to the `value` column. Polygons
  are made per tile, so they are split at tile edges.
* **Reclassify**: classes as `old range:new value`, separated with
  commas: `[0-100]:1, (100-500]:2`. A square bracket includes the end
  of the range, a round one does not. A new value can be a range too,
  the old one is then stretched over it. Pixels outside every class get
  the *Nodata value*. One band in the result.
* **Resample**: *Spatial resolution* is the new pixel size in the units
  of the raster.
* **Sample raster values**: points outside the raster or on nodata get
  `NULL`. The result keeps the coordinate system of the points.
* **Summary**: the only one without a table, the result is a file.
* **Terrain analysis**: *Slope units* apply to slope only, *azimuth* and
  *sun altitude* to hillshade only. Tiles are computed with their
  neighbors, so there are no seams. The result is a 32-bit float raster.
* **Zonal statistics**: the result is the zone layer with `_count`,
  `_sum`, `_mean`, `_stddev`, `_min` and `_max`. Zones outside the raster
  get empty values.
