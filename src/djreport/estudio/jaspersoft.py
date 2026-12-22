"""Importa las conexiones JDBC (Data Adapters) de Jaspersoft Studio.

Se traen nombre, motor, servidor, puerto, base y usuario. La contraseña no se
copia: si Jaspersoft Studio la tiene guardada, se lee de su adaptador al conectar.
"""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from ..errores import ErrorDocumento
from . import conexiones

_MOTORES = {'postgresql': 'postgresql', 'mysql': 'mysql', 'mariadb': 'mysql'}


def _archivos(carpeta):
    internos = carpeta / '.metadata/.plugins/com.jaspersoft.studio/dataAdapters'
    yield from sorted(internos.glob('*'))
    # Adaptadores guardados dentro de un proyecto (o la carpeta del proyecto misma).
    for patron in ('*.jrdax', '*.xml', '*/*.jrdax', '*/*.xml'):
        yield from sorted(carpeta.glob(patron))


def _perfil_de(url, usuario):
    """El perfil de DJreport de una URL JDBC, o None si el motor no está soportado."""
    if url.startswith('jdbc:sqlite:'):
        return {'motor': 'sqlite', 'archivo': url[len('jdbc:sqlite:'):]}
    coincidencia = re.match(r'jdbc:(postgresql|mysql|mariadb):(//.*)$', url)
    if not coincidencia:
        return None
    motor = _MOTORES[coincidencia.group(1)]
    partes = urlsplit(coincidencia.group(2))
    perfil = {'motor': motor, 'host': partes.hostname or '127.0.0.1', 'puerto': partes.port,
              'base': unquote(partes.path.lstrip('/')), 'usuario': usuario}
    esquema = re.search(r'(?:^|&)currentSchema=([^&,]+)', partes.query)
    if esquema:
        perfil['esquema'] = unquote(esquema.group(1))
    return perfil


def _workspace(carpeta=None):
    return Path(carpeta or os.environ.get('DJREPORT_JASPER_WORKSPACE') or Path.home() / 'JaspersoftWorkspace').expanduser()


def _adaptadores(carpeta):
    """(nombre, url, raíz XML) de cada adaptador JDBC del workspace."""
    for archivo in _archivos(carpeta):
        try:
            raiz = ElementTree.parse(archivo).getroot()
        except (ElementTree.ParseError, OSError):
            continue
        nombre = (raiz.findtext('name') or '').strip()
        url = (raiz.findtext('url') or '').strip()
        if 'DataAdapter' in raiz.tag and nombre and url.startswith('jdbc:'):
            yield nombre, url, raiz


def clave_de(nombre, perfil):
    """La contraseña que Jaspersoft Studio guarda para esta conexión, o ''.

    Solo si el adaptador apunta exactamente al mismo servidor, puerto, base y
    usuario: así no se envía una contraseña a un destino distinto del suyo.
    """
    campos = ('motor', 'host', 'puerto', 'base', 'usuario')
    for otro, url, raiz in _adaptadores(_workspace()):
        if otro != nombre:
            continue
        adaptador = _perfil_de(url, (raiz.findtext('username') or '').strip()) or {}
        adaptador['puerto'] = adaptador.get('puerto') or (5432 if adaptador.get('motor') == 'postgresql' else 3306)
        if all(str(adaptador.get(c)) == str(perfil.get(c)) for c in campos):
            return raiz.findtext('password') or ''
    return ''


def importar(carpeta=None):
    """Crea en DJreport las conexiones de un workspace de Jaspersoft Studio.

    Devuelve `{'importadas': [...], 'omitidas': [{'nombre', 'motivo'}]}`. Las que
    ya existen con el mismo nombre no se tocan.
    """
    carpeta = _workspace(carpeta)
    if not carpeta.is_dir():
        raise ErrorDocumento(f'No existe el workspace de Jaspersoft Studio: {carpeta}')
    existentes = set(conexiones.nombres())
    importadas, omitidas, vistas = [], [], set()
    for nombre, url, raiz in _adaptadores(carpeta):
        if nombre in vistas:
            continue
        vistas.add(nombre)
        perfil = _perfil_de(url, (raiz.findtext('username') or '').strip())
        if nombre in existentes:
            omitidas.append({'nombre': nombre, 'motivo': 'ya existe'})
        elif perfil is None:
            omitidas.append({'nombre': nombre, 'motivo': 'motor no soportado'})
        else:
            try:
                conexiones.guardar_perfil({'nombre': nombre, **perfil})
                importadas.append(nombre)
            except ErrorDocumento as exc:
                omitidas.append({'nombre': nombre, 'motivo': str(exc)})
    if not vistas:
        raise ErrorDocumento(f'No hay conexiones JDBC en {carpeta}')
    return {'importadas': importadas, 'omitidas': omitidas}
