"""Independent court occupancy tracker using polygonal ROI and ByteTrack IDs."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Iterable, Sequence
import uuid

import cv2
import numpy as np

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore


def _now_iso(tz_name: str = "America/Argentina/Salta") -> str:
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo(tz_name)).isoformat(timespec="seconds")
        except Exception:
            pass
    return datetime.now(timezone(timedelta(hours=-3))).isoformat(timespec="seconds")


def point_in_polygon(
    px: float,
    py: float,
    polygon_px: np.ndarray,
) -> bool:
    """Return True if point (px, py) lies inside or on the border of polygon_px."""
    if polygon_px is None or len(polygon_px) < 3:
        return True
    return cv2.pointPolygonTest(polygon_px.astype(np.float32), (float(px), float(py)), False) >= 0


def scale_roi_polygon(
    roi_polygon: Sequence[Sequence[float]],
    frame_width: int,
    frame_height: int,
) -> np.ndarray:
    """Convert normalized [0..1] or pixel ROI polygon points to integer pixel ndarray."""
    if not roi_polygon or len(roi_polygon) < 3:
        return np.array(
            [[0, 0], [frame_width - 1, 0], [frame_width - 1, frame_height - 1], [0, frame_height - 1]],
            dtype=np.int32,
        )

    pts = np.array(roi_polygon, dtype=np.float32)
    is_normalized = bool(np.all((pts >= 0.0) & (pts <= 1.0)))
    if is_normalized:
        pts[:, 0] *= float(frame_width)
        pts[:, 1] *= float(frame_height)
    return np.round(pts).astype(np.int32)


@dataclass
class OccupancySession:
    session_id: str
    cancha_id: str
    started_ts: float
    started_iso: str
    ended_ts: float | None = None
    ended_iso: str = ""
    peak_players: int = 0
    unique_track_ids: set[int] = field(default_factory=set)

    @property
    def duration_seconds(self) -> float:
        end = self.ended_ts if self.ended_ts is not None else self.started_ts
        return max(0.0, end - self.started_ts)


class OccupancyTracker:
    """Tracks court occupancy state, sessions, CSV logs, and JSON statistics."""

    def __init__(
        self,
        *,
        cancha_id: str = "A",
        enabled: bool = True,
        roi_polygon: Sequence[Sequence[float]] = ((0.05, 0.05), (0.95, 0.05), (0.95, 0.95), (0.05, 0.95)),
        occupied_threshold_seconds: float = 5.0,
        unoccupied_threshold_seconds: float = 120.0,
        min_players_for_occupied: int = 1,
        sessions_csv: Path | str = Path("data/occupancy_sessions.csv"),
        stats_json: Path | str = Path("data/occupancy_stats.json"),
        timezone_name: str = "America/Argentina/Salta",
    ) -> None:
        self.cancha_id = cancha_id
        self.enabled = enabled
        self.roi_polygon_raw = [list(p) for p in roi_polygon]
        self.occupied_threshold_seconds = max(0.5, float(occupied_threshold_seconds))
        self.unoccupied_threshold_seconds = max(1.0, float(unoccupied_threshold_seconds))
        self.min_players_for_occupied = max(1, int(min_players_for_occupied))
        self.sessions_csv = Path(sessions_csv)
        self.stats_json = Path(stats_json)
        self.timezone_name = timezone_name

        self.state: str = "UNOCCUPIED"  # UNOCCUPIED | PENDING_OCCUPIED | OCCUPIED
        self._presence_start_ts: float | None = None
        self._absence_start_ts: float | None = None
        self.active_session: OccupancySession | None = None
        self.completed_sessions: list[OccupancySession] = []
        self.players_in_roi: int = 0
        self._total_completed_seconds: float = 0.0

    def update(
        self,
        tracked_boxes: Iterable[tuple[int, tuple[float, float, float, float]]],
        frame_width: int,
        frame_height: int,
        now_ts: float,
    ) -> str:
        """Update occupancy state from tracked bounding boxes inside polygonal ROI."""
        if not self.enabled:
            return self.state

        poly_px = scale_roi_polygon(self.roi_polygon_raw, frame_width, frame_height)
        inside_ids: list[int] = []
        for tid, bbox in tracked_boxes:
            x1, y1, x2, y2 = bbox
            # Bottom-center anchor matches player foot position on the court
            anchor_x = (x1 + x2) * 0.5
            anchor_y = y2
            if point_in_polygon(anchor_x, anchor_y, poly_px):
                inside_ids.append(int(tid))

        self.players_in_roi = len(inside_ids)
        has_players = self.players_in_roi >= self.min_players_for_occupied

        if self.state in ("UNOCCUPIED", "PENDING_OCCUPIED"):
            if has_players:
                if self._presence_start_ts is None:
                    self._presence_start_ts = now_ts
                    self.state = "PENDING_OCCUPIED"
                if (now_ts - self._presence_start_ts) >= self.occupied_threshold_seconds:
                    self.state = "OCCUPIED"
                    self._absence_start_ts = None
                    self.active_session = OccupancySession(
                        session_id=uuid.uuid4().hex[:8],
                        cancha_id=self.cancha_id,
                        started_ts=self._presence_start_ts,
                        started_iso=_now_iso(self.timezone_name),
                        peak_players=self.players_in_roi,
                        unique_track_ids={tid for tid in inside_ids if tid >= 0},
                    )
                    self._export_stats(now_ts)
            else:
                self._presence_start_ts = None
                self.state = "UNOCCUPIED"
        elif self.state == "OCCUPIED":
            assert self.active_session is not None
            if has_players:
                self._absence_start_ts = None
                self.active_session.peak_players = max(self.active_session.peak_players, self.players_in_roi)
                self.active_session.unique_track_ids.update(tid for tid in inside_ids if tid >= 0)
            else:
                if self._absence_start_ts is None:
                    self._absence_start_ts = now_ts
                elif (now_ts - self._absence_start_ts) >= self.unoccupied_threshold_seconds:
                    self.close_active_session(end_ts=self._absence_start_ts)

        return self.state

    def close_active_session(self, end_ts: float | None = None) -> OccupancySession | None:
        """Close the active occupancy session, export CSV row and update JSON stats."""
        if self.active_session is None:
            return None
        sess = self.active_session
        sess.ended_ts = end_ts if end_ts is not None else sess.started_ts
        sess.ended_iso = _now_iso(self.timezone_name)
        self.completed_sessions.append(sess)
        self._total_completed_seconds += sess.duration_seconds
        self.active_session = None
        self.state = "UNOCCUPIED"
        self._presence_start_ts = None
        self._absence_start_ts = None

        self._append_session_csv(sess)
        self._export_stats(sess.ended_ts)
        return sess

    def _append_session_csv(self, sess: OccupancySession) -> None:
        self.sessions_csv.parent.mkdir(parents=True, exist_ok=True)
        write_header = not self.sessions_csv.exists()
        with self.sessions_csv.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            if write_header:
                writer.writerow([
                    "session_id",
                    "cancha_id",
                    "started_at",
                    "ended_at",
                    "duration_seconds",
                    "peak_players",
                    "unique_track_ids",
                ])
            writer.writerow([
                sess.session_id,
                sess.cancha_id,
                sess.started_iso,
                sess.ended_iso,
                round(sess.duration_seconds, 2),
                sess.peak_players,
                len(sess.unique_track_ids),
            ])

    def _export_stats(self, now_ts: float) -> None:
        self.stats_json.parent.mkdir(parents=True, exist_ok=True)
        payload = self.get_summary(now_ts)
        self.stats_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def get_summary(self, now_ts: float | None = None) -> dict:
        active_dur = 0.0
        if self.active_session is not None and now_ts is not None:
            active_dur = max(0.0, now_ts - self.active_session.started_ts)
        return {
            "cancha_id": self.cancha_id,
            "enabled": self.enabled,
            "state": self.state,
            "players_in_roi": self.players_in_roi,
            "completed_sessions_count": len(self.completed_sessions),
            "total_occupied_seconds": round(self._total_completed_seconds + active_dur, 2),
            "active_session": (
                {
                    "session_id": self.active_session.session_id,
                    "started_at": self.active_session.started_iso,
                    "duration_seconds": round(active_dur, 2),
                    "peak_players": self.active_session.peak_players,
                }
                if self.active_session is not None
                else None
            ),
        }
