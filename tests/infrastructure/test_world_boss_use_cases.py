"""Tests d'intégration des use cases du world boss.

Couvre :
    - SpawnWorldBossUseCase (refus si actif, mob introuvable, succès)
    - JoinWorldBossUseCase (auto-create profile, idempotence)
    - LeaveWorldBossUseCase (refus si déjà combattu)
    - CompleteWorldBossUseCase (récompenses top-X + base)
"""

import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.application.use_cases.world_boss import (
    CompleteWorldBossUseCase,
    JoinWorldBossUseCase,
    LeaveWorldBossUseCase,
    SpawnRandomWorldBossUseCase,
    SpawnWorldBossUseCase,
)
from app.domain.services.cooldown_service import CooldownService
from app.domain.services.stats_service import StatsService
from app.domain.services.world_boss_scaling_service import WorldBossScalingService
from app.infrastructure.db.base import Base

# Imports nécessaires pour Base.metadata
from app.infrastructure.db.models.player_model import PlayerModel
from app.infrastructure.db.models.progression_model import PlayerProgressionModel  # noqa: F401
from app.infrastructure.db.models.resource_model import PlayerResourceModel  # noqa: F401
from app.infrastructure.db.models.item_model import ItemDefinitionModel
from app.infrastructure.db.models.inventory_model import PlayerInventoryItemModel  # noqa: F401
from app.infrastructure.db.models.mob_model import MobDefinitionModel  # noqa: F401
from app.infrastructure.db.models.cooldown_model import PlayerCooldownModel  # noqa: F401
from app.infrastructure.db.models.quest_model import QuestDefinitionModel, PlayerQuestStateModel  # noqa: F401
from app.infrastructure.db.models.profession_model import PlayerProfessionModel  # noqa: F401
from app.infrastructure.db.models.player_health_state_model import PlayerHealthStateModel  # noqa: F401
from app.infrastructure.db.models.player_mob_kill_model import PlayerMobKillModel  # noqa: F401
from app.infrastructure.db.models.shop_item_model import ShopItemModel  # noqa: F401
from app.infrastructure.db.models.player_career_stats_model import PlayerCareerStatsModel  # noqa: F401
from app.infrastructure.db.models.player_skill_allocation_model import PlayerSkillAllocationModel  # noqa: F401
from app.infrastructure.db.models.trade_model import TradeItemModel, TradeModel  # noqa: F401
from app.infrastructure.db.models.role_trial_model import RoleTrialScoreModel  # noqa: F401
from app.infrastructure.db.models.world_boss_model import WorldBossModel, WorldBossParticipationModel  # noqa: F401

from app.infrastructure.db.repositories.cooldown_repository import CooldownRepository
from app.infrastructure.db.repositories.equipment_repository import EquipmentRepository
from app.infrastructure.db.repositories.inventory_repository import InventoryRepository
from app.infrastructure.db.repositories.item_repository import ItemRepository
from app.infrastructure.db.repositories.player_repository import PlayerRepository
from app.infrastructure.db.repositories.player_skill_allocation_repository import (
    PlayerSkillAllocationRepository,
)
from app.infrastructure.world_boss.boss_definition_loader import (
    get_definition as get_boss_definition,
)
from app.infrastructure.db.repositories.world_boss_repository import WorldBossRepository


@pytest.fixture()
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_mob(session) -> None:
    """No-op laissé pour compatibilité — les tests refactored n'ont plus besoin
    de seed un mob (les BossDefinitions vivent dans le JSON content)."""
    pass


def _seed_potions(session) -> None:
    """Seed la potion de soin unique (récompense de boss)."""
    now = datetime.now(UTC)
    item = ItemDefinitionModel(
        code="potion_soin", name="Potion de soin", description="",
        category="consumable", rarity="common", stackable=True, max_stack=None,
        sell_price=5, buy_price=20, icon=None,
        stat_bonuses_json={"effect": "heal_percent", "value": 10},
        equipment_slot=None, requires_two_hands=False,
        created_at=now, updated_at=now,
    )
    session.add(item)
    session.commit()


def test_spawn_refused_if_active_boss_exists(session):
    _seed_mob(session)
    use_case = SpawnWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
    )

    first = use_case.execute(boss_code="slime_titan")
    assert first.success is True

    second = use_case.execute(boss_code="slime_titan")
    assert second.success is False
    assert "déjà actif" in second.message


def test_spawn_refuses_unknown_mob(session):
    use_case = SpawnWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
    )
    result = use_case.execute(boss_code="dragon_inexistant")
    assert result.success is False
    assert "introuvable" in result.message


def test_spawn_uses_definition_stats(session):
    """Le spawn utilise les stats raw de la BossDefinition (JSON)."""
    use_case = SpawnWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
    )
    result = use_case.execute(boss_code="slime_titan")

    # Les stats viennent du JSON — on ne fige PAS de valeurs d'équilibrage ici,
    # sinon le test casse à chaque recalibrage (cf. restat_bosses.py). On vérifie
    # que le spawn RECOPIE fidèlement la définition.
    definition = get_boss_definition("slime_titan")
    assert result.boss.max_hp == definition.max_hp
    assert result.boss.attack == definition.attack
    assert result.boss.speed == definition.speed
    # Invariant d'équilibrage : la DEF du boss doit rester SOUS l'ATK des joueurs
    # du palier visé, sinon les dégâts tombent au plancher de 1 et le raid
    # devient mathématiquement infaisable (cf. commit de recalibrage).
    assert definition.defense < definition.attack
    # boss ne regen jamais
    assert result.boss.hp_regeneration == 0


def test_l_element_du_boss_est_tire_a_chaque_apparition(session):
    """11/11/2026, décision de l'auteur : un boss peut être de n'importe quel
    élément, tiré au hasard à son apparition (sa fiche n'en impose plus)."""
    from app.application.use_cases.world_boss import roll_boss_element
    from app.shared.enums import ALL_ELEMENTS

    valid = {e.value for e in ALL_ELEMENTS}
    titan = get_boss_definition("slime_titan")
    assert titan.element == ""
    rng = random.Random(4)
    seen = {roll_boss_element(titan, rng) for _ in range(200)}
    assert seen == valid                                             # les 8 sortent
    assert roll_boss_element(titan, rng, element="feu") == "feu"     # demandé par un admin
    assert roll_boss_element(titan, rng, element="n_importe") in valid

    repo = WorldBossRepository(session)
    result = SpawnWorldBossUseCase(repo).execute(boss_code="slime_titan", element="glace")
    assert result.boss.element == "glace" and "Glace" in result.message
    assert repo.get_active().element == "glace"                      # gardé pour toute la semaine


def test_l_apparition_de_la_semaine_tire_aussi_l_element(session):
    from app.shared.enums import ALL_ELEMENTS

    decision = SpawnRandomWorldBossUseCase(world_boss_repository=WorldBossRepository(session)).execute(
        force=True, rng=random.Random(0))
    assert decision.boss.element in {e.value for e in ALL_ELEMENTS}


def test_join_then_leave(session):
    _seed_mob(session)
    SpawnWorldBossUseCase(
        WorldBossRepository(session),
    ).execute(boss_code="slime_titan")

    join = JoinWorldBossUseCase(
        WorldBossRepository(session), PlayerRepository(session)
    )
    leave = LeaveWorldBossUseCase(
        WorldBossRepository(session), PlayerRepository(session)
    )

    r1 = join.execute(discord_id=1, username="alice", display_name="Alice")
    assert r1.success is True
    # Idempotence : déjà inscrit
    r1bis = join.execute(discord_id=1, username="alice", display_name="Alice")
    assert r1bis.success is False

    r2 = leave.execute(discord_id=1)
    assert r2.success is True


def test_leave_refused_if_already_fought(session):
    _seed_mob(session)
    SpawnWorldBossUseCase(
        WorldBossRepository(session),
    ).execute(boss_code="slime_titan")

    JoinWorldBossUseCase(
        WorldBossRepository(session), PlayerRepository(session)
    ).execute(discord_id=1, username="alice", display_name="Alice")

    boss = WorldBossRepository(session).get_active()
    p1 = session.query(PlayerModel).filter_by(discord_id=1).one()
    # Simule un combat passé (incrémente fights_count)
    WorldBossRepository(session).add_combat_metrics(
        boss.id, p1.id, damage_dealt=100, damage_tanked=20, hp_healed=0,
    )

    leave = LeaveWorldBossUseCase(
        WorldBossRepository(session), PlayerRepository(session)
    )
    result = leave.execute(discord_id=1)
    assert result.success is False
    assert "déjà combattu" in result.message


# NOTE : les tests du combat SOLO (FightWorldBossUseCase) ont été retirés —
# le flux solo a été remplacé par le combat collectif
# (LaunchPartyFightWorldBossUseCase). Couverture combat collectif à ajouter.


def test_auto_spawn_refused_when_boss_active(session):
    SpawnWorldBossUseCase(
        WorldBossRepository(session),
    ).execute(boss_code="slime_titan")

    auto = SpawnRandomWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
    )
    decision = auto.execute(force=True)
    assert decision.spawned is False
    assert decision.reason == "boss_actif"


def test_auto_spawn_refused_during_respawn_cooldown(session):
    """Mode HISTORIQUE (weekly=False) : si un boss vient d'être tué, refuse le
    respawn pendant 7j — y compris en force."""
    from datetime import timedelta

    repo = WorldBossRepository(session)
    SpawnWorldBossUseCase(repo).execute(boss_code="slime_titan")
    boss = repo.get_active()
    repo.mark_defeated(boss.id)

    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo, weekly=False)

    # Maintenant : moins de 7j → refusé même en force
    decision = auto.execute(now=datetime.now(UTC), force=True)
    assert decision.spawned is False
    assert "cooldown" in decision.reason

    # 8j après : autorisé
    future = datetime.now(UTC) + timedelta(days=8)
    decision = auto.execute(now=future, force=True)
    assert decision.spawned is True


def test_auto_spawn_force_creates_random_boss(session):
    auto = SpawnRandomWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
    )
    decision = auto.execute(force=True, rng=random.Random(0))
    assert decision.spawned is True
    assert decision.boss is not None


def test_complete_triggers_level_up_when_xp_threshold_crossed(session):
    """Bug fix : l'XP des récompenses boss doit déclencher le level up via
    ProgressionService, pas juste incrémenter le compteur xp."""
    _seed_potions(session)
    SpawnWorldBossUseCase(WorldBossRepository(session)).execute(
        boss_code="slime_titan"
    )
    boss = WorldBossRepository(session).get_active()

    JoinWorldBossUseCase(
        WorldBossRepository(session), PlayerRepository(session)
    ).execute(discord_id=1, username="alice", display_name="Alice")
    p_alice = session.query(PlayerModel).filter_by(discord_id=1).one().id

    # Pose le profil à level 1, xp 90 (presque level 2 si threshold ~100)
    from app.infrastructure.db.models.progression_model import PlayerProgressionModel
    prog = session.get(PlayerProgressionModel, p_alice)
    prog.xp = 90
    session.commit()

    # Donne des métriques pour qu'Alice soit top damage (cumul = 100xp + 25 base = 125xp)
    WorldBossRepository(session).add_combat_metrics(
        boss.id, p_alice, damage_dealt=500, damage_tanked=0, hp_healed=0,
    )

    complete = CompleteWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
        player_repository=PlayerRepository(session),
        item_repository=ItemRepository(session),
        inventory_repository=InventoryRepository(session),
    )
    result = complete.execute(boss.id)
    assert result.success is True

    # Avec 90 + 125 = 215 xp, Alice doit avoir au moins level 2 et un skill_point
    refreshed = session.get(PlayerProgressionModel, p_alice)
    session.refresh(refreshed)
    assert refreshed.level >= 2
    assert refreshed.skill_points >= 1


def test_complete_distributes_rewards_to_top_and_base(session):
    _seed_mob(session)
    _seed_potions(session)
    SpawnWorldBossUseCase(
        WorldBossRepository(session),
    ).execute(boss_code="slime_titan")

    boss = WorldBossRepository(session).get_active()

    # Crée 3 joueurs avec des métriques différentes
    join_use_case = JoinWorldBossUseCase(
        WorldBossRepository(session), PlayerRepository(session)
    )
    join_use_case.execute(discord_id=1, username="alice", display_name="Alice")
    join_use_case.execute(discord_id=2, username="bob", display_name="Bob")
    join_use_case.execute(discord_id=3, username="carol", display_name="Carol")

    repo = WorldBossRepository(session)
    p_alice = session.query(PlayerModel).filter_by(discord_id=1).one().id
    p_bob = session.query(PlayerModel).filter_by(discord_id=2).one().id
    p_carol = session.query(PlayerModel).filter_by(discord_id=3).one().id

    # Alice = top damage, Bob = top tank, Carol = participant ordinaire
    repo.add_combat_metrics(boss.id, p_alice, damage_dealt=500, damage_tanked=10, hp_healed=0)
    repo.add_combat_metrics(boss.id, p_bob, damage_dealt=50, damage_tanked=200, hp_healed=0)
    repo.add_combat_metrics(boss.id, p_carol, damage_dealt=100, damage_tanked=30, hp_healed=0)

    complete = CompleteWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
        player_repository=PlayerRepository(session),
        item_repository=ItemRepository(session),
        inventory_repository=InventoryRepository(session),
    )
    result = complete.execute(boss.id)

    assert result.success is True
    assert len(result.rewards) == 3

    alice_reward = next(r for r in result.rewards if r.player_id == p_alice)
    bob_reward = next(r for r in result.rewards if r.player_id == p_bob)
    carol_reward = next(r for r in result.rewards if r.player_id == p_carol)

    # XP ÉGALE pour tous (nouveau modèle).
    assert alice_reward.xp == bob_reward.xp == carol_reward.xp

    # Or proportionnel + bonus : tous au-dessus de la base, et le plus
    # contributif (Bob, top tank dominant) touche plus que Carol (ordinaire).
    assert carol_reward.gold >= 50  # base + petite part
    assert bob_reward.gold > carol_reward.gold
    assert alice_reward.gold > carol_reward.gold

    # Rôles : Bob top tank, Alice top damage (cumulés avec leur rang global).
    assert "top_tank" in bob_reward.role or bob_reward.role.startswith("top")
    # Le top damage (Alice) reçoit une potion bonus de catégorie.
    assert ("potion_soin", 1) in alice_reward.items


# ---------- Helpers ----------


# --------------------------------------------------------------------------
# Raid HEBDOMADAIRE : le boss est un rendez-vous, pas une loterie.
# --------------------------------------------------------------------------

def test_weekly_spawn_only_on_spawn_day(session):
    """Hors du jour de raid, aucun spawn — même si la voie est libre."""
    repo = WorldBossRepository(session)
    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo)  # weekly par défaut

    mardi = datetime(2026, 8, 18, 15, tzinfo=UTC)   # mardi
    assert mardi.weekday() == 1
    decision = auto.execute(now=mardi)
    assert decision.spawned is False
    assert decision.reason == "hors_fenetre_hebdo"


def test_weekly_spawn_refused_before_opening_hour(session):
    repo = WorldBossRepository(session)
    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo, spawn_hour=12)
    lundi_matin = datetime(2026, 8, 17, 9, tzinfo=UTC)
    assert lundi_matin.weekday() == 0
    assert auto.execute(now=lundi_matin).spawned is False


def test_weekly_spawn_happens_on_monday(session):
    """Le lundi à l'heure d'ouverture, le raid de la semaine se lance —
    sans aucun tirage aléatoire : c'est un rendez-vous."""
    repo = WorldBossRepository(session)
    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo, spawn_hour=12)
    lundi = datetime(2026, 8, 17, 12, tzinfo=UTC)
    decision = auto.execute(now=lundi)
    assert decision.spawned is True
    assert decision.boss is not None


def test_weekly_spawn_day_and_hour_in_paris_time(session):
    """Jour et heure réglés dans l'admin, à l'heure de PARIS (Monde › Rythme)."""
    from zoneinfo import ZoneInfo

    repo = WorldBossRepository(session)
    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo, spawn_weekday=4, spawn_hour=18,
                                       timezone=ZoneInfo("Europe/Paris"))
    # Vendredi 30/10/2026 (heure d'hiver, UTC+1) : 16 h 30 UTC = 17 h 30 à Paris.
    assert auto.execute(now=datetime(2026, 10, 30, 16, 30, tzinfo=UTC)).spawned is False
    assert auto.execute(now=datetime(2026, 10, 30, 17, 0, tzinfo=UTC)).spawned is True


def test_weekly_no_second_raid_in_same_week(session):
    """Un boss tué le lundi ne doit PAS en faire réapparaître un aussitôt :
    un seul raid par semaine ISO (garde opposable même en force)."""
    repo = WorldBossRepository(session)
    SpawnWorldBossUseCase(repo).execute(boss_code="slime_titan")
    boss = repo.get_active()
    repo.mark_defeated(boss.id)

    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo)
    decision = auto.execute(now=datetime.now(UTC), force=True)
    assert decision.spawned is False
    assert decision.reason == "raid_deja_lance_cette_semaine"


def test_weekly_next_week_raid_is_allowed(session):
    repo = WorldBossRepository(session)
    SpawnWorldBossUseCase(repo).execute(boss_code="slime_titan")
    boss = repo.get_active()
    repo.mark_defeated(boss.id)

    auto = SpawnRandomWorldBossUseCase(world_boss_repository=repo)
    semaine_suivante = datetime.now(UTC) + timedelta(days=8)
    assert auto.execute(now=semaine_suivante, force=True).spawned is True


def _complete(session):
    return CompleteWorldBossUseCase(
        world_boss_repository=WorldBossRepository(session),
        player_repository=PlayerRepository(session),
        item_repository=ItemRepository(session),
        inventory_repository=InventoryRepository(session),
    )


def _fighter(session, boss_id, discord_id=1, damage=500):
    JoinWorldBossUseCase(WorldBossRepository(session), PlayerRepository(session)).execute(
        discord_id=discord_id, username=f"j{discord_id}", display_name=f"J{discord_id}")
    player_id = session.query(PlayerModel).filter_by(discord_id=discord_id).one().id
    WorldBossRepository(session).add_combat_metrics(boss_id, player_id, damage_dealt=damage,
                                                    damage_tanked=0, hp_healed=0)
    return player_id


def test_un_boss_reparti_vivant_paye_selon_les_pv_retires(session):
    _seed_potions(session)
    SpawnWorldBossUseCase(WorldBossRepository(session)).execute(boss_code="slime_titan")
    repo = WorldBossRepository(session)
    boss = repo.get_active()
    _fighter(session, boss.id)
    repo.set_current_hp(boss.id, boss.max_hp // 2)

    half = _complete(session).execute(boss.id, escaped=True)

    assert half.success and half.rewards[0].gold > 0
    gone = repo.get_by_id(boss.id)
    assert gone.status.value == "escaped" and not gone.is_alive and gone.current_hp == boss.max_hp // 2
    assert repo.get_active() is None
    assert repo.list_history(limit=1)[0]["killed"] is False

    # Le même combat, boss tué : deux fois plus d'or et d'XP.
    SpawnWorldBossUseCase(WorldBossRepository(session)).execute(boss_code="slime_titan")
    second = repo.get_active()
    _fighter(session, second.id)
    repo.mark_defeated(second.id)
    full = _complete(session).execute(second.id)
    assert abs(full.rewards[0].gold - 2 * half.rewards[0].gold) <= 1
    assert abs(full.rewards[0].xp - 2 * half.rewards[0].xp) <= 1
    assert half.rewards[0].items == [("potion_soin", 1)]        # pas de butin de palier


def test_un_boss_reparti_ne_donne_ni_titre_ni_butin(session):
    from app.infrastructure.db.repositories.player_title_repository import PlayerTitleRepository

    _seed_potions(session)
    SpawnWorldBossUseCase(WorldBossRepository(session)).execute(boss_code="slime_titan")
    boss = WorldBossRepository(session).get_active()
    player_id = _fighter(session, boss.id)
    _complete(session).execute(boss.id, escaped=True)
    assert PlayerTitleRepository(session).list_codes_for_player(player_id) == []


def test_un_boss_reparti_sans_combattant_libere_le_raid(session):
    SpawnWorldBossUseCase(WorldBossRepository(session)).execute(boss_code="slime_titan")
    boss = WorldBossRepository(session).get_active()
    result = _complete(session).execute(boss.id, escaped=True)
    assert not result.rewards and WorldBossRepository(session).get_active() is None


def test_le_raid_attend_que_le_serveur_soit_pret(session):
    now = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)
    repo = WorldBossRepository(session)
    refused = SpawnRandomWorldBossUseCase(repo, levels=[5, 6, 7], spawn_hour=12).execute(now=now)
    assert not refused.spawned and refused.reason == "serveur_pas_pret"
    spawned = SpawnRandomWorldBossUseCase(repo, levels=[20, 20, 20, 20], spawn_hour=12).execute(now=now)
    assert spawned.spawned and spawned.boss.code == "slime_titan"


def test_le_boss_suivant_n_est_pas_le_meme_quand_le_serveur_a_le_choix(session):
    repo = WorldBossRepository(session)
    monday = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)
    first = SpawnRandomWorldBossUseCase(repo, levels=[100] * 6, spawn_hour=12).execute(
        now=monday, rng=random.Random(1)).boss
    repo.mark_escaped(first.id)
    second = SpawnRandomWorldBossUseCase(repo, levels=[100] * 6, spawn_hour=12).execute(
        now=monday + timedelta(days=7), rng=random.Random(1)).boss
    assert second.code != first.code


def test_au_raid_chacun_touche_au_moins_la_moitie_de_la_part_egale(session):
    """08/12/2026 (décision de l'auteur, comme en zone) : le plus faible touche
    au moins 50 % de la part égale du pool d'or, le reste suit la contribution."""
    from app.domain.services.contribution_tier_service import tier_for_share

    _seed_potions(session)
    SpawnWorldBossUseCase(WorldBossRepository(session)).execute(boss_code="slime_titan")
    repo = WorldBossRepository(session)
    boss = repo.get_active()
    strong = _fighter(session, boss.id, discord_id=1, damage=100_000)
    weak = _fighter(session, boss.id, discord_id=2, damage=1)
    repo.mark_defeated(boss.id)
    result = _complete(session).execute(boss.id)
    use_case = CompleteWorldBossUseCase
    pool = use_case.GOLD_POOL_PER_TIER * (1 + boss.max_hp // 200_000)
    entry = next(r for r in result.rewards if r.player_id == weak)
    floor_gold = int((use_case.BASE_REWARD_GOLD + int(pool * 0.25)) * tier_for_share(entry.share).gold_multiplier)
    assert entry.share < 0.01
    assert entry.gold >= floor_gold
    assert any(r.player_id == strong for r in result.rewards)
