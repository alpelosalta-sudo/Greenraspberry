import json
import mimetypes
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from streamer import StreamManager, capture_preview_jpeg, load_config, resolve_logo_path, save_config

manager = StreamManager()

HTML_PAGE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>VivoYouTube + Instagram - Hikvision Streamer</title>
  <style>
    body { font-family: system-ui, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; }
    .container { max-width: 760px; margin: 0 auto; }
    .card { background: #1e293b; border-radius: 12px; padding: 20px; margin-bottom: 16px; border: 1px solid #334155; }
    h1 { margin-top: 0; font-size: 1.4rem; }
    label { display: block; font-size: 0.9rem; margin: 10px 0 4px; color: #94a3b8; }
    input, select { width: 100%; padding: 10px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; box-sizing: border-box; }
    .row { display: flex; gap: 12px; margin-top: 14px; flex-wrap: wrap; }
    .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    button { padding: 10px 18px; border: none; border-radius: 8px; cursor: pointer; font-weight: 600; }
    .btn-start { background: #16a34a; color: white; }
    .btn-stop { background: #dc2626; color: white; }
    .btn-save { background: #2563eb; color: white; }
    .btn-ig { background: #db2777; color: white; }
    .btn-muted { background: #334155; color: #e2e8f0; }
    .crop-stage { position: relative; width: 100%; max-width: 700px; background: #020617; border: 1px solid #475569; border-radius: 8px; overflow: hidden; user-select: none; touch-action: none; cursor: crosshair; }
    .crop-box { position: absolute; border: 2px solid #22c55e; box-shadow: 0 0 0 9999px rgba(2, 6, 23, 0.55); box-sizing: border-box; cursor: move; }
    .crop-handle { position: absolute; width: 12px; height: 12px; background: #22c55e; border: 1px solid #052e16; border-radius: 2px; box-sizing: border-box; }
    .handle-nw { top: -6px; left: -6px; cursor: nwse-resize; }
    .handle-ne { top: -6px; right: -6px; cursor: nesw-resize; }
    .handle-sw { bottom: -6px; left: -6px; cursor: nesw-resize; }
    .handle-se { bottom: -6px; right: -6px; cursor: nwse-resize; }
    .logo-stage { position: relative; width: 100%; max-width: 300px; aspect-ratio: 9 / 16; background: #020617; border: 1px solid #475569; border-radius: 8px; overflow: hidden; user-select: none; touch-action: none; margin-top: 8px; }
    .logo-box { position: absolute; border: 2px dashed #ec4899; box-sizing: border-box; cursor: move; }
    .logo-handle { position: absolute; width: 14px; height: 14px; right: -7px; bottom: -7px; background: #ec4899; border: 1px solid #500724; border-radius: 2px; cursor: nwse-resize; }
    .badge { display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 0.85rem; font-weight: 600; }
    .stopped { background: #475569; }
    .running { background: #16a34a; }
    .reconnecting { background: #d97706; }
    .error { background: #dc2626; }
    pre { background: #020617; padding: 12px; border-radius: 8px; max-height: 280px; overflow-y: auto; font-size: 0.8rem; white-space: pre-wrap; }
  </style>
</head>
<body>
  <div class="container">
    <div class="card">
      <h1>Videos Pádel + Vivo - Cámara IP Hikvision</h1>
      <div>Estado captura: <span id="status" class="badge stopped">stopped</span> · Botón GPIO: <span id="gpioBadge" class="badge stopped">inactivo</span></div>
      <div id="gpioDetail" style="font-size:0.82rem; color:#94a3b8; margin-top:6px;"></div>
      <div id="lastError" style="color:#fca5a5; margin-top:8px; font-size:0.9rem;"></div>
      <div class="row">
        <button class="btn-start" onclick="control('start')">Iniciar Captura / Vivo</button>
        <button class="btn-stop" onclick="control('stop')">Detener</button>
      </div>
    </div>

    <div class="card">
      <h2 style="margin-top:0; font-size:1.1rem;">Guardar Jugada en Google Drive</h2>
      <div id="replayHint" style="font-size:0.85rem; color:#94a3b8; margin-bottom:10px;">
        Apretá el botón durante el juego: <strong>1 vez = últimos 20s</strong> · <strong>2 veces = 40s</strong> · <strong>3 veces = 60s</strong>.
      </div>
      <div class="row" style="margin-top:0; align-items:center;">
        <button type="button" class="btn-ig" style="font-size:1rem; padding:12px 20px;" onclick="pressReplayButton()">Guardar Jugada (1x / 2x / 3x)</button>
        <span id="replayStatusText" style="font-size:0.9rem; color:#cbd5e1;">Listo.</span>
      </div>
      <div id="replayClipsList" style="margin-top:12px; display:flex; flex-direction:column; gap:8px;"></div>
    </div>

    <div class="card">
      <h2 style="margin-top:0; font-size:1.1rem;">Configuración Raspberry Pi / Cancha</h2>
      <div class="grid2">
        <div>
          <label>ID de Cancha (ej: A, B)</label>
          <input id="cancha_id" type="text" placeholder="A" />
        </div>
        <div>
          <label>Zona Horaria</label>
          <input id="timezone" type="text" placeholder="America/Argentina/Salta" />
        </div>
      </div>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:10px;">
        <input id="auto_start" type="checkbox" style="width:auto;" />
        Iniciar captura automáticamente al encender la Raspberry Pi
      </label>

      <label>Origen del Video</label>
      <select id="source_mode">
        <option value="rtsp">Cámara IP (RTSP)</option>
        <option value="local_file">Video Local (Pruebas en bucle)</option>
      </select>
      <label>RTSP URL (Hikvision)</label>
      <input id="rtsp_url" type="text" />
      <label>Ruta del Video Local (para pruebas)</label>
      <input id="local_video_path" type="text" placeholder="Ej: ejemplo.mp4" />

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <label>Modo de Operación / Destino</label>
      <select id="stream_target" onchange="toggleLiveFields()">
        <option value="replay_only">Solo guardar jugadas en Drive (sin transmitir en vivo)</option>
        <option value="youtube">Solo YouTube Live</option>
        <option value="instagram">Solo Instagram Live (9:16 con bandas negras)</option>
        <option value="both">Simultáneo: YouTube + Instagram Live</option>
      </select>

      <div id="liveStreamSection">
        <label>YouTube Stream Key</label>
        <input id="youtube_stream_key" type="password" />

        <label>Instagram Stream Key (Live Producer)</label>
        <input id="instagram_stream_key" type="password" placeholder="Clave obtenida desde instagram.com -> Crear -> Video en vivo" />
        <label>Instagram RTMPS URL</label>
        <input id="instagram_rtmp_url" type="text" placeholder="rtmps://live-upload.instagram.com:443/rtmp" />
        <div class="grid2">
          <div>
            <label>Resolución Instagram (9:16 bandas negras)</label>
            <select id="instagram_scale">
              <option value="720x1280">720x1280 (720p Vertical - Recomendado RPi)</option>
              <option value="1080x1920">1080x1920 (1080p Vertical)</option>
            </select>
          </div>
          <div>
            <label>Bitrate Instagram</label>
            <select id="instagram_bitrate">
              <option value="2500k">2500k (Recomendado 720p)</option>
              <option value="3500k">3500k</option>
              <option value="4500k">4500k (Recomendado 1080p)</option>
            </select>
          </div>
          <div>
            <label>FPS Instagram</label>
            <select id="instagram_fps">
              <option value="30">30 fps (Recomendado)</option>
              <option value="25">25 fps</option>
              <option value="20">20 fps (Nativo cámara - menos CPU)</option>
            </select>
          </div>
          <div>
            <label>Girar Video para Instagram</label>
            <select id="instagram_rotate">
              <option value="0">0° (Sin girar)</option>
              <option value="90">90° horario (aprovecha pantalla vertical)</option>
              <option value="270">90° antihorario (-90°)</option>
              <option value="180">180° (invertido)</option>
            </select>
          </div>
        </div>
      </div>

      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:12px;">
        <input id="dry_run" type="checkbox" style="width:auto;" />
        Modo prueba local (no transmite a YouTube/Instagram)
      </label>
      <label>Modo de Video</label>
      <select id="video_mode">
        <option value="copy">copy (Recomendado Raspberry Pi - cero CPU, requiere H.264 en cámara)</option>
        <option value="reencode">reencode (Recodifica a H.264 - usa más CPU)</option>
      </select>
      <label>Modo de Audio</label>
      <select id="audio_mode">
        <option value="camera">camera (Audio desde la cámara IP / video local)</option>
        <option value="silence">silence (Pista de silencio automática)</option>
      </select>

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0;">
        <input id="vf_enabled" type="checkbox" style="width:auto;" />
        Activar Reencuadre (Reframing) / Corrección de Lente (recodifica a H.264)
      </label>
      <div class="grid2" style="margin-top:8px;">
        <div>
          <label>Posición X (%)</label>
          <input id="crop_x_pct" type="number" min="0" max="99" step="1" oninput="updatePreview()" />
        </div>
        <div>
          <label>Posición Y (%)</label>
          <input id="crop_y_pct" type="number" min="0" max="99" step="1" oninput="updatePreview()" />
        </div>
        <div>
          <label>Ancho (%)</label>
          <input id="crop_w_pct" type="number" min="1" max="100" step="1" oninput="updatePreview()" />
        </div>
        <div>
          <label>Alto (%)</label>
          <input id="crop_h_pct" type="number" min="1" max="100" step="1" oninput="updatePreview()" />
        </div>
        <div>
          <label>Corrección de Lente (k1: -0.5 a 0.5)</label>
          <input id="lens_k1" type="number" min="-0.5" max="0.5" step="0.02" />
        </div>
        <div>
          <label>Resolución de Salida (YouTube)</label>
          <select id="output_scale">
            <option value="1280x720">1280x720 (720p - Recomendado RPi)</option>
            <option value="1920x1080">1920x1080 (1080p)</option>
            <option value="original">Original (sin escalar)</option>
          </select>
        </div>
      </div>
      <div style="margin-top:14px;">
        <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:6px; flex-wrap:wrap; gap:8px;">
          <span style="font-size:0.85rem; color:#94a3b8;">Dibujá o arrastrá el recuadro sobre la imagen original para reencuadrar:</span>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button type="button" class="btn-save" style="padding:6px 12px; font-size:0.8rem;" onclick="loadSourcePreview(false)">Cargar Frame Original</button>
            <button type="button" class="btn-muted" style="padding:6px 12px; font-size:0.8rem;" onclick="resetCrop()">Resetear 100%</button>
          </div>
        </div>
        <div id="cropStage" class="crop-stage">
          <img id="sourcePreviewImg" alt="Frame original" draggable="false" style="display:none; width:100%; height:auto; pointer-events:none;" />
          <div id="sourcePlaceholder" style="min-height:140px; display:flex; align-items:center; justify-content:center; padding:24px 16px; text-align:center; color:#94a3b8; font-size:0.85rem;">Cargando imagen original...</div>
          <div id="cropBox" class="crop-box" style="display:none;">
            <div class="crop-handle handle-nw" data-handle="nw"></div>
            <div class="crop-handle handle-ne" data-handle="ne"></div>
            <div class="crop-handle handle-sw" data-handle="sw"></div>
            <div class="crop-handle handle-se" data-handle="se"></div>
          </div>
        </div>
        <div id="cropReadout" style="font-size:0.8rem; color:#86efac; margin-top:6px;"></div>
        <div id="sourceError" style="color:#fca5a5; font-size:0.8rem; margin-top:4px;"></div>
      </div>

      <div style="margin-top:14px;">
        <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:6px; flex-wrap:wrap; gap:8px;">
          <span style="font-size:0.85rem; color:#94a3b8;">Vista previa final (con recorte, escala, rotación y logo aplicados):</span>
          <div style="display:flex; gap:8px;">
            <button type="button" class="btn-save" style="padding:6px 12px; font-size:0.8rem;" onclick="loadRealPreview('youtube')">Vista Previa YouTube</button>
            <button type="button" class="btn-ig" style="padding:6px 12px; font-size:0.8rem;" onclick="loadRealPreview('instagram')">Vista Previa Instagram (9:16)</button>
          </div>
        </div>
        <img id="previewImg" alt="Vista previa" style="max-width:420px; max-height:420px; width:auto; border-radius:6px; border:1px solid #475569; display:none;" />
        <div id="previewError" style="color:#fca5a5; font-size:0.8rem; margin-top:4px;"></div>
      </div>

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <h3 style="margin:0 0 6px; font-size:1rem;">Logo sobre el Video (logo.png)</h3>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:6px;">
        <input id="logo_enabled" type="checkbox" style="width:auto;" onchange="updateLogoPreview()" />
        Mostrar logo en la transmisión
      </label>
      <div class="grid2" style="margin-top:8px;">
        <div>
          <label>Archivo de logo (relativo o ruta completa)</label>
          <input id="logo_path" type="text" placeholder="logo.png" />
        </div>
        <div>
          <label>Tamaño / Ancho del logo (%): <span id="logoScaleVal">18</span>%</label>
          <input id="logo_scale_range" type="range" min="3" max="70" step="1" value="18" style="padding:0;" oninput="syncLogoScale(this.value)" />
        </div>
        <div>
          <label>Posición X (%)</label>
          <input id="logo_x_pct" type="number" min="0" max="98" step="1" oninput="updateLogoPreview()" />
        </div>
        <div>
          <label>Posición Y (%)</label>
          <input id="logo_y_pct" type="number" min="0" max="98" step="1" oninput="updateLogoPreview()" />
        </div>
      </div>
      <div style="margin-top:8px; display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
        <div>
          <label style="display:inline-block; margin:0 8px 0 0;">Escala exacta (%):</label>
          <input id="logo_scale_pct" type="number" min="3" max="70" step="1" style="width:90px; display:inline-block; padding:6px 8px;" oninput="syncLogoScale(this.value)" />
        </div>
        <div>
          <label style="display:inline-block; margin:0 8px 0 0;">Rotación del logo:</label>
          <select id="logo_rotate" style="width:auto; display:inline-block; padding:6px 10px;" onchange="updateLogoPreview()">
            <option value="0">0° (Sin girar)</option>
            <option value="90">90° horario</option>
            <option value="270">90° antihorario (-90°)</option>
            <option value="180">180° (invertido)</option>
          </select>
        </div>
      </div>
      <div class="row" style="margin-top:10px; gap:6px;">
        <button type="button" class="btn-ig" style="padding:6px 10px; font-size:0.78rem;" onclick="setLogoCanvasMode('instagram')">Canvas Vertical (Instagram 9:16)</button>
        <button type="button" class="btn-save" style="padding:6px 10px; font-size:0.78rem;" onclick="setLogoCanvasMode('youtube')">Canvas Horizontal (YouTube 16:9)</button>
        <button type="button" class="btn-muted" style="padding:6px 10px; font-size:0.78rem;" onclick="loadLogoBg()">Cargar Fondo de Cámara</button>
      </div>
      <div class="row" style="margin-top:8px; gap:6px;">
        <button type="button" class="btn-muted" style="padding:5px 9px; font-size:0.75rem;" onclick="placeLogoPreset('tl')">Sup. Izq</button>
        <button type="button" class="btn-muted" style="padding:5px 9px; font-size:0.75rem;" onclick="placeLogoPreset('tr')">Sup. Der</button>
        <button type="button" class="btn-muted" style="padding:5px 9px; font-size:0.75rem;" onclick="placeLogoPreset('bl')">Inf. Izq</button>
        <button type="button" class="btn-muted" style="padding:5px 9px; font-size:0.75rem;" onclick="placeLogoPreset('br')">Inf. Der</button>
        <button type="button" class="btn-muted" style="padding:5px 9px; font-size:0.75rem;" onclick="placeLogoPreset('center')">Centrar</button>
      </div>
      <div id="logoStage" class="logo-stage">
        <img id="logoBgImg" alt="Fondo de pantalla" draggable="false" style="display:none; width:100%; height:100%; object-fit:fill; pointer-events:none;" />
        <div id="logoPlaceholder" style="position:absolute; inset:0; display:flex; align-items:center; justify-content:center; padding:16px; text-align:center; color:#64748b; font-size:0.8rem; pointer-events:none;">
          Arrastrá el logo y escalalo desde su esquina inferior derecha (opcional: tocá "Cargar Fondo de Cámara")
        </div>
        <div id="logoBox" class="logo-box">
          <img id="logoOverlayImg" alt="Logo" draggable="false" style="width:100%; height:auto; display:block; pointer-events:none;" />
          <div id="logoResizeHandle" class="logo-handle" data-logo-resize="1"></div>
        </div>
      </div>
      <div id="logoReadout" style="font-size:0.8rem; color:#f9a8d4; margin-top:6px;"></div>
      <div id="logoBgError" style="color:#fca5a5; font-size:0.8rem; margin-top:4px;"></div>

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <h3 style="margin:0 0 6px; font-size:1rem;">Jugadas, Botón Verde y Google Drive (rclone)</h3>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:6px;">
        <input id="replay_enabled" type="checkbox" style="width:auto;" />
        Activar buffer circular de jugadas
      </label>
      <div class="grid2" style="margin-top:6px;">
        <div>
          <label>1 pulsación (segundos)</label>
          <input id="replay_1x_seconds" type="number" min="5" max="180" step="1" />
        </div>
        <div>
          <label>2 pulsaciones (segundos)</label>
          <input id="replay_2x_seconds" type="number" min="5" max="180" step="1" />
        </div>
        <div>
          <label>3 pulsaciones (segundos)</label>
          <input id="replay_3x_seconds" type="number" min="5" max="180" step="1" />
        </div>
        <div>
          <label>Ventana multipulsación (s)</label>
          <input id="replay_press_window_seconds" type="number" min="0.4" max="4.0" step="0.1" />
        </div>
      </div>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:10px;">
        <input id="gdrive_enabled" type="checkbox" style="width:auto;" />
        Subir automáticamente a Google Drive (vía rclone)
      </label>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:6px;">
        <input id="gdrive_share_public" type="checkbox" style="width:auto;" />
        Compartir cada clip con enlace público automáticamente (rclone link)
      </label>
      <div class="grid2" style="margin-top:6px;">
        <div>
          <label>Remote rclone (ej. gdrive)</label>
          <input id="gdrive_remote" type="text" placeholder="gdrive" />
        </div>
        <div>
          <label>Carpeta raíz en Google Drive</label>
          <input id="gdrive_folder" type="text" placeholder="Videos Padel" />
        </div>
        <div>
          <label>Ejecutable rclone</label>
          <input id="rclone_path" type="text" placeholder="rclone" />
        </div>
        <div>
          <label>Retención clips locales en Pi (días)</label>
          <input id="local_clips_retention_days" type="number" min="0" max="60" step="1" />
        </div>
        <div>
          <label>Pin GPIO Raspberry Pi (BCM)</label>
          <input id="gpio_button_pin" type="number" min="2" max="27" step="1" />
        </div>
        <div>
          <label>Ejecutable FFmpeg</label>
          <input id="ffmpeg_path" type="text" placeholder="ffmpeg" />
        </div>
      </div>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:8px;">
        <input id="gpio_button_enabled" type="checkbox" style="width:auto;" />
        Activar botón físico GPIO en Raspberry Pi (botón entre pin BCM y GND)
      </label>

      <div class="row">
        <button class="btn-save" onclick="saveConfig()">Guardar Configuración</button>
      </div>
    </div>

    <div class="card">
      <h2 style="margin-top:0; font-size:1.1rem;">Logs recientes</h2>
      <pre id="logs">Cargando...</pre>
    </div>
  </div>

  <script>
    function toggleLiveFields() {
      const target = document.getElementById('stream_target').value;
      document.getElementById('liveStreamSection').style.display = target === 'replay_only' ? 'none' : 'block';
    }

    function updateReplayHint() {
      const s1 = Number(document.getElementById('replay_1x_seconds').value || 20);
      const s2 = Number(document.getElementById('replay_2x_seconds').value || 40);
      const s3 = Number(document.getElementById('replay_3x_seconds').value || 60);
      const hint = document.getElementById('replayHint');
      hint.innerHTML = '';
      hint.appendChild(document.createTextNode('Apretá el botón durante el juego: '));
      for (const [idx, sec] of [[1, s1], [2, s2], [3, s3]]) {
        const strong = document.createElement('strong');
        strong.textContent = `${idx} ${idx === 1 ? 'vez' : 'veces'} = ${sec}s`;
        hint.appendChild(strong);
        if (idx < 3) hint.appendChild(document.createTextNode(' · '));
      }
    }

    async function loadConfig() {
      const res = await fetch('/api/config');
      const cfg = await res.json();
      document.getElementById('cancha_id').value = cfg.cancha_id || 'A';
      document.getElementById('timezone').value = cfg.timezone || 'America/Argentina/Salta';
      document.getElementById('auto_start').checked = cfg.auto_start !== false;
      document.getElementById('source_mode').value = cfg.source_mode || 'rtsp';
      document.getElementById('rtsp_url').value = cfg.rtsp_url || '';
      document.getElementById('local_video_path').value = cfg.local_video_path || '';
      document.getElementById('stream_target').value = cfg.stream_target || 'replay_only';
      document.getElementById('youtube_stream_key').value = cfg.youtube_stream_key || '';
      document.getElementById('instagram_stream_key').value = cfg.instagram_stream_key || '';
      document.getElementById('instagram_rtmp_url').value = cfg.instagram_rtmp_url || 'rtmps://live-upload.instagram.com:443/rtmp';
      document.getElementById('instagram_scale').value = cfg.instagram_scale || '720x1280';
      document.getElementById('instagram_bitrate').value = cfg.instagram_bitrate || '2500k';
      document.getElementById('instagram_fps').value = String(cfg.instagram_fps ?? 30);
      document.getElementById('instagram_rotate').value = String(cfg.instagram_rotate ?? 0);
      document.getElementById('dry_run').checked = !!cfg.dry_run;
      document.getElementById('video_mode').value = cfg.video_mode || 'copy';
      document.getElementById('audio_mode').value = cfg.audio_mode || 'camera';
      document.getElementById('vf_enabled').checked = !!cfg.vf_enabled;
      document.getElementById('crop_x_pct').value = cfg.crop_x_pct ?? 0;
      document.getElementById('crop_y_pct').value = cfg.crop_y_pct ?? 0;
      document.getElementById('crop_w_pct').value = cfg.crop_w_pct ?? 100;
      document.getElementById('crop_h_pct').value = cfg.crop_h_pct ?? 100;
      document.getElementById('lens_k1').value = cfg.lens_k1 ?? 0;
      document.getElementById('output_scale').value = cfg.output_scale || '1280x720';
      document.getElementById('logo_enabled').checked = !!cfg.logo_enabled;
      document.getElementById('logo_path').value = cfg.logo_path || 'logo.png';
      document.getElementById('logo_x_pct').value = cfg.logo_x_pct ?? 5;
      document.getElementById('logo_y_pct').value = cfg.logo_y_pct ?? 5;
      document.getElementById('logo_scale_pct').value = cfg.logo_scale_pct ?? 18;
      document.getElementById('logo_scale_range').value = cfg.logo_scale_pct ?? 18;
      document.getElementById('logo_rotate').value = String(cfg.logo_rotate ?? 0);
      document.getElementById('replay_enabled').checked = cfg.replay_enabled !== false;
      document.getElementById('replay_1x_seconds').value = cfg.replay_1x_seconds ?? 20;
      document.getElementById('replay_2x_seconds').value = cfg.replay_2x_seconds ?? 40;
      document.getElementById('replay_3x_seconds').value = cfg.replay_3x_seconds ?? 60;
      document.getElementById('replay_press_window_seconds').value = cfg.replay_press_window_seconds ?? 1.5;
      document.getElementById('gdrive_enabled').checked = cfg.gdrive_enabled !== false;
      document.getElementById('gdrive_share_public').checked = cfg.gdrive_share_public !== false;
      document.getElementById('gdrive_remote').value = cfg.gdrive_remote || 'gdrive';
      document.getElementById('gdrive_folder').value = cfg.gdrive_folder || 'Videos Padel';
      document.getElementById('rclone_path').value = cfg.rclone_path || 'rclone';
      document.getElementById('local_clips_retention_days').value = cfg.local_clips_retention_days ?? 3;
      document.getElementById('ffmpeg_path').value = cfg.ffmpeg_path || 'ffmpeg';
      document.getElementById('gpio_button_enabled').checked = cfg.gpio_button_enabled !== false;
      document.getElementById('gpio_button_pin').value = cfg.gpio_button_pin ?? 17;
      toggleLiveFields();
      updateReplayHint();
      updatePreview();
      setLogoCanvasMode((cfg.stream_target || 'instagram') === 'youtube' ? 'youtube' : 'instagram');
      loadLogoImage();
      loadSourcePreview(true);
    }

    let logoCanvasMode = 'instagram';

    function setLogoCanvasMode(mode) {
      logoCanvasMode = mode === 'youtube' ? 'youtube' : 'instagram';
      const stage = document.getElementById('logoStage');
      if (logoCanvasMode === 'instagram') {
        const parts = (document.getElementById('instagram_scale').value || '720x1280').toLowerCase().split('x');
        const w = Number(parts[0]) || 720;
        const h = Number(parts[1]) || 1280;
        stage.style.aspectRatio = `${w} / ${h}`;
        stage.style.maxWidth = '300px';
      } else {
        const outScale = document.getElementById('output_scale').value || '1280x720';
        let w = 1280, h = 720;
        if (outScale.includes('x')) {
          const parts = outScale.toLowerCase().split('x');
          w = Number(parts[0]) || 1280;
          h = Number(parts[1]) || 720;
        }
        stage.style.aspectRatio = `${w} / ${h}`;
        stage.style.maxWidth = '520px';
      }
      updateLogoPreview();
    }

    function loadLogoImage() {
      const img = document.getElementById('logoOverlayImg');
      img.onload = () => updateLogoPreview();
      img.src = '/api/logo?t=' + Date.now();
    }

    async function loadLogoBg() {
      await saveConfig(true);
      loadLogoImage();
      const errEl = document.getElementById('logoBgError');
      const bg = document.getElementById('logoBgImg');
      const ph = document.getElementById('logoPlaceholder');
      errEl.textContent = 'Cargando fondo...';
      const res = await fetch('/api/preview?target=' + encodeURIComponent(logoCanvasMode) + '&no_logo=1&t=' + Date.now());
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        errEl.textContent = data.error || 'No se pudo cargar el fondo.';
        return;
      }
      const blob = await res.blob();
      bg.onload = () => {
        bg.style.display = 'block';
        ph.style.display = 'none';
        updateLogoPreview();
      };
      bg.src = URL.createObjectURL(blob);
      errEl.textContent = '';
    }

    function syncLogoScale(val) {
      const s = Math.max(3, Math.min(70, Math.round(Number(val || 18))));
      document.getElementById('logo_scale_pct').value = s;
      document.getElementById('logo_scale_range').value = s;
      updateLogoPreview();
    }

    function getLogoBoxPctBounds() {
      const stage = document.getElementById('logoStage');
      const box = document.getElementById('logoBox');
      const sw = stage.clientWidth || 300;
      const sh = stage.clientHeight || 533;
      const bwPct = (box.offsetWidth / sw) * 100;
      const bhPct = (box.offsetHeight / sh) * 100;
      return { bwPct, bhPct };
    }

    function getLogoState() {
      const s = Math.max(3, Math.min(70, Number(document.getElementById('logo_scale_pct').value || 18)));
      const x = Math.max(0, Math.min(98, Number(document.getElementById('logo_x_pct').value || 0)));
      const y = Math.max(0, Math.min(98, Number(document.getElementById('logo_y_pct').value || 0)));
      return { x, y, s };
    }

    function setLogoState(x, y, s) {
      s = Math.max(3, Math.min(70, Math.round(s)));
      document.getElementById('logo_scale_pct').value = s;
      document.getElementById('logo_scale_range').value = s;
      document.getElementById('logoBox').style.width = s + '%';
      const { bwPct, bhPct } = getLogoBoxPctBounds();
      const maxX = Math.max(0, 100 - bwPct);
      const maxY = Math.max(0, 100 - bhPct);
      x = Math.max(0, Math.min(maxX, Math.round(x * 10) / 10));
      y = Math.max(0, Math.min(maxY, Math.round(y * 10) / 10));
      document.getElementById('logo_x_pct').value = Math.round(x);
      document.getElementById('logo_y_pct').value = Math.round(y);
      updateLogoPreview();
    }

    function placeLogoPreset(preset) {
      const s = Number(document.getElementById('logo_scale_pct').value || 18);
      document.getElementById('logoBox').style.width = s + '%';
      const { bwPct, bhPct } = getLogoBoxPctBounds();
      const margin = 4;
      if (preset === 'tl') setLogoState(margin, margin, s);
      else if (preset === 'tr') setLogoState(Math.max(0, 100 - bwPct - margin), margin, s);
      else if (preset === 'bl') setLogoState(margin, Math.max(0, 100 - bhPct - margin), s);
      else if (preset === 'br') setLogoState(Math.max(0, 100 - bwPct - margin), Math.max(0, 100 - bhPct - margin), s);
      else setLogoState(Math.max(0, (100 - bwPct) / 2), Math.max(0, (100 - bhPct) / 2), s);
    }

    function updateLogoPreview() {
      const { x, y, s } = getLogoState();
      const rot = Number(document.getElementById('logo_rotate').value || 0);
      const box = document.getElementById('logoBox');
      const img = document.getElementById('logoOverlayImg');
      const enabled = document.getElementById('logo_enabled').checked;
      box.style.width = s + '%';
      box.style.left = x + '%';
      box.style.top = y + '%';
      box.style.opacity = enabled ? '1' : '0.35';
      img.style.transform = `rotate(${rot}deg)`;
      document.getElementById('logoScaleVal').textContent = String(Math.round(s));
      document.getElementById('logoReadout').textContent =
        `Logo (${logoCanvasMode === 'instagram' ? 'Vertical 9:16' : 'Horizontal 16:9'}): X=${Math.round(x)}% · Y=${Math.round(y)}% · Ancho=${Math.round(s)}% · Rotación=${rot}°` +
        (enabled ? '' : ' (desactivado)');
    }

    function getCropState() {
      const x = Math.max(0, Math.min(99, Math.round(Number(document.getElementById('crop_x_pct').value || 0))));
      const y = Math.max(0, Math.min(99, Math.round(Number(document.getElementById('crop_y_pct').value || 0))));
      const w = Math.max(1, Math.min(100 - x, Math.round(Number(document.getElementById('crop_w_pct').value || 100))));
      const h = Math.max(1, Math.min(100 - y, Math.round(Number(document.getElementById('crop_h_pct').value || 100))));
      return { x, y, w, h };
    }

    function setCropState(x, y, w, h) {
      x = Math.max(0, Math.min(99, Math.round(x)));
      y = Math.max(0, Math.min(99, Math.round(y)));
      w = Math.max(1, Math.min(100 - x, Math.round(w)));
      h = Math.max(1, Math.min(100 - y, Math.round(h)));
      document.getElementById('crop_x_pct').value = x;
      document.getElementById('crop_y_pct').value = y;
      document.getElementById('crop_w_pct').value = w;
      document.getElementById('crop_h_pct').value = h;
      if (x > 0 || y > 0 || w < 100 || h < 100) {
        document.getElementById('vf_enabled').checked = true;
      }
      updatePreview();
    }

    function resetCrop() {
      setCropState(0, 0, 100, 100);
    }

    function updatePreview() {
      const { x, y, w, h } = getCropState();
      const box = document.getElementById('cropBox');
      box.style.left = x + '%';
      box.style.top = y + '%';
      box.style.width = w + '%';
      box.style.height = h + '%';
      document.getElementById('cropReadout').textContent = `Selección actual: X=${x}% · Y=${y}% · Ancho=${w}% · Alto=${h}%`;
    }

    async function loadSourcePreview(silent = false) {
      if (!silent) {
        await saveConfig(true);
      }
      const errEl = document.getElementById('sourceError');
      const img = document.getElementById('sourcePreviewImg');
      const placeholder = document.getElementById('sourcePlaceholder');
      const box = document.getElementById('cropBox');
      errEl.textContent = silent ? '' : 'Cargando frame original...';
      const res = await fetch('/api/preview?target=source&t=' + Date.now());
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        errEl.textContent = silent ? '' : (data.error || 'No se pudo cargar el frame original.');
        if (!img.src) {
          placeholder.textContent = 'Presioná "Cargar Frame Original" cuando la fuente esté disponible.';
          placeholder.style.display = 'flex';
          img.style.display = 'none';
          box.style.display = 'none';
        }
        return;
      }
      const blob = await res.blob();
      img.onload = () => {
        placeholder.style.display = 'none';
        img.style.display = 'block';
        box.style.display = 'block';
        updatePreview();
      };
      img.src = URL.createObjectURL(blob);
      errEl.textContent = '';
    }

    (function initCropInteraction() {
      const stage = document.getElementById('cropStage');
      const box = document.getElementById('cropBox');
      let dragState = null;

      function pointerToPct(ev) {
        const rect = stage.getBoundingClientRect();
        const px = Math.max(0, Math.min(100, ((ev.clientX - rect.left) / rect.width) * 100));
        const py = Math.max(0, Math.min(100, ((ev.clientY - rect.top) / rect.height) * 100));
        return { px, py };
      }

      stage.addEventListener('pointerdown', (ev) => {
        if (document.getElementById('sourcePreviewImg').style.display === 'none') return;
        const { px, py } = pointerToPct(ev);
        const cur = getCropState();
        const handle = ev.target.dataset ? ev.target.dataset.handle : null;

        if (handle) {
          dragState = { mode: 'resize', handle, startPx: px, startPy: py, orig: cur };
        } else if (
          ev.target === box &&
          !(cur.w >= 99 && cur.h >= 99)
        ) {
          dragState = { mode: 'move', startPx: px, startPy: py, orig: cur };
        } else {
          dragState = { mode: 'draw', startPx: px, startPy: py };
          setCropState(px, py, 1, 1);
        }
        stage.setPointerCapture(ev.pointerId);
        ev.preventDefault();
      });

      stage.addEventListener('pointermove', (ev) => {
        if (!dragState) return;
        const { px, py } = pointerToPct(ev);

        if (dragState.mode === 'draw') {
          const x = Math.min(dragState.startPx, px);
          const y = Math.min(dragState.startPy, py);
          const w = Math.max(2, Math.abs(px - dragState.startPx));
          const h = Math.max(2, Math.abs(py - dragState.startPy));
          setCropState(x, y, w, h);
        } else if (dragState.mode === 'move') {
          const dx = px - dragState.startPx;
          const dy = py - dragState.startPy;
          const nx = Math.max(0, Math.min(100 - dragState.orig.w, dragState.orig.x + dx));
          const ny = Math.max(0, Math.min(100 - dragState.orig.h, dragState.orig.y + dy));
          setCropState(nx, ny, dragState.orig.w, dragState.orig.h);
        } else if (dragState.mode === 'resize') {
          let left = dragState.orig.x;
          let top = dragState.orig.y;
          let right = dragState.orig.x + dragState.orig.w;
          let bottom = dragState.orig.y + dragState.orig.h;

          if (dragState.handle.includes('w')) left = Math.min(right - 2, Math.max(0, px));
          if (dragState.handle.includes('e')) right = Math.max(left + 2, Math.min(100, px));
          if (dragState.handle.includes('n')) top = Math.min(bottom - 2, Math.max(0, py));
          if (dragState.handle.includes('s')) bottom = Math.max(top + 2, Math.min(100, py));
          setCropState(left, top, right - left, bottom - top);
        }
      });

      function endDrag(ev) {
        if (!dragState) return;
        dragState = null;
        if (stage.hasPointerCapture(ev.pointerId)) {
          stage.releasePointerCapture(ev.pointerId);
        }
      }

      stage.addEventListener('pointerup', endDrag);
      stage.addEventListener('pointercancel', endDrag);
    })();

    (function initLogoInteraction() {
      const stage = document.getElementById('logoStage');
      const box = document.getElementById('logoBox');
      let drag = null;

      function pointerToPct(ev) {
        const rect = stage.getBoundingClientRect();
        const px = Math.max(0, Math.min(100, ((ev.clientX - rect.left) / rect.width) * 100));
        const py = Math.max(0, Math.min(100, ((ev.clientY - rect.top) / rect.height) * 100));
        return { px, py };
      }

      stage.addEventListener('pointerdown', (ev) => {
        const isResize = ev.target && ev.target.dataset && ev.target.dataset.logoResize;
        const isBox = ev.target === box || box.contains(ev.target);
        if (!isBox && !isResize) return;
        const { px, py } = pointerToPct(ev);
        const orig = getLogoState();
        drag = {
          mode: isResize ? 'resize' : 'move',
          startPx: px,
          startPy: py,
          orig,
        };
        stage.setPointerCapture(ev.pointerId);
        ev.preventDefault();
      });

      stage.addEventListener('pointermove', (ev) => {
        if (!drag) return;
        const { px, py } = pointerToPct(ev);
        if (drag.mode === 'move') {
          const dx = px - drag.startPx;
          const dy = py - drag.startPy;
          setLogoState(drag.orig.x + dx, drag.orig.y + dy, drag.orig.s);
        } else {
          const newScale = Math.max(3, Math.min(70, px - drag.orig.x));
          setLogoState(drag.orig.x, drag.orig.y, newScale);
        }
      });

      function endDrag(ev) {
        if (!drag) return;
        drag = null;
        if (stage.hasPointerCapture(ev.pointerId)) {
          stage.releasePointerCapture(ev.pointerId);
        }
      }

      stage.addEventListener('pointerup', endDrag);
      stage.addEventListener('pointercancel', endDrag);
    })();

    async function loadRealPreview(target = 'auto') {
      await saveConfig(true);
      const errEl = document.getElementById('previewError');
      const img = document.getElementById('previewImg');
      errEl.textContent = 'Generando vista previa...';
      const res = await fetch('/api/preview?target=' + encodeURIComponent(target) + '&t=' + Date.now());
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        errEl.textContent = data.error || 'Error al generar vista previa.';
        img.style.display = 'none';
        return;
      }
      const blob = await res.blob();
      img.src = URL.createObjectURL(blob);
      img.style.display = 'block';
      errEl.textContent = '';
    }

    async function saveConfig(silent = false) {
      const payload = {
        cancha_id: document.getElementById('cancha_id').value.trim() || 'A',
        timezone: document.getElementById('timezone').value.trim() || 'America/Argentina/Salta',
        auto_start: document.getElementById('auto_start').checked,
        source_mode: document.getElementById('source_mode').value,
        rtsp_url: document.getElementById('rtsp_url').value,
        local_video_path: document.getElementById('local_video_path').value,
        stream_target: document.getElementById('stream_target').value,
        youtube_stream_key: document.getElementById('youtube_stream_key').value,
        instagram_stream_key: document.getElementById('instagram_stream_key').value,
        instagram_rtmp_url: document.getElementById('instagram_rtmp_url').value,
        instagram_scale: document.getElementById('instagram_scale').value,
        instagram_bitrate: document.getElementById('instagram_bitrate').value,
        instagram_fps: Number(document.getElementById('instagram_fps').value || 30),
        instagram_rotate: Number(document.getElementById('instagram_rotate').value || 0),
        dry_run: document.getElementById('dry_run').checked,
        video_mode: document.getElementById('video_mode').value,
        audio_mode: document.getElementById('audio_mode').value,
        vf_enabled: document.getElementById('vf_enabled').checked,
        crop_x_pct: Number(document.getElementById('crop_x_pct').value || 0),
        crop_y_pct: Number(document.getElementById('crop_y_pct').value || 0),
        crop_w_pct: Number(document.getElementById('crop_w_pct').value || 100),
        crop_h_pct: Number(document.getElementById('crop_h_pct').value || 100),
        lens_k1: Number(document.getElementById('lens_k1').value || 0),
        output_scale: document.getElementById('output_scale').value,
        logo_enabled: document.getElementById('logo_enabled').checked,
        logo_path: document.getElementById('logo_path').value.trim() || 'logo.png',
        logo_x_pct: Number(document.getElementById('logo_x_pct').value || 0),
        logo_y_pct: Number(document.getElementById('logo_y_pct').value || 0),
        logo_scale_pct: Number(document.getElementById('logo_scale_pct').value || 18),
        logo_rotate: Number(document.getElementById('logo_rotate').value || 0),
        replay_enabled: document.getElementById('replay_enabled').checked,
        replay_1x_seconds: Number(document.getElementById('replay_1x_seconds').value || 20),
        replay_2x_seconds: Number(document.getElementById('replay_2x_seconds').value || 40),
        replay_3x_seconds: Number(document.getElementById('replay_3x_seconds').value || 60),
        replay_press_window_seconds: Number(document.getElementById('replay_press_window_seconds').value || 1.5),
        gdrive_enabled: document.getElementById('gdrive_enabled').checked,
        gdrive_share_public: document.getElementById('gdrive_share_public').checked,
        gdrive_remote: document.getElementById('gdrive_remote').value,
        gdrive_folder: document.getElementById('gdrive_folder').value,
        rclone_path: document.getElementById('rclone_path').value,
        local_clips_retention_days: Number(document.getElementById('local_clips_retention_days').value ?? 3),
        ffmpeg_path: document.getElementById('ffmpeg_path').value.trim() || 'ffmpeg',
        gpio_button_enabled: document.getElementById('gpio_button_enabled').checked,
        gpio_button_pin: Number(document.getElementById('gpio_button_pin').value || 17)
      };
      const res = await fetch('/api/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      updateReplayHint();
      if (!silent) alert(data.message || 'Guardado');
    }

    async function control(action) {
      const res = await fetch('/api/' + action, { method: 'POST' });
      const data = await res.json();
      if (!data.ok) alert(data.message);
      refreshStatus();
    }

    async function pressReplayButton() {
      const res = await fetch('/api/replay/press', { method: 'POST' });
      const data = await res.json();
      if (!data.ok) {
        alert(data.message || 'No se pudo activar el guardado.');
        return;
      }
      if (data.state) {
        document.getElementById('replayStatusText').textContent = data.state.message || '';
      }
      refreshStatus();
    }

    async function retryReplayUpload(clipId) {
      const res = await fetch('/api/replay/retry', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: clipId })
      });
      const data = await res.json();
      if (!data.ok) alert(data.message);
      refreshStatus();
    }

    function renderReplay(replay) {
      if (!replay) return;
      const gpioBadge = document.getElementById('gpioBadge');
      gpioBadge.textContent = replay.gpio_active ? 'activo' : 'inactivo';
      gpioBadge.className = 'badge ' + (replay.gpio_active ? 'running' : 'stopped');
      document.getElementById('gpioDetail').textContent = replay.gpio_detail ? `GPIO: ${replay.gpio_detail}` : '';
      if (replay.state && replay.state.message) {
        document.getElementById('replayStatusText').textContent = replay.state.message;
      }
      const listEl = document.getElementById('replayClipsList');
      listEl.replaceChildren();
      for (const clip of (replay.clips || [])) {
        const row = document.createElement('div');
        row.style.cssText = 'display:flex; justify-content:space-between; align-items:center; gap:10px; background:#0f172a; padding:8px 12px; border-radius:8px; border:1px solid #334155; flex-wrap:wrap;';
        const info = document.createElement('div');
        info.style.fontSize = '0.82rem';
        const mb = (clip.size_bytes / (1024 * 1024)).toFixed(1);
        info.textContent = `${clip.created_at} · ${clip.filename} (${clip.actual_seconds || clip.requested_seconds}s · ${mb} MB) — ${clip.detail}`;
        row.appendChild(info);
        if (clip.status === 'local_only' || clip.status === 'upload_error') {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'btn-save';
          btn.style.cssText = 'padding:5px 10px; font-size:0.75rem;';
          btn.textContent = 'Subir a Drive';
          btn.onclick = () => retryReplayUpload(clip.id);
          row.appendChild(btn);
        }
        listEl.appendChild(row);
      }
    }

    async function refreshStatus() {
      const res = await fetch('/api/status');
      const data = await res.json();
      const badge = document.getElementById('status');
      badge.textContent = data.status;
      badge.className = 'badge ' + data.status;
      document.getElementById('lastError').textContent = data.last_error || '';
      document.getElementById('logs').textContent = (data.logs || []).join('\\n') || 'Sin logs aún.';
      renderReplay(data.replay);
    }

    loadConfig();
    refreshStatus();
    setInterval(refreshStatus, 1000);
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/status":
            self._send_json(
                200,
                {
                    "status": manager.status,
                    "last_error": manager.last_error,
                    "logs": list(manager.recent_logs)[-50:],
                    "replay": manager.replay.get_status(),
                },
            )
        elif parsed.path == "/api/config":
            self._send_json(200, load_config())
        elif parsed.path == "/api/logo":
            logo_file = resolve_logo_path(load_config(), ignore_enabled=True)
            if not logo_file:
                self._send_json(404, {"error": "No se encontró el archivo de logo."})
                return
            data = Path(logo_file).read_bytes()
            ctype, _ = mimetypes.guess_type(logo_file)
            self.send_response(200)
            self.send_header("Content-Type", ctype or "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif parsed.path == "/api/preview":
            try:
                qs = parse_qs(parsed.query)
                preview_target = qs.get("target", ["auto"])[0]
                no_logo = qs.get("no_logo", ["0"])[0] == "1"
                jpeg_bytes = capture_preview_jpeg(
                    load_config(),
                    preview_target=preview_target,
                    include_logo=not no_logo,
                )
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpeg_bytes)))
                self.end_headers()
                self.wfile.write(jpeg_bytes)
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path == "/api/start":
            ok, msg = manager.start()
            self._send_json(200, {"ok": ok, "message": msg})
        elif self.path == "/api/stop":
            ok, msg = manager.stop()
            self._send_json(200, {"ok": ok, "message": msg})
        elif self.path == "/api/replay/press":
            result = manager.replay.register_press()
            self._send_json(200, result)
        elif self.path == "/api/replay/retry":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw or "{}")
            ok, msg = manager.replay.retry_upload(str(payload.get("id", "")))
            self._send_json(200, {"ok": ok, "message": msg})
        elif self.path == "/api/config":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8")
            updates = json.loads(raw)
            cfg = load_config()
            for key in (
                "cancha_id", "timezone", "auto_start",
                "source_mode", "rtsp_url", "local_video_path", "stream_target",
                "youtube_stream_key", "instagram_stream_key", "instagram_rtmp_url",
                "instagram_scale", "instagram_bitrate", "instagram_fps", "instagram_rotate",
                "dry_run", "video_mode", "audio_mode", "vf_enabled", "crop_x_pct",
                "crop_y_pct", "crop_w_pct", "crop_h_pct", "lens_k1", "output_scale",
                "logo_enabled", "logo_path", "logo_x_pct", "logo_y_pct", "logo_scale_pct", "logo_rotate",
                "replay_enabled", "replay_1x_seconds", "replay_2x_seconds", "replay_3x_seconds",
                "replay_press_window_seconds", "local_clips_retention_days", "ffmpeg_path",
                "gdrive_enabled", "gdrive_share_public", "gdrive_remote", "gdrive_folder",
                "rclone_path", "gpio_button_enabled", "gpio_button_pin"
            ):
                if key in updates:
                    cfg[key] = updates[key]
            save_config(cfg)
            manager.replay.sync_gpio_monitor()
            self._send_json(200, {"ok": True, "message": "Configuración guardada."})
        else:
            self._send_json(404, {"error": "Not found"})

    def log_message(self, format: str, *args) -> None:
        return  # Silenciar logs HTTP por defecto


if __name__ == "__main__":
    cfg = load_config()
    port = int(cfg.get("web_port", 5000))
    manager.replay.sync_gpio_monitor()
    manager.auto_start_if_enabled()
    print(f"Panel web disponible en http://localhost:{port}")
    if getattr(sys, "frozen", False):
        threading.Timer(0.8, webbrowser.open, args=(f"http://localhost:{port}",)).start()
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        manager.replay.stop_background_workers()
        manager.stop()
        server.server_close()
