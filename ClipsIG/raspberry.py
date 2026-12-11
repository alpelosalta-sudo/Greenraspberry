"""Headless CLI for Raspberry Pi circular replay buffer + GPIO button + Google Drive upload."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

from replay_manager import (
    DEFAULT_TIMEZONE,
    ReplayManager,
    clear_replay_buffer,
    resolve_replay_buffer_dir,
)
from stream_common import build_replay_command, build_rtsp_input_args


def resolve_ffmpeg_executable(explicit_path: str | None = None) -> str:
    """Resolve ffmpeg binary from CLI arg, PATH, or local config.json fallback."""
    if explicit_path:
        return explicit_path
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    config_file = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    ) / "config.json"
    if config_file.is_file():
        try:
            cfg = json.loads(config_file.read_text(encoding="utf-8"))
            cfg_ff = cfg.get("ffmpeg_path", "").strip()
            if cfg_ff and Path(cfg_ff).is_file():
                return cfg_ff
        except (OSError, json.JSONDecodeError):
            pass
    return "ffmpeg"


def build_input_args(source: str | None, channel: int, ffmpeg_bin: str = "ffmpeg") -> tuple[list[str], str]:
    """Build FFmpeg input arguments for an RTSP camera stream or a local test video."""
    if source and not source.lower().startswith("rtsp://"):
        local_path = Path(source)
        if not local_path.is_file():
            raise FileNotFoundError(f"No se encontró el video local: {source}")
        return ["-stream_loop", "-1", "-re", "-i", str(local_path)], f"archivo local '{local_path.name}'"

    if not source:
        raise ValueError("Debés indicar --input con la ruta del video (ej. ejemplo.mp4) o una URL rtsp://.")
    return build_rtsp_input_args(source, ffmpeg_bin=ffmpeg_bin), f"cámara RTSP (canal {channel})"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Captura continua de cámara Hikvision (o video local) para guardar jugadas en Google Drive."
    )
    parser.add_argument(
        "-i",
        "--input",
        dest="input_source",
        default="ejemplo.mp4",
        help="Video local para pruebas (ej. ejemplo.mp4) o URL RTSP de Hikvision",
    )
    parser.add_argument("-c", "--channel", type=int, default=101, help="Referencia de canal RTSP")
    parser.add_argument("--cancha", default="A", help="ID de la cancha (ej. A, B)")
    parser.add_argument("--tz", default=DEFAULT_TIMEZONE, help="Zona horaria para nombrar los clips")
    parser.add_argument(
        "--audio-mode",
        choices=("camera", "silence"),
        default="camera",
        help="camera usa el audio del video/cámara; silence genera pista AAC de silencio",
    )
    parser.add_argument("--ffmpeg", default=None, help="Ruta al ejecutable ffmpeg")
    parser.add_argument("-d", "--duration", type=int, default=None, help="Duración en segundos (opcional)")
    parser.add_argument("--no-reconnect", action="store_true", help="No reintentar si se corta la conexión")
    parser.add_argument("--replay-1x", type=int, default=20, help="Segundos para 1 pulsación (por defecto 20)")
    parser.add_argument("--replay-2x", type=int, default=40, help="Segundos para 2 pulsaciones (por defecto 40)")
    parser.add_argument("--replay-3x", type=int, default=60, help="Segundos para 3 pulsaciones (por defecto 60)")
    parser.add_argument("--gpio-pin", type=int, default=17, help="Pin BCM del botón físico GPIO")
    parser.add_argument("--gdrive-remote", default="gdrive", help="Remote de rclone para Google Drive")
    parser.add_argument("--gdrive-folder", default="Videos Padel", help="Carpeta raíz en Google Drive")
    args = parser.parse_args()

    ffmpeg_bin = resolve_ffmpeg_executable(args.ffmpeg)
    try:
        input_args, source_desc = build_input_args(args.input_source, args.channel, ffmpeg_bin=ffmpeg_bin)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    base_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
    replay_dir = resolve_replay_buffer_dir(base_dir)
    clear_replay_buffer(replay_dir)

    replay_mgr = ReplayManager(
        buffer_dir=replay_dir,
        clips_dir=base_dir / "clips",
        config_loader=lambda: {
            "cancha_id": args.cancha,
            "timezone": args.tz,
            "ffmpeg_path": ffmpeg_bin,
            "replay_enabled": True,
            "replay_press_window_seconds": 1.5,
            "replay_1x_seconds": args.replay_1x,
            "replay_2x_seconds": args.replay_2x,
            "replay_3x_seconds": args.replay_3x,
            "gdrive_enabled": True,
            "gdrive_share_public": True,
            "rclone_path": "rclone",
            "gdrive_remote": args.gdrive_remote,
            "gdrive_folder": args.gdrive_folder,
            "gpio_button_enabled": True,
            "gpio_button_pin": args.gpio_pin,
        },
    )
    replay_mgr.sync_gpio_monitor()

    cmd = build_replay_command(
        ffmpeg_bin=ffmpeg_bin,
        input_args=input_args,
        replay_buffer_dir=str(replay_dir),
        audio_mode=args.audio_mode,
        duration=args.duration,
        loglevel="info",
        extra_global_args=["-xerror"],
    )

    print(f"Iniciando buffer de jugadas desde {source_desc} (Cancha {args.cancha})...")
    print("Presiona Ctrl+C para detener.")

    attempt = 0
    try:
        while True:
            attempt += 1
            proc = subprocess.run(cmd)
            if args.duration is not None or args.no_reconnect:
                sys.exit(proc.returncode)

            now = datetime.now().strftime("%H:%M:%S")
            print(f"\n[{now}] Conexión finalizada/interrumpida (código {proc.returncode}). Reconectando en 2 s (intento #{attempt + 1})...")
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nCaptura detenida por el usuario.")
    finally:
        replay_mgr.stop_background_workers()


if __name__ == "__main__":
    main()
