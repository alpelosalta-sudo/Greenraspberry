import json
import mimetypes
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config_loader import load_yaml_config, save_yaml_config
from streamer import CaptureManager, capture_preview_jpeg, load_config, resolve_logo_path, save_config

manager = CaptureManager()

HTML_PAGE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>ClipsIG - Botón de Jugadas + IA YOLO Pose</title>
  <style>
    body { font-family: system-ui, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 20px; }
    .container { max-width: 960px; margin: 0 auto; }
    .card { background: #1e293b; border-radius: 12px; padding: 18px; margin-bottom: 16px; border: 1px solid #334155; }
    h1 { margin-top: 0; font-size: 1.4rem; }
    h2 { margin-top: 0; font-size: 1.1rem; }
    label { display: block; font-size: 0.85rem; margin: 8px 0 4px; color: #94a3b8; }
    input, select { width: 100%; padding: 9px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; box-sizing: border-box; }
    .row { display: flex; gap: 10px; margin-top: 12px; flex-wrap: wrap; align-items: center; }
    .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; }
    .grid4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 10px; }
    .stat-box { background: #0f172a; border: 1px solid #334155; border-radius: 8px; padding: 10px 12px; }
    .stat-label { font-size: 0.74rem; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.03em; }
    .stat-val { font-size: 1.05rem; font-weight: 700; margin-top: 3px; color: #f8fafc; }
    button { padding: 9px 16px; border: none; border-radius: 8px; cursor: pointer; font-weight: 600; }
    .btn-start { background: #16a34a; color: white; }
    .btn-stop { background: #dc2626; color: white; }
    .btn-save { background: #2563eb; color: white; }
    .btn-clip { background: #16a34a; color: white; }
    .btn-diag { background: #d97706; color: white; }
    .btn-muted { background: #334155; color: #e2e8f0; }
    .badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 0.8rem; font-weight: 600; }
    .stopped { background: #475569; }
    .running { background: #16a34a; }
    .reconnecting { background: #d97706; }
    .error { background: #dc2626; }
    .confirmed-banner { background: #15803d; border: 2px solid #4ade80; color: #ffffff; padding: 12px 16px; border-radius: 10px; font-weight: 700; margin-top: 12px; display: none; }
    .video-frame { width: 100%; max-height: 520px; object-fit: contain; background: #020617; border: 1px solid #475569; border-radius: 8px; margin-top: 10px; display: block; }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 0.85rem; }
    th, td { padding: 7px 10px; border-bottom: 1px solid #334155; text-align: left; }
    th { color: #94a3b8; font-weight: 600; }
    .crop-stage { position: relative; width: 100%; max-width: 700px; background: #020617; border: 1px solid #475569; border-radius: 8px; overflow: hidden; user-select: none; touch-action: none; cursor: crosshair; }
    .crop-box { position: absolute; border: 2px solid #22c55e; box-shadow: 0 0 0 9999px rgba(2, 6, 23, 0.55); box-sizing: border-box; cursor: move; }
    .crop-handle { position: absolute; width: 12px; height: 12px; background: #22c55e; border: 1px solid #052e16; border-radius: 2px; box-sizing: border-box; }
    .handle-nw { top: -6px; left: -6px; cursor: nwse-resize; }
    .handle-ne { top: -6px; right: -6px; cursor: nesw-resize; }
    .handle-sw { bottom: -6px; left: -6px; cursor: nesw-resize; }
    .handle-se { bottom: -6px; right: -6px; cursor: nwse-resize; }
    .logo-stage { position: relative; width: 100%; max-width: 520px; aspect-ratio: 16 / 9; background: #020617; border: 1px solid #475569; border-radius: 8px; overflow: hidden; user-select: none; touch-action: none; margin-top: 8px; }
    .logo-box { position: absolute; border: 2px dashed #22c55e; box-sizing: border-box; cursor: move; }
    .logo-handle { position: absolute; width: 14px; height: 14px; right: -7px; bottom: -7px; background: #22c55e; border: 1px solid #052e16; border-radius: 2px; cursor: nwse-resize; }
    pre { background: #020617; padding: 12px; border-radius: 8px; max-height: 260px; overflow-y: auto; font-size: 0.8rem; white-space: pre-wrap; }
  </style>
</head>
<body>
  <div class="container">
    <div class="card">
      <h1>ClipsIG — Captura, Pose YOLO y Ocupación</h1>
      <div>
        Buffer: <span id="status" class="badge stopped">stopped</span> ·
        GPIO: <span id="gpioBadge" class="badge stopped">inactivo</span> ·
        IA Pose: <span id="aiBadge" class="badge stopped">detenida</span> ·
        Ocupación: <span id="occBadge" class="badge stopped">UNOCCUPIED</span>
      </div>
      <div id="gpioDetail" style="font-size:0.82rem; color:#94a3b8; margin-top:6px;"></div>
      <div id="lastError" style="color:#fca5a5; margin-top:8px; font-size:0.9rem;"></div>
      <div class="row">
        <button class="btn-start" onclick="control('start')">Iniciar Captura</button>
        <button class="btn-stop" onclick="control('stop')">Detener Captura</button>
        <button class="btn-save" onclick="control('ai/start')">Iniciar IA (Pose + Ocupación)</button>
        <button class="btn-muted" onclick="control('ai/stop')">Detener IA</button>
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0; color:#f8fafc; cursor:pointer;">
          <input id="quick_gesture_toggle" type="checkbox" style="width:auto;" onchange="toggleGestureEnabled(this.checked)" />
          Detección de gestos activa
        </label>
      </div>
      <div id="gestureConfirmedBanner" class="confirmed-banner"></div>
    </div>

    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
        <h2 style="margin:0;">Video en Vivo y Diagnóstico Visual (Pose + ByteTrack + ROI)</h2>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <button id="btnDiagMode" type="button" class="btn-diag" onclick="toggleDiagnosticMode()">Vista de Diagnóstico: OFF</button>
          <button type="button" class="btn-muted" onclick="seekVideo(10)">Ir 10%</button>
          <button type="button" class="btn-muted" onclick="seekVideo(50)">Ir 50%</button>
          <button type="button" class="btn-muted" onclick="seekVideo(70)">Ir 70%</button>
          <button type="button" class="btn-muted" onclick="reconnectVideoFeed()">Reconectar Video</button>
        </div>
      </div>
      <div id="diagLegend" style="font-size:0.8rem; color:#94a3b8; margin-top:6px; display:none;">
        Diagnóstico activo: <strong>Línea blanca en hombros</strong> = umbral de altura · <strong>Brazos verdes</strong> = brazo detectado arriba · <strong>Brazos naranjas</strong> = abajo · <strong>Rojo</strong> = baja confianza · <strong>Punto amarillo en pies</strong> = ancla ROI ocupación.
      </div>
      <img id="aiLiveFeed" class="video-frame" style="display:none;" alt="Video en vivo IA (bounding boxes, esqueleto y estado)" />
      <div id="aiFeedPlaceholder" style="min-height:180px; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:10px; background:#020617; border:1px dashed #475569; border-radius:8px; margin-top:10px; padding:18px; text-align:center; color:#cbd5e1; font-size:0.9rem;">
        <div>La IA está <strong>detenida</strong>. Iniciá la IA para ver el video en vivo con bounding boxes, esqueletos y diagnóstico.</div>
        <button type="button" class="btn-save" onclick="control('ai/start')">Iniciar IA ahora</button>
      </div>

      <div class="grid4">
        <div class="stat-box"><div class="stat-label">Ocupación Cancha</div><div id="statOcc" class="stat-val">UNOCCUPIED (0 ROI)</div></div>
        <div class="stat-box"><div class="stat-label">Sesión / Completadas</div><div id="statOccSess" class="stat-val">0s · 0 ses.</div></div>
        <div class="stat-box"><div class="stat-label">Gestos Confirmados</div><div id="statGestures" class="stat-val">0</div></div>
        <div class="stat-box"><div class="stat-label">FPS Captura / IA</div><div id="statFps" class="stat-val">0 / 0 FPS</div></div>
        <div class="stat-box"><div class="stat-label">Inferencia / Total</div><div id="statLatency" class="stat-val">0 / 0 ms</div></div>
        <div class="stat-box"><div class="stat-label">CPU 4-core / 1-core</div><div id="statCpu" class="stat-val">0% / 0%</div></div>
        <div class="stat-box"><div class="stat-label">RAM Proceso / Sist.</div><div id="statRam" class="stat-val">0 MB / 0%</div></div>
        <div class="stat-box"><div class="stat-label">Temp RPi / Perdidos</div><div id="statTemp" class="stat-val">N/A · 0</div></div>
      </div>

      <h3 style="margin:14px 0 4px; font-size:0.95rem;">Estado Individual por Jugador (ByteTrack)</h3>
      <table>
        <thead>
          <tr>
            <th>ID Jugador</th>
            <th>Estado Gesto</th>
            <th>Brazo Izq</th>
            <th>Brazo Der</th>
            <th>Sostenido</th>
            <th>Cooldown</th>
          </tr>
        </thead>
        <tbody id="playersDiagBody">
          <tr><td colspan="6" style="color:#64748b;">Sin jugadores activos en pantalla.</td></tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <h2>Parámetros de IA, Gestos y Ocupación (<code>config.yaml</code>)</h2>
      <div class="grid2">
        <div>
          <label>Modelo Pose</label>
          <select id="ai_pose_model">
            <option value="yolo11n-pose.pt">yolo11n-pose.pt (Referencia liviana)</option>
            <option value="yolo11s-pose.pt">yolo11s-pose.pt (Más preciso para jugadores lejos)</option>
            <option value="yolo26n-pose.pt">yolo26n-pose.pt</option>
          </select>
        </div>
        <div>
          <label>Resolución entrada IA</label>
          <select id="ai_input_size">
            <option value="320">320 px (Más rápido)</option>
            <option value="480">480 px (Equilibrado)</option>
            <option value="640">640 px (Estándar)</option>
            <option value="960">960 px (Mejor alcance jugadores lejos)</option>
          </select>
        </div>
        <div>
          <label>Frecuencia IA (FPS, acepta decimales)</label>
          <input id="ai_inf_fps" type="number" min="0.1" max="30" step="0.1" placeholder="Ej: 1.5" />
        </div>
        <div>
          <label>Confianza mínima persona</label>
          <input id="ai_person_conf" type="number" min="0.1" max="0.9" step="0.05" />
        </div>
        <div>
          <label>Tipo de gesto</label>
          <select id="gst_type">
            <option value="both_arms">both_arms (Ambos brazos arriba)</option>
            <option value="one_arm">one_arm (Un brazo arriba)</option>
          </select>
        </div>
        <div>
          <label>Tiempo sosteniendo gesto (s)</label>
          <input id="gst_hold_time" type="number" min="0.5" max="10" step="0.5" />
        </div>
        <div>
          <label>Confianza mínima keypoints</label>
          <input id="gst_kp_conf" type="number" min="0.1" max="0.9" step="0.05" />
        </div>
        <div>
          <label>Cooldown por jugador (s)</label>
          <input id="gst_cooldown" type="number" min="0" max="300" step="1" />
        </div>
        <div>
          <label>Tolerancia oclusión breve (s)</label>
          <input id="gst_vis_gap" type="number" min="0.2" max="5" step="0.2" />
        </div>
        <div>
          <label>Duración clip guardado (s)</label>
          <input id="gst_clip_sec" type="number" min="5" max="60" step="1" />
        </div>
        <div>
          <label>Umbral ocupación (s)</label>
          <input id="occ_on_sec" type="number" min="1" max="60" step="1" />
        </div>
        <div>
          <label>Umbral desocupación (s)</label>
          <input id="occ_off_sec" type="number" min="5" max="600" step="5" />
        </div>
      </div>
      <div class="row">
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0; color:#e2e8f0; cursor:pointer;">
          <input id="ai_filter_roi" type="checkbox" style="width:auto;" />
          Ignorar personas fuera del polígono (espectadores)
        </label>
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0; color:#e2e8f0; cursor:pointer;">
          <input id="ai_crop_roi" type="checkbox" style="width:auto;" />
          Recortar al ROI antes de inferencia (mejora jugadores lejanos)
        </label>
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0; color:#e2e8f0; cursor:pointer;">
          <input id="gst_exclude_hold" type="checkbox" style="width:auto;" />
          Excluir los segundos en que levantan los brazos del clip guardado
        </label>
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0; color:#e2e8f0; cursor:pointer;">
          <input id="occ_enabled" type="checkbox" style="width:auto;" />
          Sistema de ocupación activo
        </label>
      </div>
      <div class="row">
        <button class="btn-save" type="button" onclick="saveAIConfig()">Guardar Parámetros IA</button>
      </div>

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <h3 style="margin:0 0 6px; font-size:0.98rem;">Polígono Útil de la Cancha (IA) y Rectángulo de Recorte (Video Guardado)</h3>
      <div style="font-size:0.82rem; color:#94a3b8; margin-bottom:8px;">
        Elegí el modo: en <strong>Polígono (verde)</strong> hacé clic para marcar la cancha para IA/ocupación; en <strong>Rectángulo (celeste)</strong> arrastrá para recortar el área del video que se guardará.
      </div>
      <div class="row" style="margin-top:0; margin-bottom:8px;">
        <button id="btnModePoly" type="button" class="btn-start" onclick="setStageMode('polygon')">Modo: Polígono (Verde)</button>
        <button id="btnModeCrop" type="button" class="btn-muted" onclick="setStageMode('crop')">Modo: Rectángulo Recorte (Celeste)</button>
        <label style="display:inline-flex; align-items:center; gap:6px; margin:0; color:#7dd3fc; cursor:pointer;">
          <input id="vf_enabled_roi" type="checkbox" style="width:auto;" onchange="syncVfEnabled(this.checked)" />
          Recortar video guardado (usa recuadro celeste)
        </label>
      </div>
      <div class="row" style="margin-top:0; margin-bottom:8px;">
        <button type="button" class="btn-save" onclick="loadRoiFrame()">Cargar Frame</button>
        <button type="button" class="btn-muted" onclick="undoRoiPoint()">Deshacer Punto</button>
        <button type="button" class="btn-muted" onclick="clearRoiPoints()">Limpiar Polígono</button>
        <button type="button" class="btn-muted" onclick="resetRoiPolygon()">Resetear Polígono</button>
        <button type="button" class="btn-muted" onclick="resetCropRect()">Resetear Recorte 100%</button>
        <button type="button" class="btn-start" onclick="saveRoiAndCrop()">Guardar Polígono y Recorte</button>
      </div>
      <div id="roiStage" style="position:relative; width:100%; max-width:720px; background:#020617; border:1px solid #475569; border-radius:8px; overflow:hidden; cursor:crosshair; user-select:none; touch-action:none;">
        <img id="roiFrameImg" alt="Frame para polígono y recorte" draggable="false" style="display:none; width:100%; height:auto; pointer-events:none;" />
        <div id="roiPlaceholder" style="min-height:140px; display:flex; align-items:center; justify-content:center; padding:18px; text-align:center; color:#94a3b8; font-size:0.84rem;">
          Tocá "Cargar Frame" para dibujar el polígono útil de la cancha y el rectángulo de recorte.
        </div>
        <svg id="roiSvg" viewBox="0 0 100 100" preserveAspectRatio="none" style="position:absolute; inset:0; width:100%; height:100%; pointer-events:none;">
          <polygon id="roiPolyShape" points="" fill="rgba(34,197,94,0.20)" stroke="#22c55e" stroke-width="0.6" />
          <g id="roiVerticesGroup"></g>
        </svg>
        <div id="stageCropBox" class="crop-box" style="display:none; border-color:#38bdf8; box-shadow:none; background:rgba(56,189,248,0.10); pointer-events:none;">
          <div class="crop-handle handle-nw" data-handle="nw" style="background:#38bdf8; border-color:#082f49;"></div>
          <div class="crop-handle handle-ne" data-handle="ne" style="background:#38bdf8; border-color:#082f49;"></div>
          <div class="crop-handle handle-sw" data-handle="sw" style="background:#38bdf8; border-color:#082f49;"></div>
          <div class="crop-handle handle-se" data-handle="se" style="background:#38bdf8; border-color:#082f49;"></div>
        </div>
      </div>
      <div id="roiReadout" style="font-size:0.8rem; color:#86efac; margin-top:6px;"></div>
      <div id="cropReadout" style="font-size:0.8rem; color:#7dd3fc; margin-top:4px;"></div>
    </div>

    <div class="card">
      <h2>Botón Verde — Guardar Jugada Manual en Google Drive</h2>
      <div id="replayHint" style="font-size:0.85rem; color:#94a3b8; margin-bottom:10px;">
        Apretá el botón durante el juego: <strong>1 vez = 20s</strong> · <strong>2 veces = 40s</strong> · <strong>3 veces = 60s</strong>.
      </div>
      <div class="row" style="margin-top:0;">
        <button type="button" class="btn-clip" style="font-size:1rem; padding:12px 20px;" onclick="pressReplayButton()">Guardar Jugada (1x / 2x / 3x)</button>
        <span id="replayStatusText" style="font-size:0.9rem; color:#cbd5e1;">Listo.</span>
      </div>
      <div id="replayClipsList" style="margin-top:12px; display:flex; flex-direction:column; gap:8px;"></div>
    </div>

    <div class="card">
      <h2>Configuración de Cancha, Video y Drive</h2>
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
        Iniciar captura automáticamente al arrancar
      </label>

      <label>Origen del Video</label>
      <select id="source_mode">
        <option value="local_file">Video Local (Pruebas en casa con ejemplo.mp4)</option>
        <option value="rtsp">Cámara IP Hikvision (RTSP)</option>
      </select>
      <label>Ruta del Video Local (para pruebas)</label>
      <input id="local_video_path" type="text" placeholder="ejemplo.mp4" />
      <label>RTSP URL (Hikvision - grabación)</label>
      <input id="rtsp_url" type="text" placeholder="rtsp://admin:PASSWORD@192.168.1.64:554/Streaming/Channels/101" />
      <label>RTSP URL solo para IA (opcional — vacío usa automático /Channels/102)</label>
      <input id="ai_rtsp_url" type="text" placeholder="Dejar vacío para usar sub-stream /Streaming/Channels/102 en IA" />
      <div style="font-size:0.78rem; color:#94a3b8; margin-top:4px;">
        <strong>Calidad 1080p:</strong> usá <code>/Streaming/Channels/101</code> para grabar clips en alta calidad sin recodificar CPU, y dejá la URL IA vacía (usa sub-stream <code>/Channels/102</code>) para evitar tildes en Raspberry Pi.
      </div>
      <label>Modo de Audio</label>
      <select id="audio_mode">
        <option value="camera">camera (Audio del video o cámara)</option>
        <option value="silence">silence (Pista de silencio automática)</option>
      </select>

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <div class="grid2">
        <div><label>1 pulsación (s)</label><input id="replay_1x_seconds" type="number" min="5" max="180" step="1" /></div>
        <div><label>2 pulsaciones (s)</label><input id="replay_2x_seconds" type="number" min="5" max="180" step="1" /></div>
        <div><label>3 pulsaciones (s)</label><input id="replay_3x_seconds" type="number" min="5" max="180" step="1" /></div>
        <div><label>Ventana multipulsación (s)</label><input id="replay_press_window_seconds" type="number" min="0.4" max="4.0" step="0.1" /></div>
      </div>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:10px;">
        <input id="replay_enabled" type="checkbox" style="width:auto;" />
        Activar buffer circular de jugadas
      </label>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:6px;">
        <input id="gdrive_enabled" type="checkbox" style="width:auto;" />
        Subir automáticamente a Google Drive (vía rclone)
      </label>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:6px;">
        <input id="gdrive_share_public" type="checkbox" style="width:auto;" />
        Compartir cada clip con enlace público automáticamente (rclone link)
      </label>
      <div class="grid2" style="margin-top:6px;">
        <div><label>Remote rclone</label><input id="gdrive_remote" type="text" placeholder="Pruebagreen" /></div>
        <div><label>Carpeta raíz Drive</label><input id="gdrive_folder" type="text" placeholder="Videos Padel" /></div>
        <div><label>Ejecutable rclone</label><input id="rclone_path" type="text" placeholder="rclone" /></div>
        <div><label>Retención clips locales (días)</label><input id="local_clips_retention_days" type="number" min="0" max="60" step="1" /></div>
        <div><label>Pin GPIO (BCM)</label><input id="gpio_button_pin" type="number" min="2" max="27" step="1" /></div>
        <div><label>Ejecutable FFmpeg</label><input id="ffmpeg_path" type="text" placeholder="ffmpeg" /></div>
      </div>
      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:8px;">
        <input id="gpio_button_enabled" type="checkbox" style="width:auto;" />
        Activar botón físico GPIO en Raspberry Pi (entre pin BCM y GND)
      </label>

      <details style="margin-top:14px;">
        <summary style="cursor:pointer; font-weight:600; color:#cbd5e1;">Opcional: Reencuadre, Lente y Logo (usa más CPU)</summary>
        <div style="margin-top:10px;">
          <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0;">
            <input id="vf_enabled" type="checkbox" style="width:auto;" onchange="syncVfEnabled(this.checked)" />
            Activar Reencuadre / Corrección de Lente
          </label>
          <div class="grid2" style="margin-top:8px;">
            <div><label>Posición X (%)</label><input id="crop_x_pct" type="number" min="0" max="99" step="1" oninput="renderCropOverlay()" /></div>
            <div><label>Posición Y (%)</label><input id="crop_y_pct" type="number" min="0" max="99" step="1" oninput="renderCropOverlay()" /></div>
            <div><label>Ancho (%)</label><input id="crop_w_pct" type="number" min="1" max="100" step="1" oninput="renderCropOverlay()" /></div>
            <div><label>Alto (%)</label><input id="crop_h_pct" type="number" min="1" max="100" step="1" oninput="renderCropOverlay()" /></div>
            <div><label>Lente k1</label><input id="lens_k1" type="number" min="-0.5" max="0.5" step="0.02" /></div>
            <div><label>Escala (solo si activás reencuadre o logo)</label><select id="output_scale"><option value="original">Original (mantiene 1080p nativo)</option><option value="1280x720">1280x720 (720p)</option><option value="1920x1080">1920x1080 (1080p)</option></select></div>
          </div>
          <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:8px;">
            <input id="logo_enabled" type="checkbox" style="width:auto;" />
            Mostrar logo sobre los clips
          </label>
          <div class="grid2">
            <div><label>Archivo logo</label><input id="logo_path" type="text" placeholder="logo.png" /></div>
            <div><label>Escala (%)</label><input id="logo_scale_pct" type="number" min="3" max="70" step="1" /></div>
            <div><label>X (%)</label><input id="logo_x_pct" type="number" min="0" max="98" step="1" /></div>
            <div><label>Y (%)</label><input id="logo_y_pct" type="number" min="0" max="98" step="1" /></div>
            <div><label>Rotación</label><select id="logo_rotate"><option value="0">0°</option><option value="90">90°</option><option value="270">-90°</option><option value="180">180°</option></select></div>
          </div>
        </div>
      </details>

      <div class="row">
        <button class="btn-save" onclick="saveConfig()">Guardar Configuración</button>
      </div>
    </div>

    <div class="card">
      <h2>Logs recientes</h2>
      <pre id="logs">Cargando...</pre>
    </div>
  </div>

  <script>
    let diagMode = false;
    let streamRunning = false;

    function reconnectVideoFeed() {
      const img = document.getElementById('aiLiveFeed');
      img.src = '/api/ai/video?diag=' + (diagMode ? '1' : '0') + '&t=' + Date.now();
    }

    function toggleDiagnosticMode() {
      diagMode = !diagMode;
      const btn = document.getElementById('btnDiagMode');
      btn.textContent = 'Vista de Diagnóstico: ' + (diagMode ? 'ON' : 'OFF');
      btn.className = diagMode ? 'btn-start' : 'btn-diag';
      document.getElementById('diagLegend').style.display = diagMode ? 'block' : 'none';
      if (streamRunning) reconnectVideoFeed();
    }

    async function seekVideo(pct) {
      await fetch('/api/ai/seek', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ pct })
      });
    }

    async function toggleGestureEnabled(enabled) {
      await fetch('/api/ai/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ gesture: { enabled: !!enabled } })
      });
      refreshStatus();
    }

    function updateReplayHint() {
      const s1 = Number(document.getElementById('replay_1x_seconds').value || 20);
      const s2 = Number(document.getElementById('replay_2x_seconds').value || 40);
      const s3 = Number(document.getElementById('replay_3x_seconds').value || 60);
      const hint = document.getElementById('replayHint');
      hint.replaceChildren();
      hint.appendChild(document.createTextNode('Apretá el botón durante el juego: '));
      for (const [idx, sec] of [[1, s1], [2, s2], [3, s3]]) {
        const strong = document.createElement('strong');
        strong.textContent = `${idx} ${idx === 1 ? 'vez' : 'veces'} = ${sec}s`;
        hint.appendChild(strong);
        if (idx < 3) hint.appendChild(document.createTextNode(' · '));
      }
    }

    async function loadAIConfig() {
      const res = await fetch('/api/ai/config');
      const cfg = await res.json();
      const m = cfg.models || {};
      const inf = cfg.inference || {};
      const g = cfg.gesture || {};
      const o = cfg.occupancy || {};
      document.getElementById('ai_pose_model').value = m.pose_model || 'yolo11n-pose.pt';
      document.getElementById('ai_input_size').value = String(m.input_size || 640);
      document.getElementById('ai_inf_fps').value = Number(inf.fps ?? 1);
      document.getElementById('ai_person_conf').value = m.person_confidence ?? 0.20;
      document.getElementById('ai_filter_roi').checked = m.filter_to_roi !== false;
      document.getElementById('ai_crop_roi').checked = !!m.crop_to_roi;
      const cams = cfg.cameras || [];
      if (cams.length) {
        document.getElementById('ai_rtsp_url').value = cams[0].ai_rtsp_url || '';
        if (Array.isArray(cams[0].roi_polygon)) {
          roiPoints = cams[0].roi_polygon.map(p => [Number(p[0]), Number(p[1])]);
          renderRoiOverlay();
        }
      }
      document.getElementById('quick_gesture_toggle').checked = g.enabled !== false;
      document.getElementById('gst_type').value = g.gesture_type || 'both_arms';
      document.getElementById('gst_hold_time').value = g.hold_time_seconds ?? 3.0;
      document.getElementById('gst_kp_conf').value = g.keypoint_confidence_threshold ?? 0.35;
      document.getElementById('gst_cooldown').value = g.cooldown_seconds ?? 30;
      document.getElementById('gst_vis_gap').value = g.max_visibility_gap_seconds ?? 1.2;
      document.getElementById('gst_clip_sec').value = g.clip_duration_seconds ?? 20;
      document.getElementById('gst_exclude_hold').checked = g.exclude_gesture_hold_from_clip !== false;
      document.getElementById('occ_enabled').checked = o.enabled !== false;
      document.getElementById('occ_on_sec').value = o.occupied_threshold_seconds ?? 5;
      document.getElementById('occ_off_sec').value = o.unoccupied_threshold_seconds ?? 120;
    }

    async function saveAIConfig() {
      const payload = {
        models: {
          pose_model: document.getElementById('ai_pose_model').value,
          input_size: Number(document.getElementById('ai_input_size').value || 640),
          person_confidence: Number(document.getElementById('ai_person_conf').value || 0.20),
          filter_to_roi: document.getElementById('ai_filter_roi').checked,
          crop_to_roi: document.getElementById('ai_crop_roi').checked
        },
        roi_polygon: roiPoints.length >= 3 ? roiPoints : undefined,
        inference: {
          fps: Number(document.getElementById('ai_inf_fps').value || 1)
        },
        gesture: {
          enabled: document.getElementById('quick_gesture_toggle').checked,
          gesture_type: document.getElementById('gst_type').value,
          hold_time_seconds: Number(document.getElementById('gst_hold_time').value || 3),
          keypoint_confidence_threshold: Number(document.getElementById('gst_kp_conf').value || 0.35),
          cooldown_seconds: Number(document.getElementById('gst_cooldown').value || 30),
          max_visibility_gap_seconds: Number(document.getElementById('gst_vis_gap').value || 1.2),
          clip_duration_seconds: Number(document.getElementById('gst_clip_sec').value || 20),
          exclude_gesture_hold_from_clip: document.getElementById('gst_exclude_hold').checked
        },
        occupancy: {
          enabled: document.getElementById('occ_enabled').checked,
          occupied_threshold_seconds: Number(document.getElementById('occ_on_sec').value || 5),
          unoccupied_threshold_seconds: Number(document.getElementById('occ_off_sec').value || 120)
        }
      };
      const res = await fetch('/api/ai/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      alert(data.message || 'Parámetros IA guardados.');
      refreshStatus();
    }

    async function loadConfig() {
      const res = await fetch('/api/config');
      const cfg = await res.json();
      document.getElementById('cancha_id').value = cfg.cancha_id || 'A';
      document.getElementById('timezone').value = cfg.timezone || 'America/Argentina/Salta';
      document.getElementById('auto_start').checked = cfg.auto_start !== false;
      document.getElementById('source_mode').value = cfg.source_mode || 'local_file';
      document.getElementById('local_video_path').value = cfg.local_video_path || 'ejemplo.mp4';
      document.getElementById('rtsp_url').value = cfg.rtsp_url || '';
      document.getElementById('audio_mode').value = cfg.audio_mode || 'camera';
      document.getElementById('vf_enabled').checked = !!cfg.vf_enabled;
      document.getElementById('vf_enabled_roi').checked = !!cfg.vf_enabled;
      document.getElementById('crop_x_pct').value = cfg.crop_x_pct ?? 0;
      document.getElementById('crop_y_pct').value = cfg.crop_y_pct ?? 0;
      document.getElementById('crop_w_pct').value = cfg.crop_w_pct ?? 100;
      document.getElementById('crop_h_pct').value = cfg.crop_h_pct ?? 100;
      renderCropOverlay();
      document.getElementById('lens_k1').value = cfg.lens_k1 ?? 0;
      document.getElementById('output_scale').value = cfg.output_scale || 'original';
      document.getElementById('logo_enabled').checked = !!cfg.logo_enabled;
      document.getElementById('logo_path').value = cfg.logo_path || 'logo.png';
      document.getElementById('logo_x_pct').value = cfg.logo_x_pct ?? 5;
      document.getElementById('logo_y_pct').value = cfg.logo_y_pct ?? 5;
      document.getElementById('logo_scale_pct').value = cfg.logo_scale_pct ?? 18;
      document.getElementById('logo_rotate').value = String(cfg.logo_rotate ?? 0);
      document.getElementById('replay_enabled').checked = cfg.replay_enabled !== false;
      document.getElementById('replay_1x_seconds').value = cfg.replay_1x_seconds ?? 20;
      document.getElementById('replay_2x_seconds').value = cfg.replay_2x_seconds ?? 40;
      document.getElementById('replay_3x_seconds').value = cfg.replay_3x_seconds ?? 60;
      document.getElementById('replay_press_window_seconds').value = cfg.replay_press_window_seconds ?? 1.5;
      document.getElementById('gdrive_enabled').checked = cfg.gdrive_enabled !== false;
      document.getElementById('gdrive_share_public').checked = cfg.gdrive_share_public !== false;
      document.getElementById('gdrive_remote').value = cfg.gdrive_remote || 'Pruebagreen';
      document.getElementById('gdrive_folder').value = cfg.gdrive_folder || 'Videos Padel';
      document.getElementById('rclone_path').value = cfg.rclone_path || 'rclone';
      document.getElementById('local_clips_retention_days').value = cfg.local_clips_retention_days ?? 3;
      document.getElementById('ffmpeg_path').value = cfg.ffmpeg_path || 'ffmpeg';
      document.getElementById('gpio_button_enabled').checked = !!cfg.gpio_button_enabled;
      document.getElementById('gpio_button_pin').value = cfg.gpio_button_pin ?? 17;
      updateReplayHint();
    }

    async function saveConfig() {
      const payload = {
        cancha_id: document.getElementById('cancha_id').value.trim() || 'A',
        timezone: document.getElementById('timezone').value.trim() || 'America/Argentina/Salta',
        auto_start: document.getElementById('auto_start').checked,
        source_mode: document.getElementById('source_mode').value,
        local_video_path: document.getElementById('local_video_path').value.trim() || 'ejemplo.mp4',
        rtsp_url: document.getElementById('rtsp_url').value,
        ai_rtsp_url: document.getElementById('ai_rtsp_url').value.trim(),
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
      alert(data.message || 'Guardado');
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
      if (!data.ok) { alert(data.message || 'No se pudo activar el guardado.'); return; }
      if (data.state) document.getElementById('replayStatusText').textContent = data.state.message || '';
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

    function renderAI(ai) {
      const badge = document.getElementById('aiBadge');
      const occBadge = document.getElementById('occBadge');
      const banner = document.getElementById('gestureConfirmedBanner');
      const feed = document.getElementById('aiLiveFeed');
      const ph = document.getElementById('aiFeedPlaceholder');
      const tbody = document.getElementById('playersDiagBody');

      if (!ai || !ai.available) {
        badge.textContent = 'no disponible';
        badge.className = 'badge error';
        return;
      }

      const wasRunning = streamRunning;
      streamRunning = !!ai.running;
      badge.textContent = streamRunning ? 'activa' : 'detenida';
      badge.className = 'badge ' + (streamRunning ? 'running' : 'stopped');
      ph.style.display = streamRunning ? 'none' : 'flex';
      feed.style.display = streamRunning ? 'block' : 'none';
      if (streamRunning && !wasRunning) reconnectVideoFeed();
      if (!streamRunning && wasRunning) feed.removeAttribute('src');

      const entries = Object.entries(ai.courts || {});
      if (!entries.length) {
        tbody.innerHTML = '<tr><td colspan="6" style="color:#64748b;">IA detenida.</td></tr>';
        banner.style.display = 'none';
        return;
      }

      const [, st] = entries[0];
      const occ = st.occupancy || {};
      const gst = st.gesture || {};
      const perf = st.perf || {};

      occBadge.textContent = occ.state || 'UNOCCUPIED';
      occBadge.className = 'badge ' + (occ.state === 'OCCUPIED' ? 'running' : (occ.state === 'PENDING_OCCUPIED' ? 'reconnecting' : 'stopped'));
      document.getElementById('quick_gesture_toggle').checked = !!gst.enabled;

      document.getElementById('statOcc').textContent = `${occ.state || 'UNOCCUPIED'} (${occ.players_in_roi ?? 0} ROI)`;
      const activeDur = occ.active_session ? `${Math.round(occ.active_session.duration_seconds || 0)}s` : '0s';
      document.getElementById('statOccSess').textContent = `${activeDur} · ${occ.completed_sessions_count ?? 0} ses.`;
      document.getElementById('statGestures').textContent = String(gst.total_confirmed ?? 0);
      document.getElementById('statFps').textContent = `${perf.capture_fps ?? 0} / ${perf.inference_fps ?? 0} FPS`;
      document.getElementById('statLatency').textContent = `${perf.inference_ms_avg ?? 0} / ${perf.total_processing_ms_avg ?? 0} ms`;
      document.getElementById('statCpu').textContent = `${perf.process_cpu_all_cores_pct ?? 0}% / ${perf.process_cpu_1core_pct ?? 0}%`;
      document.getElementById('statRam').textContent = `${perf.process_rss_mb ?? 0} MB / ${perf.ram_percent ?? 0}%`;
      document.getElementById('statTemp').textContent = `${perf.rpi_temp_c != null ? perf.rpi_temp_c + '°C' : 'N/A'} · ${perf.dropped_frames ?? 0}`;

      if (gst.confirmed_recent && gst.last_confirmed) {
        banner.style.display = 'block';
        banner.textContent = `GESTO CONFIRMADO — Jugador ID #${gst.last_confirmed.track_id} (${gst.last_confirmed.gesture_type}, ${gst.last_confirmed.hold_duration}s) → Guardando ${gst.last_confirmed.clip_seconds}s previos`;
      } else {
        banner.style.display = 'none';
      }

      const players = gst.players || [];
      tbody.replaceChildren();
      if (!players.length) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 6;
        td.style.color = '#64748b';
        td.textContent = 'Sin jugadores seguidos en este momento.';
        tr.appendChild(td);
        tbody.appendChild(tr);
      } else {
        for (const p of players) {
          const tr = document.createElement('tr');
          const cells = [
            `#${p.track_id}`,
            p.state,
            p.left_raised ? 'ARRIBA' : 'abajo',
            p.right_raised ? 'ARRIBA' : 'abajo',
            `${p.held_seconds} / ${p.hold_target_seconds}s`,
            `${p.cooldown_remaining}s`
          ];
          for (const txt of cells) {
            const td = document.createElement('td');
            td.textContent = txt;
            tr.appendChild(td);
          }
          tbody.appendChild(tr);
        }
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
      renderAI(data.ai);
    }

    let roiPoints = [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]];
    let stageMode = 'polygon'; // 'polygon' | 'crop'

    function setStageMode(mode) {
      stageMode = mode === 'crop' ? 'crop' : 'polygon';
      document.getElementById('btnModePoly').className = stageMode === 'polygon' ? 'btn-start' : 'btn-muted';
      document.getElementById('btnModeCrop').className = stageMode === 'crop' ? 'btn-save' : 'btn-muted';
      const box = document.getElementById('stageCropBox');
      box.style.pointerEvents = stageMode === 'crop' ? 'auto' : 'none';
      box.style.opacity = stageMode === 'crop' ? '1' : '0.65';
    }

    function syncVfEnabled(checked) {
      document.getElementById('vf_enabled').checked = !!checked;
      document.getElementById('vf_enabled_roi').checked = !!checked;
      renderCropOverlay();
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
        document.getElementById('vf_enabled_roi').checked = true;
      }
      renderCropOverlay();
    }

    function resetCropRect() {
      setCropState(0, 0, 100, 100);
      syncVfEnabled(false);
    }

    function renderCropOverlay() {
      const { x, y, w, h } = getCropState();
      const box = document.getElementById('stageCropBox');
      const imgLoaded = document.getElementById('roiFrameImg').style.display !== 'none';
      box.style.display = imgLoaded ? 'block' : 'none';
      box.style.left = x + '%';
      box.style.top = y + '%';
      box.style.width = w + '%';
      box.style.height = h + '%';
      const activeTxt = document.getElementById('vf_enabled').checked ? 'ACTIVO' : 'desactivado';
      document.getElementById('cropReadout').textContent =
        `Rectángulo recorte video (${activeTxt}): X=${x}% · Y=${y}% · Ancho=${w}% · Alto=${h}%`;
    }

    function renderRoiOverlay() {
      const poly = document.getElementById('roiPolyShape');
      const grp = document.getElementById('roiVerticesGroup');
      const readout = document.getElementById('roiReadout');
      const ptsStr = roiPoints.map(p => `${(p[0] * 100).toFixed(2)},${(p[1] * 100).toFixed(2)}`).join(' ');
      poly.setAttribute('points', roiPoints.length >= 3 ? ptsStr : '');
      grp.replaceChildren();
      roiPoints.forEach((p, idx) => {
        const cx = (p[0] * 100).toFixed(2);
        const cy = (p[1] * 100).toFixed(2);
        const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
        c.setAttribute('cx', cx);
        c.setAttribute('cy', cy);
        c.setAttribute('r', '1.4');
        c.setAttribute('fill', '#4ade80');
        c.setAttribute('stroke', '#052e16');
        c.setAttribute('stroke-width', '0.4');
        grp.appendChild(c);
        const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        t.setAttribute('x', String(Math.min(97, Number(cx) + 1.5)));
        t.setAttribute('y', String(Math.max(4, Number(cy) - 1.2)));
        t.setAttribute('fill', '#ffffff');
        t.setAttribute('font-size', '3.2');
        t.textContent = `P${idx + 1}`;
        grp.appendChild(t);
      });
      readout.textContent = `Polígono IA (${roiPoints.length} vértices): ` + roiPoints.map(p => `[${p[0].toFixed(2)}, ${p[1].toFixed(2)}]`).join(' ');
    }

    async function loadRoiFrame() {
      const img = document.getElementById('roiFrameImg');
      const ph = document.getElementById('roiPlaceholder');
      ph.textContent = 'Cargando frame...';
      const res = await fetch('/api/preview?target=source&t=' + Date.now());
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        ph.textContent = data.error || 'No se pudo cargar el frame.';
        return;
      }
      const blob = await res.blob();
      img.onload = () => {
        ph.style.display = 'none';
        img.style.display = 'block';
        renderRoiOverlay();
        renderCropOverlay();
      };
      img.src = URL.createObjectURL(blob);
    }

    function undoRoiPoint() {
      if (roiPoints.length > 0) roiPoints.pop();
      renderRoiOverlay();
    }

    function clearRoiPoints() {
      roiPoints = [];
      renderRoiOverlay();
    }

    function resetRoiPolygon() {
      roiPoints = [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]];
      renderRoiOverlay();
    }

    async function saveRoiAndCrop() {
      if (roiPoints.length < 3) {
        alert('Marcá al menos 3 puntos sobre la imagen para formar el polígono.');
        return;
      }
      const crop = getCropState();
      const vfActive = document.getElementById('vf_enabled').checked;
      await fetch('/api/ai/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          models: { filter_to_roi: document.getElementById('ai_filter_roi').checked },
          roi_polygon: roiPoints
        })
      });
      await fetch('/api/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          vf_enabled: vfActive,
          crop_x_pct: crop.x,
          crop_y_pct: crop.y,
          crop_w_pct: crop.w,
          crop_h_pct: crop.h
        })
      });
      alert('Polígono y rectángulo de recorte guardados (y aplicados al buffer si estaba activo).');
    }

    (function initStageInteraction() {
      const stage = document.getElementById('roiStage');
      const box = document.getElementById('stageCropBox');
      let dragState = null;

      function pointerToPct(ev) {
        const rect = stage.getBoundingClientRect();
        return {
          px: Math.max(0, Math.min(100, ((ev.clientX - rect.left) / rect.width) * 100)),
          py: Math.max(0, Math.min(100, ((ev.clientY - rect.top) / rect.height) * 100))
        };
      }

      stage.addEventListener('pointerdown', (ev) => {
        if (document.getElementById('roiFrameImg').style.display === 'none') return;
        const { px, py } = pointerToPct(ev);
        if (stageMode === 'polygon') {
          roiPoints.push([Number((px / 100).toFixed(4)), Number((py / 100).toFixed(4))]);
          renderRoiOverlay();
          return;
        }
        const cur = getCropState();
        const handle = ev.target && ev.target.dataset ? ev.target.dataset.handle : null;
        if (handle) {
          dragState = { mode: 'resize', handle, startPx: px, startPy: py, orig: cur };
        } else if (ev.target === box && !(cur.w >= 99 && cur.h >= 99)) {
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
          setCropState(
            Math.min(dragState.startPx, px),
            Math.min(dragState.startPy, py),
            Math.max(2, Math.abs(px - dragState.startPx)),
            Math.max(2, Math.abs(py - dragState.startPy))
          );
        } else if (dragState.mode === 'move') {
          setCropState(
            Math.max(0, Math.min(100 - dragState.orig.w, dragState.orig.x + px - dragState.startPx)),
            Math.max(0, Math.min(100 - dragState.orig.h, dragState.orig.y + py - dragState.startPy)),
            dragState.orig.w,
            dragState.orig.h
          );
        } else {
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
        if (stage.hasPointerCapture(ev.pointerId)) stage.releasePointerCapture(ev.pointerId);
      }
      stage.addEventListener('pointerup', endDrag);
      stage.addEventListener('pointercancel', endDrag);
    })();

    loadConfig();
    loadAIConfig();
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
                    "ai": manager.get_ai_status(),
                },
            )
        elif parsed.path == "/api/config":
            self._send_json(200, load_config())
        elif parsed.path == "/api/ai/config":
            self._send_json(200, manager.get_ai_config())
        elif parsed.path == "/api/ai/video":
            qs = parse_qs(parsed.query)
            diag = qs.get("diag", ["0"])[0] == "1"
            cancha_id = qs.get("cancha", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.end_headers()
            try:
                while True:
                    jpeg = manager.get_ai_video_jpeg(cancha_id=cancha_id, diagnostic=diag)
                    if jpeg:
                        header = (
                            b"--frame\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                        )
                        self.wfile.write(header + jpeg + b"\r\n")
                        self.wfile.flush()
                    time.sleep(0.25)
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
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
                preview_target = qs.get("target", ["output"])[0]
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
        elif self.path == "/api/ai/start":
            ok, msg = manager.start_ai()
            self._send_json(200, {"ok": ok, "message": msg})
        elif self.path == "/api/ai/stop":
            ok, msg = manager.stop_ai()
            self._send_json(200, {"ok": ok, "message": msg})
        elif self.path == "/api/ai/config":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8")
            updates = json.loads(raw or "{}")
            ok, msg = manager.update_ai_config(updates)
            self._send_json(200, {"ok": ok, "message": msg})
        elif self.path == "/api/ai/seek":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw or "{}")
            ok, msg = manager.seek_ai_video(float(payload.get("pct", 0)))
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
            capture_restart_keys = {
                "source_mode", "local_video_path", "rtsp_url", "audio_mode",
                "vf_enabled", "crop_x_pct", "crop_y_pct", "crop_w_pct", "crop_h_pct",
                "lens_k1", "output_scale", "logo_enabled", "logo_path",
                "logo_x_pct", "logo_y_pct", "logo_scale_pct", "logo_rotate",
                "replay_enabled", "replay_segment_time", "replay_segment_wrap",
            }
            need_restart = any(
                key in updates and updates[key] != cfg.get(key)
                for key in capture_restart_keys
            )
            for key in (
                "cancha_id", "timezone", "auto_start",
                "source_mode", "local_video_path", "rtsp_url", "audio_mode",
                "vf_enabled", "crop_x_pct", "crop_y_pct", "crop_w_pct", "crop_h_pct",
                "lens_k1", "output_scale", "logo_enabled", "logo_path",
                "logo_x_pct", "logo_y_pct", "logo_scale_pct", "logo_rotate",
                "replay_enabled", "replay_1x_seconds", "replay_2x_seconds", "replay_3x_seconds",
                "replay_press_window_seconds", "local_clips_retention_days", "ffmpeg_path",
                "gdrive_enabled", "gdrive_share_public", "gdrive_remote", "gdrive_folder",
                "rclone_path", "gpio_button_enabled", "gpio_button_pin"
            ):
                if key in updates:
                    cfg[key] = updates[key]
            save_config(cfg)
            # Sync primary camera in config.yaml with web_ui source settings
            yaml_cfg = load_yaml_config()
            cams = yaml_cfg.get("cameras") or []
            if cams:
                cams[0]["cancha_id"] = cfg.get("cancha_id", "A")
                cams[0]["source_mode"] = cfg.get("source_mode", "local_file")
                cams[0]["local_video_path"] = cfg.get("local_video_path", "ejemplo.mp4")
                cams[0]["rtsp_url"] = cfg.get("rtsp_url", "")
                if "ai_rtsp_url" in updates:
                    cams[0]["ai_rtsp_url"] = str(updates["ai_rtsp_url"] or "").strip()
                save_yaml_config(yaml_cfg)
            manager.replay.sync_gpio_monitor()
            restarted = manager.restart_capture_if_running() if need_restart else False
            msg = "Configuración guardada y captura reiniciada." if restarted else "Configuración guardada."
            self._send_json(200, {"ok": True, "message": msg})
        else:
            self._send_json(404, {"error": "Not found"})

    def log_message(self, format: str, *args) -> None:
        return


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
