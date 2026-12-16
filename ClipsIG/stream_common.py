"""Shared FFmpeg command and filter builders for circular replay capture (no live streaming)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import subprocess

VALID_ROTATIONS = (0, 90, 180, 270)
COPY_SETTS_BSF = (
    r"setts=pts=if(eq(PTS\,NOPTS)\,if(eq(DTS\,NOPTS)\,0\,DTS)\,PTS):"
    r"dts=if(eq(DTS\,NOPTS)\,if(eq(PTS\,NOPTS)\,0\,PTS)\,DTS)"
)


def _run_ffmpeg_probe(cmd: list[str]) -> subprocess.CompletedProcess[str] | None:
    """Run a short FFmpeg capability probe, returning None on invocation failure."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except Exception:
        return None


@lru_cache(maxsize=8)
def supports_input_thread_queue_size(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg accepts -thread_queue_size as an input option (removed in FFmpeg 9+)."""
    result = _run_ffmpeg_probe([
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-thread_queue_size",
        "1024",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=8000:cl=mono",
        "-t",
        "0.01",
        "-f",
        "null",
        "-",
    ])
    if result is None:
        return True
    if "cannot be applied to input" in (result.stderr or ""):
        return False
    return result.returncode == 0


@lru_cache(maxsize=8)
def supports_bsf_setts(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg supports the setts bitstream filter."""
    result = _run_ffmpeg_probe([ffmpeg_bin, "-hide_banner", "-bsfs"])
    if result is None or result.returncode != 0:
        return True
    return any("setts" in line.split() for line in (result.stdout or "").splitlines())


@lru_cache(maxsize=8)
def supports_zscale(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg was built with the zscale (libzimg) filter."""
    result = _run_ffmpeg_probe([ffmpeg_bin, "-hide_banner", "-filters"])
    if result is None or result.returncode != 0:
        return False
    return any("zscale" in line.split() for line in (result.stdout or "").splitlines())


@lru_cache(maxsize=8)
def supports_fps_mode(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg supports -fps_mode (FFmpeg 5.1+, replacing -vsync)."""
    result = _run_ffmpeg_probe([ffmpeg_bin, "-hide_banner", "-h", "long"])
    if result is None or result.returncode != 0:
        return True
    return "-fps_mode" in (result.stdout or "")


def build_rtsp_input_args(rtsp_url: str, ffmpeg_bin: str | None = None) -> list[str]:
    """Build RTSP input flags for Hikvision IP cameras."""
    args: list[str] = [
        "-rtsp_transport",
        "tcp",
        "-timeout",
        "10000000",
        "-buffer_size",
        "4194304",
    ]
    if supports_input_thread_queue_size(ffmpeg_bin or "ffmpeg"):
        args.extend(["-thread_queue_size", "1024"])
    args.extend(["-fflags", "+genpts", "-i", rtsp_url])
    return args


def normalize_rotation(rotate: int | str | None) -> int:
    """Normalize clockwise rotation degrees (supports -90 as 270)."""
    deg = int(rotate or 0) % 360
    if deg not in VALID_ROTATIONS:
        raise ValueError(f"Rotación inválida '{rotate}'. Valores válidos: 0, 90, 180, 270 (o -90).")
    return deg


def build_rotation_filters(rotate: int | str | None = 0) -> list[str]:
    """Return FFmpeg video filters for 90/180/270-degree rotation."""
    deg = normalize_rotation(rotate)
    if deg == 90:
        return ["transpose=1"]
    if deg == 180:
        return ["hflip", "vflip"]
    if deg == 270:
        return ["transpose=2"]
    return []


def parse_dimensions(size_str: str | None, default: tuple[int, int] = (1280, 720)) -> tuple[int, int]:
    """Parse a 'WxH' dimension string into a pair of positive even integers."""
    if not size_str or "x" not in size_str.lower():
        return default
    raw_w, raw_h = size_str.lower().split("x", 1)
    width = max(2, int(raw_w.strip()))
    height = max(2, int(raw_h.strip()))
    return width - (width % 2), height - (height % 2)


def build_scale_filters(
    width: int,
    height: int,
    pix_fmt: str = "yuv420p",
    include_pix_fmt: bool = True,
    *,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build optional scaling/padding filters with normalized timestamps."""
    filters: list[str] = []
    needs_swscale = width > 0 or pix_fmt != "yuv420p"
    use_zscale = needs_swscale and supports_zscale(ffmpeg_bin)
    if use_zscale and pix_fmt == "yuv420p":
        filters.extend(["zscale=range=limited", "format=yuv420p"])

    if width > 0 and height > 0:
        filters.extend([
            f"scale={width}:{height}:force_original_aspect_ratio=decrease",
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
            "setsar=1",
        ])
    elif width > 0:
        filters.append(f"scale={width}:-2:flags=fast_bilinear")

    filters.append("setpts=PTS-STARTPTS")
    if width == 0 and height == 0 and pix_fmt == "yuv420p" and not use_zscale:
        # Preserve yuvj420p or yuv420p natively without invoking swscaler.
        if include_pix_fmt:
            filters.append("format=yuv420p|yuvj420p")
    else:
        if not use_zscale and needs_swscale:
            filters.append("scale=in_range=full:out_range=tv")
        if include_pix_fmt and pix_fmt:
            filters.append(f"format={pix_fmt}")
    return filters


def build_logo_overlay_steps(
    bg_label: str,
    logo_label: str,
    out_label: str,
    *,
    target_width: int = 0,
    pix_fmt: str = "yuv420p",
    logo_x_pct: float = 5.0,
    logo_y_pct: float = 5.0,
    logo_scale_pct: float = 18.0,
    logo_rotate: int | str | None = 0,
    suffix: str = "lg",
) -> list[str]:
    """Build filtergraph steps to scale and overlay a PNG logo onto a video stream."""
    x_frac = max(0.0, min(99.0, float(logo_x_pct))) / 100.0
    y_frac = max(0.0, min(99.0, float(logo_y_pct))) / 100.0
    w_frac = max(2.0, min(80.0, float(logo_scale_pct))) / 100.0
    rot_filters = build_rotation_filters(logo_rotate)

    scaled_label = f"[{suffix}_scaled]"
    steps: list[str] = []
    if target_width > 0:
        logo_px = max(16, int(round(target_width * w_frac)))
        logo_px = logo_px - (logo_px % 2)
        logo_chain = ["format=rgba", *rot_filters, f"scale={logo_px}:-2:flags=lanczos", "format=yuva420p"]
        steps.append(f"{logo_label}{','.join(logo_chain)}{scaled_label}")
        bg_for_overlay = bg_label
    else:
        bg_ref = f"[{suffix}_bgref]"
        bg_main = f"[{suffix}_bgmain]"
        steps.append(f"{bg_label}split=2{bg_ref}{bg_main}")
        if rot_filters:
            rot_label = f"[{suffix}_rot]"
            steps.append(f"{logo_label}format=rgba,{','.join(rot_filters)}{rot_label}")
            scale_in = rot_label
        else:
            scale_in = logo_label
        steps.append(
            f"{scale_in}{bg_ref}scale=w=trunc(rw*{w_frac:.4f}/2)*2:h=-2:flags=lanczos,format=yuva420p{scaled_label}"
        )
        bg_for_overlay = bg_main

    overlay_expr = (
        f"overlay=x=min(W-w\\,max(0\\,W*{x_frac:.4f})):"
        f"y=min(H-h\\,max(0\\,H*{y_frac:.4f})):format=yuv420"
    )
    if pix_fmt == "yuv420p":
        overlay_expr += ",format=yuv420p|yuvj420p"
    elif pix_fmt:
        overlay_expr += f",format={pix_fmt}"
    steps.append(f"{bg_for_overlay}{scaled_label}{overlay_expr}{out_label}")
    return steps


def build_audio_output_args(
    audio_mode: str,
    channels: int = 2,
    audio_bitrate: str = "128k",
) -> list[str]:
    """Build AAC audio mapping and encoding flags for MP4 compatibility."""
    if audio_mode == "silence":
        args = ["-map", "1:a:0"]
    else:
        args = ["-map", "0:a:0?"]

    args.extend([
        "-c:a",
        "aac",
        "-b:a",
        audio_bitrate,
        "-ar",
        "44100",
        "-ac",
        str(channels),
    ])
    if audio_mode == "silence":
        args.append("-shortest")
    return args


def build_replay_command(
    *,
    ffmpeg_bin: str,
    input_args: list[str],
    replay_buffer_dir: str,
    audio_mode: str = "camera",
    pre_filters: list[str] | None = None,
    out_width: int = 0,
    out_height: int = 0,
    replay_segment_time: int = 4,
    replay_segment_wrap: int = 25,
    logo_path: str | None = None,
    logo_x_pct: float = 5.0,
    logo_y_pct: float = 5.0,
    logo_scale_pct: float = 18.0,
    logo_rotate: int | str | None = 0,
    duration: int | None = None,
    loglevel: str = "warning",
    extra_global_args: list[str] | None = None,
) -> list[str]:
    """Build an FFmpeg command that writes a circular MPEG-TS replay buffer."""
    base_filters = list(pre_filters or [])
    has_logo = bool(logo_path)
    use_copy = not base_filters and not has_logo

    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", loglevel]
    if extra_global_args:
        cmd.extend(extra_global_args)
    cmd.extend(input_args)

    next_input_idx = 1
    if audio_mode == "silence":
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
        next_input_idx += 1

    logo_input_idx: int | None = None
    if has_logo and logo_path:
        cmd.extend(["-i", logo_path])
        logo_input_idx = next_input_idx

    buf_path = Path(replay_buffer_dir)
    buf_path.mkdir(parents=True, exist_ok=True)
    pattern = str(buf_path / "seg_%03d.ts")

    if use_copy:
        cmd.extend(["-map", "0:v:0", "-c:v", "copy"])
        if supports_bsf_setts(ffmpeg_bin):
            cmd.extend(["-bsf:v", COPY_SETTS_BSF])
    else:
        scale_filters = build_scale_filters(
            out_width,
            out_height,
            "yuv420p",
            include_pix_fmt=not has_logo,
            ffmpeg_bin=ffmpeg_bin,
        )
        all_filters = base_filters + scale_filters
        if logo_input_idx is not None:
            graph_parts = [f"[0:v]{','.join(all_filters)}[v_rp_bg]"] if all_filters else []
            bg_src = "[v_rp_bg]" if all_filters else "[0:v]"
            graph_parts.extend(
                build_logo_overlay_steps(
                    bg_src,
                    f"[{logo_input_idx}:v]",
                    "[v_rp]",
                    target_width=out_width,
                    pix_fmt="yuv420p",
                    logo_x_pct=logo_x_pct,
                    logo_y_pct=logo_y_pct,
                    logo_scale_pct=logo_scale_pct,
                    logo_rotate=logo_rotate,
                    suffix="lg_rp",
                )
            )
            cmd.extend(["-filter_complex", ";".join(graph_parts), "-map", "[v_rp]"])
        else:
            cmd.extend(["-map", "0:v:0", "-vf", ",".join(all_filters)])

        cmd.extend([
            "-fps_mode" if supports_fps_mode(ffmpeg_bin) else "-vsync",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-tune",
            "zerolatency",
            "-b:v",
            "2500k",
            "-g",
            "50",
        ])

    cmd.extend(build_audio_output_args(audio_mode, channels=2))
    cmd.extend(["-avoid_negative_ts", "make_zero"])
    if duration is not None:
        cmd.extend(["-t", str(duration)])
    cmd.extend([
        "-f",
        "segment",
        "-segment_time",
        str(max(1, replay_segment_time)),
        "-segment_wrap",
        str(max(4, replay_segment_wrap)),
        "-reset_timestamps",
        "1",
        "-segment_format",
        "mpegts",
        pattern,
    ])
    return cmd


def mask_secrets(cmd: list[str], secrets: list[str]) -> str:
    """Format a command line string while redacting passwords."""
    clean_secrets = [s for s in secrets if s and "xxxx" not in s]
    masked_parts: list[str] = []
    for arg in cmd:
        safe_arg = arg
        for secret in clean_secrets:
            if secret in safe_arg:
                safe_arg = safe_arg.replace(secret, "***")
        masked_parts.append(safe_arg)
    return " ".join(masked_parts)
