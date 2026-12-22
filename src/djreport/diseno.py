"""Diseñador visual: convierte `diseno.json` en el HTML Jinja2 que imprime Chromium.

El estudio edita `diseno.json` (bandas con elementos colocados en píxeles, como
un reporte de Jasper) y al guardar o ejecutar este módulo lo traduce a
`plantilla.html.j2` (y `pie.html.j2` si hay banda de pie). Esos archivos se
generan: la fuente de verdad es `diseno.json`.

    {
      "version": 1,
      "css": "",                      CSS extra, tal cual
      "codigo_previo": "",            Jinja antes de todo ({% set total = ... %})
      "bandas": [
        {"tipo": "titulo",   "alto": 120, "elementos": [...]},
        {"tipo": "cabecera", "alto": 30,  "elementos": [...]},     encabezado de página (se repite en cada página)
        {"tipo": "columnas", "alto": 24,  "elementos": [...]},     encabezado de columnas (se repite en cada página)
        {"tipo": "grupo_enc","alto": 24,  "expresion": "fila.cliente", "elementos": [...]},   al cambiar el valor
        {"tipo": "detalle",  "alto": 22,  "lista": "items", "variable": "fila", "elementos": [...]},
        {"tipo": "grupo_pie","alto": 24,  "expresion": "fila.cliente", "elementos": [...]},   `fila` = última fila del grupo
        {"tipo": "resumen",  "alto": 90,  "elementos": [...]},
        {"tipo": "pie",      "alto": 30,  "elementos": [...]}      pie de página (pie.html.j2)
      ]
    }

Elementos (`x`, `y`, `ancho`, `alto` en px, relativos a su banda):

    texto        texto fijo                       `texto`
    campo        expresión Jinja                  `texto` = «cliente.nombre», `formato` = «moneda('PEN')»
    imagen       archivo de la plantilla          `texto` = nombre; con `origen: "expresion"`, una expresión
    rectangulo   caja con fondo y borde
    linea        rectángulo fino con color de fondo
    pagina       «Página X de Y» (solo pie)       `texto` = «Página {pagina} de {total}»
    codigo       HTML/Jinja libre dentro de la caja
    qr           código QR de una expresión       `texto` = «url»

Todos admiten `mostrar_si` (expresión Jinja). Un campo con `texto` que contenga `}}`
se rechaza: para código libre está el elemento `codigo`.
"""

import copy
import json
import math
import re

from .errores import ErrorDocumento

ARCHIVO_DISENO = 'diseno.json'
ARCHIVO_PIE = 'pie.html.j2'
ARCHIVO_PLANTILLA = 'plantilla.html.j2'

TIPOS_BANDA = ('titulo', 'cabecera', 'columnas', 'grupo_enc', 'detalle', 'grupo_pie', 'resumen', 'pie')
TIPOS_ELEMENTO = ('texto', 'campo', 'imagen', 'rectangulo', 'linea', 'pagina', 'codigo', 'qr', 'elipse')
NOMBRES_BANDA = {
    'titulo': 'Título', 'cabecera': 'Encabezado de página', 'columnas': 'Encabezado de columnas',
    'grupo_enc': 'Encabezado de grupo', 'detalle': 'Detalle', 'grupo_pie': 'Pie de grupo',
    'resumen': 'Resumen', 'pie': 'Pie de página',
}

_COLOR = re.compile(r'^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20}|transparent)$')
_FUENTE = re.compile(r"^[\w \-,'\"]{1,80}$")
_VARIABLE = re.compile(r'^[a-z_][a-z0-9_]{0,30}$')
_FORMATO = re.compile(r"^[a-z_][a-z_0-9]*(\([^(){}%]*\))?(\s*\|\s*[a-z_][a-z_0-9]*(\([^(){}%]*\))?)*$")
_LONGITUD = re.compile(r'^\s*(-?\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px)?\s*$')
_PROHIBIDO_EN_EXPRESION = ('}}', '{{', '{%', '%}', '{#', '#}')

_PX_POR = {'px': 1.0, 'in': 96.0, 'cm': 96 / 2.54, 'mm': 96 / 25.4, 'pt': 96 / 72, None: 1.0}
_PAGINAS = {'A4': (794, 1123), 'A5': (559, 794), 'LETTER': (816, 1056), 'LEGAL': (816, 1344)}
_MARGEN_PREDETERMINADO = '12.7mm'

ALINEACIONES = {'left': 'left', 'center': 'center', 'right': 'right', 'justify': 'justify'}
VERTICALES = {'top': 'flex-start', 'middle': 'center', 'bottom': 'flex-end'}
AJUSTES = ('contain', 'cover', 'fill')


def px(valor, por_defecto=0.0):
    """Longitud CSS («12mm», «0.5in», 24) → píxeles a 96 dpi."""
    if valor is None or valor == '':
        return por_defecto
    if isinstance(valor, (int, float)):
        return float(valor)
    coincide = _LONGITUD.match(str(valor))
    if not coincide:
        return por_defecto
    return float(coincide.group(1)) * _PX_POR[coincide.group(2)]


def tamano_pagina(opciones_pdf=None):
    """(ancho, alto, margenes) de la hoja en px según el bloque `pdf` de la configuración."""
    opciones = opciones_pdf or {}
    if opciones.get('ancho') and opciones.get('alto'):
        ancho, alto = px(opciones['ancho'], 794), px(opciones['alto'], 1123)
    else:
        ancho, alto = _PAGINAS.get(str(opciones.get('formato', 'A4')).upper(), _PAGINAS['A4'])
    if opciones.get('horizontal'):
        ancho, alto = alto, ancho
    margenes = opciones.get('margenes') or {}
    lados = {lado: px(margenes.get(lado), px(_MARGEN_PREDETERMINADO)) for lado in ('arriba', 'derecha', 'abajo', 'izquierda')}
    return ancho, alto, lados


def _numero(valor, por_defecto, donde, minimo=None, maximo=None):
    if valor is None or valor == '':
        return por_defecto
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        raise ErrorDocumento(f'{donde}: «{valor}» no es un número.') from None
    if not math.isfinite(numero):
        raise ErrorDocumento(f'{donde}: número no válido.')
    if minimo is not None:
        numero = max(minimo, numero)
    if maximo is not None:
        numero = min(maximo, numero)
    return round(numero, 2)


def _color(valor, por_defecto, donde):
    if valor is None or valor == '':
        return por_defecto
    if not isinstance(valor, str) or not _COLOR.match(valor):
        raise ErrorDocumento(f'{donde}: color no válido «{valor}».')
    return valor


def _texto(valor):
    return '' if valor is None else str(valor)


def _expresion(valor, donde):
    texto = _texto(valor).strip()
    if any(marca in texto for marca in _PROHIBIDO_EN_EXPRESION):
        raise ErrorDocumento(f'{donde}: escribe la expresión sin llaves (por ejemplo cliente.nombre).')
    return texto


def diseno_inicial(titulo='Título del documento'):
    """Diseño de partida: título con una línea y una banda de detalle vacía."""
    return {
        'version': 1, 'css': '', 'codigo_previo': '',
        'bandas': [
            {'id': 'titulo', 'tipo': 'titulo', 'alto': 90, 'elementos': [
                {'id': 'e1', 'tipo': 'texto', 'x': 0, 'y': 8, 'ancho': 400, 'alto': 30, 'texto': titulo,
                 'tamano': 18, 'negrita': True},
                {'id': 'e2', 'tipo': 'linea', 'x': 0, 'y': 52, 'ancho': 700, 'alto': 2, 'fondo': '#1f2937'},
            ]},
        ],
    }


def datos_ejemplo(titulo='Documento de ejemplo'):
    """`ejemplo.json` que acompaña a `diseno_ejemplo()`."""
    return {
        'titulo': titulo,
        'cliente': 'CLIENTE DE PRUEBA E.I.R.L.',
        'fecha': '2026-01-15',
        'items': [
            {'descripcion': 'Laptop 14" 16 GB / SSD 512 GB', 'cantidad': 2, 'precio': '3150.00', 'importe': '6300.00'},
            {'descripcion': 'Monitor 24" Full HD', 'cantidad': 3, 'precio': '589.90', 'importe': '1769.70'},
            {'descripcion': 'Teclado y mouse inalámbricos', 'cantidad': 5, 'precio': '89.50', 'importe': '447.50'},
        ],
        'total': '8517.20',
    }


def diseno_ejemplo(titulo='Documento de ejemplo'):
    """Diseño de una plantilla nueva: título, tabla de detalle, total y pie con número de página."""
    def texto(i, x, y, ancho, alto, contenido, **extra):
        return {'id': f'e{i}', 'tipo': 'texto', 'x': x, 'y': y, 'ancho': ancho, 'alto': alto, 'texto': contenido, **extra}

    def campo(i, x, y, ancho, alto, expresion, **extra):
        return {'id': f'e{i}', 'tipo': 'campo', 'x': x, 'y': y, 'ancho': ancho, 'alto': alto, 'texto': expresion, **extra}

    return {
        'version': 1, 'css': '', 'codigo_previo': '',
        'bandas': [
            {'id': 'titulo', 'tipo': 'titulo', 'alto': 96, 'elementos': [
                campo(1, 0, 6, 480, 34, 'titulo', tamano=20, negrita=True),
                texto(2, 0, 46, 60, 18, 'Cliente:', negrita=True),
                campo(3, 62, 46, 420, 18, 'cliente'),
                texto(4, 0, 66, 60, 18, 'Fecha:', negrita=True),
                campo(5, 62, 66, 200, 18, 'fecha', formato='fecha'),
                {'id': 'e6', 'tipo': 'linea', 'x': 0, 'y': 92, 'ancho': 700, 'alto': 2, 'fondo': '#1f2937'},
            ]},
            {'id': 'columnas', 'tipo': 'columnas', 'alto': 24, 'elementos': [
                texto(7, 0, 0, 380, 24, 'Descripción', negrita=True, fondo='#e5e7eb', vertical='middle', relleno=6),
                texto(8, 380, 0, 70, 24, 'Cant.', negrita=True, fondo='#e5e7eb', vertical='middle', alineacion='right', relleno=6),
                texto(9, 450, 0, 120, 24, 'Precio', negrita=True, fondo='#e5e7eb', vertical='middle', alineacion='right', relleno=6),
                texto(10, 570, 0, 130, 24, 'Importe', negrita=True, fondo='#e5e7eb', vertical='middle', alineacion='right', relleno=6),
            ]},
            {'id': 'detalle', 'tipo': 'detalle', 'alto': 22, 'lista': 'items', 'variable': 'fila', 'elementos': [
                campo(11, 0, 0, 380, 22, 'fila.descripcion', vertical='middle', relleno=6),
                campo(12, 380, 0, 70, 22, 'fila.cantidad', formato='cantidad', alineacion='right', vertical='middle', relleno=6),
                campo(13, 450, 0, 120, 22, 'fila.precio', formato='numero(2)', alineacion='right', vertical='middle', relleno=6),
                campo(14, 570, 0, 130, 22, 'fila.importe', formato='numero(2)', alineacion='right', vertical='middle', relleno=6),
                {'id': 'e15', 'tipo': 'linea', 'x': 0, 'y': 21, 'ancho': 700, 'alto': 1, 'fondo': '#d1d5db'},
            ]},
            {'id': 'resumen', 'tipo': 'resumen', 'alto': 40, 'elementos': [
                texto(16, 450, 8, 120, 22, 'TOTAL', negrita=True, alineacion='right', vertical='middle', relleno=6),
                campo(17, 570, 8, 130, 22, 'total', formato='moneda', negrita=True, alineacion='right',
                      vertical='middle', relleno=6, borde=1, color_borde='#1f2937'),
            ]},
            {'id': 'pie', 'tipo': 'pie', 'alto': 24, 'elementos': [
                {'id': 'e18', 'tipo': 'pagina', 'x': 450, 'y': 2, 'ancho': 250, 'alto': 18, 'texto': 'Página {pagina} de {total}',
                 'alineacion': 'right', 'tamano': 8, 'color': '#64748b'},
            ]},
        ],
    }


def normalizar(diseno):
    """Valida un diseño y lo devuelve limpio (tipos coherentes, una banda por tipo, en orden)."""
    if isinstance(diseno, str):
        try:
            diseno = json.loads(diseno) if diseno.strip() else {}
        except json.JSONDecodeError as exc:
            raise ErrorDocumento(
                f'{ARCHIVO_DISENO} no es JSON válido (línea {exc.lineno}, columna {exc.colno}): {exc.msg}.') from exc
    if not isinstance(diseno, dict):
        raise ErrorDocumento(f'{ARCHIVO_DISENO} debe ser un objeto JSON.')
    if not diseno.get('bandas') and not diseno.get('css') and not diseno.get('codigo_previo'):
        diseno = {**diseno_inicial(), **{k: v for k, v in diseno.items() if k != 'bandas'}}
    bandas_entrada = diseno.get('bandas') or []
    if not isinstance(bandas_entrada, list):
        raise ErrorDocumento('bandas debe ser una lista.')
    por_tipo = {}
    for banda in bandas_entrada:
        if not isinstance(banda, dict) or banda.get('tipo') not in TIPOS_BANDA:
            raise ErrorDocumento(f'Tipo de banda desconocido (válidos: {", ".join(TIPOS_BANDA)}).')
        if banda['tipo'] in por_tipo:
            raise ErrorDocumento(f'Solo puede haber una banda «{NOMBRES_BANDA[banda["tipo"]]}».')
        por_tipo[banda['tipo']] = _banda(banda)
    grupos = [por_tipo[t] for t in ('grupo_enc', 'grupo_pie') if t in por_tipo]
    if grupos:
        if 'detalle' not in por_tipo:
            raise ErrorDocumento('Los grupos (encabezado/pie de grupo) necesitan una banda Detalle.')
        expresion = next((g['expresion'] for g in grupos if g['expresion']), '')
        if not expresion:
            raise ErrorDocumento('Escribe la expresión de agrupación (por ejemplo fila.cliente) en el encabezado o pie de grupo.')
        for g in grupos:
            g['expresion'] = expresion
    return {
        'version': 1,
        'css': _texto(diseno.get('css')),
        'codigo_previo': _texto(diseno.get('codigo_previo')),
        'bandas': [por_tipo[tipo] for tipo in TIPOS_BANDA if tipo in por_tipo],
    }


def _banda(banda):
    tipo = banda['tipo']
    nombre = NOMBRES_BANDA[tipo]
    limpia = {
        'id': _texto(banda.get('id')) or tipo,
        'tipo': tipo,
        'alto': _numero(banda.get('alto'), 40, f'Banda {nombre}: alto', 4, 3000),
        'mostrar_si': _expresion(banda.get('mostrar_si'), f'Banda {nombre}: mostrar si'),
        'elementos': [],
    }
    if tipo == 'detalle':
        variable = _texto(banda.get('variable')) or 'fila'
        if not _VARIABLE.match(variable):
            raise ErrorDocumento(f'Banda Detalle: la variable «{variable}» debe ser minúsculas, números y guion bajo.')
        limpia['variable'] = variable
        limpia['lista'] = _expresion(banda.get('lista'), 'Banda Detalle: lista')
    if tipo in ('grupo_enc', 'grupo_pie'):
        limpia['expresion'] = _expresion(banda.get('expresion'), f'Banda {nombre}: expresión de agrupación')
    elementos = banda.get('elementos') or []
    if not isinstance(elementos, list):
        raise ErrorDocumento(f'Banda {nombre}: elementos debe ser una lista.')
    for posicion, elemento in enumerate(elementos, 1):
        limpia['elementos'].append(_elemento(elemento, f'Banda {nombre}, elemento {posicion}', tipo))
    return limpia


def _elemento(e, donde, tipo_banda):
    if not isinstance(e, dict) or e.get('tipo') not in TIPOS_ELEMENTO:
        raise ErrorDocumento(f'{donde}: tipo de elemento desconocido (válidos: {", ".join(TIPOS_ELEMENTO)}).')
    tipo = e['tipo']
    if tipo == 'pagina' and tipo_banda != 'pie':
        raise ErrorDocumento(f'{donde}: «Página X de Y» solo funciona en el pie de página.')
    limpio = {
        'id': _texto(e.get('id')),
        'tipo': tipo,
        'x': _numero(e.get('x'), 0, f'{donde}: x', -2000, 5000),
        'y': _numero(e.get('y'), 0, f'{donde}: y', -2000, 5000),
        'ancho': _numero(e.get('ancho'), 100, f'{donde}: ancho', 1, 5000),
        'alto': _numero(e.get('alto'), 20, f'{donde}: alto', 1, 5000),
        'texto': _texto(e.get('texto')),
        'mostrar_si': _expresion(e.get('mostrar_si'), f'{donde}: mostrar si'),
        'fuente': _texto(e.get('fuente')) or 'Arial',
        'tamano': _numero(e.get('tamano'), 10, f'{donde}: tamaño de letra', 3, 200),
        'negrita': bool(e.get('negrita')),
        'cursiva': bool(e.get('cursiva')),
        'subrayado': bool(e.get('subrayado')),
        'color': _color(e.get('color'), '#000000', f'{donde}: color'),
        'fondo': _color(e.get('fondo'), '', f'{donde}: fondo'),
        'borde': _numero(e.get('borde'), 0, f'{donde}: borde', 0, 50),
        'color_borde': _color(e.get('color_borde'), '#000000', f'{donde}: color del borde'),
        'radio': _numero(e.get('radio'), 0, f'{donde}: radio', 0, 500),
        'alineacion': e.get('alineacion') if e.get('alineacion') in ALINEACIONES else 'left',
        'vertical': e.get('vertical') if e.get('vertical') in VERTICALES else 'top',
        'relleno': _numero(e.get('relleno'), 2, f'{donde}: relleno', 0, 200),
        'formato': _texto(e.get('formato')).strip(),
        'origen': 'expresion' if e.get('origen') == 'expresion' else 'archivo',
        'ajuste': e.get('ajuste') if e.get('ajuste') in AJUSTES else 'contain',
    }
    if not _FUENTE.match(limpio['fuente']):
        raise ErrorDocumento(f'{donde}: nombre de fuente no válido.')
    if limpio['formato'] and not _FORMATO.match(limpio['formato']):
        raise ErrorDocumento(f'{donde}: formato no válido «{limpio["formato"]}» (por ejemplo moneda(\'PEN\') o fecha).')
    if tipo in ('campo', 'qr') or (tipo == 'imagen' and limpio['origen'] == 'expresion'):
        limpio['texto'] = _expresion(limpio['texto'], f'{donde}: expresión')
    if e.get('crece'):
        limpio['crece'] = True
    colapsa = e.get('colapsa')
    if isinstance(colapsa, dict) and colapsa.get('si'):
        limpio['colapsa'] = {
            'y': _numero(colapsa.get('y'), 0, f'{donde}: bloque y', 0, 5000),
            'alto': _numero(colapsa.get('alto'), 0, f'{donde}: bloque alto', 0, 5000),
            'si': _expresion(colapsa['si'], f'{donde}: condición del bloque'),
        }
    return limpio


# ── Generación ──────────────────────────────────────────────────────────

def _literal(texto):
    """Cadena como literal Jinja entre comillas dobles."""
    return json.dumps(texto, ensure_ascii=True)


def _n(valor):
    return f'{valor:g}'


def _estilo_caja(e, relativo_x=0.0):
    partes = [f'left:{_n(e["x"] + relativo_x)}px', f'top:{_n(e["y"])}px',
              f'width:{_n(e["ancho"])}px', f'height:{_n(e["alto"])}px']
    if e['fondo'] and e['fondo'] != 'transparent':
        partes.append(f'background:{e["fondo"]}')
    if e['borde']:
        partes.append(f'border:{_n(e["borde"])}px solid {e["color_borde"]}')
    if e['radio']:
        partes.append(f'border-radius:{_n(e["radio"])}px')
    return partes


def _estilo_texto(e):
    partes = [
        f'font-family:{e["fuente"]}', f'font-size:{_n(e["tamano"])}pt', f'color:{e["color"]}',
        f'padding:{_n(e["relleno"])}px', 'display:flex', f'align-items:{VERTICALES[e["vertical"]]}',
    ]
    if e['negrita']:
        partes.append('font-weight:bold')
    if e['cursiva']:
        partes.append('font-style:italic')
    if e['subrayado']:
        partes.append('text-decoration:underline')
    return partes


def _con_condicion(html, e, sangria):
    if not e['mostrar_si']:
        return html
    espacio = '  ' * sangria
    return f'{espacio}{{% if {e["mostrar_si"]} %}}\n{html}\n{espacio}{{% endif %}}'


def _elemento_html(e, sangria, relativo_x=0.0):
    espacio = '  ' * sangria
    tipo = e['tipo']
    caja = _estilo_caja(e, relativo_x)
    comun = 'position:absolute;box-sizing:border-box;overflow:hidden;'
    marca = ' data-crece' if e.get('crece') else ' data-caja' if tipo == 'rectangulo' else ''
    if tipo == 'elipse':
        caja.append('border-radius:50%')
    if tipo in ('rectangulo', 'linea', 'elipse'):
        if tipo == 'linea' and not e['fondo']:
            caja.append(f'background:{e["color"]}')
        cuerpo = f'{espacio}<div{marca} style="{comun}{";".join(caja)}"></div>'
    elif tipo == 'imagen':
        origen = e['texto'] if e['origen'] == 'expresion' else _literal(e['texto'])
        if not e['texto']:
            cuerpo = f'{espacio}<div style="{comun}{";".join(caja)}"></div>'
        else:
            cuerpo = (f'{espacio}<div style="{comun}{";".join(caja)}">'
                      f'<img src="{{{{ {origen} | imagen }}}}" alt="" '
                      f'style="width:100%;height:100%;object-fit:{e["ajuste"]};display:block"></div>')
    elif tipo == 'codigo':
        cuerpo = f'{espacio}<div style="{comun}{";".join(caja)}">\n{e["texto"]}\n{espacio}</div>'
    elif tipo == 'qr':
        if not e['texto']:
            cuerpo = f'{espacio}<div style="{comun}{";".join(caja)}"></div>'
        else:
            cuerpo = (f'{espacio}<div style="{comun}{";".join(caja)}">'
                      f'<img src="{{{{ ({e["texto"]}) | qr }}}}" alt="" '
                      f'style="width:100%;height:100%;object-fit:contain;display:block;image-rendering:pixelated"></div>')
    else:
        if tipo == 'texto':
            contenido = f'{{{{ {_literal(e["texto"])} | saltos }}}}'
        elif tipo == 'campo':
            expresion = e['texto'] or '""'
            if e['formato']:
                contenido = f'{{{{ ({expresion}) | {e["formato"]} }}}}'
            else:
                contenido = f'{{{{ ({expresion}) if ({expresion}) is not none else "" }}}}'
        else:  # pagina
            contenido = _contenido_pagina(e['texto'] or 'Página {pagina} de {total}')
        saltos = ';white-space:pre-wrap' if tipo == 'campo' and e['formato'] != 'marcado' else ''
        interior = f'<div style="width:100%;text-align:{ALINEACIONES[e["alineacion"]]}{saltos}">{contenido}</div>'
        cuerpo = f'{espacio}<div{marca} style="{comun}{";".join(caja + _estilo_texto(e))}">{interior}</div>'
    etiqueta = {'texto': 'Texto', 'campo': 'Campo', 'imagen': 'Imagen', 'rectangulo': 'Rectángulo',
                'linea': 'Línea', 'pagina': 'Página X de Y', 'codigo': 'Código', 'qr': 'Código QR', 'elipse': 'Elipse'}[tipo]
    html = _con_condicion(f'{espacio}<!-- {etiqueta} -->\n{cuerpo}', e, sangria)
    bloque = e.get('colapsa')
    if bloque:
        html += (f'\n{espacio}{{% if not ({bloque["si"]}) %}}<i data-colapsa="{_n(bloque["y"])},{_n(bloque["alto"])}" hidden></i>'
                 '{% endif %}')
    return html


# Como Jasper al imprimir: los textos marcados «crece» se estiran, empujan lo que tienen debajo y agrandan
# su caja y su banda; las bandas ocultas no dejan hueco.
_AJUSTE_ALTURAS = """<script>
document.querySelectorAll('.banda').forEach((banda) => {
  const huecos = [...new Set([...banda.querySelectorAll(':scope > i[data-colapsa]')].map((i) => i.dataset.colapsa))]
    .map((h) => h.split(',').map(Number));
  const items = [...banda.querySelectorAll(':scope > div')]
    .map((n) => ({ n, y: parseFloat(n.style.top), h: parseFloat(n.style.height) }))
    .sort((a, b) => a.y - b.y || a.h - b.h);
  const fin = (i) => i.y + i.h;
  for (const i of items) {
    i.baja = 0;
    for (const o of items) if (o !== i && fin(o) <= i.y + 0.5) i.baja = Math.max(i.baja, o.baja + o.extra || 0);
    i.extra = i.n.hasAttribute('data-crece') && i.n.firstElementChild
      ? Math.max(0, i.n.firstElementChild.offsetHeight + i.n.offsetHeight - i.n.clientHeight
          + 2 * parseFloat(i.n.style.padding || 0) - i.h) : 0;
  }
  for (const i of items) {
    if (!i.n.hasAttribute('data-caja')) continue;
    for (const o of items) {
      if (o !== i && o.y >= i.y - 0.5 && fin(o) <= fin(i) + 0.5) i.extra = Math.max(i.extra, o.baja - i.baja + o.extra);
    }
    for (const o of items) if (fin(i) <= o.y + 0.5) o.baja = Math.max(o.baja, i.baja + i.extra);
  }
  const subida = (y) => huecos.reduce((s, [hy, alto]) => s + (hy + alto <= y + 0.5 ? alto : 0), 0);
  for (const i of items) {
    i.n.style.top = i.y + i.baja - subida(i.y) + 'px';
    i.n.style.height = i.h + i.extra + 'px';
  }
  const crecio = Math.max(0, ...items.map((i) => i.baja + i.extra));
  banda.style.height = Math.max(0, parseFloat(banda.style.height) + crecio - huecos.reduce((s, h) => s + h[1], 0)) + 'px';
});
</script>
"""


def _contenido_pagina(plantilla):
    from html import escape
    texto = escape(plantilla)
    return (texto.replace('{pagina}', '<span class="pageNumber"></span>')
                 .replace('{total}', '<span class="totalPages"></span>'))


def _banda_html(banda, sangria):
    espacio = '  ' * sangria
    elementos = '\n'.join(_elemento_html(e, sangria + 1) for e in banda['elementos'])
    nombre = NOMBRES_BANDA[banda['tipo']]
    alto = _n(banda['alto'])
    return (f'{espacio}<div class="banda banda-{banda["tipo"]}" style="position:relative;height:{alto}px">'
            f'\n{espacio}  <!-- Banda: {nombre} -->\n{elementos}\n{espacio}</div>')


def _banda_condicionada(html, banda, sangria):
    if not banda['mostrar_si']:
        return html
    espacio = '  ' * sangria
    return f'{espacio}{{% if {banda["mostrar_si"]} %}}\n{html}\n{espacio}{{% endif %}}'


def generar(diseno, opciones_pdf=None):
    """{'plantilla.html.j2': HTML, 'pie.html.j2': HTML o None} a partir de un diseño."""
    diseno = normalizar(diseno)
    por_tipo = {b['tipo']: b for b in diseno['bandas']}
    cuerpo = []
    for tipo in ('titulo',):
        if tipo in por_tipo:
            cuerpo.append(_banda_condicionada(_banda_html(por_tipo[tipo], 2), por_tipo[tipo], 2))
    cabecera, columnas, detalle = por_tipo.get('cabecera'), por_tipo.get('columnas'), por_tipo.get('detalle')
    if cabecera or columnas or detalle:
        filas = []
        if cabecera or columnas:
            encabezados = ''.join(
                '\n        <tr><td>\n' + _banda_condicionada(_banda_html(b, 5), b, 5) + '\n        </td></tr>'
                for b in (cabecera, columnas) if b)
            filas.append('      <thead>' + encabezados + '\n      </thead>')
        if detalle:
            variable = detalle['variable']
            lista = detalle['lista'] or '[]'
            fila = _banda_html(detalle, 5)
            enc, pie_g = por_tipo.get('grupo_enc'), por_tipo.get('grupo_pie')

            def renglon(banda, valor=None):
                html = _banda_condicionada(_banda_html(banda, 5), banda, 5)
                interior = f'        <tr><td>\n{html}\n        </td></tr>'
                return f'        {{% with {variable} = {valor} %}}\n{interior}\n        {{% endwith %}}' if valor else interior

            if enc or pie_g:
                clave = (enc or pie_g)['expresion']
                bucle = [f'        {{% set gr = namespace(clave=none, ultima=none, primero=true) %}}',
                         f'        {{% for {variable} in ({lista}) or [] %}}',
                         f'        {{% set clave_actual = ({clave}) %}}']
                if pie_g:
                    bucle += ['        {% if not gr.primero and clave_actual != gr.clave %}', renglon(pie_g, 'gr.ultima'), '        {% endif %}']
                if enc:
                    bucle += ['        {% if gr.primero or clave_actual != gr.clave %}', renglon(enc), '        {% endif %}']
                bucle += [f'        <tr><td>\n{fila}\n        </td></tr>',
                          '        {% set gr.clave = clave_actual %}{% set gr.ultima = ' + variable + ' %}{% set gr.primero = false %}',
                          '        {% endfor %}']
                if pie_g:
                    bucle += ['        {% if not gr.primero %}', renglon(pie_g, 'gr.ultima'), '        {% endif %}']
                filas.append('      <tbody>\n' + '\n'.join(bucle) + '\n      </tbody>')
            else:
                filas.append(
                    f'      <tbody>\n        {{% for {variable} in ({lista}) or [] %}}\n'
                    f'        <tr><td>\n{fila}\n        </td></tr>\n        {{% endfor %}}\n      </tbody>')
        tabla = ('    <table class="bandas">\n' + '\n'.join(filas) + '\n    </table>')
        condicion = [b for b in (columnas, detalle) if b and b['mostrar_si']]
        if condicion and all(b['mostrar_si'] == condicion[0]['mostrar_si'] for b in (columnas, detalle) if b) and not cabecera:
            tabla = f'    {{% if {condicion[0]["mostrar_si"]} %}}\n{tabla}\n    {{% endif %}}'
        cuerpo.append(tabla)
    if 'resumen' in por_tipo:
        cuerpo.append(_banda_condicionada(_banda_html(por_tipo['resumen'], 2), por_tipo['resumen'], 2))

    previo = diseno['codigo_previo'].strip()
    css = diseno['css'].strip()
    plantilla = (
        '{# Generado por el diseñador de DJreport desde diseno.json: los cambios hechos aquí se pierden al guardar el diseño. #}\n'
        + (previo + '\n' if previo else '')
        + '<!DOCTYPE html>\n<html lang="es">\n<head>\n  <meta charset="utf-8">\n  <style>\n'
          '    * { box-sizing: border-box; }\n'
          '    body { margin: 0; font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #000; }\n'
          '    table.bandas { width: 100%; border-collapse: collapse; table-layout: fixed; }\n'
          '    table.bandas td { padding: 0; }\n'
          '    table.bandas tr { break-inside: avoid; }\n'
          '    thead { display: table-header-group; }\n'
          '    .banda { width: 100%; overflow: visible; }\n'
        + ('    ' + css.replace('\n', '\n    ') + '\n' if css else '')
        + '  </style>\n</head>\n<body>\n' + '\n'.join(cuerpo) + '\n'
        + (_AJUSTE_ALTURAS if any(e.get('crece') or e.get('colapsa') for b in diseno['bandas'] for e in b['elementos']) else '')
        + '</body>\n</html>\n'
    )
    return {ARCHIVO_PLANTILLA: plantilla, ARCHIVO_PIE: _pie(por_tipo.get('pie'), previo, opciones_pdf)}


def _pie(banda, previo, opciones_pdf):
    if not banda:
        return None
    _, _, margenes = tamano_pagina(opciones_pdf)
    izquierda = margenes['izquierda']
    elementos = '\n'.join(_elemento_html(e, 2, izquierda) for e in banda['elementos'])
    nombre = NOMBRES_BANDA['pie']
    pie = (
        '{# Generado por el diseñador de DJreport desde diseno.json. Chromium dibuja el pie sin el CSS de la plantilla. #}\n'
        + (previo + '\n' if previo else '')
        + f'<div style="position:relative;width:100%;height:{_n(banda["alto"])}px;font-family:Arial,sans-serif;'
          f'font-size:8pt;">\n  <!-- Banda: {nombre} -->\n{elementos}\n</div>\n'
    )
    return _banda_condicionada(pie, banda, 0)


def aplicar_configuracion(configuracion, diseno):
    """`configuracion.json` (dict) con el pie y el margen inferior que pide la banda de pie."""
    configuracion = copy.deepcopy(configuracion)
    pdf = configuracion.setdefault('pdf', {})
    pie = next((b for b in diseno['bandas'] if b['tipo'] == 'pie'), None)
    if pie:
        pdf['pie'] = ARCHIVO_PIE
        margenes = pdf.setdefault('margenes', {})
        necesario = pie['alto'] + 4
        if px(margenes.get('abajo'), px(_MARGEN_PREDETERMINADO)) < necesario:
            margenes['abajo'] = f'{math.ceil(necesario / _PX_POR["mm"])}mm'
    elif pdf.get('pie') == ARCHIVO_PIE:
        del pdf['pie']
    return configuracion


def archivos_generados(diseno, configuracion_texto=None):
    """Los archivos que debe tener la carpeta de la plantilla para este diseño.

    Devuelve {nombre: texto o None}: `None` significa «este archivo ya no corresponde»
    (el pie, si se quitó la banda). `configuracion.json` viene incluido si cambia.
    """
    diseno = normalizar(diseno)
    configuracion = {}
    if configuracion_texto:
        try:
            configuracion = json.loads(configuracion_texto)
        except json.JSONDecodeError:
            configuracion = {}
    nueva = aplicar_configuracion(configuracion, diseno)
    generados = generar(diseno, nueva.get('pdf'))
    if nueva != configuracion and configuracion_texto:
        generados['configuracion.json'] = json.dumps(nueva, ensure_ascii=False, indent=2) + '\n'
    return generados


def con_diseno(carpeta, cambios=None):
    """`cambios` con el HTML, el pie y la configuración que salen de `diseno.json`, si la plantilla lo tiene.

    Así `generar()` siempre imprime el diseño vigente (aunque se haya editado a mano o con git) y no
    depende de que alguien haya guardado antes los archivos generados.
    """
    from pathlib import Path
    carpeta = Path(carpeta)
    cambios = dict(cambios or {})
    if ARCHIVO_DISENO in cambios:
        texto = cambios[ARCHIVO_DISENO]
    elif (carpeta / ARCHIVO_DISENO).is_file():
        texto = (carpeta / ARCHIVO_DISENO).read_text(encoding='utf-8')
    else:
        return cambios or None
    configuracion = cambios.get('configuracion.json') or (carpeta / 'configuracion.json').read_text(encoding='utf-8')
    generados = archivos_generados(texto, configuracion)
    cambios.update({nombre: contenido for nombre, contenido in generados.items() if contenido is not None})
    return cambios
