# PROMPT PARA CLAUDE CODE — Portal de videos de pádel por QR

> Cómo usarlo: abrí Claude Code en la carpeta del proyecto, copiá en esa carpeta el archivo `terminos-y-condiciones.md` y pegá todo lo que está debajo de la línea.

---

## 1. Tu rol

Actuá como **desarrollador full-stack senior especializado en Google Apps Script, Google Drive API y Google Sheets**, con criterio de producto mobile-first y foco en seguridad. Vas a construir un sistema completo, listo para producción, que va a mantener una persona **que no sabe programar**. Por eso:

- El código tiene que ser simple, legible y comentado en **español**.
- Toda la configuración que pueda cambiar (canchas, horarios, textos, plazos) va en una **planilla de Google**, no escrita en el código.
- Tenés que entregar una guía de instalación paso a paso, sin jerga.

Antes de escribir código, **leé todo este documento**, revisá la carpeta del proyecto (puede existir el código de la Raspberry Pi que sube los videos) y presentame un **plan breve** con: estructura de archivos, convención de nombres de los videos que vas a asumir y cualquier duda bloqueante. Esperá mi OK antes de implementar.

## 2. Contexto del negocio

- Club deportivo en **Salta, Argentina**, con **canchas de pádel** (hoy 2; el sistema debe admitir más sin tocar código).
- En cada cancha hay una **cámara Hikvision** conectada a una **Raspberry Pi 5**. Cuando un jugador aprieta un **botón verde**, la Pi guarda los últimos **15 segundos** y **sube el clip a Google Drive**.
- Problema a resolver: si los jugadores entran a la carpeta de Drive ven **todos** los videos y se marean. Necesitamos que cada jugador vea **solo los clips de su partido**.
- Objetivo comercial: que los jugadores pidan que el club publique sus jugadas en Instagram etiquetándolos, para ganar seguidores.

## 3. Qué hay que construir

Una **web app** a la que se accede escaneando un **QR pegado en cada cancha**, con dos pasos:

### Paso 1 — Formulario de búsqueda

| # | Campo | Tipo | Reglas |
|---|-------|------|--------|
| 1 | Usuario de Instagram | Texto | **Opcional.** Ver validación en §6.1. |
| 2 | Cancha donde jugó | Lista desplegable | **Obligatorio.** Se carga desde la hoja `Canchas` (solo las activas). Si el QR trae `?cancha=ID`, viene preseleccionada. |
| 3 | Fecha en que jugó | Selector de fecha | **Obligatorio.** Por defecto hoy. No permite fechas futuras ni anteriores al plazo de conservación (`RETENCION_DIAS`, por defecto 30). |
| 4 | Rango horario | Dos desplegables: "Desde" y "Hasta" | **Obligatorio.** Pasos de 1 hora (los turnos del club son de hora exacta: 15 a 16, 20 a 21…). Rango **mínimo 1 h y máximo 4 h**. Por defecto: el turno que terminó más recientemente. Solo se ofrecen horas dentro del horario del club (`HORA_APERTURA` / `HORA_CIERRE` de `Config`). Si el club cierra después de medianoche, "Hasta" puede caer al día siguiente: mostralo claramente ("hasta las 01:00 del día siguiente"). |
| 5 | Aceptación de Términos y Condiciones | Casilla | **Obligatoria.** Texto: "Leí y acepto los [Términos y Condiciones]" — la parte entre corchetes es un **enlace que abre los Términos en una pestaña nueva** (o en un modal accesible), sin perder lo cargado en el formulario. |

Botón **"Continuar"**: queda deshabilitado hasta que todo sea válido. Los errores se muestran debajo de cada campo, en lenguaje simple.

Al presionar "Continuar", el servidor **vuelve a validar todo** (nunca confiar en el navegador), **registra la aceptación** (§7) y devuelve los videos.

### Paso 2 — Resultados

- Lista de los clips que coinciden con **cancha + fecha + rango horario**, ordenados por hora, agrupados por turno ("20:00 a 21:00").
- Por cada clip:
  - **Hora de grabación** (ej. "20:14:33") y número de clip.
  - **Vista previa**: miniatura; al tocarla se reproduce el video incrustado (carga diferida, para no cargar 30 reproductores a la vez).
  - Botón **"Descargar"**.
  - Casilla **"Quiero que el club publique este video y me etiquete"**, con una aclaración corta debajo: *"Al tildarla le pedís al club que suba este video a sus redes y te etiquete en Instagram."*
- Si el usuario tilda una casilla **sin haber cargado Instagram**, mostrá un campo para cargarlo ahí mismo (con la misma validación); sin usuario válido no se puede enviar el pedido.
- Botón fijo abajo: **"Enviar pedido de publicación (N)"**, habilitado solo si hay al menos un video tildado. Al enviarlo, mostrá una confirmación clara: *"¡Listo! Pediste publicar N videos. Si el club los sube, te va a etiquetar como @usuario."*
- Botón **"Volver a buscar"** que regresa al paso 1 con los datos cargados. El botón "atrás" del celular también tiene que funcionar (usar `history.pushState`).
- **Sin resultados**: mensaje amable con sugerencias ("Revisá la cancha y el horario. Los videos aparecen hasta un minuto después de apretar el botón verde.").
- **Ayuda para iPhone**: una nota breve que explique cómo guardar el video en la galería si el navegador lo abre en vez de descargarlo.

Ambos pasos pueden ser **una sola página con dos vistas** (single-page app). El usuario debe sentir que avanzó a "otra pantalla".

## 4. Arquitectura obligatoria

- **Google Apps Script** como web app (`HtmlService`), desplegada con **"Ejecutar como: yo (dueño)"** y **"Acceso: cualquier persona"**. Sin servidores propios, sin costos mensuales.
- **Google Drive**: donde la Raspberry Pi ya deja los clips.
- **Google Sheets**: una sola planilla, "Videos Pádel – Gestión", con las hojas de §7. La crea una función `setup()` que se ejecuta una vez.
- Zona horaria: **`America/Argentina/Salta`** en `appsscript.json` y en todo cálculo de fechas.
- Separá la **lógica pura** (validaciones, parseo de nombres de archivo, cálculo de rangos horarios) en un archivo propio sin dependencias de Google, para poder **testearla con Node** (§10).
- Si es posible, usá **`clasp`** para que el código viva en esta carpeta y se publique desde acá. Documentá también la alternativa de copiar y pegar en el editor web de Apps Script.

## 5. Videos en Drive: convención y búsqueda

### 5.1 Convención de nombres
Primero **verificá si el código de la Raspberry Pi existe en el proyecto** y cómo nombra y organiza los archivos. Si no existe o no sigue esta convención, adoptá la siguiente y **documentala en el README como contrato** entre la Pi y el portal:

```
Carpeta raíz (privada): Videos Padel/
  └── {CANCHA_ID}/
        └── {AAAA-MM-DD}/
              └── {CANCHA_ID}_{AAAA-MM-DD}_{HH-mm-ss}.mp4
Ejemplo: Videos Padel/A/2026-12-09/A_2026-12-09_20-14-33.mp4
```

- La fecha y hora del nombre es la **hora local de Salta en que se apretó el botón**.
- Si un archivo no respeta la convención, usá su `createdTime` de Drive como respaldo y registrá una advertencia en la hoja `Errores`.

### 5.2 Búsqueda
- Ubicá la carpeta de la cancha y del día (o los dos días, si el rango cruza medianoche) y filtrá por hora con el nombre del archivo. **Nunca** listes toda la carpeta raíz.
- Devolvé como máximo `MAX_RESULTADOS` (por defecto 100) clips.
- **No devuelvas al navegador** el ID de la carpeta raíz ni datos de archivos que no coincidan con el filtro.
- Solo archivos de video (`video/*`), que no estén en la papelera.

### 5.3 Permisos de los archivos
- La **carpeta raíz y sus subcarpetas son privadas**: nadie puede navegarlas.
- Cada **clip** se comparte como **"Cualquier persona con el enlace – Lector"**. Lo ideal es que la Pi lo suba ya con ese permiso. Si no, el portal lo aplica al devolverlo (`setSharing`). Contemplá que algunas cuentas de Google Workspace bloquean compartir fuera del dominio: detectalo y explicá el error en el README.
- URLs a usar:
  - Miniatura: `https://drive.google.com/thumbnail?id={ID}&sz=w640`
  - Reproductor incrustado: `https://drive.google.com/file/d/{ID}/preview`
  - Descarga directa: `https://drive.google.com/uc?export=download&id={ID}`

## 6. Validaciones

### 6.1 Usuario de Instagram
- Quitar espacios y la `@` inicial; pasar a minúsculas. También aceptar que peguen un enlace (`instagram.com/usuario` o `https://www.instagram.com/usuario/?...`) y extraer el usuario.
- Reglas de formato de Instagram: **1 a 30 caracteres**; solo letras (a-z), números, punto y guion bajo; **no** empieza ni termina con punto; **no** tiene dos puntos seguidos.
- Mensaje de error ejemplo: *"Ese usuario no parece válido. Usá solo letras, números, puntos y guiones bajos (ej: juan.perez_10)."*
- Mostrá la vista previa *"Te vamos a etiquetar como @usuario"*.
- **Limitación a documentar**: la validación es de **formato**. Instagram no permite comprobar si la cuenta existe sin su API oficial, así que **no hagas scraping**.

### 6.2 Resto
- Cancha: debe existir y estar activa en `Canchas`.
- Fecha: formato válido, no futura, dentro de `RETENCION_DIAS`.
- Rango: horas enteras, dentro del horario del club, `1 ≤ duración ≤ 4` h, y el fin no puede ser posterior a la hora actual + 1 h.
- Casilla de términos: `true`, y la versión aceptada debe coincidir con `TERMINOS_VERSION` de `Config`.
- **Todo se valida otra vez en el servidor.**

## 7. Planilla "Videos Pádel – Gestión"

`setup()` crea estas hojas con encabezados, formato, filas congeladas y validaciones:

### `Config` (clave / valor / descripción)
`CARPETA_RAIZ_ID`, `RETENCION_DIAS` (30), `HORA_APERTURA` (8), `HORA_CIERRE` (24 o 2 si cierra de madrugada), `MAX_HORAS_RANGO` (4), `MAX_RESULTADOS` (100), `TERMINOS_VERSION` (1.0), `NOMBRE_CLUB`, `INSTAGRAM_CLUB`, `EMAIL_AVISOS` (opcional), `AVISO_NUEVOS_PEDIDOS` (NO / INMEDIATO / RESUMEN_DIARIO).

### `Canchas`
`ID` | `Nombre visible` | `Activa (SI/NO)` | `Orden`. Ejemplo: `A` | `Cancha 1 – Pádel` | `SI` | `1`.

### `Accesos` (una fila por cada "Continuar" válido = constancia de aceptación)
`Fecha y hora` | `ID de sesión` | `Usuario IG` | `Cancha` | `Fecha del partido` | `Desde` | `Hasta` | `Acepta T&C (SI)` | `Versión T&C` | `Cantidad de resultados` | `Navegador (user agent abreviado)`.

### `Publicaciones` ← **la hoja del encargado de redes**
Una fila por video pedido:

`ID pedido` | `Fecha y hora del pedido` | `Usuario IG` | `Perfil IG` (fórmula `HYPERLINK` a `https://instagram.com/usuario`) | `Cancha` | `Fecha del partido` | `Hora del clip` | `Nombre del archivo` | `Ver video` (link) | `Descargar` (link) | `Estado` | `Publicado por` | `Fecha de publicación` | `Link de la publicación` | `Notas` | `Versión T&C`

- `Estado`: desplegable **Pendiente / Publicado / Descartado**, con colores (amarillo / verde / gris). Por defecto: Pendiente.
- Las filas nuevas van **arriba** o, si es más simple, abajo con un **filtro guardado "Solo pendientes"**.
- **Sin duplicados**: el mismo usuario y el mismo archivo no generan una segunda fila.
- Si `AVISO_NUEVOS_PEDIDOS` lo indica, enviá un email a `EMAIL_AVISOS` (inmediato o resumen diario con un disparador de tiempo).

### `Errores`
`Fecha y hora` | `Función` | `Mensaje` | `Detalle`. Nunca muestres errores técnicos al jugador: mostrale un mensaje amable y registrá el detalle acá.

## 8. Términos y Condiciones

- El texto está en **`terminos-y-condiciones.md`**, en esta carpeta. **No lo reescribas ni lo resumas**: convertilo a una página HTML legible en el celular, servida por la misma web app (`?pagina=terminos`), con la versión y la fecha visibles arriba.
- Los datos entre corchetes (`[RAZÓN SOCIAL]`, `[CUIT]`, etc.) tienen que salir de `Config` o quedar fáciles de reemplazar. Listalos en el README.
- Si en `Config` cambia `TERMINOS_VERSION`, las aceptaciones nuevas registran la nueva versión.

## 9. Seguridad y robustez

- **Inyección de fórmulas**: todo texto del usuario que vaya a Sheets y empiece con `=`, `+`, `-` o `@` debe guardarse como texto (prefijo `'`).
- **Escapar HTML** en todo lo que se muestre. Nada de `innerHTML` con datos del usuario.
- **Concurrencia**: `LockService` en toda escritura a Sheets.
- **Abuso**: límite de búsquedas por sesión con `CacheService`, campo trampa (honeypot) oculto contra bots, y token de sesión firmado entre el paso 1 y el paso 2. **El paso 2 no se puede usar sin haber pasado por el paso 1**: el servidor solo acepta pedidos de publicación de archivos que devolvió en esa sesión.
- **Mínimo de datos**: no guardes más de lo listado en §7.
- **Rendimiento**: la primera pantalla tiene que cargar rápido en 4G. Cacheá `Config` y `Canchas` unos minutos con `CacheService`.
- Mostrá estados de carga ("Buscando tus videos…") y deshabilitá los botones mientras se procesa, para evitar doble envío.

## 10. Diseño de la interfaz

- **Mobile-first** (la gran mayoría entra desde el celular), en **español rioplatense** ("tocá", "elegí", "descargá"), botones grandes, contraste alto, accesible (etiquetas, foco visible, tamaños táctiles ≥ 44 px).
- Encabezado con el nombre y el logo del club (logo configurable por URL en `Config`; si no hay, solo el nombre).
- Estética deportiva, limpia y moderna, sin depender de librerías pesadas. CSS propio; sin frameworks salvo que los justifiques.
- Indicador de paso: "Paso 1 de 2 · Tus datos" → "Paso 2 de 2 · Tus videos".

## 11. QR por cancha

Generá un script (Python o Node) que produzca, por cada cancha activa:
- Un **PNG del QR** con la URL de la web app + `?cancha={ID}`.
- Una **página imprimible tamaño A5** con el QR grande, el nombre de la cancha y el texto: *"¿Apretaste el botón verde? Escaneá y descargá tu jugada."*

## 12. Tests y verificación

- **Tests automatizados con Node** para la lógica pura: validación de Instagram (válidos e inválidos, enlaces pegados, `@`, mayúsculas), parseo de nombres de archivo, rangos horarios (límite de 4 h, cruce de medianoche, horario del club, fechas fuera de plazo).
- Una función de Apps Script **`crearDatosDePrueba()`** que genere clips de prueba (archivos de video pequeños) en una carpeta de prueba, con distintas canchas, fechas y horas, para probar todo sin la Raspberry Pi.
- **Checklist de prueba manual** en el README (desde celular Android y iPhone): QR → formulario → resultados → descarga → pedido → fila en `Publicaciones`.

## 13. Entregables

1. Código de Apps Script: `appsscript.json`, archivos `.gs` (servidor, configuración, Drive, Sheets, lógica pura) y archivos `.html` (página, estilos, scripts, términos).
2. Función `setup()` que crea y formatea la planilla.
3. Página de Términos y Condiciones generada desde `terminos-y-condiciones.md`.
4. Script de QRs y las hojas imprimibles.
5. Tests de Node con instrucciones para correrlos.
6. **`README.md` para una persona que no programa**, con:
   - instalación paso a paso (crear el proyecto, pegar o subir el código, ejecutar `setup()`, autorizar permisos —explicando la pantalla de "app no verificada" de Google—, publicar la web app, copiar la URL, generar los QR);
   - el contrato de nombres de archivo con la Raspberry Pi;
   - cómo agregar una cancha, cambiar horarios o actualizar los Términos;
   - cómo usa la hoja `Publicaciones` el encargado de redes;
   - problemas frecuentes y soluciones.

## 14. Criterios de aceptación

- [ ] Un jugador que escanea el QR de la cancha A ve la cancha A preseleccionada, la fecha de hoy y el último turno.
- [ ] No puede continuar sin tildar los términos, y el enlace a los términos abre sin perder lo cargado.
- [ ] Un rango de 5 horas se rechaza, tanto en el navegador como en el servidor.
- [ ] Solo aparecen los clips de esa cancha, fecha y rango; nunca la carpeta completa.
- [ ] Cada clip se puede ver y descargar desde Android y iPhone.
- [ ] Al pedir la publicación de 2 clips aparecen 2 filas en `Publicaciones`, en estado Pendiente, con el perfil de IG y los links funcionando; si se repite el pedido, no se duplican.
- [ ] Cada "Continuar" deja su constancia en `Accesos`, con la versión de los términos.
- [ ] Un usuario de IG como `..juan` o `juan perez` se rechaza con un mensaje claro.
- [ ] Ningún error técnico llega al jugador; todos quedan en `Errores`.
- [ ] Los tests de Node pasan.

Trabajá por etapas: (1) plan y estructura, (2) lógica pura + tests, (3) servidor Apps Script + planilla, (4) interfaz, (5) términos y QR, (6) README. Al terminar cada etapa, contame qué hiciste y qué falta.
