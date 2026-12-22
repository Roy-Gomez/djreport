"""Exporta un reporte de receta pdf a Word o Excel, como los exportadores de Jasper.

Chromium dibuja el HTML ya con los datos; de ahí se leen las posiciones de cada
texto, caja e imagen y se arman en una rejilla: celdas combinadas con sus bordes,
fondos y letras. Sirve igual para plantillas visuales y de código.

El pie de página (número de página) es propio del PDF y no se exporta.
"""

import base64
import re
import zipfile
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import diseno, navegador
from .errores import ErrorDocumento

FORMATOS = {
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}
_MAXIMO_COLUMNAS_WORD = 63
_NUMERO = re.compile(r'^-?(?:\d{1,3}(?:,\d{3})+|[1-9]\d{0,14}|0)(\.\d+)?$')

_LEER = r"""async () => {
    const color = c => {
        const m = c.match(/[\d.]+/g);
        if (!m || (m.length > 3 && +m[3] === 0)) return null;
        return m.slice(0, 3).map(n => (+n).toString(16).padStart(2, '0')).join('').toUpperCase();
    };
    const rect = (n, s) => {
        const r = n.getBoundingClientRect();
        const p = s ? ['Left', 'Right', 'Top', 'Bottom'].map(l => parseFloat(s['padding' + l]) || 0) : [0, 0, 0, 0];
        return {x: r.left + scrollX + p[0], y: r.top + scrollY + p[2], w: r.width - p[0] - p[1], h: r.height - p[2] - p[3]};
    };
    const enLinea = n => getComputedStyle(n).display.startsWith('inline') && n.tagName !== 'IMG';
    const estilo = s => ({negrita: +s.fontWeight >= 600, cursiva: s.fontStyle === 'italic',
        subrayado: s.textDecorationLine.includes('underline'), puntos: parseFloat(s.fontSize) * .75,
        color: color(s.color) || '000000', fuente: s.fontFamily.split(',')[0].replace(/["']/g, '')});
    const tramos = (nodo, base, lista) => {
        for (const h of nodo.childNodes) {
            if (h.nodeType === 3) {
                let t = h.textContent;
                if (!base.whiteSpace.startsWith('pre')) t = t.replace(/\s+/g, ' ');
                if (base.textTransform === 'uppercase') t = t.toUpperCase();
                if (t) {
                    const e = estilo(getComputedStyle(nodo));
                    e.subrayado = e.subrayado || base.textDecorationLine.includes('underline');
                    lista.push({t, ...e});
                }
            } else if (h.nodeType === 1 && h.tagName === 'BR') lista.push({t: '\n', ...estilo(base)});
            else if (h.nodeType === 1 && enLinea(h) && !h.hidden) tramos(h, base, lista);
        }
        return lista;
    };
    const cajas = [], textos = [], imagenes = [];
    for (const n of document.body.querySelectorAll('*')) {
        if (n.closest('script, style, [hidden]')) continue;
        const s = getComputedStyle(n);
        if (s.display === 'none' || s.visibility === 'hidden') continue;
        const r = rect(n);
        if (r.w <= 0 || r.h <= 0) continue;
        if (n.tagName === 'IMG') {
            try {
                await n.decode();
                const escala = 3, lienzo = document.createElement('canvas');
                lienzo.width = Math.ceil(r.w * escala); lienzo.height = Math.ceil(r.h * escala);
                const dibujo = lienzo.getContext('2d');
                dibujo.imageSmoothingEnabled = s.imageRendering !== 'pixelated';
                let w = lienzo.width, h = lienzo.height;
                if (s.objectFit === 'contain' && n.naturalWidth) {
                    const k = Math.min(w / n.naturalWidth, h / n.naturalHeight);
                    w = n.naturalWidth * k; h = n.naturalHeight * k;
                }
                dibujo.drawImage(n, 0, 0, w, h);
                imagenes.push({x: r.x, y: r.y, w: w / escala, h: h / escala, datos: lienzo.toDataURL('image/png')});
            } catch (error) { /* imagen rota o de otro origen: se omite */ }
            continue;
        }
        const bordes = ['Top', 'Right', 'Bottom', 'Left'].map(l =>
            s['border' + l + 'Style'] !== 'none' && parseFloat(s['border' + l + 'Width']) > 0 ? color(s['border' + l + 'Color']) : null);
        const fondo = n === document.body ? null : color(s.backgroundColor);
        if (fondo || bordes.some(Boolean)) cajas.push({...r, bordes, fondo});
        if (enLinea(n)) continue;
        const lista = tramos(n, s, []);
        if (!lista.some(x => x.t.trim())) continue;
        lista[0].t = lista[0].t.replace(/^\s+/, '');
        lista[lista.length - 1].t = lista[lista.length - 1].t.replace(/\s+$/, '');
        const alineacion = {right: 'right', end: 'right', center: 'center', justify: 'justify'}[s.textAlign] || 'left';
        textos.push({...rect(n, s), tramos: lista.filter(x => x.t), alineacion});
    }
    return {cajas, textos, imagenes};
}"""


def _leer(html, ancho):
    def leer(pagina):
        pagina.set_viewport_size({'width': max(int(ancho), 100), 'height': 900})
        pagina.emulate_media(media='print')
        pagina.set_content(html, wait_until='load')
        pagina.add_style_tag(content='body { margin: 0 }')
        return pagina.evaluate(_LEER)

    return navegador.ejecutar(leer, pestana='exportar')


# ── Rejilla ─────────────────────────────────────────────────────────────

def _cortes(valores, tolerancia):
    cortes = [0.0]
    for v in sorted(valores):
        if v - cortes[-1] > tolerancia:
            cortes.append(v)
    return cortes


def _indice(cortes, v):
    return min(range(len(cortes)), key=lambda i: abs(cortes[i] - v))


def rejilla(piezas, ancho, maximo_columnas=None):
    """(anchos de columna, altos de fila, estilos por celda, contenidos) a partir de las posiciones en px."""
    todas = piezas['cajas'] + piezas['textos'] + piezas['imagenes']
    if not todas:
        raise ErrorDocumento('El reporte no tiene contenido que exportar.')
    tolerancia = 3.0
    while True:
        xs = _cortes([v for p in todas for v in (p['x'], p['x'] + p['w'])] + [ancho], tolerancia)
        if not maximo_columnas or len(xs) - 1 <= maximo_columnas:
            break
        tolerancia += 1
    ys = _cortes([v for p in todas for v in (p['y'], p['y'] + p['h'])], 3.0)
    if len(ys) < 2:
        ys.append(ys[0] + 15)

    def rango(p):
        c0, c1 = _indice(xs, p['x']), _indice(xs, p['x'] + p['w'])
        f0, f1 = _indice(ys, p['y']), _indice(ys, p['y'] + p['h'])
        c0, f0 = min(c0, len(xs) - 2), min(f0, len(ys) - 2)
        return f0, max(f1, f0 + 1), c0, max(c1, c0 + 1)

    estilos = {}

    def celda(f, c):
        return estilos.setdefault((f, c), {'fondo': None, 'arriba': None, 'derecha': None, 'abajo': None, 'izquierda': None})

    for caja in piezas['cajas']:
        f0, f1, c0, c1 = rango(caja)
        arriba, derecha, abajo, izquierda = caja['bordes']
        if caja['h'] <= 2.5:  # una línea horizontal
            arriba, abajo, izquierda, derecha = arriba or abajo or caja['fondo'], None, None, None
        elif caja['w'] <= 2.5:
            izquierda, derecha, arriba, abajo = izquierda or derecha or caja['fondo'], None, None, None
        for f in range(f0, f1):
            for c in range(c0, c1):
                if caja['fondo'] and caja['h'] > 2.5 and caja['w'] > 2.5:
                    celda(f, c)['fondo'] = caja['fondo']
        for lado, color, celdas in (
                ('arriba', arriba, [(f0, c) for c in range(c0, c1)]),
                ('abajo', abajo, [(f1 - 1, c) for c in range(c0, c1)]),
                ('izquierda', izquierda, [(f, c0) for f in range(f0, f1)]),
                ('derecha', derecha, [(f, c1 - 1) for f in range(f0, f1)])):
            if color:
                for f, c in celdas:
                    celda(f, c)[lado] = color

    contenidos, ocupadas = [], {}
    for pieza in sorted(piezas['textos'] + piezas['imagenes'], key=lambda p: (p['y'], p['x'])):
        f0, f1, c0, c1 = rango(pieza)

        def choques():
            return [ocupadas[f, c] for f in range(f0, f1) for c in range(c0, c1) if (f, c) in ocupadas]

        if choques():
            f1, c1 = f0 + 1, c0 + 1
        if choques():
            choques()[0]['piezas'].append(pieza)
            continue
        contenido = {'f0': f0, 'f1': f1, 'c0': c0, 'c1': c1, 'piezas': [pieza]}
        contenidos.append(contenido)
        for f in range(f0, f1):
            for c in range(c0, c1):
                ocupadas[f, c] = contenido
    anchos = [b - a for a, b in zip(xs, xs[1:])]
    altos = [b - a for a, b in zip(ys, ys[1:])]
    return anchos, altos, estilos, contenidos


def _bytes_de(imagen):
    return base64.b64decode(imagen['datos'].split(',', 1)[1])


# ── Excel ───────────────────────────────────────────────────────────────

def _excel(piezas, ancho, hoja_px):
    anchos, altos, estilos, contenidos = rejilla(piezas, ancho)
    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Reporte'
    hoja.sheet_view.showGridLines = False
    for i, w in enumerate(anchos, 1):
        hoja.column_dimensions[get_column_letter(i)].width = round(w / 7, 2)
    for i, h in enumerate(altos, 1):
        hoja.row_dimensions[i].height = min(round(h * 0.75, 2), 409)
    necesarios = []  # (última fila, filas, puntos que pide el texto en Excel)

    for item in contenidos:
        f, c = item['f0'] + 1, item['c0'] + 1
        textos = [p for p in item['piezas'] if 'tramos' in p]
        if item['f1'] - item['f0'] > 1 or item['c1'] - item['c0'] > 1:
            hoja.merge_cells(start_row=f, start_column=c, end_row=item['f1'], end_column=item['c1'])
        for pieza in item['piezas']:
            if 'datos' in pieza:
                imagen = Image(BytesIO(_bytes_de(pieza)))
                imagen.width, imagen.height = round(pieza['w']), round(pieza['h'])
                hoja.add_image(imagen, f'{get_column_letter(c)}{f}')
        if not textos:
            continue
        tramos = []
        for i, texto in enumerate(textos):
            if i:
                tramos.append({**texto['tramos'][0], 't': '\n'})
            tramos.extend(texto['tramos'])
        destino = hoja.cell(f, c)
        base = tramos[0]
        fuente = Font(name=base['fuente'], size=round(base['puntos'], 1), bold=base['negrita'], italic=base['cursiva'],
                      underline='single' if base['subrayado'] else None, color=base['color'])
        plano = ''.join(t['t'] for t in tramos)
        # Excel dibuja las líneas más altas que el navegador y parte los textos algo antes: sin
        # este margen recorta la última línea.
        puntos = max(t['puntos'] for t in tramos)
        explicitas = plano.count('\n') + 1
        visibles = max(explicitas, round(sum(p['h'] for p in textos) / (puntos / 0.75 * 1.15)))
        lineas = visibles + (1 if visibles > explicitas else 0)
        necesarios.append((item['f1'], range(f, item['f1'] + 1), lineas * puntos * 1.35))
        numero = _NUMERO.match(plano.strip())
        if numero:
            destino.value = float(plano.replace(',', '')) if numero.group(1) else int(plano.replace(',', ''))
            decimales = len(numero.group(1) or '.') - 1
            destino.number_format = ('#,##0' if ',' in plano else '0') + ('.' + '0' * decimales if decimales else '')
        elif len({(t['negrita'], t['cursiva'], t['puntos'], t['color']) for t in tramos}) > 1:
            destino.value = CellRichText(*[TextBlock(InlineFont(
                rFont=t['fuente'], sz=round(t['puntos'], 1), b=t['negrita'], i=t['cursiva'], color=t['color']), t['t'])
                for t in tramos])
        else:
            destino.value = plano
            if plano.startswith('='):  # un dato nunca se ejecuta como fórmula
                destino.data_type = 's'
        destino.font = fuente
        destino.alignment = Alignment(horizontal=textos[0]['alineacion'], vertical='top', wrap_text=not numero)

    for ultima, filas, puntos in sorted(necesarios, key=lambda n: n[0]):
        falta = puntos - sum(hoja.row_dimensions[i].height for i in filas)
        if falta > 0:
            hoja.row_dimensions[ultima].height = min(round(hoja.row_dimensions[ultima].height + falta, 2), 409)

    for (f, c), e in estilos.items():
        destino = hoja.cell(f + 1, c + 1)
        if e['fondo']:
            destino.fill = PatternFill('solid', fgColor=e['fondo'])
        lados = {ingles: Side(style='thin', color=e[lado]) for ingles, lado in
                 (('top', 'arriba'), ('right', 'derecha'), ('bottom', 'abajo'), ('left', 'izquierda')) if e[lado]}
        if lados:
            destino.border = Border(**lados)

    ancho_hoja, alto_hoja, margenes = hoja_px
    hoja.page_setup.paperSize = hoja.PAPERSIZE_A4
    hoja.page_setup.orientation = 'landscape' if ancho_hoja > alto_hoja else 'portrait'
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    hoja.page_setup.fitToHeight = 0
    hoja.page_margins.left, hoja.page_margins.right = margenes['izquierda'] / 96, margenes['derecha'] / 96
    hoja.page_margins.top, hoja.page_margins.bottom = margenes['arriba'] / 96, margenes['abajo'] / 96
    salida = BytesIO()
    libro.save(salida)
    return _conservar_espacios(salida.getvalue())


def _conservar_espacios(xlsx):
    """openpyxl no marca `xml:space` en el texto con formato mixto y Excel rechaza el archivo."""
    salida = BytesIO()
    with zipfile.ZipFile(BytesIO(xlsx)) as origen, zipfile.ZipFile(salida, 'w', zipfile.ZIP_DEFLATED) as destino:
        for parte in origen.infolist():
            datos = origen.read(parte)
            if parte.filename.startswith('xl/worksheets/sheet'):
                datos = datos.replace(b'<t>', b'<t xml:space="preserve">')
            destino.writestr(parte.filename, datos)
    return salida.getvalue()


# ── Word ────────────────────────────────────────────────────────────────

_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_SIN_ESPACIO = '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>'
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


def _twips(px):
    return max(int(round(px * 15)), 1)


def _run(tramo, texto):
    fuente = escape(tramo['fuente'], {'"': '&quot;'})
    tamano = max(int(round(tramo['puntos'] * 2)), 2)
    propiedades = (f'<w:rFonts w:ascii="{fuente}" w:hAnsi="{fuente}" w:cs="{fuente}"/>'
                   + ('<w:b/>' if tramo['negrita'] else '') + ('<w:i/>' if tramo['cursiva'] else '')
                   + f'<w:color w:val="{tramo["color"]}"/><w:sz w:val="{tamano}"/><w:szCs w:val="{tamano}"/>'
                   + ('<w:u w:val="single"/>' if tramo['subrayado'] else ''))
    return f'<w:r><w:rPr>{propiedades}</w:rPr><w:t xml:space="preserve">{escape(_CONTROL.sub("", texto))}</w:t></w:r>'


def _parrafos(piezas, imagenes):
    xml = []
    for pieza in piezas:
        if 'datos' in pieza:
            imagenes.append(_bytes_de(pieza))
            n = len(imagenes)
            cx, cy = int(pieza['w'] * 9525), int(pieza['h'] * 9525)
            xml.append(
                f'<w:p><w:pPr>{_SIN_ESPACIO}</w:pPr><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
                f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="Imagen {n}"/>'
                '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
                f'<pic:nvPicPr><pic:cNvPr id="{n}" name="imagen{n}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
                f'<pic:blipFill><a:blip r:embed="img{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
                '</wp:inline></w:drawing></w:r></w:p>')
            continue
        alineacion = {'justify': 'both'}.get(pieza['alineacion'], pieza['alineacion'])
        lineas = [[]]
        for tramo in pieza['tramos']:
            for i, parte in enumerate(tramo['t'].split('\n')):
                if i:
                    lineas.append([])
                if parte:
                    lineas[-1].append(_run(tramo, parte))
        xml.extend(f'<w:p><w:pPr>{_SIN_ESPACIO}<w:jc w:val="{alineacion}"/></w:pPr>{"".join(r)}</w:p>' for r in lineas)
    return ''.join(xml)


_VACIO = f'<w:p><w:pPr>{_SIN_ESPACIO}<w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>'


def _word(piezas, ancho, hoja_px):
    anchos, altos, estilos, contenidos = rejilla(piezas, ancho, _MAXIMO_COLUMNAS_WORD)
    origen = {(f, item['c0']): item for item in contenidos for f in range(item['f0'], item['f1'])}
    imagenes, filas = [], []
    for f, alto in enumerate(altos):
        celdas, c, con_contenido = [], 0, False
        while c < len(anchos):
            item = origen.get((f, c))
            c1 = item['c1'] if item else c + 1
            primera = estilos.get((f, c), {})
            ultima = estilos.get((f, c1 - 1), {})
            bordes = ''.join(
                f'<w:{nombre} w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
                for nombre, color in (('top', primera.get('arriba')), ('left', primera.get('izquierda')),
                                      ('bottom', primera.get('abajo')), ('right', ultima.get('derecha')))
                if color)
            propiedades = f'<w:tcW w:w="{sum(_twips(w) for w in anchos[c:c1])}" w:type="dxa"/>'
            if c1 - c > 1:
                propiedades += f'<w:gridSpan w:val="{c1 - c}"/>'
            if item and item['f1'] - item['f0'] > 1:
                propiedades += '<w:vMerge w:val="restart"/>' if f == item['f0'] else '<w:vMerge/>'
            if bordes:
                propiedades += f'<w:tcBorders>{bordes}</w:tcBorders>'
            if primera.get('fondo'):
                propiedades += f'<w:shd w:val="clear" w:color="auto" w:fill="{primera["fondo"]}"/>'
            cuerpo = _parrafos(item['piezas'], imagenes) if item and f == item['f0'] else ''
            con_contenido = con_contenido or bool(item)
            celdas.append(f'<w:tc><w:tcPr>{propiedades}</w:tcPr>{cuerpo or _VACIO}</w:tc>')
            c = c1
        regla = 'atLeast' if con_contenido else 'exact'
        filas.append(f'<w:tr><w:trPr><w:trHeight w:val="{_twips(alto)}" w:hRule="{regla}"/></w:trPr>{"".join(celdas)}</w:tr>')

    ancho_hoja, alto_hoja, margenes = hoja_px
    orientacion = ' w:orient="landscape"' if ancho_hoja > alto_hoja else ''
    rejilla_xml = ''.join(f'<w:gridCol w:w="{_twips(w)}"/>' for w in anchos)
    documento = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{_W}" xmlns:r="{_R}" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>'
        f'<w:tbl><w:tblPr><w:tblW w:w="{sum(_twips(w) for w in anchos)}" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
        '<w:tblCellMar><w:left w:w="0" w:type="dxa"/><w:right w:w="0" w:type="dxa"/></w:tblCellMar></w:tblPr>'
        f'<w:tblGrid>{rejilla_xml}</w:tblGrid>{"".join(filas)}</w:tbl>{_VACIO}'
        f'<w:sectPr><w:pgSz w:w="{_twips(ancho_hoja)}" w:h="{_twips(alto_hoja)}"{orientacion}/>'
        f'<w:pgMar w:top="{_twips(margenes["arriba"])}" w:right="{_twips(margenes["derecha"])}" '
        f'w:bottom="{_twips(margenes["abajo"])}" w:left="{_twips(margenes["izquierda"])}" '
        'w:header="0" w:footer="0" w:gutter="0"/></w:sectPr></w:body></w:document>')

    paquete = 'http://schemas.openxmlformats.org/package/2006'
    relaciones = ''.join(
        f'<Relationship Id="img{n}" Type="{_R}/image" Target="media/imagen{n}.png"/>' for n in range(1, len(imagenes) + 1))
    salida = BytesIO()
    with zipfile.ZipFile(salida, 'w', zipfile.ZIP_DEFLATED) as docx:
        docx.writestr('[Content_Types].xml', (
            f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{paquete}/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/></Types>'))
        docx.writestr('_rels/.rels', (
            f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{paquete}/relationships">'
            f'<Relationship Id="rId1" Type="{_R}/officeDocument" Target="word/document.xml"/></Relationships>'))
        docx.writestr('word/document.xml', documento)
        docx.writestr('word/_rels/document.xml.rels', (
            f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{paquete}/relationships">{relaciones}</Relationships>'))
        for n, datos in enumerate(imagenes, 1):
            docx.writestr(f'word/media/imagen{n}.png', datos)
    return salida.getvalue()


def exportar(html, formato, opciones_pdf=None):
    """Bytes de un .docx o .xlsx a partir del HTML ya renderizado de un reporte."""
    if formato not in FORMATOS:
        raise ErrorDocumento(f'Formato de exportación desconocido: {formato} (usa pdf, docx o xlsx).')
    hoja_px = diseno.tamano_pagina(opciones_pdf)
    ancho = hoja_px[0] - hoja_px[2]['izquierda'] - hoja_px[2]['derecha']
    armar = _word if formato == 'docx' else _excel
    return armar(_leer(html, ancho), ancho, hoja_px)
