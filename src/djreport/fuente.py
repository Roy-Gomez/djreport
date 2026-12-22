"""Datos de una plantilla leídos de la base, con su `fuente.json` (sin abrir el estudio)."""

import json

from . import registro
from .errores import ErrorDocumento
from .estudio import conexiones


def datos_de_bd(codigo, parametros=None, conexion=None, clave=None, raiz=None):
    """Ejecuta las consultas de `fuente.json` y devuelve el dict para la plantilla.

    `parametros` ({nombre: valor}) reemplaza los valores guardados; `conexion`
    usa otra conexión; `clave` sirve si la conexión no guarda la contraseña.
    """
    plantilla = registro.obtener(codigo, raiz)
    ruta = plantilla.carpeta / 'fuente.json'
    if not ruta.is_file():
        raise ErrorDocumento(f'{codigo} no tiene fuente.json: elige su conexión en «Base de datos» y marca «Recordar».')
    try:
        fuente = json.loads(ruta.read_text(encoding='utf-8-sig'))
    except ValueError:
        raise ErrorDocumento(f'El fuente.json de {codigo} no es un JSON válido.') from None
    if conexion:
        fuente['conexion'] = conexion
    if clave:
        fuente['clave'] = clave
    if parametros:
        guardados = fuente.get('parametros') or {}
        desconocidos = sorted(set(parametros) - set(guardados))
        if desconocidos:
            raise ErrorDocumento(f'Parámetros que la plantilla no tiene: {", ".join(desconocidos)}. '
                                 f'Tiene: {", ".join(guardados) or "ninguno"}.')
        for nombre, valor in parametros.items():
            anterior = guardados[nombre] if isinstance(guardados[nombre], dict) else {}
            guardados[nombre] = {**anterior, 'valor': valor}
    return conexiones.consultar(codigo, fuente)
