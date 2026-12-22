// Fuente de datos de una plantilla y administración de conexiones (estilo «Data Adapters» de Jasper).
// Las contraseñas no se escriben en plantillas, URLs ni almacenamiento local: solo viajan al servidor
// del estudio, que las guarda en memoria (sesión de 30 min) o, si el usuario lo pide, en su archivo
// local de conexiones.
(() => {
  const campo = (nombre) => $('bd-' + nombre);
  const cx = (nombre) => $('cx-' + nombre);
  const valor = (nombre) => campo(nombre).value;
  const dialogoBD = campo('dialogo');
  const dialogoCX = $('cx-dialogo');
  const ARCHIVO_FUENTE = 'fuente.json';
  const FICHAS_SQL = /'(?:[^']|'')*'|"(?:[^"]|"")*"|`[^`]*`|--[^\n]*|\/\*[\s\S]*?\*\/|::|\$P\{\s*([A-Za-z_]\w*)\s*\}|:([A-Za-z_]\w*)/g;
  let codigo, catalogo, sesion, ocupado = false;
  let modo = 'tabla', consultas = [{ sql: '', lista: '' }], actual = 0, parametros = {}, esquema = null;

  const el = (etiqueta, atributos = {}, ...hijos) => {
    const nodo = document.createElement(etiqueta);
    for (const [k, v] of Object.entries(atributos)) { if (k === 'text') nodo.textContent = v; else if (k === 'class') nodo.className = v; else nodo.setAttribute(k, v); }
    nodo.append(...hijos);
    return nodo;
  };

  function estadoBD(texto, error = false) {
    campo('estado').textContent = texto;
    campo('estado').classList.toggle('error', error);
  }

  function limpiar() {
    campo('previa').hidden = true;
    campo('previa').textContent = '';
    estadoBD('');
  }

  async function procesar(tarea) {
    if (ocupado) return;
    ocupado = true;
    limpiar();
    estadoBD('Consultando…');
    campo('cuerpo').inert = true;
    for (const boton of dialogoBD.querySelectorAll('.bd-pie button')) boton.disabled = true;
    try { await tarea(); }
    catch (error) { estadoBD(error.message, true); }
    finally {
      ocupado = false;
      campo('cuerpo').inert = false;
      for (const boton of dialogoBD.querySelectorAll('.bd-pie button')) boton.disabled = false;
    }
  }

  function consultar(accion, fuente, cuerpoExtra = {}) {
    return pedirJson('/api/conexiones', {
      method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: codigo || codigoActual(), accion, fuente, ...cuerpoExtra }),
    });
  }

  function opciones(nombre, lista, inicial) {
    const selector = campo(nombre);
    selector.replaceChildren(new Option(inicial, ''));
    for (const texto of lista) selector.append(new Option(texto, texto));
  }

  const perfilActual = () => catalogo.perfiles.find((p) => p.nombre === valor('conexion'));
  const tieneFuenteGuardada = (c) => !!plantillaDe(c)?.archivos.some((a) => a.nombre === ARCHIVO_FUENTE);

  // ── Empresa (adaptador del integrador) ────────────────────────────────

  async function listar(anterior = {}) {
    campo('registro').replaceChildren();
    const registros = await consultar('listar', { conexion: 'empresa', buscar: valor('buscar') });
    for (const registro of registros) campo('registro').append(new Option(registro.etiqueta, registro.id));
    if (anterior.id) campo('registro').value = anterior.id;
    estadoBD(registros.length ? registros.length + ' registros disponibles · Solo lectura' :
      'Sin coincidencias. Prueba otra búsqueda o selecciona otra conexión.');
  }

  // ── Modo tabla ────────────────────────────────────────────────────────

  async function cargarColumnas(anterior = {}) {
    campo('opciones').hidden = true;
    campo('campos').replaceChildren();
    const tabla = valor('tabla');
    if (!tabla) return estadoBD('Selecciona una tabla o vista.');
    const columnas = await consultar('columnas', { conexion: valor('conexion'), sesion, tabla });
    opciones('filtro', columnas, 'Sin filtro');
    opciones('orden', columnas, 'Sin ordenar');
    for (const k of ['filtro', 'valor', 'lista', 'orden']) campo(k).value = anterior[k] || '';
    for (const nombre of columnas) {
      const fila = document.createElement('label');
      const casilla = document.createElement('input');
      casilla.type = 'checkbox';
      casilla.value = nombre;
      casilla.checked = Object.hasOwn(anterior.campos || {}, nombre);
      const etiqueta = document.createElement('span');
      etiqueta.textContent = nombre;
      const destino = document.createElement('input');
      destino.value = casilla.checked ? anterior.campos[nombre] : nombre;
      destino.setAttribute('aria-label', 'Destino de ' + nombre);
      destino.oninput = () => { casilla.checked = true; };
      fila.append(casilla, etiqueta, destino);
      campo('campos').append(fila);
    }
    campo('opciones').hidden = false;
    estadoBD(columnas.length + ' columnas disponibles.');
  }

  // ── Modo consulta SQL ─────────────────────────────────────────────────

  function detectarParametros(sql) {
    const nombres = [];
    for (const m of sql.matchAll(FICHAS_SQL)) if ((m[1] || m[2]) && !nombres.includes(m[1] || m[2])) nombres.push(m[1] || m[2]);
    return nombres;
  }

  function guardarConsultaActual() {
    consultas[actual] = { sql: valor('sql'), lista: valor('destino').trim() };
  }

  function pintarConsultas() {
    const barra = campo('consultas');
    barra.replaceChildren();
    consultas.forEach((q, i) => {
      const pestana = el('button', { type: 'button', class: i === actual ? 'on' : '', text: 'Consulta ' + (i + 1) });
      pestana.onclick = () => { guardarConsultaActual(); actual = i; cargarConsultaActual(); };
      barra.append(pestana);
    });
    if (consultas.length < 8) {
      const mas = el('button', { type: 'button', text: '＋', title: 'Agregar otra consulta (por ejemplo, el detalle de un documento)' });
      mas.onclick = () => { guardarConsultaActual(); consultas.push({ sql: '', lista: consultas.length ? 'items' : '' }); actual = consultas.length - 1; cargarConsultaActual(); };
      barra.append(mas);
    }
    if (consultas.length > 1) {
      const quitar = el('button', { type: 'button', text: '✕', title: 'Quitar esta consulta' });
      quitar.onclick = () => { consultas.splice(actual, 1); actual = Math.max(0, actual - 1); cargarConsultaActual(); };
      barra.append(quitar);
    }
  }

  function cargarConsultaActual() {
    campo('sql').value = consultas[actual].sql;
    campo('destino').value = consultas[actual].lista;
    campo('rejilla').replaceChildren();
    pintarConsultas();
    pintarParametros();
  }

  function pintarParametros() {
    guardarConsultaActual();
    const nombres = [...new Set(consultas.flatMap((q) => detectarParametros(q.sql)))];
    const caja = campo('parametros');
    caja.replaceChildren();
    caja.hidden = !nombres.length;
    if (!nombres.length) return;
    caja.append(el('div', { class: 'bd-sub', text: 'Parámetros (se escriben :nombre en la consulta)' }));
    for (const nombre of nombres) {
      parametros[nombre] = parametros[nombre] || { tipo: 'texto', valor: '' };
      const tipo = el('select');
      for (const [v, t] of [['texto', 'Texto'], ['numero', 'Número'], ['fecha', 'Fecha']]) tipo.append(new Option(t, v));
      tipo.value = parametros[nombre].tipo;
      tipo.onchange = () => { parametros[nombre].tipo = tipo.value; entrada.type = tipo.value === 'fecha' ? 'date' : 'text'; };
      const entrada = el('input', { type: parametros[nombre].tipo === 'fecha' ? 'date' : 'text', 'aria-label': 'Valor de ' + nombre });
      entrada.value = parametros[nombre].valor;
      entrada.oninput = () => { parametros[nombre].valor = entrada.value; };
      caja.append(el('div', { class: 'bd-param' }, el('code', { text: ':' + nombre }), tipo, entrada));
    }
  }

  function parametrosDeConsultas() {
    const usados = new Set(consultas.flatMap((q) => detectarParametros(q.sql)));
    return Object.fromEntries(Object.entries(parametros).filter(([k, v]) => usados.has(k) || v.declarado).map(([k, v]) => [k, { tipo: v.tipo, valor: v.valor, ...(v.declarado ? { declarado: true } : {}) }]));
  }

  function cambiarModo(nuevo) {
    modo = nuevo;
    campo('modo-tabla').classList.toggle('on', modo === 'tabla');
    campo('modo-sql').classList.toggle('on', modo === 'sql');
    campo('panel-tabla').hidden = modo !== 'tabla';
    campo('panel-sql').hidden = modo !== 'sql';
    if (modo === 'sql') { cargarConsultaActual(); if (!esquema) cargarEsquema(); }
  }

  async function cargarEsquema() {
    esquema = [];
    campo('esquema').replaceChildren(el('div', { class: 'bd-sub', text: 'Cargando tablas…' }));
    try { esquema = await consultar('esquema', { conexion: valor('conexion'), sesion }); } catch (error) { esquema = null; campo('esquema').replaceChildren(el('div', { class: 'bd-sub', text: error.message })); return; }
    pintarEsquema();
  }

  function insertarEnSql(texto) {
    const area = campo('sql');
    const inicio = area.selectionStart, fin = area.selectionEnd;
    area.setRangeText(texto, inicio, fin, 'end');
    area.focus();
    pintarParametros();
  }

  function pintarEsquema() {
    const filtro = valor('buscar-esquema').trim().toLowerCase();
    const caja = campo('esquema');
    caja.replaceChildren();
    for (const { tabla, columnas } of esquema || []) {
      if (filtro && !tabla.toLowerCase().includes(filtro) && !columnas.some((c) => c.toLowerCase().includes(filtro))) continue;
      const detalle = el('details', {});
      detalle.open = !!filtro && columnas.length < 40;
      const resumen = el('summary', { text: tabla, title: 'Doble clic para insertar SELECT * FROM ' + tabla });
      resumen.ondblclick = (ev) => { ev.preventDefault(); detalle.open = !detalle.open; insertarEnSql(valor('sql').trim() ? tabla : `SELECT *\nFROM ${tabla}`); };
      detalle.append(resumen);
      for (const columna of columnas) {
        const c = el('div', { class: 'col', text: columna, title: 'Clic para insertar' });
        c.onclick = () => insertarEnSql(columna);
        detalle.append(c);
      }
      caja.append(detalle);
    }
    if (!caja.children.length) caja.append(el('div', { class: 'bd-sub', text: esquema && esquema.length ? 'Sin coincidencias.' : 'No hay tablas visibles.' }));
  }

  function fuenteSql() {
    guardarConsultaActual();
    if (consultas.some((q) => !q.sql.trim())) throw new Error('Escribe todas las consultas o quita las que sobran.');
    return { conexion: valor('conexion'), sesion, modo: 'sql', consultas: consultas.map((q) => ({ sql: q.sql.trim(), lista: q.lista })), parametros: parametrosDeConsultas() };
  }

  async function ejecutarVista() {
    guardarConsultaActual();
    if (!consultas[actual].sql.trim()) throw new Error('Escribe la consulta.');
    const respuesta = await consultar('consulta', { conexion: valor('conexion'), sesion, consultas: [{ sql: consultas[actual].sql.trim() }], parametros: parametrosDeConsultas() });
    const rejilla = campo('rejilla');
    rejilla.replaceChildren();
    const tabla = el('table', {}, el('thead', {}, el('tr', {}, ...respuesta.columnas.map((c) => el('th', { text: c })))));
    const cuerpo = el('tbody');
    for (const fila of respuesta.filas) {
      cuerpo.append(el('tr', {}, ...fila.map((v) => {
        const celda = el('td', { text: v === null ? 'NULL' : String(typeof v === 'object' ? JSON.stringify(v) : v).slice(0, 80) });
        if (v === null) celda.className = 'nulo';
        return celda;
      })));
    }
    tabla.append(cuerpo);
    rejilla.append(tabla);
    estadoBD(`${respuesta.columnas.length} columnas · ${respuesta.filas.length}${respuesta.truncado ? '+' : ''} filas (vista de las primeras ${respuesta.filas.length}). Los nombres de columna son los campos para la plantilla.`);
  }

  // ── Conectar ──────────────────────────────────────────────────────────

  async function conectar(anterior = {}) {
    campo('conectado').hidden = true;
    campo('clave-fila').hidden = true;
    opciones('tabla', [], 'Selecciona una tabla');
    const conexion = valor('conexion');
    let tablas;
    if (anterior.sesion) {
      try { sesion = anterior.sesion; tablas = await consultar('tablas', { conexion, sesion }); }
      catch { sesion = undefined; anterior = { ...anterior, sesion: undefined }; }
    }
    if (!tablas) {
      const perfil = perfilActual();
      if (perfil && perfil.motor !== 'sqlite' && !perfil.clave_guardada && !valor('clave')) {
        campo('clave-nombre').textContent = perfil.nombre;
        campo('clave-fila').hidden = false;
        campo('clave').focus();
        estadoBD('Esta conexión no guarda la contraseña: escríbela para conectar (dura 30 minutos).');
        return;
      }
      const respuesta = await consultar('conectar', { conexion, clave: valor('clave') });
      campo('clave').value = '';
      sesion = respuesta.sesion;
      tablas = respuesta.tablas;
    }
    campo('conectado').hidden = false;
    esquema = null;
    opciones('tabla', tablas, 'Selecciona una tabla');
    estadoBD('Conexión correcta · ' + tablas.length + ' tablas y vistas disponibles.');
    if (anterior.modo === 'sql') {
      consultas = (anterior.consultas || []).map((q) => ({ sql: q.sql || '', lista: q.lista || '' }));
      if (!consultas.length) consultas = [{ sql: '', lista: '' }];
      actual = 0;
      parametros = { ...(anterior.parametros || {}) };
      cambiarModo('sql');
    } else {
      cambiarModo('tabla');
      if (tablas.includes(anterior.tabla)) { campo('tabla').value = anterior.tabla; await cargarColumnas(anterior); }
    }
  }

  async function cambiarConexion(anterior = {}) {
    sesion = undefined;
    const conexion = valor('conexion');
    const empresa = conexion === 'empresa';
    campo('empresa').hidden = !empresa;
    campo('externa').hidden = empresa || !conexion;
    campo('conectado').hidden = true;
    campo('clave-fila').hidden = true;
    campo('clave').value = '';
    campo('opciones').hidden = true;
    esquema = null;
    if (!conexion) { estadoBD('Todavía no hay conexiones: crea la primera con «Administrar…».'); return; }
    if (empresa) {
      campo('proforma').hidden = catalogo.empresa.tipo !== 'proforma';
      campo('costeo').hidden = catalogo.empresa.tipo !== 'costeo';
      for (const k of ['buscar', 'cliente', 'atencion', 'cambio', 'utilidad', 'cantidad']) {
        campo(k).value = anterior[k] || (k === 'cantidad' ? '1' : '');
      }
      await listar(anterior);
    } else await conectar(anterior.conexion === conexion ? anterior : {});
  }

  function seleccionBD() {
    const conexion = valor('conexion');
    if (conexion === 'empresa') {
      if (!valor('registro')) throw new Error('Selecciona un registro disponible.');
      const fuente = { conexion, id: valor('registro'), buscar: valor('buscar') };
      for (const k of ['cliente', 'atencion', 'cantidad', 'cambio', 'utilidad']) {
        if (valor(k)) fuente[k] = valor(k);
      }
      return { fuente, etiqueta: catalogo.empresa.empresa + ' · ' + campo('registro').selectedOptions[0].text };
    }
    if (campo('conectado').hidden) throw new Error('Conecta primero con la base de datos.');
    if (modo === 'sql') {
      const fuente = fuenteSql();
      return { fuente, etiqueta: conexion + ' · ' + (fuente.consultas.length > 1 ? fuente.consultas.length + ' consultas SQL' : 'consulta SQL') };
    }
    if (campo('opciones').hidden) throw new Error('Selecciona una tabla.');
    const campos = Object.fromEntries(Array.from(campo('campos').querySelectorAll(':checked'),
      (entrada) => [entrada.value, entrada.parentElement.lastChild.value.trim()]));
    const fuente = { conexion, sesion, campos };
    for (const k of ['tabla', 'filtro', 'valor', 'orden', 'lista']) fuente[k] = valor(k);
    return { fuente, etiqueta: conexion + ' · ' + fuente.tabla };
  }

  // ── Fuente recordada en la plantilla (fuente.json) ────────────────────

  async function borrarFuenteGuardada(c) {
    if (tieneFuenteGuardada(c)) await pedirJson('/api/desvincular', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: c, nombre: ARCHIVO_FUENTE }) });
    estado.buffers.delete(clave(c, ARCHIVO_FUENTE));
  }

  async function guardarFuente(c, fuente) {
    const { sesion: _descartada, ...sinSesion } = fuente;
    const texto = JSON.stringify(sinSesion, null, 2) + '\n';
    await pedirJson('/api/guardar', { method: 'POST', headers: CABECERAS, body: JSON.stringify({ codigo: c, archivos: { [ARCHIVO_FUENTE]: texto } }) });
    estado.buffers.delete(clave(c, ARCHIVO_FUENTE));
  }

  window.cargarFuenteGuardada = async (c) => {
    if (fuentesBD.has(c) || !tieneFuenteGuardada(c)) return;
    try {
      const { contenido } = await pedirJson(`/api/archivo?codigo=${encodeURIComponent(c)}&nombre=${ARCHIVO_FUENTE}`);
      const fuente = JSON.parse(contenido);
      const etiqueta = `${fuente.conexion} · ${fuente.modo === 'sql' ? (fuente.consultas?.length > 1 ? fuente.consultas.length + ' consultas SQL' : 'consulta SQL') : fuente.tabla}`;
      fuentesBD.set(c, { fuente, etiqueta, recordada: true });
      consultar('datos', fuente, { codigo: c }).then((datos) => {
        const f = fuentesBD.get(c);
        if (f) { f.datos = datos; window.disenador?.refrescarCampos(); }
      }).catch(() => {});
    } catch { /* un fuente.json dañado no debe impedir abrir la plantilla */ }
  };

  // ── Diálogo «Fuente de datos» ─────────────────────────────────────────

  campo('abrir').onclick = () => procesar(async () => {
    codigo = codigoActual();
    const anterior = fuentesBD.get(codigo)?.fuente || {};
    campo('plantilla').textContent = codigo;
    campo('empresa').hidden = campo('externa').hidden = true;
    campo('conexion').replaceChildren();
    campo('recordar').checked = !!fuentesBD.get(codigo)?.recordada || tieneFuenteGuardada(codigo);
    dialogoBD.showModal();
    await refrescarCatalogo(anterior.conexion);
    await cambiarConexion(anterior);
  });

  async function refrescarCatalogo(preferida) {
    catalogo = await consultar('catalogo');
    const elegida = valor('conexion') || preferida;
    campo('conexion').replaceChildren();
    const empresa = catalogo.empresa;
    if (empresa) campo('conexion').append(new Option(
      (empresa.motor === 'postgresql' ? 'PostgreSQL' : empresa.motor) + ' · ' + empresa.empresa + ' · ' + empresa.nombre, 'empresa'));
    for (const perfil of catalogo.perfiles) {
      campo('conexion').append(new Option(perfil.nombre + ' · ' + catalogo.motores[perfil.motor].nombre, perfil.nombre));
    }
    if (!campo('conexion').options.length) campo('conexion').append(new Option('(sin conexiones)', ''));
    if (elegida && Array.from(campo('conexion').options).some((o) => o.value === elegida)) campo('conexion').value = elegida;
  }

  campo('cuerpo').oninput = (ev) => { if (!ev.target.closest('#bd-panel-sql, #bd-clave-fila')) limpiar(); };
  campo('conexion').onchange = () => procesar(() => cambiarConexion());
  campo('conectar').onclick = () => procesar(() => conectar());
  campo('clave').onkeydown = (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); campo('conectar').click(); } };
  campo('tabla').onchange = () => procesar(() => cargarColumnas());
  campo('listar').onclick = () => procesar(() => listar());
  campo('buscar').onkeydown = (ev) => { if (ev.key === 'Enter') campo('listar').click(); };
  campo('modo-tabla').onclick = () => cambiarModo('tabla');
  campo('modo-sql').onclick = () => cambiarModo('sql');
  campo('sql').oninput = () => pintarParametros();
  campo('sql').onkeydown = (ev) => {
    if (ev.key === 'Tab') { ev.preventDefault(); ev.target.setRangeText('  ', ev.target.selectionStart, ev.target.selectionEnd, 'end'); }
    else if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); campo('ejecutar-sql').click(); }
  };
  campo('destino').oninput = () => guardarConsultaActual();
  campo('buscar-esquema').oninput = pintarEsquema;
  campo('ejecutar-sql').onclick = () => procesar(ejecutarVista);
  campo('administrar').onclick = () => abrirAdministrador();
  campo('probar').onclick = () => procesar(async () => {
    const datos = await consultar('datos', seleccionBD().fuente);
    const texto = JSON.stringify(datos, (k, v) => typeof v === 'string' && v.length > 500 ? v.slice(0, 70) + '…' : v, 2);
    campo('previa').textContent = texto.slice(0, 12000) + (texto.length > 12000 ? '…' : '');
    campo('previa').hidden = false;
    estadoBD('Vista de datos · Los textos extensos se acortan solo aquí.');
    campo('previa').scrollIntoView({ block: 'nearest' });
  });

  async function aplicar(elegida) {
    const c = codigo;
    if (elegida) {
      if (elegida.fuente.conexion !== 'empresa') {
        elegida.datos = await consultar('datos', elegida.fuente);
        if (campo('recordar').checked) await guardarFuente(c, elegida.fuente);
        else await borrarFuenteGuardada(c);
        elegida.recordada = campo('recordar').checked;
      }
      fuentesBD.set(c, elegida);
    } else {
      fuentesBD.delete(c);
      await borrarFuenteGuardada(c);
    }
    await cargarArbol();
    dialogoBD.close();
    $('fuente').dataset.codigo = '';
    await cargarFuentes(c);
    window.disenador?.refrescarCampos();
    ejecutar();
  }
  campo('aplicar').onclick = () => procesar(async () => aplicar(seleccionBD()));
  campo('quitar').onclick = () => procesar(() => aplicar(null));
  campo('cerrar').onclick = () => dialogoBD.close();
  dialogoBD.onclose = () => {
    campo('clave').value = '';
    campo('registro').replaceChildren();
    limpiar();
  };

  // ── Administrador de conexiones ───────────────────────────────────────

  let editando = null;   // nombre de la conexión guardada que se edita, o null si es nueva

  function estadoCX(texto, error = false) {
    cx('estado').textContent = texto;
    cx('estado').classList.toggle('error', error);
  }

  function pintarListaCX() {
    const lista = cx('lista');
    lista.replaceChildren();
    for (const perfil of catalogo.perfiles) {
      const fila = el('button', { type: 'button', class: perfil.nombre === editando ? 'on' : '' },
        el('strong', { text: perfil.nombre }), el('small', { text: catalogo.motores[perfil.motor].nombre + (perfil.host ? ' · ' + perfil.host : perfil.archivo_nombre ? ' · ' + perfil.archivo_nombre : '') }));
      fila.onclick = () => editarPerfil(perfil);
      lista.append(fila);
    }
    if (!catalogo.perfiles.length) lista.append(el('div', { class: 'bd-sub', text: 'Aún no hay conexiones.' }));
  }

  function mostrarCamposMotor() {
    const motor = cx('motor').value;
    cx('red').hidden = motor === 'sqlite';
    cx('archivo').hidden = motor !== 'sqlite';
    cx('fila-esquema').hidden = motor !== 'postgresql';
    const disponible = catalogo.motores[motor];
    cx('instalar').hidden = disponible.disponible;
    cx('instalar').textContent = disponible.disponible ? '' : `Falta el controlador de ${disponible.nombre}: ${disponible.instalar}`;
    if (!editando || !cx('puerto').value) cx('puerto').value = motor === 'mysql' ? 3306 : 5432;
  }

  function nuevoPerfil() {
    editando = null;
    cx('form').reset();
    cx('nombre').readOnly = false;
    cx('host').value = '127.0.0.1';
    cx('esquema').value = 'public';
    cx('ssl').value = '';
    mostrarCamposMotor();
    cx('puerto').value = cx('motor').value === 'mysql' ? 3306 : 5432;
    cx('eliminar').hidden = true;
    estadoCX('');
    pintarListaCX();
    cx('nombre').focus();
  }

  function editarPerfil(perfil) {
    editando = perfil.nombre;
    cx('form').reset();
    cx('nombre').value = perfil.nombre;
    cx('nombre').readOnly = true;
    cx('motor').value = perfil.motor;
    cx('host').value = perfil.host || '127.0.0.1';
    cx('puerto').value = perfil.puerto || (perfil.motor === 'mysql' ? 3306 : 5432);
    cx('base').value = perfil.base || '';
    cx('usuario').value = perfil.usuario || '';
    cx('esquema').value = perfil.esquema || 'public';
    cx('ssl').value = perfil.ssl || '';
    cx('ruta').value = '';
    cx('ruta').placeholder = perfil.archivo_nombre ? `(sin cambios: ${perfil.archivo_nombre})` : 'C:\\datos\\mi-base.sqlite';
    cx('clave').placeholder = perfil.clave_guardada ? '(guardada; escribe otra para cambiarla)' : '';
    cx('guardar-clave').checked = perfil.clave_guardada;
    mostrarCamposMotor();
    cx('eliminar').hidden = false;
    estadoCX('');
    pintarListaCX();
  }

  function formularioPerfil() {
    const datos = { nombre: cx('nombre').value.trim(), motor: cx('motor').value };
    if (datos.motor === 'sqlite') datos.archivo = cx('ruta').value.trim();
    else Object.assign(datos, { host: cx('host').value.trim(), puerto: cx('puerto').value, base: cx('base').value.trim(), usuario: cx('usuario').value.trim(), ssl: cx('ssl').value });
    if (datos.motor === 'postgresql') datos.esquema = cx('esquema').value.trim();
    return datos;
  }

  async function operarCX(tarea) {
    for (const b of cx('form').querySelectorAll('button')) b.disabled = true;
    estadoCX('Procesando…');
    try { await tarea(); } catch (error) { estadoCX(error.message, true); }
    finally { for (const b of cx('form').querySelectorAll('button')) b.disabled = false; }
  }

  async function abrirAdministrador() {
    if (!dialogoCX.open) dialogoCX.showModal();
    if (!catalogo) catalogo = await consultar('catalogo');
    cx('motor').replaceChildren(...Object.entries(catalogo.motores).map(([k, v]) => new Option(v.nombre, k)));
    const actualBD = valor('conexion');
    const perfil = catalogo.perfiles.find((p) => p.nombre === actualBD);
    if (perfil) editarPerfil(perfil); else nuevoPerfil();
  }

  cx('motor').onchange = () => { if (!editando) cx('puerto').value = cx('motor').value === 'mysql' ? 3306 : 5432; mostrarCamposMotor(); };
  cx('nuevo').onclick = nuevoPerfil;
  cx('jasper').onclick = () => operarCX(async () => {
    const r = await consultar('perfil_importar_jasper');
    catalogo = await consultar('catalogo');
    const primera = catalogo.perfiles.find((p) => p.nombre === (r.importadas[0] || r.omitidas[0]?.nombre));
    if (primera) editarPerfil(primera); else nuevoPerfil();
    await refrescarCatalogo(primera?.nombre);
    estadoCX(r.importadas.length
      ? `✓ Importadas: ${r.importadas.join(', ')}. Se usa la contraseña guardada en Jaspersoft; pruébala con «Probar conexión».`
      : 'Sin conexiones nuevas: ' + r.omitidas.map((o) => `${o.nombre} (${o.motivo})`).join(', '));
  });
  cx('cerrar').onclick = () => dialogoCX.close();
  cx('probar').onclick = () => operarCX(async () => {
    const f = formularioPerfil();
    const fuente = f.motor === 'sqlite' && editando && !f.archivo
      ? { conexion: editando } : { perfil: { ...f, clave: cx('clave').value, clave_de: editando || undefined } };
    const r = await consultar('probar', fuente);
    estadoCX(`✓ Conexión correcta (${r.motor}) · ${r.tablas} tablas y vistas visibles.`);
  });
  cx('form').onsubmit = (ev) => {
    ev.preventDefault();
    operarCX(async () => {
      const perfil = { ...formularioPerfil(), clave: cx('clave').value, guardar_clave: cx('guardar-clave').checked };
      const guardado = await consultar('perfil_guardar', undefined, { perfil });
      catalogo = await consultar('catalogo');
      editando = guardado.nombre;
      cx('clave').value = '';
      editarPerfil(catalogo.perfiles.find((p) => p.nombre === guardado.nombre));
      estadoCX('✓ Conexión guardada.');
      await refrescarCatalogo(guardado.nombre);
      if (!dialogoBD.hidden) campo('conexion').value = guardado.nombre;
    });
  };
  cx('eliminar').onclick = () => operarCX(async () => {
    if (!confirm(`¿Eliminar la conexión «${editando}»? Las plantillas que la usan dejarán de leer datos hasta que elijas otra.`)) return;
    await consultar('perfil_borrar', undefined, { nombre: editando });
    catalogo = await consultar('catalogo');
    nuevoPerfil();
    await refrescarCatalogo();
    estadoCX('Conexión eliminada.');
  });
  dialogoCX.onclose = () => {
    cx('clave').value = '';
    if (dialogoBD.open) procesar(() => cambiarConexion());
  };
})();
