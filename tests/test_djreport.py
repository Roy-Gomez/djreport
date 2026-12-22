"""Pruebas de DJreport: motor, recetas y estudio local.

Las que imprimen con Chromium se saltan si no está instalado (la CI no corre
`playwright install chromium`); el resto no usa navegador ni base de datos.
"""

import io
import json
import re
import tempfile
import threading
import unittest
import os
from unittest import mock
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader

from djreport import (
    ErrorConfiguracion,
    ErrorNavegador,
    ErrorPlantilla,
    PlantillaNoEncontrada,
    generar,
    generar_pdf_desde_html,
    renderizar_html,
)
from djreport import filtros, motor, navegador, registro
from djreport.estudio.servidor import crear_servidor
from djreport.recetas import pdf as receta_pdf


class CasoBase(unittest.TestCase):
    def assertRaisesMessage(self, excepcion, mensaje):  # noqa: N802 — misma firma que Django
        return self.assertRaisesRegex(excepcion, re.escape(mensaje))


def crear_plantilla(raiz, codigo, plantilla='<p>{{ nombre }}</p>', configuracion=None,
                    area='PRUEBAS', ejemplo=None, extras=None):
    carpeta = Path(raiz) / area / codigo
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / 'configuracion.json').write_text(
        json.dumps(configuracion if configuracion is not None else {'receta': 'pdf'}), encoding='utf-8')
    if plantilla is not None:
        (carpeta / 'plantilla.html.j2').write_text(plantilla, encoding='utf-8')
    if ejemplo is not None:
        (carpeta / 'ejemplo.json').write_text(json.dumps(ejemplo), encoding='utf-8')
    for nombre, contenido in (extras or {}).items():
        ruta = carpeta / nombre
        if isinstance(contenido, bytes):
            ruta.write_bytes(contenido)
        else:
            ruta.write_text(contenido, encoding='utf-8')
    return carpeta


class ConRaizTemporal(CasoBase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.raiz = Path(temporal.name)


# ── Filtros ─────────────────────────────────────────────────────────────

class FiltrosNumerosTests(CasoBase):
    def test_numero_con_miles_y_redondeo_comercial(self):
        self.assertEqual(filtros.numero(1234.5), '1,234.50')
        self.assertEqual(filtros.numero('2.675'), '2.68')
        self.assertEqual(filtros.numero(Decimal('37.5'), 3), '37.500')
        self.assertEqual(filtros.numero(None), '0.00')
        self.assertEqual(filtros.numero('no es número'), '0.00')
        self.assertEqual(filtros.numero(-1500), '-1,500.00')

    def test_cantidad_entera_o_con_decimales(self):
        self.assertEqual(filtros.cantidad(2), '2')
        self.assertEqual(filtros.cantidad('1.50'), '1.5')
        self.assertEqual(filtros.cantidad(0.125), '0.125')
        self.assertEqual(filtros.cantidad(1200), '1,200')

    def test_moneda(self):
        self.assertEqual(filtros.soles(1234.5), 'S/ 1,234.50')
        self.assertEqual(filtros.dolares(10), 'US$ 10.00')
        self.assertEqual(filtros.moneda(10, 'USD'), 'US$ 10.00')
        self.assertEqual(filtros.moneda(10, 'soles'), 'S/ 10.00')
        self.assertEqual(filtros.moneda(10, None), 'S/ 10.00')
        self.assertEqual(filtros.nombre_moneda('USD'), 'DÓLARES')


class FiltrosEnLetrasTests(CasoBase):
    def test_enteros(self):
        casos = {
            0: 'CERO', 1: 'UNO', 15: 'QUINCE', 16: 'DIECISÉIS', 21: 'VEINTIUNO', 22: 'VEINTIDÓS',
            31: 'TREINTA Y UNO', 100: 'CIEN', 101: 'CIENTO UNO', 999: 'NOVECIENTOS NOVENTA Y NUEVE',
            1000: 'MIL', 1001: 'MIL UNO', 2000: 'DOS MIL', 21000: 'VEINTIÚN MIL',
            31000: 'TREINTA Y UN MIL', 101000: 'CIENTO UN MIL', 1_000_000: 'UN MILLÓN',
            2_500_000: 'DOS MILLONES QUINIENTOS MIL', 21_000_000: 'VEINTIÚN MILLONES',
        }
        for numero, esperado in casos.items():
            with self.subTest(numero=numero):
                self.assertEqual(filtros.entero_en_letras(numero), esperado)

    def test_monto_con_centimos_y_moneda(self):
        self.assertEqual(
            filtros.en_letras('1234.5'), 'MIL DOSCIENTOS TREINTA Y CUATRO CON 50/100 SOLES')
        self.assertEqual(filtros.en_letras(0.07, 'USD'), 'CERO CON 07/100 DÓLARES')
        self.assertEqual(filtros.en_letras('99.999'), 'CIEN CON 00/100 SOLES')


class FiltrosFechasYTextoTests(CasoBase):
    def test_fechas_de_varios_tipos(self):
        self.assertEqual(filtros.fecha(date(2026, 12, 18)), '18/12/2026')
        self.assertEqual(filtros.fecha('2026-12-18'), '18/12/2026')
        self.assertEqual(filtros.fecha_larga('2026-01-05'), '5 de enero de 2026')
        self.assertEqual(filtros.fecha(None), '')
        self.assertEqual(filtros.fecha('basura'), '')

    def test_fecha_hora_con_zona_se_muestra_en_lima(self):
        utc = datetime(2026, 12, 18, 3, 30, tzinfo=timezone.utc)
        self.assertEqual(filtros.fecha_hora(utc), '17/12/2026 22:30')
        self.assertEqual(filtros.fecha_hora('2026-12-18T03:30:00Z'), '17/12/2026 22:30')

    def test_saltos_escapa_html_y_respeta_br(self):
        resultado = filtros.saltos('Línea 1<br>  <b>dos</b>\n\nfin')
        self.assertEqual(str(resultado), 'Línea 1<br>&lt;b&gt;dos&lt;/b&gt;<br>fin')
        self.assertEqual(str(filtros.saltos(None)), '')


class FiltrosArchivosTests(ConRaizTemporal):
    def test_imagen_embebida_y_sin_salir_de_las_carpetas(self):
        carpeta = self.raiz / 'plantilla'
        carpeta.mkdir()
        (carpeta / 'logo.svg').write_text('<svg/>', encoding='utf-8')
        (self.raiz / 'secreto.txt').write_text('no', encoding='utf-8')
        imagen = filtros.crear_filtros_de_archivos([carpeta])['imagen']
        self.assertTrue(imagen('logo.svg').startswith('data:image/svg+xml;base64,'))
        self.assertEqual(imagen('data:image/png;base64,AAA'), 'data:image/png;base64,AAA')
        self.assertEqual(imagen(''), '')
        with self.assertRaises(FileNotFoundError):
            imagen('../secreto.txt')

    def test_fuente_arma_font_face(self):
        carpeta = self.raiz / 'plantilla'
        carpeta.mkdir()
        (carpeta / 'Letra.ttf').write_bytes(b'\x00\x01')
        regla = str(filtros.crear_filtros_de_archivos([carpeta])['fuente']('Letra.ttf', 'Letra', 700))
        self.assertIn('font-family:"Letra";font-weight:700', regla)
        self.assertIn('format("truetype")', regla)


# ── Registro ────────────────────────────────────────────────────────────

class RegistroTests(ConRaizTemporal):
    def test_lee_plantillas_por_area_y_salta_comun(self):
        crear_plantilla(self.raiz, 'uno', area='VENTAS')
        crear_plantilla(self.raiz, 'dos', area='RRHH')
        (self.raiz / '_comun' / 'algo').mkdir(parents=True)
        (self.raiz / '_comun' / 'algo' / 'configuracion.json').write_text('{}', encoding='utf-8')
        encontradas = registro.plantillas(self.raiz)
        self.assertEqual(set(encontradas), {'uno', 'dos'})
        self.assertEqual(encontradas['uno'].area, 'VENTAS')
        self.assertEqual(encontradas['uno'].mime, 'application/pdf')

    def test_codigo_repetido_falla(self):
        crear_plantilla(self.raiz, 'igual', area='A')
        crear_plantilla(self.raiz, 'igual', area='B')
        with self.assertRaisesMessage(ErrorConfiguracion, 'repetido'):
            registro.plantillas(self.raiz)

    def test_receta_desconocida_y_archivo_faltante(self):
        crear_plantilla(self.raiz, 'rara', configuracion={'receta': 'odt'})
        with self.assertRaisesMessage(ErrorConfiguracion, 'receta «odt» desconocida'):
            registro.plantillas(self.raiz)

    def test_falta_el_archivo_principal(self):
        crear_plantilla(self.raiz, 'sin-html', plantilla=None)
        with self.assertRaisesMessage(ErrorConfiguracion, 'falta plantilla.html.j2'):
            registro.plantillas(self.raiz)

    def test_configuracion_invalida(self):
        carpeta = crear_plantilla(self.raiz, 'rota')
        (carpeta / 'configuracion.json').write_text('{"receta": ', encoding='utf-8')
        with self.assertRaisesMessage(ErrorConfiguracion, 'no es JSON válido'):
            registro.plantillas(self.raiz)

    def test_codigo_inexistente(self):
        with self.assertRaises(PlantillaNoEncontrada):
            registro.obtener('no-existe', self.raiz)


# ── Render con Jinja2 ───────────────────────────────────────────────────

class RenderTests(ConRaizTemporal):
    def test_autoescape_y_filtros(self):
        crear_plantilla(self.raiz, 'p', '<p>{{ nombre }}</p><p>{{ total | soles }}</p><p>{{ datos.total }}</p>')
        html = renderizar_html('p', {'nombre': '<script>x</script>', 'total': 5}, self.raiz)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('S/ 5.00', html)
        self.assertIn('<p>5</p>', html)

    def test_entorno_aislado_no_llega_a_internos_de_python(self):
        crear_plantilla(self.raiz, 'p', '{{ nombre.__class__.__mro__ }}')
        with self.assertRaises(ErrorPlantilla):
            renderizar_html('p', {'nombre': 'x'}, self.raiz)

    def test_include_desde_comun(self):
        (self.raiz / '_comun').mkdir()
        (self.raiz / '_comun' / 'cabecera.html').write_text('<h1>{{ empresa }}</h1>', encoding='utf-8')
        crear_plantilla(self.raiz, 'p', '{% include "cabecera.html" %}')
        self.assertIn('<h1>ACME</h1>', renderizar_html('p', {'empresa': 'ACME'}, self.raiz))

    def test_error_de_sintaxis_con_linea_y_fragmento(self):
        crear_plantilla(self.raiz, 'p', '<p>uno</p>\n<p>dos</p>\n{% for x in %}\n')
        with self.assertRaises(ErrorPlantilla) as contexto:
            renderizar_html('p', {}, self.raiz)
        error = contexto.exception
        self.assertEqual(error.linea, 3)
        self.assertEqual(error.archivo, 'PRUEBAS/p/plantilla.html.j2')
        self.assertIn((3, '{% for x in %}', True), error.fragmento)

    def test_error_al_ejecutar_con_linea(self):
        crear_plantilla(self.raiz, 'p', '<p>ok</p>\n<p>{{ total / cero }}</p>\n')
        with self.assertRaises(ErrorPlantilla) as contexto:
            renderizar_html('p', {'total': 1, 'cero': 0}, self.raiz)
        self.assertEqual(contexto.exception.linea, 2)
        self.assertIn('ZeroDivisionError', contexto.exception.mensaje)

    def test_datos_deben_ser_diccionario(self):
        crear_plantilla(self.raiz, 'p')
        with self.assertRaises(Exception):
            renderizar_html('p', ['no'], self.raiz)

    def test_nombre_de_archivo(self):
        carpeta = crear_plantilla(self.raiz, 'p', configuracion={
            'receta': 'pdf', 'nombre_archivo': 'Factura {{ serie }}/{{ numero }}'})
        plantilla = registro.obtener('p', self.raiz)
        self.assertEqual(motor.nombre_archivo(plantilla, {'serie': 'F001', 'numero': 7}), 'Factura F001-7.pdf')
        (carpeta / 'configuracion.json').write_text('{"receta": "pdf"}', encoding='utf-8')
        self.assertEqual(motor.nombre_archivo(registro.obtener('p', self.raiz), {}), 'p.pdf')


class OpcionesPdfTests(CasoBase):
    def test_clave_desconocida_falla(self):
        with self.assertRaisesMessage(ErrorConfiguracion, 'margen'):
            receta_pdf.leer_opciones({'margen': '1cm'})
        with self.assertRaisesMessage(ErrorConfiguracion, 'top'):
            receta_pdf.leer_opciones({'margenes': {'top': '1cm'}})

    def test_argumentos_para_playwright(self):
        argumentos = receta_pdf.leer_opciones({
            'horizontal': True, 'margenes': {'abajo': '20mm'}, 'ancho': '80mm', 'alto': '200mm',
        }).con(pie_html='<span class="pageNumber"></span>').argumentos_playwright()
        self.assertTrue(argumentos['landscape'])
        self.assertEqual(argumentos['margin'], {'top': '12.7mm', 'right': '12.7mm', 'bottom': '20mm', 'left': '12.7mm'})
        self.assertEqual((argumentos['width'], argumentos['height']), ('80mm', '200mm'))
        self.assertNotIn('format', argumentos)
        self.assertTrue(argumentos['display_header_footer'])
        self.assertEqual(argumentos['header_template'], '<span></span>')

    def test_sin_pie_no_muestra_encabezado_de_chromium(self):
        argumentos = receta_pdf.OpcionesPdf().argumentos_playwright()
        self.assertEqual(argumentos['format'], 'A4')
        self.assertNotIn('display_header_footer', argumentos)


class PlantillasDelRepositorioTests(CasoBase):
    """Toda plantilla versionada trae ejemplo.json y renderiza con él sin errores."""

    def test_todas_renderizan_con_su_ejemplo(self):
        plantillas = registro.plantillas()
        self.assertIn('ejemplo-motor', plantillas)
        for plantilla in plantillas.values():
            with self.subTest(plantilla=plantilla.codigo):
                self.assertTrue(plantilla.ruta_ejemplo.is_file(), 'falta ejemplo.json')
                datos = plantilla.leer_ejemplo()
                if plantilla.motor == 'jinja2':
                    html = motor.renderizar(plantilla, plantilla.archivo_principal, datos)
                    self.assertTrue(html.strip())
                motor.nombre_archivo(plantilla, datos)


# ── Impresión con Chromium ──────────────────────────────────────────────

class ConChromium(CasoBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not navegador.chromium_disponible():
            raise unittest.SkipTest('Chromium de Playwright no está instalado.')


class PdfTests(ConChromium):
    def test_plantilla_de_ejemplo_con_pie_numerado(self):
        datos = registro.obtener('ejemplo-motor').leer_ejemplo()
        documento = generar('ejemplo-motor', datos)
        self.assertTrue(documento.contenido.startswith(b'%PDF'))
        self.assertEqual(documento.mime, 'application/pdf')
        self.assertEqual(documento.nombre_archivo, 'Ejemplo P001-000123.pdf')
        paginas = PdfReader(io.BytesIO(documento.contenido)).pages
        self.assertGreaterEqual(len(paginas), 2)
        texto = paginas[0].extract_text()
        self.assertIn(f'1 de {len(paginas)}', texto)
        self.assertIn('SON: OCHENTA Y CINCO MIL CUATROCIENTOS TREINTA Y SEIS CON 40/100 SOLES',
                      paginas[-1].extract_text())

    def test_pdf_desde_html_ya_armado(self):
        documento = generar_pdf_desde_html('<h1>Boleta</h1>', 'boleta.pdf', horizontal=True)
        self.assertEqual(documento.nombre_archivo, 'boleta.pdf')
        pagina = PdfReader(io.BytesIO(documento.contenido)).pages[0]
        self.assertGreater(pagina.mediabox.width, pagina.mediabox.height)
        self.assertIn('Boleta', pagina.extract_text())

    def test_esperar_js_sin_aviso_falla_con_mensaje(self):
        with self.assertRaisesMessage(ErrorNavegador, 'DOCUMENTO_LISTO'):
            generar_pdf_desde_html('<p>x</p>', esperar_js=True, plazo_segundos=2)

    def test_esperar_js_con_aviso(self):
        html = '<p id="p"></p><script>setTimeout(() => { p.textContent = "dibujado"; window.DOCUMENTO_LISTO = true; }, 100)</script>'
        documento = generar_pdf_desde_html(html, esperar_js=True, plazo_segundos=10)
        self.assertIn('dibujado', PdfReader(io.BytesIO(documento.contenido)).pages[0].extract_text())


class PestanasReutilizadasTests(ConChromium, ConRaizTemporal):
    """Las pestañas se reutilizan entre documentos: nada de uno puede llegar al siguiente."""

    def texto(self, html, **opciones):
        documento = generar_pdf_desde_html(html, **opciones)
        return PdfReader(io.BytesIO(documento.contenido)).pages[0].extract_text()

    def test_un_pdf_no_hereda_variables_ni_opciones_del_anterior(self):
        self.texto('<script>window.secreto = "cliente A"; window.DOCUMENTO_LISTO = true;'
                   ' window.JSREPORT_CHROME_PDF_OPTIONS = {format: "A5"};</script><p>A</p>')
        siguiente = generar_pdf_desde_html(
            '<p id="p"></p><script>p.textContent = "visto: " + (window.secreto || "nada")</script>')
        pagina = PdfReader(io.BytesIO(siguiente.contenido)).pages[0]
        self.assertIn('visto: nada', pagina.extract_text())
        self.assertAlmostEqual(float(pagina.mediabox.width), 595, delta=2)  # A4, no el A5 anterior
        with self.assertRaisesMessage(ErrorNavegador, 'DOCUMENTO_LISTO'):
            generar_pdf_desde_html('<p>x</p>', esperar_js=True, plazo_segundos=2)

    def test_reutiliza_la_pestana_y_la_cambia_tras_un_error(self):
        pestana = lambda: navegador.ejecutar(lambda pagina: pagina, pestana='prueba')
        primera = pestana()
        self.assertIs(pestana(), primera)

        def fallar(pagina):
            raise RuntimeError('boom')

        with self.assertRaisesMessage(ErrorNavegador, 'boom'):
            navegador.ejecutar(fallar, pestana='prueba')
        self.assertIsNot(pestana(), primera)
        self.assertTrue(primera.is_closed())

    def test_se_puede_apagar_la_reutilizacion(self):
        with mock.patch.dict(os.environ, {'DJREPORT_REUTILIZAR_PESTANAS': '0'}):
            primera = navegador.ejecutar(lambda pagina: pagina, pestana='apagada')
            self.assertIsNot(navegador.ejecutar(lambda pagina: pagina, pestana='apagada'), primera)

    def test_los_helpers_de_una_plantilla_no_llegan_a_la_siguiente(self):
        configuracion = {'receta': 'pdf', 'motor': 'handlebars'}
        crear_plantilla(self.raiz, 'ensucia', plantilla=None, configuracion=configuracion, extras={
            'content.handlebars': '<p>{{marca}}</p>',
            'helpers.js': 'function marca() { Object.prototype.sucio = "si"; return "A"; }'})
        crear_plantilla(self.raiz, 'mira', plantilla=None, configuracion=configuracion, extras={
            'content.handlebars': '<p>{{marca}}-{{sucio}}</p>',
            'helpers.js': 'function sucio() { return ({}).sucio || "limpio"; }'})
        renderizar_html('ensucia', {}, raiz=self.raiz)
        self.assertEqual(renderizar_html('mira', {}, raiz=self.raiz), '<p>-limpio</p>')


# ── Estudio ─────────────────────────────────────────────────────────────

class EstudioTests(ConRaizTemporal):
    def setUp(self):
        super().setUp()
        crear_plantilla(self.raiz, 'buena', '<p>{{ nombre }}</p>', ejemplo={'nombre': 'Hola'})
        crear_plantilla(self.raiz, 'rota', '<p>\n{{ nombre | filtro_que_no_existe }}</p>', ejemplo={})
        self.servidor = crear_servidor(0, raiz=self.raiz)
        hilo = threading.Thread(target=self.servidor.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)
        self.base = f'http://127.0.0.1:{self.servidor.server_address[1]}'

    def pedir(self, ruta, cuerpo=None, cabeceras=None, metodo=None):
        datos = None
        cabeceras = dict(cabeceras or {})
        if cuerpo is not None:
            datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode('utf-8')
            cabeceras.setdefault('Content-Type', 'application/json')
        peticion = urllib.request.Request(self.base + ruta, data=datos, headers=cabeceras, method=metodo)
        try:
            with urllib.request.urlopen(peticion, timeout=30) as respuesta:
                return respuesta.status, respuesta.headers, respuesta.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def escribir(self, ruta, cuerpo, cabeceras=None):
        return self.pedir(ruta, cuerpo, {'X-Estudio-Documentos': '1', **(cabeceras or {})})

    def test_pagina_y_arbol(self):
        estado, _, cuerpo = self.pedir('/')
        self.assertEqual(estado, 200)
        pagina = cuerpo.decode('utf-8')
        self.assertIn('<title>DJreport</title>', pagina)
        # la bienvenida dice qué carpeta de plantillas muestra el estudio, sin nada de ninguna empresa
        self.assertIn(escape(str(self.servidor.raiz)), pagina)
        self.assertNotIn('__RAIZ_PLANTILLAS__', pagina)
        self.assertNotIn('Compusur', pagina)
        estado, cabeceras, icono = self.pedir('/data-join.png')
        self.assertEqual(estado, 200)
        self.assertEqual(cabeceras['Content-Type'], 'image/png')
        self.assertTrue(icono.startswith(b'\x89PNG'))
        estado, _, cuerpo = self.pedir('/api/arbol')
        arbol = json.loads(cuerpo)
        self.assertEqual([a['area'] for a in arbol], ['PRUEBAS'])
        buena = next(p for p in arbol[0]['plantillas'] if p['codigo'] == 'buena')
        self.assertEqual({a['nombre'] for a in buena['archivos']},
                         {'configuracion.json', 'ejemplo.json', 'plantilla.html.j2'})

    def test_visor_excel_y_sus_recursos_locales(self):
        estado, cabeceras, visor = self.pedir('/visor-excel')
        self.assertEqual(estado, 200)
        self.assertIn("connect-src blob:", cabeceras['Content-Security-Policy'])
        self.assertIn(b'/exceljs.min.js', visor)
        self.assertIn(b'Editar una copia', visor)
        self.assertIn(b'libro.xlsx.load', self.pedir('/excel.js')[2])
        self.assertEqual(self.pedir('/excel.css')[0], 200)
        self.assertEqual(self.pedir('/excel/../excel.js')[0], 404)

    def test_visor_word_recibe_el_docx_original(self):
        docx = io.BytesIO()
        with ZipFile(docx, 'w') as word:
            word.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        crear_plantilla(
            self.raiz, 'carta', plantilla=None,
            configuracion={'receta': 'docx', 'motor': 'handlebars', 'recurso': 'carta.docx'},
            extras={'carta.docx': docx.getvalue(), 'content.handlebars': '', 'helpers.js': ''})
        plantilla = registro.obtener('carta', self.raiz)
        ruta = '/api/plantilla-word?codigo=' + plantilla.codigo
        self.assertEqual(self.pedir(ruta)[0], 403)
        estado, cabeceras, datos = self.pedir(ruta, cabeceras={'X-Estudio-Documentos': '1'})
        self.assertEqual(estado, 200)
        self.assertEqual(cabeceras['Content-Type'], plantilla.mime)
        self.assertEqual(datos, (plantilla.carpeta / plantilla.recurso).read_bytes())
        estado, cabeceras, visor = self.pedir('/visor-word')
        self.assertEqual(estado, 200)
        self.assertIn(b'/docx-preview.min.js', visor)
        self.assertIn("default-src 'none'", cabeceras['Content-Security-Policy'])
        self.assertIn(b'docx.renderAsync', self.pedir('/word.js')[2])

    def test_leer_archivo_y_no_salir_de_la_carpeta(self):
        _, _, cuerpo = self.pedir('/api/archivo?codigo=buena&nombre=plantilla.html.j2')
        self.assertEqual(json.loads(cuerpo)['contenido'], '<p>{{ nombre }}</p>')
        for nombre in ('../rota/plantilla.html.j2', '..', 'sub/x.j2'):
            self.assertEqual(self.pedir(f'/api/archivo?codigo=buena&nombre={nombre}')[0], 400, nombre)

    def test_ejecutar_con_cambios_sin_guardar(self):
        estado, _, cuerpo = self.escribir('/api/ejecutar', {
            'codigo': 'buena', 'salida': 'html',
            'cambios': {'plantilla.html.j2': '<b>{{ nombre }}</b>', 'ejemplo.json': '{"nombre": "Editado"}'},
        })
        self.assertEqual(estado, 200)
        self.assertEqual(cuerpo.decode('utf-8'), '<b>Editado</b>')
        archivo = self.raiz / 'PRUEBAS' / 'buena' / 'plantilla.html.j2'
        self.assertEqual(archivo.read_text(encoding='utf-8'), '<p>{{ nombre }}</p>')

    def test_error_de_plantilla_vuelve_con_linea_y_texto_editado(self):
        estado, _, cuerpo = self.escribir('/api/ejecutar', {'codigo': 'rota', 'salida': 'html'})
        self.assertEqual(estado, 422)
        error = json.loads(cuerpo)
        self.assertEqual(error['linea'], 2)
        self.assertIn('filtro_que_no_existe', error['mensaje'])
        _, _, cuerpo = self.escribir('/api/ejecutar', {
            'codigo': 'buena', 'salida': 'html', 'cambios': {'plantilla.html.j2': 'a\nb\n{{ 1 / 0 }}'}})
        error = json.loads(cuerpo)
        self.assertEqual(error['linea'], 3)
        self.assertEqual(error['fragmento'][-1], [3, '{{ 1 / 0 }}', True])

    def test_guardar_escribe_y_valida_json(self):
        estado, _, _ = self.escribir('/api/guardar', {
            'codigo': 'buena', 'archivos': {'plantilla.html.j2': '<i>{{ nombre }}</i>\n'}})
        self.assertEqual(estado, 200)
        archivo = self.raiz / 'PRUEBAS' / 'buena' / 'plantilla.html.j2'
        self.assertEqual(archivo.read_bytes(), b'<i>{{ nombre }}</i>\n')
        estado, _, cuerpo = self.escribir('/api/guardar', {'codigo': 'buena', 'archivos': {'ejemplo.json': '{mal'}})
        self.assertEqual(estado, 422)
        self.assertIn('JSON', json.loads(cuerpo)['mensaje'])
        estado, _, _ = self.escribir('/api/guardar', {
            'codigo': 'buena', 'archivos': {'configuracion.json': '{"receta": "otra"}'}})
        self.assertEqual(estado, 422)
        self.assertIn('pdf', (self.raiz / 'PRUEBAS' / 'buena' / 'configuracion.json').read_text(encoding='utf-8'))

    def test_crear_plantilla_archivo_y_subir_recurso(self):
        estado, _, _ = self.escribir('/api/plantillas', {'area': 'factura', 'codigo': 'factura-nueva'})
        self.assertEqual(estado, 201)
        carpeta = self.raiz / 'FACTURA' / 'factura-nueva'
        self.assertTrue((carpeta / 'plantilla.html.j2').is_file())
        self.assertEqual(self.escribir('/api/plantillas', {'area': 'FACTURA', 'codigo': 'factura-nueva'})[0], 409)
        self.assertEqual(self.escribir('/api/plantillas', {'area': 'FACTURA', 'codigo': 'Mal Código'})[0], 400)
        estado, _, _ = self.escribir('/api/archivos', {'codigo': 'factura-nueva', 'nombre': 'pie.html.j2'})
        self.assertEqual(estado, 201)
        self.assertEqual(self.escribir('/api/archivos', {'codigo': 'factura-nueva', 'nombre': 'x.exe'})[0], 400)
        png = b'\x89PNG\r\n\x1a\nfalso'
        estado, _, _ = self.escribir('/api/subir?codigo=factura-nueva&nombre=logo.png', png,
                                     {'Content-Type': 'application/octet-stream'})
        self.assertEqual(estado, 201)
        estado, cabeceras, cuerpo = self.pedir('/api/recurso?codigo=factura-nueva&nombre=logo.png')
        self.assertEqual((estado, cuerpo, cabeceras['Content-Type']), (200, png, 'image/png'))
        self.assertEqual(self.escribir('/api/subir?codigo=factura-nueva&nombre=x.py', b'print(1)',
                                       {'Content-Type': 'application/octet-stream'})[0], 400)

    def test_escrituras_exigen_cabecera_origen_y_host_propios(self):
        cuerpo = {'codigo': 'buena', 'archivos': {'plantilla.html.j2': 'pisado'}}
        self.assertEqual(self.pedir('/api/guardar', cuerpo)[0], 403)
        self.assertEqual(self.escribir('/api/guardar', cuerpo, {'Origin': 'https://sitio-ajeno.example'})[0], 403)
        self.assertEqual(self.escribir('/api/guardar', cuerpo, {'Host': 'sitio-ajeno.example'})[0], 403)
        self.assertEqual(self.pedir('/api/arbol', cabeceras={'Host': 'sitio-ajeno.example'})[0], 403)
        archivo = self.raiz / 'PRUEBAS' / 'buena' / 'plantilla.html.j2'
        self.assertEqual(archivo.read_text(encoding='utf-8'), '<p>{{ nombre }}</p>')
        propio = f'http://127.0.0.1:{self.servidor.puerto}'
        self.assertEqual(self.escribir('/api/guardar', cuerpo, {'Origin': propio})[0], 200)

    def test_plantilla_inexistente_y_ruta_desconocida(self):
        self.assertEqual(self.escribir('/api/ejecutar', {'codigo': 'nada'})[0], 422)
        self.assertEqual(self.pedir('/otra')[0], 404)
        self.assertEqual(self.escribir('/otra', {})[0], 404)

    def test_head_y_metodo_no_soportado_no_rompen_el_servidor(self):
        estado, _, _ = self.pedir('/', metodo='HEAD')
        self.assertEqual(estado, 200)
        with self.assertLogs('djreport.estudio.servidor', 'INFO') as registros:
            estado, _, _ = self.pedir('/', b'', metodo='PUT')
        self.assertEqual(estado, 501)
        self.assertTrue(any('501' in linea for linea in registros.output))
        self.assertEqual(self.pedir('/api/arbol')[0], 200)

    def test_fuente_sqlite_actualiza_el_documento_y_respeta_permisos(self):
        import sqlite3
        from contextlib import closing
        from unittest.mock import patch

        archivo = self.raiz / 'ejemplo.sqlite3'
        with closing(sqlite3.connect(archivo)) as base:
            base.execute('CREATE TABLE productos (codigo TEXT, nombre TEXT)')
            base.execute('CREATE TABLE privada (campo TEXT)')
            base.executemany('INSERT INTO productos VALUES (?,?)', [('a', 'Teclado'), ('b', 'Mouse')])
            base.commit()
        perfiles = self.raiz / 'conexiones.json'
        perfiles.write_text(json.dumps({'prueba': {
            'motor': 'sqlite', 'archivo': str(archivo), 'tablas': ['productos'],
        }}), encoding='utf-8')
        fuente = {'conexion': 'prueba', 'tabla': 'productos', 'campos': {'nombre': 'nombre'},
                  'filtro': 'codigo', 'valor': 'a'}
        peticion = {'codigo': 'buena', 'fuente': fuente, 'salida': 'html'}
        with patch.dict('os.environ', DJREPORT_CONEXIONES=str(perfiles)):
            def consultar(accion):
                return self.escribir('/api/conexiones', {**peticion, 'accion': accion})

            self.assertNotIn(str(archivo), consultar('catalogo')[2].decode())
            self.assertEqual(json.loads(consultar('tablas')[2]), ['productos'])
            self.assertEqual(json.loads(consultar('columnas')[2]), ['codigo', 'nombre'])
            self.assertEqual(self.escribir('/api/ejecutar', peticion)[2], b'<p>Teclado</p>')
            with closing(sqlite3.connect(archivo)) as base:
                base.execute("UPDATE productos SET nombre='Monitor' WHERE codigo='a'")
                base.commit()
            self.assertEqual(self.escribir('/api/ejecutar', peticion)[2], b'<p>Monitor</p>')
            fuente['valor'] = "a' OR '1'='1"
            self.assertEqual(consultar('datos')[0], 422)
            fuente.update(filtro='', orden='codigo', campos={'nombre': 'producto.nombre'})
            self.assertEqual(consultar('datos')[0], 422)
            fuente['lista'] = 'items'
            self.assertEqual(json.loads(consultar('datos')[2]), {
                'items': [{'producto': {'nombre': 'Monitor'}}, {'producto': {'nombre': 'Mouse'}}],
            })
            for tabla in ['privada', 'productos; DROP TABLE productos']:
                fuente['tabla'] = tabla
                self.assertEqual(consultar('datos')[0], 422)

    def test_conexiones_exige_cabecera_y_sesion(self):
        peticion = {'codigo': 'buena', 'accion': 'catalogo'}
        self.assertEqual(self.pedir('/api/conexiones', peticion)[0], 403)
        peticion.update(accion='tablas', fuente={'conexion': 'postgresql', 'sesion': 'caducada'})
        self.assertEqual(self.escribir('/api/conexiones', peticion)[0], 400)
        self.assertEqual(self.escribir('/api/ejecutar', peticion)[0], 400)

    def test_sin_datos_reales_configurados(self):
        _, _, cuerpo = self.pedir('/api/reales?codigo=buena')
        self.assertEqual(json.loads(cuerpo), [])
        estado, _, cuerpo = self.pedir('/api/datos?codigo=buena&id=5')
        self.assertEqual(estado, 422)
        self.assertIn('datos_reales', json.loads(cuerpo)['mensaje'])

