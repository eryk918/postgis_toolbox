# PostGIS Toolbox user guide

PostGIS Toolbox is a QGIS plugin for working with PostGIS: databases and
schemas, vector and raster import, table management, a query editor and
30 Processing algorithms that run inside the database.

The guide goes through it one tool at a time. Every chapter shows the
window and says what each option does.

## What you need

* QGIS 3.34.9 or newer, QGIS 4 included
* a PostgreSQL server with PostGIS and a login to it; raster tools also
  need the `postgis_raster` extension
* PostGIS Toolbox installed from *Plugins → Manage and Install Plugins*
* QGIS 4.4 or newer: the *DB Manager (community)* plugin for the query
  editor

## How the plugin works

Three things to know before the first click.

* **Active database.** You choose one database in *Manage databases* and
  every tool works on it. Its name is on the toolbar.
* **The work is done by the server.** The plugin sends SQL, PostGIS
  computes, results are saved as tables. Data is not downloaded to QGIS
  for processing.
* **The SQL is visible.** The SQL log and the Log tab of the algorithms
  show the statements that were run, so you can check them and reuse them.

## Where to start

New to the plugin: do the [Quick start](quick-start.md) first, it takes
about ten minutes. Then read the chapter of
the tool you need.

New to PostGIS as well: after the quick start read chapters 2, 3 and 4 in
order. Databases, schemas, primary keys, spatial indexes and SRIDs come
up there as you use them.

Looking for one thing: try [Recipes](recipes.md). Something does not
work: [Troubleshooting](troubleshooting.md).

## Chapters

1. [Quick start](quick-start.md): connect, import a layer, run the first
   algorithm
2. [Manage databases](database-manager.md): servers, databases and
   schemas, sessions and activity charts, query statistics, server
   settings, roles, extensions
3. [Importing vectors and rasters](import.md): layers and files, options,
   what lands in the database
4. [Table registry](table-registry.md): browse, load, export, maintain,
   privileges, styles, health check
5. [Projects in the database](projects.md): open, save and delete QGIS
   projects stored in PostgreSQL
6. [Query editor and SQL log](query-editor.md): SQL window, explain
   analyze, query builder, what the plugin sent to the database
7. [Processing algorithms](algorithms.md): rules for all of them, 16
   vector and 10 raster algorithms
8. [Recipes](recipes.md): step lists for common tasks
9. [Troubleshooting](troubleshooting.md): messages, what they mean, what
   to do

## Help

Bugs and ideas:
[github.com/eryk918/postgis_toolbox/issues](https://github.com/eryk918/postgis_toolbox/issues)
