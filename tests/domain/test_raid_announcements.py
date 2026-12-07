"""Annonces du raid (07/12/2026, décision de l'auteur) : fermeture des
inscriptions, teaser 5 min avant, décompte 30 s avant, réouverture à minuit."""

from datetime import date, datetime

from app.bot.embeds import raid_announcements as ra
from app.domain.services import pacing_service as ps

RAID = ps.RaidPacing()   # assaut 21 h, fermeture 10 min avant
DAY = date(2026, 12, 8)


def _at(h, m, s=0):
    return datetime(2026, 12, 8, h, m, s, tzinfo=ps.PARIS)


def test_heures_des_annonces():
    t = ps.raid_announcement_times(RAID, DAY)
    assert t["close"] == _at(20, 50) and t["teaser"] == _at(20, 55)
    assert t["countdown"] == _at(20, 59, 30) and t["reopen"] == _at(0, 0)


def test_chaque_annonce_une_seule_fois_et_pas_en_retard():
    done = set()
    assert ps.raid_announcement_due(RAID, _at(20, 49, 59), done) is None
    assert ps.raid_announcement_due(RAID, _at(20, 50, 3), done) == "close"
    done.add((DAY, "close"))
    assert ps.raid_announcement_due(RAID, _at(20, 50, 8), done) is None
    assert ps.raid_announcement_due(RAID, _at(20, 59, 31), done) == "countdown"
    # Bot redémarré trop tard : l'annonce manquée n'est plus faite.
    assert ps.raid_announcement_due(RAID, _at(20, 53), done) is None
    assert ps.raid_announcement_due(RAID, _at(0, 0, 4), done) == "reopen"


def test_textes():
    role = "<@&1>"
    assert "closes" in ra.close_text(role, "Titan", "21h", ["A", "B"]) and "**A** et **B**" in ra.close_text(role, "Titan", "21h", ["A", "B"])
    assert "Personne" in ra.close_text(role, "Titan", "21h", [])
    assert "100 000 PV" in ra.teaser_text(role, "Titan", "21h", ["A"], 100000)
    assert "30 secondes" in ra.countdown_text(role, 30) and "1 seconde !" in ra.countdown_text(role, 1)
    assert "PARTI" in ra.countdown_text(role, 0)
    assert "20h50" in ra.reopen_text(role, "Titan", 5, 10, "20h50", "21h")
    assert all(t.startswith(role) for t in (ra.close_text(role, "T", "21h", []), ra.countdown_text(role, 5)))
