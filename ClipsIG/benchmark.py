"""Measured benchmark tool comparing YOLO Detection vs Pose, NCNN, FPS, and resolutions."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import time
from typing import Any

import cv2
import numpy as np
from ultralytics import YOLO

from config_loader import BASE_DIR, load_yaml_config
from gesture_detector import GestureDetector
from occupancy_tracker import OccupancyTracker
from perf_monitor import PerformanceMonitor
from vision_pipeline import create_bytetrack, extract_pose_detections, update_bytetrack


def run_single_benchmark(
    *,
    video_path: Path,
    model_name: str,
    task: str,
    imgsz: int,
    target_fps: float,
    duration_seconds: float,
    export_ncnn: bool = False,
) -> dict[str, Any]:
    """Run a real measured benchmark on `video_path` without simulated estimates."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {"model": model_name, "error": f"No se pudo abrir {video_path}"}

    load_target = model_name
    try:
        model = YOLO(load_target)
        if export_ncnn:
            ncnn_dir = model.export(format="ncnn", imgsz=imgsz)
            load_target = str(ncnn_dir)
            model = YOLO(load_target)
    except Exception as exc:
        cap.release()
        return {
            "model": model_name,
            "task": task,
            "imgsz": imgsz,
            "target_fps": target_fps,
            "backend": "ncnn" if export_ncnn else "pt",
            "available": False,
            "error": str(exc),
        }

    perf = PerformanceMonitor()
    tracker = create_bytetrack({"lost_track_buffer": 15, "track_activation_threshold": 0.25}, target_fps)
    occupancy = OccupancyTracker(
        cancha_id="BENCH",
        occupied_threshold_seconds=5.0,
        unoccupied_threshold_seconds=120.0,
        sessions_csv=BASE_DIR / "benchmarks" / "_bench_occ.csv",
        stats_json=BASE_DIR / "benchmarks" / "_bench_occ.json",
    )
    gesture = GestureDetector(cancha_id="BENCH", gesture_type="both_arms", hold_time_seconds=3.0)

    # Warmup inference (not included in timed metrics)
    ret, warm_frame = cap.read()
    if ret:
        model.predict(warm_frame, imgsz=imgsz, conf=0.35, classes=[0], verbose=False)
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

    vid_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step_frames = max(1, int(round(vid_fps / max(0.5, target_fps))))
    start_wall = time.monotonic()
    frame_idx = 0
    inferences = 0

    try:
        while (time.monotonic() - start_wall) < duration_seconds:
            ok, frame = cap.read()
            if not ok:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            perf.record_capture_frame(dropped=0)

            if frame_idx % step_frames != 0:
                frame_idx += 1
                continue
            frame_idx += 1

            t0 = time.perf_counter()
            results = model.predict(frame, imgsz=imgsz, conf=0.35, classes=[0], verbose=False)
            t_inf = (time.perf_counter() - t0) * 1000.0

            h, w = frame.shape[:2]
            detections, kpts_list = extract_pose_detections(results[0], max_players=4)
            persons = len(detections)
            tracked = update_bytetrack(tracker, detections) if persons > 0 else detections
            tids = tracked.tracker_id if tracked.tracker_id is not None else np.array([], dtype=int)
            orig_indices = tracked.data.get("orig_idx", []) if tracked.data else []

            occ_in = []
            gst_in = []
            tracked_count = 0
            for i in range(len(tracked)):
                tid = int(tids[i]) if i < len(tids) and tids[i] is not None else -1
                if tid >= 0:
                    tracked_count += 1
                bbox = tuple(float(v) for v in tracked.xyxy[i])
                occ_in.append((tid, bbox))
                if task == "pose" and i < len(orig_indices):
                    src_i = int(orig_indices[i])
                    kpts = kpts_list[src_i] if 0 <= src_i < len(kpts_list) else np.zeros((0, 3))
                    gst_in.append({"track_id": tid, "bbox": bbox, "keypoints": kpts})

            sim_ts = frame_idx / vid_fps
            occupancy.update(occ_in, w, h, sim_ts)
            events = gesture.update(gst_in, sim_ts) if task == "pose" else []
            t_total = (time.perf_counter() - t0) * 1000.0

            perf.record_inference(
                inference_ms=t_inf,
                total_processing_ms=t_total,
                persons_detected=persons,
                players_tracked=tracked_count,
                gestures_confirmed_delta=len(events),
            )
            inferences += 1
    finally:
        cap.release()

    snap = perf.snapshot()
    snap.update({
        "model": model_name,
        "resolved_model": load_target,
        "task": task,
        "backend": "ncnn" if export_ncnn else "pt",
        "imgsz": imgsz,
        "target_fps": target_fps,
        "inferences_run": inferences,
        "available": True,
    })
    return snap


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark real de modelos YOLO Detection/Pose para ClipsIG.")
    parser.add_argument("--video", default="ejemplo.mp4", help="Video de prueba (por defecto ejemplo.mp4)")
    parser.add_argument("--duration", type=float, default=6.0, help="Segundos por escenario")
    parser.add_argument("--quick", action="store_true", help="Ejecuta solo la matriz reducida (pose 11n/26n @ 1 y 2 FPS)")
    parser.add_argument("--try-ncnn", action="store_true", help="Intenta exportar y medir NCNN si está instalado")
    args = parser.parse_args()

    cfg = load_yaml_config()
    video_path = Path(args.video)
    if not video_path.is_absolute():
        video_path = BASE_DIR / video_path
    if not video_path.is_file():
        raise FileNotFoundError(f"No se encontró el video de benchmark: {video_path}")

    if args.quick:
        scenarios = [
            ("yolo26n.pt", "detect", 640, 1.0, False),
            ("yolo26n-pose.pt", "pose", 640, 1.0, False),
            ("yolo11n-pose.pt", "pose", 640, 1.0, False),
            ("yolo11n-pose.pt", "pose", 480, 2.0, False),
        ]
    else:
        scenarios = [
            ("yolo26n.pt", "detect", 640, 1.0, False),
            ("yolo26n-pose.pt", "pose", 640, 1.0, False),
            ("yolo11n-pose.pt", "pose", 640, 1.0, False),
            ("yolo11n-pose.pt", "pose", 640, 2.0, False),
            ("yolo11n-pose.pt", "pose", 640, 5.0, False),
            ("yolo11n-pose.pt", "pose", 480, 2.0, False),
            ("yolo11n-pose.pt", "pose", 320, 2.0, False),
        ]
        if args.try_ncnn:
            scenarios.append(("yolo11n-pose.pt", "pose", 640, 2.0, True))

    results: list[dict[str, Any]] = []
    for model_name, task, imgsz, fps, use_ncnn in scenarios:
        print(f"Midiendo {model_name} ({task}, imgsz={imgsz}, target={fps} FPS, ncnn={use_ncnn})...")
        res = run_single_benchmark(
            video_path=video_path,
            model_name=model_name,
            task=task,
            imgsz=imgsz,
            target_fps=fps,
            duration_seconds=args.duration,
            export_ncnn=use_ncnn,
        )
        results.append(res)
        if res.get("available"):
            print(
                f"  -> inf={res['inference_ms_avg']}ms (p95={res['inference_ms_p95']}ms) | "
                f"total={res['total_processing_ms_avg']}ms | det_avg={res['persons_detected_avg']} | "
                f"CPU 4-core={res['process_cpu_all_cores_pct']}% (1-core={res['process_cpu_1core_pct']}%) | "
                f"RAM={res['process_rss_mb']}MB | Temp={res['rpi_temp_c']}"
            )
        else:
            print(f"  -> No disponible: {res.get('error')}")

    out_dir = BASE_DIR / str(cfg.get("benchmark", {}).get("output_dir", "benchmarks"))
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"benchmark_{stamp}.json"
    json_path.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nResultados guardados en: {json_path}")


if __name__ == "__main__":
    main()
