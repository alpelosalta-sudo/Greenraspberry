"""Circular replay capture manager for ClipsIG (no live streaming)."""

from __future__ import annotations

from collections import deque
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from replay_manager import (
    DEFAULT_TIMEZONE,
    ReplayManager,
    clear_replay_buffer,
    resolve_replay_buffer_dir,
)
from config_loader import load_yaml_config, save_yaml_config
from stream_common import (
    build_logo_overlay_steps,
    build_replay_command,
    build_rtsp_input_args,
    build_scale_filters,
    mask_secrets,
    normalize_rotation,
    parse_dimensions,
)

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"
LOG_PATH = BASE_DIR / "clipsig.log"
REPLAY_BUFFER_DIR = BASE_DIR / "replay_buffer"
CLIPS_DIR = BASE_DIR / "clips"

CONFIG_DEFAULTS = {
    "cancha_id": "A",
    "timezone": DEFAULT_TIMEZONE,
    "source_mode": "local_file",
    "rtsp_url": "rtsp://admin:TU_PASSWORD@192.168.1.64:554/Streaming/Channels/101",
    "local_video_path": "ejemplo.mp4",
    "auto_start": True,
    "audio_mode": "camera",
    "vf_enabled": False,
    "crop_x_pct": 0,
    "crop_y_pct": 0,
    "crop_w_pct": 100,
    "crop_h_pct": 100,
    "lens_k1": 0.0,
    "output_scale": "original",
    "logo_enabled": False,
    "logo_path": "logo.png",
    "logo_x_pct": 5.0,
    "logo_y_pct": 5.0,
    "logo_scale_pct": 18.0,
    "logo_rotate": 0,
    "reconnect_delay_seconds": 5,
    "ffmpeg_path": "ffmpeg",
    "web_port": 5000,
    "replay_enabled": True,
    "replay_press_window_seconds": 1.5,
    "replay_1x_seconds": 20,
    "replay_2x_seconds": 40,
    "replay_3x_seconds": 60,
    "replay_segment_time": 4,
    "replay_segment_wrap": 30,
    "replay_buffer_dir": "",
    "local_clips_retention_days": 3,
    "gdrive_enabled": True,
    "gdrive_share_public": True,
    "rclone_path": "rclone",
    "gdrive_remote": "gdrive",
    "gdrive_folder": "Videos Padel",
    "gpio_button_enabled": False,
    "gpio_button_pin": 17,
    "gpio_pull_up": True,
    "gpio_bounce_seconds": 0.08,
}


def resolve_ffmpeg_bin(ffmpeg_path: str | None) -> str:
    """Use configured ffmpeg path if valid on this OS, otherwise fall back to PATH."""
    candidate = (ffmpeg_path or "ffmpeg").strip() or "ffmpeg"
    if candidate == "ffmpeg" or Path(candidate).is_file():
        return candidate
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    return candidate


def resolve_local_video_path(raw_path: str | None) -> Path:
    """Resolve local video path relative to BASE_DIR when not absolute."""
    cleaned = str(raw_path or "").strip() or "ejemplo.mp4"
    candidate = Path(cleaned)
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    return candidate


def setup_logger() -> tuple[logging.Logger, deque]:
    logger = logging.getLogger("clipsig")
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
            save_config(dict(CONFIG_DEFAULTS))
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = dict(CONFIG_DEFAULTS)
    merged.update(data)
    return merged


def save_config(data: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def build_pre_filters(cfg: dict) -> list[str]:
    """Build optional lens correction and crop filters."""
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
            f"crop=trunc(iw*{w_pct/100:.4f}/2)*2:trunc(ih*{h_pct/100:.4f}/2)*2:"
            f"trunc(iw*{x_pct/100:.4f}/2)*2:trunc(ih*{y_pct/100:.4f}/2)*2"
        )
    return vf_filters


def resolve_logo_path(cfg: dict, *, ignore_enabled: bool = False) -> str | None:
    """Resolve logo image path if enabled and present on disk."""
    if not ignore_enabled and not bool(cfg.get("logo_enabled", False)):
        return None
    raw = str(cfg.get("logo_path", "logo.png") or "").strip() or "logo.png"
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    if candidate.is_file():
        return str(candidate)
    return None


def build_vf_filters(cfg: dict, preview_target: str = "output", *, include_pix_fmt: bool = True) -> list[str]:
    """Build video filter list for previewing source frame or final clip frame."""
    if preview_target == "source":
        if bool(cfg.get("vf_enabled", False)):
            k1 = float(cfg.get("lens_k1", 0.0))
            if abs(k1) > 0.001:
                return [f"lenscorrection=cx=0.5:cy=0.5:k1={k1}:k2=0"]
        return []

    pre = build_pre_filters(cfg)
    out_scale = cfg.get("output_scale", "original")
    has_scale = bool(out_scale and out_scale != "original" and "x" in out_scale)
    if has_scale:
        w, h = parse_dimensions(out_scale, default=(1280, 720))
        ffmpeg_bin = resolve_ffmpeg_bin(cfg.get("ffmpeg_path", "ffmpeg"))
        return pre + build_scale_filters(
            w, h, include_pix_fmt=include_pix_fmt, ffmpeg_bin=ffmpeg_bin
        )
    return pre


def capture_preview_jpeg(cfg: dict, preview_target: str = "output", include_logo: bool = True) -> bytes:
    """Capture one frame applying current filters/logo and return JPEG bytes."""
    ffmpeg_bin = resolve_ffmpeg_bin(cfg.get("ffmpeg_path", "ffmpeg"))
    source_mode = cfg.get("source_mode", "local_file")
    rtsp_url = cfg.get("rtsp_url", "").strip()

    logo_path = (
        resolve_logo_path(cfg)
        if (include_logo and preview_target != "source")
        else None
    )

    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if source_mode == "local_file":
        local_path = resolve_local_video_path(cfg.get("local_video_path"))
        if not local_path.is_file():
            raise FileNotFoundError(f"No se encontró el video local: {local_path}")
        cmd.extend(["-ss", "00:00:01", "-i", str(local_path)])
    else:
        cmd.extend(["-rtsp_transport", "tcp", "-timeout", "10000000", "-i", rtsp_url])

    if logo_path:
        cmd.extend(["-i", logo_path])
        vf_filters = build_vf_filters(cfg, preview_target=preview_target, include_pix_fmt=False)
        out_scale = cfg.get("output_scale", "original")
        target_w = (
            parse_dimensions(out_scale, default=(1280, 720))[0]
            if (out_scale and out_scale != "original" and "x" in out_scale)
            else 0
        )
        graph_parts: list[str] = []
        if vf_filters:
            graph_parts.append(f"[0:v]{','.join(vf_filters)}[prev_bg]")
            bg_label = "[prev_bg]"
        else:
            bg_label = "[0:v]"
        graph_parts.extend(
            build_logo_overlay_steps(
                bg_label,
                "[1:v]",
                "[prev_out]",
                target_width=target_w,
                pix_fmt="yuvj420p",
                logo_x_pct=float(cfg.get("logo_x_pct", 5.0)),
                logo_y_pct=float(cfg.get("logo_y_pct", 5.0)),
                logo_scale_pct=float(cfg.get("logo_scale_pct", 18.0)),
                logo_rotate=normalize_rotation(cfg.get("logo_rotate", 0)),
                suffix="prev",
            )
        )
        cmd.extend(["-filter_complex", ";".join(graph_parts), "-map", "[prev_out]"])
    else:
        vf_filters = build_vf_filters(cfg, preview_target=preview_target)
        if vf_filters:
            cmd.extend(["-vf", ",".join(vf_filters)])

    cmd.extend(["-frames:v", "1", "-f", "image2", "-vcodec", "mjpeg", "pipe:1"])
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=15)
    except FileNotFoundError:
        install_hint = (
            "winget install Gyan.FFmpeg"
            if sys.platform == "win32"
            else "sudo apt install -y ffmpeg"
        )
        raise RuntimeError(
            f"No se encontró el ejecutable '{ffmpeg_bin}'. Instalá FFmpeg ({install_hint}) o configurá 'ffmpeg_path' en config.json."
        )
    if result.returncode != 0 or not result.stdout:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or "No se pudo generar la vista previa.")
    return result.stdout


def build_ffmpeg_command(cfg: dict) -> list[str]:
    ffmpeg_bin = resolve_ffmpeg_bin(cfg.get("ffmpeg_path", "ffmpeg"))
    source_mode = cfg.get("source_mode", "local_file")
    rtsp_url = cfg.get("rtsp_url", "").strip()
    audio_mode = cfg.get("audio_mode", "camera")
    pre_filters = build_pre_filters(cfg)

    out_scale = cfg.get("output_scale", "original")
    if out_scale and out_scale != "original" and "x" in out_scale:
        out_w, out_h = parse_dimensions(out_scale, default=(1280, 720))
    else:
        out_w, out_h = 0, 0

    if source_mode == "local_file":
        local_path = resolve_local_video_path(cfg.get("local_video_path"))
        if not local_path.is_file():
            raise FileNotFoundError(f"No se encontró el video local: {local_path}")
        input_args = ["-stream_loop", "-1", "-re", "-i", str(local_path)]
    else:
        input_args = build_rtsp_input_args(rtsp_url, ffmpeg_bin=ffmpeg_bin)

    logo_path = resolve_logo_path(cfg)
    buffer_dir = resolve_replay_buffer_dir(BASE_DIR, cfg)
    seg_time = max(1, int(cfg.get("replay_segment_time", 4)))
    seg_wrap = max(4, int(cfg.get("replay_segment_wrap", 30)))

    return build_replay_command(
        ffmpeg_bin=ffmpeg_bin,
        input_args=input_args,
        replay_buffer_dir=str(buffer_dir),
        audio_mode=audio_mode,
        pre_filters=pre_filters,
        out_width=out_w,
        out_height=out_h,
        replay_segment_time=seg_time,
        replay_segment_wrap=seg_wrap,
        logo_path=logo_path,
        logo_x_pct=float(cfg.get("logo_x_pct", 5.0)),
        logo_y_pct=float(cfg.get("logo_y_pct", 5.0)),
        logo_scale_pct=float(cfg.get("logo_scale_pct", 18.0)),
        logo_rotate=normalize_rotation(cfg.get("logo_rotate", 0)),
        duration=None,
        loglevel="warning",
    )


class CaptureManager:
    """Manages continuous FFmpeg circular buffer capture and ReplayManager lifecycle."""

    def __init__(self) -> None:
        self.logger, self.recent_logs = setup_logger()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.status = "stopped"  # stopped | running | reconnecting | error
        self.last_error = ""
        self.replay = ReplayManager(
            buffer_dir=REPLAY_BUFFER_DIR,
            clips_dir=CLIPS_DIR,
            config_loader=load_config,
            logger=self.logger,
        )
        self.vision = None
        try:
            from vision_pipeline import VisionPipelineManager

            self.vision = VisionPipelineManager(
                on_gesture_confirmed=self._on_gesture_confirmed,
                logger=self.logger,
            )
        except Exception as exc:
            self.logger.warning("Módulo IA (YOLO Pose) no disponible: %s", exc)

    def _on_gesture_confirmed(self, event) -> None:
        trim_tail = event.hold_duration if event.exclude_gesture_hold_from_clip else 0.0
        self.replay.trigger_gesture_clip(
            cancha_id=event.cancha_id,
            clip_seconds=event.clip_seconds,
            trim_tail_seconds=trim_tail,
            track_id=event.track_id,
            gesture_type=event.gesture_type,
        )

    def start_ai(self) -> tuple[bool, str]:
        if self.vision is None:
            return False, "El módulo IA no está disponible en este entorno."
        return self.vision.start()

    def stop_ai(self) -> tuple[bool, str]:
        if self.vision is None:
            return False, "El módulo IA no está disponible."
        self.vision.stop()
        return True, "Pipeline IA detenido."

    def get_ai_status(self) -> dict:
        if self.vision is None:
            return {"running": False, "available": False, "courts": {}}
        status = self.vision.get_status()
        status["available"] = True
        return status

    def get_ai_video_jpeg(self, cancha_id: str | None = None, *, diagnostic: bool = False) -> bytes | None:
        if self.vision is None:
            return None
        return self.vision.get_annotated_jpeg(cancha_id=cancha_id, diagnostic=diagnostic)

    def get_ai_config(self) -> dict:
        return load_yaml_config()

    def update_ai_config(self, updates: dict) -> tuple[bool, str]:
        cfg = load_yaml_config()
        for section in ("models", "inference", "gesture", "occupancy"):
            if isinstance(updates.get(section), dict):
                cfg.setdefault(section, {}).update(updates[section])
        if isinstance(updates.get("roi_polygon"), list) and len(updates["roi_polygon"]) >= 3:
            cams = cfg.get("cameras") or []
            if cams:
                cams[0]["roi_polygon"] = [
                    [round(float(p[0]), 4), round(float(p[1]), 4)]
                    for p in updates["roi_polygon"]
                ]
        save_yaml_config(cfg)
        if self.vision is not None:
            self.vision.apply_config(cfg)
        return True, "Parámetros de IA y polígono guardados en config.yaml."

    def seek_ai_video(self, pct: float, cancha_id: str | None = None) -> tuple[bool, str]:
        if self.vision is None:
            return False, "Módulo IA no disponible."
        return self.vision.seek_video(pct, cancha_id=cancha_id)

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False, "La captura ya está en ejecución."

            cfg = load_config()
            source_mode = cfg.get("source_mode", "local_file")
            if source_mode == "rtsp":
                rtsp_url = str(cfg.get("rtsp_url", "")).strip()
                if not rtsp_url or "TU_PASSWORD" in rtsp_url:
                    return False, "Configurá la URL RTSP de tu cámara Hikvision antes de iniciar."
            else:
                local_path = resolve_local_video_path(cfg.get("local_video_path"))
                if not local_path.is_file():
                    return False, f"No se encontró el video local: {local_path}"

            clear_replay_buffer(resolve_replay_buffer_dir(BASE_DIR, cfg))
            self.replay.sync_gpio_monitor()

            self._stop_event.clear()
            self.last_error = ""
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
            return True, f"Captura de jugadas iniciada ({source_mode})."

    def auto_start_if_enabled(self) -> None:
        cfg = load_config()
        if not bool(cfg.get("auto_start", True)):
            return
        ok, msg = self.start()
        if ok:
            self.logger.info("Inicio automático activo: %s", msg)
        else:
            self.logger.warning("Inicio automático omitido: %s", msg)

    def stop(self) -> tuple[bool, str]:
        self._stop_event.set()
        if self.vision is not None:
            self.vision.stop()
        return self._stop_ffmpeg_only()

    @staticmethod
    def _terminate_ffmpeg_process(proc: subprocess.Popen) -> None:
        """Ask FFmpeg to flush and quit gracefully via 'q', falling back to SIGTERM/SIGKILL."""
        if proc.stdin is not None:
            try:
                proc.stdin.write("q\n")
                proc.stdin.flush()
                proc.stdin.close()
                proc.wait(timeout=2.5)
                return
            except (BrokenPipeError, OSError, ValueError, subprocess.TimeoutExpired):
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _stop_ffmpeg_only(self) -> tuple[bool, str]:
        self._stop_event.set()
        with self._lock:
            if self._process and self._process.poll() is None:
                self.logger.info("Deteniendo proceso FFmpeg...")
                self._terminate_ffmpeg_process(self._process)
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=3)
            self.status = "stopped"
        return True, "Captura detenida."

    def restart_capture_if_running(self) -> bool:
        """Restart FFmpeg capture buffer when crop/source config changes while running."""
        if self.status not in ("running", "reconnecting"):
            return False
        self.logger.info("Reiniciando captura FFmpeg para aplicar cambios de video/recorte...")
        self._stop_ffmpeg_only()
        ok, _ = self.start()
        return ok

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = load_config()
            delay = max(2, int(cfg.get("reconnect_delay_seconds", 5)))
            try:
                cmd = build_ffmpeg_command(cfg)
            except Exception as exc:
                self.last_error = str(exc)
                self.logger.error("Error al armar comando FFmpeg: %s", exc)
                self.status = "error"
                break

            secrets: list[str] = []
            rtsp_url = cfg.get("rtsp_url", "").strip()
            if rtsp_url:
                try:
                    parsed_rtsp = urlsplit(rtsp_url)
                    if parsed_rtsp.password:
                        secrets.append(parsed_rtsp.password)
                except ValueError:
                    pass

            safe_cmd = mask_secrets(cmd, secrets)
            self.logger.info("Iniciando FFmpeg: %s", safe_cmd)
            self.status = "running"

            try:
                self._process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )

                ffmpeg_lines: deque[str] = deque(maxlen=25)
                assert self._process.stdout is not None
                for line in self._process.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    safe_line = mask_secrets([line], secrets)
                    ffmpeg_lines.append(safe_line)
                    if self._stop_event.is_set() and (
                        "Immediate exit requested" in safe_line
                        or "Failure occurred when ending segment" in safe_line
                        or "Error writing trailer" in safe_line
                    ):
                        continue
                    self.logger.warning("[ffmpeg] %s", safe_line)

                code = self._process.wait()
                if self._process.stdin is not None:
                    try:
                        self._process.stdin.close()
                    except OSError:
                        pass
                if self._stop_event.is_set():
                    break

                detail = ffmpeg_lines[-1] if ffmpeg_lines else ""
                self.last_error = f"FFmpeg terminó con código {code}: {detail}" if detail else f"FFmpeg terminó con código {code}"
                self.logger.error("%s. Reintentando en %ds...", self.last_error, delay)
                self.status = "reconnecting"

            except FileNotFoundError:
                self.last_error = "No se encontró el ejecutable 'ffmpeg'. Instalalo y agregalo al PATH."
                self.logger.error(self.last_error)
                self.status = "error"
                break
            except Exception as exc:
                self.last_error = str(exc)
                self.logger.exception("Error inesperado en la captura: %s", exc)
                self.status = "reconnecting"

            if self._stop_event.wait(delay):
                break

        self.status = "stopped"
        self.logger.info("Bucle de captura finalizado.")


StreamManager = CaptureManager

if __name__ == "__main__":
    manager = CaptureManager()
    ok, msg = manager.start()
    print(msg)
    if not ok:
        sys.exit(1)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        manager.stop()
