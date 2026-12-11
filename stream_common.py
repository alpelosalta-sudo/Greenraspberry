"""Shared FFmpeg command and filter builders for YouTube and Instagram Live."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import subprocess
import sys

DEFAULT_YOUTUBE_RTMP_URL = "rtmp://a.rtmp.youtube.com/live2"
DEFAULT_INSTAGRAM_RTMPS_URL = "rtmps://live-upload.instagram.com:443/rtmp"
VALID_TARGETS = ("replay_only", "youtube", "instagram", "both")
VALID_ROTATIONS = (0, 90, 180, 270)
COPY_SETTS_BSF = (
    r"setts=pts=if(eq(PTS\,NOPTS)\,if(eq(DTS\,NOPTS)\,0\,DTS)\,PTS):"
    r"dts=if(eq(DTS\,NOPTS)\,if(eq(PTS\,NOPTS)\,0\,PTS)\,DTS)"
)


@lru_cache(maxsize=8)
def supports_input_thread_queue_size(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg accepts -thread_queue_size as an input option (removed in FFmpeg 9+)."""
    try:
        result = subprocess.run(
            [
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
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return True
    if "cannot be applied to input" in (result.stderr or ""):
        return False
    return result.returncode == 0


def build_rtsp_input_args(
    rtsp_url: str,
    ffmpeg_bin: str | None = None,
    hwaccel: str | None = None,
) -> list[str]:
    """Build RTSP input flags, omitting -thread_queue_size on FFmpeg builds where it is muxer-only."""
    args: list[str] = []
    if hwaccel:
        args.extend(["-hwaccel", hwaccel])
    args.extend([
        "-rtsp_transport",
        "tcp",
        "-timeout",
        "10000000",
        "-buffer_size",
        "4194304",
    ])
    if supports_input_thread_queue_size(ffmpeg_bin or "ffmpeg"):
        args.extend(["-thread_queue_size", "1024"])
    args.extend(["-fflags", "+genpts", "-i", rtsp_url])
    return args


@lru_cache(maxsize=8)
def supports_h264_qsv(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg can encode H.264 using Intel QuickSync (h264_qsv)."""
    try:
        result = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=128x128:rate=25",
                "-t",
                "0.1",
                "-vf",
                "format=nv12",
                "-c:v",
                "h264_qsv",
                "-preset",
                "veryfast",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.returncode == 0
    except Exception:
        return False


@lru_cache(maxsize=8)
def supports_hwaccel_d3d11va(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True on Windows if ffmpeg lists d3d11va hardware decoding support."""
    if sys.platform != "win32":
        return False
    try:
        result = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-hwaccels"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False
        return "d3d11va" in {line.strip() for line in (result.stdout or "").splitlines()}
    except Exception:
        return False


def normalize_target(target: str | None) -> str:
    """Validate and normalize the stream destination."""
    value = (target or "replay_only").strip().lower()
    if value not in VALID_TARGETS:
        raise ValueError(f"Destino inválido '{target}'. Usá: {', '.join(VALID_TARGETS)}.")
    return value


@lru_cache(maxsize=8)
def supports_bsf_setts(ffmpeg_bin: str = "ffmpeg") -> bool:
    """Return True if ffmpeg supports the setts bitstream filter."""
    try:
        result = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-bsfs"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return True
        return any("setts" in line.split() for line in (result.stdout or "").splitlines())
    except Exception:
        return True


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


def parse_dimensions(size_str: str | None, default: tuple[int, int] = (720, 1280)) -> tuple[int, int]:
    """Parse a 'WxH' dimension string into a pair of positive even integers."""
    if not size_str or "x" not in size_str.lower():
        return default
    raw_w, raw_h = size_str.lower().split("x", 1)
    width = max(2, int(raw_w.strip()))
    height = max(2, int(raw_h.strip()))
    return width - (width % 2), height - (height % 2)


def build_instagram_letterbox_filters(
    width: int = 720,
    height: int = 1280,
    pix_fmt: str = "yuv420p",
    rotate: int | str | None = 0,
    include_pix_fmt: bool = True,
) -> list[str]:
    """Build 9:16 vertical filters with optional rotation, timestamps, color range, and black bars."""
    filters = [
        *build_rotation_filters(rotate),
        f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
        "setsar=1",
        "setpts=PTS-STARTPTS",
        "scale=in_range=full:out_range=tv",
    ]
    if include_pix_fmt and pix_fmt:
        filters.append(f"format={pix_fmt}")
    return filters


def build_youtube_scale_filters(
    width: int,
    height: int,
    pix_fmt: str = "yuv420p",
    include_pix_fmt: bool = True,
) -> list[str]:
    """Build YouTube scaling/padding filters with normalized timestamps and color range."""
    filters: list[str] = []
    if width > 0 and height > 0:
        filters.extend([
            f"scale={width}:{height}:force_original_aspect_ratio=decrease",
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
            "setsar=1",
        ])
    elif width > 0:
        filters.append(f"scale={width}:-2:flags=fast_bilinear")
    filters.extend([
        "setpts=PTS-STARTPTS",
        "scale=in_range=full:out_range=tv",
    ])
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
        logo_chain = ["format=rgba", *rot_filters, f"scale={logo_px}:-1:flags=lanczos", "format=rgba"]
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
            f"{scale_in}{bg_ref}scale=w=rw*{w_frac:.4f}:h=-1:flags=lanczos,format=rgba{scaled_label}"
        )
        bg_for_overlay = bg_main

    overlay_expr = (
        f"overlay=x=min(W-w\\,max(0\\,W*{x_frac:.4f})):"
        f"y=min(H-h\\,max(0\\,H*{y_frac:.4f})):format=auto"
    )
    if pix_fmt:
        overlay_expr += f",format={pix_fmt}"
    steps.append(f"{bg_for_overlay}{scaled_label}{overlay_expr}{out_label}")
    return steps


def _calc_bufsize(bitrate: str) -> str:
    """Return 2x bitrate for VBV bufsize when numeric k/M suffix is used."""
    text = bitrate.strip()
    if len(text) > 1 and text[-1].lower() in ("k", "m") and text[:-1].isdigit():
        return f"{int(text[:-1]) * 2}{text[-1]}"
    return text


def build_video_encode_args(
    encoder: str,
    bitrate: str,
    fps: int,
    preset: str = "veryfast",
) -> list[str]:
    """Build H.264 video encoding flags for RTMP/RTMPS streaming."""
    gop = max(2, fps * 2)
    if encoder == "h264_qsv":
        args = ["-c:v", "h264_qsv", "-preset", "veryfast", "-profile:v", "main"]
    else:
        args = [
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-tune",
            "zerolatency",
            "-profile:v",
            "main",
            "-keyint_min",
            str(gop),
            "-sc_threshold",
            "0",
        ]

    args.extend([
        "-b:v",
        bitrate,
        "-maxrate",
        bitrate,
        "-bufsize",
        _calc_bufsize(bitrate),
        "-r",
        str(fps),
        "-g",
        str(gop),
    ])
    return args


def build_audio_output_args(
    audio_mode: str,
    channels: int = 2,
    audio_bitrate: str = "128k",
    reset_pts: bool = False,
) -> list[str]:
    """Build AAC audio mapping and encoding flags for a single output."""
    if audio_mode == "silence":
        args = ["-map", "1:a:0"]
    else:
        args = ["-map", "0:a:0?"]
        if reset_pts:
            args.extend(["-af", "asetpts=PTS-STARTPTS"])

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


def _build_output_sink(rtmp_target: str | None, dry_run: bool, duration: int | None) -> list[str]:
    args: list[str] = []
    if duration is not None:
        args.extend(["-t", str(duration)])
    if dry_run or not rtmp_target:
        args.extend(["-f", "null", "-"])
    else:
        args.extend(["-flvflags", "no_duration_filesize", "-f", "flv", rtmp_target])
    return args


def _append_replay_segment_output(
    cmd: list[str],
    *,
    replay_buffer_dir: str | None,
    audio_mode: str,
    duration: int | None,
    segment_time: int,
    segment_wrap: int,
    ffmpeg_bin: str = "ffmpeg",
    video_map: str = "0:v:0",
    video_encoder: str = "copy",
    video_bitrate: str = "2500k",
    video_fps: int = 25,
    video_preset: str = "superfast",
    filter_chain: list[str] | None = None,
) -> None:
    """Append a circular MPEG-TS segmenter output (zero-CPU copy by default)."""
    if not replay_buffer_dir:
        return
    buf_path = Path(replay_buffer_dir)
    buf_path.mkdir(parents=True, exist_ok=True)
    pattern = str(buf_path / "seg_%03d.ts")

    cmd.extend(["-map", video_map])
    if filter_chain and video_map == "0:v:0":
        cmd.extend(["-vf", ",".join(filter_chain)])

    if video_encoder == "copy":
        cmd.extend(["-c:v", "copy"])
        if supports_bsf_setts(ffmpeg_bin):
            cmd.extend(["-bsf:v", COPY_SETTS_BSF])
    else:
        cmd.extend(build_video_encode_args(video_encoder, video_bitrate, video_fps, preset=video_preset))

    cmd.extend(build_audio_output_args(audio_mode, channels=2, reset_pts=(video_encoder != "copy")))
    cmd.extend(["-avoid_negative_ts", "make_zero"])
    if duration is not None:
        cmd.extend(["-t", str(duration)])
    cmd.extend([
        "-f",
        "segment",
        "-segment_time",
        str(max(1, segment_time)),
        "-segment_wrap",
        str(max(4, segment_wrap)),
        "-reset_timestamps",
        "1",
        "-segment_format",
        "mpegts",
        pattern,
    ])


def build_stream_command(
    *,
    ffmpeg_bin: str,
    input_args: list[str],
    target: str,
    audio_mode: str = "camera",
    pre_filters: list[str] | None = None,
    yt_rtmp_target: str | None = None,
    yt_encoder: str = "copy",
    yt_width: int = 1280,
    yt_height: int = 720,
    yt_bitrate: str = "3000k",
    yt_fps: int = 20,
    yt_preset: str = "veryfast",
    yt_copy_bsf: bool = False,
    ig_rtmp_target: str | None = None,
    ig_encoder: str = "libx264",
    ig_width: int = 720,
    ig_height: int = 1280,
    ig_bitrate: str = "2500k",
    ig_fps: int = 30,
    ig_preset: str = "veryfast",
    ig_rotate: int | str | None = 0,
    replay_buffer_dir: str | None = None,
    replay_segment_time: int = 4,
    replay_segment_wrap: int = 25,
    logo_path: str | None = None,
    logo_x_pct: float = 5.0,
    logo_y_pct: float = 5.0,
    logo_scale_pct: float = 18.0,
    logo_rotate: int | str | None = 0,
    duration: int | None = None,
    dry_run: bool = False,
    loglevel: str = "warning",
    extra_global_args: list[str] | None = None,
) -> list[str]:
    """Build an FFmpeg command targeting YouTube, Instagram, or both simultaneously."""
    target = normalize_target(target)
    base_filters = list(pre_filters or [])
    has_logo = bool(logo_path)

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

    use_yt = target in ("youtube", "both")
    use_ig = target in ("instagram", "both")
    yt_is_copy = yt_encoder == "copy" and not base_filters and not has_logo
    effective_yt_encoder = "libx264" if (yt_encoder == "copy" and not yt_is_copy) else yt_encoder

    # Instagram always requires re-encoding to 9:16 H.264 yuv420p/nv12
    effective_ig_encoder = "h264_qsv" if ig_encoder == "h264_qsv" else "libx264"
    ig_pix_fmt = "nv12" if effective_ig_encoder == "h264_qsv" else "yuv420p"
    ig_chain = build_instagram_letterbox_filters(
        ig_width, ig_height, ig_pix_fmt, rotate=ig_rotate, include_pix_fmt=not has_logo
    )
    ig_filters = base_filters + ig_chain

    yt_pix_fmt = "nv12" if effective_yt_encoder == "h264_qsv" else "yuv420p"
    yt_scale_filters = build_youtube_scale_filters(
        yt_width, yt_height, yt_pix_fmt, include_pix_fmt=not has_logo
    )

    if target == "replay_only":
        if not replay_buffer_dir:
            raise ValueError("El modo 'replay_only' requiere activar el buffer circular (replay_enabled).")
        if yt_is_copy:
            _append_replay_segment_output(
                cmd,
                replay_buffer_dir=replay_buffer_dir,
                audio_mode=audio_mode,
                duration=duration,
                segment_time=replay_segment_time,
                segment_wrap=replay_segment_wrap,
                ffmpeg_bin=ffmpeg_bin,
            )
            return cmd

        replay_filters = base_filters + yt_scale_filters
        if logo_input_idx is not None:
            graph_parts = [f"[0:v]{','.join(replay_filters)}[v_rp_bg]"] if replay_filters else []
            bg_src = "[v_rp_bg]" if replay_filters else "[0:v]"
            graph_parts.extend(
                build_logo_overlay_steps(
                    bg_src, f"[{logo_input_idx}:v]", "[v_rp]",
                    target_width=yt_width, pix_fmt=yt_pix_fmt,
                    logo_x_pct=logo_x_pct, logo_y_pct=logo_y_pct, logo_scale_pct=logo_scale_pct,
                    logo_rotate=logo_rotate,
                    suffix="lg_rp",
                )
            )
            cmd.extend(["-filter_complex", ";".join(graph_parts)])
            _append_replay_segment_output(
                cmd,
                replay_buffer_dir=replay_buffer_dir,
                audio_mode=audio_mode,
                duration=duration,
                segment_time=replay_segment_time,
                segment_wrap=replay_segment_wrap,
                ffmpeg_bin=ffmpeg_bin,
                video_map="[v_rp]",
                video_encoder=effective_yt_encoder,
                video_bitrate=yt_bitrate,
                video_fps=yt_fps,
                video_preset=yt_preset,
            )
            return cmd

        _append_replay_segment_output(
            cmd,
            replay_buffer_dir=replay_buffer_dir,
            audio_mode=audio_mode,
            duration=duration,
            segment_time=replay_segment_time,
            segment_wrap=replay_segment_wrap,
            ffmpeg_bin=ffmpeg_bin,
            video_map="0:v:0",
            video_encoder=effective_yt_encoder,
            video_bitrate=yt_bitrate,
            video_fps=yt_fps,
            video_preset=yt_preset,
            filter_chain=replay_filters,
        )
        return cmd

    if use_yt and use_ig:
        if yt_is_copy:
            # Copy raw video to YouTube while transcoding 9:16 vertical for Instagram
            cmd.extend(["-filter_complex", f"[0:v]{','.join(ig_chain)}[v_ig]"])
            yt_video_map = "0:v:0"
        elif logo_input_idx is not None:
            graph_parts: list[str] = []
            if base_filters:
                graph_parts.append(f"[0:v]{','.join(base_filters)},split=2[v_yt_in][v_ig_in]")
            else:
                graph_parts.append("[0:v]split=2[v_yt_in][v_ig_in]")
            graph_parts.append(f"[v_yt_in]{','.join(yt_scale_filters)}[v_yt_bg]")
            graph_parts.append(f"[v_ig_in]{','.join(ig_chain)}[v_ig_bg]")
            graph_parts.append(f"[{logo_input_idx}:v]split=2[lg_yt_in][lg_ig_in]")
            graph_parts.extend(
                build_logo_overlay_steps(
                    "[v_yt_bg]", "[lg_yt_in]", "[v_yt]",
                    target_width=yt_width, pix_fmt=yt_pix_fmt,
                    logo_x_pct=logo_x_pct, logo_y_pct=logo_y_pct, logo_scale_pct=logo_scale_pct,
                    logo_rotate=logo_rotate,
                    suffix="lg_yt",
                )
            )
            graph_parts.extend(
                build_logo_overlay_steps(
                    "[v_ig_bg]", "[lg_ig_in]", "[v_ig]",
                    target_width=ig_width, pix_fmt=ig_pix_fmt,
                    logo_x_pct=logo_x_pct, logo_y_pct=logo_y_pct, logo_scale_pct=logo_scale_pct,
                    logo_rotate=logo_rotate,
                    suffix="lg_ig",
                )
            )
            cmd.extend(["-filter_complex", ";".join(graph_parts)])
            yt_video_map = "[v_yt]"
        else:
            yt_post = yt_scale_filters
            ig_post = ig_chain
            if base_filters:
                graph = (
                    f"[0:v]{','.join(base_filters)},split=2[v_yt_in][v_ig_in];"
                    f"[v_yt_in]{','.join(yt_post)}[v_yt];"
                    f"[v_ig_in]{','.join(ig_post)}[v_ig]"
                )
            else:
                graph = (
                    f"[0:v]split=2[v_yt_in][v_ig_in];"
                    f"[v_yt_in]{','.join(yt_post)}[v_yt];"
                    f"[v_ig_in]{','.join(ig_post)}[v_ig]"
                )
            cmd.extend(["-filter_complex", graph])
            yt_video_map = "[v_yt]"

        # Output 1: YouTube
        cmd.extend(["-map", yt_video_map])
        if yt_is_copy:
            cmd.extend(["-c:v", "copy"])
            if yt_copy_bsf:
                cmd.extend([
                    "-bsf:v",
                    COPY_SETTS_BSF,
                ])
        else:
            cmd.extend(build_video_encode_args(effective_yt_encoder, yt_bitrate, yt_fps, preset=yt_preset))
        cmd.extend(build_audio_output_args(audio_mode, channels=1 if yt_copy_bsf else 2, reset_pts=not yt_is_copy))
        cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(_build_output_sink(yt_rtmp_target, dry_run, duration))

        # Output 2: Instagram Live (9:16 vertical with black bars)
        cmd.extend(["-map", "[v_ig]"])
        cmd.extend(build_video_encode_args(effective_ig_encoder, ig_bitrate, ig_fps, preset=ig_preset))
        cmd.extend(build_audio_output_args(audio_mode, channels=2, reset_pts=True))
        cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(_build_output_sink(ig_rtmp_target, dry_run, duration))
        _append_replay_segment_output(
            cmd,
            replay_buffer_dir=replay_buffer_dir,
            audio_mode=audio_mode,
            duration=duration,
            segment_time=replay_segment_time,
            segment_wrap=replay_segment_wrap,
            ffmpeg_bin=ffmpeg_bin,
        )
        return cmd

    if use_yt:
        if yt_is_copy:
            cmd.extend(["-map", "0:v:0", "-c:v", "copy"])
            if yt_copy_bsf and supports_bsf_setts(ffmpeg_bin):
                cmd.extend([
                    "-bsf:v",
                    COPY_SETTS_BSF,
                ])
        elif logo_input_idx is not None:
            yt_all_filters = base_filters + yt_scale_filters
            graph_parts = [f"[0:v]{','.join(yt_all_filters)}[v_yt_bg]"]
            graph_parts.extend(
                build_logo_overlay_steps(
                    "[v_yt_bg]", f"[{logo_input_idx}:v]", "[v_yt]",
                    target_width=yt_width, pix_fmt=yt_pix_fmt,
                    logo_x_pct=logo_x_pct, logo_y_pct=logo_y_pct, logo_scale_pct=logo_scale_pct,
                    logo_rotate=logo_rotate,
                    suffix="lg_yt",
                )
            )
            cmd.extend(["-filter_complex", ";".join(graph_parts), "-map", "[v_yt]"])
            cmd.extend(build_video_encode_args(effective_yt_encoder, yt_bitrate, yt_fps, preset=yt_preset))
        else:
            yt_all_filters = base_filters + yt_scale_filters
            cmd.extend(["-map", "0:v:0", "-vf", ",".join(yt_all_filters)])
            cmd.extend(build_video_encode_args(effective_yt_encoder, yt_bitrate, yt_fps, preset=yt_preset))
        cmd.extend(build_audio_output_args(audio_mode, channels=1 if yt_copy_bsf else 2, reset_pts=not yt_is_copy))
        cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(_build_output_sink(yt_rtmp_target, dry_run, duration))
        _append_replay_segment_output(
            cmd,
            replay_buffer_dir=replay_buffer_dir,
            audio_mode=audio_mode,
            duration=duration,
            segment_time=replay_segment_time,
            segment_wrap=replay_segment_wrap,
            ffmpeg_bin=ffmpeg_bin,
        )
        return cmd

    # Single target: Instagram Live
    if logo_input_idx is not None:
        graph_parts = [f"[0:v]{','.join(ig_filters)}[v_ig_bg]"]
        graph_parts.extend(
            build_logo_overlay_steps(
                "[v_ig_bg]", f"[{logo_input_idx}:v]", "[v_ig]",
                target_width=ig_width, pix_fmt=ig_pix_fmt,
                logo_x_pct=logo_x_pct, logo_y_pct=logo_y_pct, logo_scale_pct=logo_scale_pct,
                logo_rotate=logo_rotate,
                suffix="lg_ig",
            )
        )
        cmd.extend(["-filter_complex", ";".join(graph_parts), "-map", "[v_ig]"])
    else:
        cmd.extend(["-map", "0:v:0", "-vf", ",".join(ig_filters)])
    cmd.extend(build_video_encode_args(effective_ig_encoder, ig_bitrate, ig_fps, preset=ig_preset))
    cmd.extend(build_audio_output_args(audio_mode, channels=2, reset_pts=True))
    cmd.extend(["-avoid_negative_ts", "make_zero"])
    cmd.extend(_build_output_sink(ig_rtmp_target, dry_run, duration))
    _append_replay_segment_output(
        cmd,
        replay_buffer_dir=replay_buffer_dir,
        audio_mode=audio_mode,
        duration=duration,
        segment_time=replay_segment_time,
        segment_wrap=replay_segment_wrap,
        ffmpeg_bin=ffmpeg_bin,
    )
    return cmd


def mask_secrets(cmd: list[str], secrets: list[str]) -> str:
    """Format a command line string while redacting stream keys."""
    clean_secrets = [s for s in secrets if s and "xxxx" not in s]
    masked_parts: list[str] = []
    for arg in cmd:
        safe_arg = arg
        for secret in clean_secrets:
            if secret in safe_arg:
                safe_arg = safe_arg.replace(secret, "***")
        masked_parts.append(safe_arg)
    return " ".join(masked_parts)
