# Projects in the database

QGIS can keep a project in PostgreSQL instead of a `.qgz` file. This tool
lists the projects stored in the active database and opens, saves and
deletes them.

[Back to the guide](README.md)

## The window

Click **Projects in database** on the toolbar. An active database has to
be set first.

![Projects in database](img/projects.png)

* **Schema**: where to look. Schemas that already hold projects come
  first. The last choice is remembered.
* The list shows the name and the last modification time of every project
  in that schema. Click a header to sort.
* **Refresh** re-reads the schemas and the list.

The window stays open while you work. It reloads when you switch the
active database and closes when you disconnect.

## Open

Select a project and click **Open**, or double-click it.

If the current project has unsaved changes, the plugin asks before
replacing it.

## Save

**Save current project...** stores the project that is open in QGIS.

1. Choose the **Schema**.
2. Click **Save current project...**.
3. Type the name. The project title or the file name is suggested.

A project with the same name is overwritten after a confirmation.

The first save in a schema creates the `qgis_projects` table there. Your
role needs the right to create tables in that schema.

After saving, QGIS treats the project as a database project: *Project →
Save* writes back to the database.

## Delete

Select a project and click **Delete**. Only the stored project goes, the
tables its layers use are not touched.

## Same thing as in QGIS

These are the same projects as in *Project → Open From → PostgreSQL* and
*Project → Save To → PostgreSQL*. What you save here opens there and the
other way round.

Layers of files on your disk stay on your disk. Someone else who opens the
project from the database sees only the layers they can reach, so keep the
data in the database too.
