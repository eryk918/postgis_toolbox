# -*- coding: utf-8 -*-
import re

from qgis.core import QgsProcessingException, \
    QgsProcessingParameterRasterLayer, \
    QgsProcessingParameterBoolean, QgsProcessingParameterBand, \
    QgsProcessingParameterEnum, QgsProcessingParameterNumber, \
    QgsProcessingParameterString

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    PIXEL_TYPES, qualified_name, quote_identifier, quote_literal
from ..utils import tr

NUMBER = r'-?\d+(?:\.\d+)?'
RANGE = rf'[(\[]?{NUMBER}(?:-{NUMBER})?[)\]]?'
CLASSES_PATTERN = re.compile(rf'{RANGE}:{RANGE}(?:,{RANGE}:{RANGE})*')


class PostGISToolboxRasterReclassify(PostGISToolboxAlgorithm):
    HELP_PAGE = 'RT_ST_Reclass'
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
            self.EXPRESSION, tr('Classes (old range:new value)'),
            '[0-100]:1, (100-500]:2, (500-10000]:3'))
        self.addParameter(QgsProcessingParameterEnum(
            self.PIXEL_TYPE, tr('Output pixel type'), PIXEL_TYPES,
            defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(
            self.NODATA, tr('Nodata value'),
            type=QgsProcessingParameterNumber.Type.Double, defaultValue=0))
        self.addParameter(QgsProcessingParameterBoolean(
            self.CREATE_OVERVIEWS, tr('Create raster overviews'), True))
        self.add_output_parameters('reclassified', raster=True)

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        raster_layer = self.get_postgis_layer(
            parameters, self.INPUT, context, connection, raster=True)
        raster_source, rast_column = self.input_source(raster_layer)
        band = self.parameterAsInt(parameters, self.BAND, context)
        expression = ''.join(self.parameterAsString(
            parameters, self.EXPRESSION, context).split())
        if not CLASSES_PATTERN.fullmatch(expression):
            raise QgsProcessingException(tr(
                'Classes have to be written as old range, colon, new value '
                'and separated with commas, for example '
                '[0-100]:1, (100-500]:2.'))
        pixel_type = PIXEL_TYPES[self.parameterAsEnum(
            parameters, self.PIXEL_TYPE, context)]
        nodata = self.parameterAsDouble(parameters, self.NODATA, context)
        overviews = self.parameterAsBool(
            parameters, self.CREATE_OVERVIEWS, context)
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table, raster=True)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_reclassify_query(
            out_schema, out_table, raster_source, rast_column, band,
            expression, pixel_type, nodata), feedback)
        feedback.setProgress(70)
        self.finish_raster_table(connection, out_schema, out_table, overviews,
                                 feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_raster_layer(
            connection, out_schema, out_table,
            f'{tr("Reclassified")} {raster_layer.name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def generate_reclassify_query(
            self, out_schema: str, out_table: str, raster_source: str,
            rast_column: str, band: int, expression: str, pixel_type: str,
            nodata: float) -> str:
        source = quote_identifier(rast_column)
        return f'''
            CREATE TABLE {qualified_name(out_schema, out_table)} AS (
                SELECT row_number() OVER () AS "rid",
                    ST_Reclass(ST_Band({source}, {band}), 1,
                        {quote_literal(expression)}, '{pixel_type}',
                        {nodata}) AS "rast"
                FROM {raster_source} AS source_tiles
                WHERE {source} IS NOT NULL
            );
        '''

    def name(self):
        return 'raster_reclassify'

    def displayName(self):
        return tr('Reclassify')

    def shortDescription(self):
        return tr('Replaces ranges of pixel values with new values.')

    def help_text(self):
        return tr(
            'Replaces ranges of values in the chosen band with new values, '
            'using ST_Reclass. Classes are written as old range, colon, new '
            'value and separated with commas, for example '
            '[0-100]:1, (100-500]:2. A square bracket includes the end of '
            'the range and a round one leaves it out. A new value can also '
            'be a range, then the old range is stretched over it. Pixels '
            'outside every class get the nodata value. The result is a '
            'raster with one band of the chosen pixel type.')

    def group(self):
        return tr('Raster')

    def groupId(self):
        return 'raster'

    def createInstance(self):
        return PostGISToolboxRasterReclassify()
