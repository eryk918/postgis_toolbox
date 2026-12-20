# -*- coding: utf-8 -*-
from typing import List

from qgis.core import QgsProcessingParameterMultipleLayers, \
    QgsProcessingParameterBoolean, QgsProcessingException, QgsProcessing, \
    QgsVectorLayer

from ..postgis_toolbox_algorithm import PostGISToolboxAlgorithm, \
    quote_identifier
from ..utils import tr

INTEGER_TYPES = {'int2', 'int4', 'int8'}
NUMERIC_TYPES = INTEGER_TYPES | {'numeric', 'float4', 'float8'}


class PostGISToolboxVectorMerge(PostGISToolboxAlgorithm):
    HELP_URL = 'https://www.postgresql.org/docs/current/queries-union.html'
    INPUT = 'INPUT'
    SINGLE = 'SINGLE'

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterMultipleLayers(
            self.INPUT, tr('Input layers'),
            QgsProcessing.SourceType.TypeVector))
        self.add_selected_parameter()
        self.addParameter(QgsProcessingParameterBoolean(
            self.SINGLE, tr('Force output as singlepart'), False))
        self.add_output_parameters('merge')

    def processAlgorithm(self, parameters, context, feedback):
        connection = self.get_connection()
        layers = self.parameterAsLayerList(parameters, self.INPUT, context)
        if not layers:
            raise QgsProcessingException(
                self.invalidSourceError(parameters, self.INPUT))
        for layer in layers:
            self.check_postgis_layer(layer, connection)
        if len({layer.geometryType() for layer in layers}) > 1:
            raise QgsProcessingException(
                tr('Input layers must have the same geometry type.'))
        single = self.parameterAsBool(parameters, self.SINGLE, context)
        out_schema, out_table = self.get_output_target(parameters, context)

        self.prepare_output_table(connection, parameters, context, feedback,
                                  out_schema, out_table)
        if feedback.isCanceled():
            return {}
        self.execute_sql(connection, self.generate_merge_query(
            out_schema, out_table, layers, layers[0].crs().postgisSrid(),
            self.output_geometry_type(layers[0], single), single), feedback)
        feedback.setProgress(80)
        self.create_geometry_index(connection, out_schema, out_table, feedback)
        if feedback.isCanceled():
            return {}

        out_layer = self.create_output_vector_layer(
            connection, out_schema, out_table,
            f'{tr("Merged")} {layers[0].name()}')
        return {
            self.OUTPUT: self.register_output_layers(
                [out_layer], parameters, context),
            self.DEST_SCHEMA: out_schema,
            self.DEST_TABLE: out_table
        }

    def selection_layers(self, parameters: dict, context) -> list:
        return self.parameterAsLayerList(parameters, self.INPUT, context)

    def generate_merge_query(
            self, out_schema: str, out_table: str,
            layers: List[QgsVectorLayer], base_srid: int,
            out_geom_type: str, single: bool) -> str:
        selects = []
        column_types = self.merged_columns(layers)
        for position, layer in enumerate(layers, start=1):
            source, geom_column = self.input_source(layer)
            alias = f'g{position}'
            columns = self.column_expressions(alias, layer, column_types)
            geom_part = f'{alias}.{quote_identifier(geom_column)}'
            if layer.crs().postgisSrid() != base_srid:
                geom_part = f'ST_Transform({geom_part}, {base_srid})'
            if single:
                geom_part = f'(ST_Dump({geom_part})).geom::geometry(' \
                            f'{out_geom_type}, {base_srid})'
            selects.append(f'''
                SELECT {columns}{geom_part} AS "geom"
                FROM {source} AS {alias}
            ''')
        return self.output_statement(out_schema, out_table, f'''
            {' UNION '.join(selects)}
        ''')

    def merged_columns(self, layers: List[QgsVectorLayer]) -> dict:
        found = {}
        for layer in layers:
            for field in layer.fields():
                found.setdefault(field.name(), set()).add(
                    field.typeName().lower() or 'text')
        return {name: self.common_type(types)
                for name, types in found.items()}

    def common_type(self, types: set) -> str:
        if len(types) == 1:
            return next(iter(types))
        if types.issubset(INTEGER_TYPES):
            return 'int8'
        if types.issubset(NUMERIC_TYPES):
            return 'numeric'
        return 'text'

    def column_expressions(self, alias: str, layer: QgsVectorLayer,
                           column_types: dict) -> str:
        layer_types = {field.name(): field.typeName().lower() or 'text'
                       for field in layer.fields()}
        parts = []
        for name, column_type in column_types.items():
            column = quote_identifier(name)
            if name not in layer_types:
                parts.append(f'NULL::{column_type} AS {column}')
            elif layer_types[name] != column_type:
                parts.append(
                    f'{alias}.{column}::{column_type} AS {column}')
            else:
                parts.append(f'{alias}.{column}')
        return ''.join(f'{part}, ' for part in parts)

    def name(self):
        return 'vector_merge'

    def displayName(self):
        return tr('Merge')

    def shortDescription(self):
        return tr('Combines several layers into one table.')

    def help_text(self):
        return tr(
            'Writes the features of all input layers to one table. The '
            'layers must have the same geometry type; layers in another '
            'coordinate system are transformed to the system of the first '
            'layer. Columns are matched by name: a column missing in a '
            'layer is left empty, and a column with different types is '
            'saved as a number when all of them are numeric, otherwise as '
            'text. Identical rows are written once.')

    def group(self):
        return tr('Vector')

    def groupId(self):
        return 'vector'

    def createInstance(self):
        return PostGISToolboxVectorMerge()
