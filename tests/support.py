# -*- coding: utf-8 -*-
import atexit
import glob
import importlib
import importlib.util
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

import qgis.utils
from osgeo import gdal, ogr, osr
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtWidgets import QComboBox, QMainWindow, QMessageBox
from qgis.core import QgsApplication, QgsCoordinateTransformContext, \
    QgsDataSourceUri, QgsFeature, QgsGeometry, QgsPointXY, QgsProject, \
    QgsRasterLayer, QgsVectorFileWriter, QgsVectorLayer
from qgis.gui import QgsBrowserGuiModel, QgsMapCanvas, \
    QgsMapLayerComboBox, QgsMessageBar

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
gdal.UseExceptions()
ogr.UseExceptions()

PACKAGE = 'postgis_toolbox'
PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_URI = os.environ.get('POSTGIS_TOOLBOX_TEST_URI', '')
CONNECTION_NAME = 'toolbox_test_connection'
SKIPPED_DIRS = ('tests', 'docs', '__pycache__')
PROFILE_DIR = tempfile.mkdtemp(prefix='postgis_toolbox_tests_')
FIXTURES = '''
    CREATE EXTENSION IF NOT EXISTS postgis;
    CREATE EXTENSION IF NOT EXISTS postgis_raster;
    DROP SCHEMA IF EXISTS {schema} CASCADE;
    CREATE SCHEMA {schema};
    CREATE TABLE {schema}.points (
        id serial PRIMARY KEY, name text, geom geometry(Point, 3857));
    INSERT INTO {schema}.points (name, geom)
    SELECT 'p' || n, ST_SetSRID(
        ST_MakePoint(5 + (n % 6) * 10, 5 + (n / 6) * 10), 3857)
    FROM generate_series(0, 35) AS n;
    CREATE TABLE {schema}.polygons (
        id serial PRIMARY KEY, name text, geom geometry(Polygon, 3857));
    INSERT INTO {schema}.polygons (name, geom) VALUES
        ('a', ST_MakeEnvelope(0, 0, 30, 30, 3857)),
        ('a', ST_MakeEnvelope(30, 0, 60, 30, 3857)),
        ('b', ST_MakeEnvelope(0, 30, 30, 60, 3857)),
        ('b', ST_MakeEnvelope(30, 30, 60, 60, 3857));
    CREATE TABLE {schema}.mask (
        id serial PRIMARY KEY, name text, geom geometry(Polygon, 3857));
    INSERT INTO {schema}.mask (name, geom) VALUES
        ('mask', ST_MakeEnvelope(10, 10, 45, 45, 3857));
    CREATE TABLE {schema}.dem (rid serial PRIMARY KEY, rast raster);
    INSERT INTO {schema}.dem (rast)
    SELECT ST_Tile(ST_MapAlgebra(
        ST_AddBand(ST_MakeEmptyRaster(64, 64, 0, 64, 1, -1, 0, 0, 3857),
            '32BF'::text, 1.0, -9999.0),
        1, '32BF'::text, '[rast.x] + [rast.y]'), 32, 32);
    SELECT AddRasterConstraints('{schema}'::name, 'dem'::name, 'rast'::name);
'''


def clean_profile() -> None:
    shutil.rmtree(PROFILE_DIR, ignore_errors=True)


app = QgsApplication.instance() or QgsApplication([], True, PROFILE_DIR)
app.initQgis()
atexit.register(clean_profile)
atexit.register(app.exitQgis)
for prefix in (QgsApplication.pkgDataPath(), QgsApplication.prefixPath()):
    path = os.path.join(prefix, 'python', 'plugins')
    if os.path.isdir(path) and path not in sys.path:
        sys.path.append(path)


class FakeLayerTreeView:
    def refreshLayerSymbology(self, layer_id: str) -> None:
        pass


class FakeIface:
    def __init__(self):
        self.window = QMainWindow()
        self.bar = QgsMessageBar(self.window)
        self.canvas = QgsMapCanvas(self.window)
        self.browser = QgsBrowserGuiModel()
        self.tree_view = FakeLayerTreeView()
        self.menu_actions = []

    def mainWindow(self):
        return self.window

    def messageBar(self):
        return self.bar

    def messageTimeout(self):
        return 5

    def mapCanvas(self):
        return self.canvas

    def layerTreeView(self):
        return self.tree_view

    def browserModel(self):
        return self.browser

    def activeLayer(self):
        return None

    def iconSize(self, *args):
        return QSize(24, 24)

    def addToolBar(self, name: str):
        return self.window.addToolBar(name)

    def addPluginToDatabaseMenu(self, menu: str, action) -> None:
        self.menu_actions.append(action)

    def removePluginDatabaseMenu(self, menu: str, action) -> None:
        if action in self.menu_actions:
            self.menu_actions.remove(action)

    def removeToolBarIcon(self, action) -> None:
        pass

    def addProject(self, uri: str) -> bool:
        return QgsProject.instance().read(uri)

    def reloadConnections(self) -> None:
        pass


class FakePlugin:
    db = None
    connection_name = ''
    db_manager = None
    schema_names = ['public']
    plugin_dir = PLUGIN_DIR
    refreshed = 0

    def refresh_algorithms(self):
        self.refreshed += 1

    def set_active_db(self, db, connection_name):
        self.db = db
        self.connection_name = connection_name

    def disconnect_db(self):
        self.set_active_db(None, '')


qgis.utils.iface = FakeIface()
plugin = FakePlugin()
qgis.utils.plugins[PACKAGE] = plugin

if PACKAGE not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        PACKAGE, os.path.join(PLUGIN_DIR, '__init__.py'),
        submodule_search_locations=[PLUGIN_DIR])
    package = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = package
    spec.loader.exec_module(package)


def plugin_module(name: str):
    return importlib.import_module(f'{PACKAGE}.{name}')


def plugin_files(extension: str) -> list:
    files = []
    for path in glob.glob(
            os.path.join(PLUGIN_DIR, '**', f'*{extension}'), recursive=True):
        relative = os.path.relpath(path, PLUGIN_DIR)
        top = relative.split(os.sep)[0]
        if top not in SKIPPED_DIRS and not top.startswith('.'):
            files.append(relative)
    return sorted(files)


def read_text(relative: str) -> str:
    with open(os.path.join(PLUGIN_DIR, relative), encoding='utf-8') as handle:
        return handle.read()


def algorithm_classes() -> list:
    base = plugin_module('postgis_toolbox_algorithm')
    found = []
    for folder in ('VectorAlgorithms', 'RasterAlgorithms'):
        for relative in plugin_files('.py'):
            if not relative.startswith(folder + os.sep) \
                    or relative.endswith('__init__.py'):
                continue
            module = plugin_module(relative[:-3].replace(os.sep, '.'))
            for item in vars(module).values():
                if isinstance(item, type) \
                        and issubclass(item, base.PostGISToolboxAlgorithm) \
                        and item is not base.PostGISToolboxAlgorithm:
                    found.append(item)
    return found


def algorithms() -> list:
    return [item().create() for item in algorithm_classes()]


def layer_combos(algorithm, dialog) -> dict:
    combos = {}
    for name, wrapper in algorithm.panel_wrappers(dialog).items():
        widget = wrapper.wrappedWidget()
        if widget is None:
            continue
        found = [sip.cast(combo, QgsMapLayerComboBox)
                 for combo in widget.findChildren(QComboBox)
                 if combo.inherits('QgsMapLayerComboBox')]
        if found:
            combos[name] = found
    return combos


def db_manager_available() -> bool:
    for name in ('db_manager', 'db_manager_community'):
        try:
            if importlib.util.find_spec(f'{name}.db_manager') is not None:
                return True
        except ImportError:
            continue
    return False


def wait_for(condition, timeout: float = 120) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        QgsApplication.processEvents()
        time.sleep(0.01)
    QgsApplication.processEvents()
    return True


def temp_path(name: str) -> str:
    return os.path.join(tempfile.mkdtemp(dir=PROFILE_DIR), name)


def memory_layer(name: str = 'memory_points', fields: str = 'name:string',
                 count: int = 3, geometry: str = 'Point') -> QgsVectorLayer:
    layer = QgsVectorLayer(
        f'{geometry}?crs=EPSG:3857&field={fields}', name, 'memory')
    features = []
    for position in range(count):
        feature = QgsFeature(layer.fields())
        if geometry == 'Point':
            feature.setGeometry(
                QgsGeometry.fromPointXY(QgsPointXY(position, position)))
        for index, field in enumerate(layer.fields()):
            feature.setAttribute(
                index, position if field.isNumeric() else f'p{position}')
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer


def module_copy(module, name: str):
    spec = importlib.util.spec_from_file_location(
        f'{PACKAGE}.{name}', module.__file__)
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    return copy


def vector_file(name: str, fields: str = 'name:string', count: int = 3,
                geometry: str = 'Point', driver: str = 'GPKG') -> str:
    extension = 'gpkg' if driver == 'GPKG' else 'shp'
    path = temp_path(f'{name}.{extension}')
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver
    options.layerName = name
    QgsVectorFileWriter.writeAsVectorFormatV3(
        memory_layer(name, fields, count, geometry), path,
        QgsCoordinateTransformContext(), options)
    return path


def raster_file(name: str, bands: int = 1, size: int = 64,
                srid: int = 3857, data_type: int = gdal.GDT_Byte) -> str:
    path = temp_path(f'{name}.tif')
    dataset = gdal.GetDriverByName('GTiff').Create(
        path, size, size, bands, data_type)
    dataset.SetGeoTransform((0, 1, 0, size, 0, -1))
    if srid:
        reference = osr.SpatialReference()
        reference.ImportFromEPSG(srid)
        dataset.SetProjection(reference.ExportToWkt())
    for band in range(1, bands + 1):
        dataset.GetRasterBand(band).Fill(band * 10)
    dataset.FlushCache()
    del dataset
    return path


class Messages:
    def __init__(self, answer: bool = True):
        self.answer = answer
        self.shown = []
        self.patch = None

    def __enter__(self):
        self.patch = mock.patch.object(
            plugin_module('utils'), 'message_box', self.record)
        self.patch.start()
        return self

    def __exit__(self, *args):
        self.patch.stop()

    def record(self, parent, text, icon=QMessageBox.Icon.Information,
               buttons=QMessageBox.StandardButton.Ok,
               default=QMessageBox.StandardButton.NoButton, details=None):
        self.shown.append((icon, text, details))
        if buttons == QMessageBox.StandardButton.Ok:
            return QMessageBox.StandardButton.Ok
        answer = self.answer.pop(0) if isinstance(self.answer, list) \
            else self.answer
        return QMessageBox.StandardButton.Yes if answer \
            else QMessageBox.StandardButton.No

    def texts(self, icon=None) -> list:
        return [text for shown, text, _ in self.shown
                if icon is None or shown == icon]

    def errors(self) -> list:
        return self.texts(QMessageBox.Icon.Critical)

    def questions(self) -> list:
        return self.texts(QMessageBox.Icon.Question)


@unittest.skipUnless(TEST_URI, 'POSTGIS_TOOLBOX_TEST_URI is not set')
class DatabaseTestCase(unittest.TestCase):
    SCHEMA = 'toolbox_test'

    @classmethod
    def setUpClass(cls):
        cls.utils = plugin_module('utils')
        cls.connection = cls.utils.postgres_metadata().createConnection(
            TEST_URI, {'saveUsername': True, 'savePassword': True})
        if not cls.utils.check_connection(cls.connection):
            raise AssertionError(
                'cannot connect to the test database, check that it exists')
        cls.execute(FIXTURES.replace('{schema}', cls.SCHEMA))
        cls.utils.postgres_metadata().saveConnection(
            cls.connection, CONNECTION_NAME)
        plugin.db = cls.connection
        plugin.connection_name = CONNECTION_NAME
        plugin.schema_names = [cls.SCHEMA]

    @classmethod
    def tearDownClass(cls):
        cls.connection.executeSql(
            f'DROP SCHEMA IF EXISTS {cls.SCHEMA} CASCADE')
        cls.utils.postgres_metadata().deleteConnection(CONNECTION_NAME)
        plugin.db = None
        plugin.connection_name = ''
        plugin.schema_names = ['public']

    @classmethod
    def execute(cls, sql: str) -> None:
        for statement in sql.split(';\n'):
            if statement.strip():
                cls.connection.executeSql(statement)

    @classmethod
    def vector_layer(cls, table: str, subset: str = '',
                     key: str = 'id') -> QgsVectorLayer:
        uri = QgsDataSourceUri(TEST_URI)
        uri.setDataSource(cls.SCHEMA, table, 'geom', subset, key)
        layer = QgsVectorLayer(uri.uri(False), table, 'postgres')
        if not layer.isValid():
            raise AssertionError(f'layer {table} is not valid')
        return layer

    @classmethod
    def raster_layer(cls, subset: str = '',
                     table: str = 'dem') -> QgsRasterLayer:
        uri = QgsDataSourceUri(TEST_URI)
        uri.setSchema(cls.SCHEMA)
        uri.setTable(table)
        uri.setGeometryColumn('rast')
        uri.setSql(subset)
        layer = QgsRasterLayer(uri.uri(False), table, 'postgresraster')
        if not layer.isValid():
            raise AssertionError(f'layer {table} is not valid')
        return layer

    def query(self, sql: str) -> list:
        return self.connection.executeSql(sql)

    def scalar(self, sql: str):
        rows = self.query(sql)
        return rows[0][0] if rows else None

    def rows(self, table: str) -> int:
        return self.scalar(f'SELECT count(*) FROM {self.SCHEMA}."{table}"')

    def relation_kind(self, table: str, schema: str = '') -> str:
        return self.scalar(f'''
            SELECT relations.relkind::text
            FROM pg_class AS relations
            JOIN pg_namespace AS namespaces
                ON namespaces.oid = relations.relnamespace
            WHERE namespaces.nspname = '{schema or self.SCHEMA}'
                AND relations.relname = '{table}'
        ''') or ''

    def columns(self, table: str) -> list:
        return [row[0] for row in self.query(f'''
            SELECT attname FROM pg_attribute
            WHERE attrelid = '{self.SCHEMA}."{table}"'::regclass
                AND attnum > 0 AND NOT attisdropped
            ORDER BY attnum
        ''')]
