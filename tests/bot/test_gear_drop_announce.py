"""Annonce dans le salon général de CHAQUE pièce épique ou mieux tombée
(08/12/2026, décision de l'auteur — avant, seulement la première)."""

from types import SimpleNamespace

from app.bot.cogs.encounter_announce import gear_drop_lines


def reward(pid, name, *gear):
    return SimpleNamespace(player_id=pid, name=name, gear=list(gear))


def test_chaque_piece_epique_ou_mieux_est_annoncee():
    rewards = [reward(1, "Ruinflex", ("Surin dentelé", "epic")),
               reward(2, "TAYUD", ("Pavois de granit", "rare")),
               reward(3, "Altan", ("Diadème hurlant", "legendary"))]
    lines = gear_drop_lines(rewards, set(), "Démon cornu")
    assert lines == ["🟣 **Ruinflex** obtient **Surin dentelé** (épique) sur Démon cornu !",
                     "🟠 **Altan** obtient **Diadème hurlant** (légendaire) sur Démon cornu !"]


def test_la_premiere_epique_garde_sa_phrase():
    lines = gear_drop_lines([reward(1, "Marylïs", ("Surin dentelé", "epic"))], {1}, "Gobelin assassin")
    assert lines == ["🟣 **Marylïs** a trouvé sa **première pièce épique** sur Gobelin assassin : "
                     "**Surin dentelé** (épique), son passif s'éveille !"]


def test_rien_sous_l_epique():
    assert gear_drop_lines([reward(1, "A", ("Surin", "rare"))], set(), "Slime") == []
