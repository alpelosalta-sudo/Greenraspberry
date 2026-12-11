/**
 * Codigo.gs — Puntos de entrada de la Web App (doGet) y endpoints llamados desde el navegador.
 */

var RATE_LIMIT_MAX_BUSQUEDAS = 25;
var RATE_LIMIT_VENTANA_SEG = 300; // 5 minutos
var CACHE_SESION_TTL_SEG = 1800; // 30 minutos

/**
 * Sirve la Web App principal o la página de Términos y Condiciones (?pagina=terminos).
 */
function doGet(e) {
  var params = (e && e.parameter) || {};
  var pagina = String(params.pagina || '').trim().toLowerCase();

  if (pagina === 'terminos') {
    var tplTerminos = HtmlService.createTemplateFromFile('Terminos');
    try {
      var datos = obtenerConfigYCanchas(false);
      tplTerminos.cfg = datos.config;
    } catch (err) {
      tplTerminos.cfg = {};
    }
    return tplTerminos.evaluate()
      .setTitle('Términos y Condiciones — Videos Pádel')
      .addMetaTag('viewport', 'width=device-width, initial-scale=1')
      .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.DEFAULT);
  }

  var tpl = HtmlService.createTemplateFromFile('Index');
  var datosIniciales = null;
  var errorInicial = '';
  try {
    datosIniciales = obtenerDatosPublicos(params.cancha || '');
  } catch (err) {
    errorInicial = 'El portal todavía no fue configurado. Ejecutá setup() en el editor de Apps Script.';
    registrarErrorSeguro('doGet', 'Error cargando datos iniciales del portal.', err.message);
  }

  var urlServicio = '';
  try {
    urlServicio = ScriptApp.getService().getUrl() || '';
  } catch (ignored) {
    urlServicio = '';
  }

  var urlTerminos = urlServicio ? (urlServicio + '?pagina=terminos') : '';
  tpl.datosInicialesJson = JSON.stringify(datosIniciales || {});
  tpl.errorInicialJson = JSON.stringify(errorInicial);
  tpl.urlTerminos = urlTerminos;
  tpl.urlTerminosJson = JSON.stringify(urlTerminos);

  var tituloClub = (datosIniciales && datosIniciales.club && datosIniciales.club.nombre)
    ? datosIniciales.club.nombre + ' — Videos de Pádel'
    : 'Portal de Videos de Pádel';

  return tpl.evaluate()
    .setTitle(tituloClub)
    .addMetaTag('viewport', 'width=device-width, initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.DEFAULT);
}

/**
 * Incluye parciales HTML (Estilos, Scripts) dentro de las plantillas.
 */
function include(nombreArchivo) {
  return HtmlService.createHtmlOutputFromFile(nombreArchivo).getContent();
}

/**
 * Control simple de abuso por sesión/cliente usando CacheService.
 */
function verificarLimiteBusquedas(claveCliente) {
  var cache = CacheService.getScriptCache();
  var key = 'RL_BUSQ_' + String(claveCliente || 'anon').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40);
  var actual = parseInt(cache.get(key) || '0', 10);
  if (!isNaN(actual) && actual >= RATE_LIMIT_MAX_BUSQUEDAS) {
    return false;
  }
  cache.put(key, String((isNaN(actual) ? 0 : actual) + 1), RATE_LIMIT_VENTANA_SEG);
  return true;
}

/**
 * Paso 1 -> Servidor: vuelve a validar todo, registra aceptación en Accesos y devuelve los clips.
 */
function buscarVideos(payload) {
  try {
    if (!payload || typeof payload !== 'object') {
      return { ok: false, error: 'Solicitud inválida. Recargá la página e intentá de nuevo.' };
    }

    if (!verificarLimiteBusquedas(payload.clientKey)) {
      return {
        ok: false,
        error: 'Hiciste muchas búsquedas seguidas. Esperá unos minutos e intentá de nuevo.'
      };
    }

    var datos = obtenerConfigYCanchas(false);
    var cfg = datos.config;
    var canchasActivas = filtrarCanchasActivas(datos.canchas);

    var validacion = validarBusquedaCompleta(payload, canchasActivas, cfg, new Date());
    if (!validacion.valido) {
      return {
        ok: false,
        campo: validacion.campo || '',
        error: validacion.error
      };
    }

    var busqueda = buscarClipsEnDrive(validacion.cancha.id, validacion.ventana, cfg);
    if (busqueda.advertencias && busqueda.advertencias.length > 0) {
      for (var w = 0; w < Math.min(10, busqueda.advertencias.length); w++) {
        registrarErrorSeguro(
          'parsearNombreVideo',
          'Archivo con nombre fuera de convención',
          busqueda.advertencias[w].archivo + ': ' + busqueda.advertencias[w].detalle
        );
      }
    }

    var sessionId = Utilities.getUuid().slice(0, 12);
    var expiraMs = Date.now() + (CACHE_SESION_TTL_SEG * 1000);
    var token = firmarTokenSesion({
      sessionId: sessionId,
      canchaId: validacion.cancha.id,
      canchaNombre: validacion.cancha.nombre,
      fecha: validacion.ventana.fecha,
      terminosVersion: validacion.terminosVersion,
      expiraMs: expiraMs
    });

    // Guarda en caché el mapa exacto de clips autorizados para esta sesión (§9)
    var mapaClips = {};
    for (var i = 0; i < busqueda.clips.length; i++) {
      var c = busqueda.clips[i];
      mapaClips[c.id] = {
        id: c.id,
        nombre: c.nombre,
        fecha: c.fecha,
        hora: c.hora,
        previewUrl: c.previewUrl,
        descargaUrl: c.descargaUrl
      };
    }
    CacheService.getScriptCache().put(
      'SESION_' + sessionId,
      JSON.stringify(mapaClips),
      CACHE_SESION_TTL_SEG
    );

    registrarAcceso({
      sessionId: sessionId,
      usuarioIg: validacion.usuarioIg,
      canchaTexto: validacion.cancha.id + ' – ' + validacion.cancha.nombre,
      fecha: validacion.ventana.fecha,
      desdeTexto: formatearHoraTurno(validacion.ventana.desde, validacion.ventana.desde >= 24),
      hastaTexto: formatearHoraTurno(validacion.ventana.hasta, validacion.ventana.hasta >= 24),
      terminosVersion: validacion.terminosVersion,
      cantidadResultados: busqueda.clips.length,
      userAgent: payload.userAgent || ''
    });

    return {
      ok: true,
      sessionId: sessionId,
      sessionToken: token,
      usuarioIg: validacion.usuarioIg,
      cancha: validacion.cancha,
      rangoTexto: formatearHoraTurno(validacion.ventana.desde, validacion.ventana.desde >= 24) +
        ' a ' +
        formatearHoraTurno(validacion.ventana.hasta, validacion.ventana.hasta >= 24),
      fecha: validacion.ventana.fecha,
      clips: busqueda.clips
    };
  } catch (err) {
    registrarErrorSeguro('buscarVideos', 'Error interno buscando videos.', err.stack || err.message);
    return {
      ok: false,
      error: 'Ocurrió un inconveniente al buscar tus videos. Intentá de nuevo en unos segundos.'
    };
  }
}

/**
 * Paso 2 -> Servidor: valida token de sesión, Instagram obligatorio y registra pedidos sin duplicar.
 */
function solicitarPublicacion(payload) {
  try {
    if (!payload || typeof payload !== 'object') {
      return { ok: false, error: 'Solicitud inválida.' };
    }
    if (payload.honeypot && String(payload.honeypot).trim() !== '') {
      return { ok: false, error: 'Solicitud inválida.' };
    }

    var tokenInfo = verificarTokenSesion(payload.sessionToken);
    if (!tokenInfo || tokenInfo.sessionId !== payload.sessionId) {
      return {
        ok: false,
        error: 'Tu sesión de búsqueda venció. Volvé a buscar tus videos para enviar el pedido.'
      };
    }

    var resIg = validarUsuarioInstagram(payload.usuarioIg, true);
    if (!resIg.valido) {
      return { ok: false, campo: 'usuarioIg', error: resIg.error };
    }

    var idsSolicitados = Array.isArray(payload.clipIds) ? payload.clipIds : [];
    if (idsSolicitados.length === 0) {
      return { ok: false, error: 'Elegí al menos un video para enviar el pedido.' };
    }

    var rawMapa = CacheService.getScriptCache().get('SESION_' + tokenInfo.sessionId);
    if (!rawMapa) {
      return {
        ok: false,
        error: 'Tu sesión de búsqueda venció. Volvé a presionar "Continuar" para actualizar la lista.'
      };
    }
    var mapaAutorizado = JSON.parse(rawMapa);

    // Solo acepta clips que fueron devueltos en el Paso 1 de esta misma sesión (§9)
    var clipsValidos = [];
    var vistos = {};
    for (var i = 0; i < idsSolicitados.length; i++) {
      var id = String(idsSolicitados[i] || '').trim();
      if (!id || vistos[id] || !mapaAutorizado[id]) continue;
      vistos[id] = true;
      clipsValidos.push(mapaAutorizado[id]);
    }

    if (clipsValidos.length === 0) {
      return {
        ok: false,
        error: 'Los videos elegidos no corresponden a esta búsqueda. Volvé a buscarlos e intentá de nuevo.'
      };
    }

    var datos = obtenerConfigYCanchas(false);
    var resRegistro = registrarPedidosPublicacion(
      resIg.usuario,
      tokenInfo.canchaId + ' – ' + tokenInfo.canchaNombre,
      tokenInfo.fecha,
      clipsValidos,
      tokenInfo.terminosVersion,
      datos.config
    );

    var mensaje = '¡Listo! Pediste publicar ' + clipsValidos.length +
      (clipsValidos.length === 1 ? ' video' : ' videos') +
      '. Si el club ' + (clipsValidos.length === 1 ? 'lo sube' : 'los sube') +
      ', te va a etiquetar como @' + resIg.usuario + '.';
    if (resRegistro.agregados === 0 && resRegistro.yaExistian > 0) {
      mensaje = '¡Listo! Esos ' + resRegistro.yaExistian + ' video(s) ya estaban pedidos para @' + resIg.usuario + '.';
    }

    return {
      ok: true,
      agregados: resRegistro.agregados,
      yaExistian: resRegistro.yaExistian,
      usuarioIg: resIg.usuario,
      mensaje: mensaje
    };
  } catch (err) {
    registrarErrorSeguro('solicitarPublicacion', 'Error registrando pedido de publicación.', err.stack || err.message);
    return {
      ok: false,
      error: 'No pudimos guardar tu pedido en este momento. Intentá nuevamente en unos segundos.'
    };
  }
}
