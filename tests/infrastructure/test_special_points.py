"""Points spéciaux, recharge de la semaine de lancement, annonces de palier,
rappels de minuit (03/12/2026, demandes de l'auteur)."""

from contextlib import contextmanager
from datetime import UTC, datetime

from app.application.use_cases import launch_week
from app.bot import midnight_reminders
from app.bot.cogs import season_news_cog as news
from app.domain.services import special_points as sp
from app.domain.services.stats_service import StatsService
from app.infrastructure.db.models.item_model import ItemDefinitionModel
from app.infrastructure.db.models.progression_model import PlayerProgressionModel
from app.infrastructure.db.repositories.inventory_repository import InventoryRepository
from app.infrastructure.db.repositories.player_repository import PlayerRepository
from tests.infrastructure.test_use_consumable import session  # noqa: F401


def _player(session, discord_id=1, level=1):
    pid = PlayerRepository(session).get_or_create_by_discord_id(discord_id, f"u{discord_id}", f"U{discord_id}").player.id
    session.get(PlayerProgressionModel, pid).level = level
    session.commit()
    return pid


def _patch_session(monkeypatch, session, *modules):
    @contextmanager
    def fake(*_a, **_k):
        # Comme la vraie : rien n'est validé en sortie. Ce qui n'est pas
        # commité est annulé (le 03/12/2026, les marqueurs se perdaient).
        yield session
        session.rollback()
    for module in modules:
        monkeypatch.setattr(module, "get_db_session", fake)


# ------------------------------------------------------------------ domaine --
def test_un_point_special_tous_les_dix_niveaux():
    assert [sp.earned(n) for n in (1, 9, 10, 19, 20, 100)] == [0, 0, 1, 1, 2, 10]
    assert sp.available(25, {"dodge": 1}) == 1 and sp.available(25, {"dodge": 2}) == 0
    assert sp.milestones_crossed(19, 21) == 1 and sp.milestones_crossed(9, 9) == 0
    assert sp.flat_bonuses({"crit_chance": 2})["crit_chance"] == 6
    assert "speed" not in sp.BY_KEY                                 # décision de l'auteur


def test_les_points_speciaux_s_ajoutent_aux_stats(session):
    pid = _player(session, level=30)
    repo = PlayerRepository(session)
    before = StatsService().calculate_player_stats(repo.get_profile_by_player_id(pid), [])
    assert repo.allocate_special_point(pid, "crit_damage") and repo.allocate_special_point(pid, "dodge")
    after = StatsService().calculate_player_stats(repo.get_profile_by_player_id(pid), [])
    assert after.crit_damage == before.crit_damage + 15 and after.dodge == before.dodge + 3


def test_on_ne_place_pas_plus_de_points_speciaux_que_gagnes(session):
    pid = _player(session, level=25)
    repo = PlayerRepository(session)
    assert repo.allocate_special_point(pid, "mana_max")
    assert repo.allocate_special_point(pid, "mana_max")
    assert not repo.allocate_special_point(pid, "mana_max")         # 2 au niveau 25
    assert not repo.allocate_special_point(pid, "speed")            # pas une stat spéciale
    profile = repo.get_profile_by_player_id(pid)
    assert profile.progression.special["mana_max"] == 2 and profile.progression.special_available == 0
    assert repo.reset_stat_points(pid) == 2                         # le parchemin les rend aussi
    assert repo.get_profile_by_player_id(pid).progression.special_available == 2


# -------------------------------------------------- semaine de lancement --
def _item(session, code):
    now = datetime.now(UTC)
    session.add(ItemDefinitionModel(code=code, name=code, description="", category="consumable", rarity="common",
                                    stackable=True, max_stack=None, sell_price=0, buy_price=None, icon=None,
                                    stat_bonuses_json={}, equipment_slot=None, requires_two_hands=False,
                                    created_at=now, updated_at=now))
    session.commit()


def test_la_recharge_complete_a_un_exemplaire_sans_cumuler(session):
    for code in launch_week.REFILL_ITEMS:
        _item(session, code)
    a, b = _player(session, 1), _player(session, 2)
    assert launch_week.refill(session) == 4
    assert launch_week.refill(session) == 0                         # le lendemain, rien de plus s'il en reste
    inv = InventoryRepository(session)
    entry = next(e for e in inv.list_by_player_id(a) if e.item_definition.code == "jeton_arbre")
    inv.remove_item(a, entry.item_definition.id, 1)
    assert launch_week.refill(session) == 1                         # utilisé : rechargé
    assert {e.item_definition.code: e.quantity for e in inv.list_by_player_id(b)} == {
        "jeton_arbre": 1, "parchemin_oubli": 1}


def test_la_recharge_s_arrete_apres_mardi_8_decembre():
    assert launch_week.refill_day(datetime(2026, 12, 8, 22, 0, tzinfo=UTC)) is not None    # 23 h à Paris
    assert launch_week.refill_day(datetime(2026, 12, 8, 23, 30, tzinfo=UTC)) is None       # 0 h 30 le 9


# ------------------------------------------------------ annonces de palier --
def test_une_note_de_mise_a_jour_puis_un_message_par_palier(session, monkeypatch):
    _patch_session(monkeypatch, session, news)
    hi = _player(session, 1, level=23)
    _player(session, 2, level=5)
    pending, patched = news.pending_milestones()
    assert not patched and sorted(p for _, _, p in pending) == [10, 20]
    news.mark_milestones(pending, (news.PATCH_KEY,))
    assert news.pending_milestones() == ([], True)
    session.get(PlayerProgressionModel, hi).level = 31
    session.commit()
    pending, _ = news.pending_milestones()
    assert [(pid, p) for pid, _, p in pending] == [(hi, 30)]
    embed = news.build_patch_embed([("U1", 2)])
    assert "points spéciaux" in embed.description and "**U1** (2)" in embed.description


# ------------------------------------------------------ rappels de minuit --
def test_un_rappel_par_jour_a_minuit(session, monkeypatch):
    _patch_session(monkeypatch, session, midnight_reminders)
    minuit = datetime(2026, 12, 4, 23, 10, tzinfo=UTC)               # 0 h 10 à Paris le 5
    assert midnight_reminders.due_key("x", datetime(2026, 12, 4, 15, 0, tzinfo=UTC)) is None
    key = midnight_reminders.due_key("x", minuit)
    assert key == "x:2026-12-05"
    midnight_reminders.mark(key)
    assert midnight_reminders.due_key("x", minuit) is None           # pas deux fois
