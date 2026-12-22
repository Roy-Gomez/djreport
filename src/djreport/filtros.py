"""Filtros Jinja2 en español para las plantillas de documentos.

Los montos llegan ya calculados desde Django: acá solo se formatean para
mostrar, nunca se recalcula nada. El formato numérico es el de Perú (coma de
miles y punto decimal: `1,234.50`), igual que los helpers de Handlebars de otros motores
(`toLocaleString('es-PE')`), para que el PDF migrado salga idéntico.

Uso en una plantilla:

    {{ total | soles }}                      → S/ 1,234.50
    {{ total | moneda(comprobante.moneda) }} → US$ 1,234.50 si moneda == 'USD'
    {{ precio | numero(3) }}                 → 37.500
    {{ cantidad | cantidad }}                → 2  /  1.5
    {{ total | en_letras('USD') }}           → MIL DOSCIENTOS TREINTA Y CUATRO CON 50/100 DÓLARES
    {{ emision | fecha }}                    → 18/12/2026
    {{ emision | fecha_larga }}              → 18 de diciembre de 2026
    {{ observacion | saltos }}               → texto escapado con <br> en cada salto
    <img src="{{ 'logo.svg' | imagen }}">    → data:image/svg+xml;base64,…
    <style>{{ 'Calibri-Regular.ttf' | fuente('Calibri') }}</style>
"""

import base64
import mimetypes
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from markupsafe import Markup, escape

from .errores import ErrorDocumento

ZONA_LIMA = ZoneInfo('America/Lima')

MESES = (
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
)

MONEDAS = {
    'PEN': {'simbolo': 'S/', 'nombre': 'SOLES'},
    'USD': {'simbolo': 'US$', 'nombre': 'DÓLARES'},
}
_ALIAS_MONEDA = {'SOLES': 'PEN', 'S/': 'PEN', 'DOLARES': 'USD', 'DÓLARES': 'USD', 'US$': 'USD'}


# ── Números y montos ────────────────────────────────────────────────────

def a_decimal(valor):
    """Cualquier número (int, float, Decimal, '1234.5', '1,234.50', None) como Decimal; basura → 0."""
    if isinstance(valor, Decimal):
        return valor
    if valor is None or valor == '':
        return Decimal(0)
    if isinstance(valor, float):
        return Decimal(repr(valor))
    try:
        return Decimal(str(valor).replace(',', '').strip())
    except InvalidOperation:
        return Decimal(0)


def numero(valor, decimales=2):
    """`1234.5` → `1,234.50` (decimales fijos, redondeo comercial)."""
    cuantizado = a_decimal(valor).quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)
    return f'{cuantizado:,.{decimales}f}'


def cantidad(valor, maximo_decimales=3):
    """Entera si lo es (`2`), con hasta 3 decimales si no (`1.5`, `0.125`)."""
    texto = numero(valor, maximo_decimales)
    return texto.rstrip('0').rstrip('.') if '.' in texto else texto


def codigo_moneda(moneda):
    codigo = str(moneda or 'PEN').strip().upper()
    return _ALIAS_MONEDA.get(codigo, codigo if codigo in MONEDAS else 'PEN')


def simbolo_moneda(moneda='PEN'):
    return MONEDAS[codigo_moneda(moneda)]['simbolo']


def nombre_moneda(moneda='PEN'):
    return MONEDAS[codigo_moneda(moneda)]['nombre']


def moneda(valor, codigo='PEN', decimales=2):
    return f'{simbolo_moneda(codigo)} {numero(valor, decimales)}'


def soles(valor, decimales=2):
    return moneda(valor, 'PEN', decimales)


def dolares(valor, decimales=2):
    return moneda(valor, 'USD', decimales)


# ── Monto en letras ─────────────────────────────────────────────────────

_UNIDADES = ('', 'UNO', 'DOS', 'TRES', 'CUATRO', 'CINCO', 'SEIS', 'SIETE', 'OCHO', 'NUEVE')
_DIEZ_A_DIECINUEVE = (
    'DIEZ', 'ONCE', 'DOCE', 'TRECE', 'CATORCE', 'QUINCE',
    'DIECISÉIS', 'DIECISIETE', 'DIECIOCHO', 'DIECINUEVE',
)
_VEINTI = (
    'VEINTE', 'VEINTIUNO', 'VEINTIDÓS', 'VEINTITRÉS', 'VEINTICUATRO',
    'VEINTICINCO', 'VEINTISÉIS', 'VEINTISIETE', 'VEINTIOCHO', 'VEINTINUEVE',
)
_DECENAS = (
    '', 'DIEZ', 'VEINTE', 'TREINTA', 'CUARENTA', 'CINCUENTA',
    'SESENTA', 'SETENTA', 'OCHENTA', 'NOVENTA',
)
_CENTENAS = (
    '', 'CIENTO', 'DOSCIENTOS', 'TRESCIENTOS', 'CUATROCIENTOS', 'QUINIENTOS',
    'SEISCIENTOS', 'SETECIENTOS', 'OCHOCIENTOS', 'NOVECIENTOS',
)


def _hasta_999(n):
    if n == 0:
        return ''
    if n == 100:
        return 'CIEN'
    centena, resto = divmod(n, 100)
    partes = [_CENTENAS[centena]] if centena else []
    if resto:
        if resto < 10:
            partes.append(_UNIDADES[resto])
        elif resto < 20:
            partes.append(_DIEZ_A_DIECINUEVE[resto - 10])
        elif resto < 30:
            partes.append(_VEINTI[resto - 20])
        else:
            decena, unidad = divmod(resto, 10)
            partes.append(_DECENAS[decena] + (f' Y {_UNIDADES[unidad]}' if unidad else ''))
    return ' '.join(partes)


def _apocope(texto):
    """Delante de MIL o MILLONES: «VEINTIUNO» → «VEINTIÚN», «... Y UNO» → «... Y UN»."""
    if texto.endswith('VEINTIUNO'):
        return texto[:-len('VEINTIUNO')] + 'VEINTIÚN'
    if texto.endswith('UNO'):
        return texto[:-1]
    return texto


def entero_en_letras(n):
    if n == 0:
        return 'CERO'
    partes = []
    millones, resto = divmod(n, 1_000_000)
    if millones:
        partes.append('UN MILLÓN' if millones == 1 else f'{_apocope(entero_en_letras(millones))} MILLONES')
    miles, unidades = divmod(resto, 1000)
    if miles:
        partes.append('MIL' if miles == 1 else f'{_apocope(_hasta_999(miles))} MIL')
    if unidades:
        partes.append(_hasta_999(unidades))
    return ' '.join(partes)


def en_letras(valor, moneda='PEN'):
    """`1234.5` → `MIL DOSCIENTOS TREINTA Y CUATRO CON 50/100 SOLES` (leyenda de SUNAT)."""
    monto = abs(a_decimal(valor)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    entero = int(monto)
    centimos = int((monto - entero) * 100)
    return f'{entero_en_letras(entero)} CON {centimos:02d}/100 {nombre_moneda(moneda)}'


# ── Fechas ──────────────────────────────────────────────────────────────

def a_fecha(valor):
    """date, datetime o texto ISO (`2026-12-18`, `2026-12-18T10:30:00-05:00`) → date/datetime; basura → None."""
    if isinstance(valor, (date, datetime)):
        return valor
    if not valor:
        return None
    texto = str(valor).strip().replace('Z', '+00:00')
    try:
        return datetime.fromisoformat(texto) if 'T' in texto or ' ' in texto else date.fromisoformat(texto)
    except ValueError:
        return None


def _en_lima(valor):
    if isinstance(valor, datetime) and valor.tzinfo is not None:
        return valor.astimezone(ZONA_LIMA)
    return valor


def fecha(valor, formato='%d/%m/%Y'):
    convertido = _en_lima(a_fecha(valor))
    return convertido.strftime(formato) if convertido else ''


def fecha_hora(valor):
    return fecha(valor, '%d/%m/%Y %H:%M')


def fecha_larga(valor):
    """`2026-12-18` → `18 de diciembre de 2026`."""
    convertido = _en_lima(a_fecha(valor))
    if not convertido:
        return ''
    return f'{convertido.day} de {MESES[convertido.month - 1]} de {convertido.year}'


def ahora():
    """Fecha y hora de Lima al momento de generar (para «Generado el …»)."""
    return datetime.now(ZONA_LIMA)


# ── Texto ───────────────────────────────────────────────────────────────

_BR = re.compile(r'<br\s*/?>', re.IGNORECASE)


def saltos(texto):
    """Escapa el HTML y convierte cada salto (`\\n` o `<br>`) en `<br>`; descarta líneas vacías."""
    limpio = _BR.sub('\n', '' if texto is None else str(texto))
    lineas = [escape(linea.strip()) for linea in limpio.splitlines() if linea.strip()]
    return Markup('<br>').join(lineas)


_ETIQUETAS = re.compile(r'&lt;(/?(?:b|i|u)|br\s*/?)&gt;', re.IGNORECASE)


def marcado(texto):
    """Como `markup="html"` de Jasper, solo con <b>, <i>, <u> y <br>: todo lo demás se escapa."""
    limpio = str(escape('' if texto is None else str(texto)))
    return Markup(_ETIQUETAS.sub(r'<\1>', limpio).replace('\n', '<br>'))


def qr(texto):
    """Código QR como imagen SVG en un data URI: `<img src="{{ url | qr }}">`."""
    try:
        import segno
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ErrorDocumento('El filtro qr necesita el paquete «segno» (pip install segno).') from exc
    import io
    salida = io.BytesIO()
    segno.make('' if texto is None else str(texto), error='m', micro=False).save(salida, kind='svg', scale=4, border=0, xmldecl=False, nl=False)
    return 'data:image/svg+xml;base64,' + base64.b64encode(salida.getvalue()).decode('ascii')


# ── Archivos embebidos (imágenes y fuentes) ─────────────────────────────

_FORMATO_FUENTE = {'.ttf': 'truetype', '.otf': 'opentype', '.woff': 'woff', '.woff2': 'woff2'}


def buscar_archivo(nombre, carpetas):
    """El archivo `nombre` en la carpeta de la plantilla o en `_comun/`; no permite salir de ellas."""
    for carpeta in carpetas:
        ruta = (carpeta / nombre).resolve()
        if ruta.is_file() and ruta.is_relative_to(carpeta.resolve()):
            return ruta
    raise FileNotFoundError(f'No se encontró «{nombre}» en la plantilla ni en _comun/.')


def data_uri(ruta):
    mime = mimetypes.guess_type(ruta.name)[0] or 'application/octet-stream'
    if ruta.suffix.lower() == '.svg':
        mime = 'image/svg+xml'
    codificado = base64.b64encode(ruta.read_bytes()).decode('ascii')
    return f'data:{mime};base64,{codificado}'


def crear_filtros_de_archivos(carpetas):
    """`imagen` y `fuente` ligados a las carpetas de una plantilla.

    Todo va embebido como `data:` porque el HTML se carga con `set_content`
    (página `about:blank`): Chromium no puede leer rutas `file://` ni conviene
    que el PDF dependa de la red.
    """

    def imagen(nombre):
        if not nombre:
            return ''
        texto = str(nombre)
        if texto.startswith(('data:', 'http://', 'https://')):
            return texto
        return data_uri(buscar_archivo(texto, carpetas))

    def fuente(nombre, familia, peso=400, estilo='normal'):
        ruta = buscar_archivo(str(nombre), carpetas)
        formato = _FORMATO_FUENTE.get(ruta.suffix.lower(), 'truetype')
        return Markup(
            '@font-face{font-family:"%s";font-weight:%s;font-style:%s;src:url(%s) format("%s");}'
        ) % (familia, int(peso), estilo, Markup(data_uri(ruta)), formato)

    return {'imagen': imagen, 'fuente': fuente}


def _valores(filas, campo):
    """Los números de la columna `campo`, sin los vacíos (la base suele entregarlos como texto)."""
    valores = (f.get(campo) for f in filas or [] if isinstance(f, dict))
    return [a_decimal(v) for v in valores if v not in (None, '')]


# Como las variables de Jasper (Sum, Average, Lowest, Highest): `filas | suma('importe')`.
def suma(filas, campo):
    return sum(_valores(filas, campo), Decimal(0))


def promedio(filas, campo):
    valores = _valores(filas, campo)
    return sum(valores, Decimal(0)) / len(valores) if valores else Decimal(0)


def minimo(filas, campo):
    return min(_valores(filas, campo), default=Decimal(0))


def maximo(filas, campo):
    return max(_valores(filas, campo), default=Decimal(0))


FILTROS = {
    'suma': suma,
    'promedio': promedio,
    'minimo': minimo,
    'maximo': maximo,
    'numero': numero,
    'cantidad': cantidad,
    'moneda': moneda,
    'soles': soles,
    'dolares': dolares,
    'simbolo_moneda': simbolo_moneda,
    'nombre_moneda': nombre_moneda,
    'en_letras': en_letras,
    'fecha': fecha,
    'fecha_hora': fecha_hora,
    'fecha_larga': fecha_larga,
    'saltos': saltos,
    'marcado': marcado,
    'qr': qr,
}

GLOBALES = {
    'ahora': ahora,
}
