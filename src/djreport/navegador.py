"""Chromium caliente para imprimir PDF (y, en la fase 6, capturas PNG).

Abrir Chromium cuesta ~1–3 s; abrir una pestaña en uno ya abierto, ~50 ms. Por
eso cada proceso mantiene **un** navegador vivo en un hilo dedicado y cada
documento usa un contexto nuevo (aislado: sin cookies ni caché del anterior).

La API síncrona de Playwright no se puede compartir entre hilos ni usar dentro
de un bucle asyncio; el hilo dedicado resuelve las dos cosas: los hilos de
Django (o del estudio) encolan una función y esperan su resultado. Los PDF de un
mismo proceso salen uno detrás de otro, lo que además acota la memoria (~300 MB
de Chromium por proceso). Si el navegador se cae, se vuelve a abrir en el
siguiente documento.

Usa el Chromium que instala `playwright install chromium` (en la imagen del
backend: `BACKEND/Dockerfile`, `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`).
"""

import atexit
import logging
import queue
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as TiempoAgotado

from .errores import ErrorNavegador

logger = logging.getLogger(__name__)

ARGUMENTOS_CHROMIUM = [
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-default-apps',
    '--no-first-run',
    '--mute-audio',
]

PLAZO_POR_DEFECTO = 60


class _Navegador:
    def __init__(self):
        self._cola = queue.Queue()
        self._hilo = None
        self._candado = threading.Lock()

    def ejecutar(self, funcion, plazo=PLAZO_POR_DEFECTO):
        """Corre `funcion(pagina)` en el hilo del navegador y devuelve su resultado."""
        self._arrancar()
        futuro = Future()
        self._cola.put((funcion, futuro))
        try:
            return futuro.result(timeout=plazo)
        except TiempoAgotado as exc:
            futuro.cancel()
            raise ErrorNavegador(f'Chromium no terminó en {plazo} s.') from exc

    def detener(self, espera=10):
        with self._candado:
            hilo = self._hilo
            self._hilo = None
        if hilo and hilo.is_alive():
            self._cola.put(None)
            hilo.join(espera)

    def _arrancar(self):
        with self._candado:
            if self._hilo is None or not self._hilo.is_alive():
                self._hilo = threading.Thread(target=self._bucle, name='motor-documentos-chromium', daemon=True)
                self._hilo.start()

    def _bucle(self):
        playwright = None
        navegador = None
        try:
            while True:
                tarea = self._cola.get()
                if tarea is None:
                    break
                funcion, futuro = tarea
                if not futuro.set_running_or_notify_cancel():
                    continue
                try:
                    if playwright is None:
                        from playwright.sync_api import sync_playwright

                        playwright = sync_playwright().start()
                    if navegador is None or not navegador.is_connected():
                        navegador = playwright.chromium.launch(args=ARGUMENTOS_CHROMIUM)
                    contexto = navegador.new_context()
                    try:
                        resultado = funcion(contexto.new_page())
                    finally:
                        _cerrar(contexto)
                except ErrorNavegador as exc:
                    futuro.set_exception(exc)
                except Exception as exc:  # noqa: BLE001 — se entrega al que esperaba el documento
                    if navegador is not None and not navegador.is_connected():
                        navegador = None
                    futuro.set_exception(ErrorNavegador(_mensaje(exc)))
                else:
                    futuro.set_result(resultado)
        finally:
            _cerrar(navegador)
            if playwright is not None:
                try:
                    playwright.stop()
                except Exception:  # noqa: BLE001
                    logger.debug('No se pudo detener Playwright', exc_info=True)


def _cerrar(objeto):
    if objeto is None:
        return
    try:
        objeto.close()
    except Exception:  # noqa: BLE001
        logger.debug('No se pudo cerrar %r', objeto, exc_info=True)


def _mensaje(exc):
    texto = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    if "Executable doesn't exist" in str(exc):
        return 'Chromium no está instalado: ejecutar «playwright install chromium».'
    return f'{type(exc).__name__}: {texto}'


_navegador = _Navegador()
atexit.register(_navegador.detener)


def ejecutar(funcion, plazo=PLAZO_POR_DEFECTO):
    return _navegador.ejecutar(funcion, plazo)


_disponible = None


def chromium_disponible():
    """True si Chromium arranca (lo usan las pruebas para saltarse las que lo necesitan, p. ej. en la CI)."""
    global _disponible
    if _disponible is None:
        try:
            _disponible = ejecutar(lambda pagina: True, plazo=120)
        except ErrorNavegador:
            _disponible = False
    return _disponible
