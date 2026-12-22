"""Chromium caliente para imprimir PDF (y, en la fase 6, capturas PNG).

Abrir Chromium cuesta ~1–3 s, así que cada proceso mantiene **un** navegador
vivo en un hilo dedicado.

Las pestañas también se reutilizan, una por tipo de trabajo (`pestana`): en una
pestaña nueva imprimir un PDF cuesta 200–500 ms, porque su proceso de dibujo
arranca sin fuentes ni imágenes en memoria, y en una ya usada 20–40 ms. Entre
documentos la pestaña se vacía (`about:blank`: ventana y documento nuevos, sin
variables del anterior), se descarta si algo falla y se renueva cada
`USOS_POR_PESTANA` usos para acotar la memoria. Sin `pestana`, cada llamada usa
un contexto nuevo y desechable.

La API síncrona de Playwright no se puede compartir entre hilos ni usar dentro
de un bucle asyncio; el hilo dedicado resuelve las dos cosas: los hilos de
Django (o del estudio) encolan una función y esperan su resultado. Los PDF de un
mismo proceso salen uno detrás de otro, lo que además acota la memoria (~300 MB
de Chromium por proceso). Si el navegador se cae, se vuelve a abrir en el
siguiente documento.

Las pestañas retenidas ocupan memoria (≈ 400 MB por proceso frente a ≈ 80 MB
sin ellas); con `DJREPORT_REUTILIZAR_PESTANAS=0` se vuelve a una por documento.

Usa el Chromium que instala `playwright install chromium` (en la imagen del
backend: `BACKEND/Dockerfile`, `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`).
"""

import atexit
import logging
import os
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

USOS_POR_PESTANA = 200


class _Pestana:
    """Contexto y página de Chromium, con la cuenta de usos y si sigue sana."""

    def __init__(self, navegador, preparar=None):
        self.contexto = navegador.new_context()
        self.usos = 0
        self.rota = False
        try:
            self.pagina = self.contexto.new_page()
            self.pagina.on('crash', lambda _: setattr(self, 'rota', True))
            if preparar:
                preparar(self.pagina)
        except Exception:
            self.cerrar()
            raise

    def sirve(self):
        return not self.rota and not self.pagina.is_closed() and self.usos < USOS_POR_PESTANA

    def vaciar(self):
        try:
            self.pagina.goto('about:blank')
        except Exception:  # noqa: BLE001 — una pestaña que no se puede vaciar no se reutiliza
            logger.debug('No se pudo vaciar la pestaña', exc_info=True)
            self.rota = True

    def cerrar(self):
        _cerrar(self.contexto)


class _Navegador:
    def __init__(self):
        self._cola = queue.Queue()
        self._hilo = None
        self._candado = threading.Lock()

    def ejecutar(self, funcion, plazo=PLAZO_POR_DEFECTO, pestana=None, preparar=None, vaciar=True):
        """Corre `funcion(pagina)` en el hilo del navegador y devuelve su resultado.

        `pestana` nombra la página que se reutiliza; `preparar(pagina)` corre una
        sola vez al crearla y `vaciar=False` la conserva entre usos tal como está.
        """
        if os.environ.get('DJREPORT_REUTILIZAR_PESTANAS') == '0':
            pestana = None
        self._arrancar()
        futuro = Future()
        self._cola.put((funcion, futuro, pestana, preparar, vaciar))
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
        pestanas = {}
        try:
            while True:
                tarea = self._cola.get()
                if tarea is None:
                    break
                funcion, futuro, nombre, preparar, vaciar = tarea
                if not futuro.set_running_or_notify_cancel():
                    continue
                pestana = None
                try:
                    if playwright is None:
                        from playwright.sync_api import sync_playwright

                        playwright = sync_playwright().start()
                    if navegador is None or not navegador.is_connected():
                        pestanas.clear()
                        navegador = playwright.chromium.launch(args=ARGUMENTOS_CHROMIUM)
                    pestana = pestanas.pop(nombre, None)
                    if pestana is not None and not pestana.sirve():
                        pestana.cerrar()
                        pestana = None
                    if pestana is None:
                        pestana = _Pestana(navegador, preparar)
                    pestana.usos += 1
                    resultado = funcion(pestana.pagina)
                except ErrorNavegador as exc:
                    _descartar(pestana)
                    futuro.set_exception(exc)
                except Exception as exc:  # noqa: BLE001 — se entrega al que esperaba el documento
                    _descartar(pestana)
                    if navegador is not None and not navegador.is_connected():
                        navegador = None
                    futuro.set_exception(ErrorNavegador(_mensaje(exc)))
                else:
                    futuro.set_result(resultado)
                    # Después de entregar el documento: así vaciar no lo demora.
                    if nombre is None:
                        pestana.cerrar()
                        continue
                    if vaciar:
                        pestana.vaciar()
                    pestanas[nombre] = pestana
        finally:
            _cerrar(navegador)
            if playwright is not None:
                try:
                    playwright.stop()
                except Exception:  # noqa: BLE001
                    logger.debug('No se pudo detener Playwright', exc_info=True)


def _descartar(pestana):
    if pestana is not None:
        pestana.cerrar()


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


def ejecutar(funcion, plazo=PLAZO_POR_DEFECTO, pestana=None, preparar=None, vaciar=True):
    return _navegador.ejecutar(funcion, plazo, pestana, preparar, vaciar)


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
