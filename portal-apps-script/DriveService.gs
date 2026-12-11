/**
 * DriveService.gs — Búsqueda acotada por cancha y fecha en Google Drive + permisos de lectura.
 * Nunca lista la carpeta raíz completa ni devuelve su ID al navegador.
 */

/**
 * Busca clips en Google Drive dentro de {CARPETA_RAIZ}/{CANCHA_ID}/{AAAA-MM-DD}/
 * según la ventana horaria validada.
 */
function buscarClipsEnDrive(canchaId, ventana, config) {
  var carpetaRaizId = String((config && config.CARPETA_RAIZ_ID) || '').trim();
  if (!carpetaRaizId) {
    throw new Error('Falta configurar CARPETA_RAIZ_ID en la hoja Config (ejecutá setup()).');
  }

  var maxResultados = parseInt(
    (config && config.MAX_RESULTADOS) || REGLAS_DEFAULTS.MAX_RESULTADOS,
    10
  );
  if (isNaN(maxResultados) || maxResultados < 1) {
    maxResultados = REGLAS_DEFAULTS.MAX_RESULTADOS;
  }

  var carpetaRaiz;
  try {
    carpetaRaiz = DriveApp.getFolderById(carpetaRaizId);
  } catch (err) {
    throw new Error('No se pudo acceder a la carpeta raíz de Drive (ID inválido o sin permisos).');
  }

  var subCanchas = carpetaRaiz.getFoldersByName(canchaId);
  if (!subCanchas.hasNext()) {
    return { clips: [], advertencias: [], errorPermisosCompartir: false };
  }
  var carpetaCancha = subCanchas.next();

  var coincidencias = [];
  var advertencias = [];
  var fechasBuscadas = ventana.carpetasFecha || [];

  for (var i = 0; i < fechasBuscadas.length; i++) {
    var nombreCarpetaFecha = fechasBuscadas[i];
    var subFechas = carpetaCancha.getFoldersByName(nombreCarpetaFecha);
    if (!subFechas.hasNext()) continue;

    var carpetaFecha = subFechas.next();
    var archivos = carpetaFecha.getFiles();

    while (archivos.hasNext()) {
      var archivo = archivos.next();
      if (archivo.isTrashed()) continue;

      var mime = String(archivo.getMimeType() || '').toLowerCase();
      if (mime.indexOf('video/') !== 0) continue;

      var nombreArchivo = archivo.getName();
      var info = parsearNombreVideo(nombreArchivo, archivo.getDateCreated());
      if (!info.valido) {
        advertencias.push({
          archivo: nombreArchivo,
          detalle: info.advertencia
        });
        continue;
      }

      if (!info.desdeNombre) {
        advertencias.push({
          archivo: nombreArchivo,
          detalle: info.advertencia
        });
      }

      if (info.timestampMs >= ventana.inicioMs && info.timestampMs < ventana.finMs) {
        coincidencias.push({
          archivoRef: archivo,
          id: archivo.getId(),
          nombre: nombreArchivo,
          fecha: info.fecha,
          hora: info.hora,
          timestampMs: info.timestampMs
        });
      }
    }
  }

  coincidencias.sort(function (a, b) {
    if (a.timestampMs !== b.timestampMs) return a.timestampMs - b.timestampMs;
    return a.nombre.localeCompare(b.nombre);
  });

  if (coincidencias.length > maxResultados) {
    coincidencias = coincidencias.slice(0, maxResultados);
  }

  var errorPermisosCompartir = false;
  var clips = [];

  for (var j = 0; j < coincidencias.length; j++) {
    var item = coincidencias[j];
    if (!asegurarLecturaPublicaClip(item.archivoRef)) {
      errorPermisosCompartir = true;
    }

    var turno = calcularEtiquetaTurno(ventana.fecha, item.timestampMs);
    var id = item.id;
    clips.push({
      id: id,
      numero: j + 1,
      nombre: item.nombre,
      fecha: item.fecha,
      hora: item.hora,
      timestampMs: item.timestampMs,
      turnoOrden: turno.orden,
      turnoEtiqueta: turno.etiqueta,
      miniaturaUrl: 'https://drive.google.com/thumbnail?id=' + encodeURIComponent(id) + '&sz=w640',
      previewUrl: 'https://drive.google.com/file/d/' + encodeURIComponent(id) + '/preview',
      descargaUrl: 'https://drive.google.com/uc?export=download&id=' + encodeURIComponent(id)
    });
  }

  return {
    clips: clips,
    advertencias: advertencias,
    errorPermisosCompartir: errorPermisosCompartir
  };
}

/**
 * Asegura que el clip tenga permiso "Cualquier persona con el enlace - Lector".
 * Detecta bloqueos típicos de cuentas Google Workspace y registra el error sin frenar la respuesta.
 */
function asegurarLecturaPublicaClip(archivo) {
  try {
    var accesoActual = archivo.getSharingAccess();
    var permisoActual = archivo.getSharingPermission();
    if (
      (accesoActual === DriveApp.Access.ANYONE_WITH_LINK || accesoActual === DriveApp.Access.ANYONE) &&
      (permisoActual === DriveApp.Permission.VIEW || permisoActual === DriveApp.Permission.COMMENT || permisoActual === DriveApp.Permission.EDIT)
    ) {
      return true;
    }
    archivo.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
    return true;
  } catch (err) {
    registrarErrorSeguro(
      'asegurarLecturaPublicaClip',
      'No se pudo compartir públicamente el archivo (posible restricción de Google Workspace).',
      archivo.getName() + ' (' + archivo.getId() + '): ' + err.message
    );
    return false;
  }
}

/**
 * Busca o crea la carpeta raíz privada "Videos Padel" en Google Drive.
 */
function obtenerOCrearCarpetaRaiz(nombreCarpeta) {
  var nombre = String(nombreCarpeta || NOMBRE_CARPETA_RAIZ_DEFAULT).trim() || NOMBRE_CARPETA_RAIZ_DEFAULT;
  var iter = DriveApp.getFoldersByName(nombre);
  if (iter.hasNext()) {
    return iter.next();
  }
  var creada = DriveApp.createFolder(nombre);
  try {
    creada.setSharing(DriveApp.Access.PRIVATE, DriveApp.Permission.NONE);
  } catch (e) {
    // Si ya es privada por defecto, ignorar
  }
  return creada;
}

/**
 * Obtiene o crea una subcarpeta por nombre dentro de una carpeta padre.
 */
function obtenerOCrearSubcarpeta(padre, nombre) {
  var iter = padre.getFoldersByName(nombre);
  if (iter.hasNext()) {
    return iter.next();
  }
  return padre.createFolder(nombre);
}
