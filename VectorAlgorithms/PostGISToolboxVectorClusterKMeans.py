# -*- coding: utf-8 -*-
from typing import List

from qgis.core import QgsProcessingParameterVectorLayer, \
    QgsProcessingParameterField, QgsProcessingParameterNumber

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    quote_identifier, select_columns
from ..utils import tr


class PostGISToolboxVectorClusterKMeans(PostGISToolboxAlgorithm):
    HELP_PAGE = 'ST_ClusterKMeans'
    INPUT = 'INPUT'
    FIELDS = 'FIELDS'
    CLUSTERS = 'CLUSTERS'

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.INPUT, tr('Input layer')))
        self.add_selected_parameter()
        self.addParameter(QgsProcessingParameterField(
            self.FIELDS, tr('Choose columns from input layer'),
            parentLayerParameterName=self.INPUT, allowMultiple=True,
            optional=True, defaultToAllFields=True))
        self.addParameter(QgsProcessingParameterNumber(
            self.CLUSTERS, tr('Number of clusters'),
            type=QgsProcessingParameterNumber.Type.Integer, defaultValue=5,
            minValue=1))
        self.add_output_parameters('cluster_kmeans')

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        input_layer = self.get_postgis_layer(
            parameters, self.INPUT, context, connection)
        source, geom_column = self.input_source(input_layer)
        columns = self.get_input_columns(
            parameters, self.FIELDS, context, input_layer)
        clusters = self.parameterAsInt(parameters, self.CLUSTERS, context)
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_cluster_query(
            out_schema, out_table, source, geom_column, columns, clusters),
            feedback)
        feedback.setProgress(80)
        self.create_geometry_index(connection, out_schema, out_table, feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_vector_layer(
            connection, out_schema, out_table,
            f'{tr("Cluster")} {input_layer.name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def generate_cluster_query(
            self, out_schema: str, out_table: str, source: str,
            geom_column: str, columns: List[str], clusters: int) -> str:
        geometry = f'input_table.{quote_identifier(geom_column)}'
        return self.output_statement(out_schema, out_table, f'''
            SELECT {select_columns('input_table', columns)}
                ST_ClusterKMeans({geometry}, {clusters})
                    OVER () AS "cluster_id",
                {geometry} AS "geom"
            FROM {source} AS input_table
        ''')

    def name(self):
        return 'vector_cluster_kmeans'

    def displayName(self):
        return tr('Cluster (K-means)')

    def shortDescription(self):
        return tr('Splits features into a given number of clusters.')

    def help_text(self):
        return tr(
            'Splits features into the given number of clusters with '
            'ST_ClusterKMeans, so that every feature is in the cluster '
            'whose center is the closest. The result has the input features '
            'with a cluster_id column numbered from 0. With fewer features '
            'than clusters some cluster numbers stay unused.')

    def group(self):
        return tr('Vector')

    def groupId(self):
        return 'vector'

    def createInstance(self):
        return PostGISToolboxVectorClusterKMeans()
