"""Línea de comandos: `djreport start`, `djreport generar`, `djreport plantillas`, `djreport nueva`."""

import argparse
import json
import shutil
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__, motor, registro
from .errores import ErrorDocumento
from .estudio.servidor import PUERTO_POR_DEFECTO, crear_servidor


def _argumentos():
    parser = argparse.ArgumentParser(
        prog='djreport', description='DJreport: motor de documentos PDF, Word y Excel.')
    parser.add_argument('--version', action='version', version=f'djreport {__version__}')
    comandos = parser.add_subparsers(dest='comando', required=True)

    inicio = comandos.add_parser('start', help='Levanta el estudio local (http://127.0.0.1:5489).')
    inicio.add_argument('--puerto', type=int, default=PUERTO_POR_DEFECTO,
                        help=f'Puerto local (por defecto {PUERTO_POR_DEFECTO}).')
    inicio.add_argument('--plantillas', help='Carpeta de plantillas (por defecto DJREPORT_PLANTILLAS o las de ejemplo).')
    inicio.add_argument('--open', action='store_true', help='Abre el navegador al estar listo.')

    generar = comandos.add_parser('generar', help='Genera un documento desde una plantilla.')
    generar.add_argument('codigo', help='Código de la plantilla (nombre de su carpeta).')
    generar.add_argument('--datos', help='JSON con los datos (por defecto el ejemplo.json de la plantilla).')
    generar.add_argument('--plantillas', help='Carpeta de plantillas.')
    generar.add_argument('-o', '--salida', help='Archivo de salida (por defecto el nombre que da la plantilla).')

    listar = comandos.add_parser('plantillas', help='Lista las plantillas disponibles.')
    listar.add_argument('--plantillas', help='Carpeta de plantillas.')

    nueva = comandos.add_parser('nueva', help='Crea una carpeta de plantillas con la de ejemplo.')
    nueva.add_argument('carpeta', help='Carpeta que se crea (no debe existir con contenido).')
    return parser.parse_args()


def _raiz(argumentos):
    if getattr(argumentos, 'plantillas', None):
        registro.configurar(argumentos.plantillas)
    return registro.raiz_por_defecto()


def _iniciar(argumentos):
    raiz = _raiz(argumentos)
    try:
        servidor = crear_servidor(argumentos.puerto, raiz=raiz)
    except OSError as exc:
        print(f'No se pudo abrir el puerto {argumentos.puerto} ({exc}). ¿Ya hay otro estudio abierto? '
              f'Usa otro con --puerto {argumentos.puerto + 1}.', file=sys.stderr)
        return 1
    direccion = f'http://localhost:{servidor.puerto}'
    print(f'DJreport {__version__} en {direccion}  (Ctrl+C para salir)\nPlantillas: {raiz}')
    if argumentos.open:
        threading.Timer(0.5, webbrowser.open, args=(direccion,)).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print('Estudio detenido.')
    finally:
        servidor.server_close()
    return 0


def _generar(argumentos):
    raiz = _raiz(argumentos)
    plantilla = registro.obtener(argumentos.codigo, raiz)
    if argumentos.datos:
        try:
            datos = json.loads(Path(argumentos.datos).read_text(encoding='utf-8-sig'))
        except (OSError, json.JSONDecodeError) as exc:
            raise ErrorDocumento(f'No se pudo leer {argumentos.datos}: {exc}') from exc
    else:
        datos = plantilla.leer_ejemplo()
    documento = motor.generar(argumentos.codigo, datos, raiz)
    salida = Path(argumentos.salida or documento.nombre_archivo)
    salida.write_bytes(documento.contenido)
    print(f'{salida}  ({len(documento.contenido):,} bytes, {documento.mime})')
    return 0


def _plantillas(argumentos):
    raiz = _raiz(argumentos)
    encontradas = registro.plantillas(raiz)
    print(f'{len(encontradas)} plantilla(s) en {raiz}')
    for plantilla in sorted(encontradas.values(), key=lambda p: (p.area, p.codigo)):
        print(f'  {plantilla.area}/{plantilla.codigo}  [{plantilla.receta}]  {plantilla.descripcion}')
    return 0


def _nueva(argumentos):
    destino = Path(argumentos.carpeta)
    if destino.exists() and any(destino.iterdir()):
        print(f'«{destino}» ya existe y no está vacía.', file=sys.stderr)
        return 1
    shutil.copytree(registro.RAIZ_INCLUIDA, destino, dirs_exist_ok=True)
    print(f'Plantillas de ejemplo en {destino}\nSiguiente paso:  djreport start --plantillas "{destino}"')
    return 0


def principal():
    argumentos = _argumentos()
    acciones = {'start': _iniciar, 'generar': _generar, 'plantillas': _plantillas, 'nueva': _nueva}
    try:
        return acciones[argumentos.comando](argumentos)
    except ErrorDocumento as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 2
