"""Errores del motor de documentos.

`ErrorPlantilla` lleva el archivo y la línea de la plantilla donde falló Jinja2,
para que el estudio (`estudio_documentos`) y los logs señalen el lugar exacto en
vez de devolver un PDF en blanco.
"""

import traceback
from pathlib import Path

import jinja2


class ErrorDocumento(Exception):
    """Base de todos los errores del motor."""


class PlantillaNoEncontrada(ErrorDocumento):
    """El código pedido no corresponde a ninguna carpeta de `plantillas/`."""


class ErrorConfiguracion(ErrorDocumento):
    """`configuracion.json` falta, no es JSON válido o trae una receta u opción desconocida."""


class ErrorNavegador(ErrorDocumento):
    """Chromium no arrancó, se cayó o no terminó de imprimir a tiempo."""


class ErrorPlantilla(ErrorDocumento):
    """Jinja2 no pudo compilar o ejecutar la plantilla."""

    def __init__(self, mensaje, *, codigo='', archivo='', linea=None, fragmento=None):
        self.mensaje = mensaje
        self.codigo = codigo
        self.archivo = archivo
        self.linea = linea
        self.fragmento = fragmento or []
        lugar = f'{archivo}:{linea}' if archivo and linea else archivo
        super().__init__(f'[{codigo}] {lugar} — {mensaje}' if lugar else f'[{codigo}] {mensaje}')

    def como_dict(self):
        return {
            'codigo': self.codigo,
            'archivo': self.archivo,
            'linea': self.linea,
            'mensaje': self.mensaje,
            'fragmento': self.fragmento,
        }

    @classmethod
    def desde_excepcion(cls, exc, *, codigo, carpeta, fuentes=None):
        """Arma el error con la línea de la plantilla que lo causó.

        Los errores de sintaxis la traen en `lineno`; los de ejecución (una
        división por cero, un filtro que recibe basura) la tienen en el
        traceback, porque Jinja2 reescribe sus frames con el nombre del
        archivo de la plantilla y su línea. `fuentes` ({ruta: texto}) es el
        texto sin guardar del estudio, para mostrar el fragmento que se ejecutó.
        """
        archivo, linea = '', None
        if isinstance(exc, jinja2.TemplateSyntaxError):
            archivo, linea = exc.filename or exc.name or '', exc.lineno
        else:
            for frame in reversed(traceback.extract_tb(exc.__traceback__)):
                if frame.filename.endswith(('.j2', '.html', '.css', '.txt')):
                    archivo, linea = frame.filename, frame.lineno
                    break
        if isinstance(exc, jinja2.TemplateSyntaxError):
            mensaje = exc.message or str(exc)
        else:
            mensaje = f'{type(exc).__name__}: {exc}'
        ruta = Path(archivo) if archivo else None
        fragmento = _fragmento(ruta, linea, (fuentes or {}).get(str(ruta))) if ruta and linea else []
        if ruta:
            try:
                archivo = ruta.relative_to(carpeta.parent.parent).as_posix()
            except ValueError:
                archivo = ruta.name
        return cls(mensaje, codigo=codigo, archivo=archivo, linea=linea, fragmento=fragmento)


def _fragmento(ruta, linea, texto=None, contexto=3):
    """Las líneas alrededor del error, como [(número, texto, es_la_del_error)]."""
    try:
        lineas = (texto if texto is not None else ruta.read_text(encoding='utf-8')).splitlines()
    except OSError:
        return []
    inicio = max(1, linea - contexto)
    fin = min(len(lineas), linea + contexto)
    return [(n, lineas[n - 1], n == linea) for n in range(inicio, fin + 1)]
