# Portal de Videos de Pádel por QR + Captura en Raspberry Pi 5

Sistema completo para canchas de pádel:
1. **En cada cancha (Raspberry Pi 5 + cámara Hikvision):** graba en memoria un bucle continuo sin usar CPU de video (`-c:v copy`) y, cuando un jugador aprieta el **botón verde**, guarda los últimos segundos (`1x / 2x / 3x`) y sube el clip automáticamente a **Google Drive**.
2. **Para los jugadores (Web App en Google Apps Script):** escanean el **QR de su cancha**, aceptan los Términos y Condiciones, buscan por cancha/fecha/horario, miran o descargan sus jugadas y pueden pedir que el club las publique en Instagram etiquetándolos.
3. **Para el club (Planilla `"Videos Pádel – Gestión"` en Google Sheets):** toda la configuración (canchas, horarios, textos legales, avisos) y los pedidos de publicación se manejan desde la planilla, **sin saber programar**.

---

## Índice

1. [Contrato de archivos entre la Raspberry Pi y el Portal](#1-contrato-de-archivos-entre-la-raspberry-pi-y-el-portal)
2. [Parte A — Configuración de la Cámara Hikvision y Raspberry Pi 5](#2-parte-a--configuración-de-la-cámara-hikvision-y-raspberry-pi-5)
3. [Parte B — Instalación del Portal Web en Google (paso a paso)](#3-parte-b--instalación-del-portal-web-en-google-paso-a-paso)
4. [Armar los links fijos para los códigos QR de cada cancha](#4-armar-los-links-fijos-para-los-códigos-qr-de-cada-cancha)
5. [Cómo completar los datos legales de Términos y Condiciones](#5-cómo-completar-los-datos-legales-de-términos-y-condiciones)
6. [Cómo agregar canchas, cambiar horarios o actualizar Términos](#6-cómo-agregar-canchas-cambiar-horarios-o-actualizar-términos)
7. [Cómo usa la hoja `Publicaciones` el encargado de redes](#7-cómo-usa-la-hoja-publicaciones-el-encargado-de-redes)
8. [Limitaciones conocidas](#8-limitaciones-conocidas)
9. [Pruebas automatizadas y prueba manual (Android e iPhone)](#9-pruebas-automatizadas-y-prueba-manual-android-e-iphone)
10. [Problemas frecuentes y soluciones](#10-problemas-frecuentes-y-soluciones)

---

## 1. Contrato de archivos entre la Raspberry Pi y el Portal

La Raspberry Pi y el Portal se comunican únicamente a través de **Google Drive**, respetando esta estructura exacta:

```text
Carpeta raíz en Google Drive (privada): Videos Padel/
  └── {CANCHA_ID}/
        └── {AAAA-MM-DD}/
              └── {CANCHA_ID}_{AAAA-MM-DD}_{HH-mm-ss}.mp4

Ejemplo real:
Videos Padel/A/2026-12-09/A_2026-12-09_20-14-33.mp4
```

Reglas del contrato:
- **`{CANCHA_ID}`** debe coincidir exactamente con la columna `ID` de la hoja `Canchas` (ej: `A`, `B`).
- **`{AAAA-MM-DD}`** y **`{HH-mm-ss}`** son la fecha y hora local de **Salta (`America/Argentina/Salta`)** en el momento en que se apretó el botón verde.
- La carpeta raíz `Videos Padel` y sus subcarpetas son **privadas**.
- Cada archivo `.mp4` se comparte como **"Cualquier persona con el enlace – Lector"**. La Raspberry Pi intenta activarlo al subirlo (`rclone link`) y, si faltara, el portal lo aplica automáticamente al devolver los resultados.
- Si algún archivo subido manualmente no respeta ese nombre, el portal usa su fecha de creación (`createdTime`) como respaldo y deja una advertencia en la hoja `Errores`.

---

## 2. Parte A — Configuración de la Cámara Hikvision y Raspberry Pi 5

### 2.1 Configurar la cámara Hikvision
Para que la Raspberry Pi trabaje sin exigir el procesador y el video se reproduzca bien en celulares:
1. Entrá al panel web de tu cámara Hikvision (**Configuración → Video/Audio**).
2. En el flujo elegido (ej. Main Stream `101` o Sub Stream `102`):
   - **Codificación de video:** **H.264** *(obligatorio; no usar H.265)*.
   - **FPS:** 20, 25 o 30.
   - **Intervalo de I-Frame:** 40 a 60 (aprox. cada 2 segundos, así los recortes son exactos).
   - **Audio:** AAC (si usás micrófono) o desactivado si elegís `silence`.
3. URL RTSP típica de Hikvision:
   - Canal principal: `rtsp://admin:TU_PASSWORD@IP_CAMARA:554/Streaming/Channels/101`
   - Sub Stream: `rtsp://admin:TU_PASSWORD@IP_CAMARA:554/Streaming/Channels/102`

### 2.2 Conectar el botón físico en la Raspberry Pi 5
Conectá el botón verde (normalmente abierto) entre:
- **Pin físico 11 (GPIO BCM 17)**
- **Pin físico 9 o 6 (GND / Masa)**

*(No hace falta resistencia externa porque el programa activa la resistencia interna `pull_up`.)*

### 2.3 Instalar en la Raspberry Pi 5 (una unidad por cancha)
1. Copiá esta carpeta del proyecto en la Raspberry Pi (por pendrive, `scp` o `git`).
2. Abrí la terminal dentro de la carpeta y corré el instalador:
   ```bash
   chmod +x install_rpi.sh
   ./install_rpi.sh
   ```
   Esto instala `ffmpeg`, `python3`, `python3-gpiozero`, `python3-lgpio` (necesario en Raspberry Pi 5), `rclone`, configura la hora de **Salta (`America/Argentina/Salta`)** y deja el servicio automático `vivoyoutube` corriendo al encender la Pi.
3. Vinculá Google Drive con `rclone` (una sola vez por Raspberry):
   ```bash
   rclone config
   ```
   - Elegí `n` (**New remote**).
   - Nombre: **`gdrive`**
   - Tipo: **`drive`** (Google Drive).
   - Dejá `client_id`, `client_secret` y `root_folder_id` vacíos (Enter) salvo que uses credenciales propias, elegí acceso completo (`1`), y completá el inicio de sesión con la **misma cuenta de Google** donde vas a publicar el Portal.
   - Verificá que funcione con:
     ```bash
     rclone lsd gdrive:
     ```
4. Abrí el panel de configuración desde cualquier celular o PC en la misma red Wi-Fi:
   `http://IP_DE_TU_RASPBERRY:5000`
   - **ID de Cancha:** poné `A` en la Raspberry de Cancha 1, `B` en la de Cancha 2, etc.
   - **Modo de Operación / Destino:** `Solo guardar jugadas en Drive (sin transmitir en vivo)` *(por defecto)*. También podés cambiarlo a YouTube / Instagram Live cuando quieras transmitir un torneo.
   - **RTSP URL:** pegá la dirección RTSP de la cámara de esa cancha.
   - **Pulsaciones (`1x / 2x / 3x`):** por defecto `20s / 40s / 60s` (podés editarlo a `15 / 30 / 45` si querés y guardar).
   - **Carpeta raíz en Google Drive:** `Videos Padel`.
   - Marcá **Iniciar captura automáticamente al encender la Raspberry Pi** y **Activar botón físico GPIO**.
   - Tocá **Guardar Configuración** y luego **Iniciar Captura / Vivo**.

> **Dato técnico:** en Linux/Raspberry Pi, el buffer circular se guarda en `/dev/shm` (memoria RAM) para **no desgastar la tarjeta microSD** con escritura continua las 24 horas. Solo los clips finales guardados se escriben temporalmente en `clips/` y se limpian automáticamente pasados 3 días (configurable).

### 2.4 Pruebas locales en Windows (opcional)
Si querés probar la captura antes de llevar la Raspberry al club:
```powershell
python web_ui.py
```
Abrí `http://localhost:5000`, elegí origen `Video Local`, poné `ejemplo.mp4`, dejá modo `Solo guardar jugadas en Drive`, y usá el botón **Guardar Jugada (1x / 2x / 3x)** en pantalla.

---

## 3. Parte B — Instalación del Portal Web en Google (paso a paso)

Tenés dos formas de subir el portal (la **Opción 1** no requiere instalar nada).

### Opción 1 — Copiar y pegar en el navegador (recomendada si no programás)

1. Entrá con la cuenta de Google del club a **[script.google.com](https://script.google.com/)** y tocá **Nuevo proyecto**.
2. Arriba a la izquierda, poné de nombre: `Portal Videos Pádel`.
3. En el menú izquierdo, tocá el ícono de **Configuración del proyecto** (el engranaje):
   - Tildá la casilla **"Mostrar el archivo de manifiesto 'appsscript.json' en el editor"**.
4. Volvé a **Editor** (`< >`):
   - Hacé clic en `appsscript.json`, borrá todo lo que tiene y pegá el contenido de [`portal-apps-script/appsscript.json`](portal-apps-script/appsscript.json).
   - Renombrá `Código.gs` a `Codigo.gs` (o reemplazalo) con el contenido de [`portal-apps-script/Codigo.gs`](portal-apps-script/Codigo.gs).
   - Tocá el botón **`+`** junto a "Archivos" para crear cada uno de los archivos restantes de la carpeta `portal-apps-script/`:
     - **Secuencia de secuencias de comandos (`.gs`):**
       - `LogicaPura` ← contenido de [`portal-apps-script/LogicaPura.gs`](portal-apps-script/LogicaPura.gs)
       - `Config` ← contenido de [`portal-apps-script/Config.gs`](portal-apps-script/Config.gs)
       - `DriveService` ← contenido de [`portal-apps-script/DriveService.gs`](portal-apps-script/DriveService.gs)
       - `SheetsService` ← contenido de [`portal-apps-script/SheetsService.gs`](portal-apps-script/SheetsService.gs)
     - **HTML (`.html`):**
       - `Index` ← contenido de [`portal-apps-script/Index.html`](portal-apps-script/Index.html)
       - `Estilos` ← contenido de [`portal-apps-script/Estilos.html`](portal-apps-script/Estilos.html)
       - `Scripts` ← contenido de [`portal-apps-script/Scripts.html`](portal-apps-script/Scripts.html)
       - `Terminos` ← contenido de [`portal-apps-script/Terminos.html`](portal-apps-script/Terminos.html)
   - Guardá todo con `Ctrl + S`.

### Opción 2 — Subir desde la terminal con `clasp`
Si preferís administrar el código desde esta carpeta con Node:
```cmd
npm.cmd install -g @google/clasp
clasp.cmd login
cd portal-apps-script
copy .clasp.json.example .clasp.json
```
Pegá tu `scriptId` en `.clasp.json` (o ejecutá `clasp.cmd create --type webapp --title "Portal Videos Padel"`) y subí los archivos con:
```cmd
clasp.cmd push
```

### Paso siguiente (obligatorio en ambas opciones): ejecutar `setup()` y autorizar permisos

1. En el editor de `script.google.com`, arriba en el selector de función (al lado de "Ejecutar" / "Depurar"), elegí **`setup`** y tocá **Ejecutar**.
2. Va a aparecer una ventana pidiendo permisos:
   - Tocá **Revisar permisos** y elegí tu cuenta de Google.
   - Si aparece la pantalla **"Google no verificó esta app"**:
     1. Tocá **Configuración avanzada** (abajo a la izquierda).
     2. Tocá **Ir a Portal Videos Pádel (no seguro)** *(dice así simplemente porque el script es privado tuyo y no está publicado en la tienda pública de Google)*.
     3. Tocá **Permitir**.
3. Al finalizar, en el **Registro de ejecución** vas a ver el link de tu nueva planilla **"Videos Pádel – Gestión"** en Google Drive y el ID de la carpeta **"Videos Padel"** (si ya existía por `rclone`, la detecta automáticamente y la reutiliza).
4. *(Opcional recomendado para probar sin Raspberry)*: en el mismo selector de función elegí **`crearDatosDePrueba`** y tocá **Ejecutar**. Eso crea clips de ejemplo en Drive para las canchas `A` y `B`.

### Publicar el Portal como Web App

1. En el editor de Apps Script, tocá arriba a la derecha **Implementar → Nueva implementación**.
2. En el engranaje de tipo, elegí **Aplicación web**.
3. Configurá exactamente así:
   - **Descripción:** `v1`
   - **Ejecutar como:** **Yo** *(tu cuenta de Google)*
   - **Quién tiene acceso:** **Cualquier persona** *(sin pedir inicio de sesión)*
4. Tocá **Implementar** y copiá la **URL de la aplicación web** (termina en `/exec`).

> **Importante:** cada vez que modifiques código en Apps Script en el futuro, usá **Implementar → Administrar implementaciones → editar (lápiz) → Nueva versión** para mantener la misma URL fija de los QRs. Los cambios que hagas en la **planilla de Google Sheets** (canchas, horarios, textos) NO requieren volver a implementar.

---

## 4. Armar los links fijos para los códigos QR de cada cancha

Con la URL que te dio Apps Script (por ejemplo `https://script.google.com/macros/s/TU_ID/exec`), armá un link fijo por cada cancha agregando `?cancha=ID` al final:

- **Cancha 1 (ID `A`):** `https://script.google.com/macros/s/TU_ID/exec?cancha=A`
- **Cancha 2 (ID `B`):** `https://script.google.com/macros/s/TU_ID/exec?cancha=B`

Ese link es fijo: podés generar tus QR con cualquier herramienta externa y poner en el cartel de cada cancha:
> *“¿Apretaste el botón verde? Escaneá y descargá tu jugada.”*

---

## 5. Cómo completar los datos legales de Términos y Condiciones

Antes de abrir el portal al público, abrí la planilla **"Videos Pádel – Gestión"**, entrá a la pestaña **`Config`** y completá la columna **Valor** para estas filas (reemplazan automáticamente los corchetes en `?pagina=terminos`):

| Clave en `Config` | Qué poner |
|---|---|
| `NOMBRE_CLUB` | Nombre comercial del complejo (ej: `Salta Pádel Club`) |
| `INSTAGRAM_CLUB` | Usuario de IG del club (ej: `@saltapadel`) |
| `LOGO_CLUB_URL` | Link público HTTPS de tu logo (opcional; si queda vacío muestra solo el nombre) |
| `RAZON_SOCIAL` | Titular legal o sociedad (ej: `Pádel Salta S.R.L.`) |
| `CUIT` | Número de CUIT |
| `DOMICILIO` | Dirección del complejo en Salta |
| `EMAIL_CONTACTO` | Email para consultas y revocación de imagen |
| `FECHA_PUBLICACION_TERMINOS` | Fecha desde la cual rigen los Términos (ej: `10/12/2026`) |
| `RETENCION_DIAS` | Días que se guardan los videos (por defecto `30`) |
| `TERMINOS_VERSION` | Versión actual (`1.0`). Si cambiás el texto legal, subila a `1.1` |

*(Los cambios en `Config` y `Canchas` se reflejan en el portal en hasta 3 minutos por la caché.)*

---

## 6. Cómo agregar canchas, cambiar horarios o actualizar Términos

- **Agregar una cancha nueva:**
  1. Abrí la pestaña **`Canchas`** de la planilla.
  2. Agregá una fila abajo, por ejemplo: `C | Cancha 3 – Techada | SI | 3`.
  3. Configurá su Raspberry Pi con `cancha_id = C` y armá su QR con `?cancha=C`.
  4. Para pausar una cancha en mantenimiento, cambiá `SI` por `NO` (sin borrar la fila).
- **Cambiar horarios del club:**
  1. En **`Config`**, editá `HORA_APERTURA` (por defecto `8`) y `HORA_CIERRE` (por defecto `2` para las `02:00` de la madrugada; si cerrara a medianoche poné `24`).
- **Activar avisos por email cuando piden publicar un video:**
  1. En **`Config`**, poné tu email en `EMAIL_AVISOS`.
  2. Elegí `INMEDIATO` o `RESUMEN_DIARIO` en `AVISO_NUEVOS_PEDIDOS`.
  3. Si elegiste `RESUMEN_DIARIO`, ejecutá una vez la función `configurarDisparadorResumenDiario` desde el editor de Apps Script.

---

## 7. Cómo usa la hoja `Publicaciones` el encargado de redes

Cada pedido de un jugador aparece como una fila nueva **arriba** de la hoja **`Publicaciones`** con:
- **`Usuario IG`** y **`Perfil IG`** (link directo para abrir Instagram y etiquetarlo).
- **`Cancha`**, **`Fecha del partido`**, **`Hora del clip`** y **`Nombre del archivo`**.
- **`Ver video`** y **`Descargar`** (links directos al clip).
- **`Estado`**: desplegable con colores:
  - **Pendiente** (amarillo) → todavía no se publicó.
  - **Publicado** (verde) → ya se subió a redes.
  - **Descartado** (gris) → no se va a subir.
- Columnas opcionales para control interno: `Publicado por`, `Fecha de publicación`, `Link de la publicación`, `Notas`.
- El filtro de encabezado en la fila 1 permite filtrar fácilmente solo por `Pendiente`.
- El sistema evita duplicados automáticamente si el mismo usuario pide dos veces el mismo archivo.

---

## 8. Limitaciones conocidas

1. **Validación del usuario de Instagram:** el portal valida el **formato** del usuario (1 a 30 caracteres, letras/números/punto/guion bajo, sin espacios ni puntos seguidos) y extrae el nombre desde links pegados (`instagram.com/usuario`). Instagram no permite verificar si una cuenta existe sin su API oficial, por lo que **no se realiza scraping**; si alguien escribe mal un usuario con formato válido, el club podrá verlo al abrir `Perfil IG`.
2. **Permisos en cuentas Google Workspace (empresas/instituciones):** algunas organizaciones bloquean compartir archivos de Drive con *"Cualquier persona con el enlace"*. Si pasa eso, vas a ver el aviso en la hoja **`Errores`** (`asegurarLecturaPublicaClip`) y los jugadores no podrán reproducir o descargar videos hasta habilitar el uso compartido externo en la consola de Google Workspace o usar una cuenta Gmail estándar para el portal.

---

## 9. Pruebas automatizadas y prueba manual (Android e iPhone)

### Pruebas automatizadas (en PC)
- **Lógica del portal (Node.js):**
  ```cmd
  node --test tests/pure_logic.test.js
  ```
- **Contrato Raspberry Pi / FFmpeg (Python):**
  ```cmd
  python -m unittest -v tests/rpi_naming_test.py
  ```

### Checklist de prueba manual (Android y iPhone)
1. **Crear datos de prueba:** ejecutá `crearDatosDePrueba()` en Apps Script (o apretá el botón verde en la Raspberry Pi).
2. **Escaneo de QR:** abrí `URL_WEB_APP?cancha=A` desde el celular. Verificá que venga preseleccionada la cancha `A`, la fecha correcta y el último turno.
3. **Validaciones Paso 1:**
   - Probá escribir `..juan` o `juan perez` → debe mostrar error debajo del campo.
   - Probá escribir `https://www.instagram.com/juan.perez_10/` → debe mostrar *"Te vamos a etiquetar como @juan.perez_10"*.
   - Probá elegir un rango de 5 horas → `"Hasta"` solo permite hasta 4 horas.
   - Tocá **Términos y Condiciones** → abre en otra pestaña con versión y fecha visibles, sin borrar lo cargado.
   - Sin tildar Términos → el botón **Continuar** queda deshabilitado.
4. **Resultados Paso 2:**
   - Tocá **Continuar** → muestra el indicador *"Paso 2 de 2 · Tus videos"* y los clips agrupados por turno.
   - Tocá la miniatura de un clip → carga el reproductor incrustado.
   - Probá **Descargar video** en **Android** (descarga `.mp4`) y en **iPhone** (Safari: si lo abre en pantalla, seguí la ayuda de *Compartir → Guardar en Archivos → Guardar video*).
   - Probá ir atrás con el botón del celular y con **Volver a buscar** → conserva los datos cargados.
5. **Pedido de publicación:**
   - Tildá 2 videos (probá también dejar IG vacío en el Paso 1 para verificar que te pida completarlo en el Paso 2) y tocá **Enviar pedido de publicación (2)**.
   - Verificá en la hoja **`Publicaciones`** que aparezcan las 2 filas en **Pendiente**, con link a Instagram, Ver y Descargar funcionando. Si repetís el pedido, no se duplican.
   - Verificá en **`Accesos`** que quedó registrada tu búsqueda con la versión de T&C.

---

## 10. Problemas frecuentes y soluciones

| Problema | Causa probable | Solución |
|---|---|---|
| No aparecen videos recién grabados | La Raspberry tardó unos segundos en subir por Wi-Fi | Esperá hasta 1 minuto después de apretar el botón verde y volvé a tocar **Continuar**. |
| El jugador ve "No encontramos videos" aunque el archivo está en Drive | El nombre del archivo no coincide o la cancha/fecha es otra | Revisá que esté en `Videos Padel/{CANCHA}/{AAAA-MM-DD}/` y se llame `{CANCHA}_{AAAA-MM-DD}_{HH-mm-ss}.mp4` con la hora correcta de Salta. Revisá también la hoja `Errores`. |
| Los videos no se reproducen o dan error de permiso en el celular | Restricción de Google Workspace o falta `rclone link` | Revisá la hoja `Errores`. En cuentas Workspace hay que habilitar compartir archivos con enlaces externos. |
| La Raspberry Pi no sube a Drive | Se venció la sesión de `rclone` o no hay Wi-Fi | En la Pi ejecutá `rclone config reconnect gdrive:`. Los clips quedan guardados localmente en `clips/` y la Pi reintenta subirlos automáticamente. |
| El botón físico en Raspberry Pi 5 no responde | Falta `python3-lgpio` o el cable está en otro pin | Verificá `sudo apt install -y python3-gpiozero python3-lgpio` y que el botón conecte el pin BCM configurado (por defecto GPIO 17 / pin físico 11) con GND. |
| Cambié un horario o agregué una cancha y no aparece en el portal | Caché de 3 minutos de Apps Script | Esperá 3 minutos y recargá la página del portal. |
