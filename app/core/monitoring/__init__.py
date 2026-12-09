"""
Filesystem monitoring subsystem.

Components:
  - event_queue : thread-safe bounded queue of raw filesystem events
  - dedup       : event deduplication + in-flight path tracking
  - stability   : download-completion detection (size polling + lock probe)
  - watcher     : Watchdog observer wrapper (platform backend auto-selected)

The user-facing coordinator lives in app/services/monitoring_service.py.
"""
from app.core.monitoring.dedup import EventDeduplicator
from app.core.monitoring.event_queue import EventKind, EventQueue, FileEvent
from app.core.monitoring.stability import StabilityChecker, StableFile
from app.core.monitoring.watcher import WatcherManager

__all__ = [
    "EventDeduplicator",
    "EventKind",
    "EventQueue",
    "FileEvent",
    "StabilityChecker",
    "StableFile",
    "WatcherManager",
]
