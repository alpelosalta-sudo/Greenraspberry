# ClipsIG — Botón de Jugadas de Pádel + Portal QR

Sistema dedicado exclusivamente a **guardar jugadas por botón** (sin transmisión en vivo):
1. **En tu casa (Windows, pruebas con `ejemplo.mp4`):** podés probar todo el flujo del buffer circular, botón `1x / 2x / 3x`, subida por `rclone` a Google Drive y el portal web.
2. **En el club (Raspberry Pi 5 + cámara Hikvision):** graba en memoria (`/dev/shm`) un bucle continuo sin exigir el procesador (`-c:v copy`) y, cuando un jugador aprieta el **botón verde**, guarda los últimos segundos y sube el clip a **Google Drive**.
3. **Para los jugadores (Google Apps Script):** escanean el **QR fijo de su cancha**, aceptan los Términos, descargan sus clips y pueden pedir que el club los publique en Instagram etiquetándolos.

---

## 1. Pruebas rápidas en tu casa (Windows + `ejemplo.mp4`)

La carpeta `ClipsIG` ya viene preconfigurada con `source_mode: "local_file"` y `local_video_path: "ejemplo.mp4"`.

1. Abrí una terminal dentro de `ClipsIG`:
   ```powershell
   cd ClipsIG
   python web_ui.py
   ```
2. Abrí `http://localhost:5000` en tu navegador.
3. Vas a ver que el buffer arranca automáticamente leyendo `ejemplo.mp4` en bucle.
4. Esperá unos 10–20 segundos y tocá **Guardar Jugada (1x / 2x / 3x)** (1 toque = 20s, 2 toques = 40s, 3 toques = 60s).
5. El clip se guarda en `clips/A/AAAA-MM-DD/A_AAAA-MM-DD_HH-mm-ss.mp4` y, si configuraste `rclone`, se sube automáticamente a `gdrive:Videos Padel/A/AAAA-MM-DD/`.

*(También podés probar por consola con `python raspberry.py -i ejemplo.mp4 --cancha A`.)*

---

## 2. Contrato de archivos (Raspberry Pi ↔ Google Drive ↔ Portal)

```text
Carpeta raíz en Google Drive (privada): Videos Padel/
  └── {CANCHA_ID}/
        └── {AAAA-MM-DD}/
              └── {CANCHA_ID}_{AAAA-MM-DD}_{HH-mm-ss}.mp4

Ejemplo:
Videos Padel/A/2026-12-09/A_2026-12-09_20-14-33.mp4
```

- Fecha y hora en **`America/Argentina/Salta`**.
- La carpeta raíz `Videos Padel` es **privada**; cada clip individual se comparte como **"Cualquier persona con el enlace – Lector"** (`rclone link` al subir, con respaldo automático desde el portal).

---

## 3. Despliegue en Raspberry Pi 5 (una unidad por cancha)

### 3.1 Cámara Hikvision
En la interfaz web de la cámara (**Configuración → Video/Audio**):
- **Codificación de video:** **H.264**
- **FPS:** 20, 25 o 30
- **Intervalo de I-Frame:** 40–60 (aprox. cada 2 segundos)
- URL RTSP: `rtsp://admin:TU_PASSWORD@IP_CAMARA:554/Streaming/Channels/101` (o `102` para Sub Stream)

### 3.2 Botón verde físico (GPIO)
Conectá el botón normalmente abierto entre:
- **Pin físico 11 (GPIO BCM 17)**
- **Pin físico 9 o 6 (GND)**

### 3.3 Instalación en la Pi
1. Copiá la carpeta `ClipsIG` a la Raspberry Pi 5.
2. Ejecutá:
   ```bash
   cd ClipsIG
   chmod +x install_rpi.sh
   ./install_rpi.sh
   ```
3. Vinculá Google Drive una vez:
   ```bash
   rclone config
   ```
   Creá un remote llamado **`gdrive`** de tipo **`drive`** con la cuenta de Google del club.
4. Entrá desde el navegador a `http://IP_DE_TU_RASPBERRY:5000`:
   - Cambiá **Origen del Video** a `Cámara IP Hikvision (RTSP)` y pegá la URL RTSP.
   - Poné el **ID de Cancha** (`A`, `B`, etc.).
   - Activá **Activar botón físico GPIO en Raspberry Pi**.
   - Tocá **Guardar Configuración** y **Iniciar Captura**.

---

## 4. Instalación del Portal Web en Google Apps Script

Todos los archivos del portal están en [`portal-apps-script/`](portal-apps-script/).

1. Entrá a **[script.google.com](https://script.google.com/)** → **Nuevo proyecto**.
2. En **Configuración del proyecto** (engranaje), activá **"Mostrar el archivo de manifiesto 'appsscript.json'"**.
3. Copiá los archivos de `portal-apps-script/`:
   - `appsscript.json`
   - `.gs`: `LogicaPura`, `Config`, `DriveService`, `SheetsService`, `Codigo`
   - `.html`: `Index`, `Estilos`, `Scripts`, `Terminos`
   *(Alternativa con terminal: usá `clasp` tomando como base [`portal-apps-script/.clasp.json.example`](portal-apps-script/.clasp.json.example).)*
4. Guardá (`Ctrl + S`), elegí la función **`setup`** arriba y tocá **Ejecutar**.
   - Cuando aparezca **"Google no verificó esta app"** → **Configuración avanzada → Ir a ... (no seguro) → Permitir**.
5. *(Opcional)* Ejecutá **`crearDatosDePrueba`** para generar clips de ejemplo en Drive.
6. Publicá el portal: **Implementar → Nueva implementación → Aplicación web**:
   - **Ejecutar como:** `Yo`
   - **Quién tiene acceso:** `Cualquier persona`
7. Copiá la URL terminada en `/exec` y armá tus QR fijos por cancha:
   - Cancha A: `URL_WEB_APP?cancha=A`
   - Cancha B: `URL_WEB_APP?cancha=B`

---

## 5. Planilla `"Videos Pádel – Gestión"`

- **`Config`**: editá horarios (`HORA_APERTURA = 8`, `HORA_CIERRE = 2`), `RETENCION_DIAS`, `NOMBRE_CLUB`, `LOGO_CLUB_URL`, `EMAIL_AVISOS`, `AVISO_NUEVOS_PEDIDOS` (`NO` / `INMEDIATO` / `RESUMEN_DIARIO`) y los datos legales de Términos (`RAZON_SOCIAL`, `CUIT`, `DOMICILIO`, `EMAIL_CONTACTO`, `FECHA_PUBLICACION_TERMINOS`, `TERMINOS_VERSION`).
- **`Canchas`**: agregá o pausá canchas (`SI`/`NO`) sin tocar código.
- **`Publicaciones`**: hoja del encargado de redes (filas nuevas arriba, colores en `Estado`: `Pendiente` / `Publicado` / `Descartado`, links directos a IG, Ver y Descargar, sin duplicados).
- **`Accesos`**: registro de aceptación de T&C por cada búsqueda.
- **`Errores`**: log técnico interno.

---

## 6. Detección de gestos (YOLO Pose), ocupación y benchmarks

Toda la configuración de IA está centralizada en [`config.yaml`](config.yaml):

- **Gestos (`gesture_detector.py`):** usa una única inferencia `YOLO Pose` por frame (1, 2 o 5 FPS configurables, independiente del buffer de 25 FPS) + `ByteTrack` por ID de jugador (`IDLE → GESTURE_CANDIDATE → GESTURE_CONFIRMED → COOLDOWN`). Por defecto detecta **ambos brazos levantados (`both_arms`) durante ≥ 3.0 s** (`cooldown` 30 s) y recorta **20 segundos previos al inicio del gesto** (excluyendo los 3 s en los que levantaron los brazos).
- **Ocupación (`occupancy_tracker.py`):** módulo independiente con ROI poligonal (`roi_polygon`), umbrales `5 s` ocupado / `120 s` desocupado y exportación automática en `data/occupancy_sessions_*.csv` y `data/occupancy_stats_*.json`.
- **Multicancha (`vision_pipeline.py`):** soporta `single_court` (1 Pi por cancha) y `multi_court` (compartiendo el modelo YOLO cargado en memoria entre cámaras).
- **Benchmarks reales (`benchmark.py`):**
  ```bash
  python benchmark.py --video ejemplo.mp4 --duration 10
  python benchmark.py --video ejemplo.mp4 --try-ncnn
  ```
  Guarda métricas medidas (FPS de captura/IA, ms por inferencia, CPU por núcleo y total 4 núcleos, RAM y temperatura de Raspberry Pi) en `benchmarks/`.

---

## 7. Pruebas automatizadas

```cmd
node --test tests/pure_logic.test.js
python -m unittest -v tests/rpi_naming_test.py tests/ai_pipeline_test.py
```
