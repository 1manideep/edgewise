"""The server behind the live side-by-side race (docs/race-events.md)."""

from __future__ import annotations

from .app import RaceService, build_service, create_race_app
from .backend import BackendError, BriefOutcome, EdgewiseBackend, RaceBackend, RaceSpec, StaticBackend
from .config import ConfigError, RaceConfig, SideBudget
from .engine import Race, RecordStore
from .limits import Admission, DayLedger

__all__ = [
    "Admission",
    "BackendError",
    "BriefOutcome",
    "ConfigError",
    "DayLedger",
    "EdgewiseBackend",
    "Race",
    "RaceBackend",
    "RaceConfig",
    "RaceService",
    "RaceSpec",
    "RecordStore",
    "SideBudget",
    "StaticBackend",
    "build_service",
    "create_race_app",
]
