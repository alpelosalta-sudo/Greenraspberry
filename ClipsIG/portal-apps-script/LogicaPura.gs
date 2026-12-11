/**
 * LogicaPura.gs — Lógica pura del Portal de Videos de Pádel (sin dependencias de Google).
 * Se ejecuta tanto en Google Apps Script (V8) como en Node.js para pruebas automatizadas.
 * Zona horaria del club: America/Argentina/Salta (UTC-3 permanente, sin horario de verano).
 */

var SALTA_OFFSET_MS = -3 * 60 * 60 * 1000;
var REGLAS_DEFAULTS = {
  RETENCION_DIAS: 30,
  HORA_APERTURA: 8,
  HORA_CIERRE: 2,
  MAX_HORAS_RANGO: 4,
  MAX_RESULTADOS: 100,
  TERMINOS_VERSION: '1.0'
};

var RUTAS_NO_USUARIO_IG = {
  p: true,
  reel: true,
  reels: true,
  tv: true,
  explore: true,
  accounts: true,
  direct: true,
  stories: true,
  share: true
};

/**
 * Escapa caracteres especiales HTML para prevenir XSS.
 */
function escaparHtml(texto) {
  if (texto === null || texto === undefined) return '';
  return String(texto)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Neutraliza fórmulas peligrosas al escribir texto de usuario en Google Sheets.
 */
function sanitizarParaSheets(valor) {
  if (valor === null || valor === undefined) return '';
  var texto = String(valor);
  if (!texto) return '';
  var primero = texto.charAt(0);
  if (primero === '=' || primero === '+' || primero === '-' || primero === '@' || primero === '\t' || primero === '\r') {
    return "'" + texto;
  }
  return texto;
}

/**
 * Formatea un entero con cero inicial a 2 dígitos.
 */
function pad2(n) {
  var num = Math.floor(Number(n) || 0);
  return (num < 10 ? '0' : '') + String(num);
}

/**
 * Convierte un Date (o timestamp ms) a componentes locales de Salta (UTC-3).
 */
function obtenerComponentesSalta(fechaRef) {
  var baseMs = fechaRef instanceof Date ? fechaRef.getTime() : (typeof fechaRef === 'number' ? fechaRef : Date.now());
  var shifted = new Date(baseMs + SALTA_OFFSET_MS);
  var anio = shifted.getUTCFullYear();
  var mes = shifted.getUTCMonth() + 1;
  var dia = shifted.getUTCDate();
  var hora = shifted.getUTCHours();
  var minuto = shifted.getUTCMinutes();
  var segundo = shifted.getUTCSeconds();
  return {
    anio: anio,
    mes: mes,
    dia: dia,
    hora: hora,
    minuto: minuto,
    segundo: segundo,
    fechaStr: anio + '-' + pad2(mes) + '-' + pad2(dia),
    horaStr: pad2(hora) + ':' + pad2(minuto) + ':' + pad2(segundo),
    timestampMs: baseMs
  };
}

/**
 * Valida que 'AAAA-MM-DD' exista realmente en el calendario y devuelve { anio, mes, dia }.
 */
function parsearFechaIso(fechaStr) {
  if (typeof fechaStr !== 'string') return null;
  var match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(fechaStr.trim());
  if (!match) return null;
  var anio = Number(match[1]);
  var mes = Number(match[2]);
  var dia = Number(match[3]);
  if (mes < 1 || mes > 12 || dia < 1 || dia > 31) return null;
  var test = new Date(Date.UTC(anio, mes - 1, dia));
  if (
    test.getUTCFullYear() !== anio ||
    test.getUTCMonth() !== (mes - 1) ||
    test.getUTCDate() !== dia
  ) {
    return null;
  }
  return { anio: anio, mes: mes, dia: dia };
}

/**
 * Suma días calendario a una fecha 'AAAA-MM-DD'.
 */
function sumarDiasFecha(fechaStr, dias) {
  var p = parsearFechaIso(fechaStr);
  if (!p) return null;
  var dt = new Date(Date.UTC(p.anio, p.mes - 1, p.dia + dias));
  return dt.getUTCFullYear() + '-' + pad2(dt.getUTCMonth() + 1) + '-' + pad2(dt.getUTCDate());
}

/**
 * Calcula diferencia en días enteros entre fechaB y fechaA ('AAAA-MM-DD').
 */
function diferenciaDias(fechaA, fechaB) {
  var a = parsearFechaIso(fechaA);
  var b = parsearFechaIso(fechaB);
  if (!a || !b) return NaN;
  var msA = Date.UTC(a.anio, a.mes - 1, a.dia);
  var msB = Date.UTC(b.anio, b.mes - 1, b.dia);
  return Math.round((msB - msA) / 86400000);
}

/**
 * Convierte fecha ('AAAA-MM-DD') y hora local de Salta (puede ser >= 24 para día siguiente)
 * a timestamp UTC en milisegundos.
 */
function saltaFechaHoraAMs(fechaStr, horaLocal, minuto, segundo) {
  var p = parsearFechaIso(fechaStr);
  if (!p) return NaN;
  var h = Number(horaLocal || 0);
  var m = Number(minuto || 0);
  var s = Number(segundo || 0);
  return Date.UTC(p.anio, p.mes - 1, p.dia, h, m, s) - SALTA_OFFSET_MS;
}

/**
 * Normaliza y valida un usuario de Instagram según las reglas de §6.1.
 * Acepta usuario plano, con @, o enlace https://instagram.com/usuario.
 */
function validarUsuarioInstagram(entrada, requerido) {
  var raw = entrada === null || entrada === undefined ? '' : String(entrada).trim();
  if (!raw) {
    if (requerido) {
      return {
        valido: false,
        vacio: true,
        usuario: '',
        error: 'Ingresá tu usuario de Instagram para que el club pueda etiquetarte.'
      };
    }
    return { valido: true, vacio: true, usuario: '', error: '' };
  }

  var candidato = raw;
  var urlMatch = /^(?:https?:\/\/)?(?:www\.)?(?:m\.)?instagram\.com\/([^?#]+)/i.exec(candidato);
  if (urlMatch) {
    var partes = urlMatch[1].split('/').filter(function (s) { return Boolean(s); });
    if (partes.length === 0) {
      return {
        valido: false,
        vacio: false,
        usuario: '',
        error: 'Ese enlace no incluye ningún usuario de Instagram. Escribí solo tu usuario (ej: juan.perez_10).'
      };
    }
    var seg0 = partes[0].toLowerCase();
    if (RUTAS_NO_USUARIO_IG[seg0]) {
      if (seg0 === 'stories' && partes.length >= 2) {
        candidato = partes[1];
      } else {
        return {
          valido: false,
          vacio: false,
          usuario: '',
          error: 'Pegaste un enlace de publicación, no de tu perfil. Escribí tu usuario (ej: juan.perez_10).'
        };
      }
    } else {
      candidato = partes[0];
    }
  } else if (/^https?:\/\//i.test(candidato) || candidato.indexOf('/') !== -1) {
    return {
      valido: false,
      vacio: false,
      usuario: '',
      error: 'Ese usuario no parece válido. Usá solo letras, números, puntos y guiones bajos (ej: juan.perez_10).'
    };
  }

  while (candidato.charAt(0) === '@') {
    candidato = candidato.slice(1);
  }
  candidato = candidato.trim().toLowerCase();

  if (!candidato || candidato.length > 30) {
    return {
      valido: false,
      vacio: false,
      usuario: '',
      error: 'Ese usuario no parece válido. Debe tener entre 1 y 30 caracteres (ej: juan.perez_10).'
    };
  }

  if (!/^[a-z0-9._]+$/.test(candidato)) {
    return {
      valido: false,
      vacio: false,
      usuario: '',
      error: 'Ese usuario no parece válido. Usá solo letras, números, puntos y guiones bajos (ej: juan.perez_10).'
    };
  }

  if (candidato.charAt(0) === '.' || candidato.charAt(candidato.length - 1) === '.' || candidato.indexOf('..') !== -1) {
    return {
      valido: false,
      vacio: false,
      usuario: '',
      error: 'Ese usuario no parece válido. No puede empezar ni terminar con punto, ni tener dos puntos seguidos.'
    };
  }

  return {
    valido: true,
    vacio: false,
    usuario: candidato,
    error: ''
  };
}

/**
 * Parsea el nombre '{CANCHA_ID}_{AAAA-MM-DD}_{HH-mm-ss}.mp4' o usa createdTime de respaldo.
 */
function parsearNombreVideo(nombreArchivo, fechaCreacionFallback) {
  var nombre = String(nombreArchivo || '').trim();
  var match = /^([A-Za-z0-9_-]+)_(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})\.[A-Za-z0-9]+$/.exec(nombre);

  if (match) {
    var canchaId = match[1];
    var fecha = match[2];
    var hh = Number(match[3]);
    var mm = Number(match[4]);
    var ss = Number(match[5]);
    var fechaValida = parsearFechaIso(fecha);
    if (fechaValida && hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59 && ss >= 0 && ss <= 59) {
      var horaStr = pad2(hh) + ':' + pad2(mm) + ':' + pad2(ss);
      return {
        valido: true,
        canchaId: canchaId,
        fecha: fecha,
        hora: horaStr,
        horaNum: hh,
        minutoNum: mm,
        segundoNum: ss,
        timestampMs: saltaFechaHoraAMs(fecha, hh, mm, ss),
        desdeNombre: true,
        advertencia: ''
      };
    }
  }

  if (fechaCreacionFallback !== undefined && fechaCreacionFallback !== null) {
    var fallbackMs = fechaCreacionFallback instanceof Date
      ? fechaCreacionFallback.getTime()
      : new Date(fechaCreacionFallback).getTime();
    if (!isNaN(fallbackMs)) {
      var comp = obtenerComponentesSalta(fallbackMs);
      return {
        valido: true,
        canchaId: null,
        fecha: comp.fechaStr,
        hora: comp.horaStr,
        horaNum: comp.hora,
        minutoNum: comp.minuto,
        segundoNum: comp.segundo,
        timestampMs: fallbackMs,
        desdeNombre: false,
        advertencia: 'El archivo "' + nombre + '" no respeta la convención {CANCHA}_{AAAA-MM-DD}_{HH-mm-ss}.mp4; se usó createdTime.'
      };
    }
  }

  return {
    valido: false,
    canchaId: null,
    fecha: '',
    hora: '',
    horaNum: -1,
    minutoNum: -1,
    segundoNum: -1,
    timestampMs: NaN,
    desdeNombre: false,
    advertencia: 'No se pudo determinar fecha/hora para "' + nombre + '".'
  };
}

/**
 * Devuelve la configuración horaria normalizada del club.
 * Si HORA_CIERRE <= HORA_APERTURA (ej: 08 a 02), el día operativo termina en HORA_CIERRE + 24 (26).
 */
function obtenerHorarioClub(config) {
  var cfg = config || {};
  var apertura = parseInt(cfg.HORA_APERTURA !== undefined ? cfg.HORA_APERTURA : REGLAS_DEFAULTS.HORA_APERTURA, 10);
  var cierre = parseInt(cfg.HORA_CIERRE !== undefined ? cfg.HORA_CIERRE : REGLAS_DEFAULTS.HORA_CIERRE, 10);
  var maxRango = parseInt(cfg.MAX_HORAS_RANGO !== undefined ? cfg.MAX_HORAS_RANGO : REGLAS_DEFAULTS.MAX_HORAS_RANGO, 10);
  var retencion = parseInt(cfg.RETENCION_DIAS !== undefined ? cfg.RETENCION_DIAS : REGLAS_DEFAULTS.RETENCION_DIAS, 10);

  if (isNaN(apertura) || apertura < 0 || apertura > 23) apertura = REGLAS_DEFAULTS.HORA_APERTURA;
  if (isNaN(cierre) || cierre < 0 || cierre > 24) cierre = REGLAS_DEFAULTS.HORA_CIERRE;
  if (isNaN(maxRango) || maxRango < 1 || maxRango > 12) maxRango = REGLAS_DEFAULTS.MAX_HORAS_RANGO;
  if (isNaN(retencion) || retencion < 1 || retencion > 365) retencion = REGLAS_DEFAULTS.RETENCION_DIAS;

  var cruzaMedianoche = cierre <= apertura;
  var horaFinDia = cruzaMedianoche ? cierre + 24 : cierre;

  return {
    horaApertura: apertura,
    horaCierre: cierre,
    horaFinDia: horaFinDia,
    cruzaMedianoche: cruzaMedianoche,
    maxHorasRango: maxRango,
    retencionDias: retencion
  };
}

/**
 * Formatea una hora entera de turno (ej. 24 -> '00:00 (del día siguiente)').
 */
function formatearHoraTurno(horaExtendida, incluirAclaracionDiaSig) {
  var h = Number(horaExtendida);
  var esDiaSig = h >= 24;
  var horaReloj = ((h % 24) + 24) % 24;
  var base = pad2(horaReloj) + ':00';
  if (esDiaSig && incluirAclaracionDiaSig !== false) {
    return base + ' del día siguiente';
  }
  return base;
}

/**
 * Calcula la fecha y el último turno finalizado por defecto según la hora actual en Salta.
 */
function obtenerValoresPorDefecto(config, ahoraRef) {
  var horario = obtenerHorarioClub(config);
  var ahora = obtenerComponentesSalta(ahoraRef);
  var fechaDefault = ahora.fechaStr;
  var horaEnJornada = ahora.hora;

  // Si es de madrugada antes del cierre (ej. 00:30 o 01:15 cuando cierra a las 02),
  // corresponde al día operativo que comenzó ayer.
  if (horario.cruzaMedianoche && ahora.hora < horario.horaCierre) {
    fechaDefault = sumarDiasFecha(ahora.fechaStr, -1);
    horaEnJornada = ahora.hora + 24;
  } else if (ahora.hora < horario.horaApertura) {
    // Antes de la apertura (ej. 07:15): mostramos el cierre de ayer
    fechaDefault = sumarDiasFecha(ahora.fechaStr, -1);
    horaEnJornada = horario.horaFinDia;
  }

  // Turno más recientemente finalizado (o en curso al arranque si acaba de abrir)
  var hasta = Math.min(horario.horaFinDia, Math.max(horario.horaApertura + 1, horaEnJornada));
  var desde = hasta - 1;
  if (desde < horario.horaApertura) {
    desde = horario.horaApertura;
    hasta = horario.horaApertura + 1;
  }

  return {
    hoySalta: ahora.fechaStr,
    fechaMinSalta: sumarDiasFecha(ahora.fechaStr, -horario.retencionDias),
    fechaDefault: fechaDefault,
    desdeDefault: desde,
    hastaDefault: hasta
  };
}

/**
 * Valida fecha y rango horario y calcula la ventana de búsqueda en ms + carpetas de fecha a consultar.
 */
function calcularVentanaBusqueda(fechaStr, desdeHora, hastaHora, config, ahoraRef) {
  var horario = obtenerHorarioClub(config);
  var ahora = obtenerComponentesSalta(ahoraRef);

  if (!parsearFechaIso(fechaStr)) {
    return { valido: false, error: 'Elegí una fecha válida.' };
  }

  var diffConHoy = diferenciaDias(fechaStr, ahora.fechaStr);
  if (diffConHoy < 0) {
    return { valido: false, error: 'No podés buscar videos en fechas futuras.' };
  }
  if (diffConHoy > horario.retencionDias) {
    return {
      valido: false,
      error: 'Solo guardamos videos de los últimos ' + horario.retencionDias + ' días.'
    };
  }

  if (desdeHora === '' || desdeHora === null || desdeHora === undefined ||
      hastaHora === '' || hastaHora === null || hastaHora === undefined) {
    return { valido: false, error: 'Elegí las horas "Desde" y "Hasta".' };
  }

  var desde = Number(desdeHora);
  var hasta = Number(hastaHora);
  if (!Number.isInteger(desde) || !Number.isInteger(hasta)) {
    return { valido: false, error: 'Elegí un rango horario en horas enteras.' };
  }

  if (desde < horario.horaApertura || hasta > horario.horaFinDia) {
    return {
      valido: false,
      error: 'El horario elegido está fuera del horario del club (' +
        formatearHoraTurno(horario.horaApertura, false) + ' a ' +
        formatearHoraTurno(horario.horaFinDia, horario.cruzaMedianoche) + ').'
    };
  }

  var duracion = hasta - desde;
  if (duracion < 1) {
    return { valido: false, error: 'La hora "Hasta" debe ser posterior a "Desde".' };
  }
  if (duracion > horario.maxHorasRango) {
    return {
      valido: false,
      error: 'Podés buscar hasta ' + horario.maxHorasRango + ' horas por vez.'
    };
  }

  var inicioMs = saltaFechaHoraAMs(fechaStr, desde, 0, 0);
  var finMs = saltaFechaHoraAMs(fechaStr, hasta, 0, 0);
  var limiteFuturoMs = ahora.timestampMs + 3600000; // hora actual + 1 h (§6.2)

  if (finMs > limiteFuturoMs) {
    return {
      valido: false,
      error: 'Ese horario todavía no ocurrió. Podés buscar como máximo hasta la próxima hora.'
    };
  }

  var fechaSiguiente = sumarDiasFecha(fechaStr, 1);
  var carpetasFecha = [];
  if (desde < 24) {
    carpetasFecha.push(fechaStr);
  }
  if (hasta > 24 && fechaSiguiente && carpetasFecha.indexOf(fechaSiguiente) === -1) {
    carpetasFecha.push(fechaSiguiente);
  }

  return {
    valido: true,
    error: '',
    fecha: fechaStr,
    desde: desde,
    hasta: hasta,
    duracion: duracion,
    inicioMs: inicioMs,
    finMs: finMs,
    carpetasFecha: carpetasFecha
  };
}

/**
 * Determina el título de turno horario para agrupar resultados (ej: "20:00 a 21:00").
 */
function calcularEtiquetaTurno(fechaBaseStr, clipTimestampMs) {
  var inicioDiaMs = saltaFechaHoraAMs(fechaBaseStr, 0, 0, 0);
  var diffHoras = Math.floor((clipTimestampMs - inicioDiaMs) / 3600000);
  var textoDesde = formatearHoraTurno(diffHoras, false);
  var textoHasta = formatearHoraTurno(diffHoras + 1, false);
  var sufijo = diffHoras >= 24 ? ' (día siguiente)' : '';
  return {
    orden: diffHoras,
    etiqueta: textoDesde + ' a ' + textoHasta + sufijo
  };
}

/**
 * Validación integral de Step 1 en servidor (§6.2).
 */
function validarBusquedaCompleta(payload, canchasActivas, config, ahoraRef) {
  var data = payload || {};
  var cfg = config || {};

  if (data.honeypot && String(data.honeypot).trim() !== '') {
    return { valido: false, error: 'Solicitud inválida.' };
  }

  var resIg = validarUsuarioInstagram(data.usuarioIg, false);
  if (!resIg.valido) {
    return { valido: false, campo: 'usuarioIg', error: resIg.error };
  }

  var canchaId = String(data.canchaId || '').trim();
  var canchaObj = null;
  var lista = Array.isArray(canchasActivas) ? canchasActivas : [];
  for (var i = 0; i < lista.length; i++) {
    if (String(lista[i].id) === canchaId && lista[i].activa !== false) {
      canchaObj = lista[i];
      break;
    }
  }
  if (!canchaObj) {
    return { valido: false, campo: 'canchaId', error: 'Elegí una cancha válida del club.' };
  }

  var resVentana = calcularVentanaBusqueda(
    String(data.fecha || '').trim(),
    Number(data.desde),
    Number(data.hasta),
    cfg,
    ahoraRef
  );
  if (!resVentana.valido) {
    return { valido: false, campo: 'rango', error: resVentana.error };
  }

  var acepta = data.aceptaTerminos === true || data.aceptaTerminos === 'true';
  if (!acepta) {
    return {
      valido: false,
      campo: 'aceptaTerminos',
      error: 'Tenés que leer y aceptar los Términos y Condiciones para continuar.'
    };
  }

  var versionEsperada = String(cfg.TERMINOS_VERSION !== undefined ? cfg.TERMINOS_VERSION : REGLAS_DEFAULTS.TERMINOS_VERSION).trim();
  var versionEnviada = String(data.terminosVersion || '').trim();
  if (versionEnviada !== versionEsperada) {
    return {
      valido: false,
      campo: 'aceptaTerminos',
      error: 'Los Términos y Condiciones se actualizaron. Recargá la página para aceptar la versión vigente.'
    };
  }

  return {
    valido: true,
    error: '',
    usuarioIg: resIg.usuario,
    cancha: canchaObj,
    ventana: resVentana,
    terminosVersion: versionEsperada
  };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    SALTA_OFFSET_MS: SALTA_OFFSET_MS,
    REGLAS_DEFAULTS: REGLAS_DEFAULTS,
    escaparHtml: escaparHtml,
    sanitizarParaSheets: sanitizarParaSheets,
    pad2: pad2,
    obtenerComponentesSalta: obtenerComponentesSalta,
    parsearFechaIso: parsearFechaIso,
    sumarDiasFecha: sumarDiasFecha,
    diferenciaDias: diferenciaDias,
    saltaFechaHoraAMs: saltaFechaHoraAMs,
    validarUsuarioInstagram: validarUsuarioInstagram,
    parsearNombreVideo: parsearNombreVideo,
    obtenerHorarioClub: obtenerHorarioClub,
    formatearHoraTurno: formatearHoraTurno,
    obtenerValoresPorDefecto: obtenerValoresPorDefecto,
    calcularVentanaBusqueda: calcularVentanaBusqueda,
    calcularEtiquetaTurno: calcularEtiquetaTurno,
    validarBusquedaCompleta: validarBusquedaCompleta
  };
}
