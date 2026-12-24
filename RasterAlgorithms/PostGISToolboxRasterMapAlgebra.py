# -*- coding: utf-8 -*-
from typing import Optional

from qgis.core import QgsProcessingParameterRasterLayer, \
    QgsProcessingParameterBoolean, QgsProcessingParameterBand, \
    QgsProcessingParameterEnum, QgsProcessingParameterNumber, \
    QgsProcessingParameterString

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    PIXEL_TYPES, qualified_name, quote_identifier, quote_literal
from ..utils import tr


class PostGISToolboxRasterMapAlgebra(PostGISToolboxAlgorithm):
    HELP_PAGE = 'RT_ST_MapAlgebra_expr'
    INPUT = 'INPUT'
    BAND = 'BAND'
    EXPRESSION = 'EXPRESSION'
    PIXEL_TYPE = 'PIXEL_TYPE'
    NODATA = 'NODATA'
    CREATE_OVERVIEWS = 'CREATE_OVERVIEWS'

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer(
            self.INPUT, tr('Input raster layer')))
        self.addParameter(QgsProcessingParameterBand(
            self.BAND, tr('Band number'), 1, self.INPUT))
        self.addParameter(QgsProcessingParameterString(
            self.EXPRESSION, tr('Expression'), '[rast] * 2'))
        self.addParameter(QgsProcessingParameterEnum(
            self.PIXEL_TYPE, tr('Output pixel type'),
            [tr('Same as input')] + PIXEL_TYPES, defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(
            self.NODATA, tr('Value for nodata pixels'),
            type=QgsProcessingParameterNumber.Type.Double, optional=True))
        self.addParameter(QgsProcessingParameterBoolean(
            self.CREATE_OVERVIEWS, tr('Create raster overviews'), True))
        self.add_output_parameters('map_algebra', raster=True)

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        raster_layer = self.get_postgis_layer(
            parameters, self.INPUT, context, connection, raster=True)
        raster_source, rast_column = self.input_source(raster_layer)
        band = self.parameterAsInt(parameters, self.BAND, context)
        expression = self.parameterAsString(
            parameters, self.EXPRESSION, context)
        type_index = self.parameterAsEnum(
            parameters, self.PIXEL_TYPE, context)
        pixel_type = PIXEL_TYPES[type_index - 1] if type_index else None
        nodata = None
        if parameters.get(self.NODATA) is not None:
            nodata = self.parameterAsDouble(parameters, self.NODATA, context)
        overviews = self.parameterAsBool(
            parameters, self.CREATE_OVERVIEWS, context)
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table, raster=True)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_map_algebra_query(
            out_schema, out_table, raster_source, rast_column, band,
            expression, pixel_type, nodata), feedback)
        feedback.setProgress(70)
        self.finish_raster_table(connection, out_schema, out_table, overviews,
                                 feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_raster_layer(
            connection, out_schema, out_table,
            f'{tr("Map algebra")} {raster_layer.name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def generate_map_algebra_query(
            self, out_schema: str, out_table: str, raster_source: str,
            rast_column: str, band: int, expression: str,
            pixel_type: Optional[str], nodata: Optional[float]) -> str:
        source = quote_identifier(rast_column)
        type_sql = 'NULL' if pixel_type is None else f"'{pixel_type}'"
        nodata_sql = 'NULL' if nodata is None else str(nodata)
        return f'''
            CREATE TABLE {qualified_name(out_schema, out_table)} AS (
                SELECT row_number() OVER () AS "rid",
                    ST_MapAlgebra({source}, {band}, {type_sql}::text,
                        {quote_literal(expression)}::text,
                        {nodata_sql}::double precision) AS "rast"
                FROM {raster_source} AS source_tiles
                WHERE {source} IS NOT NULL
            );
        '''

    def name(self):
        return 'raster_map_algebra'

    def displayName(self):
        return tr('Map algebra')

    def shortDescription(self):
        return tr('Computes new pixel values from an expression.')

    def help_text(self):
        return tr(
            'Computes a new raster from the chosen band with ST_MapAlgebra. '
            'The expression is evaluated for every pixel: [rast] is the '
            'pixel value, [rast.x] and [rast.y] are its column and row in '
            'the tile. It can use SQL operators and functions, for example '
            '[rast] * 0.3048 or CASE WHEN [rast] > 100 THEN 1 ELSE 0 END. '
            'Nodata pixels stay nodata unless a value for them is given. '
            'The result is a raster with one band.')

    def group(self):
        return tr('Raster')

    def groupId(self):
        return 'raster'

    def createInstance(self):
        return PostGISToolboxRasterMapAlgebra()
