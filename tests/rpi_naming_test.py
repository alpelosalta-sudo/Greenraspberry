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
from stream_common import build_stream_command  # noqa: E402
from streamer import build_ffmpeg_command  # noqa: E402


class RaspberryContractTests(unittest.TestCase):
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

    def test_replay_only_ffmpeg_command_no_rtmp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cmd = build_stream_command(
                ffmpeg_bin="ffmpeg",
                input_args=["-rtsp_transport", "tcp", "-i", "rtsp://127.0.0.1/stream"],
                target="replay_only",
                audio_mode="camera",
                replay_buffer_dir=tmpdir,
                replay_segment_time=4,
                replay_segment_wrap=25,
            )
            joined = " ".join(cmd)
            self.assertIn("-c:v copy", joined)
            self.assertIn("-f segment", joined)
            self.assertIn("-segment_wrap 25", joined)
            self.assertNotIn("rtmp://", joined)
            self.assertNotIn("rtmps://", joined)

    def test_streamer_build_ffmpeg_command_replay_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sample = Path(tmpdir) / "sample.mp4"
            sample.write_bytes(b"fake")
            cmd = build_ffmpeg_command(
                {
                    "source_mode": "local_file",
                    "local_video_path": str(sample),
                    "stream_target": "replay_only",
                    "audio_mode": "camera",
                    "video_mode": "copy",
                    "replay_enabled": True,
                    "replay_buffer_dir": str(Path(tmpdir) / "buf"),
                }
            )
            self.assertIn("-f", cmd)
            self.assertIn("segment", cmd)
            self.assertIn("copy", cmd)


if __name__ == "__main__":
    unittest.main()
