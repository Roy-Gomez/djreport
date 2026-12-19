"""HTML → párrafos de Word (`{{docxHtml …}}`): el cuerpo de un documento redactado en un editor de texto enriquecido.

Cubre lo que ese editor produce: párrafos y `div` con alineación y sangría, títulos `h1`–`h6`, listas con y sin
viñetas (anidadas), citas, tablas, saltos de línea y, en el texto, negrita, cursiva, subrayado, tachado, color y tamaño.
Lo desconocido se trata como texto en un párrafo: nunca se pierde contenido.
"""

import re
from xml.sax.saxutils import escape

from lxml import etree, html

_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_W = '{' + _NS + '}'
_XML_SPACE = '{http://www.w3.org/XML/1998/namespace}space'

# Ancho útil de una hoja A4 con márgenes de 2.5 cm (en veinteavos de punto): lo que se reparte entre las columnas.
ANCHO_UTIL = 9072
_BLOQUES = {'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'ul', 'ol', 'table', 'pre'}
_UNIDADES = {'pt': 20, 'px': 15, 'cm': 567, 'mm': 56.7, 'in': 1440, 'pc': 240}
_COLORES = {
    'black': '000000', 'white': 'FFFFFF', 'red': 'FF0000', 'green': '008000', 'blue': '0000FF', 'yellow': 'FFFF00',
    'gray': '808080', 'grey': '808080', 'orange': 'FFA500', 'purple': '800080',
}


def _el(nombre, **atributos):
    return etree.Element(_W + nombre, {_W + k: str(v) for k, v in atributos.items()})


def _sub(padre, nombre, **atributos):
    return etree.SubElement(padre, _W + nombre, {_W + k: str(v) for k, v in atributos.items()})


def _estilo(nodo):
    """Las declaraciones del atributo `style` como diccionario."""
    pares = (parte.split(':', 1) for parte in (nodo.get('style') or '').split(';') if ':' in parte)
    return {clave.strip().lower(): valor.strip().lower() for clave, valor in pares}


def _twips(valor):
    """«212.4pt» / «30px» / «1cm» → veinteavos de punto; `None` si no es una medida."""
    coincidencia = re.fullmatch(r'(-?\d+(?:\.\d+)?)\s*(pt|px|cm|mm|in|pc)', (valor or '').strip())
    return round(float(coincidencia[1]) * _UNIDADES[coincidencia[2]]) if coincidencia else None


def _color(valor):
    valor = (valor or '').strip().lower()
    if coincidencia := re.fullmatch(r'#([0-9a-f]{6})', valor):
        return coincidencia[1].upper()
    if coincidencia := re.fullmatch(r'#([0-9a-f])([0-9a-f])([0-9a-f])', valor):
        return ''.join(c * 2 for c in coincidencia.groups()).upper()
    if coincidencia := re.fullmatch(r'rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)[^)]*\)', valor):
        return ''.join(f'{min(int(c), 255):02X}' for c in coincidencia.groups())
    return _COLORES.get(valor)


def _medio_punto(valor):
    """Tamaño de letra en medios puntos (lo que usa `w:sz`)."""
    veinteavos = _twips(valor)
    return round(veinteavos / 10) if veinteavos else None


class Numeracion:
    """Las listas de un documento: cada `ul`/`ol` es una numeración propia (las numeradas reinician en 1).

    Agrega a `word/numbering.xml` dos definiciones de nueve niveles (viñetas y números) y una numeración por lista.
    """

    _ID_VIÑETAS = 9001
    _ID_NUMEROS = 9002
    _PRIMERA = 9100

    def __init__(self):
        self.listas = []  # (id de numeración, tipo)

    def nueva(self, tipo):
        identificador = self._PRIMERA + len(self.listas)
        self.listas.append((identificador, tipo))
        return identificador

    @staticmethod
    def _definicion(identificador, formato, textos):
        niveles = ''.join(
            f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{formato(n)}"/>'
            f'<w:lvlText w:val="{escape(textos(n))}"/><w:lvlJc w:val="left"/>'
            f'<w:pPr><w:ind w:left="{720 * (n + 1)}" w:hanging="360"/></w:pPr></w:lvl>'
            for n in range(9)
        )
        return f'<w:abstractNum xmlns:w="{_NS}" w:abstractNumId="{identificador}"><w:multiLevelType w:val="multilevel"/>{niveles}</w:abstractNum>'

    def aplicar(self, partes):
        """Escribe las definiciones y las numeraciones usadas en `word/numbering.xml` (lo crea si el original no lo tiene)."""
        if not self.listas:
            return
        _asegurar_numeracion(partes)
        raiz = etree.fromstring(partes['word/numbering.xml'])
        formatos = ['decimal', 'lowerLetter', 'lowerRoman']
        definiciones = [
            self._definicion(self._ID_VIÑETAS, lambda n: 'bullet', lambda n: ['•', '–', '▪'][n % 3]),
            self._definicion(
                self._ID_NUMEROS, lambda n: formatos[n % 3], lambda n: f'%{n + 1}.' if n % 3 == 0 else f'%{n + 1})'
            ),
        ]
        # Word exige el orden: definiciones, numeraciones y, al final, `numIdMacAtCleanup`.
        cierre = raiz.find(_W + 'numIdMacAtCleanup')
        primera_numeracion = raiz.find(_W + 'num')
        for definicion in definiciones:
            elemento = etree.fromstring(definicion)
            if primera_numeracion is not None:
                primera_numeracion.addprevious(elemento)
            elif cierre is not None:
                cierre.addprevious(elemento)
            else:
                raiz.append(elemento)
        for identificador, tipo in self.listas:
            numeracion = _el('num', numId=identificador)
            if cierre is not None:
                cierre.addprevious(numeracion)
            else:
                raiz.append(numeracion)
            _sub(numeracion, 'abstractNumId', val=self._ID_VIÑETAS if tipo == 'ul' else self._ID_NUMEROS)
            if tipo == 'ol':
                for nivel in range(9):
                    anulacion = _sub(numeracion, 'lvlOverride', ilvl=nivel)
                    _sub(anulacion, 'startOverride', val=1)
        partes['word/numbering.xml'] = etree.tostring(raiz, encoding='UTF-8', xml_declaration=True, standalone=True)


def _asegurar_numeracion(partes):
    """Si el Word de origen no trae `word/numbering.xml`, lo crea y lo registra (tipo de contenido y relación)."""
    if 'word/numbering.xml' in partes:
        return
    partes['word/numbering.xml'] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering xmlns:w="{_NS}"/>'.encode()
    )
    tipos = partes['[Content_Types].xml'].decode('utf-8')
    if '/word/numbering.xml' not in tipos:
        tipos = tipos.replace(
            '</Types>',
            '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument'
            '.wordprocessingml.numbering+xml"/></Types>',
        )
        partes['[Content_Types].xml'] = tipos.encode('utf-8')
    relaciones = partes['word/_rels/document.xml.rels'].decode('utf-8')
    if 'relationships/numbering' not in relaciones:
        relaciones = relaciones.replace(
            '</Relationships>',
            '<Relationship Id="rIdMotorNumeracion" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/numbering" Target="numbering.xml"/></Relationships>',
        )
        partes['word/_rels/document.xml.rels'] = relaciones.encode('utf-8')


# ── texto en línea ──────────────────────────────────────────────────────────────

def _formato(nodo, base):
    """El formato de las letras dentro de `nodo`, sumado al de afuera."""
    formato = dict(base)
    etiqueta = nodo.tag
    if etiqueta in ('strong', 'b'):
        formato['b'] = True
    if etiqueta in ('em', 'i'):
        formato['i'] = True
    if etiqueta == 'u':
        formato['u'] = True
    if etiqueta in ('s', 'strike', 'del'):
        formato['s'] = True
    if etiqueta in ('sup', 'sub'):
        formato['va'] = 'superscript' if etiqueta == 'sup' else 'subscript'
    estilo = _estilo(nodo)
    if 'font-weight' in estilo and (estilo['font-weight'] in ('bold', 'bolder') or estilo['font-weight'].isdigit() and int(estilo['font-weight']) >= 600):
        formato['b'] = True
    if estilo.get('font-style') == 'italic':
        formato['i'] = True
    decoracion = estilo.get('text-decoration', '')
    if 'underline' in decoracion:
        formato['u'] = True
    if 'line-through' in decoracion:
        formato['s'] = True
    if color := _color(estilo.get('color')):
        formato['color'] = color
    if tamano := _medio_punto(estilo.get('font-size')):
        formato['sz'] = tamano
    return formato


def _tramo(texto, formato):
    tramo = _el('r')
    propiedades = _sub(tramo, 'rPr')
    if formato.get('b'):
        _sub(propiedades, 'b')
    if formato.get('i'):
        _sub(propiedades, 'i')
    if formato.get('s'):
        _sub(propiedades, 'strike')
    if formato.get('color'):
        _sub(propiedades, 'color', val=formato['color'])
    if formato.get('sz'):
        _sub(propiedades, 'sz', val=formato['sz'])
        _sub(propiedades, 'szCs', val=formato['sz'])
    if formato.get('u'):
        _sub(propiedades, 'u', val='single')
    if formato.get('va'):
        _sub(propiedades, 'vertAlign', val=formato['va'])
    if texto is None:
        _sub(tramo, 'br')
    else:
        elemento = _sub(tramo, 't')
        elemento.set(_XML_SPACE, 'preserve')
        elemento.text = texto
    return tramo


def _texto(valor):
    """El espacio en blanco del HTML se junta en uno solo, como lo muestra un navegador."""
    return re.sub(r'\s+', ' ', valor)


def _en_linea(nodo, formato, salida):
    if nodo.tag == 'br':
        salida.append(_tramo(None, formato))
        return
    formato = _formato(nodo, formato)
    if nodo.text and (texto := _texto(nodo.text)):
        salida.append(_tramo(texto, formato))
    for hijo in nodo:
        if isinstance(hijo.tag, str):
            _en_linea(hijo, formato, salida)
        if hijo.tail and (texto := _texto(hijo.tail)):
            salida.append(_tramo(texto, formato))


def _tramos(elementos, formato):
    salida = []
    for elemento in elementos:
        if isinstance(elemento, str):
            if texto := _texto(elemento):
                salida.append(_tramo(texto, formato))
        else:
            _en_linea(elemento, formato, salida)
    return salida


def _vacio(tramos):
    """¿El párrafo solo tiene espacios? (el espacio entre dos bloques no debe crear párrafos en blanco)."""
    return not any(
        (t.text or '').strip() or etree.QName(t).localname == 'br' for tramo in tramos for t in tramo.iter(_W + 't', _W + 'br')
    )


# ── bloques ────────────────────────────────────────────────────────────────────

def _parrafo(tramos, nodo=None, *, estilo=None, lista=None, sangria=0):
    """Un `w:p` con las propiedades del bloque HTML `nodo` (alineación y sangría) y, si lo hay, estilo o lista."""
    parrafo = _el('p')
    propiedades = _sub(parrafo, 'pPr')
    if estilo:
        _sub(propiedades, 'pStyle', val=estilo)
    if lista:
        numeracion = _sub(propiedades, 'numPr')
        _sub(numeracion, 'ilvl', val=lista[1])
        _sub(numeracion, 'numId', val=lista[0])
    declaraciones = _estilo(nodo) if nodo is not None else {}
    izquierda = sum(filter(None, (_twips(declaraciones.get('padding-left')), _twips(declaraciones.get('margin-left')), sangria)))
    primera = _twips(declaraciones.get('text-indent'))
    if (izquierda and not lista) or primera:
        sangria_xml = _sub(propiedades, 'ind')
        if izquierda and not lista:
            sangria_xml.set(_W + 'left', str(izquierda))
        if primera:
            sangria_xml.set(_W + 'firstLine' if primera > 0 else _W + 'hanging', str(abs(primera)))
    alineacion = declaraciones.get('text-align')
    if alineacion in ('left', 'right', 'center', 'justify'):
        _sub(propiedades, 'jc', val={'justify': 'both'}.get(alineacion, alineacion))
    if len(propiedades) == 0:
        parrafo.remove(propiedades)
    for tramo in tramos:
        parrafo.append(tramo)
    return parrafo


def _bloques(nodo, numeracion, *, formato=None, nivel=0, sangria=0, lista=None):
    """Convierte el contenido de `nodo` en elementos de Word (`w:p` y `w:tbl`), en orden."""
    formato = formato or {}
    salida, suelto = [], []

    def vaciar(origen=None):
        if suelto:
            tramos = _tramos(suelto, formato)
            if not _vacio(tramos):
                salida.append(_parrafo(tramos, origen, sangria=sangria))
            suelto.clear()

    if nodo.text:
        suelto.append(nodo.text)
    for hijo in nodo:
        if not isinstance(hijo.tag, str):  # comentarios
            if hijo.tail:
                suelto.append(hijo.tail)
            continue
        if hijo.tag in _BLOQUES:
            vaciar()
            salida.extend(_bloque(hijo, numeracion, formato, nivel, sangria))
        else:
            suelto.append(hijo)
        if hijo.tail:
            suelto.append(hijo.tail)
    vaciar()
    return salida


def _bloque(nodo, numeracion, formato, nivel, sangria):
    etiqueta = nodo.tag
    formato = _formato(nodo, formato) if etiqueta not in ('ul', 'ol', 'table') else formato
    if etiqueta in ('ul', 'ol'):
        return _lista(nodo, numeracion, formato, nivel, sangria)
    if etiqueta == 'table':
        return [_tabla(nodo, numeracion, formato)]
    if etiqueta == 'blockquote':
        return _bloques(nodo, numeracion, formato=formato, nivel=nivel, sangria=sangria + 720)
    contenido = [nodo.text or '', *_hijos_en_linea(nodo)] if etiqueta != 'div' or not _tiene_bloques(nodo) else None
    if contenido is None:  # un `div` que contiene otros bloques
        return _bloques(nodo, numeracion, formato=formato, nivel=nivel, sangria=sangria)
    estilo = f'Heading{etiqueta[1]}' if re.fullmatch(r'h[1-6]', etiqueta) else None
    tramos = _tramos(contenido, formato)
    if _vacio(tramos):  # `<p></p>` no deja párrafo en blanco; el salto intencional del editor es `<p><br></p>`
        return []
    return [_parrafo(tramos, nodo, estilo=estilo, sangria=sangria)]


def _tiene_bloques(nodo):
    return any(isinstance(h.tag, str) and h.tag in _BLOQUES for h in nodo)


def _hijos_en_linea(nodo):
    """Los hijos de `nodo` con sus colas, como elementos y textos sueltos, en orden."""
    salida = []
    for hijo in nodo:
        if isinstance(hijo.tag, str):
            salida.append(hijo)
        if hijo.tail:
            salida.append(hijo.tail)
    return salida


def _lista(nodo, numeracion, formato, nivel, sangria):
    identificador = numeracion.nueva(nodo.tag)
    salida = []
    for elemento in nodo:
        if elemento.tag != 'li':
            continue
        formato_li = _formato(elemento, formato)
        suelto, anidadas, primera = [], [], True
        if elemento.text:
            suelto.append(elemento.text)
        for hijo in elemento:
            if isinstance(hijo.tag, str) and hijo.tag in ('ul', 'ol'):
                anidadas.append(hijo)
                if hijo.tail:
                    suelto.append(hijo.tail)
                continue
            if isinstance(hijo.tag, str) and hijo.tag == 'p':  # un `<p>` dentro del `<li>`: su texto es el del ítem
                suelto.extend([hijo.text or '', *_hijos_en_linea(hijo)])
            elif isinstance(hijo.tag, str):
                suelto.append(hijo)
            if hijo.tail:
                suelto.append(hijo.tail)
        tramos = _tramos(suelto, formato_li)
        if not _vacio(tramos) or not anidadas:
            salida.append(_parrafo(tramos, estilo='ListParagraph', lista=(identificador, min(nivel, 8))))
        for anidada in anidadas:
            salida.extend(_lista(anidada, numeracion, formato_li, nivel + 1, sangria))
    return salida


def _tabla(nodo, numeracion, formato):
    filas = [fila for fila in nodo.iter('tr')]
    columnas = max((sum(int(c.get('colspan') or 1) for c in fila if c.tag in ('td', 'th')) for fila in filas), default=1) or 1
    ancho = ANCHO_UTIL // columnas
    tabla = _el('tbl')
    propiedades = _sub(tabla, 'tblPr')
    _sub(propiedades, 'tblW', w=0, type='auto')
    bordes = _sub(propiedades, 'tblBorders')
    for lado in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        _sub(bordes, lado, val='single', sz=4, space=0, color='auto')
    rejilla = _sub(tabla, 'tblGrid')
    for _ in range(columnas):
        _sub(rejilla, 'gridCol', w=ancho)
    for fila in filas:
        elemento_fila = _sub(tabla, 'tr')
        for celda in (c for c in fila if c.tag in ('td', 'th')):
            elemento_celda = _sub(elemento_fila, 'tc')
            cruzadas = int(celda.get('colspan') or 1)
            propiedades_celda = _sub(elemento_celda, 'tcPr')
            _sub(propiedades_celda, 'tcW', w=ancho * cruzadas, type='dxa')
            if cruzadas > 1:
                _sub(propiedades_celda, 'gridSpan', val=cruzadas)
            base = {'b': True} if celda.tag == 'th' else {}
            contenido = _bloques(celda, numeracion, formato={**formato, **base})
            for elemento in contenido or [_parrafo([])]:
                elemento_celda.append(elemento)
    return tabla


def convertir(contenido, numeracion):
    """El HTML de `contenido` como lista de `w:p` / `w:tbl` listos para insertar en el documento."""
    cuerpo = html.fragment_fromstring(contenido or '<p></p>', create_parent=True)
    elementos = _bloques(cuerpo, numeracion)
    return elementos or [_parrafo([])]
