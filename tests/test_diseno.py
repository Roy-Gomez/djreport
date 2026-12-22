"""Pruebas del diseñador visual (diseno.json → HTML) y de las conexiones/consultas SQL del estudio."""

import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader

from djreport import diseno, generar, navegador, renderizar_html
from djreport.errores import ErrorDocumento
from djreport.estudio import conexiones
from djreport.estudio.servidor import crear_servidor

from .test_djreport import CasoBase, ConRaizTemporal, crear_plantilla


def modelo():
    base = diseno.diseno_ejemplo('Reporte')
    return base


class GeneradorTests(CasoBase):
    def test_normalizar_rechaza_lo_que_no_es_un_diseno(self):
        for malo, mensaje in [
            ('{no es json', 'no es JSON válido'),
            ('[]', 'debe ser un objeto'),
            ({'bandas': [{'tipo': 'portada'}]}, 'Tipo de banda desconocido'),
            ({'bandas': [{'tipo': 'titulo'}, {'tipo': 'titulo'}]}, 'Solo puede haber una banda'),
            ({'bandas': [{'tipo': 'titulo', 'elementos': [{'tipo': 'campo', 'texto': 'a }} <script>'}]}]}, 'sin llaves'),
            ({'bandas': [{'tipo': 'titulo', 'elementos': [{'tipo': 'texto', 'color': 'red;x:y'}]}]}, 'color no válido'),
            ({'bandas': [{'tipo': 'titulo', 'elementos': [{'tipo': 'campo', 'texto': 'a', 'formato': "x}}{{y"}]}]}, 'formato no válido'),
            ({'bandas': [{'tipo': 'titulo', 'elementos': [{'tipo': 'pagina'}]}]}, 'solo funciona en el pie'),
            ({'bandas': [{'tipo': 'detalle', 'variable': 'Fila 1'}]}, 'variable'),
        ]:
            with self.subTest(malo=malo), self.assertRaisesMessage(ErrorDocumento, mensaje):
                diseno.normalizar(malo)

    def test_diseno_vacio_parte_de_uno_inicial(self):
        self.assertTrue(diseno.normalizar('{}')['bandas'])

    def test_bandas_salen_en_orden_y_cada_elemento_queda_escapado(self):
        d = {'bandas': [
            {'tipo': 'resumen', 'alto': 30, 'elementos': [{'tipo': 'campo', 'texto': 'total', 'formato': 'numero(2)'}]},
            {'tipo': 'titulo', 'alto': 40, 'elementos': [{'tipo': 'texto', 'texto': 'Hola {{ 7*7 }} <b>'}]},
        ]}
        self.assertEqual([b['tipo'] for b in diseno.normalizar(d)['bandas']], ['titulo', 'resumen'])
        html = diseno.generar(d)[diseno.ARCHIVO_PLANTILLA]
        self.assertLess(html.index('banda-titulo'), html.index('banda-resumen'))
        # el texto fijo va como literal Jinja: ni ejecuta llaves ni inyecta HTML
        self.assertIn('{{ "Hola {{ 7*7 }} <b>" | saltos }}', html)

    def test_pie_y_configuracion(self):
        d = diseno.diseno_ejemplo()
        archivos = diseno.archivos_generados(d, json.dumps({'receta': 'pdf', 'pdf': {'margenes': {'abajo': '2mm'}}}))
        configuracion = json.loads(archivos['configuracion.json'])
        self.assertEqual(configuracion['pdf']['pie'], 'pie.html.j2')
        self.assertGreaterEqual(diseno.px(configuracion['pdf']['margenes']['abajo']), 24)  # cabe la banda de pie
        self.assertIn('class="pageNumber"', archivos['pie.html.j2'])
        # sin banda de pie, el pie que puso el diseñador se quita
        sin_pie = {**d, 'bandas': [b for b in d['bandas'] if b['tipo'] != 'pie']}
        quitado = diseno.archivos_generados(sin_pie, archivos['configuracion.json'])
        self.assertIsNone(quitado['pie.html.j2'])
        self.assertNotIn('pie', json.loads(quitado['configuracion.json'])['pdf'])

    def test_unidades_y_tamano_de_pagina(self):
        self.assertAlmostEqual(diseno.px('25.4mm'), 96)
        self.assertAlmostEqual(diseno.px('1in'), 96)
        ancho, alto, margenes = diseno.tamano_pagina({'formato': 'Letter', 'horizontal': True, 'margenes': {'izquierda': '1in'}})
        self.assertEqual((ancho, alto), (1056, 816))
        self.assertEqual(margenes['izquierda'], 96)


class DisenoEnElMotorTests(ConRaizTemporal):
    def crear(self, d=None, extras=None):
        d = d or diseno.diseno_ejemplo('Reporte')
        return crear_plantilla(
            self.raiz, 'demo', plantilla='<p>viejo</p>', ejemplo=diseno.datos_ejemplo('Reporte'),
            configuracion={'receta': 'pdf', 'pdf': {'formato': 'A4'}},
            extras={'diseno.json': json.dumps(d), **(extras or {})})

    def test_renderiza_el_diseno_aunque_el_html_en_disco_sea_otro(self):
        self.crear()
        html = renderizar_html('demo', diseno.datos_ejemplo('Reporte'), self.raiz)
        self.assertIn('Reporte', html)
        self.assertIn('Teclado y mouse inal', html)
        self.assertIn('8,517.20', html)
        self.assertNotIn('viejo', html)

    def test_ejecutar_con_diseno_sin_guardar(self):
        carpeta = self.crear()
        editado = diseno.diseno_ejemplo('Reporte')
        editado['bandas'][0]['elementos'][0] = {'tipo': 'texto', 'x': 0, 'y': 0, 'ancho': 200, 'alto': 20, 'texto': 'EDITADO'}
        html = renderizar_html('demo', {}, self.raiz, {'diseno.json': json.dumps(editado)})
        self.assertIn('EDITADO', html)
        self.assertNotIn('EDITADO', (carpeta / 'diseno.json').read_text(encoding='utf-8'))

    def test_condiciones_y_codigo_libre(self):
        d = {'codigo_previo': '{% set doble = valor * 2 %}', 'bandas': [{'tipo': 'titulo', 'alto': 50, 'elementos': [
            {'tipo': 'campo', 'texto': 'doble'},
            {'tipo': 'texto', 'texto': 'SECRETO', 'mostrar_si': 'visible'},
            {'tipo': 'codigo', 'texto': '{% for n in [1, 2, 3] %}<i>{{ n }}</i>{% endfor %}'},
        ]}]}
        self.crear(d)
        html = renderizar_html('demo', {'valor': 21, 'visible': False}, self.raiz)
        self.assertIn('>42<', html)
        self.assertNotIn('SECRETO', html)
        self.assertIn('<i>1</i><i>2</i><i>3</i>', html)
        self.assertIn('SECRETO', renderizar_html('demo', {'valor': 1, 'visible': True}, self.raiz))

    def test_banda_detalle_sin_datos_no_falla(self):
        self.crear()
        html = renderizar_html('demo', {'titulo': 'x'}, self.raiz)
        self.assertIn('banda-columnas', html)       # el encabezado sale aunque no haya filas
        self.assertNotIn('banda-detalle', html)     # y el detalle da cero filas


class GruposYQrTests(ConRaizTemporal):
    def _diseno(self):
        el = lambda tipo, texto, x=0: {'tipo': tipo, 'texto': texto, 'x': x, 'y': 0, 'ancho': 120, 'alto': 18}
        return {'bandas': [
            {'tipo': 'cabecera', 'alto': 20, 'elementos': [el('texto', 'CABECERA-PAGINA')]},
            {'tipo': 'grupo_enc', 'alto': 20, 'expresion': 'fila.cliente', 'elementos': [el('campo', 'fila.cliente')]},
            {'tipo': 'detalle', 'alto': 20, 'lista': 'items', 'variable': 'fila', 'elementos': [el('campo', 'fila.monto')]},
            {'tipo': 'grupo_pie', 'alto': 20, 'expresion': 'fila.cliente',
             'elementos': [el('campo', "'Subtotal ' ~ fila.cliente ~ ': ' ~ (items | selectattr('cliente', 'equalto', fila.cliente) | sum(attribute='monto'))")]},
            {'tipo': 'resumen', 'alto': 60, 'elementos': [el('qr', "'https://ejemplo.pe/' ~ numero")]},
        ]}

    def test_grupos_repiten_encabezado_y_pie_por_cliente(self):
        crear_plantilla(self.raiz, 'g', plantilla='<p/>', configuracion={'receta': 'pdf', 'pdf': {'formato': 'A4'}},
                        extras={'diseno.json': json.dumps(self._diseno())})
        d = {'numero': 7, 'items': [{'cliente': 'A', 'monto': 1}, {'cliente': 'A', 'monto': 2}, {'cliente': 'B', 'monto': 5}]}
        html = renderizar_html('g', d, self.raiz, {'diseno.json': json.dumps(self._diseno())})
        self.assertEqual(html.count('CABECERA-PAGINA'), 1)
        self.assertIn('Subtotal A: 3', html)
        self.assertIn('Subtotal B: 5', html)
        self.assertLess(html.index('Subtotal A'), html.index('Subtotal B'))
        self.assertIn('data:image/svg+xml;base64,', html)

    def test_grupo_sin_detalle_o_sin_expresion_se_rechaza(self):
        with self.assertRaisesRegex(ErrorDocumento, 'necesitan una banda Detalle'):
            diseno.normalizar({'bandas': [{'tipo': 'grupo_enc', 'expresion': 'a'}]})
        with self.assertRaisesRegex(ErrorDocumento, 'expresión de agrupación'):
            diseno.normalizar({'bandas': [{'tipo': 'detalle'}, {'tipo': 'grupo_pie'}]})


class DisenoPdfTests(ConRaizTemporal):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not navegador.chromium_disponible():
            raise unittest.SkipTest('Chromium de Playwright no está instalado.')

    def test_pdf_repite_columnas_y_numera_paginas(self):
        d = diseno.diseno_ejemplo('Reporte')
        d['bandas'] = [b for b in d['bandas'] if b['tipo'] != 'resumen']
        crear_plantilla(self.raiz, 'largo', plantilla='x', configuracion={'receta': 'pdf', 'pdf': {'formato': 'A4'}},
                        extras={'diseno.json': json.dumps(d)})
        datos = {'titulo': 'Reporte largo', 'cliente': 'ACME', 'fecha': '2026-01-15',
                 'items': [{'descripcion': f'Producto {i}', 'cantidad': 1, 'precio': '1.00', 'importe': '1.00'} for i in range(1, 101)]}
        paginas = PdfReader(io.BytesIO(generar('largo', datos, self.raiz).contenido)).pages
        self.assertGreaterEqual(len(paginas), 2)
        for numero, pagina in enumerate(paginas, 1):
            texto = pagina.extract_text()
            self.assertIn('Descripci', texto)                       # la cabecera de columnas se repite
            self.assertIn(f'Página {numero} de {len(paginas)}', texto)
        self.assertIn('Producto 100', paginas[-1].extract_text())


class ConEstudio(ConRaizTemporal):
    def setUp(self):
        super().setUp()
        self.servidor = crear_servidor(0, raiz=self.raiz)
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)
        self.base = f'http://127.0.0.1:{self.servidor.server_address[1]}'

    def pedir(self, ruta, cuerpo=None, escritura=True):
        cabeceras = {'X-Estudio-Documentos': '1'} if escritura else {}
        datos = None
        if cuerpo is not None:
            datos = json.dumps(cuerpo).encode('utf-8')
            cabeceras['Content-Type'] = 'application/json'
        peticion = urllib.request.Request(self.base + ruta, data=datos, headers=cabeceras)
        try:
            with urllib.request.urlopen(peticion, timeout=30) as respuesta:
                return respuesta.status, respuesta.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def json(self, ruta, cuerpo=None, estado=200):
        codigo, datos = self.pedir(ruta, cuerpo, escritura=cuerpo is not None)
        self.assertEqual(codigo, estado, datos[:300])
        return json.loads(datos)


class EstudioDisenoTests(ConEstudio):
    def test_nueva_plantilla_de_diseno_y_ciclo_completo(self):
        creada = self.json('/api/plantillas', {'area': 'PRUEBAS', 'codigo': 'visual', 'tipo': 'diseno'}, 201)
        self.assertEqual(creada['codigo'], 'visual')
        carpeta = self.raiz / 'PRUEBAS' / 'visual'
        self.assertEqual(sorted(p.name for p in carpeta.iterdir()),
                         ['configuracion.json', 'diseno.json', 'ejemplo.json', 'pie.html.j2', 'plantilla.html.j2'])
        arbol = self.json('/api/arbol')
        self.assertTrue(arbol[0]['plantillas'][0]['diseno'])
        # guardar el diseño regenera el HTML y el pie
        d = json.loads((carpeta / 'diseno.json').read_text(encoding='utf-8'))
        d['bandas'][0]['elementos'][0]['texto'] = 'titulo | upper'
        d['bandas'][0]['elementos'].append({'tipo': 'texto', 'x': 0, 'y': 70, 'ancho': 100, 'alto': 18, 'texto': 'MARCA-NUEVA'})
        self.json('/api/guardar', {'codigo': 'visual', 'archivos': {'diseno.json': json.dumps(d)}})
        self.assertIn('MARCA-NUEVA', (carpeta / 'plantilla.html.j2').read_text(encoding='utf-8'))
        # ejecutar con lo editado sin guardar
        d['bandas'][0]['elementos'][-1]['texto'] = 'SIN-GUARDAR'
        codigo, html = self.pedir('/api/ejecutar', {'codigo': 'visual', 'salida': 'html', 'cambios': {'diseno.json': json.dumps(d)}})
        self.assertEqual(codigo, 200)
        self.assertIn('SIN-GUARDAR', html.decode('utf-8'))
        # la pestaña «Código»
        codigo_generado = self.json('/api/diseno/codigo', {'codigo': 'visual', 'diseno': json.dumps(d)})
        self.assertEqual(sorted(codigo_generado['archivos']), ['pie.html.j2', 'plantilla.html.j2'])
        self.assertIn('SIN-GUARDAR', codigo_generado['archivos']['plantilla.html.j2'])
        # un diseño roto se explica, no revienta
        estado, cuerpo = self.pedir('/api/diseno/codigo', {'codigo': 'visual', 'diseno': '{"bandas": [{"tipo": "x"}]}'})
        self.assertEqual(estado, 422)
        self.assertIn('Tipo de banda', json.loads(cuerpo)['mensaje'])
        # pasar a código libre
        self.json('/api/desvincular', {'codigo': 'visual'})
        self.assertFalse((carpeta / 'diseno.json').exists())
        self.assertIn('MARCA-NUEVA', (carpeta / 'plantilla.html.j2').read_text(encoding='utf-8'))
        self.assertEqual(self.pedir('/api/desvincular', {'codigo': 'visual'})[0], 400)
        self.assertEqual(self.pedir('/api/desvincular', {'codigo': 'visual', 'nombre': 'configuracion.json'})[0], 400)

    def test_los_recursos_estaticos_del_disenador(self):
        for ruta, tipo in [('/disenador.js', 'javascript'), ('/disenador.css', 'text/css'), ('/conexiones.js', 'javascript')]:
            codigo, cuerpo = self.pedir(ruta, escritura=False)
            self.assertEqual(codigo, 200)
            self.assertGreater(len(cuerpo), 500)
        self.assertIn('/disenador.js', self.pedir('/', escritura=False)[1].decode('utf-8'))


class ConSqlite(ConEstudio):
    def setUp(self):
        super().setUp()
        self.archivo = self.raiz / 'negocio.sqlite3'
        with closing(sqlite3.connect(self.archivo)) as base:
            base.executescript("""
                CREATE TABLE clientes (id INTEGER PRIMARY KEY, nombre TEXT, ruc TEXT);
                CREATE TABLE facturas (id INTEGER PRIMARY KEY, cliente_id INTEGER, emision TEXT, total NUMERIC);
                CREATE TABLE items (factura_id INTEGER, descripcion TEXT, cantidad INTEGER, importe NUMERIC);
                INSERT INTO clientes VALUES (1, 'ACME S.A.C.', '20111111111'), (2, 'Otra E.I.R.L.', '20222222222');
                INSERT INTO facturas VALUES (10, 1, '2026-01-15', 118.00), (11, 2, '2026-02-01', 50.00);
                INSERT INTO items VALUES (10, 'Teclado', 2, 80.00), (10, 'Mouse', 1, 38.00), (11, 'Cable', 5, 50.00);
            """)
            base.commit()
        self.perfiles = self.raiz / 'conexiones.json'
        entorno = patch.dict(os.environ, DJREPORT_CONEXIONES=str(self.perfiles))
        entorno.start()
        self.addCleanup(entorno.stop)
        crear_plantilla(self.raiz, 'doc', '<p>{{ cliente_nombre }}</p>', ejemplo={})

    def con(self, accion, **resto):
        return self.pedir('/api/conexiones', {'codigo': 'doc', 'accion': accion, **resto})

    def consulta(self, accion, fuente):
        codigo, cuerpo = self.con(accion, fuente=fuente)
        return codigo, json.loads(cuerpo)


class ConexionesGuardadasTests(ConSqlite):
    def guardar(self, **perfil):
        return self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'perfil_guardar', 'perfil': {
            'nombre': 'Negocio', 'motor': 'sqlite', 'archivo': str(self.archivo), **perfil}})

    def test_crear_probar_conectar_y_borrar(self):
        self.assertEqual(self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'catalogo'})['perfiles'], [])
        guardado = self.guardar()
        self.assertEqual(guardado['nombre'], 'Negocio')
        self.assertNotIn(str(self.archivo), json.dumps(guardado))
        catalogo = self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'catalogo'})
        self.assertEqual([p['nombre'] for p in catalogo['perfiles']], ['Negocio'])
        self.assertNotIn(str(self.archivo), json.dumps(catalogo))
        self.assertTrue(catalogo['motores']['sqlite']['disponible'])
        probada = self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'probar', 'fuente': {'conexion': 'Negocio'}})
        self.assertEqual((probada['ok'], probada['tablas']), (True, 3))
        sesion = self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'conectar', 'fuente': {'conexion': 'Negocio'}})
        self.assertEqual(sorted(sesion['tablas']), ['clientes', 'facturas', 'items'])
        esquema = self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'esquema', 'fuente': {'conexion': 'Negocio', 'sesion': sesion['sesion']}})
        self.assertEqual({t['tabla']: t['columnas'] for t in esquema}['clientes'], ['id', 'nombre', 'ruc'])
        self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'perfil_borrar', 'nombre': 'Negocio'})
        self.assertEqual(self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'catalogo'})['perfiles'], [])

    def test_validacion_del_formulario(self):
        for perfil, mensaje in [
            ({'nombre': '  '}, 'Nombre de conexión'),
            ({'nombre': 'empresa'}, 'Nombre de conexión'),
            ({'archivo': str(self.raiz / 'no-existe.db')}, 'No existe ese archivo'),
            ({'motor': 'oracle'}, 'tipo de base'),
            ({'motor': 'postgresql', 'host': 'a b', 'base': 'x', 'usuario': 'u'}, 'Servidor no válido'),
            ({'motor': 'postgresql', 'puerto': '99999', 'base': 'x', 'usuario': 'u'}, 'puerto'),
            ({'motor': 'postgresql', 'esquema': 'pg_catalog', 'base': 'x', 'usuario': 'u'}, 'esquema'),
            ({'motor': 'mysql', 'base': '', 'usuario': 'u'}, 'base de datos y el usuario'),
        ]:
            with self.subTest(perfil=perfil):
                estado, cuerpo = self.pedir('/api/conexiones', {'codigo': 'doc', 'accion': 'perfil_guardar', 'perfil': {
                    'nombre': 'Negocio', 'motor': 'sqlite', 'archivo': str(self.archivo), **perfil}})
                self.assertEqual(estado, 422)
                self.assertIn(mensaje, json.loads(cuerpo)['mensaje'])

    def test_la_contrasena_solo_se_guarda_si_se_pide(self):
        self.guardar(nombre='Remota', motor='postgresql', host='db.interna', base='erp', usuario='lector', clave='secreta')
        self.assertNotIn('secreta', self.perfiles.read_text(encoding='utf-8'))
        self.guardar(nombre='Remota', motor='postgresql', host='db.interna', base='erp', usuario='lector', clave='secreta', guardar_clave=True)
        self.assertIn('secreta', self.perfiles.read_text(encoding='utf-8'))
        catalogo = self.json('/api/conexiones', {'codigo': 'doc', 'accion': 'catalogo'})
        remota = next(p for p in catalogo['perfiles'] if p['nombre'] == 'Remota')
        self.assertTrue(remota['clave_guardada'])
        self.assertNotIn('secreta', json.dumps(catalogo))
        self.assertEqual(remota['ssl'], 'require')  # remoto: SSL exigido por defecto
        # al editar sin tocar la contraseña, se conserva
        self.guardar(nombre='Remota', motor='postgresql', host='db.interna2', base='erp', usuario='lector')
        self.assertIn('secreta', self.perfiles.read_text(encoding='utf-8'))

    def test_el_navegador_no_puede_inyectar_un_perfil_interno(self):
        self.guardar()
        fuente = {'conexion': 'Negocio', '_perfil': {'motor': 'sqlite', 'archivo': str(self.raiz / 'otra.db')}, 'tabla': 'clientes', 'campos': {'nombre': 'n'}}
        estado, cuerpo = self.pedir('/api/conexiones', {'codigo': 'doc', 'accion': 'datos', 'fuente': {**fuente, 'filtro': 'id', 'valor': '1'}})
        self.assertEqual(estado, 200)
        self.assertEqual(json.loads(cuerpo), {'n': 'ACME S.A.C.'})

    def test_sesion_caducada_o_inventada(self):
        estado, _ = self.pedir('/api/conexiones', {'codigo': 'doc', 'accion': 'tablas', 'fuente': {'conexion': 'Negocio', 'sesion': 'inventada'}})
        self.assertEqual(estado, 400)


class ConsultasSqlTests(ConSqlite):
    def setUp(self):
        super().setUp()
        self.perfiles.write_text(json.dumps({'Negocio': {'motor': 'sqlite', 'archivo': str(self.archivo)}}), encoding='utf-8')
        self.fuente = {'conexion': 'Negocio', 'modo': 'sql', 'parametros': {'id': {'tipo': 'numero', 'valor': '10'}}, 'consultas': [
            {'sql': 'SELECT c.nombre AS cliente_nombre, f.total, f.emision FROM facturas f JOIN clientes c ON c.id = f.cliente_id WHERE f.id = :id'},
            {'sql': 'SELECT descripcion, cantidad, importe FROM items WHERE factura_id = :id ORDER BY descripcion', 'lista': 'items'},
        ]}

    def test_cabecera_y_detalle_en_un_solo_juego_de_datos(self):
        estado, datos = self.consulta('datos', self.fuente)
        self.assertEqual(estado, 200)
        self.assertEqual(datos['cliente_nombre'], 'ACME S.A.C.')
        self.assertEqual(float(datos['total']), 118.0)
        self.assertEqual([f['descripcion'] for f in datos['items']], ['Mouse', 'Teclado'])

    def test_ejecuta_la_plantilla_con_la_consulta(self):
        crear_plantilla(self.raiz, 'doc2', '<p>{{ cliente_nombre }}: {% for i in items %}{{ i.descripcion }};{% endfor %}</p>', ejemplo={})
        estado, cuerpo = self.pedir('/api/ejecutar', {'codigo': 'doc2', 'salida': 'html', 'fuente': self.fuente})
        self.assertEqual((estado, cuerpo), (200, b'<p>ACME S.A.C.: Mouse;Teclado;</p>'))

    def test_vista_de_una_consulta(self):
        estado, vista = self.consulta('consulta', {**self.fuente, 'consultas': [{'sql': 'select id, nombre from clientes order by id'}]})
        self.assertEqual(estado, 200)
        self.assertEqual(vista['columnas'], ['id', 'nombre'])
        self.assertEqual(vista['filas'], [[1, 'ACME S.A.C.'], [2, 'Otra E.I.R.L.']])
        self.assertFalse(vista['truncado'])

    def test_parametros_de_texto_y_signos_de_porcentaje(self):
        fuente = {**self.fuente, 'parametros': {'q': 'ACME%'}, 'consultas': [
            {'sql': "SELECT nombre FROM clientes WHERE nombre LIKE :q AND ruc != ':ruc' -- :comentario\n", 'lista': 'filas'}]}
        estado, datos = self.consulta('datos', fuente)
        self.assertEqual((estado, datos), (200, {'filas': [{'nombre': 'ACME S.A.C.'}], 'parametros': {'q': 'ACME%'}}))
        self.assertEqual(conexiones.parametros_de("select ':no', \"x:no\", a::int, :si, :si, :otro -- :nop"), ['si', 'otro'])

    def test_errores_comprensibles(self):
        casos = [
            ({'consultas': [{'sql': 'DELETE FROM clientes'}]}, 'SELECT o WITH'),
            ({'consultas': [{'sql': 'SELECT 1; DROP TABLE clientes'}]}, 'una sola sentencia'),
            ({'consultas': [{'sql': 'WITH x AS (SELECT 1) INSERT INTO clientes VALUES (3,1,1)'}]}, 'instrucción no permitida'),
            ({'consultas': [{'sql': 'SELECT * FROM no_existe'}]}, 'no such table'),
            ({'consultas': [{'sql': 'SELECT * FROM clientes WHERE id = :id'}], 'parametros': {}}, 'Falta el valor del parámetro :id'),
            ({'consultas': [{'sql': 'SELECT * FROM clientes WHERE id = :id'}], 'parametros': {'id': {'tipo': 'numero', 'valor': 'abc'}}}, 'no es un número'),
            ({'consultas': [{'sql': 'SELECT * FROM clientes'}]}, 'indica una lista de destino'),
            ({'consultas': [{'sql': 'SELECT * FROM clientes WHERE id = 99'}]}, 'no devolvió filas'),
            ({'consultas': [{'sql': 'SELECT 1 AS a'}, {'sql': 'SELECT 2 AS a'}]}, 'usa un alias'),
            ({'consultas': []}, 'entre 1 y 8'),
        ]
        for cambios, mensaje in casos:
            with self.subTest(cambios=cambios):
                estado, respuesta = self.consulta('datos', {**self.fuente, 'parametros': {}, **cambios})
                self.assertEqual(estado, 422)
                self.assertRegex(respuesta['mensaje'], mensaje)

    def test_la_base_sigue_intacta(self):
        for sql in ['SELECT 1', 'PRAGMA writable_schema=ON', "ATTACH DATABASE 'x.db' AS x"]:
            self.consulta('datos', {**self.fuente, 'consultas': [{'sql': sql, 'lista': 'a'}], 'parametros': {}})
        with closing(sqlite3.connect(self.archivo)) as base:
            self.assertEqual(base.execute('SELECT count(*) FROM clientes').fetchone()[0], 2)
        self.assertFalse((self.raiz / 'x.db').exists())

    def test_tope_de_filas(self):
        with patch.object(conexiones, '_MAXIMO_SQL', 2):
            estado, respuesta = self.consulta('datos', {**self.fuente, 'parametros': {}, 'consultas': [
                {'sql': 'SELECT * FROM items', 'lista': 'items'}]})
        self.assertEqual(estado, 422)
        self.assertIn('más de 2 filas', respuesta['mensaje'])

    def test_fuente_json_no_admite_contrasenas(self):
        crear_plantilla(self.raiz, 'conf', '<p></p>', ejemplo={})
        malo = json.dumps({'conexion': 'Negocio', 'clave': 'x'})
        self.assertEqual(self.pedir('/api/guardar', {'codigo': 'conf', 'archivos': {'fuente.json': malo}})[0], 422)
        bueno = json.dumps({'conexion': 'Negocio', 'modo': 'sql', 'consultas': []})
        self.assertEqual(self.pedir('/api/guardar', {'codigo': 'conf', 'archivos': {'fuente.json': bueno}})[0], 200)
        self.json('/api/desvincular', {'codigo': 'conf', 'nombre': 'fuente.json'})
        self.assertFalse((self.raiz / 'PRUEBAS' / 'conf' / 'fuente.json').exists())


if __name__ == '__main__':
    unittest.main()
