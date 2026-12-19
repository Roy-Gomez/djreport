'use strict';

const $ = id => document.getElementById(id);
const panel = document.querySelector('main');
const libro = window.ExcelJS && new ExcelJS.Workbook();
const nombre = new URLSearchParams(location.search).get('nombre') || 'Libro.xlsx';
$('nombre').textContent = nombre;
let hoja, tabla, seleccion, edicion = false, mostrarFormulas = false, zoom = 1;
const historial = [];
const resultados = new Map();
const formatoNumero = new Map();
const color = (valor, defecto) => /^[a-f\d]{8}$/i.test(valor?.argb) ? '#' + valor.argb.slice(2) : defecto;

// Las expresiones del cuadro de costeo se reconocen por su estructura.
// Nunca se interpreta texto del libro como código JavaScript.
function calcular(celda) {
  if (!celda.formula) return celda.value;
  if (resultados.has(celda.address)) return resultados.get(celda.address);
  resultados.set(celda.address, '#REF!');
  const formula = celda.formula.replaceAll('$','').toUpperCase();
  const valor = referencia => calcular(hoja.getCell(referencia));
  const vacio = v => v == null || v === '';
  let resultado = celda.result ?? '#N/D';
  const operacion = /^IF\((?:OR\(([A-Z]+\d+)="",([A-Z]+\d+)=""\)|([A-Z]+\d+)=""),"",([A-Z]+\d+)([+*])([A-Z]+\d+)\)$/.exec(formula);
  const total = /^IF\(OR\(COUNT\(([A-Z]+)(\d+):\1(\d+)\)=0,([A-Z]+\d+)=""\),"",ROUNDUP\(SUM\(([A-Z]+)(\d+):\5(\d+)\)\*\(1\+([A-Z]+\d+)\),-1\)\)$/.exec(formula);
  if (operacion) {
    const [,primera,segunda,unica,a,signo,b] = operacion;
    if (vacio(valor(primera || unica)) || (segunda && vacio(valor(segunda)))) resultado = '';
    else {
      const x = Number(valor(a)), y = Number(valor(b));
      resultado = signo === '*' ? x*y : x+y;
    }
  } else if (total) {
    const [,columna,inicio,fin,cambio,soles,desde,hasta,utilidad] = total;
    const rango = (col, primero, ultimo) => {
      const lista = [];
      for (let i=+primero; i<=Math.min(+ultimo,hoja.rowCount); i++) {
        const dato = valor(col+i);
        if (typeof dato === 'number') lista.push(dato);
      }
      return lista;
    };
    if (vacio(valor(cambio)) || !rango(columna,inicio,fin).length) resultado = '';
    else {
      const suma = rango(soles,desde,hasta).reduce((a,b) => a+b,0);
      const importe = suma*(1+Number(valor(utilidad)));
      resultado = Math.sign(importe)*Math.ceil(Math.abs(importe)/10)*10;
    }
  } else if (/^SUM\([A-Z]+\d+:[A-Z]+\d+\)$/.test(formula)) {
    const [,col,inicio,fin] = /^SUM\(([A-Z]+)(\d+):\1(\d+)\)$/.exec(formula) || [];
    if (col) {
      resultado = 0;
      for (let i=+inicio;i<=Math.min(+fin,hoja.rowCount);i++) {
        const dato = valor(col+i);
        if (typeof dato === 'number') resultado += dato;
      }
    }
  }
  if (Number.isNaN(resultado)) resultado = '#¡VALOR!';
  resultados.set(celda.address,resultado);
  return resultado;
}

function texto(celda) {
  if (mostrarFormulas && celda.formula) return '=' + celda.formula;
  const valor = calcular(celda);
  if (valor == null) return '';
  if (typeof valor !== 'number') return typeof valor === 'object' ? celda.text : String(valor);
  const formato = celda.numFmt || 'General';
  if (formato === 'General') return String(valor);
  if (!formatoNumero.has(formato)) {
    const decimales = Math.min(15, formato.match(/\.(0+)/)?.[1].length || 0);
    formatoNumero.set(formato, new Intl.NumberFormat('en-US', {
      style:formato.includes('%') ? 'percent' : 'decimal', useGrouping:formato.includes(','),
      minimumFractionDigits:decimales, maximumFractionDigits:decimales,
    }));
  }
  return formatoNumero.get(formato).format(valor);
}

function pintar(td, celda) {
  const fuente = celda.font || {};
  const fondo = celda.fill;
  const alineacion = celda.alignment || {};
  td.style.backgroundColor = fondo?.pattern === 'solid' ? color(fondo.fgColor,'') : '';
  td.style.color = color(fuente.color,'');
  td.style.fontFamily = fuente.name || 'Calibri';
  td.style.fontSize = Math.round(fuente.size || 11) + 'pt';
  td.style.fontWeight = fuente.bold ? 'bold' : '';
  td.style.fontStyle = fuente.italic ? 'italic' : '';
  td.style.textDecoration = fuente.underline ? 'underline' : '';
  td.style.textAlign = alineacion.horizontal || (typeof celda.value === 'number' ? 'right' : 'left');
  td.style.verticalAlign = alineacion.vertical === 'center' ? 'middle' : alineacion.vertical || 'middle';
  for (const lado of ['right','bottom','top','left']) {
    const borde = celda.border?.[lado];
    if (!borde?.style) continue;
    const tinta = color(borde.color, '#808080');
    if (lado === 'left' || lado === 'top') {
      const vecino = lado === 'left' ? td.previousElementSibling : tabla.rows[td.parentNode.rowIndex-1]?.cells[td.cellIndex];
      if (vecino?.tagName === 'TD') vecino.style.setProperty('border-' + (lado === 'left' ? 'right' : 'bottom') + '-color',tinta);
    } else td.style.setProperty('border-'+lado+'-color',tinta);
  }
  const contenido = texto(celda);
  const extender = contenido && celda.col === 1 && !celda.border?.right?.style &&
    typeof celda.value === 'string' && !hoja.getCell(celda.row,2).value;
  td.classList.toggle('extender',!!extender);
  td.classList.toggle('ajustado',!extender && !!alineacion.wrapText && !celda.formula);
  td.firstChild.textContent = contenido;
}

function refrescar() {
  resultados.clear();
  for (const td of tabla.querySelectorAll('td[data-celda]')) pintar(td,hoja.getCell(td.dataset.celda));
  seleccionar(seleccion);
  $('deshacer').disabled = !historial.length;
}

function seleccionar(td, desplazar=false) {
  if (!td?.dataset.celda) return;
  for (const n of tabla.querySelectorAll('.seleccion')) n.classList.remove('seleccion');
  seleccion = td;
  const celda = hoja.getCell(td.dataset.celda);
  td.classList.add('seleccion');
  td.parentElement.cells[0].classList.add('seleccion');
  tabla.rows[0].cells[celda.col].classList.add('seleccion');
  $('direccion').value = celda.address;
  $('valor').value = celda.formula ? '=' + celda.formula : celda.text;
  $('valor').readOnly = !edicion || !!celda.formula;
  $('fuente').textContent = celda.font?.name || 'Calibri';
  $('puntos').textContent = Math.round(celda.font?.size || 11);
  $('formato').textContent = celda.numFmt || 'General';
  for (const boton of document.querySelectorAll('[data-estilo]')) {
    boton.classList.toggle('marcado', !!celda.font?.[boton.dataset.estilo]);
  }
  if (desplazar) td.scrollIntoView({block:'nearest',inline:'nearest'});
}

function abrirHoja(actual) {
  hoja = actual;
  resultados.clear();
  historial.length = 0;
  $('deshacer').disabled = true;
  tabla = document.createElement('table');
  const ultimaColumna = hoja.columnCount;
  const ultimaFila = hoja.rowCount;
  const columnas = Math.max(16,ultimaColumna);
  const filas = Math.max(60,ultimaFila);
  const grupo = document.createElement('colgroup');
  const cabecera = tabla.createTHead().insertRow();
  let ancho = 0;
  for (let c=0;c<=columnas;c++) {
    const columna = c && hoja.getColumn(c);
    const pixeles = c ? Math.round((columna.width || 10)*7) : 42;
    ancho += pixeles;
    const col = document.createElement('col');
    col.style.width = pixeles+'px';
    grupo.append(col);
    const th = document.createElement('th');
    th.textContent = c ? columna.letter : '◢';
    cabecera.append(th);
  }
  tabla.prepend(grupo);
  tabla.style.width = ancho+'px';
  tabla.style.zoom = zoom;
  const cuerpo = tabla.createTBody();
  const combinadas = new Map();
  for (const rango of hoja.model.merges) {
    const [inicio,fin] = rango.split(':').map(a => hoja.getCell(a));
    combinadas.set(inicio.address,[fin.col-inicio.col+1,fin.row-inicio.row+1]);
  }
  for (let f=1;f<=filas;f++) {
    const fila = cuerpo.insertRow();
    const alto = hoja.getRow(f).height;
    fila.style.height = (alto ? Math.round(alto*4/3) : 21)+'px';
    const primera = hoja.getCell(f,1);
    if (primera.font?.bold && primera.fill?.pattern === 'solid' && primera.alignment?.wrapText) {
      fila.style.height = Math.max(44,alto*4/3 || 0)+'px';
    }
    const numero = document.createElement('th');
    numero.textContent = f;
    fila.append(numero);
    for (let c=1;c<=columnas;c++) {
      const celda = hoja.getCell(f,c);
      if (celda.isMerged && celda.master !== celda) continue;
      const td = fila.insertCell();
      td.dataset.celda = celda.address;
      td.append(document.createElement('div'));
      const rango = combinadas.get(celda.address);
      if (rango) [td.colSpan,td.rowSpan] = rango;
      pintar(td,celda);
    }
  }
  panel.replaceChildren(tabla);
  panel.scrollTo(0,0);
  seleccionar(ultimaColumna >= 3 && ultimaFila >= 3 && !hoja.getCell('C3').value
    ? tabla.querySelector('[data-celda="C3"]') || cuerpo.rows[0].cells[1] : cuerpo.rows[0].cells[1]);
  tabla.onclick = evento => seleccionar(evento.target.closest('td'));
  tabla.ondblclick = () => { if (!$('valor').readOnly) $('valor').select(); };
  $('hojas').replaceChildren();
  libro.eachSheet(h => {
    const boton = document.createElement('button');
    boton.textContent = h.name;
    boton.classList.toggle('activo',h === hoja);
    boton.onclick = () => abrirHoja(h);
    $('hojas').append(boton);
  });
}

function ir(direccion) {
  if (!/^[A-Z]+\d+$/.test(direccion)) return;
  const destino = tabla.querySelector('[data-celda="'+direccion+'"]');
  if (destino) seleccionar(destino,true);
  else $('estado').textContent = 'Celda fuera de la vista';
}
$('direccion').onkeydown = e => {
  if (e.key === 'Enter') { ir(e.target.value.trim().toUpperCase()); panel.focus(); }
};
panel.onkeydown = evento => {
  const celda = hoja.getCell(seleccion.dataset.celda);
  const paso = {ArrowLeft:[0,-1],ArrowRight:[0,1],ArrowUp:[-1,0],ArrowDown:[1,0],Enter:[1,0]}[evento.key];
  if (paso) {
    evento.preventDefault();
    const fila = Math.max(1,celda.row+paso[0]), col = Math.max(1,celda.col+paso[1]);
    if (fila < tabla.rows.length && col < tabla.rows[0].cells.length) ir(hoja.getCell(fila,col).address);
  } else if (evento.ctrlKey && evento.key === 'c') $('copiar').click();
  else if (!$('valor').readOnly && /^\d$/.test(evento.key)) {
    evento.preventDefault();
    $('valor').focus();
    $('valor').value = evento.key;
  }
};
$('copiar').onclick = async () => {
  try { await navigator.clipboard.writeText(seleccion.textContent); $('estado').textContent = 'Celda copiada'; }
  catch { $('valor').select(); }
};
$('buscar').onsubmit = e => {
  e.preventDefault();
  const consulta = $('consulta').value.trim().toLowerCase();
  if (!consulta) return $('consulta').focus();
  const celdas = Array.from(tabla.querySelectorAll('td'));
  const actual = celdas.indexOf(seleccion);
  const destino = celdas.slice(actual+1).concat(celdas.slice(0,actual+1)).find(td => td.textContent.toLowerCase().includes(consulta));
  if (destino) seleccionar(destino,true);
  $('estado').textContent = destino ? 'Encontrado en '+destino.dataset.celda : 'Sin coincidencias';
};
for (const boton of document.querySelectorAll('[data-panel]')) {
  boton.onclick = () => {
    for (const opcion of document.querySelectorAll('[data-panel]')) {
      $(opcion.dataset.panel).hidden = boton !== opcion;
      opcion.classList.toggle('activo',opcion === boton);
    }
  };
}
$('siguiente').onclick = () => $('buscar').requestSubmit();
$('inicio-datos').onclick = () => ir('A1');
$('fin-datos').onclick = () => ir(Array.from(tabla.querySelectorAll('td')).reverse().find(td => td.textContent)?.dataset.celda || 'A1');
$('recalcular').onclick = refrescar;
$('ver-formulas').onclick = () => {
  mostrarFormulas = !mostrarFormulas;
  $('ver-formulas').textContent = mostrarFormulas ? 'Mostrar resultados' : 'Mostrar fórmulas';
  refrescar();
};
$('lineas').onclick = () => tabla.classList.toggle('sin-lineas');
$('ampliar').onclick = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
function escala(valor) {
  zoom = Math.min(2,Math.max(.25,valor));
  tabla.style.zoom = zoom;
  $('zoom').textContent = Math.round(zoom*100)+' %';
}
$('mas').onclick = () => escala(zoom+.1);
$('menos').onclick = () => escala(zoom-.1);
$('zoom').onclick = $('restablecer').onclick = () => escala(1);
$('ajustar').onclick = () => escala((panel.clientWidth-4)/(tabla.rows[0].cells[hoja.actualColumnCount].offsetLeft+tabla.rows[0].cells[hoja.actualColumnCount].offsetWidth));

function cambiar(aplicar) {
  if (!edicion) return;
  const celda = hoja.getCell(seleccion.dataset.celda);
  historial.push({celda,valor:celda.value,estilo:celda.style});
  celda.style = {...celda.style};
  aplicar(celda);
  refrescar();
}
$('valor').onchange = () => {
  if ($('valor').readOnly) return;
  const texto = $('valor').value.trim();
  cambiar(c => {
    c.value = !texto ? null : /^-?\d+([.,]\d+)?%?$/.test(texto)
      ? parseFloat(texto.replace(',','.'))/(texto.endsWith('%') ? 100 : 1) : texto;
  });
};
$('valor').onkeydown = e => {
  if (e.key === 'Enter') panel.focus();
  if (e.key === 'Escape') { seleccionar(seleccion); panel.focus(); }
};
$('deshacer').onclick = () => {
  const anterior = historial.pop();
  if (!anterior) return;
  anterior.celda.value = anterior.valor;
  anterior.celda.style = anterior.estilo;
  refrescar();
};
for (const boton of document.querySelectorAll('[data-estilo]')) {
  const estilo = boton.dataset.estilo;
  boton.onclick = () => cambiar(c => { c.font = {...c.font,[estilo]:!c.font?.[estilo]}; });
}
$('porcentaje').onclick = () => cambiar(c => c.numFmt = '0%');
$('decimales').onclick = () => cambiar(c => c.numFmt = '#,##0.00');
function descargar(url,archivo) {
  const enlace = document.createElement('a');
  enlace.href = url;
  enlace.download = archivo;
  enlace.click();
}
$('archivo').onclick = () => descargar(location.hash.slice(1),nombre);
$('archivo').title = 'Descargar el archivo original';
$('editar').onclick = async () => {
  if (!edicion) {
    edicion = true;
    $('editar').textContent = 'Descargar copia';
    $('estado').textContent = 'Copia local · Edita valores en la barra y descarga antes de volver a ejecutar';
    for (const boton of document.querySelectorAll('[data-estilo],#porcentaje,#decimales')) boton.disabled = false;
    seleccionar(seleccion);
    return;
  }
  libro.calcProperties.fullCalcOnLoad = true;
  const url = URL.createObjectURL(new Blob([await libro.xlsx.writeBuffer()]));
  descargar(url,'Copia - '+nombre);
  setTimeout(() => URL.revokeObjectURL(url),60000);
};

async function iniciar() {
  if (!libro) throw new Error('Instala las dependencias de frontend para activar ExcelJS.');
  const url = location.hash.slice(1);
  if (!url.startsWith('blob:'+location.origin+'/')) throw new Error('Libro no disponible.');
  const respuesta = await fetch(url);
  await libro.xlsx.load(await respuesta.arrayBuffer());
  abrirHoja(libro.worksheets[0]);
}
iniciar().catch(error => { panel.textContent = error.message; });
