from __future__ import annotations

import json
import logging
import platform
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

from replay_manager import (
    DEFAULT_TIMEZONE,
    ReplayManager,
    clear_replay_buffer,
    resolve_replay_buffer_dir,
)
from stream_common import (
    DEFAULT_INSTAGRAM_RTMPS_URL,
    DEFAULT_YOUTUBE_RTMP_URL,
    build_instagram_letterbox_filters,
    build_logo_overlay_steps,
    build_rtsp_input_args,
    build_stream_command,
    build_youtube_scale_filters,
    mask_secrets,
    normalize_rotation,
    normalize_target,
    parse_dimensions,
    supports_h264_qsv,
    supports_hwaccel_d3d11va,
)

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"
LOG_PATH = BASE_DIR / "streamer.log"
REPLAY_BUFFER_DIR = BASE_DIR / "replay_buffer"
CLIPS_DIR = BASE_DIR / "clips"

CONFIG_DEFAULTS = {
    "cancha_id": "A",
    "timezone": DEFAULT_TIMEZONE,
    "source_mode": "rtsp",
    "rtsp_url": "",
    "local_video_path": "",
    "stream_target": "replay_only",
    "auto_start": True,
    "youtube_stream_key": "",
    "youtube_rtmp_url": DEFAULT_YOUTUBE_RTMP_URL,
    "instagram_stream_key": "",
    "instagram_rtmp_url": DEFAULT_INSTAGRAM_RTMPS_URL,
    "instagram_scale": "720x1280",
    "instagram_bitrate": "2500k",
    "instagram_fps": 30,
    "instagram_rotate": 0,
    "video_mode": "copy",
    "video_encoder": "auto",
    "encode_preset": "superfast",
    "audio_mode": "camera",
    "dry_run": False,
    "vf_enabled": False,
    "crop_x_pct": 0,
    "crop_y_pct": 0,
    "crop_w_pct": 100,
    "crop_h_pct": 100,
    "lens_k1": 0.0,
    "output_scale": "1280x720",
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
    "replay_segment_wrap": 25,
    "replay_buffer_dir": "",
    "local_clips_retention_days": 3,
    "gdrive_enabled": True,
    "gdrive_share_public": True,
    "rclone_path": "rclone",
    "gdrive_remote": "gdrive",
    "gdrive_folder": "Videos Padel",
    "gpio_button_enabled": True,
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


def build_vf_filters(cfg: dict, preview_target: str = "youtube", *, include_pix_fmt: bool = True) -> list[str]:
    """Build full video filter list for previewing source, YouTube, or Instagram output."""
    if preview_target == "source":
        if bool(cfg.get("vf_enabled", False)):
            k1 = float(cfg.get("lens_k1", 0.0))
            if abs(k1) > 0.001:
                return [f"lenscorrection=cx=0.5:cy=0.5:k1={k1}:k2=0"]
        return []

    pre = build_pre_filters(cfg)
    if preview_target == "instagram":
        ig_w, ig_h = parse_dimensions(cfg.get("instagram_scale", "720x1280"), default=(720, 1280))
        ig_rotate = normalize_rotation(cfg.get("instagram_rotate", 0))
        return pre + build_instagram_letterbox_filters(
            ig_w, ig_h, rotate=ig_rotate, include_pix_fmt=include_pix_fmt
        )

    out_scale = cfg.get("output_scale", "original")
    has_scale = bool(out_scale and out_scale != "original" and "x" in out_scale)
    if not pre and not bool(cfg.get("vf_enabled", False)):
        if has_scale:
            w, h = parse_dimensions(out_scale, default=(1280, 720))
            return build_youtube_scale_filters(w, h, include_pix_fmt=include_pix_fmt)
        return []

    if has_scale:
        w, h = parse_dimensions(out_scale, default=(1280, 720))
        return pre + build_youtube_scale_filters(w, h, include_pix_fmt=include_pix_fmt)
    return pre


def capture_preview_jpeg(cfg: dict, preview_target: str = "auto", include_logo: bool = True) -> bytes:
    """Captura un frame aplicando los filtros actuales y devuelve bytes JPEG."""
    ffmpeg_bin = resolve_ffmpeg_bin(cfg.get("ffmpeg_path", "ffmpeg"))
    source_mode = cfg.get("source_mode", "rtsp")
    rtsp_url = cfg.get("rtsp_url", "").strip()
    local_video_path = cfg.get("local_video_path", "").strip()

    if preview_target == "auto":
        effective_preview = "instagram" if cfg.get("stream_target") == "instagram" else "youtube"
    elif preview_target in ("source", "instagram", "youtube"):
        effective_preview = preview_target
    else:
        effective_preview = "youtube"

    logo_path = (
        resolve_logo_path(cfg)
        if (include_logo and effective_preview != "source")
        else None
    )

    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
    if source_mode == "local_file":
        if not local_video_path or not Path(local_video_path).is_file():
            raise FileNotFoundError(f"No se encontró el video local: {local_video_path}")
        cmd.extend(["-ss", "00:00:01", "-i", local_video_path])
    else:
        cmd.extend(["-rtsp_transport", "tcp", "-timeout", "10000000", "-i", rtsp_url])

    if logo_path:
        cmd.extend(["-i", logo_path])
        vf_filters = build_vf_filters(cfg, preview_target=effective_preview, include_pix_fmt=False)
        if effective_preview == "instagram":
            target_w, _ = parse_dimensions(cfg.get("instagram_scale", "720x1280"), default=(720, 1280))
        else:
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
        vf_filters = build_vf_filters(cfg, preview_target=effective_preview)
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
    source_mode = cfg.get("source_mode", "rtsp")
    rtsp_url = cfg.get("rtsp_url", "").strip()
    local_video_path = cfg.get("local_video_path", "").strip()

    target = normalize_target(cfg.get("stream_target", "replay_only"))

    yt_key = cfg.get("youtube_stream_key", "").strip()
    yt_base = cfg.get("youtube_rtmp_url", DEFAULT_YOUTUBE_RTMP_URL).rstrip("/")
    yt_target = f"{yt_base}/{yt_key}" if yt_key else None

    ig_key = cfg.get("instagram_stream_key", "").strip()
    ig_base = cfg.get("instagram_rtmp_url", DEFAULT_INSTAGRAM_RTMPS_URL).rstrip("/")
    ig_target = f"{ig_base}/{ig_key}" if ig_key else None

    video_mode = cfg.get("video_mode", "copy")
    audio_mode = cfg.get("audio_mode", "camera")
    pre_filters = build_pre_filters(cfg)

    out_scale = cfg.get("output_scale", "original")
    if out_scale and out_scale != "original" and "x" in out_scale:
        yt_w, yt_h = parse_dimensions(out_scale, default=(1280, 720))
    else:
        yt_w, yt_h = 0, 0

    ig_w, ig_h = parse_dimensions(cfg.get("instagram_scale", "720x1280"), default=(720, 1280))
    ig_bitrate = str(cfg.get("instagram_bitrate", "2500k")).strip() or "2500k"
    ig_fps = int(cfg.get("instagram_fps", 30))
    ig_rotate = normalize_rotation(cfg.get("instagram_rotate", 0))

    is_arm = platform.machine().lower().startswith(("arm", "aarch64"))
    raw_encoder = str(cfg.get("video_encoder", "auto")).strip().lower() or "auto"
    if raw_encoder == "auto":
        if is_arm or sys.platform != "win32":
            hw_encoder = "libx264"
        else:
            hw_encoder = "h264_qsv" if supports_h264_qsv(ffmpeg_bin) else "libx264"
    elif raw_encoder in ("h264_qsv", "libx264"):
        hw_encoder = raw_encoder
    else:
        hw_encoder = "libx264"

    hwaccel = "d3d11va" if (hw_encoder == "h264_qsv" and supports_hwaccel_d3d11va(ffmpeg_bin)) else None
    encode_preset = "veryfast" if hw_encoder == "h264_qsv" else (str(cfg.get("encode_preset", "superfast")).strip() or "superfast")

    if source_mode == "local_file":
        if not local_video_path or not Path(local_video_path).is_file():
            raise FileNotFoundError(f"No se encontró el video local: {local_video_path}")
        input_args = ["-stream_loop", "-1", "-re", "-i", local_video_path]
    else:
        input_args = build_rtsp_input_args(rtsp_url, ffmpeg_bin=ffmpeg_bin, hwaccel=hwaccel)

    logo_path = resolve_logo_path(cfg)
    yt_encoder = "copy" if (video_mode == "copy" and not pre_filters and not logo_path) else hw_encoder
    replay_active = bool(cfg.get("replay_enabled", True)) or target == "replay_only"
    buffer_dir = resolve_replay_buffer_dir(BASE_DIR, cfg) if replay_active else None
    seg_time = max(1, int(cfg.get("replay_segment_time", 4)))
    seg_wrap = max(4, int(cfg.get("replay_segment_wrap", 25)))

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
        yt_preset=encode_preset,
        yt_copy_bsf=True,
        ig_rtmp_target=ig_target,
        ig_encoder=hw_encoder,
        ig_width=ig_w,
        ig_height=ig_h,
        ig_bitrate=ig_bitrate,
        ig_fps=ig_fps,
        ig_preset=encode_preset,
        ig_rotate=ig_rotate,
        replay_buffer_dir=str(buffer_dir) if buffer_dir else None,
        replay_segment_time=seg_time,
        replay_segment_wrap=seg_wrap,
        logo_path=logo_path,
        logo_x_pct=float(cfg.get("logo_x_pct", 5.0)),
        logo_y_pct=float(cfg.get("logo_y_pct", 5.0)),
        logo_scale_pct=float(cfg.get("logo_scale_pct", 18.0)),
        logo_rotate=normalize_rotation(cfg.get("logo_rotate", 0)),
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
        self.replay = ReplayManager(
            buffer_dir=REPLAY_BUFFER_DIR,
            clips_dir=CLIPS_DIR,
            config_loader=load_config,
            logger=self.logger,
        )

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False, "La captura/transmisión ya está en ejecución."

            cfg = load_config()
            try:
                target = normalize_target(cfg.get("stream_target", "replay_only"))
            except ValueError as exc:
                return False, str(exc)

            source_mode = cfg.get("source_mode", "rtsp")
            if source_mode == "rtsp":
                rtsp_url = str(cfg.get("rtsp_url", "")).strip()
                if not rtsp_url or "TU_PASSWORD" in rtsp_url:
                    return False, "Configurá la URL RTSP de tu cámara Hikvision antes de iniciar."
            else:
                local_path = str(cfg.get("local_video_path", "")).strip()
                if not local_path or not Path(local_path).is_file():
                    return False, f"No se encontró el video local: {local_path}"

            if not bool(cfg.get("dry_run", False)) and target != "replay_only":
                yt_key = cfg.get("youtube_stream_key", "").strip()
                ig_key = cfg.get("instagram_stream_key", "").strip()
                if target in ("youtube", "both") and (not yt_key or "xxxx" in yt_key):
                    return False, "Configurá tu youtube_stream_key en config.json o en el panel."
                if target in ("instagram", "both") and (not ig_key or "xxxx" in ig_key):
                    return False, "Configurá tu instagram_stream_key en config.json o en el panel."

            if bool(cfg.get("replay_enabled", True)) or target == "replay_only":
                clear_replay_buffer(resolve_replay_buffer_dir(BASE_DIR, cfg))
            self.replay.sync_gpio_monitor()

            self._stop_event.clear()
            self.last_error = ""
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
            msg = (
                "Buffer de jugadas iniciado (sin vivo)."
                if target == "replay_only"
                else "Transmisión iniciada."
            )
            return True, msg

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
        force_software = False
        while not self._stop_event.is_set():
            cfg = load_config()
            if force_software and str(cfg.get("video_encoder", "auto")).strip().lower() == "auto":
                cfg["video_encoder"] = "libx264"
            delay = max(2, int(cfg.get("reconnect_delay_seconds", 5)))
            try:
                cmd = build_ffmpeg_command(cfg)
            except Exception as exc:
                self.last_error = str(exc)
                self.logger.error("Error al armar comando FFmpeg: %s", exc)
                self.status = "error"
                break

            secrets = [
                cfg.get("youtube_stream_key", ""),
                cfg.get("instagram_stream_key", ""),
            ]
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
                    if line:
                        safe_line = mask_secrets([line], secrets)
                        ffmpeg_lines.append(safe_line)
                        self.logger.warning("[ffmpeg] %s", safe_line)

                code = self._process.wait()
                if self._stop_event.is_set():
                    break

                self.last_error = f"FFmpeg terminó con código {code}"
                detail = ""
                for candidate in ffmpeg_lines:
                    low = candidate.lower()
                    if any(
                        tok in low
                        for tok in (
                            "server error",
                            "publish rejected",
                            "error opening",
                            "error initializing",
                            "invalid",
                            "failed",
                            "operation not permitted",
                            "no such",
                            "qsv",
                            "d3d11va",
                            "mfx",
                        )
                    ):
                        detail = candidate
                        break
                if not detail and ffmpeg_lines:
                    detail = ffmpeg_lines[-1]

                if (
                    not force_software
                    and str(cfg.get("video_encoder", "auto")).strip().lower() == "auto"
                    and ("h264_qsv" in cmd or "d3d11va" in cmd)
                    and any(
                        tok in "\n".join(ffmpeg_lines).lower()
                        for tok in (
                            "qsv",
                            "d3d11va",
                            "mfx",
                            "hwaccel",
                            "device creation failed",
                            "error initializing output stream",
                            "cannot load",
                        )
                    )
                ):
                    force_software = True
                    self.logger.warning(
                        "Aceleración QSV/D3D11VA falló en este equipo; reintentando con libx264 (CPU)..."
                    )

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
