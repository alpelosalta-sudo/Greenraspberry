"""Circular replay buffer clip extraction (1x/2x/3x), GPIO button monitor, and Google Drive upload."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9 fallback
    ZoneInfo = None  # type: ignore

DEFAULT_PRESS_SECONDS = {1: 20, 2: 40, 3: 60}
DEFAULT_TIMEZONE = "America/Argentina/Salta"


def now_local(tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    """Return current datetime in the configured club timezone (Salta UTC-3 fallback)."""
    clean_tz = (tz_name or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo(clean_tz))
        except Exception:
            pass
    return datetime.now(timezone(timedelta(hours=-3)))


def sanitize_cancha_id(raw_id: str | None) -> str:
    """Sanitize court identifier for folder and file naming (e.g. 'A', 'B', 'C1')."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "", str(raw_id or "A").strip())
    return cleaned or "A"


def resolve_press_seconds_map(cfg: dict | None = None) -> dict[int, int]:
    """Build 1x/2x/3x clip duration mapping in seconds from config with safe bounds."""
    data = cfg or {}
    defaults = DEFAULT_PRESS_SECONDS
    result: dict[int, int] = {}
    for count, key in ((1, "replay_1x_seconds"), (2, "replay_2x_seconds"), (3, "replay_3x_seconds")):
        try:
            val = int(data.get(key, defaults[count]))
        except (TypeError, ValueError):
            val = defaults[count]
        result[count] = max(5, min(180, val))
    return result


def resolve_replay_buffer_dir(base_dir: Path, cfg: dict | None = None) -> Path:
    """Choose RAM (/dev/shm) on Linux/Raspberry Pi to protect SD cards, or local folder."""
    raw = str((cfg or {}).get("replay_buffer_dir", "") or "").strip()
    if raw:
        candidate = Path(raw)
        return candidate if candidate.is_absolute() else (base_dir / candidate)

    if os.name == "posix":
        shm = Path("/dev/shm")
        if shm.is_dir() and os.access(shm, os.W_OK):
            return shm / "vivoyoutube_replay_buffer"
    return base_dir / "replay_buffer"


def build_clip_relative_path(cancha_id: str, pressed_dt: datetime) -> Path:
    """Return '{CANCHA_ID}/{AAAA-MM-DD}/{CANCHA_ID}_{AAAA-MM-DD}_{HH-mm-ss}.mp4'."""
    safe_cancha = sanitize_cancha_id(cancha_id)
    date_part = pressed_dt.strftime("%Y-%m-%d")
    time_part = pressed_dt.strftime("%H-%M-%S")
    filename = f"{safe_cancha}_{date_part}_{time_part}.mp4"
    return Path(safe_cancha) / date_part / filename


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


def cleanup_old_local_clips(clips_dir: Path, retention_days: int) -> int:
    """Delete local MP4 clips older than `retention_days` to avoid filling Raspberry Pi SD storage."""
    if retention_days <= 0 or not clips_dir.exists():
        return 0
    cutoff = time.time() - (retention_days * 86400)
    removed = 0
    for mp4 in clips_dir.rglob("*.mp4"):
        try:
            if mp4.is_file() and mp4.stat().st_mtime < cutoff:
                mp4.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue

    # Prune empty date/court folders
    for folder in sorted(clips_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass
    return removed


def extract_recent_clip(
    buffer_dir: Path,
    output_path: Path,
    seconds: int,
    ffmpeg_bin: str = "ffmpeg",
    segment_time: int = 4,
    trim_tail_seconds: float = 0.0,
) -> float:
    """Extract `seconds` from circular MPEG-TS segments, optionally trimming `trim_tail_seconds` from the end."""
    segs = [
        p
        for p in sorted(
            buffer_dir.glob("seg_*.ts"),
            key=lambda item: (item.stat().st_mtime_ns, item.name),
        )
        if p.is_file() and p.stat().st_size >= 1024
    ]
    if not segs:
        raise RuntimeError("No hay video en el buffer circular todavía. Iniciá la captura primero.")

    total_window = int(seconds) + int(max(0.0, float(trim_tail_seconds))) + 2
    needed_segments = max(3, (total_window // max(1, segment_time)) + 3)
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
                "-nostdin",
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
        trim_tail = max(0.0, float(trim_tail_seconds))
        clip_end = max(0.0, total_dur - trim_tail)
        seek_start = max(0.0, clip_end - float(seconds))
        extract_len = max(0.5, clip_end - seek_start)

        temp_output = tmp_dir / "clip.mp4"
        cut_cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            f"{seek_start:.2f}",
            "-i",
            str(merged_ts),
        ]
        if trim_tail > 0.0:
            cut_cmd.extend(["-t", f"{extract_len:.2f}"])
        cut_cmd.extend([
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            "-movflags",
            "+faststart",
            str(temp_output),
        ])

        subprocess.run(
            cut_cmd,
            check=True,
            capture_output=True,
            timeout=30,
        )
        duration = probe_duration_seconds(temp_output, ffmpeg_bin=ffmpeg_bin)
        shutil.move(str(temp_output), str(output_path))
        return duration
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def resolve_rclone_bin(raw_path: str | None) -> str:
    """Resolve configured rclone path on current OS, falling back to PATH."""
    candidate = (raw_path or "rclone").strip() or "rclone"
    if candidate == "rclone" or Path(candidate).is_file():
        return candidate
    return shutil.which("rclone") or candidate


def build_gdrive_target_path(cfg: dict, relative_clip_path: Path) -> str:
    """Build rclone remote destination matching 'Videos Padel/{CANCHA}/{AAAA-MM-DD}/{archivo}.mp4'."""
    remote = str(cfg.get("gdrive_remote", "gdrive")).strip().rstrip(":") or "gdrive"
    folder = str(cfg.get("gdrive_folder", "Videos Padel")).strip().strip("/")
    rel_posix = relative_clip_path.as_posix().lstrip("/")
    if folder:
        return f"{remote}:{folder}/{rel_posix}"
    return f"{remote}:{rel_posix}"


def upload_to_gdrive(clip_path: Path, cfg: dict, relative_clip_path: Path | None = None) -> tuple[str, str]:
    """Upload a saved MP4 clip to Google Drive via rclone copyto and optionally apply public link sharing."""
    if not bool(cfg.get("gdrive_enabled", True)):
        return "local_only", f"Guardado local en {clip_path.name} (subida a Drive desactivada)."

    rclone_bin = resolve_rclone_bin(cfg.get("rclone_path", "rclone"))
    rel_path = relative_clip_path or Path(clip_path.name)
    remote_target = build_gdrive_target_path(cfg, rel_path)

    try:
        proc = subprocess.run(
            [rclone_bin, "copyto", str(clip_path), remote_target],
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

    if bool(cfg.get("gdrive_share_public", True)):
        try:
            link_proc = subprocess.run(
                [rclone_bin, "link", remote_target],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if link_proc.returncode == 0 and link_proc.stdout.strip():
                return "uploaded", f"Subido y compartido en Drive ({remote_target})."
            link_err = (link_proc.stderr or "").strip()
            return (
                "uploaded",
                f"Subido a Drive ({remote_target}); permiso público lo aplicará el portal ({link_err or 'sin enlace directo'}).",
            )
        except Exception:
            return "uploaded", f"Subido a Drive ({remote_target}); permiso público pendiente del portal."

    return "uploaded", f"Subido a Google Drive ({remote_target})."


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
        self.base_dir = clips_dir.parent
        self.buffer_dir = buffer_dir
        self.clips_dir = clips_dir
        self._load_config = config_loader
        self.logger = logger or logging.getLogger("vivoyoutube")

        self._press_lock = threading.Lock()
        self._work_lock = threading.Lock()
        self._press_timer: threading.Timer | None = None
        self.pending_presses = 0
        self._pending_press_dt: datetime | None = None

        self.clips: deque[dict] = deque(maxlen=40)
        self.state = {
            "status": "idle",  # idle | collecting | saving | uploading | done | error
            "pending_presses": 0,
            "target_seconds": 0,
            "message": "Listo para guardar jugadas (1x/2x/3x).",
        }
        self._gpio_button = None
        self._gpio_active = False
        self._gpio_detail = "Inactivo"
        self._retry_stop = threading.Event()
        self._retry_thread: threading.Thread | None = None

    def get_buffer_dir(self, cfg: dict | None = None) -> Path:
        data = cfg if cfg is not None else self._load_config()
        return resolve_replay_buffer_dir(self.base_dir, data)

    def get_status(self) -> dict:
        with self._press_lock:
            return {
                "state": dict(self.state),
                "clips": list(self.clips),
                "gpio_active": self._gpio_active,
                "gpio_detail": self._gpio_detail,
            }

    def start_retry_worker(self) -> None:
        """Start periodic background uploader for any clips stuck in upload_error."""
        if self._retry_thread and self._retry_thread.is_alive():
            return
        self._retry_stop.clear()
        self._retry_thread = threading.Thread(target=self._retry_loop, daemon=True)
        self._retry_thread.start()

    def stop_background_workers(self) -> None:
        self._retry_stop.set()
        self.stop_gpio_monitor()

    def _retry_loop(self) -> None:
        while not self._retry_stop.wait(45):
            try:
                cfg = self._load_config()
                if not bool(cfg.get("gdrive_enabled", True)):
                    continue
                pending: list[dict] = []
                with self._press_lock:
                    for rec in list(self.clips):
                        if rec.get("status") == "upload_error":
                            pending.append(rec)
                for rec in reversed(pending):
                    if self._retry_stop.is_set():
                        break
                    clip_path = Path(rec["path"])
                    if not clip_path.is_file():
                        continue
                    rel_path = Path(rec.get("relative_path") or clip_path.name)
                    with self._work_lock:
                        status, detail = upload_to_gdrive(clip_path, cfg, rel_path)
                        rec["status"] = status
                        rec["detail"] = detail
                        if status == "uploaded":
                            self.logger.info("Reintento exitoso para %s: %s", rec["filename"], detail)
            except Exception as exc:
                self.logger.debug("Error en reintento automático de Drive: %s", exc)

    def register_press(self) -> dict:
        """Register one button press; 1x/2x/3x durations configurable in config.json."""
        cfg = self._load_config()
        if not bool(cfg.get("replay_enabled", True)):
            return {
                "ok": False,
                "message": "El buffer de jugadas está desactivado en la configuración.",
                "state": dict(self.state),
            }

        press_map = resolve_press_seconds_map(cfg)
        window_sec = max(0.4, min(4.0, float(cfg.get("replay_press_window_seconds", 1.5))))
        tz_name = str(cfg.get("timezone", DEFAULT_TIMEZONE))

        with self._press_lock:
            if self._press_timer is not None:
                self._press_timer.cancel()
                self._press_timer = None

            if self.pending_presses == 0 or self._pending_press_dt is None:
                self._pending_press_dt = now_local(tz_name)

            self.pending_presses = min(3, self.pending_presses + 1)
            presses = self.pending_presses
            target_sec = press_map[presses]

            if presses >= 3:
                pressed_dt = self._pending_press_dt
                self.pending_presses = 0
                self._pending_press_dt = None
                self.state = {
                    "status": "saving",
                    "pending_presses": 0,
                    "target_seconds": target_sec,
                    "message": f"3 pulsaciones detectadas: guardando últimos {target_sec}s...",
                }
                threading.Thread(
                    target=self._process_clip,
                    args=(target_sec, pressed_dt),
                    daemon=True,
                ).start()
            else:
                next_sec = press_map[presses + 1]
                self.state = {
                    "status": "collecting",
                    "pending_presses": presses,
                    "target_seconds": target_sec,
                    "message": f"Pulsación {presses}/3 ({target_sec}s): apretá otra vez para {next_sec}s...",
                }
                self._press_timer = threading.Timer(window_sec, self._flush_presses)
                self._press_timer.daemon = True
                self._press_timer.start()

            return {"ok": True, "state": dict(self.state)}

    def _flush_presses(self) -> None:
        with self._press_lock:
            self._press_timer = None
            presses = self.pending_presses
            pressed_dt = self._pending_press_dt
            self.pending_presses = 0
            self._pending_press_dt = None
            if presses <= 0:
                return
            cfg = self._load_config()
            press_map = resolve_press_seconds_map(cfg)
            target_sec = press_map[min(3, presses)]
            if pressed_dt is None:
                pressed_dt = now_local(str(cfg.get("timezone", DEFAULT_TIMEZONE)))
            self.state = {
                "status": "saving",
                "pending_presses": 0,
                "target_seconds": target_sec,
                "message": f"Guardando últimos {target_sec}s...",
            }

        threading.Thread(
            target=self._process_clip,
            args=(target_sec, pressed_dt),
            daemon=True,
        ).start()

    def _allocate_unique_clip_path(self, cancha_id: str, pressed_dt: datetime) -> tuple[Path, Path, datetime]:
        """Allocate unique path following '{CANCHA}/{AAAA-MM-DD}/{CANCHA}_{AAAA-MM-DD}_{HH-mm-ss}.mp4'."""
        candidate_dt = pressed_dt
        for _ in range(30):
            rel_path = build_clip_relative_path(cancha_id, candidate_dt)
            full_path = self.clips_dir / rel_path
            if not full_path.exists():
                return rel_path, full_path, candidate_dt
            candidate_dt = candidate_dt + timedelta(seconds=1)
        rel_path = build_clip_relative_path(cancha_id, candidate_dt)
        return rel_path, self.clips_dir / rel_path, candidate_dt

    def trigger_gesture_clip(
        self,
        *,
        cancha_id: str,
        clip_seconds: int = 20,
        trim_tail_seconds: float = 3.0,
        track_id: int = -1,
        gesture_type: str = "both_arms",
    ) -> None:
        """Trigger a clip save from an AI gesture confirmation, excluding the gesture-hold tail."""
        cfg = self._load_config()
        if not bool(cfg.get("replay_enabled", True)):
            return
        tz_name = str(cfg.get("timezone", DEFAULT_TIMEZONE))
        trim = max(0.0, float(trim_tail_seconds))
        play_end_dt = now_local(tz_name) - timedelta(seconds=trim)
        threading.Thread(
            target=self._process_clip,
            args=(int(clip_seconds), play_end_dt),
            kwargs={
                "trim_tail_seconds": trim,
                "cancha_override": cancha_id,
                "trigger_label": f"Gesto ({gesture_type}, ID #{track_id})",
            },
            daemon=True,
        ).start()

    def _process_clip(
        self,
        seconds: int,
        pressed_dt: datetime,
        *,
        trim_tail_seconds: float = 0.0,
        cancha_override: str | None = None,
        trigger_label: str = "Botón",
    ) -> None:
        cfg = self._load_config()
        raw_ff = str(cfg.get("ffmpeg_path", "ffmpeg")).strip() or "ffmpeg"
        ffmpeg_bin = raw_ff if (raw_ff == "ffmpeg" or Path(raw_ff).is_file()) else (shutil.which("ffmpeg") or raw_ff)
        buffer_dir = self.get_buffer_dir(cfg)
        segment_time = max(1, int(cfg.get("replay_segment_time", 4)))
        cancha_id = sanitize_cancha_id(cancha_override or cfg.get("cancha_id", "A"))

        clip_id = uuid.uuid4().hex[:8]
        with self._work_lock:
            rel_path, clip_path, actual_dt = self._allocate_unique_clip_path(cancha_id, pressed_dt)
            clip_name = clip_path.name
            record = {
                "id": clip_id,
                "filename": clip_name,
                "relative_path": rel_path.as_posix(),
                "path": str(clip_path),
                "cancha_id": cancha_id,
                "requested_seconds": seconds,
                "actual_seconds": 0.0,
                "size_bytes": 0,
                "created_at": actual_dt.strftime("%H:%M:%S"),
                "status": "saving",
                "detail": f"[{trigger_label}] Extrayendo {seconds}s...",
            }
            with self._press_lock:
                self.clips.appendleft(record)

            try:
                actual_dur = extract_recent_clip(
                    buffer_dir,
                    clip_path,
                    seconds,
                    ffmpeg_bin=ffmpeg_bin,
                    segment_time=segment_time,
                    trim_tail_seconds=trim_tail_seconds,
                )
                record["actual_seconds"] = round(actual_dur, 1)
                record["size_bytes"] = clip_path.stat().st_size

                if bool(cfg.get("gdrive_enabled", True)):
                    record["status"] = "uploading"
                    record["detail"] = "Subiendo a Google Drive..."
                    with self._press_lock:
                        self.state = {
                            "status": "uploading",
                            "pending_presses": 0,
                            "target_seconds": seconds,
                            "message": f"Clip {clip_name} ({record['actual_seconds']}s) creado. Subiendo a Google Drive...",
                        }

                upload_status, detail = upload_to_gdrive(clip_path, cfg, rel_path)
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
                self.logger.info("Jugada %s (%s): %s", clip_name, rel_path.as_posix(), detail)

                retention_days = int(cfg.get("local_clips_retention_days", 3))
                cleanup_old_local_clips(self.clips_dir, retention_days)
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

        rel_path = Path(target_rec.get("relative_path") or clip_path.name)
        cfg = self._load_config()
        target_rec["status"] = "uploading"
        target_rec["detail"] = "Reintentando subida a Google Drive..."

        def _worker() -> None:
            with self._work_lock:
                status, detail = upload_to_gdrive(clip_path, cfg, rel_path)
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
        self.start_retry_worker()

        if not bool(cfg.get("gpio_button_enabled", False)):
            self._gpio_active = False
            self._gpio_detail = "Desactivado en configuración"
            return

        pin = int(cfg.get("gpio_button_pin", 17))
        pull_up = bool(cfg.get("gpio_pull_up", True))
        bounce_sec = max(0.02, min(0.5, float(cfg.get("gpio_bounce_seconds", 0.08))))
        try:
            from gpiozero import Button  # type: ignore

            btn = Button(pin, pull_up=pull_up, bounce_time=bounce_sec)
            btn.when_pressed = self.register_press
            self._gpio_button = btn
            self._gpio_active = True
            self._gpio_detail = f"Activo en pin BCM {pin}"
            self.logger.info("Botón físico GPIO activado en pin BCM %d.", pin)
        except Exception as exc:
            self._gpio_active = False
            self._gpio_detail = f"No disponible en este equipo ({exc})"
            self.logger.warning(
                "GPIO no disponible en pin %d (%s). En Raspberry Pi 5 instalá: sudo apt install -y python3-gpiozero python3-lgpio",
                pin,
                exc,
            )

    def stop_gpio_monitor(self) -> None:
        if self._gpio_button is not None:
            try:
                self._gpio_button.close()
            except Exception:
                pass
            self._gpio_button = None
        self._gpio_active = False
