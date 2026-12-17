from __future__ import annotations

import logging
from pathlib import Path

from celular_mic.core.logging_config import setup_logging


def test_setup_logging_creates_and_writes_rotating_file(tmp_path: Path) -> None:
    log_file = setup_logging(debug=False, log_dir=tmp_path, max_bytes=1024, backup_count=2)
    assert log_file == tmp_path / "celular-mic.log"

    logger = logging.getLogger("celular_mic.test")
    logger.info("Evento de teste no log")

    for handler in logging.getLogger().handlers:
        handler.flush()

    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "Evento de teste no log" in content
