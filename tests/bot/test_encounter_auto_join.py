"""Inscription d'office d'un joueur aux prochains combats d'une zone
(`/admin combat_auto`, 08/12/2026)."""

import asyncio
from types import SimpleNamespace

from app.bot.cogs import encounter_auto_join
from app.bot.cogs.encounter_cog import EncounterCog

ZONE = 42


class FakeMember:
    def __init__(self, uid):
        self.id = uid
        self.display_name = f"J{uid}"
        self.display_avatar = SimpleNamespace(url=f"https://a/{uid}.png")


def _cog(tmp_path, refused=()):
    cog = object.__new__(EncounterCog)
    cog._auto_join_path = tmp_path / "auto_join.json"
    cog._auto_join = None
    guild = SimpleNamespace(get_member=lambda uid: FakeMember(uid))
    cog.bot = SimpleNamespace(get_channel=lambda _: SimpleNamespace(guild=guild))
    cog.encounter = SimpleNamespace(resolved=False)
    cog.active_encounters = {ZONE: cog.encounter}
    cog.slept = []
    cog.joined = []

    async def register(channel_id, user_id, display_name, avatar_url):
        if user_id in refused:
            return False, "à terre"
        cog.joined.append((channel_id, user_id, display_name))
        return True, "ok"

    async def refresh(channel_id):
        cog.refreshed = channel_id

    cog.register_participant = register
    cog.refresh_encounter_scene = refresh
    return cog


def _run(cog, view=None, message=None):
    async def sleep(seconds):
        cog.slept.append(seconds)

    return asyncio.run(cog._auto_register(ZONE, cog.encounter, view or FakeView(),
                                          message or FakeMessage(), sleep=sleep))


class FakeView:
    synced = False

    def sync(self):
        self.synced = True


class FakeMessage:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


def test_le_joueur_est_inscrit_et_le_compteur_descend(tmp_path):
    cog = _cog(tmp_path)
    cog.set_auto_join(ZONE, 7, 2)
    view, message = FakeView(), FakeMessage()

    assert _run(cog, view, message) == [7]
    assert cog.joined == [(ZONE, 7, "J7")]
    assert 15 <= cog.slept[0] <= 50
    assert view.synced and message.edits and cog.refreshed == ZONE
    assert cog.auto_join_plan == {ZONE: {7: 1}}

    _run(cog)
    assert cog.auto_join_plan == {}
    assert _run(cog) == []


def test_un_refus_ne_consomme_pas_le_combat(tmp_path):
    cog = _cog(tmp_path, refused={7})
    cog.set_auto_join(ZONE, 7, 3)
    message = FakeMessage()
    assert _run(cog, message=message) == []
    assert cog.auto_join_plan == {ZONE: {7: 3}}
    assert message.edits == []


def test_le_plan_survit_au_redemarrage_et_zero_annule(tmp_path):
    cog = _cog(tmp_path)
    cog.set_auto_join(ZONE, 7, 4)
    cog.set_auto_join(99, 7, 1)
    assert encounter_auto_join.load_plan(cog._auto_join_path) == {ZONE: {7: 4}, 99: {7: 1}}

    again = _cog(tmp_path)
    assert again.auto_join_of(7) == {ZONE: 4, 99: 1}
    again.set_auto_join(ZONE, 7, 0)
    assert encounter_auto_join.load_plan(again._auto_join_path) == {99: {7: 1}}


def test_fichier_absent_ou_abime(tmp_path):
    assert encounter_auto_join.load_plan(tmp_path / "rien.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{oups")
    assert encounter_auto_join.load_plan(bad) == {}


def test_chacun_son_delai_et_rien_si_le_combat_est_parti(tmp_path):
    cog = _cog(tmp_path)
    for uid in (1, 2, 3):
        cog.set_auto_join(ZONE, uid, 2)
    assert sorted(_run(cog)) == [1, 2, 3]
    total = 0.0
    for step in cog.slept:
        total += step
        assert step >= 0 and 15 <= total <= 50

    cog.encounter.resolved = True  # Lancer cliqué avant les délais
    assert _run(cog) == []
    assert cog.auto_join_plan == {ZONE: {1: 1, 2: 1, 3: 1}}


# --------------------------------------------------------------- mode auto

from datetime import UTC, datetime, timedelta  # noqa: E402

from app.bot.cogs.encounter_auto_join import AUTO  # noqa: E402


def _enc(code, age=60, resolved=False, launch_in=0):
    now = datetime.now(UTC)
    return SimpleNamespace(mob_state=SimpleNamespace(code=code), participants={}, resolved=resolved,
                           started_at=now - timedelta(seconds=age),
                           launch_after=now + timedelta(seconds=launch_in))


def _auto_cog(tmp_path, monkeypatch, encounters, xp, win):
    cog = _cog(tmp_path)
    cog.active_encounters = encounters
    cog._auto_scenes = {c: (e, FakeView(), FakeMessage()) for c, e in encounters.items()}

    async def register(channel_id, user_id, display_name, avatar_url):
        cog.joined.append((channel_id, user_id, display_name))
        encounters[channel_id].participants[user_id] = object()
        return True, "ok"

    async def zones(user_id):
        return set(encounters)

    cog.register_participant = register
    cog._accessible_zones = zones
    cog.encounter_service = SimpleNamespace(
        solo_win_rate=lambda enc, uid, runs: win[enc.mob_state.code])
    monkeypatch.setattr(encounter_auto_join, "encounter_xp", lambda enc: xp[enc.mob_state.code])
    cog.launched = []
    cog._spawn_task = lambda coro: coro.close()
    cog.request_launch = lambda c, u: (cog.launched.append((c, u)) or (True, "go"))
    return cog


async def _no_sleep(_seconds):
    return None


def test_mode_auto_prend_le_combat_le_plus_payant_qu_il_gagne_seul(tmp_path, monkeypatch):
    encounters = {1: _enc("slime"), 2: _enc("ogre"), 3: _enc("dragon")}
    cog = _auto_cog(tmp_path, monkeypatch, encounters,
                    xp={"slime": 10, "ogre": 50, "dragon": 500},
                    win={"slime": 1.0, "ogre": 0.9, "dragon": 0.3})
    cog.set_auto_join(AUTO, 7, 3)

    assert asyncio.run(cog._auto_decide(7, sleep=_no_sleep)) == 2     # le dragon : il perdrait
    assert cog.joined == [(2, 7, "J7")]
    assert cog.auto_join_plan == {AUTO: {7: 2}}

    # Déjà dans un combat pas encore joué : jamais deux à la fois.
    assert asyncio.run(cog._auto_decide(7, sleep=_no_sleep)) is None
    assert len(cog.joined) == 1


def test_mode_auto_attend_un_monstre_trop_frais_et_ignore_un_combat_joue(tmp_path, monkeypatch):
    encounters = {1: _enc("slime", resolved=True), 2: _enc("ogre", age=3)}
    cog = _auto_cog(tmp_path, monkeypatch, encounters, xp={"slime": 99, "ogre": 50},
                    win={"slime": 1.0, "ogre": 1.0})
    cog.set_auto_join(AUTO, 7, 1)
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) > 1:        # le monstre apparu PENDANT le premier délai
            encounters[2].started_at -= timedelta(seconds=seconds)

    assert asyncio.run(cog._auto_decide(7, sleep=sleep)) == 2
    assert len(waits) == 2 and waits[1] >= 12          # il a laissé au monstre au moins 15 s d'existence
    assert cog.auto_join_plan == {}


def test_mode_auto_rien_s_il_ne_gagne_nulle_part(tmp_path, monkeypatch):
    cog = _auto_cog(tmp_path, monkeypatch, {1: _enc("dragon")}, xp={"dragon": 500}, win={"dragon": 0.7})
    cog.set_auto_join(AUTO, 7, 1)
    assert asyncio.run(cog._auto_decide(7, sleep=_no_sleep)) is None
    assert cog.joined == [] and cog.auto_join_plan == {AUTO: {7: 1}}


def test_lancer_15_a_45_s_apres_l_ouverture_sauf_si_un_autre_l_a_fait(tmp_path, monkeypatch):
    enc = _enc("ogre", launch_in=100)
    enc.participants[7] = object()
    cog = _auto_cog(tmp_path, monkeypatch, {2: enc}, xp={}, win={})
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    assert asyncio.run(cog._auto_launch(2, enc, 7, sleep=sleep)) is True
    assert 100 + 15 - 1 <= waits[0] <= 100 + 45 and cog.launched == [(2, 7)]

    async def someone_else(seconds):
        enc.resolved = True       # un autre joueur a cliqué sur Lancer avant

    assert asyncio.run(cog._auto_launch(2, enc, 7, sleep=someone_else)) is False
    assert cog.launched == [(2, 7)]
