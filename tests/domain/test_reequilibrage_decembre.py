"""Rééquilibrage monstre par monstre du 04/12/2026 (décisions de l'auteur) :
les mécaniques nouvelles. Les valeurs changées des passifs sont vérifiées
dans `test_gear_passives_combat` / `_zones`."""

from app.domain.services.gear_service import gear_stats
from app.domain.services.mob_ability_service import (
    MOB_ABILITIES,
    get_mob_abilities,
    get_mob_ability_summary,
    seasoned,
)
from app.domain.services.rank_trial_service import GuardianStats, RankTrial, RankTrialService
from tests.domain.test_gear_passives_combat import fight, logs, member, mob, tanked_hp


def _hits(result) -> list[int]:
    return [int(x.split("−")[1].split()[0]) for t in result.turn_logs
            for x in t.mob_action.split(" · ") if "−" in x]


# --------------------------------------------------------------- monstres --
def test_la_momie_ralentit_tout_le_groupe_des_le_debut():
    # Monstre à vitesse 4 (agit au 25e tick) ; joueurs à 10 : d'ordinaire ils
    # agissent au 10e tick, ralentis de 75 % (jauge +3) seulement au 34e.
    abilities = get_mob_abilities("momie")
    party = [member(1, speed=10, max_hp=100_000), member(2, speed=10, max_hp=100_000)]
    res = fight(party, mob(speed=4), max_turns=3, mob_abilities=abilities)
    assert "tout le groupe est ralenti de 75 %" in res.turn_logs[0].mob_action
    assert "frappe" in res.turn_logs[1].mob_action and not res.turn_logs[1].player_actions
    plain = fight([member(1, speed=10), member(2, speed=10)], mob(speed=4), max_turns=3)
    assert plain.turn_logs[0].player_actions


def test_le_fantome_est_insensible_au_contrecoup():
    # DEF 300 contre ATK 100 : 100 de contrecoup d'ordinaire.
    plain = fight([member(speed=1, defense=300)], mob(speed=100, attack=100), max_turns=2)
    ghost = fight([member(speed=1, defense=300)], mob(speed=100, attack=100), max_turns=2,
                  mob_abilities=get_mob_abilities("fantome"))
    assert "contrecoup" in logs(plain) or plain.contributions[0].damage_dealt > 0
    assert ghost.contributions[0].damage_dealt == 0


def test_l_ours_divise_la_defense_par_deux_sans_limite():
    res = fight([member(speed=1, defense=160, max_hp=100_000)], mob(speed=100, attack=200), max_turns=5,
                mob_abilities=MOB_ABILITIES["ours_colosse"])   # sans l'aguerri
    # DEF 160 → 80 → 40 → 20 → 10 : dégâts 50 (plancher 25 %), 120, 160, 180, 190.
    assert _hits(res)[:5] == [50, 120, 160, 180, 190]


def test_le_serpent_ignore_la_provocation_et_empoisonne_tout_le_monde():
    party = [member(i, speed=1, max_hp=100_000) for i in (1, 2, 3)]
    res = fight(party, mob(speed=100, attack=50), max_turns=3,
                mob_abilities=get_mob_abilities("serpent_des_racines"))
    # Trois coups, trois joueurs différents : chacun empoisonné une fois.
    assert all(tanked_hp(res, pid) > 0 for pid in (1, 2, 3))


def test_l_assassin_frappe_en_super_critique():
    # ATK 100, dégâts critiques 150 : super-critique = ×1,5 ×1,5 = 225.
    res = fight([member(speed=1, defense=0, max_hp=100_000)], mob(speed=1, attack=100, crit_damage=150),
                max_turns=1, mob_abilities=get_mob_abilities("gobelin_assassin"))
    assert "225 dégâts (SUPER-CRIT)" in logs(res)


# ------------------------------------------------------------ équipement --
def test_fendoir_vitesse_seulement_au_mythique():
    base = {"attack_pct": 10, "speed": {"mythic": 2}}
    assert gear_stats(base, "legendary") == {"attack_pct": 40}
    assert gear_stats(base, "mythic") == {"attack_pct": 55, "speed": 2}
    assert gear_stats(base, "common") == {"attack_pct": 10}


# ---------------------------------------------------------------- épreuve --
def test_une_epreuve_fermee_ne_se_tente_pas():
    trial = RankTrial(rank="B", required_power=10, guardian=GuardianStats("G", ""), level=50,
                      thresholds={"dps": 1}, closed=True)
    elig = RankTrialService([trial], ["F", "C", "B"]).evaluate("C", power=10**6)
    assert not elig.can_attempt and "B" in elig.blocked_reason


def test_le_rang_b_est_ferme():
    from app.infrastructure.rank_trials import rank_trial_loader

    closed = {t.rank for t in rank_trial_loader.list_trials() if t.closed}
    assert closed == {"B"}


# ------------------------------------------------- aguerris (zones E → C) --
def test_aguerris_par_palier_de_zone():
    assert seasoned("slime") == {} and seasoned("gobelin_superieur") == {}
    assert seasoned("squelette")["armor_pierce"] == 5
    assert seasoned("cerbere") == {"armor_pierce": 10, "recoil_resist": 10, "elemental_resist": 10, "crit_resist": 10}
    assert seasoned("aigle_tempete")["elemental_resist"] == 15
    assert "Aguerri : ses coups ignorent 15 %" in get_mob_ability_summary("loup_sacre")


def test_aguerri_ignore_l_armure_et_resiste():
    edge = {"seasoned": {"armor_pierce": 10, "recoil_resist": 10, "elemental_resist": 10}}
    # Armure : DEF 100 → 90 contre ATK 200 : 110 au lieu de 100.
    res = fight([member(speed=1, defense=100, max_hp=100_000)], mob(speed=100, attack=200), max_turns=1,
                mob_abilities=edge)
    assert _hits(res)[0] == 110
    # Élémentaire : ×1,3 puis −10 %.
    plain = fight([member()], mob(), max_turns=1, elemental_mult_by_player={1: 1.3})
    tough = fight([member()], mob(), max_turns=1, elemental_mult_by_player={1: 1.3}, mob_abilities=edge)
    assert tough.contributions[0].damage_dealt == round(plain.contributions[0].damage_dealt * 0.9)
    # Contrecoup : DEF 300 contre ATK 100 → 100, réduit à 90.
    hit = fight([member(speed=1, defense=300)], mob(speed=100, attack=100), max_turns=1,
                mob_abilities={"seasoned": {"recoil_resist": 10}})
    assert hit.contributions[0].damage_dealt == 90


# ------------------------------------------------- force « seul » (05/12) --
def test_force_seul_deterministe_et_sans_effet_sur_le_hasard():
    import random

    from app.domain.services.party_combat_rules import EnemySetup
    from app.domain.services.solo_strength import solo_strengths

    party = [member(1, attack=200, speed=20, max_hp=5000), member(2, attack=5, speed=1, max_hp=100)]
    enemies = [EnemySetup(mob=mob(max_hp=2000, current_hp=2000, attack=60, speed=10))]
    random.seed(42)
    before = random.random()
    random.seed(42)
    a = solo_strengths(party, enemies)
    after = random.random()
    assert before == after                     # le générateur est rendu intact
    assert a == solo_strengths(party, enemies)  # tirages fixes
    assert a[1] > 1.0 > a[2] >= 0.0             # le fort gagne seul, le faible non



def test_aguerri_resiste_aux_critiques():
    # 07/12/2026 : 100 % de critique contre un monstre aguerri de zone C (15 %) → 85 %.
    hits = crits = 0
    for seed in range(400):
        res = fight([member(crit_chance=100)], mob(), max_turns=1, seed=seed,
                    mob_abilities={"seasoned": {"crit_resist": 15}})
        hits += 1
        crits += "(CRIT)" in logs(res)
    assert 0.80 < crits / hits < 0.90
