# -*- coding: utf-8 -*-
from typing import List

from qgis.core import QgsProcessingParameterVectorLayer, \
    QgsProcessingParameterField, QgsProcessingParameterNumber, \
    QgsProcessingParameterBoolean

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    quote_identifier, select_columns
from ..utils import tr


class PostGISToolboxVectorSmooth(PostGISToolboxAlgorithm):
    HELP_PAGE = 'ST_ChaikinSmoothing'
    INPUT = 'INPUT'
    FIELDS = 'FIELDS'
    ITERATIONS = 'ITERATIONS'
    PRESERVE_END_POINTS = 'PRESERVE_END_POINTS'

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.INPUT, tr('Input layer')))
        self.add_selected_parameter()
        self.addParameter(QgsProcessingParameterField(
            self.FIELDS, tr('Choose columns from input layer'),
            parentLayerParameterName=self.INPUT, allowMultiple=True,
            optional=True, defaultToAllFields=True))
        self.addParameter(QgsProcessingParameterNumber(
            self.ITERATIONS, tr('Number of iterations'),
            type=QgsProcessingParameterNumber.Type.Integer, defaultValue=1,
            minValue=1, maxValue=5))
        self.addParameter(QgsProcessingParameterBoolean(
            self.PRESERVE_END_POINTS, tr('Keep polygon start points'), False))
        self.add_output_parameters('smoothed')

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        input_layer = self.get_postgis_layer(
            parameters, self.INPUT, context, connection)
        source, geom_column = self.input_source(input_layer)
        columns = self.get_input_columns(
            parameters, self.FIELDS, context, input_layer)
        iterations = self.parameterAsInt(
            parameters, self.ITERATIONS, context)
        preserve = self.parameterAsBool(
            parameters, self.PRESERVE_END_POINTS, context)
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_smooth_query(
            out_schema, out_table, source, geom_column, columns,
            iterations, preserve), feedback)
        feedback.setProgress(80)
        self.create_geometry_index(connection, out_schema, out_table, feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_vector_layer(
            connection, out_schema, out_table,
            f'{tr("Smoothed")} {input_layer.name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def generate_smooth_query(
            self, out_schema: str, out_table: str, source: str,
            geom_column: str, columns: List[str], iterations: int,
            preserve: bool) -> str:
        keep = 'TRUE' if preserve else 'FALSE'
        return self.output_statement(out_schema, out_table, f'''
            SELECT {select_columns('input_table', columns)}
                ST_ChaikinSmoothing(
                    input_table.{quote_identifier(geom_column)},
                    {iterations}, {keep}) AS "geom"
            FROM {source} AS input_table
        ''')

    def name(self):
        return 'vector_smooth'

    def displayName(self):
        return tr('Smooth')

    def shortDescription(self):
        return tr('Rounds the corners of lines and polygons.')

    def help_text(self):
        return tr(
            'Smooths lines and polygons with ST_ChaikinSmoothing, which '
            'cuts every corner. Each iteration doubles the number of '
            'vertices and makes the shape rounder; the result lies slightly '
            'inside the original corners. Lines always keep their end '
            'points; for polygons the start point of a ring is smoothed '
            'like any other vertex unless it is kept. Points are copied '
            'unchanged. The chosen columns are copied to the result.')

    def group(self):
        return tr('Vector')

    def groupId(self):
        return 'vector'

    def createInstance(self):
        return PostGISToolboxVectorSmooth()
