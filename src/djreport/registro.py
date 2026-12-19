"""Registro de plantillas: lee `<raiz>/<AREA>/<codigo>/configuracion.json`.

Cada plantilla es una carpeta (pensada para versionarse en git), agrupada por área:

    plantillas/
     ├─ _comun/                  fuentes, logos e includes compartidos (no es plantilla)
     └─ FACTURA/
         └─ factura-simple/      ← el nombre de la carpeta es el código
             ├─ configuracion.json
             ├─ plantilla.html.j2   (receta pdf)
             ├─ pie.html.j2         (opcional: pie de página con número de página)
             └─ ejemplo.json        datos de muestra para el estudio y las pruebas

La carpeta raíz se elige con `configurar(plantillas=...)`, con la variable de entorno
`DJREPORT_PLANTILLAS` o, si no hay ninguna, son las plantillas de ejemplo del paquete.

Se lee del disco en cada llamada (son pocas carpetas y archivos chicos): así el
estudio ve una plantilla nueva o una configuración cambiada sin reiniciar.

`configuracion.json`:

    {
      "receta": "pdf",
      "descripcion": "Factura y boleta electrónica",
      "nombre_archivo": "Factura {{ serie }}-{{ numero }}.pdf",
      "pdf": {"formato": "A4", "margenes": {"arriba": "12mm"}, "pie": "pie.html.j2"},
      "datos_reales": {
        "listar": "facturacion.documentos.listar_para_estudio",
        "obtener": "facturacion.documentos.datos_para_estudio"
      }
    }

`datos_reales` es opcional y solo lo usa el estudio: `listar()` devuelve
`[{"id": ..., "etiqueta": ...}]` con documentos recientes de la base local y
`obtener(id)` los mismos datos que el servicio le pasa a `generar()`.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .errores import ErrorConfiguracion, PlantillaNoEncontrada

RAIZ_INCLUIDA = Path(__file__).resolve().parent / 'plantillas'
VARIABLE_PLANTILLAS = 'DJREPORT_PLANTILLAS'
CARPETA_COMUN = '_comun'
_raiz_configurada = None


def configurar(plantillas=None):
    """Fija la carpeta de plantillas que usan `generar()` y el estudio (`None` la restablece)."""
    global _raiz_configurada
    _raiz_configurada = Path(plantillas).resolve() if plantillas else None


def raiz_por_defecto():
    """`configurar()`, si no la variable `DJREPORT_PLANTILLAS`, si no las plantillas de ejemplo del paquete."""
    if _raiz_configurada:
        return _raiz_configurada
    variable = os.environ.get(VARIABLE_PLANTILLAS)
    return Path(variable).resolve() if variable else RAIZ_INCLUIDA


ARCHIVO_CONFIGURACION = 'configuracion.json'
ARCHIVO_EJEMPLO = 'ejemplo.json'

_OFFICE = 'application/vnd.openxmlformats-officedocument.'
RECETAS = {
    'docx': {'archivo': 'helpers.js', 'mime': _OFFICE + 'wordprocessingml.document', 'extension': 'docx'},
    'xlsx': {'archivo': 'content.handlebars', 'mime': _OFFICE + 'spreadsheetml.sheet', 'extension': 'xlsx'},
    'pdf': {'archivo': 'plantilla.html.j2', 'mime': 'application/pdf', 'extension': 'pdf'},
}


@dataclass(frozen=True)
class Plantilla:
    codigo: str
    area: str
    carpeta: Path
    receta: str
    motor: str = 'jinja2'
    muestra: str = ''
    recurso: str = ''
    descripcion: str = ''
    nombre_archivo: str = ''
    opciones: dict = field(default_factory=dict)
    datos_reales: dict = field(default_factory=dict)

    @property
    def archivo_principal(self):
        if self.motor == 'handlebars' and self.receta != 'docx':
            return 'content.handlebars'
        return RECETAS[self.receta]['archivo']

    @property
    def mime(self):
        return RECETAS[self.receta]['mime']

    @property
    def extension(self):
        return RECETAS[self.receta]['extension']

    @property
    def ruta_ejemplo(self):
        return self.carpeta / ARCHIVO_EJEMPLO

    def leer_ejemplo(self):
        """Los datos de `ejemplo.json`, o `{}` si la plantilla no trae."""
        if not self.ruta_ejemplo.is_file():
            return {}
        try:
            return json.loads(self.ruta_ejemplo.read_text(encoding='utf-8'))
        except json.JSONDecodeError as exc:
            raise ErrorConfiguracion(
                f'{self.codigo}/{ARCHIVO_EJEMPLO} no es JSON válido (línea {exc.lineno}): {exc.msg}'
            ) from exc


def plantillas(raiz=None):
    """Todas las plantillas, por código. Falla si dos carpetas usan el mismo código."""
    raiz = Path(raiz) if raiz else raiz_por_defecto()
    encontradas = {}
    if not raiz.is_dir():
        return encontradas
    for area in sorted(p for p in raiz.iterdir() if p.is_dir() and not p.name.startswith(('_', '.'))):
        for carpeta in sorted(p for p in area.iterdir() if p.is_dir()):
            if not (carpeta / ARCHIVO_CONFIGURACION).is_file():
                continue
            plantilla = leer(carpeta)
            if plantilla.codigo in encontradas:
                otra = encontradas[plantilla.codigo].area
                raise ErrorConfiguracion(
                    f'El código «{plantilla.codigo}» está repetido en {otra}/ y {area.name}/.'
                )
            encontradas[plantilla.codigo] = plantilla
    return encontradas


def obtener(codigo, raiz=None):
    try:
        return plantillas(raiz)[codigo]
    except KeyError:
        raise PlantillaNoEncontrada(f'No existe la plantilla «{codigo}».') from None


def leer(carpeta, texto_configuracion=None):
    """La plantilla de una carpeta; `texto_configuracion` reemplaza a `configuracion.json`
    (el estudio ejecuta con la configuración editada antes de guardarla)."""
    ruta = carpeta / ARCHIVO_CONFIGURACION
    if texto_configuracion is None:
        texto_configuracion = ruta.read_text(encoding='utf-8')
    try:
        configuracion = json.loads(texto_configuracion)
    except json.JSONDecodeError as exc:
        raise ErrorConfiguracion(
            f'{carpeta.name}/{ARCHIVO_CONFIGURACION} no es JSON válido (línea {exc.lineno}): {exc.msg}'
        ) from exc
    if not isinstance(configuracion, dict):
        raise ErrorConfiguracion(f'{carpeta.name}/{ARCHIVO_CONFIGURACION} debe ser un objeto JSON.')
    receta = configuracion.get('receta', 'pdf')
    if receta not in RECETAS:
        raise ErrorConfiguracion(
            f'{carpeta.name}: receta «{receta}» desconocida (disponibles: {", ".join(RECETAS)}).'
        )
    motor = configuracion.get('motor', 'jinja2')
    if motor not in ('handlebars', 'jinja2') or (motor != 'handlebars' and receta != 'pdf'):
        raise ErrorConfiguracion(f'{carpeta.name}: motor incompatible con {receta}.')
    plantilla = Plantilla(
        motor=motor, muestra=configuracion.get('muestra', ''),
        recurso=configuracion.get('recurso', ''),
        codigo=carpeta.name,
        area=carpeta.parent.name,
        carpeta=carpeta,
        receta=receta,
        descripcion=configuracion.get('descripcion', ''),
        nombre_archivo=configuracion.get('nombre_archivo', ''),
        opciones=configuracion.get(receta, {}) or {},
        datos_reales=configuracion.get('datos_reales', {}) or {},
    )
    necesarios = [plantilla.archivo_principal]
    if receta == 'docx':
        necesarios.append(plantilla.recurso)
    for nombre in necesarios:
        if (not isinstance(nombre, str) or Path(nombre).name != nombre
                or not (carpeta / nombre).is_file() or (carpeta / nombre).is_symlink()):
            raise ErrorConfiguracion(f'{carpeta.name}: falta {nombre}.')
    return plantilla
