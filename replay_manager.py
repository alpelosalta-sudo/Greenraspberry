"""Circular replay buffer clip extraction (20s/40s/60s), GPIO button monitor, and Google Drive upload."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

PRESS_SECONDS_MAP = {1: 20, 2: 40, 3: 60}


def resolve_ffprobe_bin(ffmpeg_bin: str) -> str:
    """Resolve ffprobe binary next to ffmpeg_bin if a full path was configured."""
    ff_path = Path(ffmpeg_bin)
    if ff_path.parent != Path("."):
        candidate = ff_path.with_name("ffprobe.exe" if ff_path.suffix.lower() == ".exe" else "ffprobe")
        if candidate.is_file():
            return str(candidate)
    return "ffprobe"


def probe_duration_seconds(media_path: Path, ffmpeg_bin: str = "ffmpeg") -> float:
    """Return media duration in seconds using ffprobe."""
    ffprobe_bin = resolve_ffprobe_bin(ffmpeg_bin)
    out = subprocess.check_output(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        text=True,
        timeout=15,
    ).strip()
    return float(out)


def clear_replay_buffer(buffer_dir: Path) -> None:
    """Remove leftover circular buffer segments from previous sessions."""
    if not buffer_dir.exists():
        return
    for seg in buffer_dir.glob("seg_*.ts"):
        seg.unlink(missing_ok=True)


def extract_recent_clip(
    buffer_dir: Path,
    output_path: Path,
    seconds: int,
    ffmpeg_bin: str = "ffmpeg",
    segment_time: int = 4,
) -> float:
    """Extract the last `seconds` from circular MPEG-TS segments into an MP4 file."""
    segs = [
        p
        for p in sorted(buffer_dir.glob("seg_*.ts"), key=lambda item: item.stat().st_mtime)
        if p.is_file() and p.stat().st_size >= 1024
    ]
    if not segs:
        raise RuntimeError("No hay video en el buffer circular todavía. Iniciá el vivo primero.")

    needed_segments = max(3, (seconds // max(1, segment_time)) + 3)
    selected = segs[-needed_segments:]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="replay_extract_"))
    try:
        copied: list[Path] = []
        for idx, src in enumerate(selected):
            dst = tmp_dir / f"part_{idx:03d}.ts"
            try:
                shutil.copy2(src, dst)
                if dst.stat().st_size >= 1024:
                    copied.append(dst)
            except OSError:
                continue

        if not copied:
            raise RuntimeError("No se pudieron copiar los segmentos del buffer circular.")

        list_file = tmp_dir / "concat.txt"
        list_file.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in copied),
            encoding="utf-8",
        )

        merged_ts = tmp_dir / "merged.ts"
        subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(merged_ts),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )

        total_dur = probe_duration_seconds(merged_ts, ffmpeg_bin=ffmpeg_bin)
        seek_start = max(0.0, total_dur - float(seconds))

        subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{seek_start:.2f}",
                "-i",
                str(merged_ts),
                "-c",
                "copy",
                "-avoid_negative_ts",
                "make_zero",
                "-movflags",
                "+faststart",
                str(output_path),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        return probe_duration_seconds(output_path, ffmpeg_bin=ffmpeg_bin)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def upload_to_gdrive(clip_path: Path, cfg: dict) -> tuple[str, str]:
    """Upload a saved MP4 clip to Google Drive via rclone."""
    if not bool(cfg.get("gdrive_enabled", True)):
        return "local_only", f"Guardado local en {clip_path.name} (subida a Drive desactivada)."

    rclone_bin = str(cfg.get("rclone_path", "rclone")).strip() or "rclone"
    remote = str(cfg.get("gdrive_remote", "gdrive")).strip().rstrip(":") or "gdrive"
    folder = str(cfg.get("gdrive_folder", "Vivoyoutube/Jugadas")).strip().strip("/")
    remote_target = f"{remote}:{folder}" if folder else f"{remote}:"

    try:
        proc = subprocess.run(
            [rclone_bin, "copy", str(clip_path), remote_target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except FileNotFoundError:
        return (
            "local_only",
            "Guardado local en clips/. Instalá rclone y ejecutá 'rclone config' para subir a Google Drive.",
        )
    except subprocess.TimeoutExpired:
        return "upload_error", "Tiempo de espera agotado al subir a Google Drive."

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        return "upload_error", err or f"rclone falló con código {proc.returncode}."

    return "uploaded", f"Subido a Google Drive ({remote_target}/{clip_path.name})."


class ReplayManager:
    """Coordinates 1x/2x/3x button presses, clip extraction, and Google Drive uploads."""

    def __init__(
        self,
        *,
        buffer_dir: Path,
        clips_dir: Path,
        config_loader,
        logger: logging.Logger | None = None,
    ) -> None:
        self.buffer_dir = buffer_dir
        self.clips_dir = clips_dir
        self._load_config = config_loader
        self.logger = logger or logging.getLogger("vivoyoutube")

        self._press_lock = threading.Lock()
        self._work_lock = threading.Lock()
        self._press_timer: threading.Timer | None = None
        self.pending_presses = 0

        self.clips: deque[dict] = deque(maxlen=30)
        self.state = {
            "status": "idle",  # idle | collecting | saving | uploading | done | error
            "pending_presses": 0,
            "target_seconds": 0,
            "message": "Listo para guardar jugadas (1x=20s, 2x=40s, 3x=60s).",
        }
        self._gpio_button = None

    def get_status(self) -> dict:
        with self._press_lock:
            return {
                "state": dict(self.state),
                "clips": list(self.clips),
            }

    def register_press(self) -> dict:
        """Register one button press; 1x=20s, 2x=40s, 3x=60s within the press window."""
        cfg = self._load_config()
        if not bool(cfg.get("replay_enabled", True)):
            return {
                "ok": False,
                "message": "El buffer de jugadas está desactivado en la configuración.",
                "state": dict(self.state),
            }

        window_sec = max(0.4, min(4.0, float(cfg.get("replay_press_window_seconds", 1.5))))

        with self._press_lock:
            if self._press_timer is not None:
                self._press_timer.cancel()
                self._press_timer = None

            self.pending_presses = min(3, self.pending_presses + 1)
            presses = self.pending_presses
            target_sec = PRESS_SECONDS_MAP[presses]

            if presses >= 3:
                self.pending_presses = 0
                self.state = {
                    "status": "saving",
                    "pending_presses": 0,
                    "target_seconds": target_sec,
                    "message": f"3 pulsaciones detectadas: guardando últimos {target_sec}s...",
                }
                threading.Thread(target=self._process_clip, args=(target_sec,), daemon=True).start()
            else:
                self.state = {
                    "status": "collecting",
                    "pending_presses": presses,
                    "target_seconds": target_sec,
                    "message": f"Pulsación {presses}/3 ({target_sec}s): apretá otra vez para {PRESS_SECONDS_MAP[presses + 1]}s...",
                }
                self._press_timer = threading.Timer(window_sec, self._flush_presses)
                self._press_timer.daemon = True
                self._press_timer.start()

            return {"ok": True, "state": dict(self.state)}

    def _flush_presses(self) -> None:
        with self._press_lock:
            self._press_timer = None
            presses = self.pending_presses
            self.pending_presses = 0
            if presses <= 0:
                return
            target_sec = PRESS_SECONDS_MAP[min(3, presses)]
            self.state = {
                "status": "saving",
                "pending_presses": 0,
                "target_seconds": target_sec,
                "message": f"Guardando últimos {target_sec}s...",
            }

        threading.Thread(target=self._process_clip, args=(target_sec,), daemon=True).start()

    def _process_clip(self, seconds: int) -> None:
        cfg = self._load_config()
        raw_ff = str(cfg.get("ffmpeg_path", "ffmpeg")).strip() or "ffmpeg"
        ffmpeg_bin = raw_ff if (raw_ff == "ffmpeg" or Path(raw_ff).is_file()) else (shutil.which("ffmpeg") or raw_ff)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        clip_id = uuid.uuid4().hex[:8]
        clip_name = f"jugada_{stamp}_{seconds}s.mp4"
        clip_path = self.clips_dir / clip_name

        record = {
            "id": clip_id,
            "filename": clip_name,
            "path": str(clip_path),
            "requested_seconds": seconds,
            "actual_seconds": 0.0,
            "size_bytes": 0,
            "created_at": datetime.now().strftime("%H:%M:%S"),
            "status": "saving",
            "detail": f"Extrayendo últimos {seconds}s...",
        }
        with self._press_lock:
            self.clips.appendleft(record)

        with self._work_lock:
            try:
                actual_dur = extract_recent_clip(
                    self.buffer_dir,
                    clip_path,
                    seconds,
                    ffmpeg_bin=ffmpeg_bin,
                )
                record["actual_seconds"] = round(actual_dur, 1)
                record["size_bytes"] = clip_path.stat().st_size
                record["status"] = "uploading"
                record["detail"] = "Subiendo a Google Drive..."
                with self._press_lock:
                    self.state = {
                        "status": "uploading",
                        "pending_presses": 0,
                        "target_seconds": seconds,
                        "message": f"Clip {clip_name} ({record['actual_seconds']}s) creado. Subiendo a Google Drive...",
                    }

                upload_status, detail = upload_to_gdrive(clip_path, cfg)
                record["status"] = upload_status
                record["detail"] = detail
                final_status = "done" if upload_status in ("uploaded", "local_only") else "error"
                with self._press_lock:
                    self.state = {
                        "status": final_status,
                        "pending_presses": 0,
                        "target_seconds": seconds,
                        "message": detail,
                    }
                self.logger.info("Jugada %s: %s", clip_name, detail)
            except Exception as exc:
                record["status"] = "error"
                record["detail"] = str(exc)
                with self._press_lock:
                    self.state = {
                        "status": "error",
                        "pending_presses": 0,
                        "target_seconds": seconds,
                        "message": f"Error al guardar jugada: {exc}",
                    }
                self.logger.error("Error al guardar jugada de %ds: %s", seconds, exc)

    def retry_upload(self, clip_id: str) -> tuple[bool, str]:
        """Retry uploading an existing local clip to Google Drive."""
        target_rec = None
        with self._press_lock:
            for rec in self.clips:
                if rec["id"] == clip_id:
                    target_rec = rec
                    break
        if not target_rec:
            return False, "No se encontró el clip."

        clip_path = Path(target_rec["path"])
        if not clip_path.is_file():
            return False, "El archivo local del clip ya no existe."

        cfg = self._load_config()
        target_rec["status"] = "uploading"
        target_rec["detail"] = "Reintentando subida a Google Drive..."

        def _worker() -> None:
            with self._work_lock:
                status, detail = upload_to_gdrive(clip_path, cfg)
                target_rec["status"] = status
                target_rec["detail"] = detail
                with self._press_lock:
                    self.state = {
                        "status": "done" if status in ("uploaded", "local_only") else "error",
                        "pending_presses": 0,
                        "target_seconds": target_rec["requested_seconds"],
                        "message": detail,
                    }

        threading.Thread(target=_worker, daemon=True).start()
        return True, "Reintentando subida a Google Drive..."

    def sync_gpio_monitor(self) -> None:
        """Start or stop Raspberry Pi physical GPIO button listener based on config."""
        cfg = self._load_config()
        self.stop_gpio_monitor()

        if not bool(cfg.get("gpio_button_enabled", False)):
            return

        pin = int(cfg.get("gpio_button_pin", 17))
        try:
            from gpiozero import Button  # type: ignore

            btn = Button(pin, pull_up=True, bounce_time=0.08)
            btn.when_pressed = self.register_press
            self._gpio_button = btn
            self.logger.info("Botón físico GPIO activado en pin BCM %d.", pin)
        except Exception as exc:
            self.logger.warning("GPIO no disponible en este entorno (pin %d): %s", pin, exc)

    def stop_gpio_monitor(self) -> None:
        if self._gpio_button is not None:
            try:
                self._gpio_button.close()
            except Exception:
                pass
            self._gpio_button = None
