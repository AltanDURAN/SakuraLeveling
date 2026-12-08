"""Inscription d'office (`/admin combat_auto`, demande de l'auteur, 08/12/2026) :
un joueur choisi rejoint les N prochains combats d'une zone sans cliquer sur
« Combattre ». Tout se passe comme s'il avait cliqué : même inscription
(`register_participant` : PV relus, K.O. refusé, une seule zone à la fois),
il apparaît sur la scène, il est mentionné au lancement, il touche ses
récompenses. Mixin d'`EncounterCog`.

Un combat n'est décompté que si l'inscription a réussi : un joueur à terre
ou déjà inscrit ailleurs garde son crédit pour le combat suivant. Le plan
est gardé dans `var/auto_join.json` : il survit aux redémarrages.

Pour que ça paraisse naturel (demande de l'auteur, 08/12/2026), chacun
rejoint après un délai TIRÉ entre `AUTO_JOIN_DELAY` secondes (15 à 50), pas
à l'apparition du monstre ; si le combat est parti (Lancer) ou annulé
avant, il n'est pas inscrit et rien n'est décompté."""

import asyncio
import json
import logging
import random
from pathlib import Path

import discord

_logger = logging.getLogger("app.bot.cogs.encounter_cog")

AUTO_JOIN_PATH = Path(__file__).resolve().parents[3] / "var" / "auto_join.json"
AUTO_JOIN_DELAY = (15.0, 50.0)


def load_plan(path: Path = AUTO_JOIN_PATH) -> dict[int, dict[int, int]]:
    """{salon: {joueur Discord: combats restants}} ; vide si le fichier manque
    ou est illisible."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    plan: dict[int, dict[int, int]] = {}
    for channel, users in raw.items():
        kept = {int(u): int(n) for u, n in users.items() if int(n) > 0}
        if kept:
            plan[int(channel)] = kept
    return plan


def save_plan(plan: dict[int, dict[int, int]], path: Path = AUTO_JOIN_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {str(c): {str(u): n for u, n in users.items() if n > 0}
            for c, users in plan.items() if any(n > 0 for n in users.values())}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


class EncounterAutoJoinMixin:
    _auto_join_path: Path = AUTO_JOIN_PATH

    @property
    def auto_join_plan(self) -> dict[int, dict[int, int]]:
        if getattr(self, "_auto_join", None) is None:
            self._auto_join = load_plan(self._auto_join_path)
        return self._auto_join

    def set_auto_join(self, channel_id: int, user_id: int, count: int) -> None:
        """Pose (ou retire, `count` = 0) les combats d'office d'un joueur dans
        une zone. Le nombre REMPLACE l'ancien."""
        plan = self.auto_join_plan
        users = plan.setdefault(channel_id, {})
        if count > 0:
            users[user_id] = count
        else:
            users.pop(user_id, None)
        if not users:
            plan.pop(channel_id, None)
        save_plan(plan, self._auto_join_path)

    def auto_join_of(self, user_id: int) -> dict[int, int]:
        """{salon: combats restants} d'un joueur."""
        return {c: users[user_id] for c, users in self.auto_join_plan.items() if user_id in users}

    def _start_auto_register(self, channel_id: int, encounter, view, message) -> None:
        """À l'apparition d'un monstre : lance en fond l'inscription des
        joueurs prévus (le combat n'attend pas)."""
        if not self.auto_join_plan.get(channel_id):
            return
        tasks = self.__dict__.setdefault("_auto_join_tasks", set())
        task = asyncio.ensure_future(self._auto_register(channel_id, encounter, view, message))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def _still_open(self, channel_id: int, encounter) -> bool:
        return (self.active_encounters.get(channel_id) is encounter
                and not getattr(encounter, "resolved", False))

    async def _auto_register(self, channel_id: int, encounter, view, message,
                             sleep=asyncio.sleep) -> list[int]:
        """Inscrit les joueurs prévus, chacun après son délai tiré, comme
        s'ils avaient cliqué. Renvoie ceux qui ont été inscrits."""
        users = dict(self.auto_join_plan.get(channel_id, {}))
        if not users:
            return []
        delays = sorted((random.uniform(*AUTO_JOIN_DELAY), uid) for uid in users)
        channel = self.bot.get_channel(channel_id)
        guild = getattr(channel, "guild", None)
        joined: list[int] = []
        waited = 0.0
        for delay, user_id in delays:
            await sleep(delay - waited)
            waited = delay
            if not self._still_open(channel_id, encounter):
                break
            if user_id not in self.auto_join_plan.get(channel_id, {}):
                continue  # annulé entre-temps
            member = guild.get_member(user_id) if guild is not None else None
            if member is None and guild is not None:
                try:
                    member = await guild.fetch_member(user_id)
                except discord.DiscordException:
                    member = None
            if member is None:
                _logger.info("Combat d'office : joueur %s introuvable sur le serveur", user_id)
                continue
            try:
                ok, why = await self.register_participant(
                    channel_id=channel_id, user_id=user_id,
                    display_name=member.display_name, avatar_url=member.display_avatar.url)
            except Exception:  # noqa: BLE001 — un joueur ne bloque pas les autres
                _logger.exception("Combat d'office : inscription de %s impossible", user_id)
                continue
            if not ok:
                _logger.info("Combat d'office : %s non inscrit (%s)", user_id, why)
                continue
            joined.append(user_id)
            self.set_auto_join(channel_id, user_id, self.auto_join_plan[channel_id][user_id] - 1)
            await self.refresh_encounter_scene(channel_id)
            view.sync()
            try:
                await message.edit(view=view)
            except discord.DiscordException:
                pass
        return joined
