"""Motor de documentos: `generar(codigo, datos)` → `Documento`.

Corre dentro del mismo proceso de Python, sin servidor aparte.

    from djreport import generar

    documento = generar('ejemplo-motor', datos)
    respuesta = HttpResponse(documento.contenido, content_type=documento.mime)

Las plantillas son Jinja2 en un entorno aislado (`SandboxedEnvironment`) con
autoescape: lo que escriba un usuario (razón social, observaciones) no puede
inyectar HTML ni llegar a atributos internos de Python.
"""

import threading
from dataclasses import dataclass
from pathlib import Path

import jinja2
from jinja2.sandbox import SandboxedEnvironment

from . import diseno, filtros, registro
from .errores import ErrorDocumento, ErrorPlantilla
from .recetas import pdf as receta_pdf


@dataclass(frozen=True)
class Documento:
    contenido: bytes
    mime: str
    nombre_archivo: str


_entornos = {}
_candado_entornos = threading.Lock()


def carpetas_de(plantilla):
    """Dónde busca archivos una plantilla: su carpeta y luego `_comun/`."""
    return [plantilla.carpeta, plantilla.carpeta.parent.parent / registro.CARPETA_COMUN]


def entorno(plantilla, cambios=None):
    """Entorno Jinja2 de una plantilla.

    Sin `cambios` se guarda uno por carpeta y `auto_reload` vuelve a compilar
    cuando cambia el archivo en disco. Con `cambios` ({archivo: texto} de la
    carpeta de la plantilla, lo que el estudio tiene editado sin guardar) se
    arma uno nuevo que lee esos textos en lugar del disco.
    """
    if cambios:
        return crear_entorno(carpetas_de(plantilla), cambios=cambios)
    clave = str(plantilla.carpeta)
    with _candado_entornos:
        if clave not in _entornos:
            _entornos[clave] = crear_entorno(carpetas_de(plantilla))
        return _entornos[clave]


class _CargadorConCambios(jinja2.BaseLoader):
    """FileSystemLoader que devuelve el texto editado de los archivos de `cambios`.

    Conserva la ruta real como nombre de archivo, así los errores siguen
    apuntando a «plantilla.html.j2, línea N».
    """

    def __init__(self, cargador, carpeta, cambios):
        self.cargador = cargador
        self.carpeta = Path(carpeta)
        self.cambios = cambios

    def get_source(self, environment, template):
        if template in self.cambios:
            return self.cambios[template], str(self.carpeta / template), lambda: False
        return self.cargador.get_source(environment, template)

    def list_templates(self):
        return sorted(set(self.cargador.list_templates()) | set(self.cambios))


def crear_entorno(carpetas, cambios=None):
    carpetas = [Path(c) for c in carpetas]
    cargador = jinja2.FileSystemLoader([str(c) for c in carpetas if c.is_dir()] or [str(carpetas[0])])
    if cambios:
        cargador = _CargadorConCambios(cargador, carpetas[0], cambios)
    env = SandboxedEnvironment(
        loader=cargador,
        autoescape=jinja2.select_autoescape(
            enabled_extensions=('html', 'htm', 'xml', 'j2'), default_for_string=True,
        ),
        auto_reload=True,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters.update(filtros.FILTROS)
    env.filters.update(filtros.crear_filtros_de_archivos(carpetas))
    env.globals.update(filtros.GLOBALES)
    return env


def renderizar(plantilla, archivo, datos, cambios=None):
    """Renderiza un archivo de la plantilla con `datos`; cualquier falla sale como `ErrorPlantilla` con su línea."""
    try:
        return entorno(plantilla, cambios).get_template(archivo).render(_contexto(datos))
    except ErrorDocumento:
        raise
    except jinja2.TemplateNotFound as exc:
        raise ErrorPlantilla(
            f'No se encontró el archivo «{exc.name}».', codigo=plantilla.codigo,
        ) from exc
    except Exception as exc:  # noqa: BLE001 — cualquier error de la plantilla se informa con su línea
        fuentes = {str(plantilla.carpeta / nombre): texto for nombre, texto in (cambios or {}).items()}
        raise ErrorPlantilla.desde_excepcion(
            exc, codigo=plantilla.codigo, carpeta=plantilla.carpeta, fuentes=fuentes,
        ) from exc


def renderizar_html(codigo, datos, raiz=None, cambios=None):
    """El HTML de una plantilla de receta pdf, sin imprimir (para depurar y para el estudio)."""
    plantilla, cambios = _preparar(codigo, raiz, cambios)
    if plantilla.motor == 'handlebars':
        from .recetas.handlebars import html
        if plantilla.receta == 'docx':
            raise ErrorDocumento('Word usa un archivo DOCX como origen.')
        return html(plantilla, datos, cambios)
    return renderizar(plantilla, plantilla.archivo_principal, datos, _solo_plantillas(cambios))


def nombre_archivo(plantilla, datos):
    """`nombre_archivo` de la configuración renderizado con los datos; por defecto `<codigo>.<ext>`."""
    if not plantilla.nombre_archivo:
        return f'{plantilla.codigo}.{plantilla.extension}'
    try:
        nombre = entorno(plantilla).from_string(plantilla.nombre_archivo).render(_contexto(datos))
    except Exception as exc:  # noqa: BLE001
        raise ErrorPlantilla(
            f'nombre_archivo: {type(exc).__name__}: {exc}', codigo=plantilla.codigo,
            archivo='configuracion.json',
        ) from exc
    nombre = ' '.join(str(nombre).replace('/', '-').replace('\\', '-').split())
    sufijo = f'.{plantilla.extension}'
    return nombre if nombre.lower().endswith(sufijo) else f'{nombre}{sufijo}'


def generar(codigo, datos=None, raiz=None, cambios=None, formato=None):
    """Genera el documento de la plantilla `codigo` con `datos` (dict serializable).

    `cambios` ({archivo: texto}) es solo para el estudio: ejecuta con lo editado
    sin guardarlo, incluida `configuracion.json`.
    `formato` ('docx' o 'xlsx') exporta a Word o Excel un reporte de receta pdf.
    """
    plantilla, cambios = _preparar(codigo, raiz, cambios)
    datos = datos or {}
    cambios = _solo_plantillas(cambios)
    if formato and formato != plantilla.extension:
        if plantilla.receta != 'pdf':
            raise ErrorDocumento(f'{codigo} genera {plantilla.extension}: solo los reportes PDF se exportan a otros formatos.')
        from .exportar import FORMATOS, exportar
        contenido = exportar(renderizar_html(codigo, datos, raiz, cambios), formato, plantilla.opciones)
        nombre = str(Path(nombre_archivo(plantilla, datos)).with_suffix('.' + formato))
        return Documento(contenido=contenido, mime=FORMATOS[formato], nombre_archivo=nombre)
    if plantilla.receta == 'docx':
        from .recetas.word import generar_word
        contenido = generar_word(plantilla, datos, cambios)
    elif plantilla.receta == 'xlsx':
        from .recetas.excel import generar_excel
        contenido = generar_excel(plantilla, datos, cambios)
    elif plantilla.receta == 'pdf':
        contenido = _generar_pdf(plantilla, datos, cambios)
    else:  # pragma: no cover — registro ya rechaza recetas desconocidas
        raise ErrorDocumento(f'Receta «{plantilla.receta}» sin implementar.')
    return Documento(contenido=contenido, mime=plantilla.mime, nombre_archivo=nombre_archivo(plantilla, datos))


def generar_desde_bd(codigo, parametros=None, conexion=None, clave=None, raiz=None, formato=None):
    """`generar` con los datos de la base: las consultas de `fuente.json` y sus parámetros.

        generar_desde_bd('guia-remision', {'ID_GUIA': 804})
    """
    from .fuente import datos_de_bd
    return generar(codigo, datos_de_bd(codigo, parametros, conexion, clave, raiz), raiz, formato=formato)


def generar_pdf_desde_html(html, nombre_archivo='documento.pdf', **opciones):
    """PDF de un HTML ya armado (por ejemplo, con plantillas de Django y `render_to_string`).

    Sirve para HTML que ya viene armado (sin plantilla).
    `opciones` son las mismas del bloque `"pdf"` de `configuracion.json`
    (`formato`, `horizontal`, `margenes`, `encabezado_html`, `pie_html`…).
    """
    contenido = receta_pdf.html_a_pdf(html, receta_pdf.leer_opciones(opciones))
    return Documento(contenido=contenido, mime='application/pdf', nombre_archivo=nombre_archivo)


def _plantilla(codigo, raiz, cambios):
    plantilla = registro.obtener(codigo, raiz)
    if cambios and registro.ARCHIVO_CONFIGURACION in cambios:
        plantilla = registro.leer(plantilla.carpeta, cambios[registro.ARCHIVO_CONFIGURACION])
    return plantilla


def _preparar(codigo, raiz, cambios):
    """La plantilla y los cambios listos para renderizar: un `diseno.json` se traduce a HTML aquí mismo."""
    plantilla = _plantilla(codigo, raiz, cambios)
    if plantilla.receta == 'pdf' and plantilla.motor == 'jinja2':
        completos = diseno.con_diseno(plantilla.carpeta, cambios)
        if completos != cambios:
            cambios = completos
            plantilla = _plantilla(codigo, raiz, cambios)
    return plantilla, cambios


def _solo_plantillas(cambios):
    """Los cambios que Jinja2 puede leer (sin configuracion.json, ejemplo.json, diseno.json ni fuente.json, que son datos)."""
    if not cambios:
        return None
    excluidos = {registro.ARCHIVO_CONFIGURACION, registro.ARCHIVO_EJEMPLO, 'diseno.json', 'fuente.json'}
    return {nombre: texto for nombre, texto in cambios.items() if nombre not in excluidos} or None


def _generar_pdf(plantilla, datos, cambios=None):
    opciones = receta_pdf.leer_opciones(plantilla.opciones, codigo=plantilla.codigo)
    if plantilla.motor == 'handlebars':
        from .recetas.handlebars import html as compilar
        html = compilar(plantilla, datos, cambios)
    else:
        html = renderizar(plantilla, plantilla.archivo_principal, datos, cambios)
    if opciones.encabezado:
        opciones = opciones.con(encabezado_html=renderizar(plantilla, opciones.encabezado, datos, cambios))
    if opciones.pie:
        opciones = opciones.con(pie_html=renderizar(plantilla, opciones.pie, datos, cambios))
    return receta_pdf.html_a_pdf(html, opciones)


def _contexto(datos):
    if not isinstance(datos, dict):
        raise ErrorDocumento('Los datos de la plantilla deben ser un diccionario.')
    # `datos` también queda disponible entero, para plantillas que iteran claves o
    # pasan el objeto completo a una macro.
    return {**datos, 'datos': datos}
