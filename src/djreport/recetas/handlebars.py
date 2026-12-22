"""Ejecuta Handlebars en un worker de Chromium sin acceso a Node ni al disco."""

import base64
import re
from decimal import Decimal
from pathlib import Path

from .. import navegador
from ..errores import ErrorNavegador, ErrorPlantilla

_BIBLIOTECA = Path(__file__).with_name('handlebars-4.7.9.min.js').read_text(encoding='utf8')
_COMPILAR = r"""
onmessage = ({data: {fuentes, datos, helpers}}) => {
    try {
        const nombres = [...helpers.matchAll(/^\s*function\s+([\w$]+)\s*\(/gm)].map(m => m[1]);
        const funciones = new Function(helpers + '\nreturn {' + nombres.join(',') + '}')();
        Handlebars.registerHelper(funciones);
        const objetos = [];
        for (const nombre of ['docxTable', 'docxHtml', 'docxImage']) {
            Handlebars.registerHelper(nombre, ({hash}) => {
                objetos.push(hash);
                return 'MOTOR_OBJETO_' + (objetos.length - 1) + '_FIN';
            });
        }
        const textos = fuentes.map(f => Handlebars.compile(f)(datos));
        postMessage({textos, objetos});
    } catch (error) {
        postMessage({error: error.message, linea: error.hash?.loc?.first_line});
    }
};
"""
# Cada compilación usa un worker propio y lo desecha (los helpers de una
# plantilla no llegan a la siguiente). Para no esperar a que cargue la biblioteca,
# queda uno de repuesto ya creado en la pestaña, que se conserva entre documentos.
_INSTALAR = """programa => {
    const url = URL.createObjectURL(new Blob([programa], {type: 'text/javascript'}));
    window.crearCompilador = () => new Worker(url);
    window.repuesto = window.crearCompilador();
}"""
_EJECUTAR = """entrada => new Promise(resolve => {
    const worker = window.repuesto;
    window.repuesto = window.crearCompilador();
    const finalizar = resultado => {
        worker.terminate();
        clearTimeout(reloj);
        resolve(resultado);
    };
    const reloj = setTimeout(() => finalizar({error: 'Tiempo de helpers agotado'}), 10000);
    worker.onerror = e => finalizar({error: e.message});
    worker.onmessage = e => finalizar(e.data);
    worker.postMessage(entrada);
})"""


def _serializable(valor):
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, dict):
        return {k: _serializable(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_serializable(v) for v in valor]
    return valor


def _preparar(pagina):
    pagina.context.route('**/*', lambda ruta: ruta.abort())
    pagina.evaluate(_INSTALAR, _BIBLIOTECA + '\n' + _COMPILAR)


def compilar(plantilla, fuentes, datos, cambios):
    def ejecutar(pagina):
        return pagina.evaluate(_EJECUTAR, {
            'datos': _serializable(datos), 'fuentes': fuentes, 'helpers': leer(plantilla, 'helpers.js', cambios),
        })

    try:
        resultado = navegador.ejecutar(ejecutar, pestana='handlebars', preparar=_preparar, vaciar=False)
    except ErrorNavegador as exc:
        raise ErrorPlantilla(str(exc), codigo=plantilla.codigo) from exc
    if 'error' in resultado:
        raise ErrorPlantilla(resultado['error'], codigo=plantilla.codigo,
                             archivo=plantilla.archivo_principal, linea=resultado.get('linea'))
    return resultado['textos'], resultado['objetos']


def leer(plantilla, nombre, cambios):
    if cambios and nombre in cambios:
        return cambios[nombre]
    return (plantilla.carpeta / nombre).read_text(encoding='utf8')


def html(plantilla, datos, cambios):
    fuente = leer(plantilla, plantilla.archivo_principal, cambios)
    textos, _ = compilar(plantilla, [fuente], datos, cambios)

    def recurso(marca):
        nombre = marca[1]
        ruta = plantilla.carpeta / nombre
        tipos = {'.png': 'image/png', '.ttf': 'font/ttf', '.woff2': 'font/woff2',
                 '.jpg': 'image/jpeg', '.svg': 'image/svg+xml', '.woff': 'font/woff'}
        tipo = tipos.get(ruta.suffix.lower())
        if not tipo or not ruta.is_file() or ruta.is_symlink():
            raise ErrorPlantilla(f'Recurso no disponible: {nombre}', codigo=plantilla.codigo)
        valor = base64.b64encode(ruta.read_bytes()).decode('ascii')
        return f'data:{tipo};base64,{valor}'

    return re.sub(r'{#asset (?:/[\w.-]+/|/)(?:[\w.-]+/)*([\w.-]+) @encoding=dataURI}',
                  recurso, textos[0])
