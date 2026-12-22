"""Fuentes de datos de DJreport (como los «Data Adapters» de Jasper).

Una *conexión* guardada vive en `~/.djreport/conexiones.json` (o en la ruta de la
variable `DJREPORT_CONEXIONES`) y se administra desde el estudio. Sobre una
conexión se leen datos de dos maneras:

* **tabla**: el navegador elige tabla, columnas, filtro y orden; nunca envía SQL.
* **consulta SQL**: una o varias sentencias `SELECT`/`WITH` con parámetros `:nombre`.
  Cada una cae en un destino del JSON de la plantilla (`items`, `cliente`…).

Todo corre en una sesión de solo lectura con plazo de ejecución, así que una
consulta mal escrita no puede modificar ni bloquear la base.
"""

import datetime
import decimal
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from ..errores import ErrorDocumento

try:  # PostgreSQL es opcional: `pip install djreport[postgres]`
    import psycopg2
except ImportError:  # pragma: no cover — depende del entorno
    psycopg2 = None
try:  # MySQL / MariaDB es opcional: `pip install djreport[mysql]`
    import pymysql
except ImportError:  # pragma: no cover — depende del entorno
    pymysql = None

MOTORES = {'postgresql': 'PostgreSQL', 'mysql': 'MySQL / MariaDB', 'sqlite': 'SQLite'}
RESERVADOS = ('empresa', 'postgresql')
_NOMBRE = re.compile(r'^[a-zA-Z_][a-zA-Z_0-9]{0,62}$')
_NOMBRE_CONEXION = re.compile(r'^\w[\w .\-]{0,39}$')
_HOST = re.compile(r'^[A-Za-z0-9.\-:\[\]_]{1,253}$')
_MAXIMO = 200
_MAXIMO_SQL = 5000
_MAXIMO_CONSULTAS = 8
_VISTA_PREVIA = 50
_MODOS_SSL = ('disable', 'prefer', 'require', 'verify-ca', 'verify-full')
_CAMPOS_PERFIL = ('motor', 'host', 'puerto', 'base', 'usuario', 'esquema', 'ssl', 'archivo')

_ERRORES_BD = tuple(e.Error for e in (psycopg2, pymysql) if e is not None) + (sqlite3.Error,)


# ── Conexiones guardadas ───────────────────────────────────────────────

def _ruta_perfiles():
    return Path(os.environ.get('DJREPORT_CONEXIONES', Path.home() / '.djreport/conexiones.json'))


def _perfiles():
    ruta = _ruta_perfiles()
    if not ruta.exists():
        return {}
    try:
        perfiles = json.loads(ruta.read_text(encoding='utf-8-sig'))
        if not isinstance(perfiles, dict):
            raise ValueError
        for nombre, perfil in perfiles.items():
            if (not isinstance(perfil, dict) or perfil.get('motor') not in MOTORES
                    or not nombre or nombre in RESERVADOS):
                raise ValueError
        return perfiles
    except (ValueError, OSError):
        raise ErrorDocumento('Revisa el formato de conexiones.json de DJreport.') from None


def _escribir_perfiles(perfiles):
    ruta = _ruta_perfiles()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + '.tmp')
    temporal.write_text(json.dumps(perfiles, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    try:
        temporal.chmod(0o600)  # contiene contraseñas si el usuario eligió guardarlas
    except OSError:  # pragma: no cover — Windows ignora los permisos POSIX
        pass
    temporal.replace(ruta)


def _publico(nombre, perfil):
    """Lo que ve el navegador: nada secreto ni la ruta del archivo SQLite."""
    visible = {'nombre': nombre, 'motor': perfil['motor']}
    for campo in ('host', 'puerto', 'base', 'usuario', 'esquema', 'ssl'):
        if perfil.get(campo) not in (None, ''):
            visible[campo] = perfil[campo]
    if perfil.get('archivo'):
        visible['archivo_nombre'] = Path(perfil['archivo']).name
    visible['clave_guardada'] = bool(perfil.get('clave') or perfil.get('clave_env') or _clave_jasper(nombre, perfil))
    visible['restringida'] = perfil.get('tablas') is not None
    return visible


def _clave_jasper(nombre, perfil):
    """La contraseña guardada en Jaspersoft Studio para la misma conexión (no se copia a DJreport)."""
    from . import jaspersoft  # importa este módulo: se carga al usarlo
    return '' if perfil.get('motor') == 'sqlite' else jaspersoft.clave_de(nombre, perfil)


def _validar_perfil(datos):
    """Un perfil limpio a partir de lo que escribió el usuario en el formulario."""
    if not isinstance(datos, dict) or datos.get('motor') not in MOTORES:
        raise ErrorDocumento('Elige un tipo de base de datos.')
    perfil = {'motor': datos['motor']}
    if datos['motor'] == 'sqlite':
        archivo = str(datos.get('archivo') or '').strip()
        if not archivo:
            raise ErrorDocumento('Indica la ruta del archivo SQLite.')
        try:
            ruta = Path(archivo).expanduser().resolve(strict=True)
        except OSError:
            raise ErrorDocumento('No existe ese archivo SQLite.') from None
        if not ruta.is_file():
            raise ErrorDocumento('La ruta no es un archivo.')
        perfil['archivo'] = str(ruta)
        return perfil
    host = str(datos.get('host') or '127.0.0.1').strip()
    if not _HOST.match(host):
        raise ErrorDocumento('Servidor no válido.')
    try:
        puerto = int(datos.get('puerto') or (5432 if datos['motor'] == 'postgresql' else 3306))
    except (TypeError, ValueError):
        raise ErrorDocumento('El puerto debe ser un número.') from None
    if not 1 <= puerto <= 65535:
        raise ErrorDocumento('El puerto debe estar entre 1 y 65535.')
    base, usuario = str(datos.get('base') or '').strip(), str(datos.get('usuario') or '').strip()
    if not base or not usuario or len(base) > 128 or len(usuario) > 128:
        raise ErrorDocumento('Indica la base de datos y el usuario.')
    perfil.update(host=host, puerto=puerto, base=base, usuario=usuario)
    if datos['motor'] == 'postgresql':
        esquema = str(datos.get('esquema') or 'public').strip()
        if not _NOMBRE.match(esquema) or esquema.startswith('pg_') or esquema == 'information_schema':
            raise ErrorDocumento('Elige un esquema de datos de negocio (por ejemplo public).')
        perfil['esquema'] = esquema
    ssl = datos.get('ssl') or ('prefer' if host in ('localhost', '127.0.0.1', '::1') else 'require')
    if ssl not in _MODOS_SSL:
        raise ErrorDocumento('Modo SSL no válido.')
    perfil['ssl'] = ssl
    return perfil


def guardar_perfil(datos):
    """Crea o actualiza una conexión. `datos` trae `nombre`, los campos del perfil y, si quiere
    guardarla, `clave` con `guardar_clave: true`. Sin ella, la contraseña se pide al conectar."""
    nombre = str((datos or {}).get('nombre') or '').strip()
    if not _NOMBRE_CONEXION.match(nombre) or nombre.lower() in RESERVADOS:
        raise ErrorDocumento('Nombre de conexión no válido (letras, números, espacio, punto y guion).')
    perfiles = _perfiles()
    anterior = perfiles.get(nombre, {})
    perfil = _validar_perfil({**{c: anterior.get(c) for c in _CAMPOS_PERFIL}, **{
        c: v for c, v in datos.items() if c in _CAMPOS_PERFIL and v not in (None, '')}})
    if perfil['motor'] == 'sqlite' and not datos.get('archivo'):
        perfil['archivo'] = anterior.get('archivo', perfil.get('archivo'))
    for conservado in ('tablas', 'clave_env'):
        if conservado in anterior:
            perfil[conservado] = anterior[conservado]
    if datos.get('guardar_clave') and datos.get('clave'):
        perfil['clave'] = str(datos['clave'])
    elif datos.get('guardar_clave') is not False and anterior.get('clave') and not datos.get('clave'):
        perfil['clave'] = anterior['clave']
    if len(perfiles) >= 40 and nombre not in perfiles:
        raise ErrorDocumento('Hay demasiadas conexiones guardadas: elimina alguna.')
    perfiles[nombre] = perfil
    _escribir_perfiles(perfiles)
    return _publico(nombre, perfil)


def nombres():
    return list(_perfiles())


def borrar_perfil(nombre):
    perfiles = _perfiles()
    if nombre not in perfiles:
        raise ErrorDocumento('Esa conexión no existe.')
    del perfiles[nombre]
    _escribir_perfiles(perfiles)


class CodificadorJson(json.JSONEncoder):
    """Fechas en ISO 8601, `Decimal` y `UUID` como texto: lo que sale de una base de datos."""

    def default(self, o):
        if isinstance(o, (datetime.datetime, datetime.date, datetime.time)):
            return o.isoformat()
        if isinstance(o, (decimal.Decimal, uuid.UUID)):
            return str(o)
        return super().default(o)


def catalogo(codigo, fuentes=None):
    """`fuentes`: adaptador opcional con los datos del negocio (ver `estudio.servidor.crear_servidor`)."""
    return {
        'empresa': fuentes.descripcion(codigo) if fuentes else None,
        'perfiles': [_publico(k, v) for k, v in _perfiles().items()],
        'motores': {
            'postgresql': {'nombre': MOTORES['postgresql'], 'disponible': psycopg2 is not None,
                           'instalar': 'pip install "djreport[postgres]"'},
            'mysql': {'nombre': MOTORES['mysql'], 'disponible': pymysql is not None,
                      'instalar': 'pip install "djreport[mysql]"'},
            'sqlite': {'nombre': MOTORES['sqlite'], 'disponible': True, 'instalar': ''},
        },
    }


def resolver_perfil(fuente):
    """El perfil completo (con contraseña) que describe `fuente`: una conexión guardada o un formulario sin guardar."""
    if isinstance(fuente.get('perfil'), dict):
        datos = fuente['perfil']
        perfil = _validar_perfil(datos)
        clave = datos.get('clave') or ''
        if not clave and datos.get('clave_de'):  # editando una conexión guardada sin reescribir su contraseña
            clave = (_perfiles().get(datos['clave_de']) or {}).get('clave') or _clave_jasper(datos['clave_de'], perfil)
        perfil['clave'] = clave
        return perfil
    nombre = fuente.get('conexion')
    perfil = _perfiles().get(nombre)
    if not perfil:
        raise ErrorDocumento(f'La conexión «{nombre}» no está configurada: créala en «Base de datos → Administrar» '
                             'o impórtala con «Traer de Jasper».')
    perfil = dict(perfil)
    if fuente.get('clave') and not perfil.get('clave'):
        perfil['clave'] = str(fuente['clave'])
    if not perfil.get('clave') and not perfil.get('clave_env'):
        perfil['clave'] = _clave_jasper(nombre, perfil)
    return perfil


def _perfil(fuente):
    # `_perfil` solo lo pone el servidor, a partir de una sesión abierta con «conectar».
    return fuente['_perfil'] if '_perfil' in fuente else resolver_perfil(fuente)


# ── Conexión de solo lectura ───────────────────────────────────────────

def _detalle(exc):
    texto = ' '.join(str(exc).split())
    return texto[:300] if texto else type(exc).__name__


@contextmanager
def _conexion(perfil):
    try:
        if perfil['motor'] == 'sqlite':
            ruta = Path(perfil['archivo']).expanduser().resolve(strict=True)
            with closing(sqlite3.connect(ruta.as_uri() + '?mode=ro', uri=True, timeout=4)) as base:
                base.execute('PRAGMA query_only=ON')
                base.execute('PRAGMA trusted_schema=OFF')
                plazo = time.monotonic() + 8
                base.set_progress_handler(lambda: time.monotonic() > plazo, 10000)
                with closing(base.cursor()) as cursor:
                    yield cursor
        else:
            host = perfil.get('host') or '127.0.0.1'
            clave = perfil.get('clave') or os.environ.get(perfil.get('clave_env', ''))
            if not perfil.get('base') or not perfil.get('usuario') or not clave:
                raise ErrorDocumento('Falta la contraseña de esta conexión: abre «Base de datos» y conéctate para escribirla.')
            ssl = perfil.get('ssl') or ('prefer' if host in ('localhost', '127.0.0.1', '::1') else 'verify-full')
            if perfil['motor'] == 'postgresql':
                if psycopg2 is None:
                    raise ErrorDocumento('Falta psycopg2: instala `djreport[postgres]` para conectar a PostgreSQL.')
                esquema = perfil.get('esquema') or 'public'
                if not _NOMBRE.match(esquema):
                    raise ErrorDocumento('Esquema no válido.')
                with closing(psycopg2.connect(
                    host=host, port=int(perfil.get('puerto') or 5432),
                    dbname=perfil['base'], user=perfil['usuario'], password=clave,
                    sslmode=ssl, connect_timeout=5,
                    options=f'-c statement_timeout=8000 -c lock_timeout=2000 -c search_path={esquema},pg_catalog',
                )) as base:
                    base.set_session(readonly=True)
                    with base.cursor() as cursor:
                        yield cursor
            else:
                if pymysql is None:
                    raise ErrorDocumento('Falta PyMySQL: instala `djreport[mysql]` para conectar a MySQL.')
                with closing(pymysql.connect(
                    host=host, port=int(perfil.get('puerto') or 3306), user=perfil['usuario'],
                    password=clave, database=perfil['base'], connect_timeout=5, read_timeout=10,
                    ssl={} if ssl in ('require', 'verify-ca', 'verify-full') else None,
                )) as base:
                    with closing(base.cursor()) as cursor:
                        cursor.execute('SET SESSION TRANSACTION READ ONLY')
                        yield cursor
    except ErrorDocumento:
        raise
    except UnicodeDecodeError:
        # PostgreSQL en Windows responde sus errores en la página de códigos local (no UTF-8) y psycopg2 no puede leerlos.
        raise ErrorDocumento(
            'El servidor rechazó la conexión (con un mensaje que no se pudo leer). Casi siempre es usuario o '
            'contraseña incorrectos, una base que no existe o que pg_hba.conf no permite esa conexión.') from None
    except _ERRORES_BD + (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ErrorDocumento(f'No se pudo leer la base: {_detalle(exc)}') from None


def _identificador(nombre, motor='postgresql'):
    if not isinstance(nombre, str) or not _NOMBRE.fullmatch(nombre):
        raise ErrorDocumento('Nombre de tabla o columna no válido.')
    comilla = '`' if motor == 'mysql' else '"'
    return comilla + nombre + comilla


def _esquema_de(perfil):
    return perfil['base'] if perfil['motor'] == 'mysql' else (perfil.get('esquema') or 'public')


def _marcador(perfil):
    return '?' if perfil['motor'] == 'sqlite' else '%s'


def _tablas(cursor, perfil):
    if perfil['motor'] == 'sqlite':
        cursor.execute("SELECT name FROM sqlite_schema WHERE type IN ('table','view') "
                       "AND name NOT LIKE 'sqlite_%' ORDER BY name")
    else:
        esquema = _esquema_de(perfil)
        if esquema.startswith('pg_') or esquema == 'information_schema':
            raise ErrorDocumento('Elige un esquema de datos de negocio.')
        cursor.execute('SELECT table_name FROM information_schema.tables '
                       'WHERE table_schema = %s ORDER BY table_name', (esquema,))
    permitidas = perfil.get('tablas')
    return [nombre for nombre, in cursor if _NOMBRE.fullmatch(nombre)
            and (permitidas is None or nombre in permitidas)]


def _columnas(cursor, perfil, tabla):
    if tabla not in _tablas(cursor, perfil):
        raise ErrorDocumento('Tabla no disponible en esta conexión.')
    if perfil['motor'] == 'sqlite':
        cursor.execute('SELECT name FROM pragma_table_info(?) ORDER BY cid', (tabla,))
    else:
        cursor.execute('SELECT column_name FROM information_schema.columns '
                       'WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position',
                       (_esquema_de(perfil), tabla))
    return [nombre for nombre, in cursor if _NOMBRE.fullmatch(nombre)]


def _esquema(cursor, perfil):
    """Todas las tablas con sus columnas (para el explorador del editor de consultas)."""
    tablas = _tablas(cursor, perfil)[:300]
    if perfil['motor'] == 'sqlite':
        resultado = []
        for tabla in tablas:
            cursor.execute('SELECT name FROM pragma_table_info(?) ORDER BY cid', (tabla,))
            resultado.append({'tabla': tabla, 'columnas': [n for n, in cursor]})
        return resultado
    cursor.execute('SELECT table_name, column_name FROM information_schema.columns '
                   'WHERE table_schema = %s ORDER BY table_name, ordinal_position', (_esquema_de(perfil),))
    por_tabla = {}
    for tabla, columna in cursor.fetchall():
        por_tabla.setdefault(tabla, []).append(columna)
    return [{'tabla': t, 'columnas': por_tabla.get(t, [])} for t in tablas]


def _asignar(destino, ruta, valor):
    claves = ruta.split('.')
    if len(claves) > 8 or any(not _NOMBRE.fullmatch(k) or k.startswith('__')
                             or k in ('constructor', 'prototype') for k in claves):
        raise ErrorDocumento('Usa nombres de campos como cliente.nombre o precio_unitario.')
    for clave in claves[:-1]:
        destino = destino.setdefault(clave, {})
        if not isinstance(destino, dict):
            raise ErrorDocumento('Dos campos se superponen en el destino.')
    if claves[-1] in destino:
        raise ErrorDocumento('No repitas el mismo campo de destino.')
    destino[claves[-1]] = valor


def _consulta(cursor, perfil, fuente):
    tabla = fuente.get('tabla')
    disponibles = _columnas(cursor, perfil, tabla)
    campos = fuente.get('campos')
    if not isinstance(campos, dict) or not campos or len(campos) > 80:
        raise ErrorDocumento('Selecciona entre 1 y 80 columnas.')
    if any(k not in disponibles or not isinstance(v, str) for k, v in campos.items()):
        raise ErrorDocumento('Revisa las columnas seleccionadas.')
    motor = perfil['motor']
    origen = _identificador(tabla, motor)
    if motor == 'postgresql':
        origen = _identificador(_esquema_de(perfil), motor) + '.' + origen
    sentencia = 'SELECT ' + ', '.join(_identificador(c, motor) for c in campos) + ' FROM ' + origen
    parametros = []
    filtro = fuente.get('filtro')
    if filtro:
        if filtro not in disponibles:
            raise ErrorDocumento('Columna de filtro no disponible.')
        sentencia += ' WHERE ' + _identificador(filtro, motor) + ' = ' + _marcador(perfil)
        parametros.append(fuente.get('valor', ''))
    orden = fuente.get('orden')
    if orden:
        if orden not in disponibles:
            raise ErrorDocumento('Columna de orden no disponible.')
        sentencia += ' ORDER BY ' + _identificador(orden, motor)
    cursor.execute(sentencia + f' LIMIT {_MAXIMO + 1}', parametros)
    filas = []
    for valores in cursor:
        fila = {}
        for ruta, valor in zip(campos.values(), valores):
            if isinstance(valor, (bytes, memoryview)):
                raise ErrorDocumento('Selecciona columnas de texto, fecha, JSON o números.')
            _asignar(fila, ruta, valor)
        filas.append(fila)
    if not filas:
        raise ErrorDocumento('Sin resultados. Revisa el filtro elegido.')
    if len(filas) > _MAXIMO:
        raise ErrorDocumento('Hay más de 200 registros. Aplica un filtro para acotar el resultado.')
    if fuente.get('lista'):
        datos = {}
        _asignar(datos, fuente['lista'], filas)
        return datos
    if len(filas) != 1:
        raise ErrorDocumento('Hay varias filas. Filtra por ID o indica una lista como items.')
    return filas[0]


# ── Consultas SQL ──────────────────────────────────────────────────────

_FICHAS_SQL = re.compile(
    r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|`[^`]*`|--[^\n]*|/\*.*?\*/|::|\$P\{\s*([A-Za-z_]\w*)\s*\}|:([A-Za-z_]\w*)""", re.S)
_COMENTARIOS = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|--[^\n]*|/\*.*?\*/", re.S)
_PROHIBIDAS = re.compile(
    r'\b(into\s+(outfile|dumpfile)|for\s+(update|share|no\s+key\s+update|key\s+share)|pg_sleep|pg_read_\w+|'
    r'lo_import|lo_export|dblink\w*|load_extension|attach|pragma|insert|update|delete|drop|alter|truncate|grant|revoke)\b', re.I)


def _sin_literales(sql):
    return _COMENTARIOS.sub(lambda m: ' ' if m.group(0).startswith(('--', '/*')) else "''", sql)


def validar_sql(sql):
    """Una sola sentencia que empiece con SELECT o WITH. (La sesión es de solo lectura de todos modos.)"""
    if not isinstance(sql, str) or not sql.strip():
        raise ErrorDocumento('Escribe la consulta SQL.')
    if len(sql) > 20000:
        raise ErrorDocumento('La consulta es demasiado larga.')
    limpio = _sin_literales(sql).strip().rstrip(';').strip()
    if ';' in limpio:
        raise ErrorDocumento('Escribe una sola sentencia por consulta (sin «;» en medio).')
    if not re.match(r'^(select|with)\b', limpio, re.I):
        raise ErrorDocumento('Solo se permiten consultas que empiecen con SELECT o WITH.')
    if _PROHIBIDAS.search(limpio):
        raise ErrorDocumento('La consulta usa una instrucción no permitida en un reporte.')
    return sql.strip().rstrip(';').rstrip()


def parametros_de(sql):
    """Nombres de los `:parametros` de una consulta, en orden de aparición."""
    nombres = []
    for coincidencia in _FICHAS_SQL.finditer(sql):
        nombre = coincidencia.group(1) or coincidencia.group(2)  # $P{X} como en Jasper, o :X
        if nombre and nombre not in nombres:
            nombres.append(nombre)
    return nombres


def _valor_parametro(nombre, especificacion):
    tipo, valor = 'texto', especificacion
    if isinstance(especificacion, dict):
        tipo, valor = especificacion.get('tipo', 'texto'), especificacion.get('valor', '')
    if valor is None:
        return None
    valor = str(valor)
    try:
        if tipo == 'numero':
            numero = decimal.Decimal(valor.strip().replace(',', ''))
            return int(numero) if numero == numero.to_integral_value() else numero
        if tipo == 'fecha':
            return datetime.date.fromisoformat(valor.strip())
    except (decimal.InvalidOperation, ValueError):
        raise ErrorDocumento(f'El parámetro :{nombre} no es {"un número" if tipo == "numero" else "una fecha AAAA-MM-DD"}.') from None
    return valor


def _preparar(perfil, sql, parametros):
    """La sentencia con el estilo de parámetros del motor y los valores en el orden que pide."""
    parametros = parametros if isinstance(parametros, dict) else {}
    sqlite = perfil['motor'] == 'sqlite'
    valores = {}
    pedazos, desde = [], 0
    for ficha in _FICHAS_SQL.finditer(sql):
        pedazos.append(sql[desde:ficha.start()] if sqlite else sql[desde:ficha.start()].replace('%', '%%'))
        texto = ficha.group(0)
        nombre = ficha.group(1) or ficha.group(2)
        if nombre:
            if nombre not in parametros:
                raise ErrorDocumento(f'Falta el valor del parámetro :{nombre}.')
            valores[nombre] = _valor_parametro(nombre, parametros[nombre])
            pedazos.append(f':{nombre}' if sqlite else f'%({nombre})s')
        else:
            pedazos.append(texto if sqlite else texto.replace('%', '%%'))
        desde = ficha.end()
    pedazos.append(sql[desde:] if sqlite else sql[desde:].replace('%', '%%'))
    return ''.join(pedazos), valores


def _ejecutar_sql(cursor, perfil, consulta, parametros, maximo=None):
    """(columnas, filas como listas, truncado) de una consulta ya validada."""
    maximo = _MAXIMO_SQL if maximo is None else maximo
    sentencia, valores = _preparar(perfil, validar_sql(consulta), parametros)
    cursor.execute(sentencia, valores)
    if cursor.description is None:
        raise ErrorDocumento('La consulta no devolvió columnas.')
    columnas, vistas = [], {}
    for descripcion in cursor.description:
        nombre = str(descripcion[0])
        vistas[nombre] = vistas.get(nombre, 0) + 1
        columnas.append(nombre if vistas[nombre] == 1 else f'{nombre}_{vistas[nombre]}')
    filas = [list(f) for f in cursor.fetchmany(maximo + 1)]
    truncado = len(filas) > maximo
    return columnas, filas[:maximo], truncado


def _sin_binarios(columnas, fila):
    for columna, valor in zip(columnas, fila):
        if isinstance(valor, (bytes, bytearray, memoryview)):
            raise ErrorDocumento(f'La columna «{columna}» es binaria: déjala fuera de la consulta.')


def _datos_de_consultas(cursor, perfil, fuente):
    consultas = fuente.get('consultas')
    if not isinstance(consultas, list) or not 1 <= len(consultas) <= _MAXIMO_CONSULTAS:
        raise ErrorDocumento(f'Define entre 1 y {_MAXIMO_CONSULTAS} consultas.')
    datos = {}
    for posicion, consulta in enumerate(consultas, 1):
        if not isinstance(consulta, dict):
            raise ErrorDocumento('Consulta no válida.')
        donde = f'Consulta {posicion}'
        try:
            columnas, filas, truncado = _ejecutar_sql(cursor, perfil, consulta.get('sql'), fuente.get('parametros'))
        except ErrorDocumento as exc:
            raise ErrorDocumento(f'{donde}: {exc}') from None
        except _ERRORES_BD as exc:
            raise ErrorDocumento(f'{donde}: {_detalle(exc)}') from None
        if truncado:
            raise ErrorDocumento(f'{donde} devuelve más de {_MAXIMO_SQL} filas: agrega un filtro o un LIMIT.')
        registros = []
        for fila in filas:
            _sin_binarios(columnas, fila)
            registros.append(dict(zip(columnas, fila)))
        destino = str(consulta.get('lista') or '').strip()
        if destino:
            _asignar(datos, destino, registros)
        elif len(registros) == 1:
            for clave, valor in registros[0].items():
                if clave in datos:
                    raise ErrorDocumento(f'{donde}: la columna «{clave}» ya viene de otra consulta; usa un alias.')
                datos[clave] = valor
        elif not registros:
            raise ErrorDocumento(f'{donde}: no devolvió filas. Revisa los parámetros.')
        else:
            raise ErrorDocumento(f'{donde} devuelve {len(registros)} filas: indica una lista de destino (por ejemplo items).')
    declarados = fuente.get('parametros')
    if isinstance(declarados, dict) and declarados and 'parametros' not in datos:
        # Como $P{…} de Jasper: los valores de los parámetros también se pueden usar en la plantilla (parametros.NOMBRE).
        datos['parametros'] = {nombre: _valor_parametro(nombre, valor) for nombre, valor in declarados.items()
                               if isinstance(nombre, str)}
    return datos


def _vista_consulta(cursor, perfil, fuente):
    consultas = fuente.get('consultas')
    if not isinstance(consultas, list) or len(consultas) != 1 or not isinstance(consultas[0], dict):
        raise ErrorDocumento('Elige una consulta.')
    try:
        columnas, filas, truncado = _ejecutar_sql(
            cursor, perfil, consultas[0].get('sql'), fuente.get('parametros'), maximo=_VISTA_PREVIA)
    except _ERRORES_BD as exc:
        raise ErrorDocumento(_detalle(exc)) from None
    for fila in filas:
        _sin_binarios(columnas, fila)
    return {'columnas': columnas, 'filas': filas, 'truncado': truncado}


# ── Punto de entrada ───────────────────────────────────────────────────

def probar(fuente):
    """Abre la conexión y devuelve un resumen; sirve para el botón «Probar»."""
    perfil = _perfil(fuente)
    with _conexion(perfil) as cursor:
        tablas = _tablas(cursor, perfil)
    return {'ok': True, 'motor': MOTORES[perfil['motor']], 'tablas': len(tablas)}


def consultar(codigo, fuente, accion='datos', fuentes=None):
    if not isinstance(fuente, dict) or not (isinstance(fuente.get('conexion'), str) or isinstance(fuente.get('perfil'), dict)
                                            or '_perfil' in fuente):
        raise ErrorDocumento('Elige una conexión.')
    if fuente.get('conexion') == 'empresa':
        if fuentes is None or fuentes.descripcion(codigo) is None:
            raise ErrorDocumento('Esta plantilla no tiene una fuente de datos del negocio.')
        if accion == 'listar':
            return fuentes.listar(codigo, fuente.get('buscar', ''))
        datos = fuentes.obtener(codigo, fuente)
    else:
        perfil = _perfil(fuente)
        with _conexion(perfil) as cursor:
            try:
                if accion == 'tablas':
                    return _tablas(cursor, perfil)
                if accion == 'columnas':
                    return _columnas(cursor, perfil, fuente.get('tabla'))
                if accion == 'esquema':
                    return _esquema(cursor, perfil)
                if accion == 'consulta':
                    return json.loads(json.dumps(_vista_consulta(cursor, perfil, fuente), cls=CodificadorJson))
                if fuente.get('modo') == 'sql' or 'consultas' in fuente:
                    datos = _datos_de_consultas(cursor, perfil, fuente)
                else:
                    datos = _consulta(cursor, perfil, fuente)
            except _ERRORES_BD as exc:
                raise ErrorDocumento(f'No se pudo leer la base: {_detalle(exc)}') from None
    try:
        texto = json.dumps(datos, cls=CodificadorJson, allow_nan=False)
    except (ValueError, TypeError):
        raise ErrorDocumento('El resultado contiene un tipo de dato incompatible con JSON.') from None
    if len(texto) > 12 * 1024 * 1024:
        raise ErrorDocumento('El resultado supera 12 MB. Reduce las columnas o filtra los registros.')
    return json.loads(texto)
