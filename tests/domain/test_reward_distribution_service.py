from app.domain.services.reward_distribution_service import RewardDistributionService
from app.domain.value_objects.player_contribution import PlayerContribution


def _make_contribution(
    player_id: int,
    damage_dealt: int = 0,
    damage_tanked: int = 0,
    hp_healed: int = 0,
    survived: bool = True,
) -> PlayerContribution:
    return PlayerContribution(
        player_id=player_id,
        user_id=player_id * 100,
        name=f"P{player_id}",
        damage_dealt=damage_dealt,
        damage_tanked=damage_tanked,
        hp_healed=hp_healed,
        survived=survived,
        max_hp=100,
        final_hp=100 if survived else 0,
    )


# ---------- Part réelle (07/12/2026) : dégâts + soins + coups pris ----------


def test_part_reelle_additionne_degats_soins_et_coups_pris():
    shares = RewardDistributionService().compute_contribution_shares([
        _make_contribution(1, damage_dealt=300),
        _make_contribution(2, damage_tanked=200),
        _make_contribution(3, hp_healed=100),
        _make_contribution(4),
    ])
    assert shares == {1: 0.5, 2: 200 / 600, 3: 100 / 600, 4: 0.0}


def test_une_esquive_compte_comme_un_coup_pris():
    c = _make_contribution(2, damage_tanked=100)
    c.damage_dodged = 100
    shares = RewardDistributionService().compute_contribution_shares([_make_contribution(1, damage_dealt=200), c])
    assert shares[1] == shares[2] == 0.5


def test_le_soigneur_compte_1_6():
    shares = RewardDistributionService().compute_contribution_shares(
        [_make_contribution(1, damage_dealt=100), _make_contribution(2, hp_healed=100)], healers=[2])
    assert round(shares[2], 4) == round(1.6 / 2.6, 4)


def test_contribution_zero_metrics_falls_back_to_equal():
    shares = RewardDistributionService().compute_contribution_shares(
        [_make_contribution(1), _make_contribution(2), _make_contribution(3)])
    assert all(abs(s - 1 / 3) < 0.001 for s in shares.values())


def test_contribution_dead_players_get_zero_share():
    shares = RewardDistributionService().compute_contribution_shares([
        _make_contribution(1, damage_dealt=100, survived=True),
        _make_contribution(2, damage_dealt=100, survived=False),
    ])
    assert shares[1] == 1.0
    assert shares[2] == 0.0


# ---------- Distribution de l'or ----------


def test_gold_pool_is_fixed_not_scaled_by_party_size():
    service = RewardDistributionService()

    solo = service.distribute_gold(
        mob_gold_reward=50,
        contributions=[_make_contribution(1, damage_dealt=10)],
    )
    duo = service.distribute_gold(
        mob_gold_reward=50,
        contributions=[
            _make_contribution(1, damage_dealt=10),
            _make_contribution(2, damage_dealt=10),
        ],
    )

    # Pool FIXE = 50, PAS ×survivants. Solo prend tout, duo se le partage.
    assert solo[1] == 50
    assert abs(duo[1] - 25) <= 1
    assert abs(duo[2] - 25) <= 1
    assert duo[1] + duo[2] <= 50


def test_gold_versatile_player_gets_more():
    rewards = RewardDistributionService().distribute_gold(
        mob_gold_reward=100,
        contributions=[
            _make_contribution(1, damage_dealt=100, damage_tanked=200),
            _make_contribution(2, damage_dealt=100, damage_tanked=0),
        ],
    )
    # Plancher 25 chacun, puis le reste (50) à 75 % / 25 % — tout le pool est versé.
    assert rewards == {1: 63, 2: 37}


def test_gold_skips_dead_players():
    service = RewardDistributionService()

    rewards = service.distribute_gold(
        mob_gold_reward=100,
        contributions=[
            _make_contribution(1, damage_dealt=50, survived=True),
            _make_contribution(2, damage_dealt=50, survived=False),
        ],
    )

    assert rewards[2] == 0
    # Pool fixe = 100, tout va à l'unique survivant
    assert rewards[1] == 100


def test_gold_no_survivors_returns_zero():
    service = RewardDistributionService()

    rewards = service.distribute_gold(
        mob_gold_reward=100,
        contributions=[
            _make_contribution(1, damage_dealt=10, survived=False),
            _make_contribution(2, damage_dealt=10, survived=False),
        ],
    )

    assert rewards == {1: 0, 2: 0}


def test_gold_zero_reward_returns_zero():
    service = RewardDistributionService()

    rewards = service.distribute_gold(
        mob_gold_reward=0,
        contributions=[_make_contribution(1, damage_dealt=10)],
    )

    assert rewards == {1: 0}


# ---------- Distribution de l'XP ----------


def test_xp_is_equal_for_everyone_no_power_variance():
    service = RewardDistributionService()

    rewards = service.distribute_xp(
        mob_xp_reward=100,
        contributions=[_make_contribution(1), _make_contribution(2)],
    )

    # Aucune variance de puissance : chacun reçoit le montant plein, à égalité.
    assert rewards[1] == 100
    assert rewards[2] == 100


def test_xp_full_amount_to_each_participant_even_in_big_group():
    service = RewardDistributionService()

    rewards = service.distribute_xp(
        mob_xp_reward=250,
        contributions=[_make_contribution(i) for i in range(1, 6)],
    )

    # Groupe de 5 : chacun le plein (l'XP totale créée est ×5, assumé).
    assert all(v == 250 for v in rewards.values())


def test_xp_granted_to_dead_players_too():
    service = RewardDistributionService()

    rewards = service.distribute_xp(
        mob_xp_reward=100,
        contributions=[
            _make_contribution(1, survived=True),
            _make_contribution(2, survived=False),
        ],
    )

    # Le mort gagne l'XP (changement V2) — seul l'or lui est refusé (ailleurs).
    assert rewards[1] == 100
    assert rewards[2] == 100


def test_xp_zero_reward_returns_zero():
    service = RewardDistributionService()

    rewards = service.distribute_xp(
        mob_xp_reward=0,
        contributions=[_make_contribution(1)],
    )

    assert rewards == {1: 0}


# ---------- Plancher d'or (décision de l'auteur, 04/12/2026) ----------
def test_gold_au_moins_une_piece_par_survivant():
    rewards = RewardDistributionService().distribute_gold(
        mob_gold_reward=3,
        contributions=[_make_contribution(i, damage_dealt=10 * i) for i in (1, 2, 3, 4)],
    )
    assert rewards == {1: 1, 2: 1, 3: 1, 4: 1}


def test_gold_un_mort_touche_zero_mais_compte_dans_la_part_egale():
    rewards = RewardDistributionService().distribute_gold(
        mob_gold_reward=100,
        contributions=[
            _make_contribution(1, damage_dealt=1000),
            _make_contribution(2, damage_dealt=0, hp_healed=0),
            _make_contribution(3, damage_dealt=500, survived=False),
            _make_contribution(4, damage_dealt=500, survived=False),
        ],
    )
    # Part égale 100 ÷ 4 = 25, plancher 12 ; le joueur 2 n'a rien fait : 12 quand même.
    assert rewards[3] == rewards[4] == 0
    assert rewards[2] == 12 and rewards[1] == 12 + 76


def test_la_part_affichee_est_la_part_reelle_de_l_or():
    # 06/12/2026 : un joueur payé au plancher lisait « 2 % de la victoire ».
    service = RewardDistributionService()
    contribs = [_make_contribution(1, damage_dealt=1000), _make_contribution(2, damage_dealt=1)]
    gold = service.distribute_gold(100, contribs)
    raw = service.compute_contribution_shares(contribs)
    shown = service.paid_shares(gold)
    assert raw[2] < 0.01 and gold[2] == 25 and shown[2] == 25 / sum(gold.values())
    assert service.paid_shares({1: 0, 2: 0}) == {}


# ---------- Limitation par rang (décision de l'auteur, 07/12/2026) ----------
from app.domain.services.reward_distribution_service import apply_rank_limits  # noqa: E402


def test_pas_de_limitation_a_un_rang_d_ecart():
    assert apply_rank_limits({1: 80, 2: 20}, 10, {1: "E", 2: "F"}, "F") == {1: 0, 2: 0}


def test_deux_rangs_d_ecart_la_moitie_du_surplus():
    # Rang D en zone F : (80 − 10) ÷ 2 = 35 au rang F.
    assert apply_rank_limits({1: 80, 2: 20}, 10, {1: "D", 2: "F"}, "F") == {1: -35, 2: 35}


def test_trois_rangs_d_ecart_ramene_au_plancher():
    assert apply_rank_limits({1: 80, 2: 20}, 10, {1: "C", 2: "F"}, "F") == {1: -70, 2: 70}


def test_personne_de_rang_plus_bas_pas_de_limitation():
    # Deux rangs C en zone F.
    assert apply_rank_limits({1: 80, 2: 20}, 10, {1: "C", 2: "C"}, "F") == {1: 0, 2: 0}


def test_limitation_au_prorata_de_l_ecart_et_en_cascade():
    # Zone F, plancher 16 : C 52, D 26, F 21.
    # C (3 rangs) cède 36 : D (écart 1) 9, F (écart 3) 27 → D 35, F 48.
    # D (2 rangs) cède (35 − 16) ÷ 2 = 9, dons compris → D 26, F 57.
    adj = apply_rank_limits({1: 52, 2: 26, 3: 21}, 16, {1: "C", 2: "D", 3: "F"}, "F")
    assert adj == {1: -36, 2: 0, 3: 36}
    assert sum(adj.values()) == 0


def test_les_rangs_egaux_ne_recoivent_rien():
    adj = apply_rank_limits({1: 60, 2: 30, 3: 10}, 10, {1: "D", 2: "D", 3: "F"}, "F")
    assert adj[1] == -25 and adj[2] == -10 and adj[3] == 35
