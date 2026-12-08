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

    assert asyncio.run(cog._auto_register(ZONE, view, message)) == [7]
    assert cog.joined == [(ZONE, 7, "J7")]
    assert view.synced and message.edits and cog.refreshed == ZONE
    assert cog.auto_join_plan == {ZONE: {7: 1}}

    asyncio.run(cog._auto_register(ZONE, FakeView(), FakeMessage()))
    assert cog.auto_join_plan == {}
    assert asyncio.run(cog._auto_register(ZONE, FakeView(), FakeMessage())) == []


def test_un_refus_ne_consomme_pas_le_combat(tmp_path):
    cog = _cog(tmp_path, refused={7})
    cog.set_auto_join(ZONE, 7, 3)
    message = FakeMessage()
    assert asyncio.run(cog._auto_register(ZONE, FakeView(), message)) == []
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
