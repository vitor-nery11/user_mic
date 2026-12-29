from __future__ import annotations

import logging
import os
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


class _MemoryRingLogHandler(logging.Handler):
    """Buffer circular em memória para evitar reler o arquivo de log a cada consulta."""

    def __init__(self, maxlen: int = 500) -> None:
        super().__init__()
        self.lines: deque[str] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except Exception:
            self.handleError(record)


_active_ring_handler: _MemoryRingLogHandler | None = None
_active_log_file: Path | None = None


def get_default_log_dir() -> Path:
    env_dir = os.environ.get("CELULAR_MIC_LOG_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".local" / "share" / "celular-mic" / "logs"


def setup_logging(
    debug: bool = False,
    log_dir: Path | None = None,
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 5,
) -> Path:
    """Configura logging no console, em buffer circular em memória e em arquivo rotativo (UTF-8)."""
    global _active_ring_handler, _active_log_file

    target_dir = log_dir or get_default_log_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / "celular-mic.log"

    level = logging.DEBUG if debug else logging.INFO
    formatter = logging.Formatter(LOG_FORMAT)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Evita duplicar handlers se setup_logging for chamado novamente
    for existing in list(root_logger.handlers):
        if getattr(existing, "_celular_mic_handler", False):
            root_logger.removeHandler(existing)
            existing.close()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    console_handler._celular_mic_handler = True  # type: ignore[attr-defined]

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    file_handler._celular_mic_handler = True  # type: ignore[attr-defined]

    ring_handler = _MemoryRingLogHandler(maxlen=500)
    ring_handler.setLevel(level)
    ring_handler.setFormatter(formatter)
    ring_handler._celular_mic_handler = True  # type: ignore[attr-defined]

    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(ring_handler)

    _active_ring_handler = ring_handler
    _active_log_file = log_file

    return log_file


def read_recent_logs(limit: int = 100, log_dir: Path | None = None) -> tuple[Path, list[str]]:
    """Lê as últimas linhas do buffer em memória (ou do arquivo como fallback)."""
    safe_limit = max(1, min(limit, 500))
    log_file = (log_dir or get_default_log_dir()) / "celular-mic.log"

    if (
        log_dir is None
        and _active_ring_handler is not None
        and _active_log_file == log_file
        and _active_ring_handler.lines
    ):
        return log_file, list(_active_ring_handler.lines)[-safe_limit:]

    if not log_file.exists():
        return log_file, []
    content = log_file.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines()
    return log_file, lines[-safe_limit:]
