import json
import logging
import subprocess
import sys
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

from stream_common import (
    DEFAULT_INSTAGRAM_RTMPS_URL,
    DEFAULT_YOUTUBE_RTMP_URL,
    build_instagram_letterbox_filters,
    build_stream_command,
    build_youtube_scale_filters,
    mask_secrets,
    normalize_target,
    parse_dimensions,
)

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"
LOG_PATH = BASE_DIR / "streamer.log"

CONFIG_DEFAULTS = {
    "source_mode": "rtsp",
    "rtsp_url": "",
    "local_video_path": "",
    "stream_target": "youtube",
    "youtube_stream_key": "",
    "youtube_rtmp_url": DEFAULT_YOUTUBE_RTMP_URL,
    "instagram_stream_key": "",
    "instagram_rtmp_url": DEFAULT_INSTAGRAM_RTMPS_URL,
    "instagram_scale": "720x1280",
    "instagram_bitrate": "2500k",
    "instagram_fps": 30,
    "video_mode": "copy",
    "audio_mode": "silence",
    "dry_run": False,
    "vf_enabled": False,
    "crop_x_pct": 0,
    "crop_y_pct": 0,
    "crop_w_pct": 100,
    "crop_h_pct": 100,
    "lens_k1": 0.0,
    "output_scale": "1280x720",
    "reconnect_delay_seconds": 5,
    "ffmpeg_path": "ffmpeg",
    "web_port": 5000,
}


def setup_logger() -> tuple[logging.Logger, deque]:
    logger = logging.getLogger("vivoyoutube")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = RotatingFileHandler(
        LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)

    recent_logs: deque[str] = deque(maxlen=200)

    class MemoryHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            recent_logs.append(self.format(record))

    mem_handler = MemoryHandler()
    mem_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.addHandler(mem_handler)
    return logger, recent_logs


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        if EXAMPLE_CONFIG_PATH.exists():
            CONFIG_PATH.write_text(
                EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8"
            )
        else:
            raise FileNotFoundError("No se encontró config.json ni config.example.json")
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = dict(CONFIG_DEFAULTS)
    merged.update(data)
    return merged


def save_config(data: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def build_pre_filters(cfg: dict) -> list[str]:
    """Build lens correction and crop filters shared across targets."""
    vf_filters: list[str] = []
    if not bool(cfg.get("vf_enabled", False)):
        return vf_filters

    k1 = float(cfg.get("lens_k1", 0.0))
    if abs(k1) > 0.001:
        vf_filters.append(f"lenscorrection=cx=0.5:cy=0.5:k1={k1}:k2=0")

    x_pct = max(0.0, min(99.0, float(cfg.get("crop_x_pct", 0))))
    y_pct = max(0.0, min(99.0, float(cfg.get("crop_y_pct", 0))))
    w_pct = max(1.0, min(100.0 - x_pct, float(cfg.get("crop_w_pct", 100))))
    h_pct = max(1.0, min(100.0 - y_pct, float(cfg.get("crop_h_pct", 100))))
    if x_pct > 0 or y_pct > 0 or w_pct < 100 or h_pct < 100:
        vf_filters.append(
            f"crop=iw*{w_pct/100:.4f}:ih*{h_pct/100:.4f}:iw*{x_pct/100:.4f}:ih*{y_pct/100:.4f}"
        )

    return vf_filters


def build_vf_filters(cfg: dict, preview_target: str = "youtube") -> list[str]:
    """Build full video filter list for previewing YouTube or Instagram output."""
    pre = build_pre_filters(cfg)
    if preview_target == "instagram":
        ig_w, ig_h = parse_dimensions(cfg.get("instagram_scale", "720x1280"), default=(720, 1280))
        return pre + build_instagram_letterbox_filters(ig_w, ig_h)

    if not pre:
        out_scale = cfg.get("output_scale", "original")
        if not bool(cfg.get("vf_enabled", False)):
            return []
        if out_scale and out_scale != "original" and "x" in out_scale:
            w, h = parse_dimensions(out_scale, default=(1280, 720))
            return build_youtube_scale_filters(w, h)
        return []

    out_scale = cfg.get("output_scale", "original")
    if out_scale and out_scale != "original" and "x" in out_scale:
        w, h = parse_dimensions(out_scale, default=(1280, 720))
        return pre + build_youtube_scale_filters(w, h)
    return pre


def capture_preview_jpeg(cfg: dict, preview_target: str = "auto") -> bytes:
    """Captura un frame aplicando los filtros actuales y devuelve bytes JPEG."""
    ffmpeg_bin = cfg.get("ffmpeg_path", "ffmpeg")
    source_mode = cfg.get("source_mode", "rtsp")
    rtsp_url = cfg.get("rtsp_url", "").strip()
    local_video_path = cfg.get("local_video_path", "").strip()

    if preview_target == "auto":
        effective_preview = "instagram" if cfg.get("stream_target") == "instagram" else "youtube"
    else:
        effective_preview = "instagram" if preview_target == "instagram" else "youtube"

    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
    if source_mode == "local_file":
        if not local_video_path or not Path(local_video_path).is_file():
            raise FileNotFoundError(f"No se encontró el video local: {local_video_path}")
        cmd.extend(["-ss", "00:00:01", "-i", local_video_path])
    else:
        cmd.extend(["-rtsp_transport", "tcp", "-i", rtsp_url])

    vf_filters = build_vf_filters(cfg, preview_target=effective_preview)
    if vf_filters:
        cmd.extend(["-vf", ",".join(vf_filters)])

    cmd.extend(["-frames:v", "1", "-f", "image2", "-vcodec", "mjpeg", "pipe:1"])
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=15)
    except FileNotFoundError:
        raise RuntimeError(
            f"No se encontró el ejecutable '{ffmpeg_bin}'. Instalá FFmpeg (winget install Gyan.FFmpeg) o configurá 'ffmpeg_path' en config.json."
        )
    if result.returncode != 0 or not result.stdout:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or "No se pudo generar la vista previa.")
    return result.stdout


def build_ffmpeg_command(cfg: dict) -> list[str]:
    ffmpeg_bin = cfg.get("ffmpeg_path", "ffmpeg")
    source_mode = cfg.get("source_mode", "rtsp")
    rtsp_url = cfg.get("rtsp_url", "").strip()
    local_video_path = cfg.get("local_video_path", "").strip()

    target = normalize_target(cfg.get("stream_target", "youtube"))

    yt_key = cfg.get("youtube_stream_key", "").strip()
    yt_base = cfg.get("youtube_rtmp_url", DEFAULT_YOUTUBE_RTMP_URL).rstrip("/")
    yt_target = f"{yt_base}/{yt_key}" if yt_key else None

    ig_key = cfg.get("instagram_stream_key", "").strip()
    ig_base = cfg.get("instagram_rtmp_url", DEFAULT_INSTAGRAM_RTMPS_URL).rstrip("/")
    ig_target = f"{ig_base}/{ig_key}" if ig_key else None

    video_mode = cfg.get("video_mode", "copy")
    audio_mode = cfg.get("audio_mode", "silence")
    pre_filters = build_pre_filters(cfg)

    out_scale = cfg.get("output_scale", "original")
    if out_scale and out_scale != "original" and "x" in out_scale:
        yt_w, yt_h = parse_dimensions(out_scale, default=(1280, 720))
    else:
        yt_w, yt_h = 0, 0

    ig_w, ig_h = parse_dimensions(cfg.get("instagram_scale", "720x1280"), default=(720, 1280))
    ig_bitrate = str(cfg.get("instagram_bitrate", "2500k")).strip() or "2500k"
    ig_fps = int(cfg.get("instagram_fps", 30))

    if source_mode == "local_file":
        if not local_video_path or not Path(local_video_path).is_file():
            raise FileNotFoundError(f"No se encontró el video local: {local_video_path}")
        input_args = ["-stream_loop", "-1", "-re", "-i", local_video_path]
    else:
        input_args = ["-rtsp_transport", "tcp", "-i", rtsp_url]

    yt_encoder = "copy" if video_mode == "copy" and not pre_filters else "libx264"

    return build_stream_command(
        ffmpeg_bin=ffmpeg_bin,
        input_args=input_args,
        target=target,
        audio_mode=audio_mode,
        pre_filters=pre_filters,
        yt_rtmp_target=yt_target,
        yt_encoder=yt_encoder,
        yt_width=yt_w,
        yt_height=yt_h,
        yt_bitrate="2500k",
        yt_fps=25,
        yt_preset="veryfast",
        yt_copy_bsf=False,
        ig_rtmp_target=ig_target,
        ig_encoder="libx264",
        ig_width=ig_w,
        ig_height=ig_h,
        ig_bitrate=ig_bitrate,
        ig_fps=ig_fps,
        ig_preset="veryfast",
        duration=None,
        dry_run=bool(cfg.get("dry_run", False)),
        loglevel="warning",
    )


class StreamManager:
    def __init__(self) -> None:
        self.logger, self.recent_logs = setup_logger()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.status = "stopped"  # stopped | running | reconnecting | error
        self.last_error = ""

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False, "La transmisión ya está en ejecución."

            cfg = load_config()
            try:
                target = normalize_target(cfg.get("stream_target", "youtube"))
            except ValueError as exc:
                return False, str(exc)

            if not bool(cfg.get("dry_run", False)):
                yt_key = cfg.get("youtube_stream_key", "").strip()
                ig_key = cfg.get("instagram_stream_key", "").strip()
                if target in ("youtube", "both") and (not yt_key or "xxxx" in yt_key):
                    return False, "Configurá tu youtube_stream_key en config.json o en el panel."
                if target in ("instagram", "both") and (not ig_key or "xxxx" in ig_key):
                    return False, "Configurá tu instagram_stream_key en config.json o en el panel."

            self._stop_event.clear()
            self.last_error = ""
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
            return True, "Transmisión iniciada."

    def stop(self) -> tuple[bool, str]:
        self._stop_event.set()
        with self._lock:
            if self._process and self._process.poll() is None:
                self.logger.info("Deteniendo proceso FFmpeg...")
                self._process.terminate()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
            self.status = "stopped"
        return True, "Transmisión detenida."

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = load_config()
            delay = int(cfg.get("reconnect_delay_seconds", 5))
            cmd = build_ffmpeg_command(cfg)

            safe_cmd = mask_secrets(
                cmd,
                [
                    cfg.get("youtube_stream_key", ""),
                    cfg.get("instagram_stream_key", ""),
                ],
            )
            self.logger.info("Iniciando FFmpeg: %s", safe_cmd)
            self.status = "running"

            try:
                self._process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )

                assert self._process.stdout is not None
                for line in self._process.stdout:
                    line = line.strip()
                    if line:
                        self.logger.warning("[ffmpeg] %s", line)

                code = self._process.wait()
                if self._stop_event.is_set():
                    break

                self.last_error = f"FFmpeg terminó con código {code}"
                self.logger.error("%s. Reintentando en %ds...", self.last_error, delay)
                self.status = "reconnecting"

            except FileNotFoundError:
                self.last_error = "No se encontró el ejecutable 'ffmpeg'. Instalalo y agregalo al PATH."
                self.logger.error(self.last_error)
                self.status = "error"
                break
            except Exception as exc:
                self.last_error = str(exc)
                self.logger.exception("Error inesperado en el stream: %s", exc)
                self.status = "reconnecting"

            if self._stop_event.wait(delay):
                break

        self.status = "stopped"
        self.logger.info("Bucle de transmisión finalizado.")


if __name__ == "__main__":
    manager = StreamManager()
    ok, msg = manager.start()
    print(msg)
    if not ok:
        sys.exit(1)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        manager.stop()
