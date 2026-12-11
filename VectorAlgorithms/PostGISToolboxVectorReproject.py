# -*- coding: utf-8 -*-
from typing import List

from qgis.core import QgsProcessingParameterVectorLayer, \
    QgsProcessingParameterField, QgsProcessingParameterCrs, \
    QgsProcessingException, QgsVectorLayer, QgsWkbTypes

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    qualified_name, quote_identifier, select_columns
from ..utils import tr


class PostGISToolboxVectorReproject(PostGISToolboxAlgorithm):
    HELP_PAGE = 'ST_Transform'
    INPUT = 'INPUT'
    FIELDS = 'FIELDS'
    OUTPUTCRS = 'OUTPUTCRS'

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.INPUT, tr('Input layer')))
        self.add_selected_parameter()
        self.addParameter(QgsProcessingParameterField(
            self.FIELDS, tr('Choose columns from input layer'),
            parentLayerParameterName=self.INPUT, allowMultiple=True,
            optional=True, defaultToAllFields=True))
        self.addParameter(QgsProcessingParameterCrs(
            self.OUTPUTCRS, tr('Output layer CRS')))
        self.add_output_parameters('reprojected')

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        input_layer = self.get_postgis_layer(
            parameters, self.INPUT, context, connection)
        source, geom_column = self.input_source(input_layer)
        columns = self.get_input_columns(
            parameters, self.FIELDS, context, input_layer)
        output_crs = self.parameterAsCrs(parameters, self.OUTPUTCRS, context)
        if not output_crs.isValid() or not output_crs.postgisSrid():
            raise QgsProcessingException(
                tr('Output CRS has no SRID known to PostGIS.'))
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_reproject_query(
            out_schema, out_table, source, geom_column, columns,
            self.geometry_type_name(input_layer),
            output_crs.postgisSrid()), feedback)
        feedback.setProgress(80)
        self.create_geometry_index(connection, out_schema, out_table, feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_vector_layer(
            connection, out_schema, out_table,
            f'{tr("Reprojected")} {input_layer.name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def geometry_type_name(self, layer: QgsVectorLayer) -> str:
        name = QgsWkbTypes.displayString(layer.wkbType())
        if not name or name in ('Unknown', 'NoGeometry'):
            return 'Geometry'
        return name

    def generate_reproject_query(
            self, out_schema: str, out_table: str, source: str,
            geom_column: str, columns: List[str], geometry_type: str,
            srid: int) -> str:
        return f'''
            CREATE TABLE {qualified_name(out_schema, out_table)} AS (
                SELECT {select_columns('input_table', columns)}
                    ST_Transform(input_table.{quote_identifier(geom_column)},
                        {srid})::geometry({geometry_type}, {srid}) AS "geom"
                FROM {source} AS input_table
            );
        '''

    def name(self):
        return 'vector_reproject'

    def displayName(self):
        return tr('Reproject')

    def shortDescription(self):
        return tr('Transforms geometries to another coordinate system.')

    def help_text(self):
        return tr(
            'Transforms the geometries of the input layer to the chosen '
            'coordinate reference system with ST_Transform and saves them '
            'as a new table. The geometry type stays the same and the '
            'chosen columns are copied to the result. The CRS must have an '
            'SRID known to PostGIS.')

    def group(self):
        return tr('Vector')

    def groupId(self):
        return 'vector'

    def createInstance(self):
        return PostGISToolboxVectorReproject()
