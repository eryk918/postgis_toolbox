# -*- coding: utf-8 -*-
import os
import re
from typing import Dict, List, Optional, Tuple

from qgis.PyQt.QtWidgets import QWidget
from qgis.core import QgsVectorLayer, QgsRasterLayer, QgsVectorFileWriter, \
    QgsCoordinateTransform, QgsProject, QgsRasterFileWriter, QgsRasterPipe, \
    QgsRasterNuller, QgsRasterProjector, QgsMapLayer, Qgis, \
    QgsCoordinateTransformContext, QgsAbstractDatabaseProviderConnection
from qgis.gui import QgsVectorLayerSaveAsDialog, QgsRasterLayerSaveAsDialog

from .registry_utils import TableInfo
from ...utils import create_postgis_vector_layer, \
    create_postgis_raster_layer, log, connection_uri, quote_identifier

GEOPACKAGE_EXTENSION = '.gpkg'
SPATIAL_TYPES = ('geometry', 'geography', 'raster')
FEATURE_ID = 'fid'
ROW_KEY = 'export_row_number'


def free_feature_id(names: List[str]) -> str:
    taken = [name.lower() for name in names]
    candidate = FEATURE_ID
    number = 1
    while candidate in taken:
        number += 1
        candidate = f'{FEATURE_ID}_{number}'
    return candidate


def numbered_layer(connection: QgsAbstractDatabaseProviderConnection,
                   info: TableInfo, column: str, name: str) -> QgsVectorLayer:
    uri = connection_uri(connection)
    uri.setDataSource(
        '', f'(SELECT row_number() OVER () AS {quote_identifier(ROW_KEY)}, '
            f'source_rows.* FROM {info.qualified_name()} AS source_rows)',
        column or None, '', ROW_KEY)
    return QgsVectorLayer(uri.uri(False), name, 'postgres')


def layer_names(infos: List[TableInfo]) -> Dict[Tuple[str, str], str]:
    names = [info.name for info in infos]
    return {
        (info.schema, info.name): info.name if names.count(info.name) == 1
        else f'{info.schema}.{info.name}' for info in infos}


def raster_file_path(path: str, name: str) -> str:
    safe_name = re.sub(r'[^\w.-]+', '_', name)
    return f'{os.path.splitext(path)[0]}_{safe_name}.tif'


def write_geopackage_layer(layer: QgsVectorLayer, path: str,
                           name: str) -> bool:
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = 'GPKG'
    options.layerName = name
    fields = layer.fields()
    options.attributes = [
        index for index, field in enumerate(fields)
        if field.typeName().lower() not in SPATIAL_TYPES
        and field.name() != ROW_KEY]
    options.layerOptions = [
        'FID={0}'.format(free_feature_id(fields.names()))]
    if os.path.exists(path):
        options.actionOnExistingFile = \
            QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, path, QgsCoordinateTransformContext(), options)
    if result[0] != QgsVectorFileWriter.WriterError.NoError:
        log(f'{result[1]}\n{name}', Qgis.MessageLevel.Critical)
        return False
    return True


def write_raster_file(layer: QgsRasterLayer, path: str) -> bool:
    provider = layer.dataProvider()
    pipe = QgsRasterPipe()
    pipe.set(provider.clone())
    writer = QgsRasterFileWriter(path)
    writer.setOutputFormat('GTiff')
    error = writer.writeRaster(
        pipe, provider.xSize(), provider.ySize(), provider.extent(),
        provider.crs(), QgsCoordinateTransformContext())
    if error != QgsRasterFileWriter.WriterError.NoError:
        log(f'{error}\n{path}', Qgis.MessageLevel.Critical)
        return False
    return True


def export_to_geopackage(connection: QgsAbstractDatabaseProviderConnection,
                         info: TableInfo, path: str, name: str) -> bool:
    if info.is_raster():
        layer = create_postgis_raster_layer(
            connection, info.schema, info.name, name, info.raster_column)
        return layer.isValid() and write_raster_file(
            layer, raster_file_path(path, name))
    columns = [column for column, _, _, _ in info.geometry_columns] or ['']
    for column in columns:
        layer_name = name if len(columns) == 1 else f'{name} ({column})'
        layer = create_postgis_vector_layer(
            connection, info.schema, info.name, column, layer_name)
        if not layer.isValid():
            layer = numbered_layer(
                connection, info, column, layer_name)
        if not layer.isValid() or not write_geopackage_layer(
                layer, path, layer_name):
            return False
    return True


def export_vector(
        layer: QgsVectorLayer,
        parent: QWidget) -> Tuple[Optional[bool], str, Optional[QgsMapLayer]]:
    dialog = QgsVectorLayerSaveAsDialog(
        layer, QgsVectorLayerSaveAsDialog.Options(
            QgsVectorLayerSaveAsDialog.Option.AllOptions), parent)
    if not dialog.exec():
        return None, '', None
    project = QgsProject.instance()
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = dialog.format()
    options.layerName = dialog.layerName()
    options.actionOnExistingFile = dialog.creationActionOnExistingFile()
    options.fileEncoding = dialog.encoding()
    options.datasourceOptions = dialog.datasourceOptions()
    options.layerOptions = dialog.layerOptions()
    options.symbologyExport = dialog.symbologyExport()
    options.symbologyScale = dialog.scale()
    options.attributes = dialog.selectedAttributes()
    options.forceMulti = dialog.forceMulti()
    options.includeZ = dialog.includeZ()
    options.overrideGeometryType = dialog.geometryType()
    if dialog.crs().isValid():
        options.ct = QgsCoordinateTransform(
            layer.crs(), dialog.crs(), project.transformContext())
    if dialog.hasFilterExtent():
        options.filterExtent = dialog.filterExtent()
    if dialog.persistMetadata():
        options.saveMetadata = True
        options.layerMetadata = layer.metadata()
    error, message, new_file, new_layer = \
        QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, dialog.fileName(), project.transformContext(), options)
    if error != QgsVectorFileWriter.WriterError.NoError:
        return False, message, None
    if not dialog.addToCanvas():
        return True, new_file, None
    source = new_file if not new_layer else f'{new_file}|layername={new_layer}'
    return True, new_file, QgsVectorLayer(source, dialog.layerName()
                                          or layer.name(), 'ogr')


def export_raster(
        layer: QgsRasterLayer,
        parent: QWidget) -> Tuple[Optional[bool], str, Optional[QgsMapLayer]]:
    provider = layer.dataProvider()
    dialog = QgsRasterLayerSaveAsDialog(
        layer, provider, layer.extent(), layer.crs(),
        QgsProject.instance().crs(), parent)
    if not dialog.exec():
        return None, '', None
    context = QgsProject.instance().transformContext()
    writer = QgsRasterFileWriter(dialog.outputFileName())
    writer.setOutputFormat(dialog.outputFormat())
    if dialog.tileMode():
        writer.setTiledMode(True)
        writer.setMaxTileWidth(dialog.maximumTileSizeX())
        writer.setMaxTileHeight(dialog.maximumTileSizeY())
    writer.setBuildPyramidsFlag(dialog.buildPyramidsFlag())
    writer.setPyramidsList(dialog.pyramidsList())
    writer.setPyramidsResampling(dialog.pyramidsResamplingMethod())
    writer.setPyramidsFormat(dialog.pyramidsFormat())
    writer.setPyramidsConfigOptions(dialog.pyramidsConfigOptions())
    writer.setCreateOptions(dialog.createOptions())
    if dialog.mode() == QgsRasterLayerSaveAsDialog.Mode.RawDataMode:
        pipe = QgsRasterPipe()
        pipe.set(provider.clone())
        nuller = QgsRasterNuller()
        for band in range(1, provider.bandCount() + 1):
            nuller.setNoData(band, dialog.noData())
        pipe.insert(1, nuller)
    else:
        pipe = QgsRasterPipe()
        pipe.set(provider.clone())
        for interface in (layer.renderer(), layer.brightnessFilter(),
                          layer.hueSaturationFilter(),
                          layer.resampleFilter()):
            if interface is not None:
                pipe.set(interface.clone())
    if dialog.outputCrs() != layer.crs():
        if pipe.projector() is None:
            pipe.insert(pipe.size(), QgsRasterProjector())
        pipe.projector().setCrs(layer.crs(), dialog.outputCrs(), context)
    error = writer.writeRaster(
        pipe, dialog.nColumns(), dialog.nRows(), dialog.outputRectangle(),
        dialog.outputCrs(), context)
    if error != QgsRasterFileWriter.WriterError.NoError:
        return False, str(error), None
    if not dialog.addToCanvas():
        return True, dialog.outputFileName(), None
    return True, dialog.outputFileName(), QgsRasterLayer(
        dialog.outputFileName(), layer.name(), 'gdal')
