"""Loader des épreuves de rang — cache module-level, comme les autres."""

from __future__ import annotations

import json
from pathlib import Path

from app.domain.services.rank_trial_service import GuardianStats, RankTrial

CONTENT_PATH = (
    Path(__file__).resolve().parents[2]
    / "infrastructure"
    / "content"
    / "rank_trials.json"
)

_cache: dict | None = None


def _raw() -> dict:
    global _cache
    if _cache is None:
        with CONTENT_PATH.open("r", encoding="utf-8") as fh:
            _cache = json.load(fh)
    return _cache


def clear_cache() -> None:
    global _cache
    _cache = None


def list_trials() -> list[RankTrial]:
    out: list[RankTrial] = []
    closed = {str(r) for r in _raw().get("closed_ranks", [])}
    for entry in _raw().get("trials", []):
        g = entry.get("guardian") or {}
        out.append(
            RankTrial(
                rank=str(entry.get("rank", "")),
                required_power=int(entry.get("required_power", 0)),
                guardian=GuardianStats(
                    name=str(g.get("name", "Gardien")),
                    lore=str(g.get("lore", "")),
                ),
                level=int(entry.get("level", 1)),
                thresholds={str(k): int(v) for k, v in (entry.get("thresholds") or {}).items()},
                closed=str(entry.get("rank", "")) in closed,
            )
        )
    return out


def retry_cooldown_minutes() -> int:
    """Attente après un échec. 10 min depuis le 03/12/2026 (demande de
    l'auteur, avant 6 h) ; `retry_cooldown_hours` reste lu par compatibilité."""
    raw = _raw()
    if "retry_cooldown_minutes" in raw:
        return int(raw["retry_cooldown_minutes"])
    return int(raw.get("retry_cooldown_hours", 6)) * 60


def retry_cooldown_label() -> str:
    """« 10 min », « 6 h », « 1 h 30 »."""
    minutes = retry_cooldown_minutes()
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h" + (f" {rest:02d}" if rest else "")
