"""Independent pose-based gesture detector with per-player ByteTrack state machine."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, Sequence

# COCO 17-keypoint indices used by YOLO Pose
NOSE = 0
LEFT_SHOULDER = 5
RIGHT_SHOULDER = 6
LEFT_ELBOW = 7
RIGHT_ELBOW = 8
LEFT_WRIST = 9
RIGHT_WRIST = 10
LEFT_HIP = 11
RIGHT_HIP = 12


@dataclass
class GestureEvent:
    """Emitted when a tracked player holds the configured arm gesture long enough."""

    cancha_id: str
    track_id: int
    gesture_type: str
    gesture_started_at: float
    confirmed_at: float
    hold_duration: float
    clip_seconds: int
    post_event_seconds: float
    exclude_gesture_hold_from_clip: bool


@dataclass
class PlayerGestureState:
    track_id: int
    state: str = "IDLE"  # IDLE | GESTURE_CANDIDATE | GESTURE_CONFIRMED | COOLDOWN
    candidate_start_ts: float | None = None
    last_seen_ts: float = 0.0
    last_active_ts: float = 0.0
    last_down_ts: float = 0.0
    cooldown_until: float = 0.0
    last_bbox: tuple[float, float, float, float] | None = None
    left_raised: bool = False
    right_raised: bool = False


def _bbox_contains_point(
    bbox: tuple[float, float, float, float],
    x: float,
    y: float,
    pad_frac: float = 0.20,
) -> bool:
    x1, y1, x2, y2 = bbox
    w = max(1.0, x2 - x1)
    h = max(1.0, y2 - y1)
    pad_x = w * pad_frac
    pad_y = h * pad_frac
    return (x1 - pad_x) <= x <= (x2 + pad_x) and (y1 - pad_y) <= y <= (y2 + pad_y)


def _estimate_torso_scale(
    keypoints: Sequence[Sequence[float]],
    bbox: tuple[float, float, float, float],
    conf_thresh: float,
) -> float:
    """Estimate vertical body scale so distant players work as well as near players."""
    bbox_h = max(12.0, float(bbox[3] - bbox[1]))
    shoulder_ys: list[float] = []
    hip_ys: list[float] = []
    for idx in (LEFT_SHOULDER, RIGHT_SHOULDER):
        if idx < len(keypoints) and keypoints[idx][2] >= conf_thresh:
            shoulder_ys.append(float(keypoints[idx][1]))
    for idx in (LEFT_HIP, RIGHT_HIP):
        if idx < len(keypoints) and keypoints[idx][2] >= conf_thresh:
            hip_ys.append(float(keypoints[idx][1]))

    if shoulder_ys and hip_ys:
        torso = (sum(hip_ys) / len(hip_ys)) - (sum(shoulder_ys) / len(shoulder_ys))
        if torso > 6.0:
            return torso
    return max(12.0, bbox_h * 0.35)


def _is_arm_raised(
    keypoints: Sequence[Sequence[float]],
    bbox: tuple[float, float, float, float],
    shoulder_idx: int,
    elbow_idx: int,
    wrist_idx: int,
    conf_thresh: float,
    scale_h: float,
) -> tuple[bool, bool]:
    """Return (arm_raised, keypoints_clearly_visible) for one arm."""
    if max(shoulder_idx, wrist_idx) >= len(keypoints):
        return False, False

    sx, sy, sc = float(keypoints[shoulder_idx][0]), float(keypoints[shoulder_idx][1]), float(keypoints[shoulder_idx][2])
    wx, wy, wc = float(keypoints[wrist_idx][0]), float(keypoints[wrist_idx][1]), float(keypoints[wrist_idx][2])

    if sc < conf_thresh or wc < conf_thresh:
        return False, False

    # Validate keypoints belong to this player's bounding box
    if not _bbox_contains_point(bbox, sx, sy) or not _bbox_contains_point(bbox, wx, wy):
        return False, False

    wrist_margin = max(4.0, 0.08 * scale_h)
    wrist_above = wy < (sy - wrist_margin)

    # Optional elbow sanity check when visible to reject stray low-arm false detections
    if elbow_idx < len(keypoints):
        ex, ey, ec = float(keypoints[elbow_idx][0]), float(keypoints[elbow_idx][1]), float(keypoints[elbow_idx][2])
        if ec >= conf_thresh and _bbox_contains_point(bbox, ex, ey):
            elbow_ok = ey <= (sy + 0.38 * scale_h)
            if not elbow_ok:
                return False, True

    return wrist_above, True


def evaluate_player_pose(
    keypoints: Sequence[Sequence[float]],
    bbox: tuple[float, float, float, float],
    *,
    gesture_type: str = "both_arms",
    conf_thresh: float = 0.35,
) -> tuple[bool, bool, bool, bool]:
    """Evaluate geometric pose rules for a single detected person.

    Returns (gesture_active, left_raised, right_raised, pose_visible).
    """
    scale_h = _estimate_torso_scale(keypoints, bbox, conf_thresh)
    left_up, left_vis = _is_arm_raised(
        keypoints, bbox, LEFT_SHOULDER, LEFT_ELBOW, LEFT_WRIST, conf_thresh, scale_h
    )
    right_up, right_vis = _is_arm_raised(
        keypoints, bbox, RIGHT_SHOULDER, RIGHT_ELBOW, RIGHT_WRIST, conf_thresh, scale_h
    )

    if gesture_type == "one_arm":
        return (left_up or right_up), left_up, right_up, (left_vis or right_vis)

    return (left_up and right_up), left_up, right_up, (left_vis and right_vis)


class GestureDetector:
    """Maintains per-ByteTrack-ID gesture state machines for a single court."""

    def __init__(
        self,
        *,
        cancha_id: str = "A",
        enabled: bool = True,
        gesture_type: str = "both_arms",
        hold_time_seconds: float = 3.0,
        keypoint_confidence_threshold: float = 0.35,
        cooldown_seconds: float = 30.0,
        court_cooldown_seconds: float = 0.0,
        max_visibility_gap_seconds: float = 1.2,
        clip_duration_seconds: int = 20,
        post_event_seconds: float = 0.0,
        exclude_gesture_hold_from_clip: bool = True,
    ) -> None:
        self.cancha_id = cancha_id
        self.enabled = enabled
        self.gesture_type = gesture_type if gesture_type in ("one_arm", "both_arms") else "both_arms"
        self.hold_time_seconds = max(0.2, float(hold_time_seconds))
        self.keypoint_confidence_threshold = max(0.05, min(0.95, float(keypoint_confidence_threshold)))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.court_cooldown_seconds = max(0.0, float(court_cooldown_seconds))
        self.max_visibility_gap_seconds = max(0.2, float(max_visibility_gap_seconds))
        self.clip_duration_seconds = max(5, int(clip_duration_seconds))
        self.post_event_seconds = max(0.0, float(post_event_seconds))
        self.exclude_gesture_hold_from_clip = bool(exclude_gesture_hold_from_clip)

        self.players: dict[int, PlayerGestureState] = {}
        self._last_court_event_ts: float = -1e9
        self.total_confirmed: int = 0
        self.last_confirmed_event: dict | None = None

    def apply_config(self, gst_cfg: dict) -> None:
        """Hot-reload gesture parameters without losing active tracks."""
        if "enabled" in gst_cfg:
            self.enabled = bool(gst_cfg["enabled"])
        if "gesture_type" in gst_cfg and gst_cfg["gesture_type"] in ("one_arm", "both_arms"):
            self.gesture_type = str(gst_cfg["gesture_type"])
        if "hold_time_seconds" in gst_cfg:
            self.hold_time_seconds = max(0.2, float(gst_cfg["hold_time_seconds"]))
        if "keypoint_confidence_threshold" in gst_cfg:
            self.keypoint_confidence_threshold = max(0.05, min(0.95, float(gst_cfg["keypoint_confidence_threshold"])))
        if "cooldown_seconds" in gst_cfg:
            self.cooldown_seconds = max(0.0, float(gst_cfg["cooldown_seconds"]))
        if "court_cooldown_seconds" in gst_cfg:
            self.court_cooldown_seconds = max(0.0, float(gst_cfg["court_cooldown_seconds"]))
        if "max_visibility_gap_seconds" in gst_cfg:
            self.max_visibility_gap_seconds = max(0.2, float(gst_cfg["max_visibility_gap_seconds"]))
        if "clip_duration_seconds" in gst_cfg:
            self.clip_duration_seconds = max(5, int(gst_cfg["clip_duration_seconds"]))
        if "post_event_seconds" in gst_cfg:
            self.post_event_seconds = max(0.0, float(gst_cfg["post_event_seconds"]))
        if "exclude_gesture_hold_from_clip" in gst_cfg:
            self.exclude_gesture_hold_from_clip = bool(gst_cfg["exclude_gesture_hold_from_clip"])

    def _try_reassociate_candidate(
        self,
        new_tid: int,
        new_bbox: tuple[float, float, float, float],
        now_ts: float,
        current_tids: set[int],
    ) -> PlayerGestureState | None:
        """Carry over an active GESTURE_CANDIDATE across brief ByteTrack ID switches."""
        nx = (new_bbox[0] + new_bbox[2]) * 0.5
        ny = (new_bbox[1] + new_bbox[3]) * 0.5
        nh = max(20.0, new_bbox[3] - new_bbox[1])
        max_dist = nh * 0.65

        best_old: PlayerGestureState | None = None
        best_dist = max_dist
        for tid, st in self.players.items():
            if tid == new_tid or tid in current_tids:
                continue
            if st.state != "GESTURE_CANDIDATE" or st.last_bbox is None:
                continue
            if (now_ts - st.last_active_ts) > self.max_visibility_gap_seconds:
                continue
            ox = (st.last_bbox[0] + st.last_bbox[2]) * 0.5
            oy = (st.last_bbox[1] + st.last_bbox[3]) * 0.5
            dist = math.hypot(nx - ox, ny - oy)
            if dist <= best_dist:
                best_dist = dist
                best_old = st

        if best_old is None:
            return None

        migrated = PlayerGestureState(
            track_id=new_tid,
            state="GESTURE_CANDIDATE",
            candidate_start_ts=best_old.candidate_start_ts,
            last_seen_ts=now_ts,
            last_active_ts=best_old.last_active_ts,
            last_bbox=new_bbox,
        )
        best_old.state = "IDLE"
        best_old.candidate_start_ts = None
        self.players[new_tid] = migrated
        return migrated

    def update(
        self,
        detections: Iterable[dict],
        now_ts: float,
    ) -> list[GestureEvent]:
        """Process all tracked persons in the current AI frame and return confirmed GestureEvents.

        Each item in `detections` must contain:
          - track_id: int (from ByteTrack; <0 ignored)
          - bbox: (x1, y1, x2, y2)
          - keypoints: sequence of (x, y, conf)
        """
        if not self.enabled:
            return []

        det_list = list(detections)
        current_tids = {
            int(d.get("track_id", -1))
            for d in det_list
            if int(d.get("track_id", -1)) >= 0
        }
        events: list[GestureEvent] = []
        seen_tids: set[int] = set()

        for det in det_list:
            tid = int(det.get("track_id", -1))
            if tid < 0:
                continue
            bbox = tuple(float(v) for v in det["bbox"])  # type: ignore[misc]
            keypoints = det.get("keypoints")
            if keypoints is None or len(keypoints) == 0:
                continue

            seen_tids.add(tid)
            st = self.players.get(tid)
            if st is None:
                st = self._try_reassociate_candidate(tid, bbox, now_ts, current_tids)
                if st is None:
                    st = PlayerGestureState(track_id=tid)
                    self.players[tid] = st

            st.last_seen_ts = now_ts
            st.last_bbox = bbox

            active, left_up, right_up, pose_visible = evaluate_player_pose(
                keypoints,
                bbox,
                gesture_type=self.gesture_type,
                conf_thresh=self.keypoint_confidence_threshold,
            )
            st.left_raised = left_up
            st.right_raised = right_up

            if st.state == "COOLDOWN":
                if now_ts >= st.cooldown_until:
                    st.state = "IDLE"
                    st.candidate_start_ts = None
                else:
                    continue

            if active:
                st.last_active_ts = now_ts
                if st.state == "IDLE":
                    st.state = "GESTURE_CANDIDATE"
                    st.candidate_start_ts = now_ts
                elif st.state == "GESTURE_CANDIDATE" and st.candidate_start_ts is not None:
                    held = now_ts - st.candidate_start_ts
                    if held >= self.hold_time_seconds:
                        if (now_ts - self._last_court_event_ts) >= self.court_cooldown_seconds:
                            st.state = "GESTURE_CONFIRMED"
                            self._last_court_event_ts = now_ts
                            self.total_confirmed += 1
                            ev = GestureEvent(
                                cancha_id=self.cancha_id,
                                track_id=tid,
                                gesture_type=self.gesture_type,
                                gesture_started_at=st.candidate_start_ts,
                                confirmed_at=now_ts,
                                hold_duration=held,
                                clip_seconds=self.clip_duration_seconds,
                                post_event_seconds=self.post_event_seconds,
                                exclude_gesture_hold_from_clip=self.exclude_gesture_hold_from_clip,
                            )
                            self.last_confirmed_event = {
                                "cancha_id": self.cancha_id,
                                "track_id": tid,
                                "gesture_type": self.gesture_type,
                                "confirmed_at": now_ts,
                                "hold_duration": round(held, 2),
                                "clip_seconds": self.clip_duration_seconds,
                            }
                            events.append(ev)
                        # Transition immediately to COOLDOWN after confirmation
                        st.state = "COOLDOWN"
                        st.cooldown_until = now_ts + self.cooldown_seconds
                        st.candidate_start_ts = None
            else:
                if st.state == "GESTURE_CANDIDATE":
                    if pose_visible:
                        # Clearly visible with arms down -> allow only tiny single-frame jitter (< 0.4s)
                        if (now_ts - st.last_active_ts) > min(0.45, self.max_visibility_gap_seconds):
                            st.state = "IDLE"
                            st.candidate_start_ts = None
                    else:
                        # Occluded / low-confidence keypoints -> preserve candidate up to max_visibility_gap
                        if (now_ts - st.last_active_ts) > self.max_visibility_gap_seconds:
                            st.state = "IDLE"
                            st.candidate_start_ts = None

        # Expire stale tracks not seen in this frame
        stale_tids: list[int] = []
        for tid, st in self.players.items():
            if tid in seen_tids:
                continue
            gap = now_ts - st.last_seen_ts
            if st.state == "GESTURE_CANDIDATE" and (now_ts - st.last_active_ts) > self.max_visibility_gap_seconds:
                st.state = "IDLE"
                st.candidate_start_ts = None
            elif st.state == "COOLDOWN" and now_ts >= st.cooldown_until:
                st.state = "IDLE"
            if gap > max(60.0, self.cooldown_seconds + 10.0):
                stale_tids.append(tid)

        for tid in stale_tids:
            self.players.pop(tid, None)

        return events

    def get_summary(self, now_ts: float | None = None) -> dict:
        states = {}
        players_diag = []
        for tid in sorted(self.players.keys()):
            st = self.players[tid]
            if st.state != "IDLE":
                states[str(tid)] = st.state
            held = 0.0
            if st.state == "GESTURE_CANDIDATE" and st.candidate_start_ts is not None and now_ts is not None:
                held = max(0.0, now_ts - st.candidate_start_ts)
            cd_rem = 0.0
            if st.state == "COOLDOWN" and now_ts is not None:
                cd_rem = max(0.0, st.cooldown_until - now_ts)
            players_diag.append({
                "track_id": tid,
                "state": st.state,
                "left_raised": st.left_raised,
                "right_raised": st.right_raised,
                "held_seconds": round(held, 2),
                "hold_target_seconds": self.hold_time_seconds,
                "cooldown_remaining": round(cd_rem, 1),
            })

        confirmed_recent = False
        if self.last_confirmed_event and now_ts is not None:
            confirmed_recent = (now_ts - float(self.last_confirmed_event["confirmed_at"])) <= 8.0

        return {
            "enabled": self.enabled,
            "gesture_type": self.gesture_type,
            "hold_time_seconds": self.hold_time_seconds,
            "keypoint_confidence_threshold": self.keypoint_confidence_threshold,
            "cooldown_seconds": self.cooldown_seconds,
            "total_confirmed": self.total_confirmed,
            "confirmed_recent": confirmed_recent,
            "last_confirmed": self.last_confirmed_event,
            "active_states": states,
            "players": players_diag,
        }
