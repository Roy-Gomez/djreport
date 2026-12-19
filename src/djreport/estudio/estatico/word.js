'use strict';
const buscar = id => document.getElementById(id);
const panel = document.querySelector('main');
const parametros = new URLSearchParams(location.search);
const codigo = parametros.get('codigo');
buscar('nombre').textContent = parametros.get('nombre');
const url = codigo ? '/api/plantilla-word?codigo=' + encodeURIComponent(codigo) : location.hash.slice(1);

async function iniciar() {
  if (!window.JSZip || !window.docx) throw new Error('Falta instalar las dependencias de frontend para el visor Word.');
  if (!codigo && !url.startsWith('blob:' + location.origin + '/')) throw new Error('Documento no disponible.');
  const respuesta = await fetch(url, {headers:{'X-Estudio-Documentos':'1'}});
  if (!respuesta.ok) throw new Error('No se pudo abrir el archivo Word.');
  const contenedor = buscar('hojas');
  await docx.renderAsync(await respuesta.arrayBuffer(), contenedor, null, {
    renderHeaders:true, renderFooters:true, renderAltChunks:false,
    breakPages:true, ignoreLastRenderedPageBreak:false, experimental:true,
  });
  await Promise.all(Array.from(contenedor.querySelectorAll('img'), img => img.decode().catch(() => {})));
  posicionarDibujos(contenedor);
  const hojas = Array.from(contenedor.querySelectorAll('section.docx'));
  if (!hojas.length) throw new Error('Word no contiene páginas visibles.');
  buscar('mensaje').hidden = true;
  const ancho = Math.max(...hojas.map(hoja => hoja.offsetWidth));
  let escala = 1, automatico = true;
  const actualizar = () => {
    if (automatico) escala = Math.min(1, Math.max(.2,(panel.clientWidth-24)/ancho));
    contenedor.style.zoom = escala;
    buscar('zoom').textContent = Math.round(escala*100) + ' %';
    const actual = hojas.findIndex(h => h.getBoundingClientRect().bottom > 55);
    buscar('pagina').textContent = 'Página ' + (actual < 0 ? hojas.length : actual+1) + ' de ' + hojas.length;
  };
  function ampliar(valor) {
    automatico = valor === null;
    escala = Math.max(.2,Math.min(2,valor));
    actualizar();
  }
  buscar('ajustar').onclick = () => ampliar(null);
  buscar('zoom').onclick = () => ampliar(1);
  buscar('menos').onclick = () => ampliar(escala-.1);
  buscar('mas').onclick = () => ampliar(escala+.1);
  new ResizeObserver(actualizar).observe(panel);
  panel.onscroll = actualizar;
  actualizar();
}
iniciar().catch(error => { buscar('mensaje').textContent = error.message; });

// Word mide los dibujos flotantes desde el párrafo o la columna. Un bloque
// inline de ancho cero heredaría también el centrado del texto.
function posicionarDibujos(contenedor) {
  const grupos = new Map();
  for (const imagen of contenedor.querySelectorAll('img')) {
    const marco = imagen.parentElement;
    const parrafo = marco.closest('p');
    if (!parrafo || marco.style.width !== '0px' || marco.style.height !== '0px') continue;
    if (!grupos.has(parrafo)) grupos.set(parrafo, []);
    grupos.get(parrafo).push(marco);
  }
  for (const [parrafo, marcos] of grupos) {
    parrafo.style.position = 'relative';
    let alto = 0, ancho = 0;
    for (const marco of marcos) {
      marco.style.position = 'absolute';
      const imagen = marco.querySelector('img');
      alto = Math.max(alto, marco.offsetTop + imagen.offsetHeight);
      ancho = Math.max(ancho, imagen.offsetWidth);
    }
    if (parrafo.closest('td') && marcos.length > 1) {
      // Reserva a las fotos su columna, sin desplazar el texto a la fila siguiente.
      Object.assign(parrafo.style, {float:'right',width:ancho+'px',height:alto+'px'});
      for (const marco of marcos) marco.style.left = '0';
    } else if (parrafo.closest('header')) {
      parrafo.style.minHeight = alto + 'px';
    }
  }
}
