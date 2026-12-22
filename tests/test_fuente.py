import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from decimal import Decimal
from unittest import mock

from djreport import diseno, filtros
from djreport.errores import ErrorDocumento
from djreport.estudio import conexiones, jaspersoft
from djreport.fuente import datos_de_bd

ADAPTADOR = '''<?xml version="1.0" encoding="UTF-8"?>
<jdbcDataAdapter class="net.sf.jasperreports.data.jdbc.JdbcDataAdapterImpl">
<name>Ventas</name><username>lector</username><password>secreta</password>
<url>jdbc:postgresql://db.local:5433/ventas?currentSchema=negocio</url></jdbcDataAdapter>'''


class FuenteTest(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.carpeta = Path(temporal.name)
        entorno = mock.patch.dict(os.environ, {'DJREPORT_CONEXIONES': str(self.carpeta / 'cx.json')})
        entorno.start()
        self.addCleanup(entorno.stop)

    def test_importa_de_jasper_sin_la_contrasena_ni_pisar_las_existentes(self):
        destino = self.carpeta / 'ws/.metadata/.plugins/com.jaspersoft.studio/dataAdapters'
        destino.mkdir(parents=True)
        (destino / 'dataAdapter_1').write_text(ADAPTADOR, encoding='utf-8')

        self.assertEqual(jaspersoft.importar(self.carpeta / 'ws')['importadas'], ['Ventas'])
        perfil = conexiones.resolver_perfil({'conexion': 'Ventas'})
        self.assertEqual(
            (perfil['host'], perfil['puerto'], perfil['base'], perfil['usuario'], perfil['esquema']),
            ('db.local', 5433, 'ventas', 'lector', 'negocio'))
        self.assertNotIn('secreta', (self.carpeta / 'cx.json').read_text(encoding='utf-8'))
        self.assertEqual(jaspersoft.importar(self.carpeta / 'ws')['omitidas'][0]['motivo'], 'ya existe')

    def test_datos_de_bd_usa_fuente_json_y_reemplaza_parametros(self):
        base = self.carpeta / 'b.sqlite'
        with closing(sqlite3.connect(base)) as c:
            c.execute('create table g(id int, nombre text)')
            c.execute("insert into g values (1,'uno'),(2,'dos')")
            c.commit()
        conexiones.guardar_perfil({'nombre': 'demo', 'motor': 'sqlite', 'archivo': str(base)})
        plantilla = self.carpeta / 'P/T/demo'
        plantilla.mkdir(parents=True)
        (plantilla / 'configuracion.json').write_text('{"receta":"pdf","motor":"jinja2"}')
        (plantilla / 'plantilla.html.j2').write_text('{{ nombre }}')
        (plantilla / 'fuente.json').write_text(json.dumps({
            'conexion': 'demo', 'modo': 'sql',
            'consultas': [{'sql': 'select nombre from g where id=:ID', 'lista': ''}],
            'parametros': {'ID': {'tipo': 'numero', 'valor': '1'}}}))
        raiz = self.carpeta / 'P'

        self.assertEqual(datos_de_bd('demo', raiz=raiz)['nombre'], 'uno')
        self.assertEqual(datos_de_bd('demo', {'ID': 2}, raiz=raiz)['nombre'], 'dos')
        with self.assertRaisesRegex(ErrorDocumento, 'no tiene'):
            datos_de_bd('demo', {'OTRO': 1}, raiz=raiz)

    def test_parametros_como_en_jasper_y_totales(self):
        sql = "select '$P{NO}', :A from t where x=$P{ID_GUIA}"
        self.assertEqual(conexiones.parametros_de(sql), ['A', 'ID_GUIA'])
        filas = [{'t': '10.50'}, {'t': '4.50'}, {'t': None}]
        self.assertEqual(filtros.suma(filas, 't'), 15)
        self.assertEqual(filtros.promedio(filas, 't'), Decimal('7.5'))
        self.assertEqual((filtros.minimo([], 't'), filtros.maximo(filas, 't')), (0, Decimal('10.50')))
        html = diseno.generar({'version': 1, 'bandas': [{'id': 't', 'tipo': 'titulo', 'alto': 90, 'elementos': [
            {'id': 'e', 'tipo': 'elipse', 'x': 0, 'y': 0, 'ancho': 40, 'alto': 40, 'borde': 1}]}]})
        self.assertIn('border-radius:50%', html['plantilla.html.j2'])

    def test_usa_la_contrasena_de_jasper_solo_para_el_mismo_destino(self):
        destino = self.carpeta / 'ws/.metadata/.plugins/com.jaspersoft.studio/dataAdapters'
        destino.mkdir(parents=True)
        (destino / 'dataAdapter_1').write_text(ADAPTADOR, encoding='utf-8')
        with mock.patch.dict(os.environ, {'DJREPORT_JASPER_WORKSPACE': str(self.carpeta / 'ws')}):
            jaspersoft.importar()
            self.assertEqual(conexiones.resolver_perfil({'conexion': 'Ventas'})['clave'], 'secreta')
            self.assertNotIn('secreta', (self.carpeta / 'cx.json').read_text(encoding='utf-8'))
            conexiones.guardar_perfil({'nombre': 'Ventas', 'host': 'otro.local'})
            self.assertEqual(conexiones.resolver_perfil({'conexion': 'Ventas'})['clave'], '')
