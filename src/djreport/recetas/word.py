"""Rellena las partes OpenXML y conserva el diseño, estilos y relaciones del original."""

import base64
import re
from copy import deepcopy
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree, html
from PIL import Image

from ..errores import ErrorDocumento
from .handlebars import compilar

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
_OBJETO = re.compile(r'MOTOR_OBJETO_(\d+)_FIN')
_BLOQUE = re.compile(r'{{(?:#(?:if|each) [^{}]+|/(?:if|each)|else)}}')


def _xml(datos):
    return etree.fromstring(datos, parser=etree.XMLParser(resolve_entities=False, no_network=True))


def _preparar(contenido):
    raiz = _xml(contenido)
    for parrafo in list(raiz.iter(_W + 'p')):
        textos = list(parrafo.iter(_W + 't'))
        texto = ''.join(t.text or '' for t in textos)
        if '{{' not in texto:
            continue
        # Word puede partir una expresión en varias corridas de texto.
        posiciones = []
        for nodo in textos:
            posiciones.extend((nodo, i) for i in range(len(nodo.text or '')))
        for marca in reversed(list(re.finditer(r'{{[^{}]+}}', texto))):
            inicio, i = posiciones[marca.start()]
            fin, j = posiciones[marca.end()-1]
            if inicio is fin:
                continue
            inicio.text = inicio.text[:i] + marca.group()
            fin.text = fin.text[j+1:]
            for otro in textos[textos.index(inicio)+1:textos.index(fin)]:
                otro.text = ''
        if _BLOQUE.fullmatch(texto.strip()):
            parrafo.getparent().replace(parrafo, etree.Comment(texto.strip()))
    for fila in raiz.iter(_W + 'tr'):
        for nodo in fila.iter(_W + 't'):
            inicio = re.search(r'{{#docxTable ([^}]+)}}', nodo.text or '')
            if inicio:
                nodo.text = nodo.text.replace(inicio.group(), '')
                fila.addprevious(etree.Comment('{{#each ' + inicio[1] + '}}'))
            if '{{/docxTable}}' in (nodo.text or ''):
                nodo.text = nodo.text.replace('{{/docxTable}}', '')
                fila.addnext(etree.Comment('{{/each}}'))
    fuente = etree.tostring(raiz, encoding='unicode')
    fuente = re.sub(r'<!--({{[^{}]+}})-->', r'\1', fuente)
    fuente = re.sub(r'{{docxImage [^}]+}}', lambda m: m[0].replace('&quot;', "'"), fuente)
    return fuente.replace('{{docxPageBreak}}', '</w:t><w:br w:type="page"/><w:t>')


def _tabla(tabla, valores):
    filas = [valores['columns'], *valores['rows']]
    anchos = [round(float(v.removesuffix('px')) * 15) for v in valores['colsWidth']]
    modelo = tabla.find(_W + 'tr')
    celda = modelo.find(_W + 'tc')
    rejilla = tabla.find(_W + 'tblGrid')
    if rejilla is not None:
        rejilla.clear()
        for ancho in anchos:
            etree.SubElement(rejilla, _W + 'gridCol', {_W + 'w': str(ancho)})
    tabla.remove(modelo)
    for datos in filas:
        fila = etree.SubElement(tabla, _W + 'tr')
        for k, valor in enumerate(datos):
            nueva = deepcopy(celda)
            texto = next(nueva.iter(_W + 't'))
            texto.text = str(valor.get('value', '') if isinstance(valor, dict) else valor)
            ancho = nueva.find('.//' + _W + 'tcW')
            if ancho is not None and k < len(anchos):
                ancho.set(_W + 'w', str(anchos[k]))
                ancho.set(_W + 'type', 'dxa')
            fila.append(nueva)


def _parrafos(original, contenido):
    cuerpo = html.fragment_fromstring(contenido or '<p></p>', create_parent=True)
    for bloque in cuerpo:
        parrafo = etree.Element(_W + 'p')
        alineacion = re.search(r'text-align:\s*(\w+)', bloque.get('style', ''))
        if alineacion:
            valor = alineacion[1] if alineacion[1] != 'justify' else 'both'
            etree.SubElement(etree.SubElement(parrafo, _W + 'pPr'), _W + 'jc', {_W+'val': valor})
        for parte in bloque.xpath('.//text() | .//br'):
            tramo = etree.SubElement(parrafo, _W + 'r')
            if isinstance(parte, etree._Element):
                etree.SubElement(tramo, _W + 'br')
                continue
            padre = parte.getparent()
            if parte.is_tail:
                padre = padre.getparent()
            etiquetas = {padre.tag, *(p.tag for p in padre.iterancestors())}
            formato = etree.SubElement(tramo, _W + 'rPr')
            if etiquetas.intersection({'strong', 'b'}):
                etree.SubElement(formato, _W + 'b')
            if etiquetas.intersection({'em', 'i'}):
                etree.SubElement(formato, _W + 'i')
            if 'u' in etiquetas:
                etree.SubElement(formato, _W + 'u', {_W + 'val': 'single'})
            texto = etree.SubElement(tramo, _W + 't')
            texto.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
            texto.text = str(parte)
        original.addprevious(parrafo)
    original.getparent().remove(original)


def _imagen(nodo, objeto, partes, archivo, indice):
    dibujo = next(nodo.iterancestors(_W + 'drawing'), None)
    origen = objeto.get('src') or ''
    if not origen.startswith('data:image/') or ';base64,' not in origen:
        if dibujo is not None:
            dibujo.getparent().remove(dibujo)
        if origen and objeto.get('failurePlaceholderAction') != 'remove':
            raise ErrorDocumento('La imagen Word debe venir como data URI de imagen.')
        return
    salida = BytesIO()
    with Image.open(BytesIO(base64.b64decode(origen.split(',', 1)[1]))) as imagen:
        imagen.save(salida, 'PNG')
        ancho = int(float(objeto.get('width', '10cm').removesuffix('cm')) * 360000)
        alto = round(ancho * imagen.height / imagen.width)
    identificador = f'rIdMotor{indice}'
    ruta = f'media/motor{indice}.png'
    partes['word/' + ruta] = salida.getvalue()
    relaciones = 'word/_rels/' + archivo.split('/')[-1] + '.rels'
    raiz = _xml(partes[relaciones])
    etree.SubElement(raiz, raiz.tag.removesuffix('s'),
                     Id=identificador, Target=ruta, Type=_R[1:-1] + '/image')
    partes[relaciones] = etree.tostring(raiz)
    if dibujo is None:
        dibujo = _xml(b'''<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
          xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
          xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
          xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">
          <wp:inline><wp:extent/><wp:docPr id="999" name="Logo"/><a:graphic>
          <a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
          <pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="Logo"/><pic:cNvPicPr/></pic:nvPicPr>
          <pic:blipFill><a:blip/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
          <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext/></a:xfrm>
          <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>
          </a:graphicData></a:graphic></wp:inline></w:drawing>''')
        nodo.getparent().replace(nodo, dibujo)
    for elemento in dibujo.iter():
        nombre = etree.QName(elemento).localname
        if nombre == 'blip':
            elemento.set(_R + 'embed', identificador)
        if nombre == 'extent' or (nombre == 'ext' and elemento.getparent().tag.endswith('}xfrm')):
            elemento.attrib.update({'cx': str(ancho), 'cy': str(alto)})


def _actualizar_indice(raiz):
    """Rellena el índice del diccionario y deja PAGEREF para la paginación de Word."""
    modelo = raiz.find('.//' + _W + 'sdtContent/' + _W + 'p/' + _W + 'hyperlink')
    if modelo is None or modelo.get(_W + 'anchor') != '_Toc1':
        return
    original = modelo.getparent()
    titulos = [estilo for estilo in raiz.iter(_W + 'pStyle')
               if estilo.get(_W + 'val') in ('Heading1', 'Heading2')]
    anterior = original
    for indice, estilo in enumerate(titulos, 1):
        titulo = estilo.getparent().getparent()
        ancla = f'_Toc{indice}'
        identificador = str(10000 + indice)
        titulo.insert(1, etree.Element(_W + 'bookmarkStart', {
            _W + 'name': ancla, _W + 'id': identificador}))
        etree.SubElement(titulo, _W + 'bookmarkEnd', {_W + 'id': identificador})
        if indice == 1:
            enlace = modelo
            next(original.iter(_W + 'fldChar')).set(_W + 'dirty', 'true')
        else:
            entrada = etree.Element(_W + 'p')
            propiedades = deepcopy(original.find(_W + 'pPr'))
            propiedades.find(_W + 'pStyle').set(_W + 'val', 'TOC' + estilo.get(_W + 'val')[-1])
            entrada.append(propiedades)
            enlace = deepcopy(modelo)
            entrada.append(enlace)
            anterior.addnext(entrada)
            anterior = entrada
        enlace.set(_W + 'anchor', ancla)
        next(enlace.iter(_W + 't')).text = ''.join(t.text or '' for t in titulo.iter(_W + 't'))
        next(enlace.iter(_W + 'instrText')).text = f' PAGEREF {ancla} \\h '


def generar_word(plantilla, datos, cambios):
    with ZipFile(plantilla.carpeta / plantilla.recurso) as archivo:
        partes = {ruta: archivo.read(ruta) for ruta in archivo.namelist()}
    rutas = [r for r, b in partes.items() if r.endswith('.xml') and b'{{' in b]
    fuentes = [_preparar(partes[r]) for r in rutas]
    textos, objetos = compilar(plantilla, fuentes, datos, cambios)
    for ruta, texto in zip(rutas, textos):
        raiz = _xml(texto.encode())
        for nodo in list(raiz.iter()):
            for clave, valor in list(nodo.attrib.items()):
                if marca := _OBJETO.fullmatch(valor):
                    del nodo.attrib[clave]
                    _imagen(nodo, objetos[int(marca[1])], partes, ruta, marca[1])
            if not (marca := _OBJETO.fullmatch(nodo.text or '')):
                continue
            objeto = objetos[int(marca[1])]
            if 'columns' in objeto:
                _tabla(next(nodo.iterancestors(_W + 'tbl')), objeto)
            elif 'content' in objeto:
                _parrafos(next(nodo.iterancestors(_W + 'p')), objeto['content'])
            else:
                nodo.text = ''
                _imagen(nodo, objeto, partes, ruta, marca[1])
        if ruta == 'word/document.xml':
            _actualizar_indice(raiz)
        partes[ruta] = etree.tostring(raiz, encoding='UTF-8', xml_declaration=True, standalone=True)
    salida = BytesIO()
    with ZipFile(salida, 'w', ZIP_DEFLATED) as archivo:
        for ruta, contenido in partes.items():
            archivo.writestr(ruta, contenido)
    return salida.getvalue()
