// Pestaña «Consulta» del diseñador (como «Dataset and Query» de Jasper): el SQL del reporte a la vista,
// sus parámetros $P{…}, los campos que devuelve y una vista de las filas. Se guarda en fuente.json.
(() => {
  const ARCHIVO = 'fuente.json';
  const FICHAS = /'(?:[^']|'')*'|"(?:[^"]|"")*"|`[^`]*`|--[^\n]*|\/\*[\s\S]*?\*\/|::|\$P\{\s*([A-Za-z_]\w*)\s*\}|:([A-Za-z_]\w*)/g;
  const borradores = new Map();  // código de plantilla → lo editado, aunque no se haya guardado
  let nodos, editor, codigoActivo, suprimir = false;

  const el = (etiqueta, atributos = {}, ...hijos) => {
    const nodo = document.createElement(etiqueta);
    for (const [k, v] of Object.entries(atributos)) { if (k === 'text') nodo.textContent = v; else if (k === 'class') nodo.className = v; else nodo.setAttribute(k, v); }
    nodo.append(...hijos);
    return nodo;
  };
  const pedir = (accion, fuente) => pedirJson('/api/conexiones', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: codigoActivo, accion, fuente }) });
  const borrador = () => borradores.get(codigoActivo);
  const consultaActual = () => borrador().consultas[borrador().indice];
  const nombresDe = (consultas) => [...new Set(consultas.flatMap((q) => [...q.sql.matchAll(FICHAS)].map((m) => m[1] || m[2]).filter(Boolean)))];

  function avisar(texto, error = false) {
    nodos.estado.textContent = texto;
    nodos.estado.classList.toggle('error', error);
  }

  async function leer(codigo) {
    let fuente = fuentesBD.get(codigo)?.fuente;
    if (!fuente && plantillaDe(codigo)?.archivos.some((a) => a.nombre === ARCHIVO)) {
      const { contenido } = await pedirJson(`/api/archivo?codigo=${encodeURIComponent(codigo)}&nombre=${ARCHIVO}`);
      fuente = JSON.parse(contenido);
    }
    const sql = fuente?.modo === 'sql';
    return {
      conexion: fuente?.conexion || '',
      consultas: sql && fuente.consultas?.length ? fuente.consultas.map((q) => ({ sql: q.sql || '', lista: q.lista || '' })) : [{ sql: '', lista: 'filas' }],
      parametros: JSON.parse(JSON.stringify((sql && fuente.parametros) || {})),
      indice: 0, sucio: false,
    };
  }

  function construir(sitio) {
    nodos = {
      conexion: el('select', { 'aria-label': 'Conexión' }),
      consulta: el('select', { 'aria-label': 'Consulta' }),
      lista: el('input', { placeholder: 'cabecera', title: 'Nombre de la lista donde caen las filas (p. ej. filas). Vacío: una sola fila de cabecera', size: '10' }),
      ejecutar: el('button', { class: 'dis-boton dis-ejecutar', type: 'button', text: '▶ Leer campos', title: 'Ejecuta la consulta (Ctrl+Enter)' }),
      guardar: el('button', { class: 'dis-boton', type: 'button', text: 'Guardar consulta', title: 'Guarda en fuente.json (Ctrl+S)' }),
      estado: el('span', { class: 'consulta-estado', role: 'status' }),
      sql: el('div', { class: 'consulta-sql' }),
      parametros: el('div', { class: 'consulta-parametros' }),
      campos: el('div', { class: 'consulta-campos' }),
      filas: el('div', { class: 'consulta-filas' }),
    };
    sitio.append(
      el('div', { class: 'consulta-barra' }, el('label', {}, 'Conexión ', nodos.conexion), el('label', {}, nodos.consulta), el('label', {}, 'Lista ', nodos.lista),
        nodos.ejecutar, nodos.guardar, nodos.estado),
      el('div', { class: 'consulta-cuerpo' }, nodos.sql, el('aside', { class: 'consulta-lado' }, el('h4', { text: 'Parámetros' }), nodos.parametros, el('h4', { text: 'Campos' }), nodos.campos)),
      nodos.filas);

    const cambiar = (texto) => { if (suprimir) return; consultaActual().sql = texto; borrador().sucio = true; pintarParametros(); avisar('Sin guardar'); };
    if (estado.monaco) {
      const m = estado.monaco.editor.create(nodos.sql, { language: 'sql', automaticLayout: true, minimap: { enabled: false }, fontSize: 13, tabSize: 2, scrollBeyondLastLine: false });
      m.onDidChangeModelContent(() => cambiar(m.getValue()));
      m.addCommand(estado.monaco.KeyMod.CtrlCmd | estado.monaco.KeyCode.KeyS, guardar);
      m.addCommand(estado.monaco.KeyMod.CtrlCmd | estado.monaco.KeyCode.Enter, probar);
      editor = { poner: (t) => { suprimir = true; m.setValue(t); suprimir = false; } };
    } else {
      const area = el('textarea', { spellcheck: 'false', 'aria-label': 'Consulta SQL' });
      area.addEventListener('input', () => cambiar(area.value));
      nodos.sql.append(area);
      editor = { poner: (t) => { area.value = t; } };
    }
    nodos.conexion.onchange = () => { borrador().conexion = nodos.conexion.value; borrador().sucio = true; avisar('Sin guardar'); };
    nodos.lista.oninput = () => { consultaActual().lista = nodos.lista.value.trim(); borrador().sucio = true; avisar('Sin guardar'); };
    nodos.consulta.onchange = () => {
      const b = borrador();
      if (nodos.consulta.value === 'nueva') { b.consultas.push({ sql: '', lista: '' }); b.indice = b.consultas.length - 1; } else b.indice = Number(nodos.consulta.value);
      mostrarConsulta();
    };
    nodos.ejecutar.onclick = probar;
    nodos.guardar.onclick = guardar;
  }

  function pintarParametros() {
    const b = borrador();
    const nombres = nombresDe(b.consultas);
    nodos.parametros.replaceChildren();
    if (!nombres.length) nodos.parametros.append(el('div', { class: 'dis-vacio', text: 'Escribe $P{NOMBRE} en la consulta.' }));
    for (const nombre of nombres) {
      const p = (b.parametros[nombre] = b.parametros[nombre] || { tipo: 'texto', valor: '', declarado: true });
      const tipo = el('select', { 'aria-label': 'Tipo de ' + nombre });
      for (const [v, t] of [['texto', 'Texto'], ['numero', 'Número'], ['fecha', 'Fecha']]) tipo.append(new Option(t, v));
      tipo.value = p.tipo;
      tipo.onchange = () => { p.tipo = tipo.value; b.sucio = true; };
      const valor = el('input', { 'aria-label': 'Valor de ' + nombre, placeholder: 'valor' });
      valor.value = p.valor ?? '';
      valor.oninput = () => { p.valor = valor.value; b.sucio = true; };
      nodos.parametros.append(el('div', { class: 'consulta-param' }, el('code', { text: nombre }), tipo, valor));
    }
  }

  function mostrarConsulta() {
    const b = borrador();
    nodos.consulta.replaceChildren(...b.consultas.map((q, i) => new Option('Consulta ' + (i + 1), i)), new Option('＋ Otra consulta', 'nueva'));
    nodos.consulta.value = b.indice;
    nodos.lista.value = consultaActual().lista;
    editor.poner(consultaActual().sql);
    nodos.campos.replaceChildren(el('div', { class: 'dis-vacio', text: 'Pulsa «Leer campos».' }));
    nodos.filas.replaceChildren();
    pintarParametros();
  }

  async function probar() {
    const sql = consultaActual().sql.trim();
    if (!sql) return avisar('Escribe la consulta.', true);
    if (!borrador().conexion) return avisar('Elige una conexión.', true);
    avisar('Consultando…');
    try {
      const r = await pedir('consulta', { conexion: borrador().conexion, consultas: [{ sql }], parametros: borrador().parametros });
      nodos.campos.replaceChildren(...r.columnas.map((c, i) => {
        const ejemplo = r.filas[0]?.[i];
        return el('div', { class: 'consulta-campo' }, el('span', { text: c }), el('small', { text: typeof ejemplo === 'number' ? 'número' : typeof ejemplo === 'boolean' ? 'sí/no' : 'texto' }));
      }));
      nodos.filas.replaceChildren(el('table', {}, el('thead', {}, el('tr', {}, ...r.columnas.map((c) => el('th', { text: c })))),
        el('tbody', {}, ...r.filas.map((f) => el('tr', {}, ...f.map((v) => el('td', { text: v === null ? 'NULL' : String(typeof v === 'object' ? JSON.stringify(v) : v).slice(0, 80) })))))));
      avisar(`✓ ${r.columnas.length} campos · ${r.filas.length}${r.truncado ? '+' : ''} filas`);
    } catch (error) {
      nodos.filas.replaceChildren();
      avisar('✕ ' + error.message, true);
    }
  }

  async function guardar() {
    const b = borrador(), codigo = codigoActivo;
    if (!b.conexion) return avisar('Elige una conexión.', true);
    if (b.consultas.some((q) => !q.sql.trim())) return avisar('Hay una consulta vacía.', true);
    const usados = new Set(nombresDe(b.consultas));
    const parametros = Object.fromEntries(Object.entries(b.parametros).filter(([n, p]) => usados.has(n) || p.declarado));
    const fuente = { conexion: b.conexion, modo: 'sql', consultas: b.consultas.map((q) => ({ sql: q.sql.trim(), lista: q.lista })), parametros };
    try {
      await pedirJson('/api/guardar', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo, archivos: { [ARCHIVO]: JSON.stringify(fuente, null, 2) + '\n' } }) });
      estado.buffers.delete(clave(codigo, ARCHIVO));
      fuentesBD.set(codigo, { fuente, etiqueta: fuente.conexion + ' · consulta SQL', recordada: true });
      b.sucio = false;
      await cargarArbol();
      $('fuente').dataset.codigo = '';
      await cargarFuentes(codigo);
      avisar('✓ Guardada en fuente.json');
    } catch (error) {
      avisar('✕ ' + error.message, true);
    }
  }

  async function abrir(sitio, codigo) {
    if (!nodos) construir(sitio);
    codigoActivo = codigo;
    try {
      if (!borradores.get(codigo)?.sucio) borradores.set(codigo, await leer(codigo));
      const { perfiles } = await pedir('catalogo');
      const b = borrador();
      nodos.conexion.replaceChildren(new Option('(elige)', ''), ...perfiles.map((p) => new Option(p.nombre, p.nombre)));
      if (b.conexion && !perfiles.some((p) => p.nombre === b.conexion)) nodos.conexion.append(new Option(b.conexion + ' (sin configurar)', b.conexion));
      nodos.conexion.value = b.conexion;
      mostrarConsulta();
      avisar(b.sucio ? 'Sin guardar' : '');
    } catch (error) {
      avisar('✕ ' + error.message, true);
    }
  }

  window.consultaSQL = { abrir };
})();
