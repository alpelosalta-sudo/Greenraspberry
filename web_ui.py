import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from streamer import StreamManager, capture_preview_jpeg, load_config, save_config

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
      <h1>VivoYouTube + Instagram - Cámara IP Hikvision</h1>
      <div>Estado: <span id="status" class="badge stopped">stopped</span></div>
      <div id="lastError" style="color:#fca5a5; margin-top:8px; font-size:0.9rem;"></div>
      <div class="row">
        <button class="btn-start" onclick="control('start')">Iniciar Vivo</button>
        <button class="btn-stop" onclick="control('stop')">Detener Vivo</button>
      </div>
    </div>

    <div class="card">
      <h2 style="margin-top:0; font-size:1.1rem;">Configuración</h2>
      <label>Origen del Video</label>
      <select id="source_mode">
        <option value="rtsp">Cámara IP (RTSP)</option>
        <option value="local_file">Video Local (Pruebas en bucle)</option>
      </select>
      <label>RTSP URL (Hikvision)</label>
      <input id="rtsp_url" type="text" />
      <label>Ruta del Video Local (para pruebas)</label>
      <input id="local_video_path" type="text" placeholder="Ej: C:/Users/soyma/Desktop/Vivoyoutube/ejemplo.mp4" />

      <hr style="border:0; border-top:1px solid #334155; margin:16px 0;" />
      <label>Destino de Transmisión</label>
      <select id="stream_target">
        <option value="youtube">Solo YouTube Live</option>
        <option value="instagram">Solo Instagram Live (9:16 con bandas negras)</option>
        <option value="both">Simultáneo: YouTube + Instagram Live</option>
      </select>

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
          </select>
        </div>
      </div>

      <label style="display:flex; align-items:center; gap:8px; cursor:pointer; color:#e2e8f0; margin-top:12px;">
        <input id="dry_run" type="checkbox" style="width:auto;" />
        Modo prueba local (no transmite a YouTube/Instagram)
      </label>
      <label>Modo de Video (YouTube)</label>
      <select id="video_mode">
        <option value="copy">copy (Recomendado para Raspberry Pi - requiere H.264 en cámara)</option>
        <option value="reencode">reencode (Recodifica a H.264 - usa más CPU)</option>
      </select>
      <label>Modo de Audio</label>
      <select id="audio_mode">
        <option value="silence">silence (Pista de silencio automática)</option>
        <option value="camera">camera (Audio desde la cámara IP / video local)</option>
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
      <div style="margin-top:12px;">
        <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:6px; flex-wrap:wrap; gap:8px;">
          <span style="font-size:0.85rem; color:#94a3b8;">Vista previa real (con filtros aplicados):</span>
          <div style="display:flex; gap:8px;">
            <button class="btn-save" style="padding:6px 12px; font-size:0.8rem;" onclick="loadRealPreview('youtube')">Vista Previa YouTube</button>
            <button class="btn-ig" style="padding:6px 12px; font-size:0.8rem;" onclick="loadRealPreview('instagram')">Vista Previa Instagram (9:16)</button>
          </div>
        </div>
        <div style="display:flex; gap:12px; flex-wrap:wrap; align-items:flex-start;">
          <div style="position:relative; width:240px; height:135px; background:#0f172a; border:1px solid #475569; border-radius:6px; overflow:hidden; flex-shrink:0;">
            <div id="cropBox" style="position:absolute; border:2px solid #22c55e; background:rgba(34,197,94,0.2); box-sizing:border-box;"></div>
          </div>
          <img id="previewImg" alt="Vista previa" style="max-width:420px; max-height:420px; width:auto; border-radius:6px; border:1px solid #475569; display:none;" />
        </div>
        <div id="previewError" style="color:#fca5a5; font-size:0.8rem; margin-top:4px;"></div>
      </div>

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
    async function loadConfig() {
      const res = await fetch('/api/config');
      const cfg = await res.json();
      document.getElementById('source_mode').value = cfg.source_mode || 'rtsp';
      document.getElementById('rtsp_url').value = cfg.rtsp_url || '';
      document.getElementById('local_video_path').value = cfg.local_video_path || '';
      document.getElementById('stream_target').value = cfg.stream_target || 'youtube';
      document.getElementById('youtube_stream_key').value = cfg.youtube_stream_key || '';
      document.getElementById('instagram_stream_key').value = cfg.instagram_stream_key || '';
      document.getElementById('instagram_rtmp_url').value = cfg.instagram_rtmp_url || 'rtmps://live-upload.instagram.com:443/rtmp';
      document.getElementById('instagram_scale').value = cfg.instagram_scale || '720x1280';
      document.getElementById('instagram_bitrate').value = cfg.instagram_bitrate || '2500k';
      document.getElementById('instagram_fps').value = String(cfg.instagram_fps ?? 30);
      document.getElementById('dry_run').checked = !!cfg.dry_run;
      document.getElementById('video_mode').value = cfg.video_mode || 'copy';
      document.getElementById('audio_mode').value = cfg.audio_mode || 'silence';
      document.getElementById('vf_enabled').checked = !!cfg.vf_enabled;
      document.getElementById('crop_x_pct').value = cfg.crop_x_pct ?? 0;
      document.getElementById('crop_y_pct').value = cfg.crop_y_pct ?? 0;
      document.getElementById('crop_w_pct').value = cfg.crop_w_pct ?? 100;
      document.getElementById('crop_h_pct').value = cfg.crop_h_pct ?? 100;
      document.getElementById('lens_k1').value = cfg.lens_k1 ?? 0;
      document.getElementById('output_scale').value = cfg.output_scale || '1280x720';
      updatePreview();
    }

    function updatePreview() {
      const x = Math.max(0, Math.min(99, Number(document.getElementById('crop_x_pct').value || 0)));
      const y = Math.max(0, Math.min(99, Number(document.getElementById('crop_y_pct').value || 0)));
      const w = Math.max(1, Math.min(100 - x, Number(document.getElementById('crop_w_pct').value || 100)));
      const h = Math.max(1, Math.min(100 - y, Number(document.getElementById('crop_h_pct').value || 100)));
      const box = document.getElementById('cropBox');
      box.style.left = x + '%';
      box.style.top = y + '%';
      box.style.width = w + '%';
      box.style.height = h + '%';
    }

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
        dry_run: document.getElementById('dry_run').checked,
        video_mode: document.getElementById('video_mode').value,
        audio_mode: document.getElementById('audio_mode').value,
        vf_enabled: document.getElementById('vf_enabled').checked,
        crop_x_pct: Number(document.getElementById('crop_x_pct').value || 0),
        crop_y_pct: Number(document.getElementById('crop_y_pct').value || 0),
        crop_w_pct: Number(document.getElementById('crop_w_pct').value || 100),
        crop_h_pct: Number(document.getElementById('crop_h_pct').value || 100),
        lens_k1: Number(document.getElementById('lens_k1').value || 0),
        output_scale: document.getElementById('output_scale').value
      };
      const res = await fetch('/api/config', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!silent) alert(data.message || 'Guardado');
    }

    async function control(action) {
      const res = await fetch('/api/' + action, { method: 'POST' });
      const data = await res.json();
      if (!data.ok) alert(data.message);
      refreshStatus();
    }

    async function refreshStatus() {
      const res = await fetch('/api/status');
      const data = await res.json();
      const badge = document.getElementById('status');
      badge.textContent = data.status;
      badge.className = 'badge ' + data.status;
      document.getElementById('lastError').textContent = data.last_error || '';
      document.getElementById('logs').textContent = (data.logs || []).join('\\n') || 'Sin logs aún.';
    }

    loadConfig();
    refreshStatus();
    setInterval(refreshStatus, 2500);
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
                },
            )
        elif parsed.path == "/api/config":
            self._send_json(200, load_config())
        elif parsed.path == "/api/preview":
            try:
                qs = parse_qs(parsed.query)
                preview_target = qs.get("target", ["auto"])[0]
                jpeg_bytes = capture_preview_jpeg(load_config(), preview_target=preview_target)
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
        elif self.path == "/api/config":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8")
            updates = json.loads(raw)
            cfg = load_config()
            for key in (
                "source_mode", "rtsp_url", "local_video_path", "stream_target",
                "youtube_stream_key", "instagram_stream_key", "instagram_rtmp_url",
                "instagram_scale", "instagram_bitrate", "instagram_fps",
                "dry_run", "video_mode", "audio_mode", "vf_enabled", "crop_x_pct",
                "crop_y_pct", "crop_w_pct", "crop_h_pct", "lens_k1", "output_scale"
            ):
                if key in updates:
                    cfg[key] = updates[key]
            save_config(cfg)
            self._send_json(200, {"ok": True, "message": "Configuración guardada."})
        else:
            self._send_json(404, {"error": "Not found"})

    def log_message(self, format: str, *args) -> None:
        return  # Silenciar logs HTTP por defecto


if __name__ == "__main__":
    cfg = load_config()
    port = int(cfg.get("web_port", 5000))
    print(f"Panel web disponible en http://localhost:{port}")
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        manager.stop()
        server.server_close()
