/**
 * Config.gs — Configuración centralizada en Google Sheets, caché y secretos de sesión.
 */

var NOMBRE_PLANILLA = 'Videos Pádel – Gestión';
var NOMBRE_CARPETA_RAIZ_DEFAULT = 'Videos Padel';
var PROP_SPREADSHEET_ID = 'VIDEOS_PADEL_SHEET_ID';
var PROP_HMAC_SECRET = 'VIDEOS_PADEL_HMAC_SECRET';
var ZONA_HORARIA = 'America/Argentina/Salta';
var CACHE_CONFIG_KEY = 'PORTAL_PADEL_CONFIG_CANCHAS_V1';
var CACHE_TTL_CONFIG = 180; // 3 minutos

var CONFIG_INICIAL = [
  ['CARPETA_RAIZ_ID', '', 'ID de la carpeta privada "Videos Padel" en Google Drive (se completa sola al ejecutar setup).'],
  ['RETENCION_DIAS', '30', 'Cantidad de días que se conservan los videos y pueden buscarse en el portal.'],
  ['HORA_APERTURA', '8', 'Hora de apertura del club (entero 0-23, ej: 8 para las 08:00).'],
  ['HORA_CIERRE', '2', 'Hora de cierre del club (entero 0-24; ej: 2 para las 02:00 de la madrugada).'],
  ['MAX_HORAS_RANGO', '4', 'Cantidad máxima de horas permitidas por búsqueda (por defecto 4).'],
  ['MAX_RESULTADOS', '100', 'Cantidad máxima de clips devueltos por búsqueda (por defecto 100).'],
  ['TERMINOS_VERSION', '1.0', 'Versión vigente de los Términos y Condiciones (ej: 1.0).'],
  ['NOMBRE_CLUB', 'Club de Pádel Salta', 'Nombre visible del club en el portal y en los Términos.'],
  ['INSTAGRAM_CLUB', '@clubpadelsalta', 'Usuario de Instagram del club.'],
  ['LOGO_CLUB_URL', '', 'URL pública (HTTPS) del logo del club (opcional; si queda vacío solo se muestra el nombre).'],
  ['EMAIL_AVISOS', '', 'Email donde llegan avisos de nuevos pedidos de publicación (opcional).'],
  ['AVISO_NUEVOS_PEDIDOS', 'NO', 'Cuándo avisar por email: NO, INMEDIATO o RESUMEN_DIARIO.'],
  ['RAZON_SOCIAL', '[RAZÓN SOCIAL]', 'Razón social o titular legal del complejo (se muestra en Términos y Condiciones).'],
  ['CUIT', '[CUIT]', 'CUIT del titular (se muestra en Términos y Condiciones).'],
  ['DOMICILIO', '[DOMICILIO]', 'Domicilio legal en Salta (se muestra en Términos y Condiciones).'],
  ['EMAIL_CONTACTO', '[EMAIL DE CONTACTO]', 'Email de contacto legal y de reclamos (se muestra en Términos y Condiciones).'],
  ['FECHA_PUBLICACION_TERMINOS', '[FECHA DE PUBLICACIÓN]', 'Fecha de vigencia de los Términos y Condiciones (ej: 10/12/2026).']
];

/**
 * Obtiene la planilla de gestión desde la propiedad guardada o desde la planilla activa.
 */
function obtenerPlanilla() {
  var props = PropertiesService.getScriptProperties();
  var sheetId = props.getProperty(PROP_SPREADSHEET_ID);
  if (sheetId) {
    try {
      return SpreadsheetApp.openById(sheetId);
    } catch (err) {
      // Si se borró o perdió acceso, intenta con la activa
    }
  }
  var activa = SpreadsheetApp.getActiveSpreadsheet();
  if (activa) {
    props.setProperty(PROP_SPREADSHEET_ID, activa.getId());
    return activa;
  }
  throw new Error('Falta ejecutar la función setup() para crear la planilla "Videos Pádel – Gestión".');
}

/**
 * Lee las hojas Config y Canchas usando CacheService (3 minutos) para carga rápida en 4G.
 */
function obtenerConfigYCanchas(forzarRefresco) {
  var cache = CacheService.getScriptCache();
  if (!forzarRefresco) {
    var cached = cache.get(CACHE_CONFIG_KEY);
    if (cached) {
      try {
        return JSON.parse(cached);
      } catch (e) {
        // Ignora caché corrupta y recarga desde Sheets
      }
    }
  }

  var ss = obtenerPlanilla();
  var hojaConfig = ss.getSheetByName('Config');
  var hojaCanchas = ss.getSheetByName('Canchas');
  if (!hojaConfig || !hojaCanchas) {
    throw new Error('La planilla no tiene las hojas Config o Canchas. Ejecutá setup() nuevamente.');
  }

  var config = {};
  var filasConfig = hojaConfig.getDataRange().getValues();
  for (var i = 1; i < filasConfig.length; i++) {
    var clave = String(filasConfig[i][0] || '').trim();
    if (!clave) continue;
    var valor = filasConfig[i][1];
    config[clave] = valor === null || valor === undefined ? '' : String(valor).trim();
  }

  var canchas = [];
  var filasCanchas = hojaCanchas.getDataRange().getValues();
  for (var j = 1; j < filasCanchas.length; j++) {
    var id = String(filasCanchas[j][0] || '').trim();
    if (!id) continue;
    var nombre = String(filasCanchas[j][1] || id).trim();
    var activaTexto = String(filasCanchas[j][2] || 'NO').trim().toUpperCase();
    var orden = Number(filasCanchas[j][3]);
    canchas.push({
      id: id,
      nombre: nombre,
      activa: activaTexto === 'SI' || activaTexto === 'SÍ' || activaTexto === 'TRUE' || activaTexto === '1',
      orden: isNaN(orden) ? (j + 100) : orden
    });
  }

  canchas.sort(function (a, b) {
    return a.orden - b.orden;
  });

  var resultado = { config: config, canchas: canchas };
  try {
    cache.put(CACHE_CONFIG_KEY, JSON.stringify(resultado), CACHE_TTL_CONFIG);
  } catch (err) {
    // Si supera el tamaño de caché, continúa sin bloquear
  }
  return resultado;
}

/**
 * Limpia la caché de configuración y canchas.
 */
function limpiarCacheConfig() {
  CacheService.getScriptCache().remove(CACHE_CONFIG_KEY);
}

/**
 * Devuelve solo las canchas activas ordenadas.
 */
function filtrarCanchasActivas(canchas) {
  return (canchas || []).filter(function (c) {
    return c.activa === true;
  });
}

/**
 * Prepara los datos seguros que necesita el navegador (sin IDs internos ni emails privados).
 */
function obtenerDatosPublicos(canchaQuery) {
  var datos = obtenerConfigYCanchas(false);
  var cfg = datos.config;
  var canchasActivas = filtrarCanchasActivas(datos.canchas);
  var defaults = obtenerValoresPorDefecto(cfg, new Date());

  var canchaPreseleccionada = '';
  if (canchaQuery) {
    var limpia = String(canchaQuery).trim();
    for (var i = 0; i < canchasActivas.length; i++) {
      if (canchasActivas[i].id === limpia) {
        canchaPreseleccionada = limpia;
        break;
      }
    }
  }
  if (!canchaPreseleccionada && canchasActivas.length === 1) {
    canchaPreseleccionada = canchasActivas[0].id;
  }

  var horario = obtenerHorarioClub(cfg);
  return {
    club: {
      nombre: cfg.NOMBRE_CLUB || 'Club de Pádel',
      instagram: cfg.INSTAGRAM_CLUB || '',
      logoUrl: cfg.LOGO_CLUB_URL || ''
    },
    reglas: {
      horaApertura: horario.horaApertura,
      horaCierre: horario.horaCierre,
      horaFinDia: horario.horaFinDia,
      cruzaMedianoche: horario.cruzaMedianoche,
      maxHorasRango: horario.maxHorasRango,
      retencionDias: horario.retencionDias,
      terminosVersion: cfg.TERMINOS_VERSION || REGLAS_DEFAULTS.TERMINOS_VERSION
    },
    canchas: canchasActivas.map(function (c) {
      return { id: c.id, nombre: c.nombre };
    }),
    canchaPreseleccionada: canchaPreseleccionada,
    defaults: defaults
  };
}

/**
 * Obtiene o crea la clave secreta usada para firmar tokens de sesión.
 */
function obtenerSecretoHmac() {
  var props = PropertiesService.getScriptProperties();
  var secreto = props.getProperty(PROP_HMAC_SECRET);
  if (!secreto) {
    secreto = Utilities.getUuid() + '-' + Utilities.getUuid();
    props.setProperty(PROP_HMAC_SECRET, secreto);
  }
  return secreto;
}

/**
 * Firma un payload de sesión con HMAC-SHA256.
 */
function firmarTokenSesion(datosToken) {
  var json = JSON.stringify(datosToken);
  var payloadB64 = Utilities.base64EncodeWebSafe(Utilities.newBlob(json).getBytes());
  var sigBytes = Utilities.computeHmacSha256Signature(payloadB64, obtenerSecretoHmac());
  var sigB64 = Utilities.base64EncodeWebSafe(sigBytes);
  return payloadB64 + '.' + sigB64;
}

/**
 * Verifica un token de sesión firmado y valida expiración.
 */
function verificarTokenSesion(token) {
  if (!token || typeof token !== 'string' || token.indexOf('.') === -1) {
    return null;
  }
  var partes = token.split('.');
  if (partes.length !== 2) return null;

  var payloadB64 = partes[0];
  var sigRecibida = partes[1];
  var sigEsperada = Utilities.base64EncodeWebSafe(
    Utilities.computeHmacSha256Signature(payloadB64, obtenerSecretoHmac())
  );

  // Comparación en tiempo constante
  if (sigRecibida.length !== sigEsperada.length) return null;
  var diff = 0;
  for (var i = 0; i < sigRecibida.length; i++) {
    diff |= sigRecibida.charCodeAt(i) ^ sigEsperada.charCodeAt(i);
  }
  if (diff !== 0) return null;

  try {
    var jsonStr = Utilities.newBlob(Utilities.base64DecodeWebSafe(payloadB64)).getDataAsString('UTF-8');
    var parsed = JSON.parse(jsonStr);
    if (!parsed || !parsed.expiraMs || Date.now() > Number(parsed.expiraMs)) {
      return null;
    }
    return parsed;
  } catch (e) {
    return null;
  }
}

/**
 * Formatea una fecha Date en hora local de Salta para guardar en Sheets.
 */
function formatearFechaHoraSalta(fecha) {
  return Utilities.formatDate(fecha || new Date(), ZONA_HORARIA, 'yyyy-MM-dd HH:mm:ss');
}
