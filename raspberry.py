import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

from stream_common import (
    DEFAULT_INSTAGRAM_RTMPS_URL,
    DEFAULT_YOUTUBE_RTMP_URL,
    VALID_TARGETS,
    build_stream_command,
    parse_dimensions,
)

DEFAULT_HOST = "192.168.1.224"
DEFAULT_USER = "admin"
DEFAULT_PASS = "Domino1987"
DEFAULT_RTMP_URL = DEFAULT_YOUTUBE_RTMP_URL
DEFAULT_IG_RTMP_URL = DEFAULT_INSTAGRAM_RTMPS_URL


def resolve_ffmpeg_executable(explicit_path: str | None = None) -> str:
    """Resolve ffmpeg binary from CLI arg, PATH, or local config.json fallback."""
    if explicit_path:
        return explicit_path
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    config_file = Path(__file__).resolve().parent / "config.json"
    if config_file.is_file():
        try:
            cfg = json.loads(config_file.read_text(encoding="utf-8"))
            cfg_ff = cfg.get("ffmpeg_path", "").strip()
            if cfg_ff and Path(cfg_ff).is_file():
                return cfg_ff
        except (OSError, json.JSONDecodeError):
            pass
    return "ffmpeg"


def build_input_args(source: str | None, channel: int) -> tuple[list[str], str]:
    """Build FFmpeg input arguments for an RTSP camera stream or a local test video."""
    if source and not source.lower().startswith("rtsp://"):
        local_path = Path(source)
        if not local_path.is_file():
            raise FileNotFoundError(f"No se encontró el video local: {source}")
        return ["-stream_loop", "-1", "-re", "-i", str(local_path)], f"archivo local '{local_path.name}'"

    rtsp_url = source or f"rtsp://{DEFAULT_USER}:{DEFAULT_PASS}@{DEFAULT_HOST}:554/Streaming/Channels/{channel}"
    return [
        "-rtsp_transport",
        "tcp",
        "-timeout",
        "10000000",
        "-buffer_size",
        "4194304",
        "-thread_queue_size",
        "1024",
        "-fflags",
        "+genpts",
        "-i",
        rtsp_url,
    ], f"canal RTSP {channel}"


def build_ffmpeg_command(
    rtsp_or_input_args: str | list[str],
    rtmp_target: str | None,
    width: int,
    height: int,
    bitrate: str,
    fps: int,
    encoder: str,
    duration: int | None,
    *,
    target: str = "youtube",
    ig_rtmp_target: str | None = None,
    ig_width: int = 720,
    ig_height: int = 1280,
    ig_bitrate: str = "2500k",
    ig_fps: int = 30,
    audio_mode: str = "camera",
    ffmpeg_bin: str = "ffmpeg",
    dry_run: bool = False,
) -> list[str]:
    """Build the ffmpeg command to stream to YouTube, Instagram Live, or both."""
    if isinstance(rtsp_or_input_args, str):
        input_args = [
            "-rtsp_transport",
            "tcp",
            "-timeout",
            "10000000",
            "-buffer_size",
            "4194304",
            "-thread_queue_size",
            "1024",
            "-fflags",
            "+genpts",
            "-i",
            rtsp_or_input_args,
        ]
    else:
        input_args = rtsp_or_input_args

    return build_stream_command(
        ffmpeg_bin=ffmpeg_bin,
        input_args=input_args,
        target=target,
        audio_mode=audio_mode,
        yt_rtmp_target=rtmp_target,
        yt_encoder=encoder,
        yt_width=width,
        yt_height=height,
        yt_bitrate=bitrate,
        yt_fps=fps,
        yt_preset="ultrafast",
        yt_copy_bsf=True,
        ig_rtmp_target=ig_rtmp_target,
        ig_encoder="h264_qsv" if encoder == "h264_qsv" else "libx264",
        ig_width=ig_width,
        ig_height=ig_height,
        ig_bitrate=ig_bitrate,
        ig_fps=ig_fps,
        ig_preset="ultrafast",
        duration=duration,
        dry_run=dry_run,
        loglevel="info",
        extra_global_args=["-xerror"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Transmite la cámara Hikvision (o un video de prueba) en vivo a YouTube y/o Instagram Live."
    )
    parser.add_argument(
        "-t",
        "--target",
        choices=VALID_TARGETS,
        default="youtube",
        help="Destino de transmisión: youtube, instagram o both (simultáneo)",
    )
    parser.add_argument(
        "-k",
        "--key",
        default="3dfh-k35u-qe32-s7t0-71mm",
        help="Clave de transmisión de YouTube Studio",
    )
    parser.add_argument(
        "--ig-key",
        default="",
        help="Clave de transmisión de Instagram Live Producer",
    )
    parser.add_argument(
        "--ig-url",
        default=DEFAULT_IG_RTMP_URL,
        help="URL RTMPS de Instagram Live (por defecto rtmps://live-upload.instagram.com:443/rtmp)",
    )
    parser.add_argument(
        "--ig-size",
        default="720x1280",
        help="Resolución vertical 9:16 para Instagram con bandas negras (ej. 720x1280 o 1080x1920)",
    )
    parser.add_argument(
        "--ig-bitrate",
        default="2500k",
        help="Bitrate de video para Instagram Live (ej. 2500k, 4500k)",
    )
    parser.add_argument(
        "--ig-fps",
        type=int,
        default=30,
        help="FPS de salida para Instagram Live (recomendado 30)",
    )
    parser.add_argument(
        "-i",
        "--input",
        dest="input_source",
        default=None,
        help="Video local para pruebas (ej. ejemplo.mp4) o URL RTSP personalizada",
    )
    parser.add_argument("-c", "--channel", type=int, default=102, help="Canal RTSP (102 H.264 estable en red 10M/Wi-Fi, 101 principal)")
    parser.add_argument("-w", "--width", type=int, default=1280, help="Ancho de salida YouTube en px al recodificar (0 para original)")
    parser.add_argument("--height", type=int, default=720, help="Alto YouTube con relleno 16:9 al recodificar (0 para mantener relación)")
    parser.add_argument("-b", "--bitrate", default="3000k", help="Bitrate de video YouTube al recodificar (ej. 3000k, 4500k)")
    parser.add_argument("--fps", type=int, default=20, help="FPS de salida YouTube al recodificar (la cámara entrega 20 fps)")
    parser.add_argument(
        "--encoder",
        choices=("copy", "h264_qsv", "libx264"),
        default="copy",
        help="copy sin recodificar YouTube (Instagram siempre recodifica a 9:16), h264_qsv hardware Intel, libx264 CPU",
    )
    parser.add_argument(
        "--audio-mode",
        choices=("camera", "silence"),
        default="camera",
        help="camera usa el audio del video/cámara; silence genera pista AAC de silencio",
    )
    parser.add_argument(
        "--ffmpeg",
        default=None,
        help="Ruta al ejecutable ffmpeg (opcional; detecta PATH o config.json)",
    )
    parser.add_argument("-d", "--duration", type=int, default=None, help="Duración en segundos (opcional; sin límite si se omite)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Modo prueba local: ejecuta FFmpeg hacia null sin enviar video a YouTube/Instagram",
    )
    parser.add_argument(
        "--no-reconnect",
        action="store_true",
        help="No reintentar automáticamente si se corta la conexión",
    )
    args = parser.parse_args()

    if args.target in ("instagram", "both") and not args.dry_run and not args.ig_key.strip():
        parser.error("Debés indicar --ig-key cuando --target es 'instagram' o 'both' (o usá --dry-run para probar localmente).")

    try:
        input_args, source_desc = build_input_args(args.input_source, args.channel)
        ig_w, ig_h = parse_dimensions(args.ig_size, default=(720, 1280))
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    ffmpeg_bin = resolve_ffmpeg_executable(args.ffmpeg)
    yt_target = f"{DEFAULT_RTMP_URL}/{args.key.strip()}"
    ig_target = f"{args.ig_url.rstrip('/')}/{args.ig_key.strip()}" if args.ig_key.strip() else None

    cmd = build_ffmpeg_command(
        input_args,
        yt_target,
        args.width,
        args.height,
        args.bitrate,
        args.fps,
        args.encoder,
        args.duration,
        target=args.target,
        ig_rtmp_target=ig_target,
        ig_width=ig_w,
        ig_height=ig_h,
        ig_bitrate=args.ig_bitrate,
        ig_fps=args.ig_fps,
        audio_mode=args.audio_mode,
        ffmpeg_bin=ffmpeg_bin,
        dry_run=args.dry_run,
    )

    dest_label = {
        "youtube": "YouTube Live",
        "instagram": f"Instagram Live ({ig_w}x{ig_h} 9:16 con bandas negras)",
        "both": f"YouTube Live + Instagram Live ({ig_w}x{ig_h} 9:16 con bandas negras)",
    }[args.target]
    mode_suffix = " [DRY-RUN]" if args.dry_run else ""
    print(f"Iniciando transmisión desde {source_desc} ({args.encoder}) hacia {dest_label}{mode_suffix}...")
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
        print("\nTransmisión detenida por el usuario.")


if __name__ == "__main__":
    main()
