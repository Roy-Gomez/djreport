"""Tabla HTML a Excel con estilos calculados, combinaciones, tipos y fórmulas."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .. import navegador
from .handlebars import html

_TABLA = r"""() => {
    const tabla = document.querySelector('table');
    const color = rgb => rgb.startsWith('rgba') ? null :
        rgb.match(/\d+/g).map(n => (+n).toString(16).padStart(2,'0')).join('');
    return {
        anchos: Array.from(tabla.querySelectorAll('col'), c => c.offsetWidth),
        filas: Array.from(tabla.rows, fila => Array.from(fila.cells, c => {
            const s = getComputedStyle(c);
            return {
                texto: c.innerText.trim(), tipo: c.dataset.cellType, formato: c.dataset.cellFormatStr,
                columnas: c.colSpan, filas: c.rowSpan, alto: fila.offsetHeight,
                fondo: color(s.backgroundColor) || color(getComputedStyle(fila).backgroundColor),
                tinta: color(s.color), negrita: +s.fontWeight >= 600, puntos: parseFloat(s.fontSize)*.75,
                fuente: s.fontFamily.split(',')[0].replace(/["']/g,''), alineacion: s.textAlign,
                borde: s.borderTopStyle !== 'none' ? color(s.borderTopColor) : null
            };
        }))
    };
}"""


def generar_excel(plantilla, datos, cambios):
    contenido = html(plantilla, datos, cambios)

    def extraer(pagina):
        pagina.set_content(contenido)
        return pagina.evaluate(_TABLA)

    tabla = navegador.ejecutar(extraer, pestana='excel')
    libro = Workbook()
    hoja = libro.active
    for indice, ancho in enumerate(tabla['anchos'], 1):
        hoja.column_dimensions[get_column_letter(indice)].width = ancho / 7
    ocupadas = set()
    for fila, celdas in enumerate(tabla['filas'], 1):
        columna = 1
        for dato in celdas:
            while (fila, columna) in ocupadas:
                columna += 1
            hoja.row_dimensions[fila].height = dato['alto'] * .75
            celda = hoja.cell(fila, columna)
            texto = dato['texto']
            if dato.get('tipo') == 'formula':
                celda.value = '=' + texto.lstrip('=')
            elif dato.get('tipo') == 'number':
                celda.value = float(texto) if texto else None
            else:
                celda.value = texto
                celda.data_type = 's'
            celda.number_format = dato.get('formato') or 'General'
            celda.font = Font(name=dato['fuente'], size=dato['puntos'], bold=dato['negrita'],
                              color=dato['tinta'])
            if dato['fondo']:
                celda.fill = PatternFill('solid', fgColor=dato['fondo'])
            if dato['borde']:
                lado = Side(style='thin', color=dato['borde'])
                celda.border = Border(left=lado, top=lado, right=lado, bottom=lado)
            horizontal = dato['alineacion']
            celda.alignment = Alignment(vertical='center', wrap_text=True,
                                        horizontal=horizontal if horizontal in ('left','center','right') else None)
            if dato['columnas'] > 1 or dato['filas'] > 1:
                fin = fila + dato['filas']
                derecha = columna + dato['columnas']
                hoja.merge_cells(start_row=fila, start_column=columna,
                                 end_row=fin-1, end_column=derecha-1)
                ocupadas.update((i, j) for i in range(fila, fin) for j in range(columna, derecha))
            columna += dato['columnas']
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
