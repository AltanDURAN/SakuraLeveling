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


def test_fiche_recap_montre_tank_et_soutien():
    from types import SimpleNamespace as N
    rows = [N(player_id=1, name="Ruinflex", damage_dealt=15719, damage_tanked=2010, hp_healed=0),
            N(player_id=2, name="TAYUD", damage_dealt=4646, damage_tanked=3456, hp_healed=0),
            N(player_id=3, name="Marylïs", damage_dealt=186, damage_tanked=2125, hp_healed=383)]
    lines, honors = ra.assault_recap_lines(rows)
    assert lines[0].startswith("**Ruinflex**") and "🛡️ 3 456" in lines[1] and "💚 383" in lines[2]
    assert "TAYUD" in honors[0] and "Marylïs" in honors[1]


def test_annonce_d_inscription():
    assert ra.join_text("Ruinflex", "Titan", 1) == "⚔️ **Ruinflex** rejoint la bataille contre **Titan** ! (1 inscrit)"
    assert "3 inscrits · bonus d'équipe **+10 %**" in ra.join_text("A_b", "Titan", 3)
    assert "Rejoindre** juste en dessous" in ra.reopen_text("<@&1>", "Titan", 5, 10, "20h50", "21h")


def test_rappel_dans_le_general():
    assert "<#42>" in ra.general_teaser_text("Titan", 42, 4) and "4 aventuriers vont" in ra.general_teaser_text("Titan", 42, 4)
    assert "1 aventurier va" in ra.general_teaser_text("Titan", 42, 1)
