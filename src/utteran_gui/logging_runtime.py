"""Dependency-free GUI logging configuration for the minimal packaged venv."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from utteran_gui.security import mask_secrets
from utteran_paths import resolve_data_paths


@dataclass(frozen=True)
class GuiLoggingSettings:
    log_dir: Path | None
    raw_subprocess_logs: bool
    retention_days: int
    max_bytes: int
    raw_max_bytes: int


@dataclass(frozen=True)
class GuiLoggingStatus:
    log_dir: Path
    fell_back: bool
    raw_subprocess_logs: bool


APP_LOG_NAME = "app.log"
APP_LOG_MAX_BYTES = 10 * 1024 * 1024
APP_LOG_BACKUPS = 5
_STATUS: GuiLoggingStatus | None = None


def _short_path(path: str) -> str | None:
    """Windows 8.3 form of ``path`` (``C:\\Users\\ABCDEF~1``), or None. Temp folders below the
    home are often reported in this form when the account name is long or has spaces."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        get_short = ctypes.windll.kernel32.GetShortPathNameW  # type: ignore[attr-defined]
        size = get_short(path, None, 0)
        if size <= 0:
            return None
        buffer = ctypes.create_unicode_buffer(size)
        if get_short(path, buffer, size) <= 0:
            return None
        return buffer.value or None
    except (AttributeError, OSError, ValueError):
        return None


def home_variants(home: str, short: str | None = None) -> list[str]:
    """Every spelling of the home folder that free text can carry, longest first: the native
    form, forward slashes, single and doubled backslashes (``repr``/``str`` of an ``OSError``
    doubles them) and the same for the 8.3 short form. Values shorter than 3 characters are
    not masked (they would match ordinary text)."""
    variants: set[str] = set()
    for base in (home, short):
        if not base or len(base) < 3:
            continue
        slash = base.replace("\\", "/")
        back = base.replace("/", "\\")
        variants.update({base, slash, back, back.replace("\\", "\\\\")})
    return sorted(variants, key=len, reverse=True)


def mask_path(message: str, home: str, short: str | None, *, ignore_case: bool) -> str:
    """Replace every spelling of ``home`` (see :func:`home_variants`) with ``~``; pure."""
    flags = re.IGNORECASE if ignore_case else 0
    for variant in home_variants(home, short):
        # Only a whole path component: the home of "x" never masks the start of "xavier".
        message = re.sub(re.escape(variant) + r"(?![\w.\-~$])", "~", message, flags=flags)
    return message


def mask_home(message: str) -> str:
    """#146 P2: replace the user's home folder (it names the account) with ``~``.

    Used for records of third-party loggers (pywebview, uvicorn, ...), whose free text this
    project does not control, e.g. pywebview's warning that it could not delete its
    temporary WebView2 profile, which names a file below the home with doubled backslashes.
    The rest of the message stays, so the diagnostic is kept. Case-insensitive on Windows.
    """
    try:
        home = str(Path.home())
    except (OSError, RuntimeError, KeyError):
        return message
    return mask_path(message, home, _short_path(home), ignore_case=os.name == "nt")


# Kept for callers and tests written against the first #146 fix.
_mask_home = mask_home


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if not (record.name == "utteran_gui" or record.name.startswith("utteran_gui.")):
            message = mask_home(message)
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": message,
        }
        fields = getattr(record, "gui_fields", None)
        if isinstance(fields, dict):
            payload["fields"] = fields
        return mask_secrets(json.dumps(payload, ensure_ascii=False))


def log_stage(stage: str, *, level: int = logging.INFO, **fields: object) -> None:
    """Record one GUI startup/request stage marker.

    Every stage is emitted through the standard logging module, whose
    handlers flush synchronously (`StreamHandler.emit` calls `self.flush()`
    per record) - so a stage that never gets logged after this one means the
    process stalled between the two calls, which is what Phase 5l's startup
    freeze investigation needs to localize a hang without guessing.
    """
    safe_fields = {key: value for key, value in fields.items() if value is not None}
    logging.getLogger("utteran_gui.stage").log(level, stage, extra={"gui_fields": safe_fields})


def load_logging_settings() -> GuiLoggingSettings:
    """Read only the two logging values the standalone GUI must expose."""
    payload: object = {}
    path = resolve_data_paths().core_config
    try:
        with path.open("rb") as file:
            payload = tomllib.load(file).get("general", {})
    except (OSError, tomllib.TOMLDecodeError, TypeError):
        pass
    general = payload if isinstance(payload, dict) else {}
    configured = os.environ.get("UTTERAN_GENERAL__LOG_DIR") or general.get("log_dir")
    raw_value: object = os.environ.get("UTTERAN_GENERAL__RAW_SUBPROCESS_LOGS")
    if raw_value is None:
        raw_value = general.get("raw_subprocess_logs", False)
    raw_enabled = (
        raw_value.casefold() in {"1", "true", "yes", "on"}
        if isinstance(raw_value, str)
        else bool(raw_value)
    )
    return GuiLoggingSettings(
        Path(str(configured)).expanduser() if configured else None,
        raw_enabled,
        _positive_int(general.get("log_retention_days"), 30),
        _positive_int(general.get("log_max_mib"), 100) * 1024 * 1024,
        _positive_int(general.get("raw_log_max_mib"), 1024) * 1024 * 1024,
    )


def resolve_gui_log_dir(
    settings: GuiLoggingSettings,
    *,
    install_dir: Path,
    packaged: bool = False,
) -> tuple[Path, bool]:
    preferred = (
        settings.log_dir.resolve()
        if settings.log_dir is not None
        else resolve_data_paths().logs.resolve()
        if packaged
        else install_dir.resolve() / "logs"
    )
    if _writable(preferred):
        return preferred, False
    fallback = resolve_data_paths().logs.resolve()
    if not _writable(fallback):
        raise OSError(f"ログ保存先へ書き込めません: {preferred}; fallback={fallback}")
    return fallback, True


def configure_gui_logging(*, install_dir: Path, packaged: bool = False) -> GuiLoggingStatus:
    global _STATUS
    settings = load_logging_settings()
    selected, fell_back = resolve_gui_log_dir(settings, install_dir=install_dir, packaged=packaged)
    deleted, deleted_bytes = _cleanup(
        selected,
        retention_days=settings.retention_days,
        max_bytes=settings.max_bytes,
        raw_max_bytes=settings.raw_max_bytes,
    )
    handler = RotatingFileHandler(
        selected / APP_LOG_NAME,
        maxBytes=APP_LOG_MAX_BYTES,
        backupCount=APP_LOG_BACKUPS,
        encoding="utf-8",
    )
    handler.setFormatter(_JsonFormatter())
    root = logging.getLogger()
    # Never set by this module before: the root logger's default level is
    # WARNING, so every existing `.info(...)` call below (and every stage
    # marker `log_stage()` emits) was being silently dropped before the
    # instrumentation added in Phase 5l could show anything.
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    _STATUS = GuiLoggingStatus(selected, fell_back, settings.raw_subprocess_logs)
    if fell_back:
        logging.getLogger(__name__).warning("ログ保存先をユーザーデータ領域へ退避しました。")
    if settings.raw_subprocess_logs:
        logging.getLogger(__name__).warning(
            "生のサブプロセス出力ログが有効です。文字起こし本文が含まれる可能性があります。"
        )
    if deleted:
        logging.getLogger(__name__).info(
            "ログ保持ポリシーにより%dファイル (%d bytes) を削除しました。",
            deleted,
            deleted_bytes,
        )
    return _STATUS


def active_gui_log_dir() -> Path | None:
    """The actual handler location, without creating or probing any path."""
    return None if _STATUS is None else _STATUS.log_dir


def gui_logging_status(*, install_dir: Path) -> GuiLoggingStatus:
    if _STATUS is not None:
        return _STATUS
    settings = load_logging_settings()
    selected, fell_back = resolve_gui_log_dir(settings, install_dir=install_dir)
    return GuiLoggingStatus(selected, fell_back, settings.raw_subprocess_logs)


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".utteran-gui-write-test-{os.getpid()}-{sys.version_info.minor}"
        with probe.open("x", encoding="utf-8"):
            pass
        probe.unlink()
        return True
    except OSError:
        return False


def _positive_int(value: object, default: int) -> int:
    try:
        parsed = int(str(value))
    except ValueError:
        return default
    return parsed if parsed > 0 else default


def _cleanup(
    root: Path, *, retention_days: int, max_bytes: int, raw_max_bytes: int
) -> tuple[int, int]:
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    deleted = 0
    deleted_bytes = 0
    files = [path for path in root.rglob("*") if path.is_file()]
    for path in files:
        if datetime.fromtimestamp(path.stat().st_mtime, UTC) < cutoff:
            size = path.stat().st_size
            path.unlink(missing_ok=True)
            deleted += 1
            deleted_bytes += size
    raw_root = root / "raw"
    raw_files = [path for path in root.rglob("*") if path.is_file() and raw_root in path.parents]
    count, size = _trim(raw_files, raw_max_bytes)
    deleted += count
    deleted_bytes += size
    regular = [path for path in root.rglob("*") if path.is_file() and raw_root not in path.parents]
    count, size = _trim(regular, max_bytes)
    return deleted + count, deleted_bytes + size


def _trim(files: list[Path], maximum: int) -> tuple[int, int]:
    total = sum(path.stat().st_size for path in files)
    deleted = 0
    deleted_bytes = 0
    for path in sorted(files, key=lambda item: item.stat().st_mtime):
        if total <= maximum:
            break
        size = path.stat().st_size
        path.unlink(missing_ok=True)
        total -= size
        deleted += 1
        deleted_bytes += size
    return deleted, deleted_bytes
