"""Fuentes de DJreport. El navegador elige campos y valores, nunca envía SQL."""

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

_NOMBRE = re.compile(r'^[a-zA-Z_][a-zA-Z_0-9]{0,62}$')
_MAXIMO = 200


def _perfiles():
    ruta = Path(os.environ.get('DJREPORT_CONEXIONES', Path.home() / '.djreport/conexiones.json'))
    if not ruta.exists():
        return {}
    try:
        perfiles = json.loads(ruta.read_text(encoding='utf-8-sig'))
        if not isinstance(perfiles, dict):
            raise ValueError
        for nombre, perfil in perfiles.items():
            if (not isinstance(perfil, dict) or perfil.get('motor') not in ('postgresql', 'sqlite')
                    or not nombre or nombre in ('empresa', 'postgresql')):
                raise ValueError
        return perfiles
    except (ValueError, OSError):
        raise ErrorDocumento('Revisa el formato de conexiones.json de DJreport.') from None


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
        'perfiles': [{'nombre': k, 'motor': v['motor']} for k, v in _perfiles().items()],
    }


def _perfil(fuente):
    nombre = fuente.get('conexion')
    if nombre == 'postgresql':
        # El formulario solo conecta al servidor de este equipo. Las conexiones
        # remotas se habilitan expresamente desde el archivo local del operador.
        return {
            'motor': 'postgresql', 'host': '127.0.0.1',
            'puerto': fuente.get('puerto'), 'base': fuente.get('base'),
            'usuario': fuente.get('usuario'), 'clave': fuente.get('clave'),
            'esquema': fuente.get('esquema') or 'public',
        }
    perfil = _perfiles().get(nombre)
    if not perfil:
        raise ErrorDocumento('La conexión elegida no está configurada.')
    return perfil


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
            local = host in ('localhost', '127.0.0.1', '::1')
            clave = perfil.get('clave') or os.environ.get(perfil.get('clave_env', ''))
            if not perfil.get('base') or not perfil.get('usuario') or not clave:
                raise ErrorDocumento('Indica la base, el usuario y la contraseña de lectura.')
            if psycopg2 is None:
                raise ErrorDocumento('Falta psycopg2: instala `djreport[postgres]` para conectar a PostgreSQL.')
            with closing(psycopg2.connect(
                host=host, port=int(perfil.get('puerto') or 5432),
                dbname=perfil['base'], user=perfil['usuario'], password=clave,
                sslmode='prefer' if local else 'verify-full', connect_timeout=5,
                options='-c statement_timeout=8000 -c lock_timeout=2000 -c search_path=pg_catalog',
            )) as base:
                base.set_session(readonly=True)
                with base.cursor() as cursor:
                    yield cursor
    except (*(() if psycopg2 is None else (psycopg2.Error,)),
            sqlite3.Error, OSError, KeyError, TypeError, ValueError, OverflowError):
        raise ErrorDocumento(
            'No se pudo leer la base. Comprueba la conexión, los permisos, el esquema y el filtro.'
        ) from None


def _identificador(nombre):
    if not isinstance(nombre, str) or not _NOMBRE.fullmatch(nombre):
        raise ErrorDocumento('Nombre de tabla o columna no válido.')
    return '"' + nombre + '"'


def _tablas(cursor, perfil):
    if perfil['motor'] == 'sqlite':
        cursor.execute("SELECT name FROM sqlite_schema WHERE type IN ('table','view') "
                       "AND name NOT LIKE 'sqlite_%' ORDER BY name")
    else:
        esquema = perfil.get('esquema', 'public')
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
                       (perfil.get('esquema', 'public'), tabla))
    return [nombre for nombre, in cursor if _NOMBRE.fullmatch(nombre)]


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
    sqlite = perfil['motor'] == 'sqlite'
    origen = _identificador(tabla)
    if not sqlite:
        origen = _identificador(perfil.get('esquema', 'public')) + '.' + origen
    sentencia = 'SELECT ' + ', '.join(map(_identificador, campos)) + ' FROM ' + origen
    parametros = []
    filtro = fuente.get('filtro')
    if filtro:
        if filtro not in disponibles:
            raise ErrorDocumento('Columna de filtro no disponible.')
        sentencia += ' WHERE ' + _identificador(filtro) + (' = ?' if sqlite else ' = %s')
        parametros.append(fuente.get('valor', ''))
    orden = fuente.get('orden')
    if orden:
        if orden not in disponibles:
            raise ErrorDocumento('Columna de orden no disponible.')
        sentencia += ' ORDER BY ' + _identificador(orden)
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


def consultar(codigo, fuente, accion='datos', fuentes=None):
    if not isinstance(fuente, dict) or not isinstance(fuente.get('conexion'), str):
        raise ErrorDocumento('Elige una conexión.')
    if fuente['conexion'] == 'empresa':
        if fuentes is None or fuentes.descripcion(codigo) is None:
            raise ErrorDocumento('Esta plantilla no tiene una fuente de datos del negocio.')
        if accion == 'listar':
            return fuentes.listar(codigo, fuente.get('buscar', ''))
        datos = fuentes.obtener(codigo, fuente)
    else:
        perfil = _perfil(fuente)
        with _conexion(perfil) as cursor:
            if accion == 'tablas':
                return _tablas(cursor, perfil)
            if accion == 'columnas':
                return _columnas(cursor, perfil, fuente.get('tabla'))
            datos = _consulta(cursor, perfil, fuente)
    try:
        texto = json.dumps(datos, cls=CodificadorJson, allow_nan=False)
    except (ValueError, TypeError):
        raise ErrorDocumento('El resultado contiene un tipo de dato incompatible con JSON.') from None
    if len(texto) > 12 * 1024 * 1024:
        raise ErrorDocumento('El resultado supera 12 MB. Reduce las columnas o filtra los registros.')
    return json.loads(texto)
