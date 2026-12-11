/**
 * SheetsService.gs — Creación de la planilla "Videos Pádel – Gestión",
 * registros con LockService, deduplicación, avisos por email y datos de prueba.
 */

var ENCABEZADOS_CONFIG = ['Clave', 'Valor', 'Descripción'];
var ENCABEZADOS_CANCHAS = ['ID', 'Nombre visible', 'Activa (SI/NO)', 'Orden'];
var ENCABEZADOS_ACCESOS = [
  'Fecha y hora',
  'ID de sesión',
  'Usuario IG',
  'Cancha',
  'Fecha del partido',
  'Desde',
  'Hasta',
  'Acepta T&C (SI)',
  'Versión T&C',
  'Cantidad de resultados',
  'Navegador (user agent abreviado)'
];
var ENCABEZADOS_PUBLICACIONES = [
  'ID pedido',
  'Fecha y hora del pedido',
  'Usuario IG',
  'Perfil IG',
  'Cancha',
  'Fecha del partido',
  'Hora del clip',
  'Nombre del archivo',
  'Ver video',
  'Descargar',
  'Estado',
  'Publicado por',
  'Fecha de publicación',
  'Link de la publicación',
  'Notas',
  'Versión T&C'
];
var ENCABEZADOS_ERRORES = ['Fecha y hora', 'Función', 'Mensaje', 'Detalle'];

/**
 * Crea y da formato a la planilla "Videos Pádel – Gestión" y ubica/crea la carpeta raíz en Drive.
 * Ejecutar UNA SOLA VEZ desde el editor de Apps Script.
 */
function setup() {
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var props = PropertiesService.getScriptProperties();
    var ss = null;
    var sheetIdGuardado = props.getProperty(PROP_SPREADSHEET_ID);

    if (sheetIdGuardado) {
      try {
        ss = SpreadsheetApp.openById(sheetIdGuardado);
      } catch (e) {
        ss = null;
      }
    }
    if (!ss) {
      ss = SpreadsheetApp.getActiveSpreadsheet();
    }
    if (!ss) {
      ss = SpreadsheetApp.create(NOMBRE_PLANILLA);
    } else if (ss.getName() !== NOMBRE_PLANILLA) {
      ss.rename(NOMBRE_PLANILLA);
    }

    props.setProperty(PROP_SPREADSHEET_ID, ss.getId());
    obtenerSecretoHmac();

    var hojaConfig = asegurarHojaConEncabezado(ss, 'Config', ENCABEZADOS_CONFIG, '#1e3a8a');
    inicializarHojaConfig(hojaConfig);

    var hojaCanchas = asegurarHojaConEncabezado(ss, 'Canchas', ENCABEZADOS_CANCHAS, '#0f766e');
    inicializarHojaCanchas(hojaCanchas);

    var hojaAccesos = asegurarHojaConEncabezado(ss, 'Accesos', ENCABEZADOS_ACCESOS, '#334155');
    hojaAccesos.autoResizeColumns(1, ENCABEZADOS_ACCESOS.length);

    var hojaPublicaciones = asegurarHojaConEncabezado(ss, 'Publicaciones', ENCABEZADOS_PUBLICACIONES, '#be185d');
    formatearHojaPublicaciones(hojaPublicaciones);

    var hojaErrores = asegurarHojaConEncabezado(ss, 'Errores', ENCABEZADOS_ERRORES, '#991b1b');
    hojaErrores.setColumnWidth(1, 160);
    hojaErrores.setColumnWidth(2, 180);
    hojaErrores.setColumnWidth(3, 300);
    hojaErrores.setColumnWidth(4, 420);

    // Elimina la hoja inicial "Hoja 1" / "Sheet1" si quedó vacía y existen nuestras hojas
    var nombresDefault = ['Hoja 1', 'Sheet1', 'Hoja1'];
    for (var i = 0; i < nombresDefault.length; i++) {
      var sobra = ss.getSheetByName(nombresDefault[i]);
      if (sobra && ss.getSheets().length > 1) {
        ss.deleteSheet(sobra);
      }
    }

    // Ubica o crea la carpeta "Videos Padel" en Google Drive si CARPETA_RAIZ_ID está vacío
    asegurarCarpetaRaizEnConfig(hojaConfig);
    limpiarCacheConfig();

    var url = ss.getUrl();
    Logger.log('Setup completado correctamente.');
    Logger.log('Planilla: ' + url);
    return { ok: true, spreadsheetUrl: url, spreadsheetId: ss.getId() };
  } finally {
    lock.releaseLock();
  }
}

function asegurarHojaConEncabezado(ss, nombre, encabezados, colorHex) {
  var hoja = ss.getSheetByName(nombre);
  if (!hoja) {
    hoja = ss.insertSheet(nombre);
  }
  if (hoja.getLastRow() === 0) {
    hoja.getRange(1, 1, 1, encabezados.length).setValues([encabezados]);
  } else {
    hoja.getRange(1, 1, 1, encabezados.length).setValues([encabezados]);
  }
  var rangoHeader = hoja.getRange(1, 1, 1, encabezados.length);
  rangoHeader
    .setFontWeight('bold')
    .setBackground(colorHex)
    .setFontColor('#ffffff')
    .setVerticalAlignment('middle');
  hoja.setFrozenRows(1);
  hoja.setRowHeight(1, 32);
  return hoja;
}

function inicializarHojaConfig(hoja) {
  var existentes = {};
  var lastRow = hoja.getLastRow();
  if (lastRow > 1) {
    var valores = hoja.getRange(2, 1, lastRow - 1, 1).getValues();
    for (var i = 0; i < valores.length; i++) {
      var k = String(valores[i][0] || '').trim();
      if (k) existentes[k] = i + 2;
    }
  }

  var nuevas = [];
  for (var j = 0; j < CONFIG_INICIAL.length; j++) {
    if (!existentes[CONFIG_INICIAL[j][0]]) {
      nuevas.push(CONFIG_INICIAL[j]);
    }
  }
  if (nuevas.length > 0) {
    hoja.getRange(hoja.getLastRow() + 1, 1, nuevas.length, 3).setValues(nuevas);
  }

  // Validación desplegable para AVISO_NUEVOS_PEDIDOS
  var filas = hoja.getRange(2, 1, Math.max(1, hoja.getLastRow() - 1), 1).getValues();
  for (var r = 0; r < filas.length; r++) {
    if (String(filas[r][0]).trim() === 'AVISO_NUEVOS_PEDIDOS') {
      var reglaAviso = SpreadsheetApp.newDataValidation()
        .requireValueInList(['NO', 'INMEDIATO', 'RESUMEN_DIARIO'], true)
        .setAllowInvalid(false)
        .build();
      hoja.getRange(r + 2, 2).setDataValidation(reglaAviso);
      break;
    }
  }

  hoja.setColumnWidth(1, 240);
  hoja.setColumnWidth(2, 260);
  hoja.setColumnWidth(3, 520);
}

function inicializarHojaCanchas(hoja) {
  if (hoja.getLastRow() <= 1) {
    hoja.getRange(2, 1, 2, 4).setValues([
      ['A', 'Cancha 1 – Pádel', 'SI', 1],
      ['B', 'Cancha 2 – Pádel', 'SI', 2]
    ]);
  }
  var reglaSiNo = SpreadsheetApp.newDataValidation()
    .requireValueInList(['SI', 'NO'], true)
    .setAllowInvalid(false)
    .build();
  hoja.getRange(2, 3, 50, 1).setDataValidation(reglaSiNo);
  hoja.setColumnWidth(1, 90);
  hoja.setColumnWidth(2, 240);
  hoja.setColumnWidth(3, 130);
  hoja.setColumnWidth(4, 90);
}

function formatearHojaPublicaciones(hoja) {
  var colEstado = 11; // Columna K: Estado
  var reglaEstado = SpreadsheetApp.newDataValidation()
    .requireValueInList(['Pendiente', 'Publicado', 'Descartado'], true)
    .setAllowInvalid(false)
    .build();
  var rangoEstado = hoja.getRange(2, colEstado, 500, 1);
  rangoEstado.setDataValidation(reglaEstado);

  var reglasFormato = [
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('Pendiente')
      .setBackground('#FEF3C7')
      .setFontColor('#92400E')
      .setRanges([rangoEstado])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('Publicado')
      .setBackground('#D1FAE5')
      .setFontColor('#065F46')
      .setRanges([rangoEstado])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenTextEqualTo('Descartado')
      .setBackground('#E5E7EB')
      .setFontColor('#374151')
      .setRanges([rangoEstado])
      .build()
  ];
  hoja.setConditionalFormatRules(reglasFormato);

  // Filtro básico en fila 1 (las filas nuevas también se insertan arriba en la fila 2)
  if (!hoja.getFilter()) {
    hoja.getRange(1, 1, Math.max(2, hoja.getLastRow()), ENCABEZADOS_PUBLICACIONES.length).createFilter();
  }

  var anchos = [120, 155, 145, 145, 130, 120, 100, 220, 105, 105, 115, 130, 145, 220, 220, 95];
  for (var i = 0; i < anchos.length; i++) {
    hoja.setColumnWidth(i + 1, anchos[i]);
  }
}

function asegurarCarpetaRaizEnConfig(hojaConfig) {
  var datos = hojaConfig.getDataRange().getValues();
  for (var i = 1; i < datos.length; i++) {
    if (String(datos[i][0]).trim() === 'CARPETA_RAIZ_ID') {
      var actual = String(datos[i][1] || '').trim();
      if (!actual) {
        var carpeta = obtenerOCrearCarpetaRaiz(NOMBRE_CARPETA_RAIZ_DEFAULT);
        hojaConfig.getRange(i + 1, 2).setValue(carpeta.getId());
        Logger.log('CARPETA_RAIZ_ID asignada a "' + carpeta.getName() + '": ' + carpeta.getId());
      }
      break;
    }
  }
}

/**
 * Registra una búsqueda válida en la hoja Accesos como constancia de aceptación de T&C.
 */
function registrarAcceso(datosAcceso) {
  var lock = LockService.getScriptLock();
  lock.waitLock(15000);
  try {
    var ss = obtenerPlanilla();
    var hoja = ss.getSheetByName('Accesos');
    if (!hoja) throw new Error('Falta la hoja Accesos.');

    var ua = String(datosAcceso.userAgent || '').slice(0, 140);
    var fila = [
      formatearFechaHoraSalta(new Date()),
      sanitizarParaSheets(datosAcceso.sessionId),
      sanitizarParaSheets(datosAcceso.usuarioIg ? '@' + datosAcceso.usuarioIg : ''),
      sanitizarParaSheets(datosAcceso.canchaTexto),
      sanitizarParaSheets(datosAcceso.fecha),
      sanitizarParaSheets(datosAcceso.desdeTexto),
      sanitizarParaSheets(datosAcceso.hastaTexto),
      'SI',
      sanitizarParaSheets(datosAcceso.terminosVersion),
      Number(datosAcceso.cantidadResultados || 0),
      sanitizarParaSheets(ua)
    ];

    hoja.insertRowBefore(2);
    hoja.getRange(2, 1, 1, fila.length).setValues([fila]);
  } finally {
    lock.releaseLock();
  }
}

/**
 * Inserta pedidos de publicación arriba de Publicaciones evitando duplicados (usuario + archivo).
 */
function registrarPedidosPublicacion(usuarioIg, canchaTexto, fechaPartido, clipsSeleccionados, terminosVersion, config) {
  var lock = LockService.getScriptLock();
  lock.waitLock(15000);
  try {
    var ss = obtenerPlanilla();
    var hoja = ss.getSheetByName('Publicaciones');
    if (!hoja) throw new Error('Falta la hoja Publicaciones.');

    // Mapa de duplicados existentes: usuario_normalizado|nombre_archivo
    var existentes = {};
    var lastRow = hoja.getLastRow();
    if (lastRow > 1) {
      var prev = hoja.getRange(2, 3, lastRow - 1, 6).getValues(); // C (Usuario IG) .. H (Nombre del archivo)
      for (var i = 0; i < prev.length; i++) {
        var uExist = String(prev[i][0] || '').trim().replace(/^@/, '').toLowerCase();
        var archExist = String(prev[i][5] || '').trim();
        if (uExist && archExist) {
          existentes[uExist + '|' + archExist] = true;
        }
      }
    }

    var ahoraStr = formatearFechaHoraSalta(new Date());
    var nuevos = [];
    var yaExistian = 0;

    for (var j = 0; j < clipsSeleccionados.length; j++) {
      var clip = clipsSeleccionados[j];
      var claveDup = usuarioIg + '|' + clip.nombre;
      if (existentes[claveDup]) {
        yaExistian++;
        continue;
      }
      existentes[claveDup] = true;

      var idPedido = 'PED-' + Utilities.formatDate(new Date(), ZONA_HORARIA, 'yyMMddHHmmss') + '-' + Math.floor(100 + Math.random() * 900);
      var urlPerfil = 'https://instagram.com/' + usuarioIg;

      nuevos.push([
        idPedido,
        ahoraStr,
        sanitizarParaSheets('@' + usuarioIg),
        '=HYPERLINK("' + urlPerfil + '","@' + usuarioIg + '")',
        sanitizarParaSheets(canchaTexto),
        sanitizarParaSheets(clip.fecha || fechaPartido),
        sanitizarParaSheets(clip.hora),
        sanitizarParaSheets(clip.nombre),
        '=HYPERLINK("' + clip.previewUrl + '","Ver video")',
        '=HYPERLINK("' + clip.descargaUrl + '","Descargar")',
        'Pendiente',
        '',
        '',
        '',
        '',
        sanitizarParaSheets(terminosVersion)
      ]);
    }

    if (nuevos.length > 0) {
      hoja.insertRowsBefore(2, nuevos.length);
      hoja.getRange(2, 1, nuevos.length, ENCABEZADOS_PUBLICACIONES.length).setValues(nuevos);
      notificarNuevoPedidoSiCorresponde(nuevos, usuarioIg, canchaTexto, ss.getUrl(), config);
    }

    return {
      agregados: nuevos.length,
      yaExistian: yaExistian
    };
  } finally {
    lock.releaseLock();
  }
}

function notificarNuevoPedidoSiCorresponde(filasNuevas, usuarioIg, canchaTexto, sheetUrl, config) {
  try {
    var modo = String((config && config.AVISO_NUEVOS_PEDIDOS) || 'NO').trim().toUpperCase();
    var email = String((config && config.EMAIL_AVISOS) || '').trim();
    if (modo !== 'INMEDIATO' || !email || email.indexOf('@') === -1) return;

    var club = (config && config.NOMBRE_CLUB) || 'Club de Pádel';
    var asunto = '[' + club + '] Nuevo pedido de publicación (@' + usuarioIg + ')';
    var cuerpo = 'Se recibieron ' + filasNuevas.length + ' pedido(s) nuevo(s) de publicación.\n\n' +
      'Usuario Instagram: @' + usuarioIg + '\n' +
      'Cancha: ' + canchaTexto + '\n\n' +
      'Abrí la hoja Publicaciones para ver los clips y marcarlos como Publicado:\n' +
      sheetUrl;
    MailApp.sendEmail(email, asunto, cuerpo);
  } catch (err) {
    registrarErrorSeguro('notificarNuevoPedidoSiCorresponde', 'Error enviando email inmediato.', err.message);
  }
}

/**
 * Envía el resumen diario de pedidos Pendientes (usar con disparador de tiempo en Apps Script).
 */
function enviarResumenDiarioPedidos() {
  try {
    var datos = obtenerConfigYCanchas(true);
    var cfg = datos.config;
    var modo = String(cfg.AVISO_NUEVOS_PEDIDOS || 'NO').trim().toUpperCase();
    var email = String(cfg.EMAIL_AVISOS || '').trim();
    if (modo !== 'RESUMEN_DIARIO' || !email || email.indexOf('@') === -1) return;

    var ss = obtenerPlanilla();
    var hoja = ss.getSheetByName('Publicaciones');
    if (!hoja || hoja.getLastRow() <= 1) return;

    var filas = hoja.getRange(2, 1, hoja.getLastRow() - 1, 11).getValues();
    var pendientes = [];
    for (var i = 0; i < filas.length; i++) {
      if (String(filas[i][10]).trim() === 'Pendiente') {
        pendientes.push('• ' + filas[i][2] + ' — ' + filas[i][4] + ' (' + filas[i][5] + ' ' + filas[i][6] + ') — ' + filas[i][7]);
      }
    }
    if (pendientes.length === 0) return;

    var club = cfg.NOMBRE_CLUB || 'Club de Pádel';
    MailApp.sendEmail(
      email,
      '[' + club + '] Resumen diario: ' + pendientes.length + ' pedidos pendientes',
      'Tenés ' + pendientes.length + ' pedido(s) en estado Pendiente:\n\n' +
        pendientes.slice(0, 40).join('\n') +
        '\n\nPlanilla: ' + ss.getUrl()
    );
  } catch (err) {
    registrarErrorSeguro('enviarResumenDiarioPedidos', 'Error enviando resumen diario.', err.message);
  }
}

/**
 * Crea un disparador diario a las 09:00 (hora de Salta) para RESUMEN_DIARIO.
 * Ejecutar manualmente una vez si se elige AVISO_NUEVOS_PEDIDOS = RESUMEN_DIARIO.
 */
function configurarDisparadorResumenDiario() {
  var triggers = ScriptApp.getProjectTriggers();
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === 'enviarResumenDiarioPedidos') {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }
  ScriptApp.newTrigger('enviarResumenDiarioPedidos')
    .timeBased()
    .everyDays(1)
    .atHour(9)
    .inTimezone(ZONA_HORARIA)
    .create();
}

/**
 * Registra un error técnico en la hoja Errores sin lanzar excepciones al usuario.
 */
function registrarErrorSeguro(funcion, mensaje, detalle) {
  try {
    var lock = LockService.getScriptLock();
    if (!lock.tryLock(5000)) return;
    try {
      var ss = obtenerPlanilla();
      var hoja = ss.getSheetByName('Errores');
      if (!hoja) return;
      hoja.insertRowBefore(2);
      hoja.getRange(2, 1, 1, 4).setValues([[
        formatearFechaHoraSalta(new Date()),
        sanitizarParaSheets(funcion),
        sanitizarParaSheets(mensaje),
        sanitizarParaSheets(String(detalle || '').slice(0, 1500))
      ]]);
    } finally {
      lock.releaseLock();
    }
  } catch (ignored) {
    Logger.log('Error secundario registrando en Errores: ' + ignored);
  }
}

/**
 * Crea clips de prueba pequeños en Drive (canchas activas, hoy/ayer/madrugada)
 * para probar todo el portal sin necesitar la Raspberry Pi (§12).
 */
function crearDatosDePrueba() {
  var datos = obtenerConfigYCanchas(true);
  var cfg = datos.config;
  var carpetaRaizId = String(cfg.CARPETA_RAIZ_ID || '').trim();
  if (!carpetaRaizId) {
    throw new Error('Ejecutá primero setup() para inicializar CARPETA_RAIZ_ID.');
  }

  var carpetaRaiz = DriveApp.getFolderById(carpetaRaizId);
  var ahora = new Date();
  var hoyStr = Utilities.formatDate(ahora, ZONA_HORARIA, 'yyyy-MM-dd');
  var ayerStr = Utilities.formatDate(new Date(ahora.getTime() - 86400000), ZONA_HORARIA, 'yyyy-MM-dd');
  var horaActual = Number(Utilities.formatDate(ahora, ZONA_HORARIA, 'H'));
  var horaReciente = pad2(Math.max(8, Math.min(23, horaActual - 1)));

  // Bytes mínimos válidos de un contenedor MP4 (box ftyp) para probar detección y listado
  var bytesMp4 = [
    0x00, 0x00, 0x00, 0x18, 0x66, 0x74, 0x79, 0x70,
    0x6d, 0x70, 0x34, 0x32, 0x00, 0x00, 0x00, 0x00,
    0x6d, 0x70, 0x34, 0x32, 0x69, 0x73, 0x6f, 0x6d
  ];

  var muestras = [
    { cancha: 'A', fecha: ayerStr, hora: '20-15-08' },
    { cancha: 'A', fecha: ayerStr, hora: '22-40-10' },
    { cancha: 'A', fecha: ayerStr, hora: '23-51-20' },
    { cancha: 'B', fecha: ayerStr, hora: '21-30-00' }
  ];
  if (horaActual >= 8) {
    muestras.push({ cancha: 'A', fecha: hoyStr, hora: horaReciente + '-14-33' });
    muestras.push({ cancha: 'A', fecha: hoyStr, hora: horaReciente + '-42-10' });
    muestras.push({ cancha: 'B', fecha: hoyStr, hora: horaReciente + '-09-45' });
  } else {
    muestras.push({ cancha: 'A', fecha: hoyStr, hora: '00-35-12' });
    muestras.push({ cancha: 'B', fecha: hoyStr, hora: '00-18-05' });
  }

  var creados = 0;
  for (var i = 0; i < muestras.length; i++) {
    var m = muestras[i];
    var carpetaCancha = obtenerOCrearSubcarpeta(carpetaRaiz, m.cancha);
    var carpetaFecha = obtenerOCrearSubcarpeta(carpetaCancha, m.fecha);
    var nombre = m.cancha + '_' + m.fecha + '_' + m.hora + '.mp4';

    if (carpetaFecha.getFilesByName(nombre).hasNext()) {
      continue;
    }

    var blob = Utilities.newBlob(bytesMp4, 'video/mp4', nombre);
    var archivo = carpetaFecha.createFile(blob);
    asegurarLecturaPublicaClip(archivo);
    creados++;
  }

  Logger.log('crearDatosDePrueba completado. Clips creados: ' + creados);
  return { ok: true, clipsCreados: creados };
}
