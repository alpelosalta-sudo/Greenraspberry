"""Decoupled video capture, shared YOLO Pose inference, ByteTrack tracking, occupancy, and gesture triggers."""

from __future__ import annotations

import logging
from pathlib import Path
import threading
import time
from typing import Any, Callable

import cv2
import numpy as np
import supervision as sv
from ultralytics import YOLO

from config_loader import BASE_DIR, load_yaml_config, resolve_camera_ai_source
from gesture_detector import GestureDetector, GestureEvent
from occupancy_tracker import OccupancyTracker
from perf_monitor import PerformanceMonitor


def create_bytetrack(tracking_cfg: dict[str, Any], inference_fps: float):
    """Instantiate ByteTrack cleanly across supervision 0.25-0.31+ / trackers."""
    lost_buf = max(3, int(tracking_cfg.get("lost_track_buffer", 15)))
    act_thresh = float(tracking_cfg.get("track_activation_threshold", 0.25))
    min_iou = float(tracking_cfg.get("minimum_iou_threshold", 0.1))
    min_frames = max(1, int(tracking_cfg.get("minimum_consecutive_frames", 1)))
    high_conf = float(tracking_cfg.get("high_conf_det_threshold", 0.35))
    fps = max(0.5, float(inference_fps))

    if hasattr(sv, "ByteTrack"):
        return sv.ByteTrack(
            track_activation_threshold=act_thresh,
            lost_track_buffer=lost_buf,
            minimum_matching_threshold=max(0.5, 1.0 - min_iou),
            frame_rate=int(round(fps)),
        )

    import trackers  # type: ignore

    return trackers.ByteTrackTracker(
        lost_track_buffer=lost_buf,
        frame_rate=fps,
        track_activation_threshold=act_thresh,
        minimum_consecutive_frames=min_frames,
        minimum_iou_threshold=min_iou,
        high_conf_det_threshold=high_conf,
    )


def update_bytetrack(tracker: Any, detections: sv.Detections) -> sv.Detections:
    """Update ByteTrack across supervision/trackers versions."""
    if hasattr(tracker, "update_with_detections"):
        return tracker.update_with_detections(detections)
    return tracker.update(detections)


class ModelRegistry:
    """Loads each YOLO model once in memory and shares it across multiple courts."""

    def __init__(self, base_dir: Path = BASE_DIR, logger: logging.Logger | None = None) -> None:
        self.base_dir = base_dir
        self.logger = logger or logging.getLogger("clipsig")
        self._lock = threading.Lock()
        self._models: dict[tuple[str, str], tuple[YOLO, threading.Lock]] = {}

    def resolve_model_path(self, model_name: str, backend: str = "auto") -> str:
        """Resolve .pt or NCNN exported model directory if available."""
        raw = (model_name or "yolo11n-pose.pt").strip()
        candidate = Path(raw)
        if not candidate.is_absolute():
            local = self.base_dir / raw
            if local.exists():
                candidate = local

        if backend == "ncnn":
            ncnn_dir = candidate.with_name(candidate.stem + "_ncnn_model")
            if ncnn_dir.is_dir():
                return str(ncnn_dir)
        elif backend == "auto":
            ncnn_dir = candidate.with_name(candidate.stem + "_ncnn_model")
            if ncnn_dir.is_dir():
                try:
                    import ncnn  # type: ignore # noqa: F401
                    return str(ncnn_dir)
                except ImportError:
                    pass
        return str(candidate)

    def get_model(self, model_name: str, backend: str = "auto") -> tuple[YOLO, threading.Lock]:
        resolved = self.resolve_model_path(model_name, backend=backend)
        key = (resolved, backend)
        with self._lock:
            if key not in self._models:
                self.logger.info("Cargando modelo YOLO en memoria: %s", resolved)
                model = YOLO(resolved)
                self._models[key] = (model, threading.Lock())
            return self._models[key]


def extract_pose_detections(result: Any, max_players: int = 4) -> tuple[sv.Detections, list[np.ndarray]]:
    """Extract person boxes and pose keypoints from a single Ultralytics result."""
    boxes = getattr(result, "boxes", None)
    if boxes is None or len(boxes) == 0:
        return sv.Detections.empty(), []

    xyxy = boxes.xyxy.cpu().numpy()
    conf = boxes.conf.cpu().numpy()
    cls = boxes.cls.cpu().numpy().astype(int)

    # Filter class 0 (person)
    person_mask = cls == 0
    if not np.any(person_mask):
        return sv.Detections.empty(), []

    xyxy = xyxy[person_mask]
    conf = conf[person_mask]
    cls = cls[person_mask]

    kpts_obj = getattr(result, "keypoints", None)
    if kpts_obj is not None and kpts_obj.data is not None and len(kpts_obj.data) > 0:
        kpts_all = kpts_obj.data.cpu().numpy()[person_mask]
    else:
        kpts_all = np.zeros((len(xyxy), 0, 3), dtype=np.float32)

    # Keep top-confidence detections up to max_expected_players (with slight margin for tracking)
    cap = max(4, int(max_players) + 2)
    if len(conf) > cap:
        order = np.argsort(-conf)[:cap]
        xyxy = xyxy[order]
        conf = conf[order]
        cls = cls[order]
        kpts_all = kpts_all[order]

    orig_idx = np.arange(len(xyxy), dtype=np.int32)
    detections = sv.Detections(
        xyxy=xyxy,
        confidence=conf,
        class_id=cls,
        data={"orig_idx": orig_idx},
    )
    return detections, [kpts_all[i] for i in range(len(xyxy))]


class CourtAIWorker:
    """Runs decoupled capture + 1/2/5 FPS AI inference, ByteTrack, Occupancy, and GestureDetector for one court."""

    def __init__(
        self,
        *,
        cam_cfg: dict[str, Any],
        global_cfg: dict[str, Any],
        model_registry: ModelRegistry,
        on_gesture_confirmed: Callable[[GestureEvent], None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.cam_cfg = cam_cfg
        self.global_cfg = global_cfg
        self.cancha_id = str(cam_cfg.get("cancha_id", "A")).strip() or "A"
        self.model_registry = model_registry
        self.on_gesture_confirmed = on_gesture_confirmed
        self.logger = logger or logging.getLogger("clipsig")

        models_cfg = global_cfg.get("models", {})
        inf_cfg = global_cfg.get("inference", {})
        trk_cfg = global_cfg.get("tracking", {})
        gst_cfg = global_cfg.get("gesture", {})
        occ_cfg = global_cfg.get("occupancy", {})
        buf_cfg = global_cfg.get("buffer", {})

        self.pose_model_name = str(models_cfg.get("pose_model", "yolo11n-pose.pt"))
        self.backend = str(models_cfg.get("backend", "auto"))
        self.input_size = int(models_cfg.get("input_size", 640))
        self.person_conf = float(models_cfg.get("person_confidence", 0.35))
        self.max_players = int(models_cfg.get("max_expected_players", 4))
        self.device = str(models_cfg.get("device", "cpu"))
        self.inference_fps = max(0.5, float(inf_cfg.get("fps", 1.0)))

        self.tracker = create_bytetrack(trk_cfg, self.inference_fps)
        self.gesture_detector = GestureDetector(
            cancha_id=self.cancha_id,
            enabled=bool(gst_cfg.get("enabled", True)),
            gesture_type=str(gst_cfg.get("gesture_type", "both_arms")),
            hold_time_seconds=float(gst_cfg.get("hold_time_seconds", 3.0)),
            keypoint_confidence_threshold=float(gst_cfg.get("keypoint_confidence_threshold", 0.35)),
            cooldown_seconds=float(gst_cfg.get("cooldown_seconds", 30.0)),
            court_cooldown_seconds=float(gst_cfg.get("court_cooldown_seconds", 0.0)),
            max_visibility_gap_seconds=float(gst_cfg.get("max_visibility_gap_seconds", 1.2)),
            clip_duration_seconds=int(gst_cfg.get("clip_duration_seconds", 20)),
            post_event_seconds=float(gst_cfg.get("post_event_seconds", 0.0)),
            exclude_gesture_hold_from_clip=bool(gst_cfg.get("exclude_gesture_hold_from_clip", True)),
        )

        tz_name = str(buf_cfg.get("timezone", "America/Argentina/Salta"))
        csv_rel = Path(str(occ_cfg.get("sessions_csv", "data/occupancy_sessions.csv")))
        json_rel = Path(str(occ_cfg.get("stats_json", "data/occupancy_stats.json")))
        if not csv_rel.is_absolute():
            csv_rel = BASE_DIR / csv_rel.with_name(f"{csv_rel.stem}_{self.cancha_id}{csv_rel.suffix}")
        if not json_rel.is_absolute():
            json_rel = BASE_DIR / json_rel.with_name(f"{json_rel.stem}_{self.cancha_id}{json_rel.suffix}")

        self.occupancy = OccupancyTracker(
            cancha_id=self.cancha_id,
            enabled=bool(occ_cfg.get("enabled", True)),
            roi_polygon=cam_cfg.get("roi_polygon", [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]]),
            occupied_threshold_seconds=float(occ_cfg.get("occupied_threshold_seconds", 5.0)),
            unoccupied_threshold_seconds=float(occ_cfg.get("unoccupied_threshold_seconds", 120.0)),
            min_players_for_occupied=int(occ_cfg.get("min_players_for_occupied", 1)),
            sessions_csv=csv_rel,
            stats_json=json_rel,
            timezone_name=tz_name,
        )
        self.perf = PerformanceMonitor()

        self._stop_event = threading.Event()
        self._frame_lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._latest_frame_seq: int = 0
        self._capture_thread: threading.Thread | None = None
        self._ai_thread: threading.Thread | None = None
        self.last_error: str = ""

    def start(self) -> None:
        if self._ai_thread and self._ai_thread.is_alive():
            return
        self._stop_event.clear()
        self.last_error = ""
        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._ai_thread = threading.Thread(target=self._ai_loop, daemon=True)
        self._capture_thread.start()
        self._ai_thread.start()
        self.logger.info(
            "IA iniciada para Cancha %s (modelo=%s, %.1f FPS IA).",
            self.cancha_id,
            self.pose_model_name,
            self.inference_fps,
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self._capture_thread and self._capture_thread.is_alive():
            self._capture_thread.join(timeout=3)
        if self._ai_thread and self._ai_thread.is_alive():
            self._ai_thread.join(timeout=3)
        self.occupancy.close_active_session(end_ts=time.monotonic())

    def _capture_loop(self) -> None:
        source = resolve_camera_ai_source(self.cam_cfg, BASE_DIR)
        is_local = str(self.cam_cfg.get("source_mode", "local_file")).lower() == "local_file"

        while not self._stop_event.is_set():
            cap = cv2.VideoCapture(source)
            if not cap.isOpened():
                self.last_error = f"No se pudo abrir fuente IA: {source}"
                self.logger.warning("Cancha %s: %s", self.cancha_id, self.last_error)
                if self._stop_event.wait(3.0):
                    break
                continue

            fps = cap.get(cv2.CAP_PROP_FPS)
            frame_interval = (1.0 / fps) if (is_local and fps and 1.0 <= fps <= 120.0) else 0.0
            last_read_ts = time.monotonic()

            try:
                while not self._stop_event.is_set():
                    ok, frame = cap.read()
                    if not ok:
                        if is_local:
                            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            continue
                        self.perf.record_capture_frame(dropped=1)
                        break

                    now = time.monotonic()
                    with self._frame_lock:
                        self._latest_frame = frame
                        self._latest_frame_seq += 1
                    self.perf.record_capture_frame(dropped=0, now_ts=now)

                    if frame_interval > 0.0:
                        elapsed = time.monotonic() - last_read_ts
                        sleep_for = frame_interval - elapsed
                        if sleep_for > 0.002:
                            time.sleep(sleep_for)
                        last_read_ts = time.monotonic()
            finally:
                cap.release()

            if self._stop_event.wait(1.0):
                break

    def process_frame(self, frame: np.ndarray, now_ts: float | None = None) -> list[GestureEvent]:
        """Run one full AI cycle (single YOLO Pose inference -> ByteTrack -> Occupancy -> GestureDetector)."""
        ts = now_ts if now_ts is not None else time.monotonic()
        t0 = time.perf_counter()

        model, model_lock = self.model_registry.get_model(self.pose_model_name, backend=self.backend)
        with model_lock:
            results = model.predict(
                frame,
                imgsz=self.input_size,
                conf=self.person_conf,
                classes=[0],
                device=self.device,
                verbose=False,
            )
        t_inf = (time.perf_counter() - t0) * 1000.0

        h, w = frame.shape[:2]
        detections, kpts_list = extract_pose_detections(results[0], max_players=self.max_players)
        persons_detected = len(detections)

        tracked = update_bytetrack(self.tracker, detections) if persons_detected > 0 else detections
        tracker_ids = tracked.tracker_id if tracked.tracker_id is not None else np.array([], dtype=int)
        orig_indices = tracked.data.get("orig_idx", []) if tracked.data else []

        occ_inputs: list[tuple[int, tuple[float, float, float, float]]] = []
        gesture_inputs: list[dict[str, Any]] = []
        players_tracked = 0

        for i in range(len(tracked)):
            tid = int(tracker_ids[i]) if i < len(tracker_ids) and tracker_ids[i] is not None else -1
            if tid >= 0:
                players_tracked += 1
            bbox = tuple(float(v) for v in tracked.xyxy[i])
            occ_inputs.append((tid, bbox))  # type: ignore[arg-type]

            if i < len(orig_indices):
                src_idx = int(orig_indices[i])
                kpts = kpts_list[src_idx] if 0 <= src_idx < len(kpts_list) else np.zeros((0, 3))
            else:
                kpts = np.zeros((0, 3))

            gesture_inputs.append({
                "track_id": tid,
                "bbox": bbox,
                "keypoints": kpts,
            })

        self.occupancy.update(occ_inputs, w, h, ts)
        events = self.gesture_detector.update(gesture_inputs, ts)
        t_total = (time.perf_counter() - t0) * 1000.0

        self.perf.record_inference(
            inference_ms=t_inf,
            total_processing_ms=t_total,
            persons_detected=persons_detected,
            players_tracked=players_tracked,
            gestures_confirmed_delta=len(events),
            now_ts=ts,
        )

        for ev in events:
            self.logger.info(
                "Gesto confirmado Cancha %s (track_id=%d, tipo=%s, sostenido=%.1fs) -> guardando %ds previos",
                ev.cancha_id,
                ev.track_id,
                ev.gesture_type,
                ev.hold_duration,
                ev.clip_seconds,
            )
            if self.on_gesture_confirmed is not None:
                self.on_gesture_confirmed(ev)

        return events

    def _ai_loop(self) -> None:
        interval = 1.0 / self.inference_fps
        last_processed_seq = -1

        while not self._stop_event.is_set():
            cycle_start = time.monotonic()
            frame = None
            with self._frame_lock:
                if self._latest_frame is not None and self._latest_frame_seq != last_processed_seq:
                    frame = self._latest_frame.copy()
                    last_processed_seq = self._latest_frame_seq

            if frame is not None:
                try:
                    self.process_frame(frame, now_ts=cycle_start)
                except Exception as exc:
                    self.last_error = str(exc)
                    self.logger.exception("Error en inferencia IA Cancha %s: %s", self.cancha_id, exc)

            elapsed = time.monotonic() - cycle_start
            sleep_for = max(0.02, interval - elapsed)
            if self._stop_event.wait(sleep_for):
                break

    def get_status(self) -> dict[str, Any]:
        return {
            "cancha_id": self.cancha_id,
            "last_error": self.last_error,
            "gesture": self.gesture_detector.get_summary(),
            "occupancy": self.occupancy.get_summary(time.monotonic()),
            "perf": self.perf.snapshot(),
        }


class VisionPipelineManager:
    """Coordinates one or multiple CourtAIWorkers sharing a single ModelRegistry in memory."""

    def __init__(
        self,
        *,
        on_gesture_confirmed: Callable[[GestureEvent], None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.logger = logger or logging.getLogger("clipsig")
        self.on_gesture_confirmed = on_gesture_confirmed
        self.model_registry = ModelRegistry(BASE_DIR, logger=self.logger)
        self.workers: dict[str, CourtAIWorker] = {}
        self._lock = threading.Lock()

    def start(self, yaml_path: Path | str | None = None) -> tuple[bool, str]:
        cfg = load_yaml_config(yaml_path)
        cameras = [c for c in cfg.get("cameras", []) if c.get("enabled", True)]
        if not cameras:
            return False, "No hay cámaras habilitadas en config.yaml."

        arch_mode = str(cfg.get("architecture", {}).get("mode", "single_court")).lower()
        if arch_mode == "single_court":
            cameras = cameras[:1]

        with self._lock:
            self.stop_locked()
            for cam in cameras:
                cancha_id = str(cam.get("cancha_id", "A")).strip() or "A"
                worker = CourtAIWorker(
                    cam_cfg=cam,
                    global_cfg=cfg,
                    model_registry=self.model_registry,
                    on_gesture_confirmed=self.on_gesture_confirmed,
                    logger=self.logger,
                )
                worker.start()
                self.workers[cancha_id] = worker
        return True, f"Pipeline IA activo ({len(self.workers)} cancha/s)."

    def stop_locked(self) -> None:
        for worker in self.workers.values():
            worker.stop()
        self.workers.clear()

    def stop(self) -> None:
        with self._lock:
            self.stop_locked()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": len(self.workers) > 0,
                "courts": {cid: w.get_status() for cid, w in self.workers.items()},
            }
