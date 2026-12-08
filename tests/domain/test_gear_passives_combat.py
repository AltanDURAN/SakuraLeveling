"""Un test par passif d'équipement (moteur de combat de groupe).

Chaque test met en place la situation qui déclenche le passif, puis compare au
même combat sans lui. Les tirages aléatoires sont neutralisés (crit/esquive à
0 % ou 100 %) ou mesurés statistiquement.
"""

import random
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.domain.entities.mob_definition import MobDefinition
from app.domain.services.combat_passives import CombatPassives
from app.domain.services.party_combat_service import PartyCombatService
from app.domain.value_objects.stats import Stats

NOW = datetime.now(UTC)


def stats(**kw) -> Stats:
    base = dict(max_hp=1000, attack=100, defense=20, speed=10, crit_chance=0,
                crit_damage=200, dodge=0, hp_regeneration=0, mana_max=100_000, mana_regeneration=0)
    base.update(kw)
    return Stats(**base)


def mob(**kw) -> MobDefinition:
    base = dict(id=1, code="m", name="Monstre", description="", image_name="", family="",
                max_hp=100_000, current_hp=100_000, attack=80, defense=10, speed=10,
                crit_chance=0, crit_damage=150, dodge=0, hp_regeneration=0,
                xp_reward=0, gold_reward=0, spawn_weight=1, loot_table=[],
                created_at=NOW, updated_at=NOW, element="")
    base.update(kw)
    return MobDefinition(**base)


def member(pid=1, **kw):
    st = stats(**kw)
    return {"player_id": pid, "user_id": pid, "name": f"J{pid}", "avatar_url": "",
            "stats": st, "current_hp": st.max_hp, "max_hp": st.max_hp,
            "current_mana": st.mana_max, "mana_max": st.mana_max}   # réserve « illimitée »


def gear(*codes, **kw) -> CombatPassives:
    return CombatPassives(gear=frozenset(codes), **kw)


def fight(party, m, passives=None, **kw):
    random.seed(kw.pop("seed", 0))
    return PartyCombatService().fight_party_vs_mob(
        party, m, passives_by_player=passives or {}, **kw)


def dealt(result, pid=1) -> int:
    return next(c.damage_dealt for c in result.contributions if c.player_id == pid)


def tanked_hp(result, pid=1) -> int:
    c = next(c for c in result.contributions if c.player_id == pid)
    return c.max_hp - c.final_hp


def logs(result) -> str:
    return "\n".join(f"{t.mob_action} {' '.join(t.player_actions)}" for t in result.turn_logs)


# ------------------------------------------------------------- offensifs --
def test_frappe_d_ouverture_premiere_attaque_critique():
    without = fight([member()], mob(), max_turns=1)
    with_ = fight([member()], mob(), {1: gear("first_strike_crit")}, max_turns=1)
    assert dealt(without) == 100 - 10
    assert dealt(with_) == 200 - 10           # critique forcé (×2)
    assert "(CRIT)" in logs(with_)


def test_frappe_d_ouverture_deja_critique_fait_25_pourcent_de_plus():
    # 08/12/2026 : plus de super-critique (×2 ×2 = 400) — ×2 puis +25 %.
    res = fight([member(crit_chance=100)], mob(), {1: gear("first_strike_crit")}, max_turns=1)
    assert dealt(res) == 250 - 10


def test_les_degats_en_trop_ne_comptent_pas_dans_la_contribution():
    # Coup de 990 sur un monstre à 300 PV : 300 comptés (la part d'or suit
    # les dégâts UTILES), le chiffre affiché reste le coup entier.
    res = fight([member(attack=1000)], mob(max_hp=300, current_hp=300), max_turns=1)
    assert dealt(res) == 300
    assert "990" in logs(res)


def test_perce_armure_ignore_quinze_pour_cent_de_defense():
    from app.application.services.combat_passives_resolver import with_gear_passives

    class Item:
        rarity = "epic"
        item_definition = type("D", (), {"passive": "armor_pierce"})()

    merged = with_gear_passives(CombatPassives(), [Item()])
    assert merged.armor_penetration_pct == 15 and merged.has("armor_pierce")
    res = fight([member()], mob(defense=60), {1: merged}, max_turns=1)
    assert dealt(res) == 100 - 51


def test_executeur_sous_cinquante_pour_cent():
    m = mob(max_hp=100_000, current_hp=40_000)
    assert dealt(fight([member()], m, {1: gear("executioner")}, max_turns=1)) == round(90 * 1.25)   # +25 % (04/12/2026)
    healthy = mob()
    assert dealt(fight([member()], healthy, {1: gear("executioner")}, max_turns=1)) == 90


def test_tueur_de_boss():
    p = {1: gear("boss_slayer")}
    assert dealt(fight([member()], mob(), p, max_turns=1, mob_is_boss=True)) == round(90 * 1.15)
    assert dealt(fight([member()], mob(), p, max_turns=1)) == 90


def test_fureur_montante_plafonnee():
    res = fight([member(speed=1000)], mob(speed=1), {1: gear("rising_fury")}, max_turns=30)
    hits = [int(a.split("inflige ")[1].split()[0]) for t in res.turn_logs
            for a in t.player_actions if "inflige" in a]
    assert hits[0] == 90 and hits[1] == 91           # +1 % d'ATK
    assert max(hits) == 125 - 10                      # plafond +25 % (04/12/2026)


def test_puissance_elementaire():
    p = {1: gear("elemental_power")}
    base = dealt(fight([member()], mob(), {1: gear()}, max_turns=1,
                       elemental_mult_by_player={1: 1.3}))
    boosted = dealt(fight([member()], mob(), p, max_turns=1, elemental_mult_by_player={1: 1.3}))
    assert boosted == round(base * 1.20)              # +20 % (04/12/2026)


def test_puissance_elementaire_resiste_aussi():
    # 04/12/2026 (décision de l'auteur) : −20 % des dégâts élémentaires reçus.
    m = mob(speed=100, attack=300)
    plain = fight([member(speed=1)], m, max_turns=1, incoming_elemental_mult_by_player={1: 1.5})
    res = fight([member(speed=1)], m, {1: gear("elemental_power")}, max_turns=1,
                incoming_elemental_mult_by_player={1: 1.5})
    assert tanked_hp(res) == round(tanked_hp(plain) * 0.80)


def test_coup_double_environ_dix_pour_cent():
    procs = attacks = 0
    for seed in range(200):
        res = fight([member()], mob(), {1: gear("double_strike")}, max_turns=40, seed=seed)
        text = logs(res)
        procs += text.count("Coup double")
        attacks += text.count("inflige") - text.count("Coup double")
    assert 0.06 < procs / attacks < 0.14


# ------------------------------------------------------------- défensifs --
def test_garde_de_l_exil_annule_la_premiere_attaque():
    res = fight([member(speed=1)], mob(speed=100), {1: gear("first_hit_ward")}, max_turns=2)
    assert "coup annulé" in logs(res)
    plain = fight([member(speed=1)], mob(speed=100), max_turns=2)
    assert tanked_hp(res) < tanked_hp(plain)


def test_bandelettes_reduisent_les_critiques_recus():
    m = mob(crit_chance=100, crit_damage=200, speed=100)
    with_ = fight([member(speed=1)], m, {1: gear("crit_ward")}, max_turns=1)
    without = fight([member(speed=1)], m, max_turns=1)
    assert tanked_hp(with_) == round(tanked_hp(without) * 0.50)   # −50 % (04/12/2026)


def test_peau_de_pierre_fait_monter_la_defense():
    res = fight([member(speed=1, defense=100, max_hp=100_000)], mob(speed=100, attack=300),
                {1: gear("stone_skin")}, max_turns=40)
    hits = [int(x.split("−")[1].split()[0]) for t in res.turn_logs
            for x in t.mob_action.split(" · ") if "−" in x]
    assert hits[0] == 200 and hits[1] == 199 and min(hits) == 300 - 125   # DEF +25 % max (04/12/2026)


def test_rempart_du_damne_double_la_defense_contre_la_premiere_attaque():
    # 04/12/2026 (Égide du Damné, remplace Épines) : DEF 100 → 200 contre le
    # premier coup (ATK 300 : 100 puis 200 de dégâts), puis normale.
    m = mob(speed=100, attack=300)
    res = fight([member(speed=1, defense=100, max_hp=100_000)], m, {1: gear("damned_aegis")}, max_turns=3)
    hits = [int(x.split("−")[1].split()[0]) for t in res.turn_logs
            for x in t.mob_action.split(" · ") if "−" in x]
    assert hits[:2] == [100, 200]


def test_premiere_attaque_un_seul_passif_dans_l_ordre():
    # Pas de l'ombre > Garde de l'exil > Rempart du Damné (décision de l'auteur, 04/12/2026).
    m = mob(speed=100, attack=300)
    all3 = gear("shadow_step", "first_hit_ward", "damned_aegis")
    res = fight([member(speed=1, defense=100, max_hp=100_000)], m, {1: all3}, max_turns=2)
    hits = [x for t in res.turn_logs for x in t.mob_action.split(" · ")]
    # 1re esquivée ; la 2e ni gardée ni doublée, juste −25 % (Pas de l'ombre après une esquive).
    assert "esquive" in hits[0] and "−150" in hits[1]
    two = gear("first_hit_ward", "damned_aegis")
    member_ = member(speed=1, defense=100, max_hp=100_000)
    member_["current_hp"] = 50_000
    res = fight([member_], m, {1: two}, max_turns=2)
    assert res.contributions[0].final_hp == 50_000 + 100 - 200   # garde : soin de 50 % de 200, puis coup plein


def test_riposte_environ_dix_pour_cent():
    procs = hits = 0
    for seed in range(200):
        res = fight([member(speed=1, max_hp=100_000)], mob(speed=100),
                    {1: gear("counter_attack")}, max_turns=40, seed=seed)
        text = logs(res)
        procs += text.count("Riposte")
        hits += text.count(" frappe : ")
    assert 0.06 < procs / hits < 0.14


def test_revenant_revient_a_cinquante_pour_cent_une_fois():
    res = fight([member(speed=1, max_hp=200, defense=0)], mob(speed=100, attack=150),
                {1: gear("undying")}, max_turns=20)
    assert logs(res).count("revient à la vie") == 1


def test_revenant_moitie_des_pv_du_debut_du_combat():
    # Entré à 40 PV sur 1 000 : il revient à 20, pas à 500 (04/12/2026).
    p = member(speed=1, max_hp=1000, defense=0)
    p["current_hp"] = 40
    res = fight([p], mob(speed=100, attack=150), {1: gear("undying")}, max_turns=2)
    hps = [s["current_hp"] for t in res.turn_logs for s in t.players_state]
    assert 20 in hps and max(hps) <= 40


def test_tenacite_partage_le_drapeau_de_tenace():
    from app.application.services.combat_passives_resolver import with_gear_passives

    class Item:
        rarity = "legendary"
        item_definition = type("D", (), {"passive": "tenacity"})()

    assert with_gear_passives(CombatPassives(), [Item()]).last_stand


def test_pare_souffle_divise_les_degats_de_zone():
    party = [member(1, speed=1), member(2, speed=1)]
    m = mob(speed=100)
    with_ = fight(party, m, {1: gear("blast_ward")}, max_turns=1, mob_abilities={"aoe": {}})
    without = fight(party, m, max_turns=1, mob_abilities={"aoe": {}})
    assert tanked_hp(with_, 1) == round(tanked_hp(without, 1) * 0.35)   # −65 % (04/12/2026)
    assert tanked_hp(with_, 2) == tanked_hp(without, 2)


def test_pas_de_l_ombre_apres_une_esquive():
    svc = PartyCombatService()
    svc._passives = {1: gear("shadow_step")}
    svc._party = []
    target = {"player_id": 1, "stats": stats(dodge=100), "hp": 1000, "max_hp": 1000, "shield": 0}
    contributions = {1: type("C", (), {"dodges": 0, "damage_tanked": 0})()}
    _, _, dodged = svc._resolve_mob_hit(mob(), target, contributions, {}, {}, "")
    assert dodged and target["shadow"] and target["shadow_guard"]


def test_defi_commence_en_provocation_avec_moins_quinze_pour_cent():
    party = [member(1, speed=1), member(2, speed=1)]
    res = fight(party, mob(speed=100), {2: gear("taunt_guard")}, max_turns=1)
    assert tanked_hp(res, 2) == round((80 - 20) * 0.85) and tanked_hp(res, 1) == 0


def test_volonte_de_fer_immunise_au_charme():
    party = [member(1, attack=500), member(2)]
    charmed = fight(party, mob(), max_turns=2, mob_abilities={"charm": {}})
    assert "charme J1" in logs(charmed)
    immune = fight(party, mob(), {1: gear("iron_will")}, max_turns=2, mob_abilities={"charm": {}})
    assert "charme J1" not in logs(immune) and "charme J2" in logs(immune)


# ------------------------------------------------------ effets sur l'ennemi --
def test_cri_affaiblissant_non_cumulable():
    party = [member(1, speed=1), member(2, speed=1)]
    one = fight(party, mob(speed=100, attack=220), {1: gear("weakening_cry")}, max_turns=1)
    two = fight(party, mob(speed=100, attack=220),
                {1: gear("weakening_cry"), 2: gear("weakening_cry")}, max_turns=1)
    assert tanked_hp(one, 1) + tanked_hp(one, 2) == 187 - 20   # −15 % (04/12/2026)
    assert tanked_hp(two, 1) + tanked_hp(two, 2) == 187 - 20   # pas −30 %


def test_anti_soin_divise_le_soin_du_chaman():
    m = mob(max_hp=1000, current_hp=1000, speed=10)
    res = fight([member(attack=400, speed=10)], m, {1: gear("anti_heal")}, max_turns=4,
                mob_abilities={"heal_once_below": {"hp_pct": 50}})
    assert "entravé" in logs(res)


def test_mains_guerisseuses_frappent_l_ennemi():
    healer = gear("healing_hands", healer=True)
    party = [member(1, attack=100, speed=10, mana_max=100), member(2, speed=1)]
    party[1]["current_hp"] = 100
    res = fight(party, mob(speed=1), {1: healer}, max_turns=1, tactics_by_player={1: "all_in"})
    # Soin (04/12/2026) : 5 % de 1 000 PV + 20 % de 100 mana = 70, +10 % ⇒ 77 ;
    # 50 % des PV rendus à l'allié frappent le monstre.
    assert dealt(res, 1) == round(77 * 0.50)
