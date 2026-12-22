"""Reinicio automático del estudio cuando cambia el código de DJreport.

`djreport start` deja un proceso supervisor que levanta el estudio en un proceso
hijo; el hijo vigila sus propios archivos y sale con `REINICIAR` cuando cambian.
La página abierta se reconecta, ve otra `VERSION` y se recarga. Las plantillas no
cuentan aquí: se releen solas sin reiniciar nada.
"""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REINICIAR = 3
MARCA_HIJO = 'DJREPORT_ESTUDIO_HIJO'
_PAQUETE = Path(__file__).resolve().parent
_EXTENSIONES = ('.py', '.js', '.css', '.html', '.png')


def huella(carpeta=_PAQUETE):
    """{archivo: (fecha, tamaño)} del código del paquete (sin las plantillas incluidas)."""
    archivos = {}
    for ruta in Path(carpeta).rglob('*'):
        partes = ruta.relative_to(carpeta).parts
        if ruta.suffix in _EXTENSIONES and partes[0] != 'plantillas' and '__pycache__' not in partes:
            try:
                estado = ruta.stat()
            except OSError:  # un editor lo está reemplazando
                continue
            archivos[str(ruta)] = (estado.st_mtime_ns, estado.st_size)
    return archivos


_INICIAL = huella()
VERSION = str(hash(tuple(sorted(_INICIAL.items()))))


def _esperar_cambio(desde, intervalo=1.0):
    """Bloquea hasta que el código cambie respecto de `desde` y termine de escribirse."""
    actual = desde
    while actual == desde:
        time.sleep(intervalo)
        actual = huella()
    while True:
        time.sleep(0.5)
        siguiente = huella()
        if siguiente == actual:
            return
        actual = siguiente


def vigilar(servidor):
    """Detiene `servidor` cuando cambia el código; el `Event` devuelto queda activado."""
    cambiado = threading.Event()

    def mirar():
        _esperar_cambio(_INICIAL)
        cambiado.set()
        servidor.shutdown()

    threading.Thread(target=mirar, daemon=True).start()
    return cambiado


def supervisar(argumentos):
    """Ejecuta `djreport <argumentos>` en un hijo y lo vuelve a levantar al cambiar el código."""
    primera = True
    try:
        while True:
            antes = huella()
            entorno = {**os.environ, MARCA_HIJO: 'primero' if primera else 'reinicio'}
            inicio = time.monotonic()
            codigo = subprocess.run([sys.executable, '-m', 'djreport', *argumentos], env=entorno).returncode
            if codigo == 0:
                return 0
            if codigo != REINICIAR:
                # Falló al arrancar (puerto ocupado, argumentos): no hay nada que esperar.
                if primera and time.monotonic() - inicio < 5:
                    return codigo
                print('El estudio se detuvo por un error. Corrige el código y se levanta solo (Ctrl+C para salir).')
                _esperar_cambio(antes)
            primera = False
            print('Cambios detectados: reiniciando el estudio…')
    except KeyboardInterrupt:
        return 0
