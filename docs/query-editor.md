# Query editor and SQL log

The query editor is the SQL window of the QGIS DB Manager with a few
PostGIS additions. The SQL log shows what the plugin itself sent to the
database.

[Back to the guide](README.md)

## Query editor

Click **Query editor** on the toolbar. An active database has to be set
first.

On QGIS 4.4 and newer the editor needs the *DB Manager (community)*
plugin. Install it from *Plugins → Manage and Install Plugins*. Without
it the rest of PostGIS Toolbox works and the editor shows a message.

![Query editor](img/query_editor.png)

What opens:

* the DB Manager window with PostGIS connections only
* the connection of the active database selected in the tree
* a new query tab
* the query builder, ready for the first query. Close it if you want to
  type SQL by hand.

The editor works on the active database, also when it is not the one
saved in the QGIS connection. The tab title shows the connection and the
database. Tabs opened earlier stay on the database they were opened for.

### Writing and running

Type the query and click **Execute**. With a part of the text selected
only that part runs.

Everything else in the window is standard DB Manager: results table, load
as a new layer, saved queries. It behaves the same as in QGIS.

### Added buttons

| Button | Effect |
| --- | --- |
| Explain analyze | runs the query with `EXPLAIN (ANALYZE, BUFFERS)` and shows the plan in the results table |
| Create a view | saves the query as a view, asks for schema and name |
| Create a table | saves the result of the query as a new table, asks for schema and name |

**Explain analyze** really runs the statement. For anything other than
`SELECT`, `WITH`, `VALUES` or `TABLE` the plugin asks first, because an
`UPDATE` or `DELETE` would change the data.

In the plan look for `Seq Scan` on big tables (missing index), the gap
between estimated and actual rows (run *Vacuum and analyze* in the table
registry) and `Buffers: read` (data not in memory).

### Query builder

The **Query Builder** button helps to put a `SELECT` together.

![Query builder](img/query_builder.png)

* **Tables** lists tables as `"schema"."table"`, so the same name in two
  schemas is not a problem.
* Pick columns, add conditions, grouping and order from the lists.
* The function lists insert PostGIS functions into the query.
* The **ℹ️** button next to the functions opens the PostGIS help: choose
  a function and read its page from postgis.net.
* **OK** puts the finished query into the editor.

## SQL log

Click **SQL log** on the toolbar.

![SQL log](img/sql_log.png)

Every statement the plugin tools run is recorded here: database manager,
imports, table registry, sessions, extensions. Each entry has the time,
`OK` or `ERROR`, the duration in milliseconds, the error text from the
server and the SQL.

| Control | Effect |
| --- | --- |
| Errors only | shows only failed statements |
| Refresh | reloads the list |
| Copy | copies what is shown to the clipboard |
| Save to file... | writes it to a `.txt` or `.log` file |
| Clear | empties the log |

The line at the top counts statements and errors.

* The log keeps the last 500 statements and is empty after QGIS restarts.
* Queries typed in the query editor are not recorded here.
* Processing algorithms print their SQL in the **Log** tab of the
  algorithm window.

When a tool says that something failed, open the log, tick **Errors
only** and read what the server answered.
