"""Admin web : équilibrage des passifs (08/12/2026, demande de l'auteur) —
chaque passif mesuré par contexte de combat, pour repérer une pièce cassée
selon l'usage avant qu'une méta ne s'installe."""

import pytest

from webapp.admin.routers.passives_router import balance
from tests.webapp.test_admin_content_crud import _same_origin  # noqa: F401  (fixture)
from tests.webapp.test_admin_pages_smoke import client  # noqa: F401  (fixture)

pb = balance()


def test_verdict_hors_norme_et_selon_l_usage():
    v = pb.verdict({"court": {"share": 0.65, "team": 0.84}, "raid": {"share": 0.0, "team": 0.01},
                    "defi": {"share": None, "team": None}})
    assert v["level"] == "outlier" and v["where"] == "court" and v["context_dependent"]
    assert pb.verdict({"zone": {"share": 0.05, "team": 0.1}})["level"] == "ok"
    assert pb.verdict({"zone": {"share": None, "team": None}})["level"] == "na"


def test_la_frappe_d_ouverture_ressort_en_combat_court_pas_au_raid():
    cells = pb.measure("first_strike_crit", 50)
    assert pb.best_gain(cells["court"]) > pb.STRONG
    assert abs(pb.best_gain(cells["raid"])) < 0.10


@pytest.fixture
def result_file(tmp_path, monkeypatch):
    path = tmp_path / "passive_balance.json"
    monkeypatch.setattr(pb, "RESULT_PATH", path)
    monkeypatch.setattr(pb.save, "__defaults__", (path,))
    monkeypatch.setattr(pb.load, "__defaults__", (path,))
    return path


def test_page_sans_calcul(client, result_file):
    r = client.get("/admin/passifs")
    assert r.status_code == 200 and "Aucun calcul" in r.text


def test_page_avec_un_calcul(client, result_file):
    cells = {"court": {"share": 0.65, "team": 0.84}, "raid": {"share": 0.0, "team": 0.01}}
    pb.save({"computed_at": "2026-12-08T12:00:00+00:00", "level": 50, "seeds": 80, "raid_seeds": 12,
             "seconds": 29, "thresholds": {}, "economy": [],
             "contexts": [{"code": "court", "label": "Zone — combat court", "desc": ""},
                          {"code": "raid", "label": "Raid", "desc": ""}],
             "rows": [{"code": "first_strike_crit", "name": "Frappe d'ouverture", "kind": "offense",
                       "description": "", "holder": "dps",
                       "item": {"code": "surin_dentele", "name": "Surin dentelé", "mob": "Gobelin assassin"},
                       "cells": cells, "verdict": pb.verdict(cells)}]})
    r = client.get("/admin/passifs")
    assert r.status_code == 200
    assert "Frappe d&#39;ouverture" in r.text or "Frappe d'ouverture" in r.text
    assert "Surin dentelé" in r.text and "+84 %" in r.text and "Hors norme" in r.text


def test_recalculer_lance_le_calcul_une_seule_fois(client, _same_origin, monkeypatch):
    from webapp.admin.routers import passives_router as pr

    started = []
    monkeypatch.setattr(pr, "_run", lambda level: started.append(level))
    monkeypatch.setitem(pr._job, "running", False)
    r = client.post("/admin/passifs/run", data={"level": "48"}, follow_redirects=False)
    assert r.status_code == 303 and pr._job["level"] == 50   # niveau proposé le plus proche
    assert not pr.start(50)                                    # déjà en cours : pas de second calcul
    pr._job["running"] = False
