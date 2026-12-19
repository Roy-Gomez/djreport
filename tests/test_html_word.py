"""El HTML de un editor de texto enriquecido pasa a párrafos de Word (`{{docxHtml}}`)."""

import unittest

from lxml import etree

from djreport.recetas import html_word

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def convertir(contenido):
    numeracion = html_word.Numeracion()
    return html_word.convertir(contenido, numeracion), numeracion


def texto(elemento):
    return ''.join(t.text or '' for t in elemento.iter(_W + 't'))


def propiedad(parrafo, ruta, atributo='val'):
    nodo = parrafo.find(_W + 'pPr/' + _W + ruta)
    return None if nodo is None else nodo.get(_W + atributo)


class ParrafosTests(unittest.TestCase):
    def test_alineacion_y_sangria_del_editor(self):
        (parrafo,), _ = convertir('<p style="text-align: justify; padding-left: 212.4pt">Texto</p>')
        self.assertEqual(propiedad(parrafo, 'jc'), 'both')
        self.assertEqual(propiedad(parrafo, 'ind', 'left'), '4248')

    def test_formato_en_linea_con_espacios_entre_etiquetas(self):
        (parrafo,), _ = convertir('<p>A <strong>b</strong> <em>c</em> <u>d</u> <s>e</s></p>')
        self.assertEqual(texto(parrafo), 'A b c d e')
        formatos = {etree.QName(f).localname for f in parrafo.iter(_W + 'rPr') for f in f}
        self.assertEqual(formatos, {'b', 'i', 'u', 'strike'})

    def test_color_y_tamano(self):
        (parrafo,), _ = convertir('<p><span style="color: #ff0000; font-size: 18pt">rojo</span></p>')
        self.assertEqual(parrafo.find('.//' + _W + 'color').get(_W + 'val'), 'FF0000')
        self.assertEqual(parrafo.find('.//' + _W + 'sz').get(_W + 'val'), '36')

    def test_titulos_y_salto_de_linea(self):
        elementos, _ = convertir('<h2>Título</h2><p>Uno<br>dos</p>')
        self.assertEqual(propiedad(elementos[0], 'pStyle'), 'Heading2')
        self.assertIsNotNone(elementos[1].find('.//' + _W + 'br'))

    def test_parrafo_vacio_no_deja_linea_en_blanco_pero_el_salto_del_editor_si(self):
        self.assertEqual(len(convertir('<p></p><p>Fin</p>')[0]), 1)
        self.assertEqual(len(convertir('<p><br></p><p>Fin</p>')[0]), 2)

    def test_contenido_vacio_deja_un_parrafo(self):
        elementos, _ = convertir('')
        self.assertEqual([e.tag for e in elementos], [_W + 'p'])

    def test_texto_sin_etiqueta_no_se_pierde(self):
        elementos, _ = convertir('Solo texto <b>y negrita</b>')
        self.assertEqual(texto(elementos[0]), 'Solo texto y negrita')


class ListasTests(unittest.TestCase):
    def test_cada_item_es_un_parrafo_de_lista_con_su_nivel(self):
        elementos, numeracion = convertir('<ul><li>Uno<ul><li>Anidado</li></ul></li></ul><ol><li>Dos</li></ol>')
        self.assertEqual([texto(e) for e in elementos], ['Uno', 'Anidado', 'Dos'])
        niveles = [e.find('.//' + _W + 'ilvl').get(_W + 'val') for e in elementos]
        self.assertEqual(niveles, ['0', '1', '0'])
        self.assertEqual([tipo for _, tipo in numeracion.listas], ['ul', 'ul', 'ol'])

    def test_cada_lista_numerada_reinicia_en_uno(self):
        _, numeracion = convertir('<ol><li>a</li></ol><p>x</p><ol><li>b</li></ol>')
        partes = {
            'word/numbering.xml': f'<w:numbering xmlns:w="{_W[1:-1]}"><w:num w:numId="1"/></w:numbering>'.encode(),
        }
        numeracion.aplicar(partes)
        raiz = etree.fromstring(partes['word/numbering.xml'])
        numeraciones = raiz.findall(_W + 'num')
        self.assertEqual(len(numeraciones), 3)  # la original y una por lista
        self.assertTrue(all(n.find(_W + 'lvlOverride') is not None for n in numeraciones[1:]))
        # las definiciones abstractas van antes de cualquier numeración
        hijos = [etree.QName(h).localname for h in raiz]
        self.assertLess(max(i for i, h in enumerate(hijos) if h == 'abstractNum'), hijos.index('num'))

    def test_numeracion_se_crea_si_el_word_no_la_tiene(self):
        _, numeracion = convertir('<ul><li>a</li></ul>')
        partes = {
            '[Content_Types].xml': b'<Types xmlns="x"></Types>',
            'word/_rels/document.xml.rels': b'<Relationships xmlns="x"></Relationships>',
        }
        numeracion.aplicar(partes)
        self.assertIn('word/numbering.xml', partes)
        self.assertIn(b'/word/numbering.xml', partes['[Content_Types].xml'])
        self.assertIn(b'relationships/numbering', partes['word/_rels/document.xml.rels'])

    def test_sin_listas_no_toca_el_documento(self):
        _, numeracion = convertir('<p>Hola</p>')
        partes = {}
        numeracion.aplicar(partes)
        self.assertEqual(partes, {})

    def test_numeracion_va_antes_del_cierre_que_exige_word(self):
        _, numeracion = convertir('<ol><li>a</li></ol>')
        partes = {'word/numbering.xml': f'<w:numbering xmlns:w="{_W[1:-1]}"><w:numIdMacAtCleanup w:val="0"/></w:numbering>'.encode()}
        numeracion.aplicar(partes)
        hijos = [etree.QName(h).localname for h in etree.fromstring(partes['word/numbering.xml'])]
        self.assertEqual(hijos[-1], 'numIdMacAtCleanup')


class TablasTests(unittest.TestCase):
    def test_tabla_con_celdas_y_encabezado_en_negrita(self):
        (tabla,), _ = convertir('<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>')
        self.assertEqual(tabla.tag, _W + 'tbl')
        celdas = [texto(c) for c in tabla.iter(_W + 'tc')]
        self.assertEqual(celdas, ['A', 'B', '1', '2'])
        self.assertEqual(len(tabla.findall(_W + 'tblGrid/' + _W + 'gridCol')), 2)
        self.assertIsNotNone(next(tabla.iter(_W + 'tc')).find('.//' + _W + 'b'))


if __name__ == '__main__':
    unittest.main()
