from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from replay_manager import (  # noqa: E402
    ReplayManager,
    build_clip_relative_path,
    build_gdrive_target_path,
    now_local,
    resolve_press_seconds_map,
    sanitize_cancha_id,
)
from stream_common import build_logo_overlay_steps, build_replay_command, build_scale_filters  # noqa: E402
from streamer import CaptureManager, build_ffmpeg_command  # noqa: E402


class ClipsIGContractTests(unittest.TestCase):
    def test_naming_convention_matches_portal_contract(self) -> None:
        tz_salta = timezone(timedelta(hours=-3))
        dt = datetime(2026, 12, 9, 20, 14, 33, tzinfo=tz_salta)
        rel = build_clip_relative_path("A", dt)
        self.assertEqual(rel.as_posix(), "A/2026-12-09/A_2026-12-09_20-14-33.mp4")

        drive_path = build_gdrive_target_path(
            {"gdrive_remote": "gdrive", "gdrive_folder": "Videos Padel"},
            rel,
        )
        self.assertEqual(drive_path, "gdrive:Videos Padel/A/2026-12-09/A_2026-12-09_20-14-33.mp4")

    def test_unique_clip_allocation_avoids_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            mgr = ReplayManager(
                buffer_dir=root / "buf",
                clips_dir=root / "clips",
                config_loader=lambda: {"cancha_id": "A"},
            )
            dt = datetime(2026, 12, 9, 20, 14, 33)
            rel1, full1, _ = mgr._allocate_unique_clip_path("A", dt)
            full1.parent.mkdir(parents=True, exist_ok=True)
            full1.write_bytes(b"test")
            rel2, full2, _ = mgr._allocate_unique_clip_path("A", dt)
            self.assertEqual(rel1.as_posix(), "A/2026-12-09/A_2026-12-09_20-14-33.mp4")
            self.assertEqual(rel2.as_posix(), "A/2026-12-09/A_2026-12-09_20-14-34.mp4")
            self.assertNotEqual(full1, full2)

    def test_now_local_salta_offset(self) -> None:
        dt = now_local("America/Argentina/Salta")
        self.assertEqual(dt.utcoffset(), timedelta(hours=-3))

    def test_sanitize_cancha_id(self) -> None:
        self.assertEqual(sanitize_cancha_id(" Cancha 1 / A "), "Cancha1A")
        self.assertEqual(sanitize_cancha_id("B"), "B")
        self.assertEqual(sanitize_cancha_id("   "), "A")

    def test_multipress_defaults_and_overrides(self) -> None:
        self.assertEqual(resolve_press_seconds_map({}), {1: 20, 2: 40, 3: 60})
        self.assertEqual(
            resolve_press_seconds_map({"replay_1x_seconds": 15, "replay_2x_seconds": 30, "replay_3x_seconds": 45}),
            {1: 15, 2: 30, 3: 45},
        )

    def test_replay_ffmpeg_command_no_rtmp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cmd = build_replay_command(
                ffmpeg_bin="ffmpeg",
                input_args=["-stream_loop", "-1", "-re", "-i", "ejemplo.mp4"],
                replay_buffer_dir=tmpdir,
                audio_mode="camera",
                replay_segment_time=4,
                replay_segment_wrap=25,
            )
            joined = " ".join(cmd)
            self.assertIn("-c:v copy", joined)
            self.assertIn("-f segment", joined)
            self.assertIn("-segment_wrap 25", joined)
            self.assertNotIn("rtmp://", joined)
            self.assertNotIn("rtmps://", joined)

    def test_streamer_build_ffmpeg_command_local_ejemplo(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cmd = build_ffmpeg_command(
                {
                    "source_mode": "local_file",
                    "local_video_path": "ejemplo.mp4",
                    "audio_mode": "camera",
                    "replay_buffer_dir": str(Path(tmpdir) / "buf"),
                }
            )
            self.assertIn("-f", cmd)
            self.assertIn("segment", cmd)
            self.assertIn("copy", cmd)

    def test_crop_original_avoids_swscaler_and_sets_vfr(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cmd = build_ffmpeg_command(
                {
                    "source_mode": "local_file",
                    "local_video_path": "ejemplo.mp4",
                    "audio_mode": "camera",
                    "vf_enabled": True,
                    "crop_x_pct": 5,
                    "crop_y_pct": 7,
                    "crop_w_pct": 92,
                    "crop_h_pct": 93,
                    "output_scale": "original",
                    "replay_buffer_dir": str(Path(tmpdir) / "buf"),
                }
            )
            joined = " ".join(cmd)
            self.assertNotIn("scale=in_range=full:out_range=tv", joined)
            self.assertIn("format=yuv420p|yuvj420p", joined)
            self.assertTrue("-fps_mode vfr" in joined or "-vsync vfr" in joined)
            self.assertIn("trunc(iw*0.0500/2)*2:trunc(ih*0.0700/2)*2", joined)

        scale_orig = build_scale_filters(0, 0)
        self.assertEqual(scale_orig, ["setpts=PTS-STARTPTS", "format=yuv420p|yuvj420p"])

        scale_for_logo = build_scale_filters(0, 0, include_pix_fmt=False)
        self.assertEqual(scale_for_logo, ["setpts=PTS-STARTPTS"])

        logo_steps = ";".join(build_logo_overlay_steps("[v_bg]", "[1:v]", "[v_out]"))
        self.assertIn("format=yuva420p", logo_steps)
        self.assertIn(":format=yuv420", logo_steps)
        self.assertNotIn(":format=auto", logo_steps)

    def test_graceful_ffmpeg_termination_writes_q_first(self) -> None:
        writes: list[str] = []

        class _FakeStdin:
            def write(self, data: str) -> None:
                writes.append(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                pass

        class _FakeProc:
            def __init__(self) -> None:
                self.stdin = _FakeStdin()
                self.terminated = False
                self.killed = False
                self.waited_timeout: float | None = None

            def wait(self, timeout: float | None = None) -> int:
                self.waited_timeout = timeout
                return 0

            def poll(self) -> int | None:
                return None

            def terminate(self) -> None:
                self.terminated = True

            def kill(self) -> None:
                self.killed = True

        proc = _FakeProc()
        CaptureManager._terminate_ffmpeg_process(proc)  # type: ignore[arg-type]
        self.assertEqual(writes, ["q\n"])
        self.assertIsNotNone(proc.waited_timeout)
        self.assertFalse(proc.terminated)
        self.assertFalse(proc.killed)


if __name__ == "__main__":
    unittest.main()
