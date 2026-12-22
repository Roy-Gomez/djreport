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

## Diseñador visual (estilo Jasper) e importación de `.jrxml`

En el estudio, **＋ → Plantilla → «Diseñador visual · PDF»** abre un lienzo con bandas (título, encabezado de página,
columnas, grupo, detalle, resumen, pie), paleta de elementos (texto, campo, imagen, rectángulo, línea, página X de Y, QR,
código libre), pestañas **Diseño · Código · Vista previa** y, en la vista previa, parámetros de entrada, selector de datos
y consola. La fuente de verdad es `diseno.json`; el HTML/Jinja se genera.

**＋ → «Importar reporte de Jasper (.jrxml)…»** trae el diseño, la consulta SQL, los parámetros (`$P{X}` → `:X` y
`parametros.X`) y el nombre del adaptador de datos de un reporte de Jaspersoft Studio. No se importan subreportes,
tablas cruzadas, gráficos, variables `$V{…}` ni más de un grupo; las expresiones Java que no se pueden traducir quedan
como texto y se avisa. Las bases de datos (PostgreSQL, SQLite, MySQL con `pip install djreport[mysql]`) se configuran
en «Base de datos».

La pestaña **Consulta** muestra el SQL del reporte (con `$P{NOMBRE}` o `:NOMBRE`), sus parámetros, los campos que
devuelve y las filas. Los totales de una lista se calculan con `filas | suma('importe')`, `promedio`, `minimo` y `maximo`.

`djreport start` se reinicia solo y recarga la página cuando cambia el código de DJreport (`--sin-recarga` lo desactiva).
Los cambios en las plantillas se ven sin reiniciar.

## Word y Excel

Todo reporte PDF (visual o de código) se exporta además a Word y Excel: botones **Word** y **Excel** en la vista previa,
`generar(codigo, datos, formato='xlsx')`, `djreport generar guia-remision -o guia.docx` o, desde Java,
`generar(plantilla, parametros, "docx")`. El pie con número de página es propio del PDF y no se exporta.

## Reportes con datos de la base (Python, terminal y Java)

La conexión y las consultas se eligen en el estudio («Base de datos», marcando «Recordar», que crea `fuente.json`).
Las conexiones de Jaspersoft Studio se traen con **«Base de datos → Administrar → Traer de Jasper»** o
`djreport conexiones --importar-jasper`. La contraseña no se copia: si Jaspersoft la tiene guardada, DJreport la lee de
su adaptador al conectar (mismo servidor, base y usuario).

```python
documento = djreport.generar_desde_bd('guia-remision', {'ID_GUIA': 804})
```

```powershell
djreport generar guia-remision -p ID_GUIA=804 -o guia.pdf
```

Desde Java (11 o superior) se usa [`clientes/java/DJReport.java`](clientes/java/DJReport.java), con el estudio abierto:

```java
byte[] pdf = new DJReport().generar("guia-remision", Map.of("ID_GUIA", 804));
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
