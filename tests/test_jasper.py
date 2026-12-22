"""Importación de reportes de Jaspersoft Studio (.jrxml) al diseñador."""

import json
import unittest

from djreport import diseno, jasper, renderizar_html
from djreport.errores import ErrorDocumento

from .test_diseno import ConEstudio
from .test_djreport import ConRaizTemporal, crear_plantilla

CLASICO = '''<?xml version="1.0" encoding="UTF-8"?>
<jasperReport name="Guia" pageWidth="595" pageHeight="842" columnWidth="555" leftMargin="20" rightMargin="20" topMargin="20" bottomMargin="20">
  <property name="com.jaspersoft.studio.data.defaultdataadapter" value="BI COMPUSUR"/>
  <parameter name="ID_GUIA" class="java.lang.Integer"><defaultValueExpression><![CDATA[804]]></defaultValueExpression></parameter>
  <parameter name="RESOLUCION" class="java.lang.String"><defaultValueExpression><![CDATA["034-005"]]></defaultValueExpression></parameter>
  <queryString><![CDATA[SELECT g.id, g.cliente, i.descripcion, i.importe FROM guias g JOIN items i ON i.g = g.id WHERE g.id = $P{ID_GUIA}]]></queryString>
  <field name="id" class="java.lang.Integer"/><field name="cliente" class="java.lang.String"/>
  <field name="descripcion" class="java.lang.String"/><field name="importe" class="java.math.BigDecimal"/>
  <group name="guia">
    <groupExpression><![CDATA[$F{id}]]></groupExpression>
    <groupHeader><band height="30">
      <staticText><reportElement x="0" y="0" width="100" height="20"/><text><![CDATA[Cliente:]]></text></staticText>
      <textField><reportElement x="100" y="0" width="200" height="20"/><textElement><font fontName="Arial" size="10" isBold="true"/></textElement>
        <textFieldExpression><![CDATA[$F{cliente} + " (" + ($F{id} == 8 ? "OCHO" : "OTRO") + ")"]]></textFieldExpression></textField>
    </band></groupHeader>
    <groupFooter><band height="20">
      <textField pattern="#,##0.00"><reportElement x="300" y="0" width="100" height="20"/><textElement textAlignment="Right"/>
        <textFieldExpression><![CDATA[$F{importe}]]></textFieldExpression></textField>
    </band></groupFooter>
  </group>
  <title><band height="40">
    <textField><reportElement x="0" y="0" width="300" height="20"/><textFieldExpression><![CDATA["Resolución " + $P{RESOLUCION}]]></textFieldExpression></textField>
    <componentElement><reportElement x="450" y="0" width="60" height="60"/><jr:QRCode xmlns:jr="x"><jr:codeExpression><![CDATA["https://x.pe/" + $F{id}]]></jr:codeExpression></jr:QRCode></componentElement>
  </band></title>
  <detail><band height="14">
    <textField><reportElement x="0" y="0" width="300" height="14"/><textFieldExpression><![CDATA[$F{descripcion}]]></textFieldExpression></textField>
    <subreport><reportElement x="0" y="0" width="1" height="1"/></subreport>
  </band></detail>
  <pageFooter><band height="20">
    <textField><reportElement x="400" y="0" width="150" height="20"/><textFieldExpression><![CDATA["Página " + $V{PAGE_NUMBER} + " de " + $V{PAGE_COUNT}]]></textFieldExpression></textField>
  </band></pageFooter>
  <lastPageFooter><band height="20"/></lastPageFooter>
</jasperReport>
'''

V7 = '''<jasperReport name="Nuevo" pageWidth="595" pageHeight="842" leftMargin="20" rightMargin="20" topMargin="20" bottomMargin="20">
  <query language="sql"><![CDATA[SELECT a, b FROM t]]></query>
  <field name="a" class="java.lang.String"/><field name="b" class="java.lang.Integer"/>
  <title height="30">
    <element kind="staticText" x="0" y="0" width="200" height="20" fontSize="14.0" bold="true"><text><![CDATA[Hola]]></text></element>
  </title>
  <detail><band height="16">
    <element kind="textField" x="0" y="0" width="100" height="16" hTextAlign="Right"><expression><![CDATA[$F{a}]]></expression></element>
    <element kind="textField" x="100" y="0" width="100" height="16" pattern="#,##0.00"><expression><![CDATA[$F{b}]]></expression></element>
  </band></detail>
</jasperReport>
'''


class ExpresionesTests(unittest.TestCase):
    def test_traduccion(self):
        casos = {
            '$F{a} + " x"': 'fila.a ~ " x"',
            '$F{t} == 8 ? "A" : "B"': '("A" if fila.t == 8 else "B")',
            '$F{a}.equals("x") && !($P{p} == null)': '(fila.a == "x") and not (parametros.p == none)',
            '"A" + ($F{x} == 1 ? "u" : "v")': '"A" ~ ("u" if fila.x == 1 else "v")'.replace('("u"', '(("u"').replace('"v")', '"v"))'),
        }
        for java, esperado in casos.items():
            with self.subTest(java=java):
                self.assertEqual(jasper.traducir(java), esperado)
        self.assertEqual(jasper.traducir('$F{a} + " x"'), 'fila.a ~ " x"')
        self.assertEqual(jasper.traducir('$P{ID}', 'f0'), 'parametros.ID')

    def test_lo_que_no_se_entiende_se_rechaza(self):
        for java in ('$F{a}.toString().trim()', 'new java.util.Date()', '$V{total_SUM}', '$F{a} ? '):
            with self.subTest(java=java), self.assertRaises(jasper.ExpresionNoSoportada):
                jasper.traducir(java)


class ImportarTests(ConRaizTemporal):
    def test_reporte_clasico_completo(self):
        r = jasper.importar(CLASICO)
        d = diseno.normalizar(r['diseno'])
        tipos = [b['tipo'] for b in d['bandas']]
        self.assertEqual(tipos, ['titulo', 'grupo_enc', 'detalle', 'grupo_pie', 'pie'])
        self.assertEqual(r['configuracion']['pdf']['ancho'], '8.2639in')
        self.assertEqual(r['fuente']['conexion'], 'BI COMPUSUR')
        self.assertIn('$P{ID_GUIA}', r['fuente']['consultas'][0]['sql'])
        self.assertEqual(r['fuente']['parametros']['ID_GUIA'], {'tipo': 'numero', 'valor': '804', 'declarado': True})
        pie = d['bandas'][-1]['elementos'][0]
        self.assertEqual((pie['tipo'], pie['texto']), ('pagina', 'Página {pagina} de {total}'))
        titulo = d['bandas'][0]['elementos']
        self.assertEqual({e['tipo'] for e in titulo}, {'campo', 'qr'})
        campo = next(e for e in titulo if e['tipo'] == 'campo')
        self.assertEqual(campo['texto'], '"Resolución " ~ parametros.RESOLUCION')
        qr = next(e for e in titulo if e['tipo'] == 'qr')
        self.assertEqual(qr['texto'], '"https://x.pe/" ~ f0.id')
        pie_grupo = d['bandas'][3]['elementos'][0]
        self.assertEqual((pie_grupo['formato'], pie_grupo['alineacion']), ('numero(2)', 'right'))
        avisos = ' '.join(r['advertencias'])
        self.assertIn('subreport', avisos)
        self.assertIn('último pie de página', avisos)

    def test_el_resultado_se_renderiza(self):
        r = jasper.importar(CLASICO)
        crear_plantilla(self.raiz, 'guia', plantilla='<p/>', configuracion={'receta': 'pdf', 'pdf': r['configuracion']['pdf']},
                        extras={'diseno.json': json.dumps(r['diseno'])})
        datos = {'parametros': {'RESOLUCION': '034-005'}, 'filas': [
            {'id': 8, 'cliente': 'ACME', 'descripcion': 'Item A', 'importe': 5},
            {'id': 8, 'cliente': 'ACME', 'descripcion': 'Item B', 'importe': 7},
            {'id': 9, 'cliente': 'ZETA', 'descripcion': 'Item C', 'importe': 1}]}
        html = renderizar_html('guia', datos, self.raiz)
        for texto in ('Resolución 034-005', 'ACME (OCHO)', 'ZETA (OTRO)', 'Item B', 'data:image/svg+xml'):
            self.assertIn(texto, html)
        self.assertEqual(html.count('Cliente:'), 2)

    def test_metodos_de_texto_contador_y_marco_condicionado(self):
        self.assertEqual(jasper.traducir('$V{REPORT_COUNT} % 2 == 0'), 'loop.index % 2 == 0')
        self.assertIn('trim', jasper.traducir('!$F{a}.trim().isEmpty()'))
        jrxml = ('<jasperReport name="r" pageWidth="595" pageHeight="842"><title>'
                 '<band height="30"><printWhenExpression><![CDATA[$F{tipo} == 8]]></printWhenExpression>'
                 '<element kind="frame" x="0" y="0" width="100" height="20">'
                 '<element kind="textField" x="0" y="0" width="100" height="10" textAdjust="StretchHeight">'
                 '<expression><![CDATA[$F{a}]]></expression></element></element></band>'
                 '</title></jasperReport>')
        modelo = jasper.importar(jrxml)['diseno']
        campo = modelo['bandas'][0]['elementos'][0]
        self.assertEqual((campo['mostrar_si'], campo['crece'], campo['colapsa']['alto']), ('(f0.tipo == 8)', True, 40.0))
        self.assertIn('data-colapsa="0,40"', diseno.generar(modelo)['plantilla.html.j2'])

    def test_marcado_escapa_todo_menos_el_formato(self):
        from djreport.filtros import marcado
        self.assertEqual(str(marcado('<b>a</b><br/><script>x</script>')), '<b>a</b><br/>&lt;script&gt;x&lt;/script&gt;')

    def test_sintaxis_de_la_version_7(self):
        r = jasper.importar(V7)
        d = diseno.normalizar(r['diseno'])
        self.assertEqual([b['tipo'] for b in d['bandas']], ['titulo', 'detalle'])
        titulo = d['bandas'][0]['elementos'][0]
        self.assertEqual((titulo['texto'], titulo['tamano'], titulo['negrita']), ('Hola', 14.0, True))
        detalle = d['bandas'][1]
        self.assertEqual((detalle['lista'], detalle['elementos'][0]['alineacion'], detalle['elementos'][1]['formato']), ('filas', 'right', 'numero(2)'))
        self.assertEqual(r['fuente']['consultas'][0]['sql'], 'SELECT a, b FROM t')
        self.assertEqual(len(r['ejemplo']['filas']), 3)

    def test_archivos_invalidos(self):
        for texto, mensaje in (('', 'vacío'), ('<html/>', 'no es un reporte de Jasper'), ('<jasperReport', 'XML válido')):
            with self.subTest(texto=texto), self.assertRaisesRegex(ErrorDocumento, mensaje):
                jasper.importar(texto)


class EstudioImportarTests(ConEstudio):
    def test_importar_jrxml_crea_la_plantilla(self):
        creada = self.json('/api/importar-jrxml', {'area': 'jasper', 'codigo': 'guia', 'jrxml': CLASICO}, 201)
        self.assertEqual((creada['area'], creada['codigo']), ('JASPER', 'guia'))
        self.assertTrue(any('subreport' in a for a in creada['advertencias']))
        carpeta = self.raiz / 'JASPER' / 'guia'
        self.assertEqual(sorted(p.name for p in carpeta.iterdir()),
                         ['configuracion.json', 'diseno.json', 'ejemplo.json', 'fuente.json', 'pie.html.j2', 'plantilla.html.j2'])
        fuente = json.loads((carpeta / 'fuente.json').read_text(encoding='utf-8'))
        self.assertNotIn('sesion', fuente)
        self.assertEqual(self.json('/api/arbol')[0]['plantillas'][0]['diseno'], True)
        # Con los datos de ejemplo ya se puede imprimir.
        codigo, cuerpo = self.pedir('/api/ejecutar', {'codigo': 'guia', 'salida': 'html'})
        self.assertEqual(codigo, 200, cuerpo[:300])
        self.assertIn(b'Cliente:', cuerpo)
        self.json('/api/importar-jrxml', {'area': 'JASPER', 'codigo': 'guia', 'jrxml': CLASICO}, 409)
        self.json('/api/importar-jrxml', {'area': 'JASPER', 'codigo': 'otra', 'jrxml': '<html/>'}, 422)
