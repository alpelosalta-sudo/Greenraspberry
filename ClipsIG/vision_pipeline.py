"""Decoupled video capture, shared YOLO Pose inference, ByteTrack tracking, occupancy, and gesture triggers."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

if sys.platform.startswith("linux"):
    # Cap OpenMP/BLAS pools and disable spin-waiting before importing numpy/cv2/torch/ultralytics
    # so RPi5 desktop/FFmpeg/RTSP threads are not starved by busy-wait loops.
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    os.environ.setdefault("MKL_NUM_THREADS", "2")
    os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")

import cv2
import numpy as np
import supervision as sv
from ultralytics import YOLO

from config_loader import BASE_DIR, load_yaml_config, resolve_camera_ai_source
from gesture_detector import (
    LEFT_ELBOW,
    LEFT_SHOULDER,
    LEFT_WRIST,
    RIGHT_ELBOW,
    RIGHT_SHOULDER,
    RIGHT_WRIST,
    GestureDetector,
    GestureEvent,
)
from occupancy_tracker import OccupancyTracker, point_in_polygon, scale_roi_polygon
from perf_monitor import PerformanceMonitor

COCO_SKELETON = (
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 11), (6, 12), (11, 12),
    (5, 7), (7, 9), (6, 8), (8, 10),
    (11, 13), (13, 15), (12, 14), (14, 16),
)
LEFT_ARM_LINKS = {(5, 7), (7, 9)}
RIGHT_ARM_LINKS = {(6, 8), (8, 10)}


def create_bytetrack(tracking_cfg: dict[str, Any], inference_fps: float):
    """Instantiate ByteTrack cleanly across supervision 0.25-0.31+ / trackers."""
    lost_buf = max(3, int(tracking_cfg.get("lost_track_buffer", 15)))
    act_thresh = float(tracking_cfg.get("track_activation_threshold", 0.25))
    min_iou = float(tracking_cfg.get("minimum_iou_threshold", 0.1))
    min_frames = max(1, int(tracking_cfg.get("minimum_consecutive_frames", 1)))
    high_conf = float(tracking_cfg.get("high_conf_det_threshold", 0.35))
    fps = max(0.1, float(inference_fps))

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
                if sys.platform.startswith("linux"):
                    try:
                        import torch  # type: ignore

                        torch.set_num_threads(max(1, min(2, (os.cpu_count() or 2))))
                        torch.set_num_interop_threads(1)
                    except Exception:
                        pass
                    try:
                        cv2.setNumThreads(2)
                    except Exception:
                        pass
                self.logger.info("Cargando modelo YOLO en memoria: %s", resolved)
                model = YOLO(resolved)
                self.logger.info("Modelo YOLO listo en memoria: %s", resolved)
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
        self.person_conf = float(models_cfg.get("person_confidence", 0.20))
        self.max_players = int(models_cfg.get("max_expected_players", 4))
        self.crop_to_roi = bool(models_cfg.get("crop_to_roi", False))
        self.filter_to_roi = bool(models_cfg.get("filter_to_roi", True))
        self.device = str(models_cfg.get("device", "cpu"))
        self.inference_fps = max(0.1, float(inf_cfg.get("fps", 1.0)))

        self.tracker = create_bytetrack(
            {
                **trk_cfg,
                "track_activation_threshold": min(
                    float(trk_cfg.get("track_activation_threshold", 0.25)),
                    self.person_conf,
                ),
                "high_conf_det_threshold": min(
                    float(trk_cfg.get("high_conf_det_threshold", 0.35)),
                    max(0.20, self.person_conf + 0.05),
                ),
            },
            self.inference_fps,
        )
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
        self._seek_pct_request: float | None = None
        self._frame_lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._latest_frame_seq: int = 0
        self._ann_lock = threading.Lock()
        self._last_annotations: dict[str, Any] = {
            "frame_w": 0,
            "frame_h": 0,
            "persons": [],
            "confirmed_flash_until": 0.0,
        }
        self._capture_thread: threading.Thread | None = None
        self._ai_thread: threading.Thread | None = None
        self._first_inference_logged: bool = False
        self.last_error: str = ""

    def apply_runtime_config(self, global_cfg: dict[str, Any]) -> None:
        """Hot-update AI, gesture, and occupancy settings on the running worker."""
        self.global_cfg = global_cfg
        models_cfg = global_cfg.get("models", {})
        inf_cfg = global_cfg.get("inference", {})
        gst_cfg = global_cfg.get("gesture", {})
        occ_cfg = global_cfg.get("occupancy", {})

        self.pose_model_name = str(models_cfg.get("pose_model", self.pose_model_name))
        self.input_size = int(models_cfg.get("input_size", self.input_size))
        self.person_conf = float(models_cfg.get("person_confidence", self.person_conf))
        self.max_players = int(models_cfg.get("max_expected_players", self.max_players))
        if "crop_to_roi" in models_cfg:
            self.crop_to_roi = bool(models_cfg["crop_to_roi"])
        if "filter_to_roi" in models_cfg:
            self.filter_to_roi = bool(models_cfg["filter_to_roi"])
        self.inference_fps = max(0.1, float(inf_cfg.get("fps", self.inference_fps)))

        self.gesture_detector.apply_config(gst_cfg)
        if "enabled" in occ_cfg:
            self.occupancy.enabled = bool(occ_cfg["enabled"])
        if "occupied_threshold_seconds" in occ_cfg:
            self.occupancy.occupied_threshold_seconds = max(0.5, float(occ_cfg["occupied_threshold_seconds"]))
        if "unoccupied_threshold_seconds" in occ_cfg:
            self.occupancy.unoccupied_threshold_seconds = max(1.0, float(occ_cfg["unoccupied_threshold_seconds"]))

        for cam in global_cfg.get("cameras", []):
            if str(cam.get("cancha_id", "")).strip() == self.cancha_id and cam.get("roi_polygon"):
                self.occupancy.roi_polygon_raw = [list(p) for p in cam["roi_polygon"]]
                break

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

    @staticmethod
    def _mask_url(source: str) -> str:
        if "://" not in source:
            return source
        try:
            parsed = urlsplit(source)
            if parsed.password:
                return source.replace(f":{parsed.password}@", ":***@", 1)
        except ValueError:
            pass
        return source

    def _capture_loop(self) -> None:
        source = resolve_camera_ai_source(self.cam_cfg, BASE_DIR)
        fallback_source = str(self.cam_cfg.get("rtsp_url", "") or "").strip()
        is_local = str(self.cam_cfg.get("source_mode", "local_file")).lower() == "local_file"
        consecutive_open_failures = 0

        if not is_local:
            os.environ.setdefault(
                "OPENCV_FFMPEG_CAPTURE_OPTIONS",
                "rtsp_transport;tcp|stimeout;5000000|fflags;nobuffer|flags;low_delay",
            )

        while not self._stop_event.is_set():
            active_src = source
            if not is_local and fallback_source and source != fallback_source and consecutive_open_failures >= 2:
                active_src = fallback_source

            if not is_local and hasattr(cv2, "CAP_FFMPEG"):
                cap = cv2.VideoCapture(active_src, cv2.CAP_FFMPEG)
            else:
                cap = cv2.VideoCapture(active_src)
            if not cap.isOpened():
                consecutive_open_failures += 1
                self.last_error = f"No se pudo abrir fuente IA: {self._mask_url(active_src)}"
                self.logger.warning("Cancha %s: %s", self.cancha_id, self.last_error)
                if self._stop_event.wait(3.0):
                    break
                continue

            consecutive_open_failures = 0
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass
            if not is_local:
                self.logger.info("Fuente IA conectada Cancha %s: %s", self.cancha_id, self._mask_url(active_src))

            fps = cap.get(cv2.CAP_PROP_FPS)
            frame_interval = (1.0 / fps) if (is_local and fps and 1.0 <= fps <= 120.0) else 0.0
            last_read_ts = time.monotonic()
            last_retrieve_ts = 0.0
            max_capture_width = 1280

            try:
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                while not self._stop_event.is_set():
                    if is_local and self._seek_pct_request is not None and total_frames > 0:
                        target_idx = max(0, min(total_frames - 1, int(total_frames * (self._seek_pct_request / 100.0))))
                        cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
                        self._seek_pct_request = None

                    if is_local:
                        ok, frame = cap.read()
                        if not ok:
                            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            continue
                    else:
                        if not cap.grab():
                            self.perf.record_capture_frame(dropped=1)
                            break
                        now_grab = time.monotonic()
                        retrieve_interval = 1.0 / max(2.0, min(6.0, self.inference_fps * 2.0))
                        if (now_grab - last_retrieve_ts) < retrieve_interval:
                            self.perf.record_capture_frame(dropped=0, now_ts=now_grab)
                            continue
                        ok, frame = cap.retrieve()
                        if not ok or frame is None:
                            self.perf.record_capture_frame(dropped=1)
                            break
                        last_retrieve_ts = now_grab

                    if frame.shape[1] > max_capture_width:
                        new_h = max(2, int(round(frame.shape[0] * (max_capture_width / float(frame.shape[1])))))
                        frame = cv2.resize(frame, (max_capture_width, new_h), interpolation=cv2.INTER_AREA)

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
        h, w = frame.shape[:2]
        infer_img = frame
        off_x, off_y = 0, 0
        if self.crop_to_roi and self.occupancy.enabled:
            poly_px = scale_roi_polygon(self.occupancy.roi_polygon_raw, w, h)
            rx1 = max(0, int(np.min(poly_px[:, 0])))
            ry1 = max(0, int(np.min(poly_px[:, 1])))
            rx2 = min(w, int(np.max(poly_px[:, 0])))
            ry2 = min(h, int(np.max(poly_px[:, 1])))
            if (rx2 - rx1) >= 64 and (ry2 - ry1) >= 64:
                infer_img = frame[ry1:ry2, rx1:rx2]
                off_x, off_y = rx1, ry1

        with model_lock:
            results = model.predict(
                infer_img,
                imgsz=self.input_size,
                conf=self.person_conf,
                classes=[0],
                device=self.device,
                verbose=False,
            )
        t_inf = (time.perf_counter() - t0) * 1000.0

        detections, kpts_list = extract_pose_detections(results[0], max_players=self.max_players)
        if (off_x or off_y) and len(detections) > 0:
            detections.xyxy[:, [0, 2]] += float(off_x)
            detections.xyxy[:, [1, 3]] += float(off_y)
            for kp in kpts_list:
                if len(kp) > 0:
                    valid_mask = (kp[:, 0] > 1.0) | (kp[:, 1] > 1.0)
                    kp[valid_mask, 0] += float(off_x)
                    kp[valid_mask, 1] += float(off_y)
        persons_detected = len(detections)

        tracked = update_bytetrack(self.tracker, detections) if persons_detected > 0 else detections
        tracker_ids = tracked.tracker_id if tracked.tracker_id is not None else np.array([], dtype=int)
        orig_indices = tracked.data.get("orig_idx", []) if tracked.data else []

        occ_inputs: list[tuple[int, tuple[float, float, float, float]]] = []
        gesture_inputs: list[dict[str, Any]] = []
        players_tracked = 0

        poly_px = scale_roi_polygon(self.occupancy.roi_polygon_raw, w, h)
        for i in range(len(tracked)):
            tid = int(tracker_ids[i]) if i < len(tracker_ids) and tracker_ids[i] is not None else -1
            if tid >= 0:
                players_tracked += 1
            bbox = tuple(float(v) for v in tracked.xyxy[i])
            occ_inputs.append((tid, bbox))  # type: ignore[arg-type]

            if self.filter_to_roi:
                foot_x = (bbox[0] + bbox[2]) * 0.5
                foot_y = bbox[3]
                if not point_in_polygon(foot_x, foot_y, poly_px):
                    continue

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
        if not self._first_inference_logged:
            self._first_inference_logged = True
            self.logger.info(
                "Primera inferencia IA completada Cancha %s (%.0f ms, imgsz=%d, personas=%d)",
                self.cancha_id,
                t_inf,
                self.input_size,
                persons_detected,
            )

        # Snapshot annotations for live video & diagnostic overlay
        ann_persons = []
        for item in gesture_inputs:
            tid = int(item["track_id"])
            st = self.gesture_detector.players.get(tid)
            held_s = 0.0
            cd_rem = 0.0
            st_name = "IDLE"
            left_up = False
            right_up = False
            if st is not None:
                st_name = st.state
                left_up = st.left_raised
                right_up = st.right_raised
                if st.state == "GESTURE_CANDIDATE" and st.candidate_start_ts is not None:
                    held_s = max(0.0, ts - st.candidate_start_ts)
                elif st.state == "COOLDOWN":
                    cd_rem = max(0.0, st.cooldown_until - ts)
            kpts_arr = item["keypoints"]
            ann_persons.append({
                "track_id": tid,
                "bbox": item["bbox"],
                "keypoints": kpts_arr.tolist() if hasattr(kpts_arr, "tolist") else kpts_arr,
                "state": st_name,
                "left_raised": left_up,
                "right_raised": right_up,
                "held_seconds": held_s,
                "cooldown_remaining": cd_rem,
            })

        with self._ann_lock:
            flash_until = float(self._last_annotations.get("confirmed_flash_until", 0.0))
            if events:
                flash_until = ts + 5.0
            self._last_annotations = {
                "frame_w": w,
                "frame_h": h,
                "persons": ann_persons,
                "confirmed_flash_until": flash_until,
            }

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
            sleep_for = max(0.15, interval - elapsed) if sys.platform.startswith("linux") else max(0.02, interval - elapsed)
            if self._stop_event.wait(sleep_for):
                break

    def render_annotated_jpeg(self, *, diagnostic: bool = False, max_width: int = 960) -> bytes | None:
        """Render the latest live video frame with boxes, skeletons, IDs, ROI, and gesture diagnostics."""
        with self._frame_lock:
            if self._latest_frame is None:
                return None
            canvas = self._latest_frame.copy()

        with self._ann_lock:
            ann = dict(self._last_annotations)

        orig_h, orig_w = canvas.shape[:2]
        scale = 1.0
        if orig_w > max_width > 0:
            scale = max_width / float(orig_w)
            canvas = cv2.resize(canvas, (max_width, max(2, int(round(orig_h * scale)))), interpolation=cv2.INTER_AREA)

        ch, cw = canvas.shape[:2]
        now_ts = time.monotonic()

        if self.occupancy.enabled:
            poly_px = scale_roi_polygon(self.occupancy.roi_polygon_raw, cw, ch)
            occ_color = (34, 197, 94) if self.occupancy.state == "OCCUPIED" else (245, 158, 11)
            cv2.polylines(canvas, [poly_px], True, (occ_color[2], occ_color[1], occ_color[0]), 2)

        conf_thresh = self.gesture_detector.keypoint_confidence_threshold
        hold_target = self.gesture_detector.hold_time_seconds

        for p in ann.get("persons", []):
            x1, y1, x2, y2 = [v * scale for v in p["bbox"]]
            ix1, iy1, ix2, iy2 = int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))
            tid = int(p["track_id"])
            st_name = p["state"]
            left_up = bool(p["left_raised"])
            right_up = bool(p["right_raised"])

            if st_name == "GESTURE_CANDIDATE":
                box_color = (0, 215, 255)
            elif st_name == "COOLDOWN":
                box_color = (180, 120, 255)
            else:
                box_color = (255, 180, 40)

            cv2.rectangle(canvas, (ix1, iy1), (ix2, iy2), box_color, 2)

            if st_name == "GESTURE_CANDIDATE":
                st_label = f"CAND {p['held_seconds']:.1f}/{hold_target:.1f}s"
            elif st_name == "COOLDOWN":
                st_label = f"COOL {p['cooldown_remaining']:.0f}s"
            else:
                st_label = "IDLE"

            tag = f"#{tid} {st_label}"
            if diagnostic:
                tag += f" L:{'UP' if left_up else 'dn'} R:{'UP' if right_up else 'dn'}"
            lbl_h = 18 if ch < 400 else 22
            font_sz = 0.40 if ch < 400 else 0.48
            cv2.rectangle(canvas, (ix1, max(0, iy1 - lbl_h)), (min(cw, ix1 + max(95, len(tag) * 7)), iy1), box_color, -1)
            cv2.putText(canvas, tag, (ix1 + 3, max(12, iy1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, font_sz, (10, 15, 25), 1, cv2.LINE_AA)

            if diagnostic:
                cv2.circle(canvas, (int(round((x1 + x2) * 0.5)), iy2), 4, (0, 255, 255), -1)

            kpts = p.get("keypoints") or []
            if len(kpts) > 0:
                def _kp_valid_xy(kp_row):
                    return (kp_row[0] > 1.0 or kp_row[1] > 1.0) and kp_row[2] >= 0.05

                for a, b in COCO_SKELETON:
                    if a >= len(kpts) or b >= len(kpts):
                        continue
                    if not _kp_valid_xy(kpts[a]) or not _kp_valid_xy(kpts[b]):
                        continue
                    ax, ay, ac = kpts[a][0] * scale, kpts[a][1] * scale, kpts[a][2]
                    bx, by, bc = kpts[b][0] * scale, kpts[b][1] * scale, kpts[b][2]
                    if ac < conf_thresh or bc < conf_thresh:
                        if diagnostic:
                            cv2.line(canvas, (int(ax), int(ay)), (int(bx), int(by)), (60, 60, 220), 1)
                        continue
                    if (a, b) in LEFT_ARM_LINKS or (b, a) in LEFT_ARM_LINKS:
                        lcolor = (34, 220, 60) if left_up else (0, 165, 255)
                        thick = 2 if left_up else 1
                    elif (a, b) in RIGHT_ARM_LINKS or (b, a) in RIGHT_ARM_LINKS:
                        lcolor = (34, 220, 60) if right_up else (0, 165, 255)
                        thick = 2 if right_up else 1
                    else:
                        lcolor = (220, 200, 80)
                        thick = 1
                    cv2.line(canvas, (int(ax), int(ay)), (int(bx), int(by)), lcolor, thick, cv2.LINE_AA)

                dot_r = 2 if ch < 400 else 3
                for idx, kp in enumerate(kpts):
                    if not _kp_valid_xy(kp) or kp[2] < conf_thresh:
                        continue
                    kx, ky = kp[0] * scale, kp[1] * scale
                    is_arm = idx in (LEFT_SHOULDER, RIGHT_SHOULDER, LEFT_ELBOW, RIGHT_ELBOW, LEFT_WRIST, RIGHT_WRIST)
                    kcolor = (0, 255, 120) if is_arm else (255, 220, 120)
                    cv2.circle(canvas, (int(kx), int(ky)), dot_r + (1 if is_arm else 0), kcolor, -1)

                if diagnostic and len(kpts) > RIGHT_WRIST:
                    for s_idx, w_idx in ((LEFT_SHOULDER, LEFT_WRIST), (RIGHT_SHOULDER, RIGHT_WRIST)):
                        if _kp_valid_xy(kpts[s_idx]) and kpts[s_idx][2] >= conf_thresh:
                            sy = int(round(kpts[s_idx][1] * scale))
                            sx = int(round(kpts[s_idx][0] * scale))
                            cv2.line(canvas, (max(0, sx - 20), sy), (min(cw, sx + 20), sy), (255, 255, 255), 1)
                        if _kp_valid_xy(kpts[w_idx]) and kpts[w_idx][2] >= 0.15:
                            wx = int(round(kpts[w_idx][0] * scale))
                            wy = int(round(kpts[w_idx][1] * scale))
                            cv2.putText(canvas, f"{kpts[w_idx][2]:.2f}", (wx + 3, max(12, wy - 3)), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (255, 255, 255), 1)

        occ_txt = f"Ocupacion: {self.occupancy.state} ({self.occupancy.players_in_roi} ROI)"
        gst_txt = f"Gestos: {'ON' if self.gesture_detector.enabled else 'OFF'} ({self.gesture_detector.gesture_type}) | OK={self.gesture_detector.total_confirmed}"
        cv2.rectangle(canvas, (0, 0), (cw, 28), (15, 23, 42), -1)
        cv2.putText(canvas, f"Cancha {self.cancha_id} | {occ_txt} | {gst_txt}", (10, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (240, 245, 255), 1, cv2.LINE_AA)

        if now_ts <= float(ann.get("confirmed_flash_until", 0.0)):
            cv2.rectangle(canvas, (0, 30), (cw, 66), (22, 163, 74), -1)
            cv2.putText(canvas, "GESTO CONFIRMADO! GUARDANDO CLIP DE 20s...", (16, 54), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)

        ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        return bytes(buf) if ok else None

    def get_status(self) -> dict[str, Any]:
        now_ts = time.monotonic()
        return {
            "cancha_id": self.cancha_id,
            "last_error": self.last_error,
            "gesture": self.gesture_detector.get_summary(now_ts),
            "occupancy": self.occupancy.get_summary(now_ts),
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

    def apply_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            for worker in self.workers.values():
                worker.apply_runtime_config(cfg)

    def seek_video(self, pct: float, cancha_id: str | None = None) -> tuple[bool, str]:
        with self._lock:
            if not self.workers:
                return False, "Iniciá la IA primero."
            worker = self.workers.get(cancha_id) if cancha_id else next(iter(self.workers.values()))
            if worker is None:
                return False, "Cancha no encontrada."
            worker._seek_pct_request = max(0.0, min(99.0, float(pct)))
            return True, f"Saltando al {pct:.0f}% del video..."

    def get_annotated_jpeg(self, cancha_id: str | None = None, *, diagnostic: bool = False) -> bytes | None:
        with self._lock:
            if not self.workers:
                return None
            worker = self.workers.get(cancha_id) if cancha_id else next(iter(self.workers.values()))
        if worker is None:
            return None
        return worker.render_annotated_jpeg(diagnostic=diagnostic)

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": len(self.workers) > 0,
                "courts": {cid: w.get_status() for cid, w in self.workers.items()},
            }
