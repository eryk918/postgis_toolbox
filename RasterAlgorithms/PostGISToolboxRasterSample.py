# -*- coding: utf-8 -*-
from typing import List

from qgis.core import QgsProcessingParameterRasterLayer, \
    QgsProcessingParameterBand, QgsProcessingParameterVectorLayer, \
    QgsProcessingParameterField, QgsProcessingParameterString, \
    QgsProcessingException, QgsProcessing

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    qualified_name, quote_identifier, select_columns
from ..utils import tr, remove_unsupported_chars


class PostGISToolboxRasterSample(PostGISToolboxAlgorithm):
    HELP_PAGE = 'RT_ST_Value'
    INPUT = 'INPUT'
    RASTER = 'RASTER'
    BAND = 'BAND'
    FIELDS = 'FIELDS'
    VALUE_COLUMN = 'VALUE_COLUMN'

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.INPUT, tr('Point layer'),
            types=[QgsProcessing.SourceType.TypeVectorPoint]))
        self.add_selected_parameter()
        self.addParameter(QgsProcessingParameterRasterLayer(
            self.RASTER, tr('Input raster layer')))
        self.addParameter(QgsProcessingParameterBand(
            self.BAND, tr('Band number'), 1, self.RASTER))
        self.addParameter(QgsProcessingParameterField(
            self.FIELDS, tr('Choose columns from point layer'),
            parentLayerParameterName=self.INPUT, allowMultiple=True,
            optional=True, defaultToAllFields=True))
        self.addParameter(QgsProcessingParameterString(
            self.VALUE_COLUMN, tr('Name of the value column'),
            defaultValue='value'))
        self.add_output_parameters('sampled_points')

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        point_layer = self.get_postgis_layer(
            parameters, self.INPUT, context, connection)
        raster_layer = self.get_postgis_layer(
            parameters, self.RASTER, context, connection, raster=True)
        source, geom_column = self.input_source(point_layer)
        schema, table, rast_column = self.layer_table(raster_layer)
        band = self.parameterAsInt(parameters, self.BAND, context)
        columns = self.get_input_columns(
            parameters, self.FIELDS, context, point_layer)
        value_column = remove_unsupported_chars(self.parameterAsString(
            parameters, self.VALUE_COLUMN, context))
        if not value_column:
            raise QgsProcessingException(tr('Fill in the required fields.'))
        if value_column in columns or value_column == 'geom':
            raise QgsProcessingException(
                tr('Column "{0}" already exists.').format(value_column))
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_sample_query(
            out_schema, out_table, source, geom_column, columns,
            qualified_name(schema, table), rast_column, band, value_column,
            point_layer.crs().postgisSrid(),
            raster_layer.crs().postgisSrid()), feedback)
        feedback.setProgress(80)
        self.create_geometry_index(connection, out_schema, out_table, feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_vector_layer(
            connection, out_schema, out_table,
            f'{tr("Sampled")} {point_layer.name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def generate_sample_query(
            self, out_schema: str, out_table: str, source: str,
            geom_column: str, columns: List[str], raster_source: str,
            rast_column: str, band: int, value_column: str, srid: int,
            raster_srid: int) -> str:
        geometry = f'points.{quote_identifier(geom_column)}'
        point = f'ST_GeometryN({geometry}, 1)'
        if srid != raster_srid:
            point = f'ST_Transform({point}, {raster_srid})'
        raster = f'tiles.{quote_identifier(rast_column)}'
        return f'''
            CREATE TABLE {qualified_name(out_schema, out_table)} AS (
                SELECT {select_columns('points', columns)}
                    sample.value AS {quote_identifier(value_column)},
                    {geometry} AS "geom"
                FROM {source} AS points
                LEFT JOIN LATERAL (
                    SELECT ST_Value({raster}, {band}, {point}) AS value
                    FROM {raster_source} AS tiles
                    WHERE ST_Intersects({raster}, {point})
                    LIMIT 1
                ) AS sample ON true
            );
        '''

    def name(self):
        return 'raster_sample'

    def displayName(self):
        return tr('Sample raster values')

    def shortDescription(self):
        return tr('Reads raster values at point locations.')

    def help_text(self):
        return tr(
            'Reads the value of the chosen raster band at every point of '
            'the point layer with ST_Value and saves the points with a new '
            'value column. Points are transformed to the raster CRS when '
            'the two differ; the output keeps the CRS of the points. For '
            'multipoints the first point is used. Points outside the raster '
            'or on NoData cells get NULL.')

    def group(self):
        return tr('Raster')

    def groupId(self):
        return 'raster'

    def createInstance(self):
        return PostGISToolboxRasterSample()
