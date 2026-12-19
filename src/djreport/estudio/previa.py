"""Recursos locales del visor Excel. Solo se sirven archivos de esta lista."""

from pathlib import Path

_ESTATICO = Path(__file__).resolve().parent / 'estatico'
_RECURSOS = {
    '/visor-excel': (_ESTATICO / 'excel.html', 'text/html; charset=utf-8'),
    '/excel.js': (_ESTATICO / 'excel.js', 'text/javascript; charset=utf-8'),
    '/excel.css': (_ESTATICO / 'excel.css', 'text/css; charset=utf-8'),
    '/exceljs.min.js': (
        _ESTATICO / 'lib/exceljs.min.js',
        'text/javascript',
    ),
}


def recursos_excel():
    return _RECURSOS.keys()


def recurso_excel(ruta):
    archivo, tipo = _RECURSOS[ruta]
    return archivo.read_bytes(), tipo
