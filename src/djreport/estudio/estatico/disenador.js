// Diseñador visual de DJreport: bandas y elementos arrastrables (como Jasper Studio),
// con pestañas Diseño · Código (lo que se genera) · Vista previa (el PDF real).
// El estado vive en el buffer de diseno.json: guardar, ejecutar sin guardar y deshacer usan lo de siempre.
(() => {
  'use strict';
  const ARCHIVO = 'diseno.json';
  const ORDEN = ['titulo', 'cabecera', 'columnas', 'grupo_enc', 'detalle', 'grupo_pie', 'resumen', 'pie'];
  const BANDAS = {
    titulo: { nombre: 'Título', ayuda: 'Una vez, al inicio', alto: 90 },
    cabecera: { nombre: 'Encabezado de página', ayuda: 'Se repite arriba de cada página', alto: 40 },
    columnas: { nombre: 'Encabezado de columnas', ayuda: 'Se repite en cada página', alto: 24 },
    grupo_enc: { nombre: 'Encabezado de grupo', ayuda: 'Una vez al cambiar el valor de agrupación (ej. cliente)', alto: 24 },
    grupo_pie: { nombre: 'Pie de grupo', ayuda: 'Una vez al terminar cada grupo; «fila» es la última fila del grupo (para subtotales)', alto: 24 },
    detalle: { nombre: 'Detalle', ayuda: 'Una vez por fila de la lista', alto: 22 },
    resumen: { nombre: 'Resumen', ayuda: 'Una vez, al final', alto: 60 },
    pie: { nombre: 'Pie de página', ayuda: 'En todas las páginas', alto: 28 },
  };
  const ELEMENTOS = {
    texto: { nombre: 'Texto estático', ico: 'T', ancho: 140, alto: 20 },
    campo: { nombre: 'Campo (expresión)', ico: 'ƒ', ancho: 150, alto: 20 },
    imagen: { nombre: 'Imagen', ico: '▣', ancho: 110, alto: 60 },
    rectangulo: { nombre: 'Rectángulo', ico: '▭', ancho: 160, alto: 40 },
    linea: { nombre: 'Línea', ico: '─', ancho: 200, alto: 1 },
    elipse: { nombre: 'Elipse', ico: '◯', ancho: 80, alto: 80 },
    pagina: { nombre: 'Página X de Y', ico: '#', ancho: 160, alto: 18 },
    codigo: { nombre: 'Código libre (HTML/Jinja)', ico: '</>', ancho: 220, alto: 60 },
    qr: { nombre: 'Código QR', ico: '▦', ancho: 80, alto: 80 },
  };
  // «Composite Elements» de Jasper: elementos ya configurados.
  const COMPUESTOS = [
    { nombre: 'Número de página', ico: 'N', tipo: 'pagina', extra: { texto: '{pagina}', ancho: 40 } },
    { nombre: 'Total de páginas', ico: 'Σ', tipo: 'pagina', extra: { texto: '{total}', ancho: 40 } },
    { nombre: 'Fecha actual', ico: '31', tipo: 'campo', extra: { texto: 'ahora()', formato: 'fecha', ancho: 90 } },
    { nombre: 'Hora', ico: '◷', tipo: 'campo', extra: { texto: 'ahora().strftime("%H:%M")', ancho: 60 } },
    { nombre: 'Total (suma)', ico: 'Σ', tipo: 'campo', extra: { texto: 'filas | suma("campo")', formato: 'numero(2)', alineacion: 'right', ancho: 100 } },
  ];
  const FUENTES = ['Arial', 'Calibri', 'Cambria', 'Consolas', 'Courier New', 'Georgia', 'Helvetica', 'Segoe UI', 'Tahoma', 'Times New Roman', 'Trebuchet MS', 'Verdana'];
  const FORMATOS = ['numero(2)', 'cantidad', 'moneda', "moneda('USD')", 'soles', 'dolares', 'fecha', 'fecha_hora', 'fecha_larga', 'en_letras', "en_letras('PEN')", 'upper', 'lower', 'title'];
  const PAGINAS = { A4: [794, 1123], A5: [559, 794], LETTER: [816, 1056], LEGAL: [816, 1344] };
  const PX_POR = { px: 1, in: 96, cm: 96 / 2.54, mm: 96 / 25.4, pt: 96 / 72 };
  const ESTILO = ['fuente', 'tamano', 'negrita', 'cursiva', 'subrayado', 'color', 'fondo', 'borde', 'color_borde', 'radio',
                  'alineacion', 'vertical', 'relleno', 'mostrar_si', 'ajuste'];
  const el = (etiqueta, atributos = {}, ...hijos) => {
    const nodo = document.createElement(etiqueta);
    for (const [k, v] of Object.entries(atributos)) {
      if (k === 'class') nodo.className = v; else if (k === 'text') nodo.textContent = v; else if (v !== false && v != null) nodo.setAttribute(k, v === true ? '' : v);
    }
    nodo.append(...hijos);
    return nodo;
  };

  const e = { b: null, d: null, ultimoTexto: null, error: null, sel: new Set(), banda: null, zoom: 1, vista: 'diseno',
    atras: [], adelante: [], ultimaClave: '', ultimoEmpuje: 0, portapapeles: [], editorCodigo: null, archivoCodigo: 'plantilla.html.j2',
    generados: null, temporizadorCodigo: 0, ultimaPrevia: null, campos: null };
  let raiz;           // #disenador
  let zonaDe = new Map();  // id de banda → elemento .dis-zona

  // ── Utilidades ────────────────────────────────────────────────────────

  const px = (valor, defecto = 0) => {
    if (valor == null || valor === '') return defecto;
    if (typeof valor === 'number') return valor;
    const m = /^\s*(-?\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px)?\s*$/.exec(String(valor));
    return m ? parseFloat(m[1]) * PX_POR[m[2] || 'px'] : defecto;
  };
  const comoJasper = (s) => String(s).replace(/\bfila\.(\w+)/g, '$F{$1}').replace(/\bparametros\.(\w+)/g, '$P{$1}').replace(/ ~ /g, ' + ');
  const redondear = (n) => Math.round(n * 100) / 100;
  const copia = (x) => JSON.parse(JSON.stringify(x));
  const identificador = /^[A-Za-z_][A-Za-z_0-9]*$/;
  const acceso = (base, clave) => (identificador.test(clave) ? (base ? base + '.' + clave : clave) : (base || 'datos') + '["' + clave.replaceAll('"', '\\"') + '"]');
  const codigo = () => e.b.codigo;

  function configuracion() {
    const b = estado.buffers.get(clave(codigo(), ARCHIVO_CONFIGURACION));
    try { return { b, c: JSON.parse(b.actual) }; } catch { return { b, c: null }; }
  }

  function pagina() {
    const { c } = e.b ? configuracion() : { c: null };
    const pdf = (c && c.pdf) || {};
    let [ancho, alto] = pdf.ancho && pdf.alto ? [px(pdf.ancho, 794), px(pdf.alto, 1123)] : (PAGINAS[String(pdf.formato || 'A4').toUpperCase()] || PAGINAS.A4);
    if (pdf.horizontal) [ancho, alto] = [alto, ancho];
    const m = pdf.margenes || {};
    const lados = {};
    for (const lado of ['arriba', 'derecha', 'abajo', 'izquierda']) lados[lado] = px(m[lado], px('12.7mm'));
    return { ancho, alto, lados, util: Math.max(200, Math.round(ancho - lados.izquierda - lados.derecha)), pdf };
  }

  function nuevoId() {
    let mayor = 0;
    for (const banda of e.d.bandas) for (const x of banda.elementos) mayor = Math.max(mayor, parseInt(String(x.id).replace(/\D/g, ''), 10) || 0);
    return 'e' + (mayor + 1);
  }
  const buscar = (id) => {
    for (const banda of e.d.bandas) {
      const x = banda.elementos.find((q) => q.id === id);
      if (x) return { x, banda };
    }
    return null;
  };
  const bandaDe = (tipo) => e.d.bandas.find((b) => b.tipo === tipo);
  const seleccionados = () => [...e.sel].map(buscar).filter(Boolean);

  // ── Modelo, historial y persistencia ──────────────────────────────────

  function leer(texto) {
    let objeto = {};
    e.error = null;
    try { objeto = JSON.parse(texto && texto.trim() ? texto : '{}'); if (!objeto || typeof objeto !== 'object') throw new Error('debe ser un objeto'); }
    catch (error) { e.error = error.message; return false; }
    if (!Array.isArray(objeto.bandas) || !objeto.bandas.length) {
      objeto = { ...objeto, version: 1, css: objeto.css || '', codigo_previo: objeto.codigo_previo || '', bandas: [
        { id: 'titulo', tipo: 'titulo', alto: 90, elementos: [
          { id: 'e1', tipo: 'texto', x: 0, y: 8, ancho: 400, alto: 30, texto: 'Título del documento', tamano: 18, negrita: true },
          { id: 'e2', tipo: 'linea', x: 0, y: 52, ancho: 700, alto: 2, fondo: '#1f2937' }] }] };
    }
    objeto.bandas = ORDEN.map((t) => objeto.bandas.find((b) => b && b.tipo === t)).filter(Boolean);
    for (const banda of objeto.bandas) { banda.elementos = Array.isArray(banda.elementos) ? banda.elementos : []; banda.id = banda.id || banda.tipo; }
    e.d = objeto;
    return true;
  }

  function persistir() {
    const texto = JSON.stringify(e.d, null, 2) + '\n';
    e.ultimoTexto = texto;
    cambiarTexto(e.b, texto);
  }
  function empujar(claveCoalescencia = '') {
    const ahora = Date.now();
    if (claveCoalescencia && claveCoalescencia === e.ultimaClave && ahora - e.ultimoEmpuje < 1200) { e.ultimoEmpuje = ahora; return; }
    e.atras.push(JSON.stringify(e.d));
    if (e.atras.length > 150) e.atras.shift();
    e.adelante = [];
    e.ultimaClave = claveCoalescencia;
    e.ultimoEmpuje = ahora;
  }
  // `desdePanel`: no reconstruir el panel de propiedades mientras se escribe en él.
  function mutar(accion, { clave: claveCoalescencia = '', desdePanel = false, soloPanel = false } = {}) {
    empujar(claveCoalescencia);
    accion(e.d);
    persistir();
    dibujar();
    if (!desdePanel || soloPanel) propiedades();
    barra();
  }
  function deshacer(hacia, desde) {
    if (!hacia.length) return;
    desde.push(JSON.stringify(e.d));
    e.d = JSON.parse(hacia.pop());
    e.sel = new Set([...e.sel].filter((id) => buscar(id)));
    persistir(); dibujar(); propiedades(); barra();
  }

  // ── Esqueleto ─────────────────────────────────────────────────────────

  function construir() {
    raiz = $('disenador');
    raiz.replaceChildren();
    const boton = (acc, texto, titulo) => el('button', { 'data-acc': acc, title: titulo || texto, text: texto, type: 'button' });
    const barraNodo = el('div', { class: 'dis-barra', id: 'dis-barra' },
      boton('deshacer', '↶', 'Deshacer (Ctrl+Z)'), boton('rehacer', '↷', 'Rehacer (Ctrl+Y)'), el('span', { class: 'sep' }),
      boton('zoom-', '−', 'Alejar'), el('span', { id: 'dis-zoom', text: '100%' }), boton('zoom+', '+', 'Acercar'), el('span', { class: 'sep' }),
      el('label', { title: 'Mover y cambiar tamaño de a 5 px' }, el('input', { type: 'checkbox', id: 'dis-cuadricula', checked: true }), 'Cuadrícula'),
      el('span', { class: 'sep' }),
      boton('al-izq', '⇤', 'Alinear a la izquierda'), boton('al-centro', '↔', 'Centrar horizontalmente'), boton('al-der', '⇥', 'Alinear a la derecha'),
      boton('al-arriba', '⤒', 'Alinear arriba'), boton('al-medio', '↕', 'Centrar verticalmente'), boton('al-abajo', '⤓', 'Alinear abajo'),
      el('span', { class: 'sep' }),
      boton('frente', 'Al frente', 'Traer al frente'), boton('fondo', 'Al fondo', 'Enviar al fondo'),
      el('span', { class: 'espacio' }),
      el('div', { class: 'dis-menu-banda' }, boton('menu-banda', '+ Banda ▾', 'Agregar una banda'), el('div', { class: 'menu', id: 'dis-menu-banda', hidden: true })),
      boton('libre', 'Pasar a código libre', 'Quita el diseñador y deja el HTML generado para editarlo a mano'));
    const cuerpo = el('div', { class: 'dis-cuerpo', id: 'dis-cuerpo' },
      el('aside', { class: 'dis-paleta', id: 'dis-paleta' }),
      el('div', { class: 'dis-lienzo', id: 'dis-lienzo' }, el('div', { class: 'dis-pliegue', id: 'dis-pliegue' }, el('div', { class: 'dis-hoja', id: 'dis-hoja' }))),
      el('aside', { class: 'dis-props', id: 'dis-props' }));
    const codigoNodo = el('div', { class: 'dis-codigo', id: 'dis-codigo', hidden: true },
      el('div', { class: 'dis-codigo-barra' }, el('label', { text: 'Archivo ' }, el('select', { id: 'dis-archivo-codigo' })),
        el('span', { class: 'estado-codigo', id: 'dis-estado-codigo' }), el('span', { class: 'espacio' }),
        el('button', { class: 'dis-boton', id: 'dis-copiar', type: 'button', text: 'Copiar' })),
      el('div', { id: 'dis-editor-codigo' }));
    const previa = el('div', { class: 'dis-previa', id: 'dis-previa', hidden: true },
      el('div', { class: 'dis-previa-barra' },
        el('label', { text: 'Datos ' }, el('select', { id: 'dis-fuente-previa', title: 'De dónde salen los datos de la vista previa' })),
        el('button', { class: 'dis-boton dis-ejecutar', id: 'dis-actualizar', type: 'button', title: 'Ejecutar el reporte (F8)', text: '▶ Ejecutar' }),
        el('button', { class: 'dis-boton', id: 'dis-abrir-html', type: 'button', title: 'Abrir el resultado como HTML en otra pestaña', text: 'HTML' }),
        el('span', { id: 'dis-estado-previa', text: 'Sin ejecutar' }), el('span', { class: 'espacio' }),
        el('button', { class: 'dis-boton', type: 'button', 'data-exportar': 'docx', title: 'Ejecutar y descargar en Word', text: 'Word' }),
        el('button', { class: 'dis-boton', type: 'button', 'data-exportar': 'xlsx', title: 'Ejecutar y descargar en Excel', text: 'Excel' }),
        el('a', { id: 'dis-descargar', class: 'dis-boton', hidden: true, text: 'Descargar PDF', style: 'text-decoration:none;color:inherit' })),
      el('div', { class: 'dis-previa-cuerpo' },
        el('aside', { class: 'dis-parametros', id: 'dis-parametros' }),
        el('div', { class: 'dis-previa-visor' },
          el('div', { class: 'dis-previa-vacio', id: 'dis-previa-vacio', text: 'Ajusta los parámetros y pulsa ▶ Ejecutar para ver el reporte.' }),
          el('iframe', { id: 'dis-visor', title: 'Vista previa del reporte', hidden: true }),
          el('div', { class: 'dis-previa-error', id: 'dis-error-previa', hidden: true }))),
      el('div', { class: 'dis-estado-reporte' },
        el('div', { class: 'dis-estado-tabs', id: 'dis-estado-tabs' },
          ...[['consola', 'Consola'], ['errores', 'Errores'], ['estadisticas', 'Estadísticas']].map(([id, texto]) => el('button', { type: 'button', 'data-consola': id, text: texto })),
          el('span', { class: 'espacio' }), el('button', { type: 'button', id: 'dis-limpiar-consola', text: 'Limpiar' })),
        el('pre', { class: 'dis-consola', id: 'dis-consola' })));
    const consulta = el('div', { class: 'dis-consulta', id: 'dis-consulta', hidden: true });
    const pestanas = el('div', { class: 'dis-pestanas', id: 'dis-pestanas' },
      ...[['diseno', 'Diseño'], ['consulta', 'Consulta'], ['codigo', 'Código'], ['previa', 'Vista previa']].map(([id, texto]) => el('button', { 'data-vista': id, type: 'button', text: texto })),
      el('span', { class: 'espacio' }), el('span', { class: 'estado-dis', id: 'dis-estado' }));
    raiz.append(barraNodo, cuerpo, el('iframe', { id: 'dis-html', class: 'dis-html', sandbox: '', title: 'Diseño de la plantilla', hidden: true }), consulta, codigoNodo, previa, pestanas);
    conectar();
  }

  function conectar() {
    raiz.addEventListener('click', (ev) => {
      const boton = ev.target.closest('[data-acc]');
      if (boton && !boton.disabled) accion(boton.dataset.acc, ev);
      const pestana = ev.target.closest('[data-vista]');
      if (pestana) cambiarVista(pestana.dataset.vista);
    });
    document.addEventListener('click', () => { const m = $('dis-menu-banda'); if (m) m.hidden = true; });
    $('dis-cuadricula').addEventListener('change', dibujar);
    $('dis-lienzo').addEventListener('wheel', (ev) => {
      if (!ev.ctrlKey) return;
      ev.preventDefault();
      cambiarZoom(e.zoom * (ev.deltaY < 0 ? 1.1 : 1 / 1.1));
    }, { passive: false });
    const hoja = $('dis-hoja');
    hoja.addEventListener('pointerdown', alPresionar);
    hoja.addEventListener('dblclick', (ev) => {
      const nodo = ev.target.closest('.dis-el');
      if (!nodo) return;
      const campoTexto = $('dis-props').querySelector('[data-foco]');
      if (campoTexto) { campoTexto.focus(); campoTexto.select?.(); }
    });
    hoja.addEventListener('dragover', (ev) => { const z = ev.target.closest('.dis-zona'); if (z) { ev.preventDefault(); z.classList.add('soltar'); } });
    hoja.addEventListener('dragleave', (ev) => { ev.target.closest?.('.dis-zona')?.classList.remove('soltar'); });
    hoja.addEventListener('drop', alSoltar);
    $('dis-archivo-codigo').addEventListener('change', () => { e.archivoCodigo = $('dis-archivo-codigo').value; mostrarArchivoCodigo(); });
    $('dis-copiar').addEventListener('click', async () => { try { await navigator.clipboard.writeText(textoCodigo()); avisoBarra('Código copiado'); } catch { avisoBarra('No se pudo copiar'); } });
    $('dis-actualizar').addEventListener('click', () => ejecutar());
    for (const b of raiz.querySelectorAll('[data-exportar]')) b.addEventListener('click', () => exportarComo(b.dataset.exportar, b));
    $('dis-abrir-html').addEventListener('click', () => { registrar('Abriendo el resultado como HTML…'); ejecutar('html'); });
    $('dis-fuente-previa').addEventListener('change', () => {
      $('fuente').value = $('dis-fuente-previa').value;
      $('fuente').dispatchEvent(new Event('change'));
      pintarPrevia();
    });
    $('dis-estado-tabs').addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-consola]');
      if (b) { e.consola = b.dataset.consola; pintarConsola(); }
      if (ev.target.id === 'dis-limpiar-consola') { e.registro = []; e.errores = []; pintarConsola(); }
    });
    document.addEventListener('keydown', alTeclear);
  }

  // ── Barra, zoom y acciones ────────────────────────────────────────────

  function barra() {
    if (!e.d) return;
    const hay = seleccionados().length;
    for (const [acc, minimo] of [['al-izq', 2], ['al-centro', 2], ['al-der', 2], ['al-arriba', 2], ['al-medio', 2], ['al-abajo', 2], ['frente', 1], ['fondo', 1]]) {
      raiz.querySelector(`[data-acc="${acc}"]`).disabled = hay < minimo;
    }
    raiz.querySelector('[data-acc="deshacer"]').disabled = !e.atras.length;
    raiz.querySelector('[data-acc="rehacer"]').disabled = !e.adelante.length;
    const total = e.d.bandas.reduce((n, b) => n + b.elementos.length, 0);
    $('dis-estado').textContent = `${e.d.bandas.length} bandas · ${total} elementos · ancho útil ${pagina().util}px`;
    const faltan = ORDEN.filter((t) => !bandaDe(t));
    raiz.querySelector('[data-acc="menu-banda"]').disabled = !faltan.length;
    for (const v of raiz.querySelectorAll('[data-vista]')) v.classList.toggle('activa', v.dataset.vista === e.vista);
  }

  function cambiarZoom(valor) {
    e.zoom = Math.max(0.4, Math.min(2.5, Math.round(valor * 100) / 100));
    $('dis-zoom').textContent = Math.round(e.zoom * 100) + '%';
    dibujar();
  }

  async function accion(nombre, ev) {
    const items = seleccionados();
    if (nombre === 'deshacer') deshacer(e.atras, e.adelante);
    else if (nombre === 'rehacer') deshacer(e.adelante, e.atras);
    else if (nombre === 'zoom-') cambiarZoom(e.zoom - 0.1);
    else if (nombre === 'zoom+') cambiarZoom(e.zoom + 0.1);
    else if (nombre === 'frente' || nombre === 'fondo') {
      mutar(() => { for (const { x, banda } of items) { banda.elementos = banda.elementos.filter((q) => q !== x); nombre === 'frente' ? banda.elementos.push(x) : banda.elementos.unshift(x); } });
    } else if (nombre.startsWith('al-')) alinear(nombre.slice(3), items);
    else if (nombre === 'menu-banda') { ev.stopPropagation(); menuBandas(); }
    else if (nombre === 'libre') await pasarACodigoLibre();
  }

  function menuBandas() {
    const menu = $('dis-menu-banda');
    menu.replaceChildren();
    for (const tipo of ORDEN.filter((t) => !bandaDe(t))) {
      const b = el('button', { type: 'button', text: BANDAS[tipo].nombre }, el('small', { text: BANDAS[tipo].ayuda }));
      b.onclick = () => agregarBanda(tipo);
      menu.append(b);
    }
    menu.hidden = !menu.children.length ? true : !menu.hidden;
  }

  function agregarBanda(tipo) {
    mutar((d) => {
      const nueva = { id: tipo, tipo, alto: BANDAS[tipo].alto, elementos: [] };
      if (tipo === 'detalle') { nueva.variable = 'fila'; nueva.lista = primeraLista(); }
      if (tipo === 'grupo_enc' || tipo === 'grupo_pie') {
        const otra = d.bandas.find((b) => b.tipo === 'grupo_enc' || b.tipo === 'grupo_pie');
        nueva.expresion = (otra && otra.expresion) || (d.bandas.find((b) => b.tipo === 'detalle')?.variable || 'fila') + '.';
      }
      d.bandas.push(nueva);
      d.bandas.sort((a, b) => ORDEN.indexOf(a.tipo) - ORDEN.indexOf(b.tipo));
    });
    e.banda = tipo;
    e.sel.clear();
    dibujar(); propiedades();
  }

  function alinear(como, items) {
    if (items.length < 2) return;
    const xs = items.map(({ x }) => x);
    const izq = Math.min(...xs.map((q) => q.x)), der = Math.max(...xs.map((q) => q.x + q.ancho));
    const arr = Math.min(...xs.map((q) => q.y)), aba = Math.max(...xs.map((q) => q.y + q.alto));
    mutar(() => {
      for (const q of xs) {
        if (como === 'izq') q.x = izq;
        else if (como === 'der') q.x = redondear(der - q.ancho);
        else if (como === 'centro') q.x = redondear((izq + der) / 2 - q.ancho / 2);
        else if (como === 'arriba') q.y = arr;
        else if (como === 'abajo') q.y = redondear(aba - q.alto);
        else if (como === 'medio') q.y = redondear((arr + aba) / 2 - q.alto / 2);
      }
    });
  }

  async function pasarACodigoLibre() {
    if (!confirm('El diseñador se quita y la plantilla queda con el HTML generado (plantilla.html.j2), que podrás editar a mano.\nNo se puede volver al diseño visual desde aquí. ¿Continuar?')) return;
    try {
      const archivos = [...estado.buffers.values()].filter((x) => x.codigo === codigo() && sucio(x));
      if (archivos.length) await guardar(archivos);
      await pedirJson('/api/desvincular', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: codigo() }) });
    } catch (error) { avisoBarra('✕ ' + error.message); return; }
    const id = clave(codigo(), ARCHIVO);
    const b = estado.buffers.get(id);
    if (b) { b.original = b.actual; }
    await cargarArbol();
    cerrarPestana(id);
    const principal = plantillaDe(codigo())?.archivo_principal;
    if (principal) await abrirArchivo(codigo(), principal);
    avisoBarra('Plantilla en código libre');
  }

  // ── Lienzo ────────────────────────────────────────────────────────────

  function dibujar() {
    if (!e.d) return;
    const hoja = $('dis-hoja');
    const { util } = pagina();
    const cuadricula = $('dis-cuadricula').checked;
    hoja.replaceChildren();
    zonaDe = new Map();
    hoja.style.width = 96 + util + 'px';
    hoja.style.transform = `scale(${e.zoom})`;
    const regla = el('div', { class: 'dis-regla' });
    for (let x = 0; x <= util; x += 10) {
      regla.append(x % 100 === 0 ? el('span', { text: x, style: `left:${x}px` }) : el('i', { style: `left:${x}px` }));
    }
    hoja.append(regla);
    for (const banda of e.d.bandas) {
      const info = BANDAS[banda.tipo];
      const etiqueta = el('div', { class: 'dis-etiqueta', title: info.ayuda, text: info.nombre }, el('small', { text: banda.tipo === 'detalle' ? `lista: ${banda.lista || '—'}` : banda.expresion ? `grupo: ${banda.expresion}` : `${banda.alto} px` }));
      const zona = el('div', { class: 'dis-zona' + (cuadricula ? '' : ' sin-cuadricula'), 'data-banda': banda.tipo, style: `width:${util}px;height:${banda.alto}px` });
      if (cuadricula) zona.style.backgroundSize = '5px 5px';
      for (const elemento of banda.elementos) zona.append(nodoElemento(elemento));
      const nodo = el('div', { class: 'dis-banda' + (e.banda === banda.tipo && !e.sel.size ? ' sel' : ''), 'data-banda': banda.tipo }, etiqueta, zona,
        el('div', { class: 'dis-asa-alto', title: 'Arrastra para cambiar el alto de la banda' }));
      zonaDe.set(banda.tipo, zona);
      hoja.append(nodo);
    }
    const pliegue = $('dis-pliegue');
    pliegue.style.width = (96 + util) * e.zoom + 48 + 'px';
    pliegue.style.height = hoja.offsetHeight * e.zoom + 98 + 'px';
    marcarSeleccion();
  }

  function estiloTexto(x, nodo) {
    nodo.style.fontFamily = x.fuente || 'Arial';
    nodo.style.fontSize = (x.tamano || 10) + 'pt';
    nodo.style.color = x.color || '#000';
    nodo.style.fontWeight = x.negrita ? 'bold' : '';
    nodo.style.fontStyle = x.cursiva ? 'italic' : '';
    nodo.style.textDecoration = x.subrayado ? 'underline' : '';
    nodo.style.textAlign = x.alineacion || 'left';
  }

  function nodoElemento(x) {
    const nodo = el('div', { class: 'dis-el ' + x.tipo + (x.mostrar_si ? ' oculto' : ''), 'data-id': x.id, title: etiquetaElemento(x) + (x.formato ? ' | ' + x.formato : '') });
    nodo.style.cssText = `left:${x.x}px;top:${x.y}px;width:${x.ancho}px;height:${x.alto}px;`;
    if (x.fondo && x.fondo !== 'transparent') nodo.style.background = x.fondo;
    else if (x.tipo === 'linea') nodo.style.background = x.color || '#000';
    if (x.borde) nodo.style.border = `${x.borde}px solid ${x.color_borde || '#000'}`;
    if (x.radio) nodo.style.borderRadius = x.radio + 'px';
    if (x.tipo === 'elipse') nodo.style.borderRadius = '50%';
    if (['texto', 'campo', 'pagina'].includes(x.tipo)) {
      const t = el('div', { class: 't' });
      t.textContent = x.tipo === 'campo' ? comoJasper(x.texto || 'expresión') : x.tipo === 'pagina' ? (x.texto || 'Página {pagina} de {total}').replace('{pagina}', '1').replace('{total}', '1') : x.texto;
      estiloTexto(x, t);
      if (x.tipo === 'campo') { t.style.whiteSpace = 'nowrap'; t.style.textOverflow = 'ellipsis'; }
      nodo.style.display = 'flex';
      nodo.style.alignItems = { top: 'flex-start', middle: 'center', bottom: 'flex-end' }[x.vertical || 'top'];
      nodo.style.padding = (x.relleno ?? 2) + 'px';
      nodo.append(t);
    } else if (x.tipo === 'imagen') {
      if (x.origen !== 'expresion' && x.texto) {
        nodo.append(el('img', { src: `/api/recurso?codigo=${encodeURIComponent(codigo())}&nombre=${encodeURIComponent(x.texto)}`, alt: x.texto, style: `object-fit:${x.ajuste || 'contain'}` }));
      } else { nodo.classList.add('vacia'); nodo.append(el('span', { text: x.origen === 'expresion' ? '«' + x.texto + '»' : 'Imagen: elige un archivo' })); }
    } else if (x.tipo === 'qr') {
      nodo.classList.add('vacia'); nodo.append(el('span', { text: '▦ QR ' + comoJasper(x.texto || 'expresión') }));
    } else if (x.tipo === 'codigo') {
      nodo.append(el('div', { class: 't', text: x.texto }));
    }
    return nodo;
  }

  function etiquetaElemento(x) {
    return `${ELEMENTOS[x.tipo].nombre}${x.texto && x.tipo !== 'codigo' ? ': ' + x.texto.slice(0, 60) : ''}`;
  }

  function marcarSeleccion() {
    for (const nodo of raiz.querySelectorAll('.dis-el')) {
      nodo.classList.toggle('sel', e.sel.has(nodo.dataset.id));
      nodo.querySelectorAll('.dis-asa').forEach((a) => a.remove());
    }
    for (const nodo of raiz.querySelectorAll('.dis-banda')) nodo.classList.toggle('sel', nodo.dataset.banda === e.banda && !e.sel.size);
    if (e.sel.size === 1) {
      const nodo = raiz.querySelector(`.dis-el[data-id="${[...e.sel][0]}"]`);
      if (nodo) for (const d of ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']) nodo.append(el('div', { class: 'dis-asa', 'data-d': d }));
    }
  }

  function seleccionar(ids, banda) {
    e.sel = new Set(ids);
    if (banda) e.banda = banda;
    marcarSeleccion(); propiedades(); barra();
  }

  // ── Interacción: mover, cambiar tamaño, marco ─────────────────────────

  const paso = () => ($('dis-cuadricula').checked ? 5 : 1);
  const ajustar = (n) => Math.round(n / paso()) * paso();

  function alPresionar(ev) {
    if (ev.button !== 0) return;
    const asa = ev.target.closest('.dis-asa');
    const nodo = ev.target.closest('.dis-el');
    if (asa && nodo) return iniciarTamano(ev, nodo.dataset.id, asa.dataset.d);
    if (ev.target.closest('.dis-asa-alto')) return iniciarAltoBanda(ev, ev.target.closest('.dis-banda').dataset.banda);
    if (nodo) {
      const id = nodo.dataset.id;
      if (ev.shiftKey || ev.ctrlKey) {
        const nuevo = new Set(e.sel);
        nuevo.has(id) ? nuevo.delete(id) : nuevo.add(id);
        seleccionar(nuevo, buscar(id)?.banda.tipo);
        return;
      }
      if (!e.sel.has(id)) seleccionar([id], buscar(id)?.banda.tipo);
      ev.preventDefault();
      return iniciarMovimiento(ev);
    }
    const etiqueta = ev.target.closest('.dis-etiqueta');
    if (etiqueta) { seleccionar([], etiqueta.parentElement.dataset.banda); return; }
    const zona = ev.target.closest('.dis-zona');
    if (zona) { ev.preventDefault(); iniciarMarco(ev, zona.dataset.banda); }
  }

  function iniciarMovimiento(ev) {
    const items = seleccionados().map(({ x, banda }) => ({ x, banda, x0: x.x, y0: x.y }));
    const antes = JSON.stringify(e.d);
    const origen = { x: ev.clientX, y: ev.clientY };
    let movido = false;
    const mover = (m) => {
      const dx = (m.clientX - origen.x) / e.zoom, dy = (m.clientY - origen.y) / e.zoom;
      if (!movido && Math.hypot(dx, dy) * e.zoom < 3) return;
      movido = true;
      for (const it of items) {
        it.x.x = redondear(ajustar(it.x0 + dx));
        it.x.y = redondear(Math.max(0, ajustar(it.y0 + dy)));
        const nodo = raiz.querySelector(`.dis-el[data-id="${it.x.id}"]`);
        if (nodo) { nodo.style.left = it.x.x + 'px'; nodo.style.top = it.x.y + 'px'; }
      }
    };
    const soltar = (u) => {
      document.removeEventListener('pointermove', mover);
      document.removeEventListener('pointerup', soltar);
      if (!movido) return;
      const origenes = new Set(items.map((it) => it.banda.tipo));
      if (origenes.size === 1) {
        const destino = bandaBajo(u.clientY);
        if (destino && destino !== [...origenes][0]) moverABanda(items, destino);
      }
      e.atras.push(antes); e.adelante = []; e.ultimaClave = '';
      persistir(); dibujar(); propiedades(); barra();
    };
    document.addEventListener('pointermove', mover);
    document.addEventListener('pointerup', soltar);
  }

  function bandaBajo(clientY) {
    for (const [tipo, zona] of zonaDe) {
      const r = zona.getBoundingClientRect();
      if (clientY >= r.top && clientY <= r.bottom) return tipo;
    }
    return null;
  }

  function moverABanda(items, destino) {
    const zonaDestino = zonaDe.get(destino).getBoundingClientRect();
    const zonaOrigen = zonaDe.get(items[0].banda.tipo).getBoundingClientRect();
    const hacia = bandaDe(destino);
    for (const it of items) {
      const absoluto = zonaOrigen.top + it.x.y * e.zoom;
      it.x.y = redondear(Math.max(0, ajustar((absoluto - zonaDestino.top) / e.zoom)));
      it.banda.elementos = it.banda.elementos.filter((q) => q !== it.x);
      hacia.elementos.push(it.x);
    }
    e.banda = destino;
  }

  function iniciarTamano(ev, id, lado) {
    ev.preventDefault();
    ev.stopPropagation();
    const encontrado = buscar(id);
    if (!encontrado) return;
    const x = encontrado.x;
    const antes = JSON.stringify(e.d);
    const base = { x: x.x, y: x.y, w: x.ancho, h: x.alto };
    const origen = { x: ev.clientX, y: ev.clientY };
    const nodo = raiz.querySelector(`.dis-el[data-id="${id}"]`);
    const mover = (m) => {
      const dx = (m.clientX - origen.x) / e.zoom, dy = (m.clientY - origen.y) / e.zoom;
      let { x: nx, y: ny, w, h } = base;
      if (lado.includes('e')) w = Math.max(1, ajustar(base.w + dx));
      if (lado.includes('s')) h = Math.max(1, ajustar(base.h + dy));
      if (lado.includes('w')) { const d = Math.min(ajustar(dx), base.w - 1); nx = base.x + d; w = base.w - d; }
      if (lado.includes('n')) { const d = Math.min(ajustar(dy), base.h - 1); ny = Math.max(0, base.y + d); h = base.h - (ny - base.y); }
      Object.assign(x, { x: redondear(nx), y: redondear(ny), ancho: redondear(w), alto: redondear(h) });
      nodo.style.cssText = nodo.style.cssText.replace(/left:[^;]+;top:[^;]+;width:[^;]+;height:[^;]+;/, `left:${x.x}px;top:${x.y}px;width:${x.ancho}px;height:${x.alto}px;`);
    };
    const soltar = () => {
      document.removeEventListener('pointermove', mover);
      document.removeEventListener('pointerup', soltar);
      e.atras.push(antes); e.adelante = []; e.ultimaClave = '';
      persistir(); dibujar(); propiedades(); barra();
    };
    document.addEventListener('pointermove', mover);
    document.addEventListener('pointerup', soltar);
  }

  function iniciarAltoBanda(ev, tipo) {
    ev.preventDefault();
    ev.stopPropagation();
    const banda = bandaDe(tipo);
    const antes = JSON.stringify(e.d);
    const alto0 = banda.alto, y0 = ev.clientY;
    const mover = (m) => {
      banda.alto = Math.max(10, ajustar(alto0 + (m.clientY - y0) / e.zoom));
      zonaDe.get(tipo).style.height = banda.alto + 'px';
    };
    const soltar = () => {
      document.removeEventListener('pointermove', mover);
      document.removeEventListener('pointerup', soltar);
      if (banda.alto === alto0) return;
      e.atras.push(antes); e.adelante = []; e.ultimaClave = '';
      e.banda = tipo;
      persistir(); dibujar(); propiedades(); barra();
    };
    document.addEventListener('pointermove', mover);
    document.addEventListener('pointerup', soltar);
  }

  function iniciarMarco(ev, banda) {
    const hoja = $('dis-hoja');
    const base = hoja.getBoundingClientRect();
    const marco = el('div', { class: 'dis-marco' });
    hoja.append(marco);
    const inicial = new Set(ev.shiftKey ? e.sel : []);
    const origen = { x: ev.clientX, y: ev.clientY };
    let movido = false;
    const mover = (m) => {
      if (!movido && Math.hypot(m.clientX - origen.x, m.clientY - origen.y) < 4) return;
      movido = true;
      const x1 = Math.min(origen.x, m.clientX), y1 = Math.min(origen.y, m.clientY), x2 = Math.max(origen.x, m.clientX), y2 = Math.max(origen.y, m.clientY);
      Object.assign(marco.style, { left: (x1 - base.left) / e.zoom + 'px', top: (y1 - base.top) / e.zoom + 'px', width: (x2 - x1) / e.zoom + 'px', height: (y2 - y1) / e.zoom + 'px' });
      const dentro = new Set(inicial);
      for (const nodo of raiz.querySelectorAll('.dis-el')) {
        const r = nodo.getBoundingClientRect();
        if (r.left < x2 && r.right > x1 && r.top < y2 && r.bottom > y1) dentro.add(nodo.dataset.id);
      }
      e.sel = dentro;
      for (const nodo of raiz.querySelectorAll('.dis-el')) nodo.classList.toggle('sel', dentro.has(nodo.dataset.id));
    };
    const soltar = () => {
      document.removeEventListener('pointermove', mover);
      document.removeEventListener('pointerup', soltar);
      marco.remove();
      if (!movido) seleccionar([], banda); else seleccionar(e.sel, [...e.sel].map(buscar).filter(Boolean)[0]?.banda.tipo || banda);
    };
    document.addEventListener('pointermove', mover);
    document.addEventListener('pointerup', soltar);
  }

  // ── Teclado ───────────────────────────────────────────────────────────

  function alTeclear(ev) {
    if (!activo() || e.libre || e.vista !== 'diseno') return;
    const objetivo = ev.target;
    if (objetivo.closest('input, textarea, select, [contenteditable], .monaco-editor, dialog')) return;
    const control = ev.ctrlKey || ev.metaKey;
    const items = seleccionados();
    const tecla = ev.key.toLowerCase();
    if (control && tecla === 'z') { ev.preventDefault(); ev.shiftKey ? deshacer(e.adelante, e.atras) : deshacer(e.atras, e.adelante); }
    else if (control && tecla === 'y') { ev.preventDefault(); deshacer(e.adelante, e.atras); }
    else if (control && tecla === 'a') { ev.preventDefault(); seleccionar(e.d.bandas.flatMap((b) => b.elementos.map((q) => q.id)), e.banda); }
    else if (control && (tecla === 'c' || tecla === 'x') && items.length) {
      ev.preventDefault();
      e.portapapeles = items.map(({ x, banda }) => ({ x: copia(x), banda: banda.tipo }));
      if (tecla === 'x') borrar(items);
    } else if (control && tecla === 'v' && e.portapapeles.length) { ev.preventDefault(); pegar(e.portapapeles, 12); }
    else if (control && tecla === 'd' && items.length) { ev.preventDefault(); pegar(items.map(({ x, banda }) => ({ x: copia(x), banda: banda.tipo })), 12); }
    else if ((ev.key === 'Delete' || ev.key === 'Backspace') && items.length) { ev.preventDefault(); borrar(items); }
    else if (ev.key === 'Escape') seleccionar([], e.banda);
    else if (ev.key.startsWith('Arrow') && items.length) {
      ev.preventDefault();
      const salto = ev.shiftKey ? 10 : 1;
      const [dx, dy] = { ArrowLeft: [-salto, 0], ArrowRight: [salto, 0], ArrowUp: [0, -salto], ArrowDown: [0, salto] }[ev.key];
      mutar(() => { for (const { x } of items) { x.x = redondear(x.x + dx); x.y = redondear(Math.max(0, x.y + dy)); } }, { clave: 'flechas' });
    }
  }

  function borrar(items) {
    mutar(() => { for (const { x, banda } of items) banda.elementos = banda.elementos.filter((q) => q !== x); });
    seleccionar([], e.banda);
  }

  function pegar(lista, desplazo) {
    const nuevos = [];
    mutar(() => {
      for (const { x, banda } of lista) {
        const destino = bandaDe(banda) || bandaDe(e.banda) || e.d.bandas[0];
        const nuevo = { ...copia(x), id: nuevoId(), x: x.x + desplazo, y: x.y + desplazo };
        if (nuevo.tipo === 'pagina' && destino.tipo !== 'pie') continue;
        destino.elementos.push(nuevo);
        nuevos.push(nuevo.id);
      }
    });
    seleccionar(nuevos, e.banda);
  }

  // ── Agregar elementos (paleta, campos, imágenes) ──────────────────────

  function crearElemento(tipo, extra = {}) {
    const base = ELEMENTOS[tipo];
    const x = { id: nuevoId(), tipo, x: 0, y: 0, ancho: base.ancho, alto: base.alto, texto: tipo === 'texto' ? 'Texto' : tipo === 'codigo' ? '<!-- HTML y Jinja: {{ cliente.nombre }} -->' : tipo === 'pagina' ? 'Página {pagina} de {total}' : '' };
    if (tipo === 'linea') x.fondo = '#000000';
    if (tipo === 'rectangulo' || tipo === 'elipse') { x.borde = 1; x.color_borde = '#000000'; }
    if (tipo === 'pagina') { x.alineacion = 'right'; x.tamano = 8; x.color = '#64748b'; }
    if (tipo === 'imagen') { x.origen = 'archivo'; x.ajuste = 'contain'; }
    return Object.assign(x, extra);
  }

  function agregar(tipo, tipoBanda, posicion, extra = {}) {
    const banda = bandaDe(tipoBanda) || bandaDe(e.banda) || e.d.bandas[0];
    if (!banda) return null;
    if (tipo === 'pagina' && banda.tipo !== 'pie') { avisoBarra('«Página X de Y» solo funciona en el pie de página: agrega esa banda.'); return null; }
    const x = crearElemento(tipo, extra);
    x.x = Math.max(0, redondear(ajustar(posicion?.x ?? 10)));
    x.y = Math.max(0, redondear(ajustar(posicion?.y ?? 4)));
    mutar(() => { banda.elementos.push(x); });
    e.banda = banda.tipo;
    seleccionar([x.id], banda.tipo);
    return x;
  }

  function alSoltar(ev) {
    const zona = ev.target.closest('.dis-zona');
    if (!zona) return;
    ev.preventDefault();
    zona.classList.remove('soltar');
    let carga;
    try { carga = JSON.parse(ev.dataTransfer.getData('text/plain')); } catch { return; }
    if (!carga || carga.dj !== 1) return;
    const r = zona.getBoundingClientRect();
    const posicion = { x: (ev.clientX - r.left) / e.zoom, y: (ev.clientY - r.top) / e.zoom };
    if (carga.listaDe) {
      const banda = bandaDe(zona.dataset.banda);
      if (banda.tipo === 'detalle') mutar(() => { banda.lista = carga.listaDe; }, { soloPanel: true });
      else avisoBarra('Suelta la lista en la banda Detalle: ahí se repite una vez por fila.');
    } else if (carga.campo) soltarCampo(carga, zona.dataset.banda, posicion);
    else if (carga.imagen) soltarImagen(carga.imagen, zona.dataset.banda, posicion);
    else agregar(carga.tipo, zona.dataset.banda, posicion);
  }

  function soltarCampo(carga, tipoBanda, posicion) {
    const banda = bandaDe(tipoBanda);
    let expresion = carga.ruta;
    if (carga.lista) {
      if (banda.tipo === 'detalle' || banda.tipo === 'grupo_enc' || banda.tipo === 'grupo_pie') {
        const detalleB = bandaDe('detalle') || banda;
        if (banda.tipo === 'detalle' && !banda.lista) mutar(() => { banda.lista = carga.lista; });
        expresion = detalleB.lista === carga.lista ? acceso(detalleB.variable || 'fila', carga.rel) : acceso(carga.lista + '[0]', carga.rel);
      } else expresion = acceso(carga.lista + '[0]', carga.rel);
    }
    const extra = { texto: expresion, ancho: 150 };
    const nombre = (carga.rel || carga.ruta).toLowerCase();
    if (carga.tipoMuestra === 'numero') {
      extra.alineacion = 'right';
      if (/importe|precio|total|monto|subtotal|igv|valor|costo|saldo/.test(nombre)) extra.formato = 'numero(2)';
    } else if (carga.tipoMuestra === 'fecha' || /fecha/.test(nombre)) extra.formato = 'fecha';
    agregar('campo', tipoBanda, posicion, extra);
  }

  function soltarImagen(nombre, tipoBanda, posicion) {
    const sonda = new Image();
    sonda.onload = () => {
      const escala = Math.min(1, 160 / (sonda.naturalWidth || 160));
      agregar('imagen', tipoBanda, posicion, { texto: nombre, ancho: Math.round((sonda.naturalWidth || 110) * escala) || 110, alto: Math.round((sonda.naturalHeight || 60) * escala) || 60 });
    };
    sonda.onerror = () => agregar('imagen', tipoBanda, posicion, { texto: nombre });
    sonda.src = `/api/recurso?codigo=${encodeURIComponent(codigo())}&nombre=${encodeURIComponent(nombre)}`;
  }

  // ── Paleta: elementos, imágenes y campos de los datos ─────────────────

  function arrastrable(nodo, carga) {
    nodo.draggable = true;
    nodo.addEventListener('dragstart', (ev) => { ev.dataTransfer.setData('text/plain', JSON.stringify({ dj: 1, ...carga })); ev.dataTransfer.effectAllowed = 'copy'; });
  }

  function paleta() {
    const p = $('dis-paleta');
    p.replaceChildren(el('h4', { text: 'Elementos' }));
    for (const [tipo, info] of Object.entries(ELEMENTOS)) {
      const item = el('div', { class: 'dis-item', title: 'Arrástralo a una banda, o haz clic para agregarlo' }, el('span', { class: 'ico', text: info.ico }), info.nombre);
      arrastrable(item, { tipo });
      item.addEventListener('click', () => agregar(tipo, e.banda && bandaDe(e.banda) ? e.banda : null));
      p.append(item);
    }
    p.append(el('h4', { text: 'Compuestos' }));
    for (const c of COMPUESTOS) {
      const item = el('div', { class: 'dis-item', title: 'Haz clic para agregarlo' }, el('span', { class: 'ico', text: c.ico }), c.nombre);
      item.addEventListener('click', () => agregar(c.tipo, e.banda && bandaDe(e.banda) ? e.banda : null, null, { ...c.extra }));
      p.append(item);
    }
    p.append(el('h4', { text: 'Imágenes de la plantilla' }));
    const imagenes = (plantillaDe(codigo())?.archivos || []).filter((a) => /\.(png|jpe?g|gif|webp|svg)$/i.test(a.nombre));
    for (const a of imagenes) {
      const item = el('div', { class: 'dis-item', title: a.nombre }, el('img', { src: `/api/recurso?codigo=${encodeURIComponent(codigo())}&nombre=${encodeURIComponent(a.nombre)}`, alt: '' }), a.nombre);
      arrastrable(item, { imagen: a.nombre });
      p.append(item);
    }
    if (!imagenes.length) p.append(el('div', { class: 'dis-vacio', text: 'Sin imágenes todavía.' }));
    const subir = el('button', { class: 'dis-subir', type: 'button', text: '＋ Subir imagen…' });
    subir.onclick = () => subirRecurso(codigo());
    p.append(subir);
    estructura(p);
    p.append(el('h4', { text: 'Campos de los datos' }));
    const contenedor = el('div', { id: 'dis-campos' });
    p.append(contenedor);
    arbolCampos(contenedor);
  }

  // Esquema del reporte (como el Outline de Jasper): parámetros, campos y bandas con sus elementos.
  function estructura(p) {
    p.append(el('h4', { text: 'Estructura' }));
    const abierto = (e.esqAbiertos = e.esqAbiertos || new Set(['bandas']));
    const grupo = (id, titulo, hijos) => {
      const cab = el('div', { class: 'dis-nodo carpeta' }, el('span', { class: 'fl', text: abierto.has(id) ? '▼' : '▶' }), el('span', { class: 'nombre', text: titulo }));
      cab.onclick = () => { abierto.has(id) ? abierto.delete(id) : abierto.add(id); paleta(); };
      p.append(cab);
      if (abierto.has(id)) for (const h of hijos) p.append(h);
    };
    const fila = (texto, tipo, alClic, nivel = 1, clase = '') => {
      const n = el('div', { class: 'dis-nodo hoja ' + clase, style: `padding-left:${4 + nivel * 12 + 12}px` }, el('span', { class: 'nombre', text: texto }), el('span', { class: 'tipo', text: tipo || '' }));
      if (alClic) n.onclick = alClic;
      return n;
    };
    const f = fuentesBD.get(codigo());
    const ps = f && f.fuente && f.fuente.parametros ? Object.entries(f.fuente.parametros) : [];
    grupo('parametros', `Parámetros (${ps.length})`, ps.map(([n, v]) => fila(n, v.tipo, () => { cambiarVista('previa'); })));
    const datos = datosMuestra();
    const campos = [];
    if (datos && typeof datos === 'object') for (const [k, v] of Object.entries(datos)) {
      campos.push(fila(k, Array.isArray(v) ? `lista · ${v.length}` : tipoDe(v)));
      if (Array.isArray(v) && v[0] && typeof v[0] === 'object') for (const [c, ejemplo] of Object.entries(v[0])) campos.push(fila(c, tipoDe(ejemplo), null, 2));
    }
    if (f && f.fuente && f.fuente.modo === 'sql') {
      grupo('consulta', 'Consulta', (f.fuente.consultas || []).map((q, i) => fila(`Consulta ${i + 1}`, q.lista || 'cabecera', () => cambiarVista('consulta'))));
    }
    grupo('campos', `Campos (${campos.length})`, campos);
    const bandas = e.d ? e.d.bandas : [];
    grupo('bandas', `Bandas (${bandas.length})`, bandas.flatMap((b) => [
      fila(`${(BANDAS[b.tipo] || {}).nombre || b.tipo} [${b.alto}px]`, '', () => seleccionar([], b.tipo), 1, e.banda === b.tipo ? 'sel' : ''),
      ...b.elementos.map((x) => fila(`${(ELEMENTOS[x.tipo] || {}).ico || ''} ${comoJasper(x.texto || x.expresion || x.archivo || x.tipo)}`.slice(0, 40), x.tipo, () => seleccionar([x.id], b.tipo), 2, e.sel.has(x.id) ? 'sel' : '')),
    ]));
  }

  function datosMuestra() {
    if ($('fuente').value === '@bd') {
      const f = fuentesBD.get(codigo());
      if (f && f.datos) return f.datos;
    }
    const b = estado.buffers.get(clave(codigo(), ARCHIVO_EJEMPLO));
    if (!b) return null;
    try { return JSON.parse(b.actual); } catch { return null; }
  }

  const tipoDe = (v) => (typeof v === 'number' || (typeof v === 'string' && /^-?\d+\.\d+$/.test(v)) ? 'numero' : typeof v === 'string' && /^\d{4}-\d{2}-\d{2}/.test(v) ? 'fecha' : typeof v === 'boolean' ? 'sí/no' : 'texto');

  function arbolCampos(contenedor) {
    contenedor.replaceChildren();
    const datos = datosMuestra();
    if (!datos || typeof datos !== 'object') {
      contenedor.append(el('div', { class: 'dis-vacio', text: 'Agrega datos de muestra (ejemplo.json) o conecta una base de datos para arrastrar campos.' }));
      return;
    }
    const estadoNodo = (e.estadoNodo = e.estadoNodo || new Map());
    const hoja = (nombre, valor, nivel, lista, rel, camino) => {
      const tipo = tipoDe(valor);
      const ruta = lista ? acceso(lista + '[0]', rel) : camino;
      const nodo = el('div', { class: 'dis-nodo hoja', style: `padding-left:${4 + nivel * 12 + 12}px`, title: `${ruta} · ejemplo: ${String(valor).slice(0, 80)}` },
        el('span', { class: 'nombre', text: nombre }), el('span', { class: 'tipo', text: Array.isArray(valor) ? 'lista' : tipo }));
      const carga = { campo: true, ruta, lista, rel: rel || nombre, tipoMuestra: tipo };
      arrastrable(nodo, carga);
      nodo.addEventListener('dblclick', () => soltarCampo(carga, soltarEn(), { x: 10, y: 4 }));
      contenedor.append(nodo);
    };
    const pintar = (objeto, ruta, nivel) => {
      for (const [k, v] of Object.entries(objeto)) {
        const camino = acceso(ruta, k);
        const hijoObjeto = v && typeof v === 'object' && !Array.isArray(v);
        const listaObjetos = Array.isArray(v) && v.length && v.every((q) => q && typeof q === 'object' && !Array.isArray(q));
        if (!hijoObjeto && !listaObjetos) { hoja(k, v, nivel, null, null, camino); continue; }
        const abierto = estadoNodo.has(camino) ? estadoNodo.get(camino) : nivel === 0;
        const nodo = el('div', { class: 'dis-nodo carpeta' + (listaObjetos ? ' lista' : ''), style: `padding-left:${4 + nivel * 12}px`, title: listaObjetos ? 'Lista de filas: suéltala en la banda Detalle para repetirla' : '' },
          el('span', { class: 'fl', text: abierto ? '▼' : '▶' }), el('span', { class: 'nombre', text: k }), el('span', { class: 'tipo', text: listaObjetos ? `${v.length} filas` : '' }));
        nodo.onclick = () => { estadoNodo.set(camino, !abierto); arbolCampos(contenedor); };
        if (listaObjetos) arrastrable(nodo, { listaDe: camino });
        contenedor.append(nodo);
        if (!abierto) continue;
        if (listaObjetos) {
          const columnas = {};
          for (const fila of v.slice(0, 20)) for (const [kk, vv] of Object.entries(fila)) if (!(kk in columnas) || columnas[kk] == null) columnas[kk] = vv;
          for (const [kk, vv] of Object.entries(columnas)) hoja(kk, vv, nivel + 1, camino, kk, null);
        } else pintar(v, camino, nivel + 1);
      }
    };
    pintar(datos, '', 0);
  }
  const soltarEn = () => (bandaDe(e.banda) ? e.banda : e.d.bandas[0].tipo);

  function primeraLista() {
    const datos = datosMuestra();
    if (!datos || typeof datos !== 'object') return '';
    const lista = Object.entries(datos).find(([, v]) => Array.isArray(v) && v.length && typeof v[0] === 'object');
    return lista ? lista[0] : '';
  }
  const listasDisponibles = () => Object.entries(datosMuestra() || {}).filter(([, v]) => Array.isArray(v)).map(([k]) => k);

  // ── Propiedades ───────────────────────────────────────────────────────

  function fila(etiqueta, control, ancho = false) {
    return el('div', { class: 'dis-fila' + (ancho ? ' ancho' : '') }, el('label', { text: etiqueta }), control);
  }
  function entrada(valor, alCambiar, opciones = {}) {
    const x = el('input', { type: opciones.numero ? 'number' : 'text', ...(opciones.lista ? { list: opciones.lista } : {}), ...(opciones.marcador ? { placeholder: opciones.marcador } : {}), ...(opciones.paso ? { step: opciones.paso } : {}), ...(opciones.foco ? { 'data-foco': '' } : {}) });
    x.value = valor ?? '';
    x.addEventListener('input', () => { if (opciones.numero && x.value === '') return; alCambiar(opciones.numero ? parseFloat(x.value) : x.value); });
    return x;
  }
  function areaTexto(valor, alCambiar, codigoLibre = false, foco = false) {
    const x = el('textarea', { spellcheck: false, ...(foco ? { 'data-foco': '' } : {}), ...(codigoLibre ? { class: 'codigo' } : {}), rows: codigoLibre ? 6 : 3 });
    x.value = valor ?? '';
    x.addEventListener('input', () => alCambiar(x.value));
    return x;
  }
  function selector(valor, opciones, alCambiar) {
    const x = el('select');
    for (const [v, t] of opciones) x.append(new Option(t, v));
    x.value = valor;
    x.addEventListener('change', () => alCambiar(x.value));
    return x;
  }
  function grupoBotones(valor, opciones, alCambiar) {
    const g = el('div', { class: 'dis-grupo-btn' });
    for (const [v, texto, titulo] of opciones) {
      const b = el('button', { type: 'button', class: v === valor ? 'on' : '', title: titulo || texto, text: texto });
      b.onclick = () => alCambiar(v);
      g.append(b);
    }
    return g;
  }
  function color(valor, alCambiar, vacio) {
    const x = el('input', { type: 'color' });
    x.value = /^#[0-9a-f]{6}$/i.test(valor || '') ? valor : '#000000';
    x.addEventListener('input', () => alCambiar(x.value));
    const c = el('div', { class: 'dis-color' }, x);
    if (vacio) {
      const quitar = el('button', { type: 'button', title: 'Sin color', text: '✕' });
      quitar.onclick = () => alCambiar('');
      c.append(quitar, el('span', { text: valor ? valor : 'ninguno' }));
    } else c.append(el('span', { text: valor || '#000000' }));
    return c;
  }
  function grupo(titulo, abierto, ...hijos) {
    const d = el('details', {}, el('summary', { text: titulo }), el('div', { class: 'cuerpo-grupo' }, ...hijos));
    d.open = abierto;
    return d;
  }

  function propiedades() {
    const p = $('dis-props');
    if (!e.d) return;
    p.replaceChildren();
    const items = seleccionados();
    if (items.length) return propiedadesElemento(p, items);
    const banda = bandaDe(e.banda);
    if (banda) return propiedadesBanda(p, banda);
    propiedadesReporte(p);
  }

  function propiedadesReporte(p) {
    const { c } = configuracion();
    const { pdf, ancho, alto, util } = pagina();
    const { b } = configuracion();
    const cambiarConfig = (fn) => {
      let actual; try { actual = JSON.parse(b.actual); } catch { return; }
      actual.pdf = actual.pdf || {};
      fn(actual.pdf);
      cambiarTexto(b, JSON.stringify(actual, null, 2) + '\n');
      dibujar(); barra();
    };
    p.append(el('h4', { text: 'Reporte' }));
    const margenes = pdf.margenes || {};
    const campoMargen = (lado) => el('div', { class: 'dis-fila' }, el('label', { text: lado[0].toUpperCase() }), entrada(margenes[lado] || '', (v) => cambiarConfig((q) => { q.margenes = q.margenes || {}; v ? (q.margenes[lado] = v) : delete q.margenes[lado]; }), { marcador: '12.7mm' }));
    p.append(
      grupo('Página', true,
        fila('Formato', selector(pdf.formato || 'A4', Object.keys(PAGINAS).map((k) => [k === 'LETTER' ? 'Letter' : k === 'LEGAL' ? 'Legal' : k, k === 'LETTER' ? 'Carta (Letter)' : k === 'LEGAL' ? 'Legal' : k]), (v) => cambiarConfig((q) => { q.formato = v; }))),
        el('label', { class: 'check' }, Object.assign(el('input', { type: 'checkbox' }), { checked: !!pdf.horizontal, onchange: (ev) => cambiarConfig((q) => { ev.target.checked ? (q.horizontal = true) : delete q.horizontal; }) }), 'Horizontal'),
        el('div', { class: 'dis-dup' }, ...['arriba', 'derecha', 'abajo', 'izquierda'].map(campoMargen)),
        el('div', { class: 'dis-nota', text: `Hoja ${Math.round(ancho)}×${Math.round(alto)} px · ancho útil ${util} px. Los márgenes se guardan en configuracion.json.` })),
      grupo('Código y estilo', true,
        el('div', { class: 'dis-fila ancho' }, el('label', { text: 'Jinja previo (se ejecuta antes de dibujar)' }), areaTexto(e.d.codigo_previo, (v) => mutar((d) => { d.codigo_previo = v; }, { clave: 'previo', desdePanel: true }), true)),
        el('div', { class: 'dis-fila ancho' }, el('label', { text: 'CSS adicional' }), areaTexto(e.d.css, (v) => mutar((d) => { d.css = v; }, { clave: 'css', desdePanel: true }), true)),
        el('div', { class: 'dis-nota', text: 'Ejemplo de Jinja previo: {% set total = items | sum(attribute="importe") %}. Luego úsalo en un campo como «total».' })),
      grupo('Origen de datos', true,
        el('div', { class: 'dis-nota', text: $('fuente').value === '@bd' ? 'Usando una base de datos conectada.' : 'Usando los datos de muestra (ejemplo.json).' }),
        (() => { const x = el('button', { class: 'dis-boton', type: 'button', text: 'Editar datos de muestra' }); x.onclick = () => abrirArchivo(codigo(), ARCHIVO_EJEMPLO); return x; })(),
        (() => { const x = el('button', { class: 'dis-boton', type: 'button', text: 'Base de datos…' }); x.onclick = () => $('bd-abrir').click(); return x; })()),
      el('div', { class: 'dis-nota', style: 'padding:6px 10px', text: 'plantilla.html.j2 se genera desde este diseño cada vez que guardas. Para editar el HTML a mano usa «Pasar a código libre».' }));
    if (!c) p.append(el('div', { class: 'dis-aviso', text: 'configuracion.json no es JSON válido: la página usa A4 mientras tanto.' }));
  }

  function propiedadesBanda(p, banda) {
    const info = BANDAS[banda.tipo];
    p.append(el('h4', { text: 'Banda · ' + info.nombre }));
    const cuerpo = [
      el('div', { class: 'dis-nota', text: info.ayuda + '.' }),
      fila('Alto (px)', entrada(banda.alto, (v) => mutar(() => { banda.alto = Math.max(4, v); }, { clave: 'alto-' + banda.tipo, desdePanel: true }), { numero: true })),
      fila('Mostrar si', entrada(banda.mostrar_si || '', (v) => mutar(() => { banda.mostrar_si = v; }, { clave: 'ms-' + banda.tipo, desdePanel: true }), { marcador: 'items | length > 0' })),
    ];
    if (banda.tipo === 'detalle') {
      const datalist = el('datalist', { id: 'dis-listas' });
      for (const l of listasDisponibles()) datalist.append(new Option(l));
      cuerpo.push(datalist,
        fila('Lista', entrada(banda.lista || '', (v) => mutar(() => { banda.lista = v; }, { clave: 'lista', desdePanel: true }), { lista: 'dis-listas', marcador: 'items' })),
        fila('Variable', entrada(banda.variable || 'fila', (v) => mutar(() => { banda.variable = v; }, { clave: 'var', desdePanel: true }), { marcador: 'fila' })),
        el('div', { class: 'dis-nota', text: `Se repite por cada elemento de «${banda.lista || 'la lista'}». Dentro usa ${banda.variable || 'fila'}.campo, y loop.index para el número de fila.` }));
    }
    if (banda.tipo === 'grupo_enc' || banda.tipo === 'grupo_pie') {
      cuerpo.push(fila('Agrupar por', entrada(banda.expresion || '', (v) => mutar((d) => { for (const b of d.bandas) if (b.tipo === 'grupo_enc' || b.tipo === 'grupo_pie') b.expresion = v; }, { clave: 'grupo', desdePanel: true }), { marcador: 'fila.cliente' })),
        el('div', { class: 'dis-nota', text: 'Encabezado y pie comparten la expresión. Los datos deben venir ordenados por ese valor (ordénalos en la consulta SQL). Subtotal: (items | selectattr("cliente", "equalto", fila.cliente) | sum(attribute="importe")).' }));
    }
    if (banda.tipo === 'pie') cuerpo.push(el('div', { class: 'dis-nota', text: 'Chromium dibuja el pie en el margen inferior: se amplía solo si hace falta.' }));
    const borrarBtn = el('button', { class: 'dis-boton peligro', type: 'button', text: 'Quitar banda' });
    borrarBtn.onclick = () => {
      if (banda.elementos.length && !confirm(`La banda «${info.nombre}» tiene ${banda.elementos.length} elemento(s). ¿Quitarla?`)) return;
      mutar((d) => { d.bandas = d.bandas.filter((q) => q !== banda); });
      e.banda = null; e.sel.clear(); dibujar(); propiedades();
    };
    cuerpo.push(borrarBtn);
    p.append(el('div', { class: 'cuerpo-grupo' }, ...cuerpo));
  }

  function propiedadesElemento(p, items) {
    const x = items[items.length - 1].x;
    const todos = items.map((q) => q.x);
    const varios = items.length > 1;
    const poner = (prop, claveH) => (v) => mutar(() => { for (const q of todos) q[prop] = v; }, { clave: claveH || prop + x.id, desdePanel: true });
    const ponerYRedibujar = (prop) => (v) => mutar(() => { for (const q of todos) q[prop] = v; }, { clave: prop + x.id, soloPanel: true });
    const info = ELEMENTOS[x.tipo];
    p.append(el('h4', { text: varios ? `${items.length} elementos` : info.nombre }));
    const num = (prop, etiqueta, min) => fila(etiqueta, entrada(x[prop], (v) => poner(prop)(min != null ? Math.max(min, v) : v), { numero: true, paso: 'any' }));
    if (!varios) {
      p.append(grupo('Posición y tamaño', true, el('div', { class: 'dis-dup' }, num('x', 'X'), num('y', 'Y'), num('ancho', 'W', 1), num('alto', 'H', 1))));
      const contenido = [];
      if (x.tipo === 'texto') contenido.push(el('div', { class: 'dis-fila ancho' }, el('label', { text: 'Texto' }), areaTexto(x.texto, poner('texto'), false, true)));
      if (x.tipo === 'campo') {
        const datalist = el('datalist', { id: 'dis-formatos' });
        for (const f of FORMATOS) datalist.append(new Option(f));
        contenido.push(el('div', { class: 'dis-fila ancho' }, el('label', { text: 'Expresión (Jinja)' }), areaTexto(x.texto, poner('texto'), true, true)),
          datalist, fila('Formato', entrada(x.formato || '', poner('formato'), { lista: 'dis-formatos', marcador: "numero(2), fecha, moneda('USD')" })),
          el('div', { class: 'dis-nota', text: 'Ej.: cliente.nombre · fila.importe · "S/ " ~ total · (cantidad * precio). Arrastra un campo desde la paleta para no escribirlo.' }));
      }
      if (x.tipo === 'qr') contenido.push(el('div', { class: 'dis-fila ancho' }, el('label', { text: 'Contenido (expresión)' }), areaTexto(x.texto, poner('texto'), true, true)),
        el('div', { class: 'dis-nota', text: 'Ej.: enlace · "https://sitio.pe/doc/" ~ numero. Se dibuja como QR al ejecutar.' }));
      if (x.tipo === 'pagina') contenido.push(fila('Texto', entrada(x.texto, poner('texto')), true), el('div', { class: 'dis-nota', text: 'Usa {pagina} y {total}.' }));
      if (x.tipo === 'imagen') {
        const archivos = (plantillaDe(codigo())?.archivos || []).filter((a) => /\.(png|jpe?g|gif|webp|svg)$/i.test(a.nombre)).map((a) => [a.nombre, a.nombre]);
        contenido.push(fila('Origen', selector(x.origen || 'archivo', [['archivo', 'Archivo de la plantilla'], ['expresion', 'Expresión (URL o data:)']], ponerYRedibujar('origen'))));
        if (x.origen === 'expresion') contenido.push(el('div', { class: 'dis-fila ancho' }, el('label', { text: 'Expresión' }), areaTexto(x.texto, poner('texto'), true, true)));
        else contenido.push(fila('Archivo', selector(x.texto || '', [['', '(elige…)'], ...archivos, ...(x.texto && !archivos.some((a) => a[0] === x.texto) ? [[x.texto, x.texto]] : [])], poner('texto'))));
        contenido.push(fila('Ajuste', selector(x.ajuste || 'contain', [['contain', 'Contener'], ['cover', 'Cubrir'], ['fill', 'Estirar']], poner('ajuste'))));
      }
      if (x.tipo === 'codigo') contenido.push(el('div', { class: 'dis-fila ancho' }, el('label', { text: 'HTML y Jinja' }), areaTexto(x.texto, poner('texto'), true, true)),
        el('div', { class: 'dis-nota', text: 'Se coloca dentro de la caja, con sus datos. Sirve para bucles ({% for %}), tablas o cualquier HTML. Ancho y alto limitan lo que se ve.' }));
      if (contenido.length) p.append(grupo('Contenido', true, ...contenido));
    }
    if (['texto', 'campo', 'pagina'].includes(x.tipo)) {
      const datalist = el('datalist', { id: 'dis-fuentes' });
      for (const f of FUENTES) datalist.append(new Option(f));
      p.append(grupo('Texto', true, datalist,
        fila('Fuente', entrada(x.fuente || 'Arial', poner('fuente'), { lista: 'dis-fuentes' })),
        fila('Tamaño (pt)', entrada(x.tamano ?? 10, (v) => poner('tamano')(Math.max(3, v)), { numero: true, paso: '0.5' })),
        fila('Estilo', el('div', { class: 'dis-grupo-btn' }, ...[['negrita', 'N', 'Negrita'], ['cursiva', 'K', 'Cursiva'], ['subrayado', 'S', 'Subrayado']].map(([prop, t, titulo]) => {
          const b = el('button', { type: 'button', class: x[prop] ? 'on' : '', title: titulo, text: t, style: prop === 'negrita' ? 'font-weight:bold' : prop === 'cursiva' ? 'font-style:italic' : 'text-decoration:underline' });
          b.onclick = () => ponerYRedibujar(prop)(!x[prop]);
          return b;
        }))),
        el('label', { class: 'check', title: 'Como «Stretch with overflow» de Jasper: la caja se agranda y empuja lo de abajo' },
          Object.assign(el('input', { type: 'checkbox' }), { checked: !!x.crece, onchange: (ev) => ponerYRedibujar('crece')(ev.target.checked) }), 'Crece con el contenido'),
        fila('Color', color(x.color, ponerYRedibujar('color'))),
        fila('Alineación', grupoBotones(x.alineacion || 'left', [['left', '⇤', 'Izquierda'], ['center', '↔', 'Centro'], ['right', '⇥', 'Derecha'], ['justify', '≡', 'Justificado']], ponerYRedibujar('alineacion'))),
        fila('Vertical', grupoBotones(x.vertical || 'top', [['top', '⤒', 'Arriba'], ['middle', '↕', 'Medio'], ['bottom', '⤓', 'Abajo']], ponerYRedibujar('vertical'))),
        fila('Relleno (px)', entrada(x.relleno ?? 2, (v) => poner('relleno')(Math.max(0, v)), { numero: true }))));
    }
    if (x.tipo !== 'codigo') {
      p.append(grupo('Apariencia', x.tipo === 'rectangulo' || x.tipo === 'linea',
        fila(x.tipo === 'linea' ? 'Color' : 'Fondo', color(x.tipo === 'linea' && !x.fondo ? x.color : x.fondo, x.tipo === 'linea' ? (v) => mutar(() => { for (const q of todos) { q.fondo = v; } }, { soloPanel: true, clave: 'fondo' + x.id }) : ponerYRedibujar('fondo'), x.tipo !== 'linea')),
        fila('Borde (px)', entrada(x.borde ?? 0, (v) => poner('borde')(Math.max(0, v)), { numero: true })),
        fila('Color borde', color(x.color_borde, ponerYRedibujar('color_borde'))),
        fila('Redondeo (px)', entrada(x.radio ?? 0, (v) => poner('radio')(Math.max(0, v)), { numero: true }))));
    }
    p.append(grupo('Condición', false, fila('Mostrar si', entrada(x.mostrar_si || '', poner('mostrar_si'), { marcador: 'cliente.ruc' })),
      el('div', { class: 'dis-nota', text: 'Expresión Jinja: el elemento solo se imprime si es verdadera.' })));
    const borrarBtn = el('button', { class: 'dis-boton peligro', type: 'button', text: 'Eliminar' });
    borrarBtn.onclick = () => borrar(items);
    p.append(el('div', { class: 'cuerpo-grupo' }, borrarBtn));
  }

  // ── Pestañas: Diseño · Código · Vista previa ──────────────────────────

  function cambiarVista(vista) {
    e.vista = vista;
    $('dis-cuerpo').hidden = vista !== 'diseno';
    $('dis-barra').hidden = vista !== 'diseno';
    $('dis-codigo').hidden = vista !== 'codigo';
    $('dis-previa').hidden = vista !== 'previa';
    $('dis-consulta').hidden = vista !== 'consulta';
    if (vista === 'consulta') window.consultaSQL.abrir($('dis-consulta'), codigo());
    if (e.libre) {
      disponerLibre();
      if (vista === 'diseno') pintarHtml();
      if (vista === 'previa') { pintarPrevia(); ejecutar(); }
      return;
    }
    if (vista === 'codigo') abrirCodigo();
    if (vista === 'previa') { pintarPrevia(); if ($('fuente').value !== '@bd') ejecutar(); }
    if (vista === 'diseno') { reponer(); }
    barra();
  }

  function reponer() {
    if (e.b && e.b.actual !== e.ultimoTexto) { leer(e.b.actual); e.ultimoTexto = e.b.actual; }
    if (e.error) { mostrarError(); return; }
    dibujar(); propiedades(); paleta();
  }

  function mostrarError() {
    $('dis-hoja').replaceChildren(el('div', { class: 'dis-error-json', text: 'diseno.json no es JSON válido: ' + e.error + '. Corrígelo en la pestaña Código (archivo diseno.json).' }));
    $('dis-props').replaceChildren(el('h4', { text: 'Reporte' }));
  }

  const textoCodigo = () => (e.archivoCodigo === ARCHIVO ? e.b.actual : (e.generados && e.generados[e.archivoCodigo]) || '');

  async function abrirCodigo() {
    montarEditorCodigo();
    await generarCodigo();
  }

  function montarEditorCodigo() {
    const sitio = $('dis-editor-codigo');
    if (e.editorCodigo) return;
    const alEscribir = (texto) => {
      if (e.archivoCodigo !== ARCHIVO || e.suprimir) return;
      cambiarTexto(e.b, texto);
      e.ultimoTexto = null;
    };
    if (estado.monaco) {
      const editor = estado.monaco.editor.create(sitio, { automaticLayout: true, minimap: { enabled: false }, fontSize: 12, tabSize: 2, scrollBeyondLastLine: false, readOnly: true, value: '' });
      editor.onDidChangeModelContent(() => alEscribir(editor.getValue()));
      editor.addCommand(estado.monaco.KeyMod.CtrlCmd | estado.monaco.KeyCode.KeyS, guardarActiva);
      editor.addCommand(estado.monaco.KeyCode.F8, () => ejecutar());
      e.editorCodigo = {
        poner(texto, lenguajeCodigo, soloLectura) {
          e.suprimir = true;
          editor.updateOptions({ readOnly: soloLectura });
          estado.monaco.editor.setModelLanguage(editor.getModel(), lenguajeCodigo);
          if (editor.getValue() !== texto) editor.setValue(texto);
          e.suprimir = false;
        },
      };
    } else {
      const area = el('textarea', { spellcheck: false });
      sitio.append(area);
      area.addEventListener('input', () => alEscribir(area.value));
      e.editorCodigo = { poner(texto, _l, soloLectura) { e.suprimir = true; area.readOnly = soloLectura; area.value = texto; e.suprimir = false; } };
    }
  }

  async function generarCodigo() {
    const estadoCodigo = $('dis-estado-codigo');
    estadoCodigo.textContent = 'Generando…';
    try {
      const { archivos } = await pedirJson('/api/diseno/codigo', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: codigo(), diseno: e.b.actual, configuracion: configuracion().b.actual }) });
      e.generados = archivos;
      estadoCodigo.textContent = 'Generado desde el diseño · solo lectura';
    } catch (error) {
      e.generados = {};
      estadoCodigo.textContent = '✕ ' + error.message;
    }
    const nombres = [...Object.keys(e.generados), ARCHIVO];
    if (!nombres.includes(e.archivoCodigo)) e.archivoCodigo = nombres[0];
    const selectorArchivos = $('dis-archivo-codigo');
    selectorArchivos.replaceChildren(...nombres.map((n) => new Option(n === ARCHIVO ? 'diseno.json (editable)' : n + ' (generado)', n)));
    selectorArchivos.value = e.archivoCodigo;
    mostrarArchivoCodigo();
  }

  function mostrarArchivoCodigo() {
    if (!e.editorCodigo) return;
    const editable = e.archivoCodigo === ARCHIVO;
    e.editorCodigo.poner(textoCodigo(), editable ? 'json' : 'twig', !editable);
  }

  // ── Vista previa ──────────────────────────────────────────────────────

  const hora = () => new Date().toLocaleTimeString('es-PE');
  function registrar(texto, nivel) {
    (e.registro = e.registro || []).push({ texto: `[${hora()}] ${texto}`, nivel });
    if (nivel === 'error') (e.errores = e.errores || []).push(`[${hora()}] ${texto}`);
    if (e.registro.length > 300) e.registro.shift();
    pintarConsola();
  }
  function pintarConsola() {
    const c = $('dis-consola');
    if (!c) return;
    const vista = e.consola || 'consola';
    for (const b of $('dis-estado-tabs').querySelectorAll('[data-consola]')) {
      b.classList.toggle('activa', b.dataset.consola === vista);
      if (b.dataset.consola === 'errores') b.textContent = `Errores (${(e.errores || []).length})`;
    }
    if (vista === 'consola') c.textContent = (e.registro || []).map((r) => r.texto).join('\n');
    else if (vista === 'errores') c.textContent = (e.errores || []).join('\n') || 'Sin errores.';
    else {
      const s = e.estadisticas;
      c.textContent = s ? `Archivo:   ${s.archivo}\nTamaño:    ${s.tamano}\nTiempo:    ${s.tiempo}\nDatos:     ${s.datos}\nEjecuciones en esta sesión: ${s.n}` : 'Todavía no se ejecutó el reporte.';
    }
    c.scrollTop = c.scrollHeight;
  }

  function fuenteBD() { return $('fuente').value === '@bd' ? fuentesBD.get(codigo()) : null; }

  function pintarPrevia() {
    const selector = $('dis-fuente-previa');
    selector.replaceChildren(...[...$('fuente').options].map((o) => { const n = new Option(o.text, o.value); return n; }));
    selector.value = $('fuente').value;
    const caja = $('dis-parametros');
    caja.replaceChildren(el('h4', { text: 'Parámetros de entrada' }));
    const f = fuenteBD();
    const parametros = f && f.fuente && f.fuente.parametros ? f.fuente.parametros : null;
    if (!parametros || !Object.keys(parametros).length) {
      caja.append(el('div', { class: 'dis-vacio', text: f ? 'Esta consulta no tiene parámetros (:nombre).' : 'Con los datos de ejemplo no hay parámetros. Elige una conexión en «Datos» o con el botón «Base de datos» para consultar de verdad.' }));
      const abrir = el('button', { class: 'dis-boton', type: 'button', text: 'Configurar base de datos…' });
      abrir.onclick = () => $('bd-abrir')?.click();
      caja.append(abrir);
      return;
    }
    const k = codigo();
    e.defectos = e.defectos || {};
    if (!e.defectos[k]) e.defectos[k] = Object.fromEntries(Object.entries(parametros).map(([n, v]) => [n, v.valor]));
    for (const [nombre, def] of Object.entries(parametros)) {
      const entrada = el('input', { type: def.tipo === 'fecha' ? 'date' : def.tipo === 'numero' ? 'number' : 'text', 'aria-label': nombre });
      entrada.value = def.valor == null ? '' : def.valor;
      entrada.addEventListener('input', () => { def.valor = entrada.value; });
      entrada.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') ejecutar(); });
      caja.append(el('label', { class: 'dis-parametro' }, el('span', { text: nombre }), el('small', { text: def.tipo }), entrada));
    }
    const reset = el('button', { class: 'dis-boton', type: 'button', text: 'Restablecer' });
    reset.onclick = () => { for (const [n, v] of Object.entries(e.defectos[k])) parametros[n].valor = v; pintarPrevia(); };
    caja.append(reset);
  }

  function irAPrevia() {
    const f = fuenteBD();
    const ps = f && f.fuente && f.fuente.parametros ? Object.entries(f.fuente.parametros).map(([n, v]) => `${n}=${v.valor}`).join(', ') : '';
    registrar('Inicio de la ejecución' + (f ? ` · ${f.etiqueta}` : ' · datos de ejemplo') + (ps ? ` · parámetros: ${ps}` : ''));
    if (e.vista === 'previa') return;
    e.vista = 'previa';
    $('dis-cuerpo').hidden = $('dis-barra').hidden = $('dis-codigo').hidden = true;
    $('dis-previa').hidden = false;
    $('dis-consulta').hidden = $('dis-html').hidden = true;
    for (const v of raiz.querySelectorAll('[data-vista]')) v.classList.toggle('activa', v.dataset.vista === 'previa');
    pintarPrevia();
    barra();
  }
  function alPrevia(url, nombre, resumen) {
    $('dis-error-previa').hidden = true;
    $('dis-previa-vacio').hidden = true;
    const visor = $('dis-visor');
    visor.hidden = false;
    visor.src = url + '#navpanes=0&zoom=page-width';
    const d = $('dis-descargar');
    d.hidden = false; d.href = url; d.download = nombre;
    setEstadoPrevia('✓ ' + resumen, 'ok');
    const partes = resumen.split(' · ');
    const f = fuenteBD();
    e.estadisticas = { archivo: nombre, tamano: partes[1] || '', tiempo: partes[2] || '', datos: f ? f.etiqueta : 'ejemplo.json', n: ((e.estadisticas && e.estadisticas.n) || 0) + 1 };
    registrar('Compilación y generación terminadas.');
    registrar('Ejecución finalizada · ' + resumen, 'ok');
  }
  function alErrorPrevia(error, lugar, fragmento) {
    $('dis-visor').hidden = true;
    $('dis-descargar').hidden = true;
    $('dis-previa-vacio').hidden = true;
    const panel = $('dis-error-previa');
    panel.hidden = false;
    panel.replaceChildren(el('h3', { text: error.mensaje || 'No se pudo generar' }), el('div', { class: 'lugar', text: lugar || '' }));
    if (fragmento) panel.append(el('pre', { text: fragmento }));
    setEstadoPrevia('✕ No se pudo generar', 'error');
    registrar((error.mensaje || 'No se pudo generar') + (lugar ? ' · ' + lugar : ''), 'error');
  }
  function setEstadoPrevia(texto, clase) {
    const s = $('dis-estado-previa');
    s.textContent = texto; s.className = clase || '';
  }

  // ── API pública ───────────────────────────────────────────────────────

  // En «Código» de una plantilla de código manda el editor de siempre, con su vista previa a la derecha.
  const activo = () => !!raiz && !raiz.hidden && !(e.libre && e.vista === 'codigo');

  // Plantilla de código: «Código» es el editor de siempre (debajo quedan solo las pestañas) y «Diseño» la dibuja.
  function disponerLibre() {
    const enCodigo = e.libre && e.vista === 'codigo';
    raiz.classList.toggle('solo-pestanas', enCodigo);
    raiz.parentElement.classList.toggle('con-pestanas', enCodigo);
    document.body.classList.toggle('modo-disenador', !enCodigo);
    $('dis-html').hidden = !(e.libre && e.vista === 'diseno');
    if (e.libre) { $('dis-cuerpo').hidden = $('dis-barra').hidden = $('dis-codigo').hidden = true; $('dis-estado').textContent = ''; }
    for (const v of raiz.querySelectorAll('[data-vista]')) v.classList.toggle('activa', v.dataset.vista === e.vista);
  }

  // Como «Export» de Jasper: los mismos datos y parámetros de la vista previa, en Word o Excel.
  async function exportarComo(formato, boton) {
    const b = e.b, f = fuenteBD();
    const cambios = Object.fromEntries(sucios(b.codigo).map((x) => [x.nombre, x.actual]));
    boton.disabled = true;
    registrar(`Exportando a ${formato.toUpperCase()}…`);
    try {
      const respuesta = await fetch('/api/ejecutar', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: b.codigo, cambios, formato, ...(f ? { fuente: f.fuente } : {}) }) });
      if (!respuesta.ok) throw new Error((await respuesta.json()).mensaje);
      const url = URL.createObjectURL(await respuesta.blob());
      const enlace = el('a', { href: url, download: decodeURIComponent(respuesta.headers.get('X-Nombre-Archivo') || 'reporte.' + formato) });
      enlace.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      registrar('Exportado: ' + enlace.download);
    } catch (error) {
      registrar('✕ ' + error.message);
    } finally {
      boton.disabled = false;
    }
  }

  async function pintarHtml() {
    const marco = $('dis-html'), b = e.b;
    const cambios = Object.fromEntries(sucios(b.codigo).map((x) => [x.nombre, x.actual]));
    const f = fuenteBD();
    try {
      const respuesta = await fetch('/api/ejecutar', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: b.codigo, cambios, salida: 'html', ...(f ? { fuente: f.fuente } : {}) }) });
      const texto = await respuesta.text();
      if (!respuesta.ok) throw new Error(JSON.parse(texto).mensaje);
      if (e.b === b) marco.srcdoc = texto;
    } catch (error) {
      if (e.b === b) marco.srcdoc = '<p style="font:13px sans-serif;color:#ac2424">' + String(error.message).replace(/[<&]/g, ' ') + '</p>';
    }
  }

  async function mostrar(b, libre = false) {
    if (!raiz) construir();
    const cambio = e.b !== b;
    e.b = b;
    e.libre = libre;
    raiz.hidden = false;
    if (libre) {
      if (cambio) { e.d = null; e.error = null; e.sel.clear(); e.banda = null; e.vista = 'diseno'; }
      $('dis-previa').hidden = e.vista !== 'previa';
      $('dis-consulta').hidden = e.vista !== 'consulta';
      disponerLibre();
      if (e.vista === 'diseno') pintarHtml();
      if (e.vista === 'consulta') window.consultaSQL.abrir($('dis-consulta'), codigo());
      return;
    }
    disponerLibre();
    document.body.classList.add('modo-disenador');
    await Promise.all([buffer(b.codigo, ARCHIVO_CONFIGURACION), buffer(b.codigo, ARCHIVO_EJEMPLO).catch(() => null)]);
    if (cambio) { e.atras = []; e.adelante = []; e.sel.clear(); e.banda = null; e.generados = null; e.ultimoTexto = null; e.esqAbiertos = null; }
    if (e.b !== b) return;
    if (e.ultimoTexto !== b.actual) { leer(b.actual); e.ultimoTexto = b.actual; }
    if (cambio) e.vista = 'diseno';
    $('dis-cuerpo').hidden = $('dis-barra').hidden = e.vista !== 'diseno';
    $('dis-codigo').hidden = e.vista !== 'codigo';
    $('dis-previa').hidden = e.vista !== 'previa';
    $('dis-consulta').hidden = e.vista !== 'consulta';
    if (e.vista === 'consulta') window.consultaSQL.abrir($('dis-consulta'), codigo());
    if (e.error) { mostrarError(); barra(); return; }
    if (e.vista === 'diseno') { dibujar(); propiedades(); paleta(); }
    barra();
  }

  function ocultar() {
    if (raiz) { raiz.hidden = true; raiz.parentElement.classList.remove('con-pestanas'); }
    document.body.classList.remove('modo-disenador');
  }

  // Un buffer cambió desde fuera del lienzo (deshacer del editor, disco, git).
  function alCambiarBuffer(b) {
    if (!activo() || !e.b || e.libre) return;
    if (b === e.b && b.actual !== e.ultimoTexto && e.vista === 'diseno') { leer(b.actual); e.ultimoTexto = b.actual; e.error ? mostrarError() : (dibujar(), propiedades()); barra(); }
    else if (b.codigo === e.b.codigo && b.nombre === ARCHIVO_CONFIGURACION && e.vista === 'diseno') { dibujar(); barra(); if (!e.sel.size && !e.banda && !document.activeElement.closest('#dis-props')) propiedades(); }
    else if (b.codigo === e.b.codigo && b.nombre === ARCHIVO_EJEMPLO && e.vista === 'diseno') refrescarCampos();
    if (e.vista === 'codigo' && b === e.b && e.archivoCodigo !== ARCHIVO) { clearTimeout(e.temporizadorCodigo); e.temporizadorCodigo = setTimeout(generarCodigo, 400); }
  }

  function refrescarCampos() {
    if (!activo()) return;
    if (e.libre) { if (e.vista === 'diseno') pintarHtml(); return; }
    if (!$('dis-campos')) return;
    arbolCampos($('dis-campos'));
    if (!e.sel.size && e.banda === 'detalle') propiedades();
  }
  function refrescarPaleta() { if (activo() && e.d && e.vista === 'diseno') paleta(); }

  window.disenador = { mostrar, ocultar, activo, alCambiarBuffer, alPrevia, alErrorPrevia, irAPrevia, refrescarCampos, refrescarPaleta };
})();
