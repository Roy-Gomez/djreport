"""DJreport: motor de documentos (PDF, Word y Excel) a partir de plantillas.

    from djreport import generar

    documento = generar('ejemplo-motor', datos)
    documento.contenido   # bytes del archivo
    documento.mime        # 'application/pdf'

Las plantillas son carpetas con un `configuracion.json` (ver `djreport.registro`).
Se eligen con `configurar(plantillas=...)`, con `DJREPORT_PLANTILLAS` o, si no hay
ninguna, son las de ejemplo del paquete. El estudio local se levanta con
`djreport start` (http://127.0.0.1:5489).
"""

from .errores import (
    ErrorConfiguracion,
    ErrorDocumento,
    ErrorNavegador,
    ErrorPlantilla,
    PlantillaNoEncontrada,
)
from .motor import Documento, generar, generar_desde_bd, generar_pdf_desde_html, renderizar_html
from .registro import configurar

__version__ = '0.1.5'

__all__ = [
    'Documento',
    'ErrorConfiguracion',
    'ErrorDocumento',
    'ErrorNavegador',
    'ErrorPlantilla',
    'PlantillaNoEncontrada',
    '__version__',
    'configurar',
    'generar',
    'generar_desde_bd',
    'generar_pdf_desde_html',
    'renderizar_html',
]
