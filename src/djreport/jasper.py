"""Importa un reporte de Jaspersoft Studio (`.jrxml`) como diseño de DJreport.

    resultado = importar(texto_jrxml)
    resultado['diseno']         → contenido de diseno.json
    resultado['fuente']         → contenido de fuente.json (consulta SQL, parámetros y conexión por nombre) o None
    resultado['configuracion']  → bloque `pdf` (hoja y márgenes)
    resultado['ejemplo']        → datos de muestra con las columnas del reporte
    resultado['advertencias']   → lo que no se pudo traducir (se muestra al usuario)

Equivalencias (JasperReports → DJreport):

    title / pageHeader / columnHeader   → titulo / cabecera / columnas
    detail                              → detalle (lista `filas`, variable `fila`)
    group (primero)                     → grupo_enc / grupo_pie, agrupando por la expresión del grupo
    summary / pageFooter                → resumen / pie
    staticText / textField              → texto / campo (con formato de número o fecha si lo tiene)
    image / rectangle / line / frame    → imagen / rectangulo / linea / (rectángulo + hijos)
    qrcode                              → qr
    $F{x}  $P{x}  $V{PAGE_NUMBER}       → fila.x (f0.x fuera de filas)  parametros.x  Página {pagina} de {total}
    a ? b : c   &&  ||   +  .equals()   → (b if a else c)  and  or  ~  ==

Se soportan las dos sintaxis del XML (clásica y la de JasperReports 7). Varias bandas de una misma sección se
apilan en una sola. Los puntos de Jasper (1/72 in) se pasan a píxeles de 96 dpi.
"""

import re

from lxml import etree

from . import diseno as _diseno
from .errores import ErrorDocumento

K = 96 / 72
MAXIMO_JRXML = 4 * 1024 * 1024

_SECCIONES = {'title': 'titulo', 'pageHeader': 'cabecera', 'columnHeader': 'columnas', 'detail': 'detalle',
              'summary': 'resumen', 'pageFooter': 'pie'}
_IGNORADAS = {'columnFooter': 'pie de columna', 'lastPageFooter': 'último pie de página',
              'background': 'fondo', 'noData': 'sin datos'}
_CLASE_TIPO = {'Integer': 'numero', 'Long': 'numero', 'Short': 'numero', 'Double': 'numero', 'Float': 'numero',
               'BigDecimal': 'numero', 'BigInteger': 'numero', 'Date': 'fecha', 'Timestamp': 'fecha'}


def _local(nodo):
    return etree.QName(nodo).localname if isinstance(nodo.tag, str) else ''


def _hijos(nodo, *nombres):
    return [h for h in nodo if _local(h) in nombres]


def _hijo(nodo, *nombres):
    encontrados = _hijos(nodo, *nombres)
    return encontrados[0] if encontrados else None


def _texto(nodo):
    return (nodo.text or '').strip() if nodo is not None else ''


def _px(valor):
    try:
        return round(float(valor) * K * 2) / 2
    except (TypeError, ValueError):
        return 0.0


# ── Expresiones Java → Jinja ────────────────────────────────────────────

_CADENA = re.compile(r'"(?:[^"\\]|\\.)*"')
_EQUALS = re.compile(r'(\$[FPV]\{\w+\}|"(?:[^"\\]|\\.)*"|\w+)\.equals\(([^()]*)\)')
_VACIO = re.compile(r'(\$[FPV]\{\w+\})(\.trim\(\))?\.isEmpty\(\)')
_TRIM = re.compile(r'(\$[FPV]\{\w+\})\.trim\(\)')


class ExpresionNoSoportada(Exception):
    pass


def _separar(texto, caracter):
    """Posición de `caracter` a profundidad 0 y fuera de cadenas, o -1."""
    profundidad, i = 0, 0
    while i < len(texto):
        c = texto[i]
        if c == '"':
            m = _CADENA.match(texto, i)
            i = m.end() if m else len(texto)
            continue
        if c in '(':
            profundidad += 1
        elif c == ')':
            profundidad -= 1
        elif c == caracter and profundidad == 0:
            return i
        i += 1
    return -1


def _dos_puntos(texto):
    """El `:` que cierra un ternario: salta los `?` anidados."""
    profundidad, anidados, i = 0, 0, 0
    while i < len(texto):
        c = texto[i]
        if c == '"':
            m = _CADENA.match(texto, i)
            i = m.end() if m else len(texto)
            continue
        if c == '(':
            profundidad += 1
        elif c == ')':
            profundidad -= 1
        elif profundidad == 0:
            if c == '?':
                anidados += 1
            elif c == ':':
                if anidados == 0:
                    return i
                anidados -= 1
        i += 1
    return -1


def _convertir(texto, fila):
    texto = texto.strip()
    q = _separar(texto, '?')
    if q >= 0:
        resto = texto[q + 1:]
        d = _dos_puntos(resto)
        if d < 0:
            raise ExpresionNoSoportada('ternario sin «:»')
        return f'({_convertir(resto[:d], fila)} if {_convertir(texto[:q], fila)} else {_convertir(resto[d + 1:], fila)})'
    salida, i = [], 0
    hay_cadena = bool(_CADENA.search(texto))
    while i < len(texto):
        c = texto[i]
        if c == '"':
            m = _CADENA.match(texto, i)
            if not m:
                raise ExpresionNoSoportada('cadena sin cerrar')
            salida.append(m.group(0))
            i = m.end()
        elif c == '(':
            profundidad, j = 1, i + 1
            while j < len(texto) and profundidad:
                if texto[j] == '"':
                    m = _CADENA.match(texto, j)
                    j = m.end() if m else len(texto)
                    continue
                profundidad += {'(': 1, ')': -1}.get(texto[j], 0)
                j += 1
            if profundidad:
                raise ExpresionNoSoportada('paréntesis sin cerrar')
            salida.append('(' + _convertir(texto[i + 1:j - 1], fila) + ')')
            i = j
        elif texto.startswith('$F{', i):
            fin = texto.index('}', i)
            salida.append(f'{fila}.{texto[i + 3:fin]}')
            i = fin + 1
        elif texto.startswith('$P{', i):
            fin = texto.index('}', i)
            salida.append(f'parametros.{texto[i + 3:fin]}')
            i = fin + 1
        elif texto.startswith('$V{', i):
            raise ExpresionNoSoportada('variables de Jasper (' + texto[i:texto.index('}', i) + 1] + ')')
        elif texto.startswith('&&', i):
            salida.append(' and '); i += 2
        elif texto.startswith('||', i):
            salida.append(' or '); i += 2
        elif c == '!' and not texto.startswith('!=', i):
            salida.append(' not '); i += 1
        elif c == '+' and hay_cadena:
            salida.append(' ~ '); i += 1
        else:
            salida.append(c); i += 1
    resultado = ''.join(salida)
    resultado = re.sub(r'\bnull\b', 'none', resultado)
    resultado = re.sub(r'\btrue\b', 'True', resultado)
    resultado = re.sub(r'\bfalse\b', 'False', resultado)
    if re.search(r'\bnew\s|\.\w+\(|\bString\.|\bInteger\.|\bMath\.', resultado):
        raise ExpresionNoSoportada('llamadas a métodos de Java')
    return re.sub(r'\s+', ' ', resultado).strip()


def traducir(expresion, fila='fila'):
    """Expresión de Jasper → expresión Jinja. Lanza ExpresionNoSoportada si no sabe traducirla."""
    java = (expresion or '').strip()
    if not java:
        return ''
    java = _EQUALS.sub(lambda m: f'({m.group(1)} == {m.group(2).strip()})', java)
    java = _VACIO.sub(lambda m: f'(!(({m.group(1)} || ""){"|trim" if m.group(2) else ""}))', java)
    java = _TRIM.sub(r'((\1 || "")|trim)', java)
    if fila == 'fila':  # el contador de registros de Jasper es el número de vuelta del bucle
        java = java.replace('$V{REPORT_COUNT}', 'loop.index')
    jinja = _convertir(java, fila)
    for prohibido in ('{{', '}}', '{%', '%}', '{#', '#}'):
        if prohibido in jinja:
            raise ExpresionNoSoportada('contiene llaves')
    from jinja2.sandbox import SandboxedEnvironment
    try:
        SandboxedEnvironment().compile_expression(jinja)
    except Exception as exc:  # noqa: BLE001 - cualquier fallo de sintaxis significa «no sé traducirla»
        raise ExpresionNoSoportada(str(exc)) from None
    return jinja


def _pagina(expresion, al_final=False):
    """«Página » + $V{PAGE_NUMBER} (+ « de » + $V{PAGE_COUNT}) → texto de elemento `pagina`, o None.

    `al_final` (evaluationTime="Report"): PAGE_NUMBER evaluado al terminar es el total de páginas.
    """
    if '$V{PAGE_NUMBER}' not in expresion and '$V{PAGE_COUNT}' not in expresion and '$V{MASTER_CURRENT_PAGE}' not in expresion:
        return None
    partes = []
    for pedazo in re.split(r'\s*\+\s*(?=(?:[^"]*"[^"]*")*[^"]*$)', expresion.strip()):
        pedazo = pedazo.strip()
        if pedazo in ('$V{PAGE_NUMBER}', '$V{MASTER_CURRENT_PAGE}'):
            partes.append('{total}' if al_final else '{pagina}')
        elif pedazo in ('$V{PAGE_COUNT}', '$V{MASTER_TOTAL_PAGES}'):
            partes.append('{total}')
        elif _CADENA.fullmatch(pedazo):
            partes.append(pedazo[1:-1].replace('\\"', '"').replace('\\n', ' '))
        else:
            return None
    return ''.join(partes)


# ── Lectura del documento ───────────────────────────────────────────────


class _Importador:
    def __init__(self, raiz):
        self.raiz = raiz
        self.advertencias = []
        self.estilos = {}
        self.contador = 0
        self.grupo_expresion = ''
        self.sin_traducir = 0

    def avisar(self, texto):
        if texto not in self.advertencias:
            self.advertencias.append(texto)

    def id(self):
        self.contador += 1
        return f'j{self.contador}'

    # Atributos de un elemento, mezclando la sintaxis clásica (<reportElement>) y la de la versión 7.
    def atributos(self, nodo):
        datos = dict(nodo.attrib)
        for nombre in ('reportElement', 'textElement', 'font', 'paragraph'):
            for hijo in _hijos(nodo, nombre):
                datos.update(hijo.attrib)
                if nombre == 'textElement':
                    for fuente in _hijos(hijo, 'font'):
                        datos.update(fuente.attrib)
        estilo = self.estilos.get(datos.get('style', ''))
        if estilo:
            datos = {**estilo, **datos}
        return datos

    def leer_estilos(self):
        for estilo in self.raiz.iter():
            if _local(estilo) == 'style' and estilo.get('name'):
                datos = dict(estilo.attrib)
                for fuente in estilo.iter():
                    if _local(fuente) == 'font':
                        datos.update(fuente.attrib)
                self.estilos[estilo.get('name')] = datos
        for datos in self.estilos.values():
            padre = self.estilos.get(datos.get('style', ''))
            if padre:
                for k, v in padre.items():
                    datos.setdefault(k, v)
        predeterminado = next((d for d in self.estilos.values() if d.get('default') == 'true' or d.get('isDefault') == 'true'), None)
        self.estilos[''] = predeterminado or {}

    def expresion_de(self, nodo, *nombres):
        hijo = _hijo(nodo, *nombres, 'expression')
        return _texto(hijo)

    def traducir(self, java, fila, donde):
        try:
            return traducir(java, fila)
        except ExpresionNoSoportada as exc:
            self.sin_traducir += 1
            self.avisar(f'{donde}: no pude traducir «{java.strip()[:70]}» ({exc}). Quedó como texto fijo; edítalo en el diseñador.')
            return None

    def borde(self, nodo):
        """(grosor en puntos o None si no se declara, color o '') de las plumas del elemento."""
        anchos, color = [], ''
        cajas = _hijos(nodo, 'box', 'graphicElement', 'pen')
        for caja in cajas:
            for pluma in caja.iter():
                if _local(pluma) in ('pen', 'topPen', 'leftPen', 'bottomPen', 'rightPen'):
                    color = color or pluma.get('lineColor', '')
                    if pluma.get('lineWidth') is not None:
                        try:
                            anchos.append(float(pluma.get('lineWidth')))
                        except ValueError:
                            pass
        return (max(anchos) if anchos else None), color

    def formato_patron(self, datos):
        patron = datos.get('pattern', '')
        if not patron:
            return ''
        if re.search(r'[dMy]{2}', patron):
            return 'fecha_hora' if re.search(r'[Hh]{1,2}:', patron) else 'fecha'
        decimales = re.search(r'\.([0#]+)', patron)
        if decimales and '0' in patron:
            return f'numero({len(decimales.group(1))})'
        if '0' in patron or '#' in patron:
            return 'numero(0)'
        return ''

    def base(self, tipo, datos, dx, dy, fila_cond):
        e = {
            'id': self.id(), 'tipo': tipo,
            'x': _px(datos.get('x')) + dx, 'y': _px(datos.get('y')) + dy,
            'ancho': max(1, _px(datos.get('width'))), 'alto': max(1, _px(datos.get('height'))),
        }
        if datos.get('forecolor'):
            e['color'] = datos['forecolor']
        if datos.get('backcolor') and datos.get('mode', '').lower() == 'opaque':
            e['fondo'] = datos['backcolor']
        if fila_cond:
            e['mostrar_si'] = fila_cond
        return e

    def estilo_texto(self, e, datos):
        e['relleno'] = 0  # Jasper no deja margen interior salvo que se pida
        if datos.get('textAdjust') == 'StretchHeight' or datos.get('isStretchWithOverflow') == 'true':
            e['crece'] = True
        if datos.get('fontName'):
            e['fuente'] = datos['fontName'].split(',')[0].strip()
        tamano = datos.get('size') or datos.get('fontSize')
        if tamano:
            try:
                e['tamano'] = float(tamano) * 1.0  # Jasper usa puntos; el diseñador también (pt)
            except ValueError:
                pass
        for propio, jasper in (('negrita', ('isBold', 'bold')), ('cursiva', ('isItalic', 'italic')), ('subrayado', ('isUnderline', 'underline'))):
            if any(str(datos.get(j)).lower() == 'true' for j in jasper):
                e[propio] = True
        alineacion = datos.get('hTextAlign') or datos.get('textAlignment') or ''
        if alineacion.lower() in ('left', 'center', 'right', 'justified', 'justify'):
            e['alineacion'] = 'justify' if alineacion.lower().startswith('just') else alineacion.lower()
        vertical = datos.get('vTextAlign') or datos.get('verticalAlignment') or ''
        if vertical.lower() in ('top', 'middle', 'bottom'):
            e['vertical'] = vertical.lower()
        if datos.get('markup', 'none') not in ('none', ''):
            if datos['markup'] == 'html' and e['tipo'] == 'campo' and not e.get('formato'):
                e['formato'] = 'marcado'
            else:
                self.avisar('Hay textos con marcado estilizado: se muestran como texto plano (usa un elemento «Código libre»).')

    def elemento(self, nodo, dx, dy, fila, cond_banda, donde):
        """Lista de elementos de DJreport (puede ser vacía, o varios si es un marco)."""
        tipo = nodo.get('kind') or _local(nodo)
        if _local(nodo) == 'componentElement':
            tipo = 'componente'
        datos = self.atributos(nodo)
        elemento_rep = _hijo(nodo, 'reportElement')
        propia = datos.get('printWhenExpression') or _texto(_hijo(elemento_rep if elemento_rep is not None else nodo, 'printWhenExpression'))
        condicion = ''
        for java in (cond_banda, propia):
            if java:
                t = self.traducir(java, fila, donde + ' · mostrar si')
                condicion = f'({condicion}) and ({t})' if condicion and t else (t or condicion)
        if tipo == 'staticText':
            e = self.base('texto', datos, dx, dy, condicion)
            e['texto'] = _texto(_hijo(nodo, 'text'))
            self.estilo_texto(e, datos)
            return [e]
        if tipo == 'textField':
            java = self.expresion_de(nodo, 'textFieldExpression')
            pagina = _pagina(java, datos.get('evaluationTime') == 'Report')
            if pagina is not None:
                e = self.base('pagina', datos, dx, dy, condicion)
                e['texto'] = pagina
                self.estilo_texto(e, datos)
                return [e]
            jinja = self.traducir(java, fila, donde)
            if jinja is None:
                e = self.base('texto', datos, dx, dy, condicion)
                e['texto'] = java
            else:
                e = self.base('campo', datos, dx, dy, condicion)
                e['texto'] = jinja
                e['formato'] = self.formato_patron(datos)
            self.estilo_texto(e, datos)
            return [e]
        if tipo == 'image':
            java = self.expresion_de(nodo, 'imageExpression')
            e = self.base('imagen', datos, dx, dy, condicion)
            literal = _CADENA.fullmatch(java.strip()) if java else None
            if literal:
                nombre = literal.group(0)[1:-1].replace('\\', '/').split('/')[-1]
                e['texto'] = nombre
                self.avisar(f'{donde}: la imagen «{nombre}» debe subirse a la plantilla (botón «Subir imagen»).')
            elif '$P{' in java:
                e['texto'] = ''
                self.avisar(f'{donde}: la imagen se lee de una carpeta del equipo («{java.strip()[:60]}»). '
                            'Sube el archivo con «Subir imagen» y elígelo en sus propiedades.')
            else:
                jinja = self.traducir(java, fila, donde) if java else ''
                e['origen'] = 'expresion'
                e['texto'] = jinja or ''
                if jinja:
                    self.avisar(f'{donde}: imagen dinámica «{java.strip()[:60]}»: debe resolverse a una URL, un data: o un archivo de la plantilla.')
            ajuste = {'Clip': 'cover', 'FillFrame': 'fill', 'RetainShape': 'contain'}.get(datos.get('scaleImage', datos.get('scale', '')), 'contain')
            e['ajuste'] = ajuste
            return [e]
        if tipo == 'rectangle':
            e = self.base('rectangulo', datos, dx, dy, condicion)
            ancho, color = self.borde(nodo)
            e['borde'] = 1 if ancho is None else ancho
            e['color_borde'] = color or datos.get('forecolor', '#000000')
            if datos.get('backcolor') and datos.get('mode', '').lower() != 'transparent':
                e['fondo'] = datos['backcolor']
            if datos.get('radius'):
                e['radio'] = _px(datos['radius'])
            e.pop('color', None)
            return [e]
        if tipo == 'line':
            e = self.base('linea', datos, dx, dy, condicion)
            ancho, color = self.borde(nodo)
            grosor = ancho or 1
            if e['ancho'] >= e['alto']:
                e['alto'] = max(1, round(grosor * K))
            else:
                e['ancho'] = max(1, round(grosor * K))
            e['fondo'] = color or datos.get('forecolor', '#000000')
            e.pop('color', None)
            return [e]
        if tipo == 'frame':
            salida = []
            caja = self.base('rectangulo', datos, dx, dy, condicion)
            ancho, color = self.borde(nodo)
            if ancho or caja.get('fondo'):
                caja['borde'] = ancho or 0
                caja['color_borde'] = color or datos.get('forecolor', '#000000')
                caja.pop('color', None)
                salida.append(caja)
            origen_x, origen_y = _px(datos.get('x')) + dx, _px(datos.get('y')) + dy
            heredada = ' && '.join(f'({java})' for java in (cond_banda, propia) if java)  # los hijos se ocultan con el marco
            for hijo in nodo:
                if self.es_elemento(hijo):
                    salida += self.elemento(hijo, origen_x, origen_y, fila, heredada, donde)
            return salida
        if tipo in ('qrcode', 'componente', 'component') or 'qr' in tipo.lower():
            marca = etree.tostring(nodo, encoding='unicode')
            if 'qr' in marca.lower():
                java = ''
                for sub in nodo.iter():
                    if _local(sub) in ('codeExpression', 'code', 'expression') and _texto(sub):
                        java = _texto(sub)
                        break
                e = self.base('qr', datos, dx, dy, condicion)
                e['texto'] = self.traducir(java, fila, donde) or '' if java else ''
                return [e]
            self.avisar(f'{donde}: componente «{tipo}» (código de barras/gráfico) no soportado; se omitió.')
            return []
        if tipo == 'ellipse':
            e = self.base('rectangulo', datos, dx, dy, condicion)
            e['borde'] = self.borde(nodo)[0] or 1
            e['radio'] = 500
            self.avisar(f'{donde}: elipse dibujada como rectángulo redondeado.')
            return [e]
        if tipo in ('break', 'genericElement'):
            return []
        self.avisar(f'{donde}: elemento «{tipo}» no soportado (subreportes, listas y tablas cruzadas no se importan); se omitió.')
        return []

    @staticmethod
    def es_elemento(nodo):
        return _local(nodo) in ('element', 'staticText', 'textField', 'image', 'rectangle', 'line', 'frame', 'ellipse',
                                'componentElement', 'break', 'subreport', 'list', 'crosstab', 'chart', 'genericElement')

    def banda(self, seccion, tipo, fila, nombre):
        """Apila las bandas de la sección → banda de DJreport, o None si está vacía."""
        bandas = _hijos(seccion, 'band')
        if not bandas and (seccion.get('height') or any(self.es_elemento(h) for h in seccion)):
            bandas = [seccion]
        elementos, y, alto_total = [], 0.0, 0.0
        for banda in bandas:
            alto = _px(banda.get('height'))
            cond = _texto(_hijo(banda, 'printWhenExpression')) if banda is not seccion else ''
            nuevos = []
            for hijo in banda:
                if self.es_elemento(hijo):
                    nuevos += self.elemento(hijo, 0, y, fila, cond, nombre)
            # Jasper no deja hueco cuando una banda no se imprime: se anota para subir lo que sigue.
            oculta = self.traducir(cond, fila, nombre + ' · mostrar si') if cond else None
            if oculta:
                for e in nuevos:
                    e['colapsa'] = {'y': y, 'alto': alto, 'si': oculta}
            elementos += nuevos
            y += alto
            alto_total += alto
        if not bandas:
            return None
        if not elementos and not alto_total:
            return None
        return {'id': tipo, 'tipo': tipo, 'alto': max(4, alto_total), 'elementos': elementos}


def _clase_tipo(clase):
    return _CLASE_TIPO.get((clase or '').split('.')[-1], 'texto')


def _valor_defecto(nodo, tipo):
    java = _texto(_hijo(nodo, 'defaultValueExpression'))
    if not java:
        return '' if tipo != 'numero' else ''
    if _CADENA.fullmatch(java):
        return java[1:-1]
    return java.strip().rstrip('L').rstrip('l')


def _muestra(nombre, clase, fila):
    tipo = _clase_tipo(clase)
    if tipo == 'numero':
        return 10 * (fila + 1) + 0.5 if (clase or '').endswith(('Double', 'Float', 'BigDecimal')) else fila + 1
    if tipo == 'fecha':
        return f'2026-01-{fila + 1:02d}'
    return f'{nombre} {fila + 1}'


def importar(texto):
    """Traduce un `.jrxml` (texto) a un diseño de DJreport. Lanza ErrorDocumento si no es un reporte válido."""
    if isinstance(texto, bytes):
        texto = texto.decode('utf-8-sig', errors='replace')
    if not texto or not texto.strip():
        raise ErrorDocumento('El archivo .jrxml está vacío.')
    if len(texto) > MAXIMO_JRXML:
        raise ErrorDocumento('El archivo .jrxml pesa demasiado (máximo 4 MB).')
    try:
        raiz = etree.fromstring(texto.encode('utf-8'), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))
    except etree.XMLSyntaxError as exc:
        raise ErrorDocumento(f'El .jrxml no es XML válido: {exc}') from exc
    if _local(raiz) != 'jasperReport':
        raise ErrorDocumento('El archivo no es un reporte de Jasper (falta el elemento <jasperReport>).')

    imp = _Importador(raiz)
    imp.leer_estilos()
    nombre = raiz.get('name') or 'reporte'

    # Parámetros y campos
    parametros, campos, defectos = {}, [], {}
    for p in _hijos(raiz, 'parameter'):
        if p.get('isForPrompting') == 'false' and not _hijo(p, 'defaultValueExpression'):
            continue
        tipo = _clase_tipo(p.get('class'))
        valor = _valor_defecto(p, tipo)
        parametros[p.get('name')] = {'tipo': tipo, 'valor': valor, 'declarado': True}
        defectos[p.get('name')] = valor
    for f in _hijos(raiz, 'field'):
        campos.append((f.get('name'), f.get('class')))
    if _hijos(raiz, 'variable'):
        imp.avisar('El reporte define variables ($V{…}, sumas y conteos): no se importan. Usa expresiones Jinja (p. ej. sum(attribute="importe")).')

    # Consulta
    consulta = _hijo(raiz, 'queryString', 'query')
    sql = _texto(consulta)
    fuente = None
    if sql:
        if re.search(r'\$P!\{', sql):
            imp.avisar('La consulta usa $P!{…} (sustitución de texto): no está permitido; revísala a mano.')
        adaptador = ''
        for propiedad in _hijos(raiz, 'property'):
            if propiedad.get('name', '').endswith('defaultdataadapter'):
                adaptador = propiedad.get('value', '')
        fuente = {'conexion': adaptador, 'modo': 'sql', 'consultas': [{'sql': sql, 'lista': 'filas'}], 'parametros': parametros}
    elif campos:
        imp.avisar('El reporte no trae consulta SQL: usa datos de ejemplo.json o conecta una base de datos.')

    # Grupo
    grupos = _hijos(raiz, 'group')
    grupo = grupos[0] if grupos else None
    if len(grupos) > 1:
        imp.avisar(f'El reporte tiene {len(grupos)} grupos: solo se importa el primero («{grupo.get("name")}»).')
    expresion_grupo = ''
    if grupo is not None:
        java = _texto(_hijo(grupo, 'groupExpression', 'expression'))
        expresion_grupo = imp.traducir(java, 'fila', 'Grupo') or ''
        if not expresion_grupo:
            grupo = None

    # Bandas
    bandas = {}
    orden = ('title', 'pageHeader', 'columnHeader', 'detail', 'summary', 'pageFooter')
    for nombre_seccion in orden:
        for seccion in _hijos(raiz, nombre_seccion):
            tipo = _SECCIONES[nombre_seccion]
            fila = 'fila' if tipo == 'detalle' else 'f0'
            banda = imp.banda(seccion, tipo, fila, nombre_seccion)
            if banda:
                if tipo == 'detalle':
                    banda.update(variable='fila', lista='filas')
                bandas[tipo] = banda
    if grupo is not None:
        for nombre_seccion, tipo in (('groupHeader', 'grupo_enc'), ('groupFooter', 'grupo_pie')):
            for seccion in _hijos(grupo, nombre_seccion):
                banda = imp.banda(seccion, tipo, 'fila', f'Grupo «{grupo.get("name")}»')
                if banda:
                    banda['expresion'] = expresion_grupo
                    bandas[tipo] = banda
        if ('grupo_enc' in bandas or 'grupo_pie' in bandas) and 'detalle' not in bandas:
            bandas['detalle'] = {'id': 'detalle', 'tipo': 'detalle', 'alto': 4, 'elementos': [], 'variable': 'fila', 'lista': 'filas'}
    for nombre_seccion, que in _IGNORADAS.items():
        for seccion in _hijos(raiz, nombre_seccion):
            if _hijos(seccion, 'band') or seccion.get('height') or len(seccion):
                imp.avisar(f'La sección «{que}» ({nombre_seccion}) no tiene equivalente y no se importó.')

    usa_f0 = any('f0.' in (e.get('texto') or '') or 'f0.' in (e.get('mostrar_si') or '')
                 for b in bandas.values() for e in b['elementos'])
    previo = '{% set f0 = filas[0] if filas else {} %}' if usa_f0 else ''
    modelo = {'version': 1, 'css': '', 'codigo_previo': previo, 'bandas': [bandas[t] for t in _diseno.TIPOS_BANDA if t in bandas]}
    try:
        modelo = _diseno.normalizar(modelo)
    except ErrorDocumento as exc:
        raise ErrorDocumento(f'No se pudo convertir el diseño: {exc}') from exc

    # Hoja
    ancho, alto = raiz.get('pageWidth'), raiz.get('pageHeight')
    def pulgadas(valor, defecto):
        try:
            return f'{float(valor) / 72:.4f}in'
        except (TypeError, ValueError):
            return defecto

    pdf = {}
    if ancho and alto:
        pdf['ancho'], pdf['alto'] = pulgadas(ancho, '8.2677in'), pulgadas(alto, '11.6929in')
        if raiz.get('orientation') == 'Landscape' and float(ancho) < float(alto):
            pdf['ancho'], pdf['alto'] = pdf['alto'], pdf['ancho']
    pdf['margenes'] = {lado: pulgadas(raiz.get(origen, '20'), '0.2778in') for lado, origen in
                       (('arriba', 'topMargin'), ('derecha', 'rightMargin'), ('abajo', 'bottomMargin'), ('izquierda', 'leftMargin'))}

    agrupados = set(re.findall(r'fila\.(\w+)', expresion_grupo))  # mismo grupo en las filas de muestra
    ejemplo = {'parametros': {k: (float(v) if v.replace('.', '', 1).isdigit() and parametros[k]['tipo'] == 'numero' else v) for k, v in defectos.items()},
               'filas': [{n: _muestra(n, c, 0 if n in agrupados else i) for n, c in campos} for i in range(3)]} if campos else {'parametros': {}, 'filas': []}
    return {'nombre': nombre, 'diseno': modelo, 'fuente': fuente, 'configuracion': {'pdf': pdf},
            'ejemplo': ejemplo, 'advertencias': imp.advertencias, 'sin_traducir': imp.sin_traducir}
