from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import supervision as sv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config_loader import derive_hikvision_substream_url, load_yaml_config, resolve_camera_ai_source  # noqa: E402
from gesture_detector import (  # noqa: E402
    LEFT_ELBOW,
    LEFT_HIP,
    LEFT_SHOULDER,
    LEFT_WRIST,
    RIGHT_ELBOW,
    RIGHT_HIP,
    RIGHT_SHOULDER,
    RIGHT_WRIST,
    GestureDetector,
)
from occupancy_tracker import OccupancyTracker, point_in_polygon, scale_roi_polygon  # noqa: E402
from perf_monitor import PerformanceMonitor  # noqa: E402
from vision_pipeline import create_bytetrack, update_bytetrack  # noqa: E402


def make_person_keypoints(
    *,
    left_up: bool = False,
    right_up: bool = False,
    conf: float = 0.9,
    offset_x: float = 100.0,
) -> list[list[float]]:
    """Build synthetic 17 COCO keypoints inside bbox (offset_x, 50, offset_x+80, 250)."""
    kpts = [[offset_x + 40.0, 120.0, conf] for _ in range(17)]
    kpts[LEFT_SHOULDER] = [offset_x + 25.0, 100.0, conf]
    kpts[RIGHT_SHOULDER] = [offset_x + 55.0, 100.0, conf]
    kpts[LEFT_HIP] = [offset_x + 28.0, 165.0, conf]
    kpts[RIGHT_HIP] = [offset_x + 52.0, 165.0, conf]

    kpts[LEFT_ELBOW] = [offset_x + 20.0, 82.0 if left_up else 125.0, conf]
    kpts[LEFT_WRIST] = [offset_x + 22.0, 60.0 if left_up else 145.0, conf]

    kpts[RIGHT_ELBOW] = [offset_x + 60.0, 82.0 if right_up else 125.0, conf]
    kpts[RIGHT_WRIST] = [offset_x + 58.0, 60.0 if right_up else 145.0, conf]
    return kpts


class AIPipelineTests(unittest.TestCase):
    def test_yaml_config_defaults_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = load_yaml_config(Path(tmpdir) / "new_config.yaml")
        self.assertEqual(cfg["gesture"]["gesture_type"], "both_arms")
        self.assertEqual(cfg["gesture"]["hold_time_seconds"], 3.0)
        self.assertEqual(cfg["gesture"]["clip_duration_seconds"], 20)
        self.assertTrue(cfg["gesture"]["exclude_gesture_hold_from_clip"])
        self.assertEqual(cfg["occupancy"]["occupied_threshold_seconds"], 5.0)
        self.assertEqual(cfg["occupancy"]["unoccupied_threshold_seconds"], 120.0)

    def test_both_arms_3s_hold_confirms_and_enters_cooldown(self) -> None:
        det = GestureDetector(
            cancha_id="A",
            gesture_type="both_arms",
            hold_time_seconds=3.0,
            cooldown_seconds=30.0,
        )
        bbox = (100.0, 50.0, 180.0, 250.0)
        both_up = make_person_keypoints(left_up=True, right_up=True)
        only_one = make_person_keypoints(left_up=True, right_up=False)

        # Raising only one arm must NOT trigger in both_arms mode
        self.assertEqual(det.update([{"track_id": 1, "bbox": bbox, "keypoints": only_one}], 0.0), [])
        self.assertEqual(det.players[1].state, "IDLE")

        # Raising both arms: candidate at t=1.0, still candidate at t=3.5, confirmed at t=4.1
        self.assertEqual(det.update([{"track_id": 1, "bbox": bbox, "keypoints": both_up}], 1.0), [])
        self.assertEqual(det.players[1].state, "GESTURE_CANDIDATE")
        self.assertEqual(det.update([{"track_id": 1, "bbox": bbox, "keypoints": both_up}], 3.5), [])

        events = det.update([{"track_id": 1, "bbox": bbox, "keypoints": both_up}], 4.1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].track_id, 1)
        self.assertEqual(events[0].clip_seconds, 20)
        self.assertGreaterEqual(events[0].hold_duration, 3.0)
        self.assertEqual(det.players[1].state, "COOLDOWN")

        # Inside 30s cooldown -> must NOT re-trigger
        self.assertEqual(det.update([{"track_id": 1, "bbox": bbox, "keypoints": both_up}], 15.0), [])

    def test_short_padel_smash_under_3s_does_not_trigger(self) -> None:
        det = GestureDetector(gesture_type="both_arms", hold_time_seconds=3.0)
        bbox = (100.0, 50.0, 180.0, 250.0)
        both_up = make_person_keypoints(left_up=True, right_up=True)
        arms_down = make_person_keypoints(left_up=False, right_up=False)

        det.update([{"track_id": 7, "bbox": bbox, "keypoints": both_up}], 10.0)
        det.update([{"track_id": 7, "bbox": bbox, "keypoints": both_up}], 11.5)
        det.update([{"track_id": 7, "bbox": bbox, "keypoints": arms_down}], 12.0)
        events = det.update([{"track_id": 7, "bbox": bbox, "keypoints": arms_down}], 12.6)
        self.assertEqual(events, [])
        self.assertEqual(det.players[7].state, "IDLE")

    def test_occlusion_and_bytetrack_id_switch_preserve_candidate(self) -> None:
        det = GestureDetector(
            gesture_type="both_arms",
            hold_time_seconds=3.0,
            max_visibility_gap_seconds=1.2,
        )
        bbox = (100.0, 50.0, 180.0, 250.0)
        both_up = make_person_keypoints(left_up=True, right_up=True)

        det.update([{"track_id": 2, "bbox": bbox, "keypoints": both_up}], 0.0)
        # 0.8s occlusion (no detections), then reappears at t=1.1 (within 1.2s gap) under new ByteTrack ID 9
        det.update([], 0.8)
        det.update([{"track_id": 9, "bbox": (105.0, 52.0, 185.0, 252.0), "keypoints": both_up}], 1.1)
        events = det.update([{"track_id": 9, "bbox": (105.0, 52.0, 185.0, 252.0), "keypoints": both_up}], 3.1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].track_id, 9)

    def test_four_players_tracked_independently(self) -> None:
        det = GestureDetector(gesture_type="both_arms", hold_time_seconds=3.0)
        k_up_1 = make_person_keypoints(left_up=True, right_up=True, offset_x=50.0)
        k_dn_2 = make_person_keypoints(left_up=False, right_up=False, offset_x=180.0)
        k_up_3 = make_person_keypoints(left_up=True, right_up=True, offset_x=310.0)
        k_dn_4 = make_person_keypoints(left_up=False, right_up=False, offset_x=440.0)

        frame_dets = [
            {"track_id": 1, "bbox": (50.0, 50.0, 130.0, 250.0), "keypoints": k_up_1},
            {"track_id": 2, "bbox": (180.0, 50.0, 260.0, 250.0), "keypoints": k_dn_2},
            {"track_id": 3, "bbox": (310.0, 50.0, 390.0, 250.0), "keypoints": k_up_3},
            {"track_id": 4, "bbox": (440.0, 50.0, 520.0, 250.0), "keypoints": k_dn_4},
        ]
        det.update(frame_dets, 0.0)
        events = det.update(frame_dets, 3.2)
        self.assertEqual(sorted(e.track_id for e in events), [1, 3])

    def test_occupancy_tracker_thresholds_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "occ.csv"
            json_path = Path(tmpdir) / "occ.json"
            occ = OccupancyTracker(
                cancha_id="A",
                occupied_threshold_seconds=5.0,
                unoccupied_threshold_seconds=120.0,
                sessions_csv=csv_path,
                stats_json=json_path,
            )
            inside = [(1, (200.0, 100.0, 280.0, 300.0))]
            self.assertEqual(occ.update(inside, 640, 480, 0.0), "PENDING_OCCUPIED")
            self.assertEqual(occ.update(inside, 640, 480, 5.1), "OCCUPIED")
            self.assertEqual(occ.update([], 640, 480, 50.0), "OCCUPIED")
            self.assertEqual(occ.update([], 640, 480, 171.0), "UNOCCUPIED")
            self.assertTrue(csv_path.is_file())
            self.assertTrue(json_path.is_file())
            self.assertEqual(len(occ.completed_sessions), 1)

    def test_bytetrack_preserves_orig_idx_alignment(self) -> None:
        tracker = create_bytetrack({"lost_track_buffer": 10}, 1.0)
        dets = sv.Detections(
            xyxy=np.array([[10.0, 10.0, 50.0, 100.0], [200.0, 20.0, 260.0, 120.0]], dtype=np.float32),
            confidence=np.array([0.9, 0.85], dtype=np.float32),
            class_id=np.array([0, 0], dtype=int),
            data={"orig_idx": np.array([0, 1], dtype=np.int32)},
        )
        tracked = update_bytetrack(tracker, dets)
        self.assertEqual(len(tracked), 2)
        self.assertEqual(len(tracked.data["orig_idx"]), 2)

    def test_perf_monitor_differentiates_1core_and_4core(self) -> None:
        pm = PerformanceMonitor()
        pm.record_capture_frame()
        pm.record_inference(inference_ms=42.5, total_processing_ms=45.0, persons_detected=4, players_tracked=4)
        snap = pm.snapshot()
        self.assertIn("process_cpu_1core_pct", snap)
        self.assertIn("process_cpu_all_cores_pct", snap)
        self.assertEqual(snap["persons_detected_last"], 4)

    def test_roi_polygon_filters_outside_spectators(self) -> None:
        poly = scale_roi_polygon([[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]], 1000, 1000)
        self.assertTrue(point_in_polygon(500, 500, poly))
        self.assertFalse(point_in_polygon(50, 500, poly))

    def test_hikvision_substream_auto_derivation_for_ai(self) -> None:
        main_url = "rtsp://admin:pass123@192.168.1.224:554/Streaming/Channels/101"
        self.assertEqual(
            derive_hikvision_substream_url(main_url),
            "rtsp://admin:pass123@192.168.1.224:554/Streaming/Channels/102",
        )
        self.assertEqual(
            resolve_camera_ai_source({"source_mode": "rtsp", "rtsp_url": main_url, "ai_rtsp_url": ""}),
            "rtsp://admin:pass123@192.168.1.224:554/Streaming/Channels/102",
        )
        self.assertEqual(
            resolve_camera_ai_source({"source_mode": "rtsp", "rtsp_url": main_url, "ai_rtsp_url": main_url}),
            main_url,
        )


if __name__ == "__main__":
    unittest.main()
