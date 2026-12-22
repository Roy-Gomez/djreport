"""Receta pdf: HTML → PDF con Chromium (`page.pdf()` de Playwright).

Imprime con Chromium (el mismo motor de `chrome-pdf` de jsreport), así que el
HTML y el CSS de plantillas hechas para ese motor se conservan tal cual.

Opciones (bloque `"pdf"` de `configuracion.json`, o `generar_pdf_desde_html(**opciones)`):

    formato           "A4" (defecto), "Letter", "Legal", "A5"… — se ignora si hay ancho y alto
    ancho, alto       tamaño libre, p. ej. "80mm" y "200mm" para un ticket
    horizontal        false (defecto) / true
    margenes          {"arriba": "12.7mm", "derecha": …, "abajo": …, "izquierda": …}
    imprimir_fondo    true (defecto): colores y fondos de celdas
    escala            1 (defecto), entre 0.1 y 2
    usar_tamano_css   false (defecto); true respeta `@page { size: … }` de la plantilla
    encabezado, pie   archivo de la plantilla (p. ej. "pie.html.j2") que se renderiza con los
                      mismos datos; admite <span class="pageNumber"></span> y
                      <span class="totalPages"></span>. Necesita margen para caber y su
                      propio tamaño de letra (Chromium usa 0 por defecto)
    encabezado_html,  lo mismo pero con el HTML ya armado (para generar_pdf_desde_html)
    pie_html
    esperar_js        false (defecto); true espera a que la página ponga
                      `window.DOCUMENTO_LISTO = true` (gráficos ECharts dibujados por JS)
    tipo_medio        "print" (defecto) o "screen" para aplicar el CSS de pantalla
    plazo_segundos    30 (defecto): tiempo máximo para cargar e imprimir
"""

from dataclasses import dataclass, field, fields, replace

from .. import navegador
from ..errores import ErrorConfiguracion, ErrorNavegador

_MARGEN_POR_DEFECTO = '12.7mm'
_LADOS = {'arriba': 'top', 'derecha': 'right', 'abajo': 'bottom', 'izquierda': 'left'}


@dataclass(frozen=True)
class OpcionesPdf:
    formato: str = 'A4'
    ancho: str | None = None
    alto: str | None = None
    horizontal: bool = False
    margenes: dict = field(default_factory=dict)
    imprimir_fondo: bool = True
    escala: float = 1.0
    usar_tamano_css: bool = False
    encabezado: str | None = None
    pie: str | None = None
    encabezado_html: str | None = None
    pie_html: str | None = None
    esperar_js: bool = False
    tipo_medio: str = 'print'
    plazo_segundos: int = 30

    def con(self, **cambios):
        return replace(self, **cambios)

    def argumentos_playwright(self):
        margenes = {**dict.fromkeys(_LADOS, _MARGEN_POR_DEFECTO), **(self.margenes or {})}
        argumentos = {
            'landscape': self.horizontal,
            'print_background': self.imprimir_fondo,
            'scale': self.escala,
            'prefer_css_page_size': self.usar_tamano_css,
            'margin': {_LADOS[lado]: str(valor) for lado, valor in margenes.items()},
        }
        if self.ancho and self.alto:
            argumentos.update(width=str(self.ancho), height=str(self.alto))
        else:
            argumentos['format'] = self.formato
        if self.encabezado_html or self.pie_html:
            # Sin plantilla explícita Chromium imprime título y fecha: se pasa un span vacío.
            argumentos.update(
                display_header_footer=True,
                header_template=self.encabezado_html or '<span></span>',
                footer_template=self.pie_html or '<span></span>',
            )
        return argumentos


_CAMPOS = {f.name for f in fields(OpcionesPdf)}


def leer_opciones(opciones, codigo=''):
    """Valida el bloque de opciones: una clave mal escrita falla en vez de ignorarse en silencio."""
    opciones = dict(opciones or {})
    desconocidas = sorted(set(opciones) - _CAMPOS)
    if desconocidas:
        prefijo = f'{codigo}: ' if codigo else ''
        raise ErrorConfiguracion(
            f'{prefijo}opciones de pdf desconocidas: {", ".join(desconocidas)} '
            f'(válidas: {", ".join(sorted(_CAMPOS))}).'
        )
    margenes = opciones.get('margenes') or {}
    lados_malos = sorted(set(margenes) - set(_LADOS))
    if lados_malos:
        raise ErrorConfiguracion(f'margenes: lados desconocidos {", ".join(lados_malos)} (válidos: {", ".join(_LADOS)}).')
    if opciones.get('tipo_medio', 'print') not in ('print', 'screen'):
        raise ErrorConfiguracion('tipo_medio debe ser "print" o "screen".')
    return OpcionesPdf(**opciones)


def html_a_pdf(html, opciones=None):
    opciones = opciones or OpcionesPdf()
    argumentos = opciones.argumentos_playwright()
    plazo_ms = int(opciones.plazo_segundos * 1000)

    def imprimir(pagina):
        pagina.set_default_timeout(plazo_ms)
        pagina.emulate_media(media=opciones.tipo_medio)
        pagina.set_content(html, wait_until='load')
        if opciones.esperar_js:
            try:
                pagina.wait_for_function('() => window.DOCUMENTO_LISTO === true || window.JSREPORT_READY_TO_START === true')
            except Exception as exc:  # noqa: BLE001
                raise ErrorNavegador(
                    'La plantilla tiene esperar_js pero nunca puso window.DOCUMENTO_LISTO = true '
                    f'(plazo {opciones.plazo_segundos} s).'
                ) from exc
        # Los tickets ajustan la altura tras medir el contenido. Solo opciones
        # de presentación, nunca rutas de escritura ni argumentos arbitrarios.
        dinamicas = pagina.evaluate('window.JSREPORT_CHROME_PDF_OPTIONS || {}')
        for clave, destino in {
            'preferCSSPageSize': 'prefer_css_page_size', 'printBackground': 'print_background',
            'displayHeaderFooter': 'display_header_footer', 'headerTemplate': 'header_template',
            'footerTemplate': 'footer_template', 'margin': 'margin', 'format': 'format',
        }.items():
            if clave in dinamicas:
                argumentos[destino] = dinamicas[clave]
        # Puppeteer usa A4 en pulgadas con cuatro decimales. Playwright
        # redondea a dos y añade casi un punto a la altura de la página.
        if argumentos.get('format') == 'A4':
            del argumentos['format']
            argumentos.update(width='8.2677in', height='11.6929in')
        pagina.evaluate('document.fonts.ready.then(() => true)')
        return pagina.pdf(**argumentos)

    return navegador.ejecutar(imprimir, plazo=opciones.plazo_segundos + 30, pestana='pdf')
