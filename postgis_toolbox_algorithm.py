# -*- coding: utf-8 -*-
import os
import textwrap
from typing import List, Tuple, Optional

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QWidget, QComboBox
from qgis.core import QgsProcessingAlgorithm, QgsProcessingException, \
    QgsProcessingParameterEnum, QgsProcessingParameterString, \
    QgsProcessingParameterBoolean, QgsProcessingOutputVectorLayer, \
    QgsProcessingOutputRasterLayer, QgsProcessingContext, \
    QgsProcessingFeedback, QgsProviderConnectionException, \
    QgsAbstractDatabaseProviderConnection, \
    QgsDataSourceUri, QgsVectorLayer, QgsRasterLayer, QgsMapLayer, \
    QgsWkbTypes, QgsFeatureRequest, Qgis, \
    QgsProcessingParameterVectorLayer, QgsProcessingParameterMultipleLayers, \
    QgsProcessingParameterRasterLayer, \
    QgsProviderRegistry, QgsProject
from qgis.gui import QgsMapLayerComboBox

from .utils import tr, get_plugin_object, remove_unsupported_chars, \
    PROCESSING_LAYERS_GROUP, quote_identifier, quote_literal, qualified_name, \
    same_database, create_connection_from_uri, plugin_dir

OVERVIEW_LEVELS = [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048]
PIXEL_TYPES = ['8BUI', '16BUI', '16BSI', '32BUI', '32BSI', '32BF', '64BF']
POSTGIS_DOCS_URL = 'https://postgis.net/docs/{0}.html'
POSTGIS_PROVIDERS = ('postgres', 'postgresraster')
LAYER_PARAMETERS = (QgsProcessingParameterVectorLayer,
                    QgsProcessingParameterRasterLayer,
                    QgsProcessingParameterMultipleLayers)
OUTPUT_TABLE, OUTPUT_VIEW, OUTPUT_MATERIALIZED_VIEW = range(3)
RELATION_KINDS = {'v': 'VIEW', 'm': 'MATERIALIZED VIEW',
                  'f': 'FOREIGN TABLE'}


def select_columns(alias: str, columns: List[str]) -> str:
    if not columns:
        return ''
    return ', '.join(
        f'{alias}.{quote_identifier(column)}' for column in columns) + ', '


class PostGISToolboxAlgorithm(QgsProcessingAlgorithm):
    INPUT = 'INPUT'
    SELECTED = 'SELECTED'
    OUTPUT = 'OUTPUT'
    DEST_SCHEMA = 'DEST_SCHEMA'
    DEST_TABLE = 'DEST_TABLE'
    OUTPUT_TYPE = 'OUTPUT_TYPE'
    OVERWRITE = 'OVERWRITE'
    LOAD_TO_PROJECT = 'LOAD_TO_PROJECT'
    HELP_PAGE = 'reference'
    HELP_URL = ''
    TABLE_OUTPUT = True
    ANY_LAYER_PARAMETERS = ()
    selection_filters = {}
    output_kind = OUTPUT_TABLE
    output_key = 'row_id'
    output_connection = None

    def help_text(self) -> str:
        return ''

    def shortHelpString(self):
        paragraphs = [self.help_text(), tr(
            'The algorithm works on the active database of PostGIS Toolbox. '
            'Input layers have to be PostGIS layers stored in it.')]
        if self.parameterDefinition(self.SELECTED) is not None:
            paragraphs.append(tr(
                'With Selected features only checked, only the features '
                'selected in the input layer are processed. The layer needs '
                'a primary key for that.'))
        if any(isinstance(definition, LAYER_PARAMETERS)
               for definition in self.parameterDefinitions()):
            paragraphs.append(tr(
                'A filter set on an input layer is respected.'))
        if self.TABLE_OUTPUT:
            paragraphs.append(tr(
                'The result is saved as a new table in the chosen schema of '
                'that database. When overwriting is enabled, an existing '
                'table or view with the same name is dropped first.'))
        if self.parameterDefinition(self.OUTPUT_TYPE) is not None:
            paragraphs.append(tr(
                'The result can also be saved as a view or a materialized '
                'view. A view is calculated again every time it is read. '
                'Both get a row number column used as the layer key.'))
        paragraphs.append(tr(
            'Every SQL statement is written to the log before it runs.'))
        return '\n'.join(
            paragraph for paragraph in paragraphs if paragraph)

    def helpUrl(self):
        return self.HELP_URL or POSTGIS_DOCS_URL.format(self.HELP_PAGE)

    def icon(self):
        return QIcon(self.svgIconPath())

    def svgIconPath(self):
        name = 'algorithm_raster.svg' if self.groupId() == 'raster' \
            else 'algorithm_vector.svg'
        return os.path.join(plugin_dir, 'icons', name)

    def createCustomParametersWidget(self, parent=None):
        try:
            from processing.gui.AlgorithmDialog import AlgorithmDialog
            dialog = AlgorithmDialog(self, False, parent)
        except ImportError:
            try:
                from processing.gui.algorithm_widget import AlgorithmWidget
                dialog = AlgorithmWidget(self, parent=parent)
            except ImportError:
                return None
        dialog.setWindowIcon(self.icon())
        self.restrict_layer_widgets(dialog)
        return dialog

    def panel_wrappers(self, dialog: QWidget) -> dict:
        panel = dialog.mainWidget() if hasattr(dialog, 'mainWidget') \
            else None
        wrappers = getattr(panel, 'wrappers', {})
        if callable(wrappers):
            wrappers = wrappers()
        if isinstance(wrappers, dict):
            return wrappers
        return {wrapper.parameterDefinition().name(): wrapper
                for wrapper in wrappers}

    def other_database_layers(self) -> List[QgsMapLayer]:
        active = get_plugin_object().db
        if active is None:
            return []
        active_uri = QgsDataSourceUri(active.uri())
        return [
            layer for layer in QgsProject.instance().mapLayers().values()
            if layer.providerType() in POSTGIS_PROVIDERS
            and self.other_database(
                active_uri, QgsDataSourceUri(layer.source()))]

    def other_database(self, active_uri: QgsDataSourceUri,
                       uri: QgsDataSourceUri) -> bool:
        both_named = bool(active_uri.database() and uri.database())
        if active_uri.service() or uri.service():
            if not active_uri.service() or not uri.service():
                return False
            if active_uri.service() != uri.service():
                return True
            return both_named and active_uri.database() != uri.database()
        if not both_named or not active_uri.host() or not uri.host():
            return False
        return uri.database() != active_uri.database() \
            or uri.host() != active_uri.host()

    def restrict_layer_widgets(self, dialog: QWidget) -> None:
        excluded = [
            name for name in QgsProviderRegistry.instance().providerList()
            if name not in POSTGIS_PROVIDERS]
        other_layers = self.other_database_layers()
        for name, wrapper in self.panel_wrappers(dialog).items():
            widget = wrapper.wrappedWidget() \
                if name not in self.ANY_LAYER_PARAMETERS else None
            if widget is None:
                continue
            for combo in widget.findChildren(QComboBox):
                if combo.inherits('QgsMapLayerComboBox'):
                    layer_combo = sip.cast(combo, QgsMapLayerComboBox)
                    layer_combo.setExcludedProviders(excluded)
                    layer_combo.setExceptedLayerList(other_layers)

    def canExecute(self):
        if get_plugin_object().db is None:
            return False, tr(
                'Set an active database in PostGIS Toolbox first.')
        return True, ''

    def add_selected_parameter(self) -> None:
        self.addParameter(QgsProcessingParameterBoolean(
            self.SELECTED, tr('Selected features only'), False))

    def prepareAlgorithm(self, parameters, context, feedback):
        self.selection_filters = {}
        if self.parameterDefinition(self.SELECTED) is None \
                or not self.parameterAsBool(
                    parameters, self.SELECTED, context):
            return True
        for layer in self.selection_layers(parameters, context):
            self.selection_filters[layer.id()] = self.selection_filter(layer)
        return True

    def selection_layers(self, parameters: dict, context) -> list:
        layer = self.parameterAsVectorLayer(parameters, self.INPUT, context)
        return [layer] if layer is not None else []

    def selection_filter(self, layer: QgsVectorLayer) -> str:
        keys = layer.primaryKeyAttributes()
        if not keys:
            raise QgsProcessingException(
                tr('Layer "{0}" has no primary key, so its selection cannot '
                   'be used.').format(layer.name()))
        if not layer.selectedFeatureCount():
            raise QgsProcessingException(
                tr('Layer "{0}" has no selected features.').format(
                    layer.name()))
        request = QgsFeatureRequest().setSubsetOfAttributes(keys).setFlags(
            QgsFeatureRequest.Flag.NoGeometry)
        rows = [
            ', '.join(self.sql_literal(feature.attribute(key))
                      for key in keys)
            for feature in layer.getSelectedFeatures(request)]
        columns = ', '.join(
            quote_identifier(layer.fields().at(key).name()) for key in keys)
        if len(keys) == 1:
            return f'{columns} IN ({", ".join(rows)})'
        values = ', '.join(f'({row})' for row in rows)
        return f'({columns}) IN ({values})'

    def sql_literal(self, value) -> str:
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        return quote_literal(str(value))

    def input_source(self, layer: QgsMapLayer,
                     selected: bool = True) -> Tuple[str, str]:
        schema, table, geom_column = self.layer_table(layer)
        source = qualified_name(schema, table)
        layer_filter = QgsDataSourceUri(layer.source()).sql()
        conditions = [f'({layer_filter})'] if layer_filter else []
        selection = self.selection_filters.get(layer.id()) if selected \
            else None
        if selection:
            conditions.append(selection)
        if conditions:
            source = f'(SELECT * FROM {source} ' \
                     f'WHERE {" AND ".join(conditions)})'
        return source, geom_column

    def add_output_parameters(self, default_table: str,
                              raster: bool = False) -> None:
        schemas = getattr(get_plugin_object(), 'schema_names', [])
        default_schema = 'public' if 'public' in schemas \
            else (schemas[0] if schemas else None)
        self.addParameter(QgsProcessingParameterEnum(
            self.DEST_SCHEMA, tr('Output schema'), options=schemas,
            defaultValue=default_schema, usesStaticStrings=True))
        self.addParameter(QgsProcessingParameterString(
            self.DEST_TABLE, tr('Output table name'),
            defaultValue=default_table))
        if not raster:
            self.addParameter(QgsProcessingParameterEnum(
                self.OUTPUT_TYPE, tr('Save result as'),
                options=[tr('Table'), tr('View'), tr('Materialized view')],
                defaultValue=OUTPUT_TABLE))
        self.addParameter(QgsProcessingParameterBoolean(
            self.OVERWRITE, tr('Overwrite table or view if exists'), True))
        self.addParameter(QgsProcessingParameterBoolean(
            self.LOAD_TO_PROJECT, tr('Add result layer to the project'),
            True))
        if raster:
            self.addOutput(QgsProcessingOutputRasterLayer(
                self.OUTPUT, tr('Output layer')))
        else:
            self.addOutput(QgsProcessingOutputVectorLayer(
                self.OUTPUT, tr('Output layer')))

    def get_connection(self) -> QgsAbstractDatabaseProviderConnection:
        active = get_plugin_object().db
        connection = create_connection_from_uri(active.uri()) \
            if active is not None else None
        if connection is None:
            raise QgsProcessingException(
                tr('Set an active database in PostGIS Toolbox first.'))
        return connection

    def execute_sql(self, connection: QgsAbstractDatabaseProviderConnection,
                    sql: str, feedback: QgsProcessingFeedback) -> list:
        feedback.pushCommandInfo(textwrap.dedent(sql).strip())
        try:
            return connection.executeSql(sql, feedback)
        except QgsProviderConnectionException as error:
            raise QgsProcessingException(f'{error}\n{sql}')

    def get_output_target(self, parameters: dict,
                          context: QgsProcessingContext) -> Tuple[str, str]:
        schema = self.parameterAsEnumString(
            parameters, self.DEST_SCHEMA, context)
        table = remove_unsupported_chars(self.parameterAsString(
            parameters, self.DEST_TABLE, context))
        if not schema or not table:
            raise QgsProcessingException(
                tr('Fill in the required fields.'))
        return schema, table

    def prepare_output_table(
            self, connection: QgsAbstractDatabaseProviderConnection,
            parameters: dict, context: QgsProcessingContext,
            feedback: QgsProcessingFeedback, schema: str, table: str,
            raster: bool = False) -> None:
        self.output_connection = connection
        self.output_kind = OUTPUT_TABLE
        if not raster and \
                self.parameterDefinition(self.OUTPUT_TYPE) is not None:
            self.output_kind = self.parameterAsEnum(
                parameters, self.OUTPUT_TYPE, context)
        kind = self.relation_kind(connection, schema, table, feedback)
        if kind is None:
            return
        if not self.parameterAsBool(parameters, self.OVERWRITE, context):
            raise QgsProcessingException(
                tr('Table or view "{0}"."{1}" already exists.').format(
                    schema, table))
        self.drop_relation(connection, schema, table, kind, feedback, raster)

    def relation_kind(self, connection: QgsAbstractDatabaseProviderConnection,
                      schema: str, table: str,
                      feedback: QgsProcessingFeedback) -> Optional[str]:
        rows = self.execute_sql(connection, f'''
            SELECT relations.relkind::text
            FROM pg_class AS relations
            JOIN pg_namespace AS namespaces
                ON namespaces.oid = relations.relnamespace
            WHERE namespaces.nspname = {quote_literal(schema)}
                AND relations.relname = {quote_literal(table)};
        ''', feedback)
        return rows[0][0] if rows else None

    def drop_relation(
            self, connection: QgsAbstractDatabaseProviderConnection,
            schema: str, table: str, kind: str,
            feedback: QgsProcessingFeedback, raster: bool = False) -> None:
        if raster:
            overviews = self.execute_sql(connection, f'''
                SELECT o_table_schema, o_table_name
                FROM raster_overviews
                WHERE r_table_schema = {quote_literal(schema)}
                    AND r_table_name = {quote_literal(table)};
            ''', feedback)
            for overview_schema, overview_table in overviews:
                overview = qualified_name(overview_schema, overview_table)
                self.execute_sql(
                    connection, f'DROP TABLE IF EXISTS {overview};', feedback)
        self.execute_sql(
            connection, f'DROP {RELATION_KINDS.get(kind, "TABLE")} IF EXISTS '
            f'{qualified_name(schema, table)} CASCADE;', feedback)

    def output_statement(self, schema: str, table: str, select: str) -> str:
        name = qualified_name(schema, table)
        select = textwrap.dedent(select).strip()
        if self.output_kind == OUTPUT_TABLE:
            return f'CREATE TABLE {name} AS (\n{select}\n);'
        self.output_key = self.free_column_name(select)
        kind = RELATION_KINDS[
            'v' if self.output_kind == OUTPUT_VIEW else 'm']
        return f'CREATE {kind} {name} AS\n' \
               f'SELECT row_number() OVER () AS ' \
               f'{quote_identifier(self.output_key)}, result.*\n' \
               f'FROM (\n{select}\n) AS result;'

    def free_column_name(self, select: str) -> str:
        try:
            columns = self.output_connection.execSql(
                f'SELECT result.* FROM (SELECT 1) AS one_row '
                f'LEFT JOIN ({select}) AS result ON FALSE;').columns()
        except QgsProviderConnectionException as error:
            raise QgsProcessingException(f'{error}\n{select}')
        name, position = 'row_id', 1
        while name in columns:
            position += 1
            name = f'row_id_{position}'
        return name

    def get_postgis_layer(
            self, parameters: dict, name: str, context: QgsProcessingContext,
            connection: QgsAbstractDatabaseProviderConnection,
            raster: bool = False) -> QgsMapLayer:
        if raster:
            layer = self.parameterAsRasterLayer(parameters, name, context)
        else:
            layer = self.parameterAsVectorLayer(parameters, name, context)
        if layer is None:
            raise QgsProcessingException(
                self.invalidSourceError(parameters, name))
        self.check_postgis_layer(layer, connection)
        return layer

    def check_postgis_layer(
            self, layer: QgsMapLayer,
            connection: QgsAbstractDatabaseProviderConnection) -> None:
        origin = f'{layer.providerType()}: {layer.publicSource()}'
        if layer.providerType() not in POSTGIS_PROVIDERS:
            raise QgsProcessingException(
                tr('Layer "{0}" is not a PostGIS layer ({1}).').format(
                    layer.name(), origin))
        layer_uri = QgsDataSourceUri(layer.source())
        layer_connection = create_connection_from_uri(
            layer_uri.connectionInfo(False))
        if layer_connection is not None and not same_database(
                layer_connection, connection):
            raise QgsProcessingException(
                tr('Layer "{0}" is not stored in the active database ({1}).')
                .format(layer.name(), origin))

    def layer_table(self, layer: QgsMapLayer) -> Tuple[str, str, str]:
        uri = QgsDataSourceUri(layer.source())
        return uri.schema(), uri.table(), uri.geometryColumn() or 'rast'

    def get_input_columns(self, parameters: dict, name: str,
                          context: QgsProcessingContext,
                          layer: QgsVectorLayer) -> List[str]:
        columns = self.parameterAsFields(parameters, name, context)
        return columns or [field.name() for field in layer.fields()]

    def output_geometry_type(self, layer: QgsVectorLayer,
                             single: bool) -> str:
        geometry_type = layer.geometryType()
        if geometry_type == Qgis.GeometryType.Point:
            type_name = 'POINT'
        elif geometry_type == Qgis.GeometryType.Line:
            type_name = 'LINESTRING'
        else:
            type_name = 'POLYGON'
        return type_name if single else f'MULTI{type_name}'

    def collection_type(self, layer: QgsVectorLayer) -> int:
        geometry_type = layer.geometryType()
        if geometry_type == Qgis.GeometryType.Point:
            return 1
        if geometry_type == Qgis.GeometryType.Line:
            return 2
        return 3

    def create_geometry_index(
            self, connection: QgsAbstractDatabaseProviderConnection,
            schema: str, table: str, feedback: QgsProcessingFeedback,
            column: str = 'geom') -> None:
        if self.output_kind == OUTPUT_VIEW:
            return
        if self.output_kind == OUTPUT_MATERIALIZED_VIEW:
            key_index = quote_identifier(f'{table}_{self.output_key}_idx')
            self.execute_sql(connection, f'''
                CREATE UNIQUE INDEX {key_index}
                ON {qualified_name(schema, table)}
                ({quote_identifier(self.output_key)});
            ''', feedback)
        self.execute_sql(connection, f'''
            CREATE INDEX {quote_identifier(f'{table}_{column}_idx')}
            ON {qualified_name(schema, table)}
            USING GIST ({quote_identifier(column)});
        ''', feedback)

    def output_wkb_types(
            self, connection: QgsAbstractDatabaseProviderConnection,
            schema: str, table: str,
            feedback: QgsProcessingFeedback) -> List[Qgis.WkbType]:
        rows = self.execute_sql(connection, f'''
            SELECT DISTINCT GeometryType("geom")
            FROM {qualified_name(schema, table)}
            WHERE "geom" IS NOT NULL;
        ''', feedback)
        wkb_types = [QgsWkbTypes.parseType(row[0]) for row in rows if row[0]]
        return [wkb_type for wkb_type in wkb_types
                if wkb_type != Qgis.WkbType.Unknown]

    def create_output_vector_layer(
            self, connection: QgsAbstractDatabaseProviderConnection,
            schema: str, table: str, name: str,
            wkb_type: Optional[Qgis.WkbType] = None) -> QgsVectorLayer:
        uri = QgsDataSourceUri(connection.uri())
        uri.setDataSource(schema, table, 'geom')
        if self.output_kind != OUTPUT_TABLE:
            uri.setKeyColumn(self.output_key)
        if wkb_type is not None:
            uri.setWkbType(wkb_type)
        layer = QgsVectorLayer(uri.uri(False), name, 'postgres')
        if not layer.isValid():
            raise QgsProcessingException(
                tr('Output layer "{0}" is not valid.').format(name))
        return layer

    def create_output_raster_layer(
            self, connection: QgsAbstractDatabaseProviderConnection,
            schema: str, table: str, name: str) -> QgsRasterLayer:
        uri = QgsDataSourceUri(connection.uri())
        uri.setSchema(schema)
        uri.setTable(table)
        uri.setGeometryColumn('rast')
        layer = QgsRasterLayer(uri.uri(False), name, 'postgresraster')
        if not layer.isValid():
            raise QgsProcessingException(
                tr('Output layer "{0}" is not valid.').format(name))
        return layer

    def register_output_layers(self, layers: List[QgsMapLayer],
                               parameters: dict,
                               context: QgsProcessingContext) -> str:
        load_to_project = self.parameterAsBool(
            parameters, self.LOAD_TO_PROJECT, context)
        for position, layer in enumerate(layers):
            context.temporaryLayerStore().addMapLayer(layer)
            if load_to_project:
                details = QgsProcessingContext.LayerDetails(
                    layer.name(), context.project(),
                    self.OUTPUT if position == 0 else '')
                details.groupName = PROCESSING_LAYERS_GROUP
                context.addLayerToLoadOnCompletion(layer.id(), details)
        return layers[0].id()

    def finish_raster_table(
            self, connection: QgsAbstractDatabaseProviderConnection,
            schema: str, table: str, overviews: bool,
            feedback: QgsProcessingFeedback, column: str = 'rast') -> None:
        self.execute_sql(connection, f'''
            CREATE INDEX {quote_identifier(f'{table}_{column}_gist_idx')}
            ON {qualified_name(schema, table)}
            USING GIST (ST_ConvexHull({quote_identifier(column)}));
        ''', feedback)
        self.execute_sql(connection, f'''
            SELECT AddRasterConstraints(
                {quote_literal(schema)}, {quote_literal(table)},
                {quote_literal(column)},
                TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, FALSE, TRUE, TRUE, TRUE,
                TRUE, TRUE);
        ''', feedback)
        if not overviews:
            return
        for position, level in enumerate(OVERVIEW_LEVELS):
            if feedback.isCanceled():
                return
            overview_table = f'o_{level}_{table}'
            self.execute_sql(connection, f'DROP TABLE IF EXISTS '
                             f'{qualified_name(schema, overview_table)};',
                             feedback)
            self.execute_sql(connection, f'''
                SELECT ST_CreateOverview(
                    {quote_literal(qualified_name(schema, table))},
                    {quote_literal(column)}, {level}, 'Lanczos');
            ''', feedback)
            self.execute_sql(connection, f'''
                ALTER TABLE {qualified_name(schema, overview_table)}
                ADD COLUMN rid bigserial PRIMARY KEY;
            ''', feedback)
            index_name = quote_identifier(
                f'{overview_table}_{column}_gist_idx')
            self.execute_sql(connection, f'''
                CREATE INDEX {index_name}
                ON {qualified_name(schema, overview_table)}
                USING GIST (ST_ConvexHull({quote_identifier(column)}));
            ''', feedback)
            feedback.setProgress(
                70 + 30 * (position + 1) / len(OVERVIEW_LEVELS))
