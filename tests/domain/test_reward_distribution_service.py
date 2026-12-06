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


# ---------- Score de contribution multi-métriques ----------


def test_contribution_pure_dps_scores_full_when_alone_in_damage():
    service = RewardDistributionService()

    # Un seul joueur fait des dégâts, l'autre ne fait rien (mais a survécu).
    shares = service.compute_contribution_shares(
        [
            _make_contribution(1, damage_dealt=100),
            _make_contribution(2),
        ]
    )

    # P1 a 100% de la métrique active, P2 0% → P1 prend toute la part.
    assert shares[1] == 1.0
    assert shares[2] == 0.0


def test_contribution_dps_and_tank_get_equal_share():
    service = RewardDistributionService()

    # DPS fait 100% des dégâts, Tank tank 100% des coups → chacun a 1 point.
    shares = service.compute_contribution_shares(
        [
            _make_contribution(1, damage_dealt=200, damage_tanked=20),
            _make_contribution(2, damage_dealt=20, damage_tanked=200),
        ]
    )

    # Symétrie parfaite → 50/50.
    assert abs(shares[1] - 0.5) < 0.001
    assert abs(shares[2] - 0.5) < 0.001


def test_contribution_pure_healer_gets_share_when_team_has_heals():
    service = RewardDistributionService()

    shares = service.compute_contribution_shares(
        [
            _make_contribution(1, damage_dealt=300),
            _make_contribution(2, damage_tanked=300),
            _make_contribution(3, hp_healed=100),
        ]
    )

    # 3 spécialistes complémentaires, chacun 100% de sa métrique → tiers parfait.
    assert abs(shares[1] - 1 / 3) < 0.001
    assert abs(shares[2] - 1 / 3) < 0.001
    assert abs(shares[3] - 1 / 3) < 0.001


def test_contribution_versatile_player_beats_specialist():
    service = RewardDistributionService()

    # P1 fait du dégât ET tank ; P2 ne fait que du dégât.
    shares = service.compute_contribution_shares(
        [
            _make_contribution(1, damage_dealt=100, damage_tanked=200),
            _make_contribution(2, damage_dealt=100, damage_tanked=0),
        ]
    )

    # P1 a 50% du dmg + 100% du tank = 1.5 / 2.0 = 75%
    # P2 a 50% du dmg + 0% du tank = 0.5 / 2.0 = 25%
    assert abs(shares[1] - 0.75) < 0.001
    assert abs(shares[2] - 0.25) < 0.001


def test_contribution_unused_metric_is_ignored():
    service = RewardDistributionService()

    # Personne n'a soigné → la métrique heal est ignorée, pas de division par zéro.
    shares = service.compute_contribution_shares(
        [
            _make_contribution(1, damage_dealt=100, damage_tanked=50),
            _make_contribution(2, damage_dealt=100, damage_tanked=50),
        ]
    )

    # Symétrie parfaite, partage égal.
    assert abs(shares[1] - 0.5) < 0.001
    assert abs(shares[2] - 0.5) < 0.001


def test_contribution_zero_metrics_falls_back_to_equal():
    service = RewardDistributionService()

    # Aucune métrique active (cas extrême : combat instant gagné par déconnexion ?).
    shares = service.compute_contribution_shares(
        [
            _make_contribution(1),
            _make_contribution(2),
            _make_contribution(3),
        ]
    )

    assert all(abs(s - 1 / 3) < 0.001 for s in shares.values())


def test_contribution_dead_players_get_zero_share():
    service = RewardDistributionService()

    shares = service.compute_contribution_shares(
        [
            _make_contribution(1, damage_dealt=100, survived=True),
            _make_contribution(2, damage_dealt=100, survived=False),
        ]
    )

    # Mort → écarté du calcul, vivant prend 100%.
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


def test_gold_distributed_by_contribution_score_dps_vs_tank_equal():
    service = RewardDistributionService()

    # DPS fait tout le dmg, Tank tank tout : 50/50 grâce au score multi-métrique.
    rewards = service.distribute_gold(
        mob_gold_reward=100,
        contributions=[
            _make_contribution(1, damage_dealt=200, damage_tanked=20),
            _make_contribution(2, damage_dealt=20, damage_tanked=200),
        ],
    )

    pool = 100  # pool fixe
    assert abs(rewards[1] - pool * 0.5) <= 1
    assert abs(rewards[2] - pool * 0.5) <= 1


def test_gold_versatile_player_gets_more():
    service = RewardDistributionService()

    rewards = service.distribute_gold(
        mob_gold_reward=100,
        contributions=[
            _make_contribution(1, damage_dealt=100, damage_tanked=200),
            _make_contribution(2, damage_dealt=100, damage_tanked=0),
        ],
    )

    # Plancher (04/12/2026) : 50 % de la part égale (100 ÷ 2) = 25 chacun, puis
    # le reste (50) selon la contribution, 75 % / 25 % → 25 + 37 et 25 + 12.
    assert rewards[1] > rewards[2]
    assert rewards == {1: 62, 2: 37}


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


def test_une_categorie_negligeable_ne_vaut_pas_un_tiers_de_l_or():
    """Audit d'ouverture : 8 PV soignés ramassaient un tiers de l'or."""
    service = RewardDistributionService()
    shares = service.compute_contribution_shares([
        _make_contribution(1, damage_dealt=2600, damage_tanked=0, hp_healed=0, survived=True),
        _make_contribution(2, damage_dealt=7400, damage_tanked=3000, hp_healed=0, survived=True),
        _make_contribution(3, damage_dealt=0, damage_tanked=0, hp_healed=8, survived=True),
    ])
    assert shares[3] < 0.01
    assert shares[1] > 0.1


def test_un_vrai_soigneur_compte_autant_qu_avant():
    service = RewardDistributionService()
    shares = service.compute_contribution_shares([
        _make_contribution(1, damage_dealt=4000, damage_tanked=0, hp_healed=0, survived=True),
        _make_contribution(2, damage_dealt=0, damage_tanked=3000, hp_healed=0, survived=True),
        _make_contribution(3, damage_dealt=0, damage_tanked=0, hp_healed=1000, survived=True),
    ])
    assert all(abs(shares[i] - 1 / 3) < 0.01 for i in (1, 2, 3))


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


# ---------- Partage par la force « seul » (décision de l'auteur, 05/12/2026) ----------
def test_gold_suit_la_force_seul_et_les_degats():
    contribs = [_make_contribution(1, damage_dealt=900), _make_contribution(2, damage_dealt=100, damage_tanked=400)]
    # Joueur 1 bat le monstre seul (1,2), joueur 2 non (0,2).
    rewards = RewardDistributionService().distribute_gold(100, contribs, solo_strength={1: 1.2, 2: 0.2})
    # Poids : 0,9 × 6/7 + 0,1 × 0,9 = 0,861 ; 0,9 × 1/7 + 0,1 × 0,1 = 0,139 ; plancher 25.
    assert rewards == {1: 25 + 43, 2: 25 + 6}


def test_gold_bonus_du_soigneur():
    contribs = [_make_contribution(1, damage_dealt=500), _make_contribution(2, hp_healed=300)]
    shares = RewardDistributionService().compute_contribution_shares(
        contribs, solo_strength={1: 1.0, 2: 1.0}, healers=[2])
    # Même force seul : DPS 0,9 × 0,5 + 0,1 × 1 = 0,55 ; soigneur 0,5 × 1,6 = 0,8 (07/12 : dégâts à 10 %).
    assert round(shares[1], 3) == round(0.55 / 1.35, 3) and round(shares[2], 3) == round(0.8 / 1.35, 3)


def test_sans_force_seul_l_ancienne_repartition():
    contribs = [_make_contribution(1, damage_dealt=100, damage_tanked=200), _make_contribution(2, damage_dealt=100)]
    assert RewardDistributionService().distribute_gold(100, contribs) == {1: 62, 2: 37}


def test_la_part_affichee_est_la_part_reelle_de_l_or():
    # 06/12/2026 : un joueur payé au plancher lisait « 2 % de la victoire ».
    service = RewardDistributionService()
    contribs = [_make_contribution(1, damage_dealt=1000), _make_contribution(2, damage_dealt=1)]
    gold = service.distribute_gold(100, contribs, solo_strength={1: 1.3, 2: 0.01})
    raw = service.compute_contribution_shares(contribs, solo_strength={1: 1.3, 2: 0.01})
    shown = service.paid_shares(gold)
    assert raw[2] < 0.01 and gold[2] == 25 and shown[2] == 25 / sum(gold.values())   # ~25 %, pas < 1 %
    assert service.paid_shares({1: 0, 2: 0}) == {}
