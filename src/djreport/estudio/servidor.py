"""Estudio local del motor de documentos (DJreport Studio).

Árbol de carpetas (área → plantilla → archivos), propiedades de la plantilla,
pestañas con editor, «Ejecutar» con lo editado aunque no esté guardado,
«Guardar» y «Guardar todo» que escriben en la carpeta de plantillas, y vista
previa al costado.

Lo levanta `djreport start` en http://127.0.0.1:5489. Es una herramienta de
desarrollo: escucha solo en 127.0.0.1 y nunca se despliega; por eso es un
servidor HTTP de la biblioteca estándar y no parte de una aplicación web.

Para mostrar datos reales del negocio, quien integra el motor pasa un adaptador
`fuentes` a `crear_servidor()` con tres métodos (todos opcionales de usar):

    fuentes.descripcion(codigo)          → dict con `nombre`, `empresa`, `motor`, `tipo`, o None
    fuentes.listar(codigo, buscar)       → [{"id": ..., "etiqueta": ...}]
    fuentes.obtener(codigo, opciones)    → los datos que recibe `generar()`

y, si usa una base de datos con conexiones por hilo (Django), un `limpieza`
que se llama antes y después de cada petición (`close_old_connections`).

Como escribe archivos, se protege de otras páginas abiertas en el mismo
navegador: toda petición debe venir con `Host` localhost/127.0.0.1 (evita el
DNS rebinding) y toda escritura con la cabecera `X-Estudio-Documentos` y un
`Origin` propio (un sitio ajeno no puede mandar cabeceras propias sin un
preflight CORS, que este servidor nunca aprueba).

Rutas de lectura (GET):

    /                                   la página del estudio (estatico/index.html)
    /api/arbol                          áreas, plantillas y sus archivos
    /api/archivo?codigo=&nombre=        texto de un archivo de la plantilla
    /api/recurso?codigo=&nombre=        bytes de un archivo (imágenes, fuentes) para verlo o bajarlo
    /api/reales?codigo=                 documentos reales de la base local para elegir
    /api/datos?codigo=&id=              datos de ejemplo (sin id) o de un documento real
    /api/eventos                        Server-Sent Events: «cambio» con los archivos tocados en disco

Rutas de escritura (POST, JSON salvo /api/subir):

    /api/ejecutar      {codigo, cambios?, id?, salida?: "documento"|"html"} → documento o HTML
    /api/guardar       {codigo, archivos: {nombre: texto}}
    /api/plantillas    {area, codigo}                     crea una plantilla con sus archivos base
    /api/archivos      {codigo, nombre}                   crea un archivo de texto vacío
    /api/subir?codigo=&nombre=   cuerpo binario             sube un recurso (logo, fuente)
"""

import importlib
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import time
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from .. import diseno, jasper, motor, recarga, registro
from ..errores import ErrorDocumento, ErrorPlantilla
from ..fuente import datos_de_bd
from . import conexiones, jaspersoft
from .previa import recurso_excel, recursos_excel

logger = logging.getLogger(__name__)


def importar(ruta):
    """`'paquete.modulo.funcion'` → la función (para `datos_reales` de `configuracion.json`)."""
    modulo, _, nombre = ruta.rpartition('.')
    if not modulo:
        raise ErrorDocumento(f'«{ruta}» debe ser «paquete.modulo.funcion».')
    return getattr(importlib.import_module(modulo), nombre)


PUERTO_POR_DEFECTO = 5489
CARPETA_ESTATICA = Path(__file__).resolve().parent / 'estatico'
INTERVALO_VIGILANCIA = 0.5
INTERVALO_LATIDO = 15
CABECERA_ESTUDIO = 'X-Estudio-Documentos'
MAXIMO_SUBIDA = 10 * 1024 * 1024
MAXIMO_JSON = 5 * 1024 * 1024

EXTENSIONES_TEXTO = {'.handlebars', '.j2', '.html', '.htm', '.css', '.json', '.txt', '.js', '.svg', '.xml', '.csv', '.md'}
EXTENSIONES_RECURSO = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ttf', '.otf', '.woff', '.woff2',
                       '.docx', '.xlsx', '.pdf'}
_NOMBRE_ARCHIVO = re.compile(r'^[\w][\w.\- ]{0,119}$')
_CODIGO = re.compile(r'^[a-z0-9][a-z0-9-]{1,79}$')
_AREA = re.compile(r'^[A-Z0-9][A-Z0-9_]{1,59}$')

PLANTILLA_BASE = '''<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <style>
    body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #1f2937; }
  </style>
</head>
<body>
  <h1>{{ titulo }}</h1>
</body>
</html>
'''


class ErrorSolicitud(Exception):
    def __init__(self, mensaje, estado=HTTPStatus.BAD_REQUEST):
        super().__init__(mensaje)
        self.estado = estado


class ServidorEstudio(ThreadingHTTPServer):
    daemon_threads = True
    # En Windows SO_REUSEADDR deja abrir un puerto que ya usa otro proceso (otro
    # estudio, jsreport) y las peticiones se reparten entre los dos: ahí se desactiva.
    allow_reuse_address = os.name != 'nt'

    def __init__(self, direccion, raiz=None, fuentes=None, limpieza=None):
        self.sesiones = {}
        self.cerrojo_sesiones = threading.Lock()
        self.raiz = Path(raiz) if raiz else registro.raiz_por_defecto()
        self.fuentes = fuentes
        self.limpieza = limpieza or (lambda: None)
        super().__init__(direccion, ManejadorEstudio)

    def service_actions(self):
        super().service_actions()
        with self.cerrojo_sesiones:
            for sesion, (vence, _) in list(self.sesiones.items()):
                if vence <= time.monotonic():
                    del self.sesiones[sesion]

    @property
    def puerto(self):
        return self.server_address[1]


class ManejadorEstudio(BaseHTTPRequestHandler):
    server_version = 'DJreport/1'

    # ── Enrutado ────────────────────────────────────────────────────────

    def do_GET(self):  # noqa: N802 — nombre que exige BaseHTTPRequestHandler
        self._atender({
            '/': self._pagina,
            '/data-join.png': self._icono,
            '/conexiones.js': self._estatico,
            '/consulta.js': self._estatico,
            '/disenador.js': self._estatico,
            '/disenador.css': self._estatico,
            '/api/arbol': self._arbol,
            '/api/archivo': self._archivo,
            '/api/recurso': self._recurso,
            '/api/plantilla-word': self._plantilla_word,
            **dict.fromkeys(recursos_excel(), self._visor_excel),
            '/visor-word': self._visor_word,
            '/word.js': self._lector_word,
            '/jszip.min.js': self._lector_word,
            '/docx-preview.min.js': self._lector_word,
            '/api/reales': self._reales,
            '/api/datos': self._datos,
            '/api/eventos': self._eventos,
        }, escritura=False)

    def do_POST(self):  # noqa: N802
        self._atender({
            '/api/conexiones': self._conexiones,
            '/api/diseno/codigo': self._codigo_diseno,
            '/api/desvincular': self._desvincular,
            '/api/ejecutar': self._ejecutar,
            '/api/guardar': self._guardar,
            '/api/plantillas': self._crear_plantilla,
            '/api/importar-jrxml': self._importar_jrxml,
            '/api/archivos': self._crear_archivo,
            '/api/subir': self._subir,
        }, escritura=True)

    def do_HEAD(self):  # noqa: N802 — chequeos de «¿está vivo?» (p. ej. del panel de vista previa)
        self.send_response(HTTPStatus.OK if urlparse(self.path).path == '/' else HTTPStatus.NOT_FOUND)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _atender(self, rutas, escritura):
        url = urlparse(self.path)
        self.parametros = {clave: valores[-1] for clave, valores in parse_qs(url.query).items()}
        manejador = rutas.get(url.path)
        self.server.limpieza()
        try:
            self._verificar_origen(escritura)
            if manejador is None:
                raise ErrorSolicitud('No existe.', HTTPStatus.NOT_FOUND)
            manejador()
        except ErrorPlantilla as exc:
            self._json(exc.como_dict(), HTTPStatus.UNPROCESSABLE_ENTITY)
        except ErrorDocumento as exc:
            self._json({'mensaje': str(exc)}, HTTPStatus.UNPROCESSABLE_ENTITY)
        except ErrorSolicitud as exc:
            self._json({'mensaje': str(exc)}, exc.estado)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:  # noqa: BLE001 — se muestra en la página en vez de cortar la conexión
            logger.exception('Error en el estudio de documentos')
            self._json({'mensaje': f'{type(exc).__name__}: {exc}'}, HTTPStatus.INTERNAL_SERVER_ERROR)
        finally:
            self.server.limpieza()

    def _verificar_origen(self, escritura):
        propios = {f'localhost:{self.server.puerto}', f'127.0.0.1:{self.server.puerto}'}
        if self.headers.get('Host', '') not in propios:
            raise ErrorSolicitud('Host no permitido.', HTTPStatus.FORBIDDEN)
        if not escritura:
            return
        origen = self.headers.get('Origin')
        if origen is not None and origen not in {f'http://{host}' for host in propios}:
            raise ErrorSolicitud('Origen no permitido.', HTTPStatus.FORBIDDEN)
        if self.headers.get(CABECERA_ESTUDIO) != '1':
            raise ErrorSolicitud(f'Falta la cabecera {CABECERA_ESTUDIO}.', HTTPStatus.FORBIDDEN)

    def log_message(self, formato, *args):
        # `args[0]` es la línea de la petición o, en `send_error`, un HTTPStatus.
        if '/api/eventos' not in str(args[0] if args else ''):
            logger.info('%s %s', self.address_string(), formato % args)

    # ── Lectura ─────────────────────────────────────────────────────────

    def _estatico(self):
        nombre = urlparse(self.path).path.lstrip('/')
        tipo = 'text/css' if nombre.endswith('.css') else 'text/javascript'
        self._enviar((CARPETA_ESTATICA / nombre).read_bytes(), tipo + '; charset=utf-8')

    def _icono(self):
        self._enviar((CARPETA_ESTATICA / 'data-join.png').read_bytes(), 'image/png')

    def _pagina(self):
        # La bienvenida dice dónde están las plantillas que este estudio está mostrando (la carpeta con la que arrancó).
        pagina = (CARPETA_ESTATICA / 'index.html').read_text(encoding='utf-8')
        pagina = pagina.replace('__RAIZ_PLANTILLAS__', escape(str(self.server.raiz)))
        self._enviar(pagina.encode('utf-8'), 'text/html; charset=utf-8')

    def _arbol(self):
        areas = {}
        for plantilla in registro.plantillas(self.server.raiz).values():
            areas.setdefault(plantilla.area, []).append({
                'codigo': plantilla.codigo,
                'receta': plantilla.receta,
                'motor': plantilla.motor,
                'muestra': plantilla.muestra,
                'recurso': plantilla.recurso,
                'descripcion': plantilla.descripcion,
                'archivo_principal': plantilla.archivo_principal,
                'diseno': (plantilla.carpeta / diseno.ARCHIVO_DISENO).is_file(),
                'tiene_reales': bool(plantilla.datos_reales.get('listar') and plantilla.datos_reales.get('obtener')),
                'archivos': _archivos_de(plantilla),
            })
        self._json([{'area': area, 'plantillas': lista} for area, lista in sorted(areas.items())])

    def _archivo(self):
        ruta = self._ruta_archivo(self.parametros.get('nombre', ''), debe_existir=True)
        if ruta.suffix.lower() not in EXTENSIONES_TEXTO:
            raise ErrorSolicitud(f'«{ruta.name}» no es un archivo de texto: se ve como recurso.')
        self._json({'nombre': ruta.name, 'contenido': ruta.read_text(encoding='utf-8')})

    def _visor_excel(self):
        try:
            contenido, tipo = recurso_excel(urlparse(self.path).path)
        except FileNotFoundError:
            raise ErrorSolicitud('ExcelJS no instalado.', HTTPStatus.NOT_FOUND) from None
        self._enviar(contenido, tipo, {
            'Content-Security-Policy': (
                "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "connect-src blob:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
            ),
        })

    def _visor_word(self):
        self._enviar((CARPETA_ESTATICA / 'word.html').read_bytes(), 'text/html; charset=utf-8', {
            'Content-Security-Policy': (
                "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                "img-src blob: data:; font-src blob: data:; connect-src 'self' blob:; "
                "frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
            ),
        })

    def _lector_word(self):
        archivo = {
            '/jszip.min.js': CARPETA_ESTATICA / 'lib/jszip.min.js',
            '/docx-preview.min.js': CARPETA_ESTATICA / 'lib/docx-preview.min.js',
            '/word.js': CARPETA_ESTATICA / 'word.js',
        }[urlparse(self.path).path]
        if not archivo.is_file():
            raise ErrorSolicitud('Visor Word no instalado.', HTTPStatus.NOT_FOUND)
        self._enviar(archivo.read_bytes(), 'text/javascript; charset=utf-8')

    def _plantilla_word(self):
        if self.headers.get(CABECERA_ESTUDIO) != '1':
            raise ErrorSolicitud('Abre el documento desde el estudio.', HTTPStatus.FORBIDDEN)
        plantilla = self._plantilla()
        if plantilla.receta != 'docx':
            raise ErrorSolicitud('Elige una plantilla Word.')
        contenido = (plantilla.carpeta / plantilla.recurso).read_bytes()
        self._enviar(contenido, plantilla.mime)

    def _recurso(self):
        ruta = self._ruta_archivo(self.parametros.get('nombre', ''), debe_existir=True)
        mime = 'image/svg+xml' if ruta.suffix.lower() == '.svg' else (
            mimetypes.guess_type(ruta.name)[0] or 'application/octet-stream')
        self._enviar(ruta.read_bytes(), mime, {
            'Content-Disposition': f"inline; filename*=UTF-8''{quote(ruta.name)}",
            # Un SVG subido no puede correr scripts en el origen del estudio.
            'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        })

    def _reales(self):
        ruta = self._plantilla().datos_reales.get('listar')
        self._json(list(importar(ruta)()) if ruta else [])

    def _datos(self):
        self._json(self._datos_de(self._plantilla(), self.parametros.get('id'), {}))

    def _eventos(self):
        """Avisa «cambio» con la lista de archivos que cambiaron en disco (guardados desde otro editor)."""
        self.send_response(HTTPStatus.OK)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        raiz = self.server.raiz
        huella = _huella(raiz)
        ultimo_latido = time.monotonic()
        try:
            # La página recarga si al reconectar encuentra otra versión del código.
            listo = json.dumps({'version': recarga.VERSION})
            self.wfile.write(f'retry: 1000\nevent: listo\ndata: {listo}\n\n'.encode('utf-8'))
            self.wfile.flush()
            while True:
                time.sleep(INTERVALO_VIGILANCIA)
                nueva = _huella(raiz)
                if nueva != huella:
                    cambiados = sorted(
                        {ruta for ruta in set(nueva) | set(huella) if nueva.get(ruta) != huella.get(ruta)}
                    )
                    huella = nueva
                    datos = json.dumps({'archivos': cambiados}, ensure_ascii=False)
                    self.wfile.write(f'event: cambio\ndata: {datos}\n\n'.encode('utf-8'))
                    self.wfile.flush()
                elif time.monotonic() - ultimo_latido > INTERVALO_LATIDO:
                    self.wfile.write(b': latido\n\n')
                    self.wfile.flush()
                    ultimo_latido = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    # ── Escritura ───────────────────────────────────────────────────────

    def _fuente(self, fuente):
        """La fuente tal como la pidió el navegador, más el perfil de su sesión si abrió una con «conectar»."""
        if not isinstance(fuente, dict):
            raise ErrorSolicitud('Selecciona una fuente de datos.')
        fuente = {k: v for k, v in fuente.items() if k != '_perfil'}  # solo el servidor lo pone
        if 'sesion' not in fuente:
            return fuente
        with self.server.cerrojo_sesiones:
            sesion = self.server.sesiones.get(str(fuente['sesion']))
            if not sesion or sesion[0] <= time.monotonic():
                raise ErrorSolicitud('La conexión caducó. Vuelve a conectar.')
            return {**fuente, '_perfil': sesion[1]}

    def _conexiones(self):
        cuerpo = self._leer_json()
        codigo = registro.obtener(cuerpo.get('codigo', ''), self.server.raiz).codigo
        accion = cuerpo.get('accion')
        if accion == 'catalogo':
            self._json(conexiones.catalogo(codigo, self.server.fuentes))
            return
        if accion == 'perfil_guardar':
            self._json(conexiones.guardar_perfil(cuerpo.get('perfil')))
            return
        if accion == 'perfil_importar_jasper':
            self._json(jaspersoft.importar())
            return
        if accion == 'perfil_borrar':
            conexiones.borrar_perfil(str(cuerpo.get('nombre', '')))
            self._json({'ok': True})
            return
        if accion in ('probar', 'conectar'):
            fuente = cuerpo.get('fuente')
            if not isinstance(fuente, dict):
                raise ErrorSolicitud('Elige una conexión.')
            fuente = {k: v for k, v in fuente.items() if k not in ('_perfil', 'sesion')}
            if accion == 'probar':
                self._json(conexiones.probar(fuente))
                return
            perfil = conexiones.resolver_perfil(fuente)
            tablas = conexiones.consultar(codigo, {'_perfil': perfil}, 'tablas', self.server.fuentes)
            sesion = secrets.token_urlsafe(32)
            with self.server.cerrojo_sesiones:
                if len(self.server.sesiones) >= 16:
                    self.server.sesiones.pop(next(iter(self.server.sesiones)))
                self.server.sesiones[sesion] = (time.monotonic() + 1800, perfil)
            self._json({'sesion': sesion, 'tablas': tablas})
            return
        if accion not in ('listar', 'tablas', 'columnas', 'esquema', 'consulta', 'datos'):
            raise ErrorSolicitud('Acción de conexión desconocida.')
        self._json(conexiones.consultar(codigo, self._fuente(cuerpo.get('fuente')), accion, self.server.fuentes))

    def _codigo_diseno(self):
        """El HTML Jinja2 que sale de un diseño (para la pestaña «Código» del diseñador)."""
        cuerpo = self._leer_json()
        plantilla = registro.obtener(cuerpo.get('codigo', ''), self.server.raiz)
        generados = diseno.archivos_generados(
            cuerpo.get('diseno', ''), self._texto_configuracion(plantilla, cuerpo))
        self._json({'archivos': {k: v for k, v in generados.items() if v is not None}})

    def _desvincular(self):
        """Quita `diseno.json` (la plantilla queda con el HTML generado) o `fuente.json` (vuelve a los datos de muestra)."""
        cuerpo = self._leer_json()
        plantilla = registro.obtener(cuerpo.get('codigo', ''), self.server.raiz)
        nombre = cuerpo.get('nombre', diseno.ARCHIVO_DISENO)
        if nombre not in (diseno.ARCHIVO_DISENO, 'fuente.json'):
            raise ErrorSolicitud('Solo se pueden quitar diseno.json y fuente.json.')
        ruta = plantilla.carpeta / nombre
        if not ruta.is_file():
            raise ErrorSolicitud(f'Esta plantilla no tiene {nombre}.')
        ruta.unlink()
        self._json({'ok': True})

    def _texto_configuracion(self, plantilla, cuerpo):
        texto = cuerpo.get('configuracion')
        if isinstance(texto, str) and texto.strip():
            return texto
        return (plantilla.carpeta / registro.ARCHIVO_CONFIGURACION).read_text(encoding='utf-8')

    def _ejecutar(self):
        cuerpo = self._leer_json()
        codigo = cuerpo.get('codigo', '')
        cambios = cuerpo.get('cambios') or {}
        if not isinstance(cambios, dict) or not all(isinstance(v, str) for v in cambios.values()):
            raise ErrorSolicitud('cambios debe ser {archivo: texto}.')
        plantilla = registro.obtener(codigo, self.server.raiz)
        for nombre in cambios:
            self._validar_nombre(nombre)
        if 'fuente' in cuerpo:
            datos = conexiones.consultar(codigo, self._fuente(cuerpo['fuente']), fuentes=self.server.fuentes)
        elif 'parametros' in cuerpo or 'conexion' in cuerpo:  # clientes externos (Java, etc.): usa fuente.json
            if not isinstance(cuerpo.get('parametros') or {}, dict):
                raise ErrorSolicitud('parametros debe ser {nombre: valor}.')
            datos = datos_de_bd(codigo, cuerpo.get('parametros'), cuerpo.get('conexion'), raiz=self.server.raiz)
        else:
            datos = self._datos_de(plantilla, cuerpo.get('id'), cambios)
        inicio = time.perf_counter()
        if cuerpo.get('salida') == 'html':
            html = motor.renderizar_html(codigo, datos, self.server.raiz, cambios)
            self._enviar(html.encode('utf-8'), 'text/html; charset=utf-8', {
                'X-Milisegundos': str(round((time.perf_counter() - inicio) * 1000)),
            })
            return
        documento = motor.generar(codigo, datos, self.server.raiz, cambios, cuerpo.get('formato'))
        self._enviar(documento.contenido, documento.mime, {
            'Content-Disposition': f"inline; filename*=UTF-8''{quote(documento.nombre_archivo)}",
            'X-Nombre-Archivo': quote(documento.nombre_archivo),
            'X-Milisegundos': str(round((time.perf_counter() - inicio) * 1000)),
        })

    def _guardar(self):
        cuerpo = self._leer_json()
        plantilla = registro.obtener(cuerpo.get('codigo', ''), self.server.raiz)
        archivos = cuerpo.get('archivos') or {}
        if not isinstance(archivos, dict) or not archivos:
            raise ErrorSolicitud('archivos debe ser {nombre: texto} con al menos uno.')
        rutas = {}
        for nombre, texto in archivos.items():
            if not isinstance(texto, str):
                raise ErrorSolicitud(f'{nombre}: el contenido debe ser texto.')
            ruta = self._ruta_archivo(nombre, plantilla=plantilla)
            if ruta.suffix.lower() not in EXTENSIONES_TEXTO:
                raise ErrorSolicitud(f'«{nombre}» no es un archivo de texto.')
            if ruta.suffix.lower() == '.json':
                _validar_json(nombre, texto)
            rutas[ruta] = texto
        if 'fuente.json' in archivos:
            _validar_fuente_guardada(archivos['fuente.json'])
        if diseno.ARCHIVO_DISENO in archivos:
            # El HTML y el pie son un producto del diseño: se escriben juntos para que `generar()` los encuentre.
            generados = diseno.archivos_generados(
                archivos[diseno.ARCHIVO_DISENO], self._texto_configuracion(plantilla, {
                    'configuracion': archivos.get(registro.ARCHIVO_CONFIGURACION)}))
            for nombre, texto in generados.items():
                if texto is not None:
                    archivos[nombre] = texto
                    rutas[self._ruta_archivo(nombre, plantilla=plantilla)] = texto
        if registro.ARCHIVO_CONFIGURACION in archivos:
            registro.leer(plantilla.carpeta, archivos[registro.ARCHIVO_CONFIGURACION])
        for ruta, texto in rutas.items():
            # newline='' conserva los saltos tal como vienen del editor (LF).
            ruta.write_text(texto, encoding='utf-8', newline='')
        self._json({'guardados': sorted(r.name for r in rutas)})

    def _crear_plantilla(self):
        cuerpo = self._leer_json()
        area = str(cuerpo.get('area', '')).strip().upper()
        codigo = str(cuerpo.get('codigo', '')).strip().lower()
        if not _AREA.match(area):
            raise ErrorSolicitud('Área: mayúsculas, números y guion bajo (p. ej. FACTURA).')
        if not _CODIGO.match(codigo):
            raise ErrorSolicitud('Código: minúsculas, números y guiones (p. ej. factura-simple).')
        if codigo in registro.plantillas(self.server.raiz):
            raise ErrorSolicitud(f'Ya existe la plantilla «{codigo}».', HTTPStatus.CONFLICT)
        tipo = cuerpo.get('tipo', 'jinja2')
        if tipo not in ('jinja2', 'handlebars', 'xlsx', 'docx', 'diseno'):
            raise ErrorSolicitud('Elige un tipo de plantilla válido.')
        origen = None
        if tipo == 'docx':
            origen = registro.obtener(cuerpo.get('base', ''), self.server.raiz)
            if origen.receta != 'docx':
                raise ErrorSolicitud('Elige una plantilla Word como base.')
        carpeta = self.server.raiz / area / codigo
        carpeta.mkdir(parents=True, exist_ok=False)
        configuracion = {
            'receta': 'pdf',
            'descripcion': '',
            'nombre_archivo': f'{codigo}.pdf',
            'pdf': {'formato': 'A4', 'margenes': {
                'arriba': '12mm', 'derecha': '12mm', 'abajo': '12mm', 'izquierda': '12mm'}},
        }
        principal = 'plantilla.html.j2'
        contenido = PLANTILLA_BASE
        ejemplo = {'titulo': codigo}
        if tipo not in ('jinja2', 'diseno'):
            principal = 'content.handlebars'
            configuracion['motor'] = 'handlebars'
            configuracion['muestra'] = codigo + '-data'
            (carpeta / 'helpers.js').touch()
        if tipo in ('docx', 'xlsx'):
            configuracion.pop('pdf')
            configuracion.update(receta=tipo, nombre_archivo=f'{codigo}.{tipo}')
        if origen:
            configuracion['recurso'] = codigo + '.docx'
            (carpeta / configuracion['recurso']).write_bytes(
                (origen.carpeta / origen.recurso).read_bytes())
            ejemplo = origen.leer_ejemplo()
            principal = 'helpers.js'
            contenido = (origen.carpeta / principal).read_text(encoding='utf8')
        elif tipo == 'xlsx':
            contenido = '<table><tr><td>{{titulo}}</td></tr></table>'
        elif tipo == 'diseno':
            modelo = diseno.diseno_ejemplo(codigo)
            ejemplo = diseno.datos_ejemplo(codigo)
            generados = diseno.archivos_generados(modelo, json.dumps(configuracion))
            configuracion = json.loads(generados.pop(registro.ARCHIVO_CONFIGURACION, json.dumps(configuracion)))
            contenido = generados[diseno.ARCHIVO_PLANTILLA]
            (carpeta / diseno.ARCHIVO_DISENO).write_text(
                json.dumps(modelo, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='')
            if generados.get(diseno.ARCHIVO_PIE):
                (carpeta / diseno.ARCHIVO_PIE).write_text(generados[diseno.ARCHIVO_PIE], encoding='utf-8', newline='')
        (carpeta / principal).write_text(contenido, encoding='utf-8', newline='')
        (carpeta / registro.ARCHIVO_EJEMPLO).write_text(
            json.dumps(ejemplo, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='')
        (carpeta / registro.ARCHIVO_CONFIGURACION).write_text(
            json.dumps(configuracion, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='')
        self._json({'area': area, 'codigo': codigo}, HTTPStatus.CREATED)

    def _importar_jrxml(self):
        cuerpo = self._leer_json()
        area = str(cuerpo.get('area', '')).strip().upper()
        codigo = str(cuerpo.get('codigo', '')).strip().lower()
        if not _AREA.match(area):
            raise ErrorSolicitud('Área: mayúsculas, números y guion bajo (p. ej. FACTURA).')
        if not _CODIGO.match(codigo):
            raise ErrorSolicitud('Código: minúsculas, números y guiones (p. ej. guia-remision).')
        if codigo in registro.plantillas(self.server.raiz):
            raise ErrorSolicitud(f'Ya existe la plantilla «{codigo}».', HTTPStatus.CONFLICT)
        resultado = jasper.importar(str(cuerpo.get('jrxml', '')))
        configuracion = {
            'receta': 'pdf', 'descripcion': f'Importado de {resultado["nombre"]}.jrxml', 'nombre_archivo': f'{codigo}.pdf',
            'pdf': resultado['configuracion']['pdf'],
        }
        generados = diseno.archivos_generados(resultado['diseno'], json.dumps(configuracion))
        configuracion = json.loads(generados.pop(registro.ARCHIVO_CONFIGURACION, json.dumps(configuracion)))
        archivos = {
            diseno.ARCHIVO_DISENO: json.dumps(resultado['diseno'], ensure_ascii=False, indent=2) + '\n',
            registro.ARCHIVO_EJEMPLO: json.dumps(resultado['ejemplo'], ensure_ascii=False, indent=2) + '\n',
            registro.ARCHIVO_CONFIGURACION: json.dumps(configuracion, ensure_ascii=False, indent=2) + '\n',
            diseno.ARCHIVO_PLANTILLA: generados[diseno.ARCHIVO_PLANTILLA],
        }
        if generados.get(diseno.ARCHIVO_PIE):
            archivos[diseno.ARCHIVO_PIE] = generados[diseno.ARCHIVO_PIE]
        if resultado['fuente']:
            texto_fuente = json.dumps(resultado['fuente'], ensure_ascii=False, indent=2) + '\n'
            _validar_fuente_guardada(texto_fuente)
            archivos['fuente.json'] = texto_fuente
        carpeta = self.server.raiz / area / codigo
        carpeta.mkdir(parents=True, exist_ok=False)
        for nombre, texto in archivos.items():
            (carpeta / nombre).write_text(texto, encoding='utf-8', newline='')
        self._json({'area': area, 'codigo': codigo, 'advertencias': resultado['advertencias']}, HTTPStatus.CREATED)

    def _crear_archivo(self):
        cuerpo = self._leer_json()
        plantilla = registro.obtener(cuerpo.get('codigo', ''), self.server.raiz)
        ruta = self._ruta_archivo(str(cuerpo.get('nombre', '')).strip(), plantilla=plantilla)
        if ruta.suffix.lower() not in EXTENSIONES_TEXTO:
            raise ErrorSolicitud(
                f'Extensión no admitida para un archivo de texto (usa {", ".join(sorted(EXTENSIONES_TEXTO))}).')
        if ruta.exists():
            raise ErrorSolicitud(f'Ya existe «{ruta.name}».', HTTPStatus.CONFLICT)
        ruta.write_text('{}\n' if ruta.suffix.lower() == '.json' else '', encoding='utf-8', newline='')
        self._json({'nombre': ruta.name}, HTTPStatus.CREATED)

    def _subir(self):
        plantilla = self._plantilla()
        ruta = self._ruta_archivo(self.parametros.get('nombre', ''), plantilla=plantilla)
        if ruta.suffix.lower() not in EXTENSIONES_RECURSO:
            raise ErrorSolicitud(f'Extensión no admitida (usa {", ".join(sorted(EXTENSIONES_RECURSO))}).')
        largo = int(self.headers.get('Content-Length') or 0)
        if largo <= 0 or largo > MAXIMO_SUBIDA:
            raise ErrorSolicitud(f'El archivo debe pesar entre 1 byte y {MAXIMO_SUBIDA // (1024 * 1024)} MB.')
        ruta.write_bytes(self.rfile.read(largo))
        self._json({'nombre': ruta.name, 'tamano': largo}, HTTPStatus.CREATED)

    # ── Ayudas ──────────────────────────────────────────────────────────

    def _plantilla(self):
        return registro.obtener(self.parametros.get('codigo', ''), self.server.raiz)

    def _validar_nombre(self, nombre):
        if not isinstance(nombre, str) or not _NOMBRE_ARCHIVO.match(nombre) or '..' in nombre:
            raise ErrorSolicitud(f'Nombre de archivo no válido: «{nombre}».')

    def _ruta_archivo(self, nombre, plantilla=None, debe_existir=False):
        """Ruta de un archivo directamente dentro de la carpeta de la plantilla (nunca fuera)."""
        plantilla = plantilla or self._plantilla()
        self._validar_nombre(nombre)
        ruta = (plantilla.carpeta / nombre).resolve()
        if ruta.parent != plantilla.carpeta.resolve():
            raise ErrorSolicitud(f'Nombre de archivo no válido: «{nombre}».')
        if debe_existir and not ruta.is_file():
            raise ErrorSolicitud(f'No existe «{nombre}» en {plantilla.codigo}.', HTTPStatus.NOT_FOUND)
        return ruta

    def _datos_de(self, plantilla, identificador, cambios):
        """Datos reales (con id), los de `ejemplo.json` editado sin guardar, o los guardados."""
        if identificador:
            ruta = plantilla.datos_reales.get('obtener')
            if not ruta:
                raise ErrorDocumento(f'{plantilla.codigo} no tiene datos_reales.obtener en configuracion.json.')
            return importar(ruta)(identificador)
        if registro.ARCHIVO_EJEMPLO in cambios:
            return _validar_json(registro.ARCHIVO_EJEMPLO, cambios[registro.ARCHIVO_EJEMPLO])
        return plantilla.leer_ejemplo()

    def _leer_json(self):
        largo = int(self.headers.get('Content-Length') or 0)
        if largo > MAXIMO_JSON:
            raise ErrorSolicitud('Petición demasiado grande.', HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if 'application/json' not in self.headers.get('Content-Type', ''):
            raise ErrorSolicitud('Se espera Content-Type: application/json.', HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        try:
            cuerpo = json.loads(self.rfile.read(largo) or b'{}')
        except json.JSONDecodeError as exc:
            raise ErrorSolicitud(f'JSON no válido: {exc.msg}.') from exc
        if not isinstance(cuerpo, dict):
            raise ErrorSolicitud('Se espera un objeto JSON.')
        return cuerpo

    def _json(self, datos, estado=HTTPStatus.OK):
        cuerpo = json.dumps(datos, ensure_ascii=False, default=str, indent=2).encode('utf-8')
        self._enviar(cuerpo, 'application/json; charset=utf-8', estado=estado)

    def _enviar(self, cuerpo, tipo, cabeceras=None, estado=HTTPStatus.OK):
        self.send_response(estado)
        self.send_header('Content-Type', tipo)
        self.send_header('Content-Length', str(len(cuerpo)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for nombre, valor in (cabeceras or {}).items():
            self.send_header(nombre, valor)
        self.end_headers()
        self.wfile.write(cuerpo)


def _validar_json(nombre, texto):
    try:
        return json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ErrorDocumento(f'{nombre} no es JSON válido (línea {exc.lineno}, columna {exc.colno}): {exc.msg}.') from exc


def _validar_fuente_guardada(texto):
    """`fuente.json` viaja con la plantilla (y con git): nunca debe llevar contraseñas ni sesiones."""
    datos = _validar_json('fuente.json', texto)
    if not isinstance(datos, dict) or {'clave', 'sesion', '_perfil', 'perfil'} & set(datos):
        raise ErrorDocumento('fuente.json guarda la conexión por nombre; no puede llevar contraseña ni sesión.')


def _archivos_de(plantilla):
    archivos = []
    for ruta in sorted(plantilla.carpeta.iterdir(), key=lambda r: r.name.lower()):
        if ruta.is_file() and not ruta.name.startswith('.'):
            extension = ruta.suffix.lower()
            archivos.append({
                'nombre': ruta.name,
                'texto': extension in EXTENSIONES_TEXTO,
                'tamano': ruta.stat().st_size,
            })
    return archivos


def _huella(raiz):
    """{ruta relativa: (fecha de modificación, tamaño)} de todo el árbol de plantillas."""
    archivos = {}
    if raiz.is_dir():
        for ruta in raiz.rglob('*'):
            if ruta.is_file() and '__pycache__' not in ruta.parts:
                estado = ruta.stat()
                archivos[ruta.relative_to(raiz).as_posix()] = (estado.st_mtime_ns, estado.st_size)
    return archivos


def crear_servidor(puerto=PUERTO_POR_DEFECTO, raiz=None, fuentes=None, limpieza=None):
    """Servidor del estudio en 127.0.0.1. `raiz`: carpeta de plantillas (por defecto la del registro)."""
    return ServidorEstudio(('127.0.0.1', puerto), raiz=raiz, fuentes=fuentes, limpieza=limpieza)
