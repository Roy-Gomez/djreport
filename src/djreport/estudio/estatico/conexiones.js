// Los registros y credenciales no se escriben en plantillas, URLs ni almacenamiento local.
(() => {
  const campo = nombre => $('bd-' + nombre);
  const valor = nombre => campo(nombre).value;
  const dialogoBD = campo('dialogo');
  let codigo, catalogo, sesion, ocupado = false;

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

  function consultar(accion, fuente) {
    return pedirJson('/api/conexiones', {
      method:'POST', headers:CABECERAS, body:JSON.stringify({codigo, accion, fuente}),
    });
  }

  function opciones(nombre, lista, inicial) {
    const selector = campo(nombre);
    selector.replaceChildren(new Option(inicial,''));
    for (const texto of lista) selector.append(new Option(texto,texto));
  }

  async function listar(anterior = {}) {
    campo('registro').replaceChildren();
    const registros = await consultar('listar', {conexion:'empresa',buscar:valor('buscar')});
    for (const registro of registros) {
      campo('registro').append(new Option(registro.etiqueta, registro.id));
    }
    if (anterior.id) campo('registro').value = anterior.id;
    estadoBD(registros.length ? registros.length + ' registros disponibles · Solo lectura' :
      'Sin coincidencias. Prueba otra búsqueda o selecciona otra conexión.');
  }

  async function cargarColumnas(anterior = {}) {
    campo('opciones').hidden = true;
    campo('campos').replaceChildren();
    const tabla = valor('tabla');
    if (!tabla) return estadoBD('Selecciona una tabla o vista.');
    const columnas = await consultar('columnas', {conexion:valor('conexion'),sesion,tabla});
    opciones('filtro',columnas,'Sin filtro');
    opciones('orden',columnas,'Sin ordenar');
    for (const k of ['filtro','valor','lista','orden']) campo(k).value = anterior[k] || '';
    for (const nombre of columnas) {
      const fila = document.createElement('label');
      const casilla = document.createElement('input');
      casilla.type = 'checkbox';
      casilla.value = nombre;
      casilla.checked = Object.hasOwn(anterior.campos || {},nombre);
      const etiqueta = document.createElement('span');
      etiqueta.textContent = nombre;
      const destino = document.createElement('input');
      destino.value = casilla.checked ? anterior.campos[nombre] : nombre;
      destino.setAttribute('aria-label','Destino de ' + nombre);
      destino.oninput = () => { casilla.checked = true; };
      fila.append(casilla,etiqueta,destino);
      campo('campos').append(fila);
    }
    campo('opciones').hidden = false;
    estadoBD(columnas.length + ' columnas disponibles.');
  }

  async function conectar(anterior = {}) {
    campo('opciones').hidden = true;
    opciones('tabla',[],'Selecciona una tabla');
    const conexion = valor('conexion');
    let tablas;
    if (conexion === 'postgresql' && !anterior.sesion) {
      const perfil = {conexion};
      for (const k of ['base','usuario','clave','puerto','esquema']) perfil[k] = valor(k);
      campo('clave').value = '';
      const respuesta = await consultar('conectar',perfil);
      sesion = respuesta.sesion;
      tablas = respuesta.tablas;
    } else {
      sesion = anterior.sesion;
      tablas = await consultar('tablas',{conexion,sesion});
    }
    opciones('tabla',tablas,'Selecciona una tabla');
    estadoBD('Conexión correcta · ' + tablas.length + ' tablas y vistas disponibles.');
    if (tablas.includes(anterior.tabla)) {
      campo('tabla').value = anterior.tabla;
      await cargarColumnas(anterior);
    }
  }

  async function cambiarConexion(anterior = {}) {
    sesion = undefined;
    const conexion = valor('conexion');
    const empresa = conexion === 'empresa';
    campo('empresa').hidden = !empresa;
    campo('externa').hidden = empresa;
    campo('credenciales').hidden = conexion !== 'postgresql';
    campo('clave').value = '';
    campo('opciones').hidden = true;
    opciones('tabla',[],'Conecta primero');
    if (empresa) {
      campo('proforma').hidden = catalogo.empresa.tipo !== 'proforma';
      campo('costeo').hidden = catalogo.empresa.tipo !== 'costeo';
      for (const k of ['buscar','cliente','atencion','cambio','utilidad','cantidad']) {
        campo(k).value = anterior[k] || (k === 'cantidad' ? '1' : '');
      }
      await listar(anterior);
    } else if (conexion !== 'postgresql' || anterior.sesion) await conectar(anterior);
    else estadoBD('Usa una cuenta de solo lectura. La sesión dura 30 minutos.');
  }

  function seleccionBD() {
    const conexion = valor('conexion');
    if (conexion === 'empresa') {
      if (!valor('registro')) throw new Error('Selecciona un registro disponible.');
      const fuente = {conexion, id:valor('registro'), buscar:valor('buscar')};
      for (const k of ['cliente','atencion','cantidad','cambio','utilidad']) {
        if (valor(k)) fuente[k] = valor(k);
      }
      return {fuente, etiqueta:catalogo.empresa.empresa + ' · ' + campo('registro').selectedOptions[0].text};
    }
    if (campo('opciones').hidden) throw new Error('Conecta y selecciona una tabla.');
    const campos = Object.fromEntries(Array.from(campo('campos').querySelectorAll(':checked'),
      entrada => [entrada.value,entrada.parentElement.lastChild.value.trim()]));
    const fuente = {conexion,sesion,campos};
    for (const k of ['tabla','filtro','valor','orden','lista']) fuente[k] = valor(k);
    return {fuente, etiqueta:(conexion === 'postgresql' ? 'PostgreSQL' : conexion) + ' · ' + fuente.tabla};
  }

  campo('abrir').onclick = () => procesar(async () => {
    codigo = codigoActual();
    const anterior = fuentesBD.get(codigo)?.fuente || {};
    campo('plantilla').textContent = codigo;
    campo('empresa').hidden = campo('externa').hidden = true;
    campo('conexion').replaceChildren();
    dialogoBD.showModal();
    catalogo = await consultar('catalogo');
    const empresa = catalogo.empresa;
    if (empresa) campo('conexion').append(new Option(
      (empresa.motor === 'postgresql' ? 'PostgreSQL' : empresa.motor) + ' · ' + empresa.empresa + ' · ' + empresa.nombre, 'empresa'));
    for (const perfil of catalogo.perfiles) {
      campo('conexion').append(new Option(perfil.nombre + ' · ' + perfil.motor,perfil.nombre));
    }
    campo('conexion').append(new Option('PostgreSQL local · Nueva conexión','postgresql'));
    if (anterior.conexion && Array.from(campo('conexion').options).some(o=>o.value===anterior.conexion)) {
      campo('conexion').value = anterior.conexion;
    }
    await cambiarConexion(anterior);
  });

  campo('cuerpo').oninput = limpiar;
  campo('conexion').onchange = () => procesar(() => cambiarConexion());
  campo('conectar').onclick = () => procesar(() => conectar());
  campo('tabla').onchange = () => procesar(() => cargarColumnas());
  campo('listar').onclick = () => procesar(() => listar());
  campo('buscar').onkeydown = e => { if (e.key === 'Enter') campo('listar').click(); };
  campo('probar').onclick = () => procesar(async () => {
    const datos = await consultar('datos',seleccionBD().fuente);
    const texto = JSON.stringify(datos,(k,v) => typeof v === 'string' && v.length > 500
      ? v.slice(0,70) + '…' : v,2);
    campo('previa').textContent = texto.slice(0,12000) + (texto.length > 12000 ? '…' : '');
    campo('previa').hidden = false;
    estadoBD('Vista de datos · Los textos extensos se acortan solo aquí.');
    campo('previa').scrollIntoView({block:'nearest'});
  });

  function aplicar(elegida) {
    if (elegida) fuentesBD.set(codigo,elegida);
    else fuentesBD.delete(codigo);
    dialogoBD.close();
    $('fuente').dataset.codigo = '';
    cargarFuentes(codigo);
    ejecutar();
  }
  campo('aplicar').onclick = () => {
    try { aplicar(seleccionBD()); } catch (error) { estadoBD(error.message,true); }
  };
  campo('quitar').onclick = () => aplicar(null);
  campo('cerrar').onclick = () => dialogoBD.close();
  dialogoBD.onclose = () => {
    campo('clave').value = '';
    campo('registro').replaceChildren();
    limpiar();
  };
})();