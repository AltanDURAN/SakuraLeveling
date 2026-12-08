"""Inscription d'office (`/admin combat_auto`, demande de l'auteur, 08/12/2026) :
un joueur choisi rejoint les N prochains combats d'une zone sans cliquer sur
« Combattre ». Tout se passe comme s'il avait cliqué : même inscription
(`register_participant` : PV relus, K.O. refusé, une seule zone à la fois),
il apparaît sur la scène, il est mentionné au lancement, il touche ses
récompenses. Mixin d'`EncounterCog`.

Un combat n'est décompté que si l'inscription a réussi : un joueur à terre
ou déjà inscrit ailleurs garde son crédit pour le combat suivant. Le plan
est gardé dans `var/auto_join.json` : il survit aux redémarrages.

MODE AUTO (sans zone, 08/12/2026) : le joueur farme seul dans les zones que
son rang Discord lui ouvre. Jamais deux combats à la fois ; parmi les combats
ouverts, celui qui rapporte le plus d'XP ; seulement s'il le gagnerait SEUL
(`EncounterService.solo_win_rate` ≥ 80 % sur 10 combats simulés, PV et mana
actuels) ; puis il clique sur Lancer 15 à 45 s après l'ouverture du bouton,
sauf si quelqu'un l'a fait avant.

Pour que ça paraisse naturel (demande de l'auteur, 08/12/2026), chacun
rejoint après un délai TIRÉ entre `AUTO_JOIN_DELAY` secondes (15 à 50), pas
à l'apparition du monstre ; si le combat est parti (Lancer) ou annulé
avant, il n'est pas inscrit et rien n'est décompté."""

import asyncio
import json
import logging
import random
from datetime import UTC, datetime
from pathlib import Path

import discord

_logger = logging.getLogger("app.bot.cogs.encounter_cog")

AUTO_JOIN_PATH = Path(__file__).resolve().parents[3] / "var" / "auto_join.json"
AUTO_JOIN_DELAY = (15.0, 50.0)
#: Mode auto (`/admin combat_auto` sans zone) : clé du plan, délai avant de
#: cliquer sur Lancer une fois ouvert, pronostic exigé pour rejoindre.
AUTO = 0
AUTO_LAUNCH_DELAY = (15.0, 45.0)
AUTO_SOLO_RUNS = 10
AUTO_SOLO_WIN_RATE = 0.8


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
        """{salon (AUTO = mode auto): combats restants} d'un joueur."""
        return {c: users[user_id] for c, users in self.auto_join_plan.items() if user_id in users}

    # ------------------------------------------------------------ zone fixe

    def _start_auto_register(self, channel_id: int, encounter, view, message) -> None:
        """À l'apparition d'un monstre : lance en fond l'inscription des
        joueurs prévus dans cette zone, et réveille ceux du mode auto (le
        combat n'attend pas)."""
        self.__dict__.setdefault("_auto_scenes", {})[channel_id] = (encounter, view, message)
        if self.auto_join_plan.get(channel_id):
            self._spawn_task(self._auto_register(channel_id, encounter, view, message))
        for user_id in list(self.auto_join_plan.get(AUTO, {})):
            self._wake_auto(user_id)

    def _spawn_task(self, coro):
        tasks = self.__dict__.setdefault("_auto_join_tasks", set())
        task = asyncio.ensure_future(coro)
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return task

    def _still_open(self, channel_id: int, encounter) -> bool:
        return (self.active_encounters.get(channel_id) is encounter
                and not getattr(encounter, "resolved", False))

    async def _member(self, channel_id: int, user_id: int):
        channel = self.bot.get_channel(channel_id)
        guild = getattr(channel, "guild", None)
        if guild is None:
            return None
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.DiscordException:
                member = None
        if member is None:
            _logger.info("Combat d'office : joueur %s introuvable sur le serveur", user_id)
        return member

    async def _join_as(self, channel_id: int, user_id: int, plan_key: int, view, message) -> bool:
        """Inscrit le joueur comme s'il avait cliqué sur « Combattre » ;
        décompte un combat de `plan_key` si ça a marché."""
        member = await self._member(channel_id, user_id)
        if member is None:
            return False
        try:
            ok, why = await self.register_participant(
                channel_id=channel_id, user_id=user_id,
                display_name=member.display_name, avatar_url=member.display_avatar.url)
        except Exception:  # noqa: BLE001 — un joueur ne bloque pas les autres
            _logger.exception("Combat d'office : inscription de %s impossible", user_id)
            return False
        if not ok:
            _logger.info("Combat d'office : %s non inscrit (%s)", user_id, why)
            return False
        left = self.auto_join_plan.get(plan_key, {}).get(user_id, 1) - 1
        self.set_auto_join(plan_key, user_id, left)
        await self.refresh_encounter_scene(channel_id)
        view.sync()
        try:
            await message.edit(view=view)
        except discord.DiscordException:
            pass
        return True

    async def _auto_register(self, channel_id: int, encounter, view, message,
                             sleep=asyncio.sleep) -> list[int]:
        """Inscrit les joueurs prévus dans CETTE zone, chacun après son délai
        tiré, comme s'ils avaient cliqué. Renvoie ceux qui ont été inscrits."""
        users = dict(self.auto_join_plan.get(channel_id, {}))
        if not users:
            return []
        delays = sorted((random.uniform(*AUTO_JOIN_DELAY), uid) for uid in users)
        joined: list[int] = []
        waited = 0.0
        for delay, user_id in delays:
            await sleep(delay - waited)
            waited = delay
            if not self._still_open(channel_id, encounter):
                break
            if user_id not in self.auto_join_plan.get(channel_id, {}):
                continue  # annulé entre-temps
            if await self._join_as(channel_id, user_id, channel_id, view, message):
                joined.append(user_id)
        return joined

    # ------------------------------------------------------------ mode auto

    def _after_auto_fight(self, encounter) -> None:
        """Fin d'un combat : ceux du mode auto qui y étaient repartent."""
        auto = self.auto_join_plan.get(AUTO, {})
        for user_id in list(getattr(encounter, "participants", {}) or {}):
            if user_id in auto:
                self._wake_auto(user_id)

    def _wake_auto(self, user_id: int) -> None:
        """Une décision à la fois par joueur : une décision déjà en attente
        verra aussi le nouveau monstre."""
        pending = self.__dict__.setdefault("_auto_pending", set())
        if user_id in pending:
            return
        pending.add(user_id)
        task = self._spawn_task(self._auto_decide(user_id))
        task.add_done_callback(lambda _t: pending.discard(user_id))

    def _busy(self, user_id: int) -> bool:
        """Déjà dans un combat pas encore joué : jamais deux à la fois."""
        return any(user_id in e.participants and not e.resolved
                   for e in self.active_encounters.values())

    async def _accessible_zones(self, user_id: int) -> set[int]:
        """Zones que son rang Discord lui ouvre (rang de la zone ≤ le sien)."""
        from app.bot.rank_roles import RANK_ORDER, current_rank
        from app.infrastructure.encounters.farm_zone_loader import list_zone_channels, list_zones

        channels = list_zone_channels()
        if not channels:
            return set()
        member = await self._member(channels[0], user_id)
        if member is None:
            return set()
        mine = current_rank(member)
        level = RANK_ORDER.index(mine) if mine in RANK_ORDER else -1
        ranks = {int(z.get("channel_id") or 0): z.get("rank") or "" for z in list_zones()}
        return {c for c in channels
                if ranks.get(c, "") not in RANK_ORDER or RANK_ORDER.index(ranks[c]) <= level}

    def _candidates(self, zones: set[int], now: datetime) -> tuple[list, float | None]:
        """Combats ouverts dans ses zones depuis au moins le délai minimum ;
        sinon, dans combien de secondes le plus récent le sera."""
        ready, wait = [], None
        for channel_id, encounter in list(self.active_encounters.items()):
            if channel_id not in zones or encounter.resolved:
                continue
            age = (now - encounter.started_at).total_seconds()
            if age >= AUTO_JOIN_DELAY[0]:
                ready.append((channel_id, encounter))
            else:
                wait = min(wait or 1e9, AUTO_JOIN_DELAY[0] - age)
        return ready, wait

    async def _auto_decide(self, user_id: int, sleep=asyncio.sleep) -> int | None:
        """Mode auto : après un délai naturel, rejoint parmi les combats
        ouverts de ses zones celui qui rapporte le plus d'XP, et seulement
        s'il le gagnerait SEUL. Renvoie le salon rejoint."""
        await sleep(random.uniform(*AUTO_JOIN_DELAY))
        for _ in range(5):
            if user_id not in self.auto_join_plan.get(AUTO, {}) or self._busy(user_id):
                return None
            zones = await self._accessible_zones(user_id)
            ready, wait = self._candidates(zones, datetime.now(UTC))
            if not ready:
                if wait is None:
                    return None
                await sleep(wait + random.uniform(0, AUTO_JOIN_DELAY[1] - AUTO_JOIN_DELAY[0]))
                continue
            scored = []
            for channel_id, encounter in ready:
                xp = await asyncio.to_thread(encounter_xp, encounter)
                scored.append((xp, channel_id, encounter))
            scored.sort(key=lambda t: -t[0])
            for xp, channel_id, encounter in scored:
                rate = await asyncio.to_thread(
                    self.encounter_service.solo_win_rate, encounter, user_id, AUTO_SOLO_RUNS)
                if rate < AUTO_SOLO_WIN_RATE:
                    _logger.info("Combat auto : %s passe %s (XP %s, victoire seul %.0f %%)",
                                 user_id, encounter.mob_state.code, xp, rate * 100)
                    continue
                if not self._still_open(channel_id, encounter) or self._busy(user_id):
                    continue
                scene = self.__dict__.get("_auto_scenes", {}).get(channel_id)
                if scene is None or scene[0] is not encounter:
                    continue
                _, view, message = scene
                if await self._join_as(channel_id, user_id, AUTO, view, message):
                    self._spawn_task(self._auto_launch(channel_id, encounter, user_id))
                    return channel_id
            return None
        return None

    async def _auto_launch(self, channel_id: int, encounter, user_id: int,
                           sleep=asyncio.sleep) -> bool:
        """Clique sur Lancer 15 à 45 s après son ouverture (ou après son
        arrivée, s'il est venu plus tard), sauf si quelqu'un l'a fait avant."""
        now = datetime.now(UTC)
        opens = max(encounter.launch_after or now, now)
        delay = (opens - now).total_seconds() + random.uniform(*AUTO_LAUNCH_DELAY)
        await sleep(delay)
        if not self._still_open(channel_id, encounter) or user_id not in encounter.participants:
            return False  # quelqu'un a lancé avant, ou le combat est fini
        ok, why = self.request_launch(channel_id, user_id)
        _logger.info("Combat auto : %s lance le combat de %s (%s)", user_id, channel_id, why)
        return ok


def encounter_xp(encounter) -> int:
    """XP de base que rapporte le combat (meute et lune comprises), comme
    `apply_rewards` la calcule : sert à choisir le meilleur combat."""
    from app.domain.services import pack_service
    from app.infrastructure.db.repositories.mob_repository import MobRepository
    from app.infrastructure.db.session import get_db_session

    states = list(getattr(encounter, "mobs", None) or [encounter.mob_state])
    with get_db_session() as session:
        repo = MobRepository(session)
        definitions = [repo.get_by_code(s.code) for s in states]
    if any(d is None for d in definitions):
        return 0
    lunar = getattr(encounter, "lunar", None)
    factor = lunar.rule.rewards if lunar is not None else 1.0
    return round(pack_service.pack_reward([d.xp_reward for d in definitions]) * factor)
