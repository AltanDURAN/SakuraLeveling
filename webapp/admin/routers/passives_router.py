"""Admin : ÉQUILIBRAGE DES PASSIFS (08/12/2026, demande de l'auteur).

Chaque passif d'équipement mesuré dans chaque contexte de combat (zone,
combat court, meute, raid, défi) par `scripts.passive_balance` : ce qu'il
rapporte à son porteur (part de la contribution) et à son groupe. Repère une
pièce « cassée selon l'usage » avant qu'une méta ne s'installe (le Surin
dentelé valait ×2 en zone et rien au raid).

Le calcul (~30 s) tourne dans un fil à part ; la page montre le dernier
résultat (`var/passive_balance.json`) et qui porte chaque passif en vrai.
"""

from __future__ import annotations

import logging
import threading

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select

from app.infrastructure.db.models.item_model import ItemDefinitionModel
from app.infrastructure.db.models.gear_model import PlayerGearModel
from app.infrastructure.db.session import get_db_session
from webapp.admin._shared import get_templates
from webapp.admin.auth import AdminUser, require_admin

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/passifs", tags=["admin-passives"])

LEVELS = (20, 35, 50, 65, 80, 100)
EPIC_OR_BETTER = ("epic", "legendary", "mythic")

#: État du calcul en cours (un seul à la fois, partagé entre les requêtes).
_job: dict = {"running": False, "done": 0, "total": 0, "level": None, "error": ""}
_lock = threading.Lock()


def balance():
    """Le module `scripts/passive_balance.py`, chargé par son chemin."""
    import importlib.util
    import sys
    from pathlib import Path

    module = sys.modules.get("passive_balance")
    if module is None:
        path = Path(__file__).resolve().parents[3] / "scripts" / "passive_balance.py"
        spec = importlib.util.spec_from_file_location("passive_balance", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["passive_balance"] = module
        spec.loader.exec_module(module)
    return module


def _run(level: int) -> None:
    pb = balance()

    def progress(done: int, total: int) -> None:
        _job.update(done=done, total=total)

    try:
        pb.save(pb.compute(level, progress=progress))
    except Exception as exc:  # noqa: BLE001 — l'erreur est montrée sur la page
        _logger.exception("calcul de l'équilibrage des passifs")
        _job["error"] = str(exc)
    finally:
        _job["running"] = False


def start(level: int) -> bool:
    """Lance le calcul en arrière-plan ; False s'il en tourne déjà un."""
    with _lock:
        if _job["running"]:
            return False
        _job.update(running=True, done=0, total=0, level=level, error="")
    threading.Thread(target=_run, args=(level,), name="passive-balance", daemon=True).start()
    return True


def worn_by() -> dict[str, dict[str, int]]:
    """{passif: {"worn": joueurs qui le portent (épique ou mieux), "owned": joueurs
    qui en ont un exemplaire épique ou mieux}} — en vrai, dans la base."""
    out: dict[str, dict[str, int]] = {}
    with get_db_session() as session:
        rows = session.execute(
            select(ItemDefinitionModel.passive, PlayerGearModel.equipped_slot.is_not(None),
                   func.count(func.distinct(PlayerGearModel.player_id)))
            .join(ItemDefinitionModel, ItemDefinitionModel.id == PlayerGearModel.item_definition_id)
            .where(ItemDefinitionModel.passive.is_not(None), ItemDefinitionModel.passive != "",
                   PlayerGearModel.rarity.in_(EPIC_OR_BETTER))
            .group_by(ItemDefinitionModel.passive, PlayerGearModel.equipped_slot.is_not(None))
        ).all()
    for passive, equipped, players in rows:
        entry = out.setdefault(passive, {"worn": 0, "owned": 0})
        entry["worn" if equipped else "owned"] += players
    return out


@router.get("", response_class=HTMLResponse)
async def passives_page(request: Request, user: AdminUser = Depends(require_admin)):
    pb = balance()

    result = pb.load()
    return get_templates().TemplateResponse(
        request, "admin/passives.html",
        context={"user": user, "result": result, "worn": worn_by(), "job": dict(_job),
                 "levels": LEVELS, "default_level": (result or {}).get("level", pb.DEFAULT_LEVEL),
                 "thresholds": {"strong": pb.STRONG, "outlier": pb.OUTLIER, "spread": pb.SPREAD}},
    )


@router.post("/run")
async def run(request: Request, user: AdminUser = Depends(require_admin)):
    form = await request.form()
    try:
        level = int(form.get("level", 50))
    except (TypeError, ValueError):
        level = 50
    level = min(LEVELS, key=lambda lv: abs(lv - level))
    if start(level):
        _logger.info("Admin %s relance l'équilibrage des passifs (niveau %s)", user.discord_id, level)
    return RedirectResponse("/admin/passifs", status_code=303)


@router.get("/status")
async def status(user: AdminUser = Depends(require_admin)):
    return JSONResponse(dict(_job))
