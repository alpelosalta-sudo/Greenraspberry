"""Real-time runtime instrumentation and Raspberry Pi 5 resource monitor."""

from __future__ import annotations

from collections import deque
from pathlib import Path
import subprocess
import threading
import time

import psutil


def read_rpi_temperature_c() -> float | None:
    """Read SoC temperature in Celsius on Raspberry Pi / Linux, or None if unavailable."""
    thermal_file = Path("/sys/class/thermal/thermal_zone0/temp")
    if thermal_file.is_file():
        try:
            raw = thermal_file.read_text(encoding="utf-8").strip()
            val = float(raw)
            return round(val / 1000.0 if val > 200 else val, 1)
        except (OSError, ValueError):
            pass

    try:
        out = subprocess.check_output(["vcgencmd", "measure_temp"], text=True, timeout=2).strip()
        if "=" in out:
            num = out.split("=", 1)[1].replace("'C", "").strip()
            return round(float(num), 1)
    except Exception:
        pass
    return None


class PerformanceMonitor:
    """Tracks measured capture FPS, AI inference FPS, CPU (per-core & 4-core), RAM, temp, and counters."""

    def __init__(self, window_size: int = 60) -> None:
        self._lock = threading.Lock()
        self._proc = psutil.Process()
        self._cpu_count = max(1, psutil.cpu_count(logical=True) or 4)

        # Prime cpu_percent baselines so subsequent reads are non-blocking
        psutil.cpu_percent(interval=None, percpu=True)
        self._proc.cpu_percent(interval=None)

        self._capture_timestamps: deque[float] = deque(maxlen=window_size)
        self._inference_timestamps: deque[float] = deque(maxlen=window_size)
        self._inference_ms: deque[float] = deque(maxlen=window_size)
        self._processing_ms: deque[float] = deque(maxlen=window_size)

        self.dropped_frames: int = 0
        self.persons_detected_last: int = 0
        self.players_tracked_last: int = 0
        self.persons_detected_samples: list[int] = []
        self.players_tracked_samples: list[int] = []
        self.gestures_confirmed: int = 0
        self.false_positives: int = 0
        self.false_negatives: int = 0

    def record_capture_frame(self, dropped: int = 0, now_ts: float | None = None) -> None:
        ts = now_ts if now_ts is not None else time.monotonic()
        with self._lock:
            self._capture_timestamps.append(ts)
            if dropped > 0:
                self.dropped_frames += dropped

    def record_inference(
        self,
        *,
        inference_ms: float,
        total_processing_ms: float,
        persons_detected: int,
        players_tracked: int,
        gestures_confirmed_delta: int = 0,
        now_ts: float | None = None,
    ) -> None:
        ts = now_ts if now_ts is not None else time.monotonic()
        with self._lock:
            self._inference_timestamps.append(ts)
            self._inference_ms.append(float(inference_ms))
            self._processing_ms.append(float(total_processing_ms))
            self.persons_detected_last = int(persons_detected)
            self.players_tracked_last = int(players_tracked)
            self.persons_detected_samples.append(int(persons_detected))
            self.players_tracked_samples.append(int(players_tracked))
            self.gestures_confirmed += int(gestures_confirmed_delta)

    def record_false_positive(self, count: int = 1) -> None:
        with self._lock:
            self.false_positives += count

    def record_false_negative(self, count: int = 1) -> None:
        with self._lock:
            self.false_negatives += count

    @staticmethod
    def _calc_fps(stamps: deque[float]) -> float:
        if len(stamps) < 2:
            return 0.0
        span = stamps[-1] - stamps[0]
        if span <= 0.0:
            return 0.0
        return round((len(stamps) - 1) / span, 2)

    @staticmethod
    def _percentile(values: list[float], pct: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
        return round(ordered[idx], 2)

    def snapshot(self) -> dict:
        """Return a snapshot of measured runtime metrics."""
        per_core = [round(v, 1) for v in psutil.cpu_percent(interval=None, percpu=True)]
        sys_cpu_total = round(sum(per_core) / max(1, len(per_core)), 1) if per_core else 0.0
        proc_cpu_single_core = round(float(self._proc.cpu_percent(interval=None)), 1)
        proc_cpu_all_cores = round(proc_cpu_single_core / self._cpu_count, 1)

        vm = psutil.virtual_memory()
        proc_rss_mb = round(self._proc.memory_info().rss / (1024 * 1024), 1)
        temp_c = read_rpi_temperature_c()

        with self._lock:
            inf_list = list(self._inference_ms)
            proc_list = list(self._processing_ms)
            det_samples = self.persons_detected_samples
            trk_samples = self.players_tracked_samples

            return {
                "capture_fps": self._calc_fps(self._capture_timestamps),
                "inference_fps": self._calc_fps(self._inference_timestamps),
                "inference_ms_last": round(inf_list[-1], 2) if inf_list else 0.0,
                "inference_ms_avg": round(sum(inf_list) / len(inf_list), 2) if inf_list else 0.0,
                "inference_ms_p95": self._percentile(inf_list, 95),
                "total_processing_ms_last": round(proc_list[-1], 2) if proc_list else 0.0,
                "total_processing_ms_avg": round(sum(proc_list) / len(proc_list), 2) if proc_list else 0.0,
                "cpu_cores_count": self._cpu_count,
                "cpu_per_core_pct": per_core,
                "cpu_system_total_pct": sys_cpu_total,
                "process_cpu_1core_pct": proc_cpu_single_core,
                "process_cpu_all_cores_pct": proc_cpu_all_cores,
                "ram_used_mb": round(vm.used / (1024 * 1024), 1),
                "ram_total_mb": round(vm.total / (1024 * 1024), 1),
                "ram_percent": round(vm.percent, 1),
                "process_rss_mb": proc_rss_mb,
                "rpi_temp_c": temp_c,
                "persons_detected_last": self.persons_detected_last,
                "persons_detected_avg": round(sum(det_samples) / len(det_samples), 2) if det_samples else 0.0,
                "players_tracked_last": self.players_tracked_last,
                "players_tracked_avg": round(sum(trk_samples) / len(trk_samples), 2) if trk_samples else 0.0,
                "gestures_confirmed": self.gestures_confirmed,
                "false_positives": self.false_positives,
                "false_negatives": self.false_negatives,
                "dropped_frames": self.dropped_frames,
            }
