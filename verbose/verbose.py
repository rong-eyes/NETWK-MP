from __future__ import annotations

import sys
import threading
from datetime import datetime
from typing import Any

_lock = threading.Lock()
_enabled: bool = False


def set_verbose(enabled: bool) -> None:
    global _enabled
    with _lock:
        _enabled = bool(enabled)


def is_verbose() -> bool:
    return _enabled


def _timestamp() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def _format_msg_type(msg_type: Any) -> str:
    if hasattr(msg_type, "name"):
        return str(msg_type.name)
    return str(msg_type)


def _emit(line: str, *, force: bool = False) -> None:
    if not force and not _enabled:
        return
    with _lock:
        print(line, file=sys.stdout, flush=True)


def packet(
    direction: str,
    peer: str,
    msg_type: Any,
    seq: int,
    detail: str = "",
) -> None:
    if not _enabled:
        return
    mtype = _format_msg_type(msg_type)
    suffix = f" | {detail}" if detail else ""
    _emit(f"[{_timestamp()}] [{direction:<5}] peer={peer:<14} type={mtype:<18} seq={seq}{suffix}")


def info(tag: str, message: str) -> None:
    if not _enabled:
        return
    _emit(f"[{_timestamp()}] [INFO ] [{tag:<8}] {message}")


def warn(tag: str, message: str) -> None:
    if not _enabled:
        return
    _emit(f"[{_timestamp()}] [WARN ] [{tag:<8}] {message}")


def error(tag: str, message: str) -> None:
    _emit(f"[{_timestamp()}] [ERROR] [{tag:<8}] {message}", force=True)
