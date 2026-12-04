"""Shared FFmpeg command and filter builders for YouTube and Instagram Live."""

from __future__ import annotations

DEFAULT_YOUTUBE_RTMP_URL = "rtmp://a.rtmp.youtube.com/live2"
DEFAULT_INSTAGRAM_RTMPS_URL = "rtmps://live-upload.instagram.com:443/rtmp"
VALID_TARGETS = ("youtube", "instagram", "both")


def normalize_target(target: str | None) -> str:
    """Validate and normalize the stream destination."""
    value = (target or "youtube").strip().lower()
    if value not in VALID_TARGETS:
        raise ValueError(f"Destino inválido '{target}'. Usá: {', '.join(VALID_TARGETS)}.")
    return value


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
) -> list[str]:
    """Build 9:16 vertical letterbox filters preserving the full source video with black bars."""
    return [
        f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
        "setsar=1",
        f"format={pix_fmt}",
    ]


def build_youtube_scale_filters(
    width: int,
    height: int,
    pix_fmt: str = "yuv420p",
) -> list[str]:
    """Build YouTube scaling/padding filters for any source aspect ratio."""
    filters: list[str] = []
    if width > 0 and height > 0:
        filters.extend([
            f"scale={width}:{height}:force_original_aspect_ratio=decrease",
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
            "setsar=1",
        ])
    elif width > 0:
        filters.append(f"scale={width}:-2:flags=fast_bilinear")
    filters.append(f"format={pix_fmt}")
    return filters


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
        args = ["-c:v", "h264_qsv", "-preset", "veryfast"]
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
) -> list[str]:
    """Build AAC audio mapping and encoding flags for a single output."""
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


def _build_output_sink(rtmp_target: str | None, dry_run: bool, duration: int | None) -> list[str]:
    args: list[str] = []
    if duration is not None:
        args.extend(["-t", str(duration)])
    if dry_run or not rtmp_target:
        args.extend(["-f", "null", "-"])
    else:
        args.extend(["-f", "flv", rtmp_target])
    return args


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
    duration: int | None = None,
    dry_run: bool = False,
    loglevel: str = "warning",
    extra_global_args: list[str] | None = None,
) -> list[str]:
    """Build an FFmpeg command targeting YouTube, Instagram, or both simultaneously."""
    target = normalize_target(target)
    base_filters = list(pre_filters or [])

    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", loglevel]
    if extra_global_args:
        cmd.extend(extra_global_args)
    cmd.extend(input_args)

    if audio_mode == "silence":
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])

    use_yt = target in ("youtube", "both")
    use_ig = target in ("instagram", "both")
    yt_is_copy = yt_encoder == "copy" and not base_filters

    # Instagram always requires re-encoding to 9:16 H.264 yuv420p/nv12
    effective_ig_encoder = "h264_qsv" if ig_encoder == "h264_qsv" else "libx264"
    ig_pix_fmt = "nv12" if effective_ig_encoder == "h264_qsv" else "yuv420p"
    ig_filters = base_filters + build_instagram_letterbox_filters(ig_width, ig_height, ig_pix_fmt)

    yt_pix_fmt = "nv12" if yt_encoder == "h264_qsv" else "yuv420p"
    yt_scale_filters = build_youtube_scale_filters(yt_width, yt_height, yt_pix_fmt)

    if use_yt and use_ig:
        if yt_is_copy:
            # Copy raw video to YouTube while transcoding 9:16 vertical for Instagram
            ig_chain = build_instagram_letterbox_filters(ig_width, ig_height, ig_pix_fmt)
            cmd.extend(["-filter_complex", f"[0:v]{','.join(ig_chain)}[v_ig]"])
            yt_video_map = "0:v:0"
        else:
            yt_post = yt_scale_filters
            ig_post = build_instagram_letterbox_filters(ig_width, ig_height, ig_pix_fmt)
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
                    r"setts=pts=if(eq(PTS\,NOPTS)\,0\,PTS):dts=if(eq(DTS\,NOPTS)\,0\,DTS)",
                ])
        else:
            cmd.extend(build_video_encode_args(yt_encoder, yt_bitrate, yt_fps, preset=yt_preset))
        cmd.extend(build_audio_output_args(audio_mode, channels=1 if yt_copy_bsf else 2))
        cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(_build_output_sink(yt_rtmp_target, dry_run, duration))

        # Output 2: Instagram Live (9:16 vertical with black bars)
        cmd.extend(["-map", "[v_ig]"])
        cmd.extend(build_video_encode_args(effective_ig_encoder, ig_bitrate, ig_fps, preset=ig_preset))
        cmd.extend(build_audio_output_args(audio_mode, channels=2))
        cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(_build_output_sink(ig_rtmp_target, dry_run, duration))
        return cmd

    if use_yt:
        cmd.extend(["-map", "0:v:0"])
        if yt_is_copy:
            cmd.extend(["-c:v", "copy"])
            if yt_copy_bsf:
                cmd.extend([
                    "-bsf:v",
                    r"setts=pts=if(eq(PTS\,NOPTS)\,0\,PTS):dts=if(eq(DTS\,NOPTS)\,0\,DTS)",
                ])
        else:
            yt_all_filters = base_filters + yt_scale_filters
            cmd.extend(["-vf", ",".join(yt_all_filters)])
            cmd.extend(build_video_encode_args(yt_encoder, yt_bitrate, yt_fps, preset=yt_preset))
        cmd.extend(build_audio_output_args(audio_mode, channels=1 if yt_copy_bsf else 2))
        cmd.extend(["-avoid_negative_ts", "make_zero"])
        cmd.extend(_build_output_sink(yt_rtmp_target, dry_run, duration))
        return cmd

    # Single target: Instagram Live
    cmd.extend(["-map", "0:v:0", "-vf", ",".join(ig_filters)])
    cmd.extend(build_video_encode_args(effective_ig_encoder, ig_bitrate, ig_fps, preset=ig_preset))
    cmd.extend(build_audio_output_args(audio_mode, channels=2))
    cmd.extend(["-avoid_negative_ts", "make_zero"])
    cmd.extend(_build_output_sink(ig_rtmp_target, dry_run, duration))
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
