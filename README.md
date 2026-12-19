<p align="center"><img src="djreport.png" alt="DJreport" width="120"></p>

# DJreport

Motor de documentos en Python: genera **PDF, Word y Excel** a partir de plantillas
(Jinja2 o Handlebars), con un **estudio local** para diseñarlas viendo el resultado
al guardar. Es la alternativa a jsreport, pero se instala con `pip` y corre dentro
de tu proceso de Python, sin servidor Node ni licencia.

- **PDF**: HTML + CSS impresos con Chromium (Playwright). Pie con número de página.
- **Word**: plantilla `.docx` con marcas Handlebars.
- **Excel**: tabla HTML → `.xlsx` con fórmulas y estilos.
- **Estudio**: árbol de plantillas, editor, vista previa PDF/Word/Excel, datos de
  ejemplo, conexión a SQLite o PostgreSQL local para probar con datos reales.

## Instalar

Desde GitHub (no está en PyPI):

```powershell
pip install "djreport @ git+https://github.com/Roy-Gomez/djreport.git"
python -m playwright install chromium     # una vez; es el navegador que imprime los PDF
```

Sin `git` (por ejemplo en una imagen Docker `python:slim`), con el zip de una versión:

```powershell
pip install "https://github.com/Roy-Gomez/djreport/archive/refs/tags/v0.1.4.zip"
```

Opcional: `pip install "djreport[postgres] @ git+https://github.com/Roy-Gomez/djreport.git"` para
que el estudio conecte a PostgreSQL.

Para trabajar en el código del motor:

```powershell
git clone https://github.com/Roy-Gomez/djreport.git
cd djreport
pip install -e ".[pruebas]"
python -m playwright install chromium     # una vez
npm start                                 # levanta el estudio en http://127.0.0.1:5489 (equivale a `python -m djreport start`)
```

`npm start` no instala nada de Node: solo llama a `python -m djreport start`. Admite opciones, por ejemplo
`npm start -- --puerto 5490 --open` o `npm start -- --plantillas mis-plantillas`. Sin `--plantillas` (ni la variable
`DJREPORT_PLANTILLAS`) muestra las plantillas de ejemplo del paquete.

## Usar

### Estudio local

```powershell
djreport nueva mis-plantillas              # copia la plantilla de ejemplo
djreport start --plantillas mis-plantillas --open
```

Abre http://localhost:5489. Solo escucha en `127.0.0.1` y es una herramienta de
desarrollo: no se despliega. Si el puerto está ocupado, `--puerto 5490`.

Otros comandos:

```powershell
djreport plantillas                        # lista las plantillas y su receta
djreport generar ejemplo-motor -o salida.pdf          # con el ejemplo.json de la plantilla
djreport generar ejemplo-motor --datos datos.json     # con tus datos
```

### Desde Python

```python
import djreport

djreport.configurar(plantillas='mis-plantillas')   # o la variable DJREPORT_PLANTILLAS

documento = djreport.generar('ejemplo-motor', datos)
documento.contenido      # bytes
documento.mime           # 'application/pdf'
documento.nombre_archivo # 'Ejemplo P001-000123.pdf'

# HTML que ya tienes armado, sin plantilla:
pdf = djreport.generar_pdf_desde_html('<h1>Hola</h1>', 'hola.pdf')
```

En un `ViewSet` de Django:

```python
from django.http import HttpResponse
import djreport

def descargar(request, pk):
    documento = djreport.generar('factura-simple', datos_de(pk))
    return HttpResponse(documento.contenido, content_type=documento.mime)
```

## Plantillas

Una plantilla es una carpeta; el nombre de la carpeta es su código y su carpeta
padre es el área:

```
plantillas/
├─ _comun/                    fuentes, logos e includes compartidos (no es plantilla)
└─ FACTURA/
   └─ factura-simple/
      ├─ configuracion.json   receta, nombre del archivo, márgenes, pie…
      ├─ plantilla.html.j2    el contenido
      ├─ pie.html.j2          (opcional) pie con número de página
      └─ ejemplo.json         datos de muestra para el estudio y las pruebas
```

Mira [`src/djreport/plantillas/EJEMPLOS/ejemplo-motor`](src/djreport/plantillas/EJEMPLOS/ejemplo-motor)
y la documentación de `djreport/registro.py` y `djreport/recetas/pdf.py` (opciones de página).
Las plantillas Jinja2 corren en un entorno aislado con autoescape, y traen filtros de negocio
(`numero`, `moneda`, `en_letras`, fechas en zona de Lima…) en `djreport/filtros.py`.

## Datos del negocio en el estudio (para quien integra el motor)

`crear_servidor(puerto, raiz, fuentes=..., limpieza=...)` acepta un adaptador `fuentes`
con `descripcion(codigo)`, `listar(codigo, buscar)` y `obtener(codigo, opciones)` para mostrar
documentos reales de tu sistema en el selector del estudio, y un `limpieza` que se llama antes y
después de cada petición (en Django, `close_old_connections`). Los perfiles de conexión a bases
locales se leen de `~/.djreport/conexiones.json` o de `DJREPORT_CONEXIONES`.

## Pruebas

```powershell
pip install -e ".[pruebas]"
python -m unittest discover -s tests -t .
```

Las pruebas que imprimen PDF se saltan si Chromium no está instalado
(`python -m playwright install chromium`).

## Licencias

DJreport: MIT (ver [LICENSE](LICENSE)). El estudio incluye, sin modificar, `docx-preview`
(Apache-2.0), `JSZip` (MIT) y `ExcelJS` (MIT), y el script de Handlebars (MIT); sus licencias están en
[`estudio/estatico/lib/licencias`](src/djreport/estudio/estatico/lib/licencias).
