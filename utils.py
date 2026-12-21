# -*- coding: utf-8 -*-

import os
import os.path
import re
import shutil
from datetime import datetime
from time import perf_counter
from typing import List, Tuple, Any, Dict, Optional

import qgis
from qgis.PyQt import QtCore
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QComboBox, QProgressBar, QTreeWidgetItem, \
    QDialog, QRadioButton, QToolButton, QCheckBox, QWidget
from qgis.PyQt.QtWidgets import QProgressDialog, QPushButton, QMessageBox, \
    QApplication, QLabel
from qgis.core import QgsMessageLog, Qgis, QgsDataSourceUri, QgsWkbTypes, \
    NULL, \
    QgsProviderRegistry, QgsProviderMetadata, QgsProviderConnectionException, \
    QgsAbstractDatabaseProviderConnection, QgsCredentials
from qgis.core import QgsProject, QgsVectorLayer, \
    QgsRasterLayer, QgsApplication, QgsSettings, QgsLayerTreeGroup
from qgis.utils import iface

try:
    import psycopg2
except ImportError:
    psycopg2 = None

Qt = QtCore.Qt
credentials_cache = {}
server_info_cache = {}
project = QgsProject.instance()
root = project.layerTreeRoot()
main_window = iface.mainWindow()

plugin_name = 'PostGIS Toolbox'
settings_prefix = 'PostGISToolbox'
sql_log = []
SQL_LOG_LIMIT = 500
PASSWORD_PATTERN = re.compile(
    r"(\bPASSWORD\s+)'(?:[^']|'')*'", re.IGNORECASE)
plugin_dir = os.path.dirname(__file__)
plugin_dir_name = 'postgis_toolbox'
main_plugin_icon = QIcon(os.path.join(plugin_dir, 'icons', 'main.svg'))

system_tables = ['pg_catalog', 'pg_toast_temp_1', 'pg_temp_1', 'pg_toast',
                 'information_schema', 'public', 'topology']


def tr(text: str):
    return QCoreApplication.translate('@default', text)


PROCESSING_LAYERS_GROUP = tr('Processing results')
RASTERS_LAYERS_GROUP = tr('Imported rasters')
VECTORS_LAYERS_GROUP = tr('Imported vectors')


def message_box(parent: Optional[QWidget], text: str,
                icon: QMessageBox.Icon = QMessageBox.Icon.Information,
                buttons: QMessageBox.StandardButton =
                QMessageBox.StandardButton.Ok,
                default: QMessageBox.StandardButton =
                QMessageBox.StandardButton.NoButton,
                details: str = None) -> int:
    box = QMessageBox(icon, plugin_name, text, buttons, parent)
    window_icon = parent.windowIcon() \
        if parent is not None and parent is not iface.mainWindow() \
        else QIcon()
    box.setWindowIcon(
        main_plugin_icon if window_icon.isNull() else window_icon)
    if default != QMessageBox.StandardButton.NoButton:
        box.setDefaultButton(default)
    if details:
        box.setDetailedText(details)
    return box.exec()


def show_info(parent: Optional[QWidget], text: str,
              details: str = None) -> None:
    message_box(parent, text, QMessageBox.Icon.Information, details=details)


def show_warning(parent: Optional[QWidget], text: str) -> None:
    message_box(parent, text, QMessageBox.Icon.Warning)


def show_error(parent: Optional[QWidget], text: str) -> None:
    message_box(parent, text, QMessageBox.Icon.Critical)


def ask_question(parent: Optional[QWidget], text: str) -> bool:
    return message_box(
        parent, text, QMessageBox.Icon.Question,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes


def repair_dialog(dlg: QDialog, icon_file: str = None,
                  translate_dialog: bool = True) -> None:
    dialog_obj_list = [dlg.__getattribute__(obj) for obj in dlg.__dir__()]

    if translate_dialog:
        for obj in dialog_obj_list:
            data = get_dialog_label_values(obj)
            if not data:
                continue
            set_dialog_labels(obj, tr(data))

    if icon_file:
        dlg.setWindowIcon(QIcon(
            os.path.join(plugin_dir, 'icons', icon_file)))
    else:
        dlg.setWindowIcon(main_plugin_icon)


def create_progress_bar(
        max_len, title=tr('Please wait'), txt=tr('Data is being processed...'),
        start_val=0, auto_close=True, cancel_btn=None, silent=False,
        parent: QWidget = None, width: int = None) -> QProgressDialog:
    progress_bar = QProgressDialog(parent)
    if width:
        progress_bar.setFixedWidth(width)
    progress_bar.setWindowTitle(f"{plugin_name} - {title}")
    progress_bar.setWindowIcon(
        parent.windowIcon() if parent else main_plugin_icon)
    progress_bar.setLabelText(txt)
    progress_bar.setMaximum(max_len)
    progress_bar.setValue(start_val)
    progress_bar.setAutoClose(auto_close)
    progress_bar.setCancelButton(cancel_btn)
    QApplication.processEvents()
    if silent:
        progress_bar.close()
    return progress_bar


def change_alg_progress(progress, last_progress_value, value):
    last_progress_value += value
    progress.setProgress(min(last_progress_value, 100))
    return last_progress_value


def ensure_layer_group(group_name: str) -> Optional[QgsLayerTreeGroup]:
    if not group_name:
        return None
    tree_root = project.layerTreeRoot()
    group = tree_root.findGroup(group_name)
    if group is None:
        group = tree_root.insertGroup(0, group_name)
    return group


def add_layer_into_map(layer, group_name: str, position: int = 0) -> None:
    group = ensure_layer_group(group_name)
    if group is None:
        project.addMapLayer(layer)
        return
    project.addMapLayer(layer, False)
    group.insertLayer(position, layer)
    QApplication.processEvents()


def set_raster_alpha_band(layer: QgsRasterLayer) -> None:
    renderer = layer.renderer()
    provider = layer.dataProvider()
    if renderer is None or provider is None or layer.bandCount() != 4:
        return
    if any(provider.dataType(band) != Qgis.DataType.Byte
           for band in range(1, 5)):
        return
    renderer.setAlphaBand(4)


def add_rasters_to_project(group_name: str,
                           list_of_rasters: List[str or QgsRasterLayer],
                           symbology: str = None,
                           postgis_raster: bool = False) -> None:
    QApplication.processEvents()
    for raster in list_of_rasters:
        QApplication.processEvents()
        rlayer = raster if postgis_raster \
            else QgsRasterLayer(raster, os.path.basename(raster))
        if not rlayer.isValid():
            log(f'Invalid raster layer skipped: {rlayer.name()}',
                Qgis.MessageLevel.Warning)
            continue
        set_raster_alpha_band(rlayer)
        add_layer_into_map(rlayer, group_name)
        if symbology:
            rlayer.loadNamedStyle(symbology)
            rlayer.triggerRepaint()
            iface.layerTreeView().refreshLayerSymbology(rlayer.id())


def add_vectors_to_project(group_name: str,
                           list_of_vectors: List[str or QgsVectorLayer],
                           symbology: str = None) -> None:
    QApplication.processEvents()
    for vector_path in list_of_vectors:
        QApplication.processEvents()
        vlayer = vector_path if isinstance(vector_path, QgsVectorLayer) \
            else QgsVectorLayer(vector_path, os.path.basename(vector_path),
                                "ogr")
        if not vlayer.isValid():
            log(f'Invalid vector layer skipped: {vlayer.name()}',
                Qgis.MessageLevel.Warning)
            continue
        add_layer_into_map(vlayer, group_name)
        if symbology:
            vlayer.loadNamedStyle(symbology)
            vlayer.triggerRepaint()
            iface.layerTreeView().refreshLayerSymbology(vlayer.id())


def get_all_rasters_from_project(only_postgis: bool = False) -> Dict[str, str]:
    rasters_dict = {}
    all_layers = root.findLayers()
    for layer in all_layers:
        predict_layer = layer.layer()
        if not predict_layer:
            continue
        if only_postgis and predict_layer.isValid() and \
                isinstance(predict_layer, QgsRasterLayer) \
                and predict_layer.dataProvider().name() == 'postgresraster':
            uri = predict_layer.dataProvider().uri()
            key = f'{predict_layer.name()}     ||  ' \
                  f'{uri.schema()}.{uri.table()}'
            rasters_dict[key] = predict_layer
        elif not only_postgis and predict_layer.isValid() and \
                isinstance(predict_layer, QgsRasterLayer) and \
                predict_layer.dataProvider().name() == 'gdal':
            key = f'{predict_layer.name()}     ||  {predict_layer.id()}'
            rasters_dict[key] = predict_layer.source()
    return rasters_dict


def get_all_vectors_from_project(
        only_postgis: bool = False,
        wkb: bool = False) -> Dict[str, Tuple[str, int, str]]:
    vectors_dict = {}
    all_layers = root.findLayers()
    for layer in all_layers:
        predict_layer = layer.layer()
        if not predict_layer:
            continue
        if predict_layer.isValid() and \
                isinstance(predict_layer, QgsVectorLayer):
            if only_postgis and \
                    'postgres' in predict_layer.dataProvider().name():
                name = f'{predict_layer.name()} '
                if wkb:
                    geometry_type = QgsWkbTypes.geometryDisplayString(
                        predict_layer.geometryType())
                    name += f'[{geometry_type}] '
                name += f'[EPSG:{predict_layer.crs().postgisSrid()}]'
                vectors_dict[name] = predict_layer
            elif not only_postgis and \
                    'postgres' not in predict_layer.dataProvider().name():
                file_based = predict_layer.dataProvider().name() == 'ogr'
                vectors_dict[predict_layer.name()] = (
                    predict_layer.source(), int(predict_layer.wkbType()),
                    '' if file_based else predict_layer.id())
    return vectors_dict


def standardize_path(path: str) -> str:
    return os.path.normpath(os.sep.join(re.split(r'\\|/', path)))


def get_plugin_object() -> object:
    return qgis.utils.plugins[plugin_dir_name]


def remove_unsupported_chars(input_str: str) -> str:
    temp_str = input_str
    for char in [char for char in
                 '"&<>)¡/\\-{}[]\':>?</*~-,!@#$`%^&*()¢ł¤¥¦§¨©ª«¬­®¯°±²ł´'
                 'µ¶·¸ąº»¼½¾żàáâãäåæçèąćęłńóśźżéęëìíîïðńòóôõö×øùúûüýþßàáâã'
                 'äåæçèéęëìíîïðńòóôõö÷øùúûüýþÿœœššÿˆ˜–—‘’‚“”„†‡‰‹›€™+=|;. ']:
        temp_str = temp_str.replace(char, '')
    return temp_str


def log(message: str,
        level: Qgis.MessageLevel = Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(message, tag=plugin_name, level=level)


def clean_after_analysis(base_class) -> None:
    if hasattr(base_class, 'temp_dir'):
        shutil.rmtree(base_class.temp_dir, ignore_errors=True)


def fill_item(item, value) -> None:
    def new_item(parent, text, val=None):
        child = QTreeWidgetItem([text])
        fill_item(child, val)
        parent.addChild(child)
        child.setExpanded(True)

    if value is None:
        return
    elif isinstance(value, dict):
        for key, val in sorted(value.items()):
            new_item(item, str(key), val)
    elif isinstance(value, (list, tuple)):
        if isinstance(value, list):
            value.sort()
        for val in value:
            new_item(item, val)
    else:
        new_item(item, str(value))


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def qualified_name(schema: str, table: str) -> str:
    return f'{quote_identifier(schema)}.{quote_identifier(table)}'


def postgres_metadata() -> QgsProviderMetadata:
    return QgsProviderRegistry.instance().providerMetadata('postgres')


def get_connection_names() -> List[str]:
    return sorted(postgres_metadata().connections(False).keys())


def create_connection(
        name: str) -> Optional[QgsAbstractDatabaseProviderConnection]:
    try:
        return postgres_metadata().createConnection(name)
    except QgsProviderConnectionException as error:
        log(str(error), Qgis.MessageLevel.Critical)
        return None


def create_connection_from_uri(
        uri: str) -> Optional[QgsAbstractDatabaseProviderConnection]:
    try:
        return postgres_metadata().createConnection(uri, {})
    except QgsProviderConnectionException as error:
        log(str(error), Qgis.MessageLevel.Critical)
        return None


def password_required(connection_info: str) -> bool:
    if psycopg2 is None:
        return True
    try:
        psycopg2.connect(connection_info, connect_timeout=5).close()
    except (psycopg2.Error, UnicodeDecodeError):
        return True
    return False


def server_credentials(uri: QgsDataSourceUri) -> Optional[Tuple[str, str]]:
    if uri.password() or uri.authConfigId():
        return None
    realm = uri.connectionInfo(False)
    if realm in credentials_cache:
        return credentials_cache[realm]
    if uri.service() and not password_required(realm):
        credentials_cache[realm] = None
        return None
    ok, user, password = QgsCredentials.instance().get(
        realm, uri.username(), '')
    credentials = (user, password) if ok and password else None
    if credentials:
        QgsCredentials.instance().put(realm, user, password)
    credentials_cache[realm] = credentials
    return credentials


def connection_for_database(
        connection: QgsAbstractDatabaseProviderConnection,
        database_name: str) -> Optional[QgsAbstractDatabaseProviderConnection]:
    uri = QgsDataSourceUri(connection.uri())
    credentials = server_credentials(uri)
    uri.setDatabase(database_name)
    if credentials:
        QgsCredentials.instance().put(
            uri.connectionInfo(False), credentials[0], credentials[1])
    return create_connection_from_uri(uri.uri(False))


def connection_uri(
        connection: QgsAbstractDatabaseProviderConnection) -> QgsDataSourceUri:
    return QgsDataSourceUri(connection.uri())


def server_info(connection: QgsAbstractDatabaseProviderConnection,
                cached: bool = False) -> Optional[Tuple[str, str, str]]:
    key = connection.uri()
    if cached and key in server_info_cache:
        return server_info_cache[key]
    rows = make_query(connection, '''
        SELECT current_database(),
            coalesce(inet_server_port()::text, ''),
            pg_postmaster_start_time()::text;
    ''')
    if not rows:
        return None
    server_info_cache[key] = tuple(str(value) for value in rows[0])
    return server_info_cache[key]


def database_name(connection: QgsAbstractDatabaseProviderConnection) -> str:
    name = connection_uri(connection).database()
    if name:
        return name
    info = server_info(connection, True)
    return info[0] if info else ''


def server_port(connection: QgsAbstractDatabaseProviderConnection) -> str:
    port = connection_uri(connection).port()
    if port:
        return port
    info = server_info(connection, True)
    return info[1] if info else ''


def same_database(first: QgsAbstractDatabaseProviderConnection,
                  second: QgsAbstractDatabaseProviderConnection) -> bool:
    first_uri, second_uri = connection_uri(first), connection_uri(second)
    if all((first_uri.database(), first_uri.host(),
            second_uri.database(), second_uri.host())):
        return first_uri.database() == second_uri.database() \
            and first_uri.host() == second_uri.host()
    first_info, second_info = server_info(first), server_info(second)
    if not first_info or not second_info:
        return True
    return first_info[0] == second_info[0] and first_info[2] == second_info[2]


def hide_passwords(query: str) -> str:
    return PASSWORD_PATTERN.sub(r"\1'***'", query)


def record_sql(query: str, started: float, error: str = '') -> None:
    sql_log.append({
        'time': datetime.now().strftime('%H:%M:%S'),
        'duration': round((perf_counter() - started) * 1000),
        'sql': '\n'.join(
            line.strip()
            for line in hide_passwords(query).strip().splitlines()
            if line.strip()),
        'error': hide_passwords(error),
    })
    del sql_log[:-SQL_LOG_LIMIT]


def clear_sql_log() -> None:
    sql_log.clear()


def make_query(connection: QgsAbstractDatabaseProviderConnection,
               query: str) -> Optional[list]:
    if not connection:
        return None
    started = perf_counter()
    try:
        result = connection.executeSql(query)
    except QgsProviderConnectionException as error:
        record_sql(query, started, str(error))
        log(hide_passwords(f'{error}\n{query}'), Qgis.MessageLevel.Critical)
        return None
    record_sql(query, started)
    return [[None if value == NULL else value for value in row]
            for row in result]


def read_setting(key: str, default: Any = None) -> Any:
    return QgsSettings().value(f'{settings_prefix}/{key}', default)


def save_setting(key: str, value: Any) -> None:
    QgsSettings().setValue(f'{settings_prefix}/{key}', value)


def read_bool_setting(key: str, default: bool) -> bool:
    return QgsSettings().value(
        f'{settings_prefix}/{key}', default, type=bool)


def check_connection(
        connection: QgsAbstractDatabaseProviderConnection) -> bool:
    return bool(connection) and make_query(connection, 'SELECT 1;') is not None


def get_schema_names(connection: QgsAbstractDatabaseProviderConnection,
                     with_public: bool = False) -> List[str]:
    if not connection:
        return []
    excluded = [name for name in system_tables
                if not (with_public and name == 'public')]
    try:
        schemas = connection.schemas()
    except QgsProviderConnectionException as error:
        log(str(error), Qgis.MessageLevel.Warning)
        return []
    return [schema for schema in schemas if schema not in excluded]


def get_schema_tables(
        connection: QgsAbstractDatabaseProviderConnection
) -> Dict[str, List[str]]:
    excluded = ', '.join(quote_literal(name) for name in system_tables)
    rows = make_query(connection, f'''
        SELECT n.nspname, c.relname
        FROM pg_namespace n
        LEFT JOIN pg_class c
            ON c.relnamespace = n.oid
            AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
            AND position('_ogr_' IN c.relname) <> 1
        WHERE n.nspname NOT IN ({excluded})
        ORDER BY n.nspname, c.relname;
    ''') or []
    structure = {}
    for schema_name, table_name in rows:
        tables = structure.setdefault(schema_name, [])
        if table_name:
            tables.append(table_name)
    return structure


def get_active_db_info(
        connection: Optional[QgsAbstractDatabaseProviderConnection],
        label: QLabel, simple: bool = False) -> bool:
    active_db_str = tr("Active database:")
    if connection:
        uri = connection_uri(connection)
        db_info = f'{uri.host() or uri.service()}:' \
                  f'{server_port(connection)}, {database_name(connection)}'
        if simple:
            label.setText(f'{active_db_str} {db_info}')
        else:
            label.setText(
                f'{active_db_str} <span style="font-weight:600; '
                f'color:#2ea043;">{db_info}</span>')
        return True
    if simple:
        label.setText(f'{active_db_str} {tr("Not connected.")}')
    else:
        label.setText(
            f'{active_db_str} <span style="font-weight:600; '
            f'color:#e5534b;">{tr("Not connected.")}</span>')
    return False


def create_postgis_raster_layer(
        connection: QgsAbstractDatabaseProviderConnection, schema_name: str,
        table_name: str, raster_name: str,
        rast_column: str = 'rast') -> QgsRasterLayer:
    if "     ||  " in raster_name:
        raster_name = raster_name.split('     ||  ')[0]
    uri = connection_uri(connection)
    uri.setSchema(schema_name)
    uri.setTable(table_name)
    uri.setGeometryColumn(rast_column)
    uri.setParam('mode', '2')
    return QgsRasterLayer(uri.uri(False), raster_name, 'postgresraster')


def create_postgis_vector_layer(
        connection: QgsAbstractDatabaseProviderConnection, schema_name: str,
        table_name: str, geom_col: str = None,
        layer_name: str = '') -> QgsVectorLayer:
    uri = connection_uri(connection)
    uri.setDataSource(schema_name, table_name, geom_col or None)
    return QgsVectorLayer(uri.uri(False), layer_name or table_name, 'postgres')


def get_dialog_label_values(dlg_obj: QWidget) -> Any:
    if isinstance(dlg_obj, (QLabel, QPushButton, QToolButton, QCheckBox,
                            QRadioButton)):
        return dlg_obj.text()
    elif not dlg_obj:
        return


def set_dialog_labels(dlg_obj: QWidget, value: str) -> None:
    value = value if value.upper() not in ('NULL', 'NONE') else ''
    if not dlg_obj or not value:
        return
    if isinstance(dlg_obj, (QLabel, QPushButton, QToolButton, QCheckBox,
                            QRadioButton)):
        dlg_obj.setText(value)


class NewThreadAlg:
    def __init__(self, info_dict, func_to_run, progress=False):
        self.info_dict = info_dict
        self.func_to_run = func_to_run
        self.progress = progress

    def start(self) -> None:
        self.msg = iface.messageBar().createMessage(
            self.info_dict['plugin_name'], self.info_dict['alg_name'])
        self.prog = QProgressBar(self.msg)
        if not self.progress:
            self.prog.setMaximum(0)
        self.btn_cancel = QPushButton(self.msg)
        self.btn_cancel.setText(tr('Cancel'))
        self.btn_cancel.clicked.connect(self.cancel)
        self.msg.layout().addWidget(self.prog)
        self.msg.layout().addWidget(self.btn_cancel)
        self.task = self.func_to_run
        self.task.begun.connect(
            lambda: iface.messageBar().pushWidget(
                self.msg, Qgis.MessageLevel.Info))
        self.task.progressChanged.connect(self.update_progress)
        self.task.taskCompleted.connect(self.task_ended_info)
        self.task.taskTerminated.connect(self.task_ended_info)
        QgsApplication.taskManager().addTask(self.task)

    def update_progress(self) -> None:
        if not sip.isdeleted(self.prog):
            self.prog.setValue(int(self.task.progress()))

    def task_ended_info(self) -> None:
        if not sip.isdeleted(self.msg):
            iface.messageBar().popWidget(self.msg)

    def cancel(self) -> None:
        self.task.cancel()


def delete_item_from_combo(item_name: str, combo: QComboBox) -> None:
    value_idx = combo.findText(item_name)
    if value_idx != -1:
        combo.removeItem(value_idx)
