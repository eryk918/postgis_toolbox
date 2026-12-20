# -*- coding: utf-8 -*-

import inspect
import os
import sys
from typing import Optional

from qgis.PyQt.QtCore import QSettings, QCoreApplication, QTranslator
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QLabel, QWidget
from qgis.core import QgsApplication, Qgis
from qgis.utils import iface

from .DBManager.DBManager import DBManager
from .ImportRaster.ImportRaster import ImportRaster
from .ImportVector.ImportVector import ImportVector
from .Projects.Projects import Projects
from .SqlLog.SqlLog import SqlLog
from .TableRegistry.TableRegistry import TableRegistry
from .postgis_toolbox_provider import PostGISToolboxProvider
from .utils import tr, plugin_dir, get_active_db_info, plugin_name, \
    show_error, show_warning, database_name, save_setting, read_setting, Qt, \
    get_connection_names, create_connection, connection_for_database, \
    check_connection, get_schema_names, connection_uri

cmd_folder = os.path.split(inspect.getfile(inspect.currentframe()))[0]

if cmd_folder not in sys.path:
    sys.path.insert(0, cmd_folder)


class PostGISToolboxPlugin(object):
    def __init__(self):
        self.db = None
        self.connection_name = None
        self.db_manager = None
        self.schema_names = []
        self.actions = []
        self.iface = iface
        self.provider = None
        self.plugin_dir = plugin_dir
        self.canvas = iface.mapCanvas()
        self._install_translator()
        self.menu = tr('&PostGIS Toolbox')
        self.toolbar = self.iface.addToolBar(plugin_name)
        self.toolbar.setObjectName(plugin_name)
        self.db_manager_plugin = None
        self.table_registry = TableRegistry(self)
        self.db_projects = Projects(self)
        self.sql_log = SqlLog(self)

    def initGui(self):
        self._initProcessing()
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'manage_dbs.svg'),
            text=tr('Manage databases'),
            callback=self.open_db_manager,
            parent=self.iface.mainWindow()
        ).setToolTip(tr(
            'Manage databases\n'
            'Ctrl+click connects to the last used database'))
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'import_vector_layer.svg'),
            text=tr('Import vector data'),
            callback=self.run_import_vector,
            parent=self.iface.mainWindow())
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'import_raster_layers.svg'),
            text=tr('Import raster data'),
            callback=self.run_import_raster,
            parent=self.iface.mainWindow())
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'table_registry.svg'),
            text=tr('Table registry'),
            callback=self.run_table_registry,
            parent=self.iface.mainWindow())
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'query_editor.svg'),
            text=tr('Query editor'),
            callback=self.run_query_editor,
            parent=self.iface.mainWindow())
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'db_projects.svg'),
            text=tr('Projects in database'),
            callback=self.db_projects.run,
            parent=self.iface.mainWindow())
        self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'sql_log.svg'),
            text=tr('SQL log'),
            callback=self.sql_log.run,
            parent=self.iface.mainWindow())
        self.connection_label = self._add_connection_label()
        self.disconnect_action = self._add_action(
            os.path.join(self.plugin_dir, 'icons', 'disconnect_db.svg'),
            text=tr('Disconnect from database'),
            callback=self.disconnect_db,
            enabled_flag=False,
            parent=self.iface.mainWindow())

    def unload(self):
        if self.db_manager_plugin is not None:
            self.db_manager_plugin.close()
        self.table_registry.close()
        self.db_projects.close()
        self.sql_log.close()
        self.db = None
        self.connection_name = None
        QgsApplication.processingRegistry().removeProvider(self.provider)
        for action in self.actions:
            self.iface.removePluginDatabaseMenu(self.menu, action)
            self.iface.removeToolBarIcon(action)
        self.iface.mainWindow().removeToolBar(self.toolbar)
        self.toolbar.deleteLater()

    def _initProcessing(self):
        self.provider = PostGISToolboxProvider(self)
        QgsApplication.processingRegistry().addProvider(self.provider)

    def _install_translator(self) -> None:
        locale = 'en'
        try:
            loc = str(QSettings().value('locale/userLocale'))
            if len(locale) > 1:
                locale = loc[:2]
        except Exception:
            return
        trans_path = os.path.join(self.plugin_dir, 'i18n', f'{locale}.qm')
        if os.path.exists(trans_path):
            self.translator = QTranslator()
            self.translator.load(trans_path)
            QCoreApplication.installTranslator(self.translator)

    def _add_action(
            self, icon_path: str, text: str, callback,
            enabled_flag: bool = True, add_to_menu: bool = True,
            add_to_toolbar: bool = True, status_tip=None, whats_this=None,
            parent=None) -> QAction:
        action = QAction(QIcon(icon_path), text, parent)
        action.triggered.connect(callback)
        action.setEnabled(enabled_flag)
        if status_tip is not None:
            action.setStatusTip(status_tip)
        if whats_this is not None:
            action.setWhatsThis(whats_this)
        if add_to_toolbar:
            self.toolbar.addAction(action)
        if add_to_menu:
            self.iface.addPluginToDatabaseMenu(self.menu, action)
        self.actions.append(action)
        return action

    def _add_connection_label(self) -> QLabel:
        label = QLabel(self.toolbar)
        label.setContentsMargins(6, 0, 6, 0)
        get_active_db_info(self.db, label, True)
        self.toolbar.addWidget(label)
        return label

    def run_import_vector(self) -> None:
        self.import_vector = ImportVector(self)
        self.import_vector.run()

    def run_import_raster(self) -> None:
        self.import_raster = ImportRaster(self)
        self.import_raster.run()

    def run_db_config(self, parent: Optional[QWidget] = None) -> None:
        if self.db_manager is None:
            self.db_manager = DBManager(self, parent)
        self.db_manager.dialog_parent = parent
        self.db_manager.run()

    def open_db_manager(self) -> None:
        control = Qt.KeyboardModifier.ControlModifier
        if QgsApplication.keyboardModifiers() & control == control:
            self.connect_last_db()
        else:
            self.run_db_config()

    def connect_last_db(self) -> None:
        connection_name = read_setting('last/connection', '') or ''
        db_name = read_setting('last/database', '') or ''
        if not connection_name or not db_name:
            self.push_warning(tr('No previous connection was recorded.'))
            return
        if connection_name not in get_connection_names():
            self.push_warning(
                tr('Connection "{0}" no longer exists.').format(
                    connection_name))
            return
        server = create_connection(connection_name)
        db = connection_for_database(server, db_name) if server else None
        if not check_connection(db):
            self.push_warning(tr('Failed to connect.'))
            return
        self.set_active_db(db, connection_name)
        if self.db_manager is not None:
            self.db_manager.sync_active_db()
        iface.messageBar().pushMessage(
            plugin_name,
            tr('Connected to database {0}.').format(db_name),
            Qgis.MessageLevel.Success, 3)

    def push_warning(self, text: str) -> None:
        iface.messageBar().pushMessage(
            plugin_name, text, Qgis.MessageLevel.Warning, 5)

    def run_table_registry(self) -> None:
        self.table_registry.run()

    def set_active_db(self, db, connection_name: Optional[str]) -> None:
        self.db = db
        self.connection_name = connection_name
        if self.db is not None and connection_name:
            save_setting('last/connection', connection_name)
            save_setting('last/database', database_name(self.db))
        get_active_db_info(self.db, self.connection_label, True)
        self.disconnect_action.setEnabled(self.db is not None)
        self.refresh_algorithms()
        self.table_registry.sync_active_db()
        self.db_projects.sync_active_db()

    def refresh_algorithms(self) -> None:
        self.schema_names = get_schema_names(self.db, True) \
            if self.db is not None else []
        self.provider.refreshAlgorithms()

    def disconnect_db(self) -> None:
        if not self.db:
            return
        db_name = database_name(self.db)
        self.set_active_db(None, None)
        if self.db_manager is not None:
            self.db_manager.sync_active_db()
        iface.messageBar().pushMessage(
            plugin_name,
            tr('Disconnected from database {0}.').format(db_name),
            Qgis.MessageLevel.Info, 3)

    def query_editor_plugin(self):
        if self.db_manager_plugin is None:
            try:
                from .CustomQueryBuilder.CustomQueryBuilder import \
                    FilteredDBManagerPlugin
            except ImportError:
                return None
            self.db_manager_plugin = FilteredDBManagerPlugin(self.iface)
        return self.db_manager_plugin

    def run_query_editor(self) -> None:
        if not self.db:
            show_error(
                iface.mainWindow(),
                tr('No connection to a PostGIS database.'))
            return
        if self.query_editor_plugin() is None:
            show_warning(
                iface.mainWindow(),
                tr('The query editor needs the "DB Manager (community)" '
                   'plugin, which is no longer installed with QGIS. '
                   'Install it from the plugin manager and try again.'))
            return
        manager = self.db_manager_plugin.run()
        if not manager.select_connection(
                self.connection_name, connection_uri(self.db)):
            self.db_manager_plugin.close()
            show_error(
                iface.mainWindow(),
                tr('No connection to a PostGIS database.'))
            return
        sql_window = manager.runSqlWindow()
        if sql_window is not None:
            sql_window.displayQueryBuilder()
