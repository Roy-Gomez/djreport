import io
import unittest
import zipfile
from xml.etree import ElementTree

from openpyxl import load_workbook

from djreport.exportar import exportar

HTML = ('<div style="width:300px;border:1px solid #000"><b>Total:</b> a pagar</div>'
        '<div>1,250.50</div><div>000153</div><div>=1+1</div>')


class TestExportar(unittest.TestCase):
    def test_excel_con_numeros_y_texto_mixto(self):
        datos = exportar(HTML, 'xlsx')
        hoja = load_workbook(io.BytesIO(datos)).active
        celdas = {c.value: c for f in hoja.iter_rows() for c in f if c.value is not None}
        self.assertIn(1250.5, celdas)
        self.assertIn('000153', celdas)  # los ceros a la izquierda se conservan
        self.assertEqual(celdas['=1+1'].data_type, 's')  # un dato nunca es fórmula
        xml = zipfile.ZipFile(io.BytesIO(datos)).read('xl/worksheets/sheet1.xml')
        self.assertNotIn(b'<t>', xml)

    def test_word_es_xml_valido_y_lleva_el_texto(self):
        xml = zipfile.ZipFile(io.BytesIO(exportar(HTML, 'docx'))).read('word/document.xml')
        texto = ''.join(ElementTree.fromstring(xml).itertext())
        self.assertIn('Total:', texto)
        self.assertIn('000153', texto)
