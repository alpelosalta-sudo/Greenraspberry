"""YAML configuration loader and validator for ClipsIG AI pipeline."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any
import yaml

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_YAML_PATH = BASE_DIR / "config.yaml"

YAML_DEFAULTS: dict[str, Any] = {
    "models": {
        "detection_model": "yolo26n.pt",
        "pose_model": "yolo11n-pose.pt",
        "backend": "auto",
        "input_size": 640,
        "person_confidence": 0.20,
        "max_expected_players": 4,
        "crop_to_roi": False,
        "filter_to_roi": True,
        "device": "cpu",
    },
    "inference": {
        "fps": 1.0,
    },
    "tracking": {
        "tracker": "bytetrack",
        "track_activation_threshold": 0.25,
        "lost_track_buffer": 15,
        "minimum_consecutive_frames": 1,
        "minimum_iou_threshold": 0.1,
        "high_conf_det_threshold": 0.35,
    },
    "gesture": {
        "enabled": True,
        "gesture_type": "both_arms",
        "hold_time_seconds": 3.0,
        "keypoint_confidence_threshold": 0.25,
        "cooldown_seconds": 30.0,
        "court_cooldown_seconds": 0.0,
        "max_visibility_gap_seconds": 1.2,
        "clip_duration_seconds": 20,
        "post_event_seconds": 0.0,
        "exclude_gesture_hold_from_clip": True,
    },
    "occupancy": {
        "enabled": True,
        "occupied_threshold_seconds": 5.0,
        "unoccupied_threshold_seconds": 120.0,
        "min_players_for_occupied": 1,
        "sessions_csv": "data/occupancy_sessions.csv",
        "stats_json": "data/occupancy_stats.json",
    },
    "buffer": {
        "duration_seconds": 120,
        "segment_time_seconds": 4,
        "buffer_dir": "",
        "local_clips_retention_days": 3,
        "timezone": "America/Argentina/Salta",
    },
    "drive": {
        "enabled": True,
        "share_public": True,
        "rclone_path": "rclone",
        "remote": "Pruebagreen",
        "folder": "Videos Padel",
    },
    "benchmark": {
        "enabled": True,
        "log_interval_seconds": 10.0,
        "output_dir": "benchmarks",
    },
    "architecture": {
        "mode": "single_court",
        "share_model_in_memory": True,
    },
    "cameras": [
        {
            "cancha_id": "A",
            "name": "Cancha 1 – Pádel",
            "enabled": True,
            "source_mode": "local_file",
            "local_video_path": "ejemplo.mp4",
            "rtsp_url": "",
            "ai_rtsp_url": "",
            "audio_mode": "camera",
            "roi_polygon": [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]],
            "gpio_button_enabled": False,
            "gpio_button_pin": 17,
        }
    ],
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


def load_yaml_config(path: Path | str | None = None) -> dict[str, Any]:
    """Load config.yaml merged with safe defaults."""
    target = Path(path) if path else DEFAULT_YAML_PATH
    if not target.is_file():
        save_yaml_config(YAML_DEFAULTS, target)
        return deepcopy(YAML_DEFAULTS)

    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"El archivo {target} debe contener un objeto YAML válido.")
    return _deep_merge(YAML_DEFAULTS, raw)


def save_yaml_config(cfg: dict[str, Any], path: Path | str | None = None) -> None:
    """Persist YAML configuration cleanly."""
    target = Path(path) if path else DEFAULT_YAML_PATH
    target.write_text(
        yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def derive_hikvision_substream_url(rtsp_url: str) -> str:
    """Map Hikvision main stream '/Streaming/Channels/X01' to lightweight substream 'X02'."""
    cleaned = (rtsp_url or "").strip()
    if not cleaned:
        return ""
    import re
    return re.sub(
        r"(/Streaming/Channels/\d+)01(\b|[/?#])",
        r"\g<1>02\2",
        cleaned,
        count=1,
        flags=re.IGNORECASE,
    )


def resolve_camera_ai_source(cam_cfg: dict[str, Any], base_dir: Path = BASE_DIR) -> str:
    """Return the video path or RTSP URL to use for AI inference on a court."""
    mode = str(cam_cfg.get("source_mode", "local_file")).strip().lower()
    if mode == "rtsp":
        ai_rtsp = str(cam_cfg.get("ai_rtsp_url", "") or "").strip()
        if ai_rtsp:
            return ai_rtsp
        main_rtsp = str(cam_cfg.get("rtsp_url", "") or "").strip()
        if bool(cam_cfg.get("prefer_substream_for_ai", True)):
            return derive_hikvision_substream_url(main_rtsp)
        return main_rtsp

    local_raw = str(cam_cfg.get("local_video_path", "ejemplo.mp4") or "ejemplo.mp4").strip()
    candidate = Path(local_raw)
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return str(candidate)
