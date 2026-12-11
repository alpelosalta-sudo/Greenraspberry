const test = require('node:test');
const assert = require('node:assert/strict');
const logica = require('../portal-apps-script/LogicaPura.gs');

const CONFIG_CLUB = {
  RETENCION_DIAS: 30,
  HORA_APERTURA: 8,
  HORA_CIERRE: 2,
  MAX_HORAS_RANGO: 4,
  TERMINOS_VERSION: '1.0',
};

const CANCHAS = [
  { id: 'A', nombre: 'Cancha 1 – Pádel', activa: true, orden: 1 },
  { id: 'B', nombre: 'Cancha 2 – Pádel', activa: true, orden: 2 },
  { id: 'C', nombre: 'Cancha 3 – Mantenimiento', activa: false, orden: 3 },
];

// Referencia: 2026-12-10 21:15:00 hora Salta (UTC-3 -> 2026-12-11T00:15:00Z)
const AHORA_NOCHE = new Date('2026-12-11T00:15:00Z');
// Referencia madrugada: 2026-12-11 00:40:00 hora Salta (UTC-3 -> 2026-12-11T03:40:00Z)
const AHORA_MADRUGADA = new Date('2026-12-11T03:40:00Z');

test('validarUsuarioInstagram: acepta formatos válidos y extrae de URLs', () => {
  assert.deepEqual(logica.validarUsuarioInstagram('', false), {
    valido: true,
    vacio: true,
    usuario: '',
    error: '',
  });
  assert.equal(logica.validarUsuarioInstagram('', true).valido, false);

  assert.equal(logica.validarUsuarioInstagram('  @Juan.Perez_10  ', true).usuario, 'juan.perez_10');
  assert.equal(logica.validarUsuarioInstagram('instagram.com/padel.salta', true).usuario, 'padel.salta');
  assert.equal(
    logica.validarUsuarioInstagram('https://www.instagram.com/Padel_Club.Salta/?igsh=xyz123', true).usuario,
    'padel_club.salta'
  );
  assert.equal(
    logica.validarUsuarioInstagram('https://m.instagram.com/@solo30caracteres_1234567890123/', true).usuario,
    'solo30caracteres_1234567890123'
  );
  assert.equal(
    logica.validarUsuarioInstagram('https://m.instagram.com/@masde30caracteres_12345678901234/', true).valido,
    false
  );
  assert.equal(logica.validarUsuarioInstagram('a'.repeat(30), true).valido, true);
});

test('validarUsuarioInstagram: rechaza usuarios inválidos y enlaces de posts', () => {
  for (const invalido of [
    '..juan',
    '.juan',
    'juan.',
    'juan..perez',
    'juan perez',
    'juan-perez',
    'juan!123',
    'a'.repeat(31),
    'https://www.instagram.com/p/C123456/',
    'https://www.instagram.com/reel/XYZ/',
    'https://otraweb.com/juan',
  ]) {
    const res = logica.validarUsuarioInstagram(invalido, true);
    assert.equal(res.valido, false, `Debería rechazar: ${invalido}`);
  }
});

test('parsearNombreVideo: parsea convención exacta y usa createdTime como respaldo', () => {
  const ok = logica.parsearNombreVideo('A_2026-12-09_20-14-33.mp4');
  assert.equal(ok.valido, true);
  assert.equal(ok.desdeNombre, true);
  assert.equal(ok.canchaId, 'A');
  assert.equal(ok.fecha, '2026-12-09');
  assert.equal(ok.hora, '20:14:33');
  assert.equal(ok.timestampMs, new Date('2026-12-09T23:14:33Z').getTime());

  // Fecha inexistente en calendario -> cae a respaldo
  const fechaMala = logica.parsearNombreVideo('A_2026-02-30_20-14-33.mp4', new Date('2026-12-10T01:00:00Z'));
  assert.equal(fechaMala.desdeNombre, false);
  assert.equal(fechaMala.fecha, '2026-12-09');
  assert.equal(fechaMala.hora, '22:00:00');
  assert.ok(fechaMala.advertencia.includes('createdTime'));

  // Sin nombre válido ni fallback
  const sinTodo = logica.parsearNombreVideo('clip_raro.mp4');
  assert.equal(sinTodo.valido, false);
});

test('obtenerValoresPorDefecto: selecciona hoy y último turno, incluyendo madrugada', () => {
  const defNoche = logica.obtenerValoresPorDefecto(CONFIG_CLUB, AHORA_NOCHE);
  assert.equal(defNoche.hoySalta, '2026-12-10');
  assert.equal(defNoche.fechaDefault, '2026-12-10');
  assert.equal(defNoche.desdeDefault, 20);
  assert.equal(defNoche.hastaDefault, 21);

  const defMadrugada = logica.obtenerValoresPorDefecto(CONFIG_CLUB, AHORA_MADRUGADA);
  assert.equal(defMadrugada.hoySalta, '2026-12-11');
  assert.equal(defMadrugada.fechaDefault, '2026-12-10');
  assert.equal(defMadrugada.desdeDefault, 23);
  assert.equal(defMadrugada.hastaDefault, 24);
});

test('calcularVentanaBusqueda: respeta rango 1..4h, cruce medianoche, retención y futuro', () => {
  // Rango válido de 2h
  const r2 = logica.calcularVentanaBusqueda('2026-12-10', 19, 21, CONFIG_CLUB, AHORA_NOCHE);
  assert.equal(r2.valido, true);
  assert.deepEqual(r2.carpetasFecha, ['2026-12-10']);

  // Rango de 5 horas rechazado
  const r5 = logica.calcularVentanaBusqueda('2026-12-09', 15, 20, CONFIG_CLUB, AHORA_NOCHE);
  assert.equal(r5.valido, false);

  // Cruce de medianoche (22 a 02 del día siguiente = 4h) en fecha anterior -> 2 carpetas
  const rCruza = logica.calcularVentanaBusqueda('2026-12-09', 22, 26, CONFIG_CLUB, AHORA_NOCHE);
  assert.equal(rCruza.valido, true);
  assert.deepEqual(rCruza.carpetasFecha, ['2026-12-09', '2026-12-10']);

  // Solo tramo de madrugada (00 a 02 del día siguiente) -> solo carpeta del día siguiente
  const rSoloMadrugada = logica.calcularVentanaBusqueda('2026-12-09', 24, 26, CONFIG_CLUB, AHORA_NOCHE);
  assert.equal(rSoloMadrugada.valido, true);
  assert.deepEqual(rSoloMadrugada.carpetasFecha, ['2026-12-10']);

  // Fin en hora actual + 1h permitido (21:15 -> hasta 22 ok, hasta 23 rechazado)
  assert.equal(logica.calcularVentanaBusqueda('2026-12-10', 20, 22, CONFIG_CLUB, AHORA_NOCHE).valido, true);
  assert.equal(logica.calcularVentanaBusqueda('2026-12-10', 20, 23, CONFIG_CLUB, AHORA_NOCHE).valido, false);

  // Fuera de horario del club (07 a 08 cuando abre a las 08, o 25 a 27 cuando cierra a las 02)
  assert.equal(logica.calcularVentanaBusqueda('2026-12-09', 7, 8, CONFIG_CLUB, AHORA_NOCHE).valido, false);
  assert.equal(logica.calcularVentanaBusqueda('2026-12-09', 25, 27, CONFIG_CLUB, AHORA_NOCHE).valido, false);

  // Fechas futuras o fuera de retención (30 días)
  assert.equal(logica.calcularVentanaBusqueda('2026-12-11', 8, 9, CONFIG_CLUB, AHORA_NOCHE).valido, false);
  assert.equal(logica.calcularVentanaBusqueda('2026-11-09', 15, 16, CONFIG_CLUB, AHORA_NOCHE).valido, false);
  assert.equal(logica.calcularVentanaBusqueda('2026-11-10', 15, 16, CONFIG_CLUB, AHORA_NOCHE).valido, true);
});

test('validarBusquedaCompleta: valida cancha activa, términos, versión y honeypot', () => {
  const basePayload = {
    usuarioIg: '@Jugador_Salta',
    canchaId: 'A',
    fecha: '2026-12-10',
    desde: 20,
    hasta: 21,
    aceptaTerminos: true,
    terminosVersion: '1.0',
    honeypot: '',
  };

  const ok = logica.validarBusquedaCompleta(basePayload, CANCHAS, CONFIG_CLUB, AHORA_NOCHE);
  assert.equal(ok.valido, true);
  assert.equal(ok.usuarioIg, 'jugador_salta');

  assert.equal(
    logica.validarBusquedaCompleta({ ...basePayload, canchaId: 'C' }, CANCHAS, CONFIG_CLUB, AHORA_NOCHE).valido,
    false
  );
  assert.equal(
    logica.validarBusquedaCompleta({ ...basePayload, aceptaTerminos: false }, CANCHAS, CONFIG_CLUB, AHORA_NOCHE).valido,
    false
  );
  assert.equal(
    logica.validarBusquedaCompleta({ ...basePayload, terminosVersion: '0.9' }, CANCHAS, CONFIG_CLUB, AHORA_NOCHE).valido,
    false
  );
  assert.equal(
    logica.validarBusquedaCompleta({ ...basePayload, honeypot: 'bot' }, CANCHAS, CONFIG_CLUB, AHORA_NOCHE).valido,
    false
  );
});

test('seguridad: sanitizarParaSheets y escaparHtml previenen inyecciones', () => {
  assert.equal(logica.sanitizarParaSheets('=CMD()'), "'=CMD()");
  assert.equal(logica.sanitizarParaSheets('+1+1'), "'+1+1");
  assert.equal(logica.sanitizarParaSheets('-1+1'), "'-1+1");
  assert.equal(logica.sanitizarParaSheets('@SUM(A1)'), "'@SUM(A1)");
  assert.equal(logica.sanitizarParaSheets('juan.perez'), 'juan.perez');
  assert.equal(logica.escaparHtml('<script>"alert"</script>'), '&lt;script&gt;&quot;alert&quot;&lt;/script&gt;');
});
