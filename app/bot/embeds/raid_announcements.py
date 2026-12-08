"""Textes des annonces du raid (07/12/2026, décision de l'auteur) : fermeture
des inscriptions, teaser 5 min avant l'assaut, décompte 30 s avant,
réouverture à minuit. Adressés à tout le salon (« vous »), rôle mentionné."""

from app.shared.formatters import format_int


def _names(names: list[str]) -> str:
    names = [f"**{n}**" for n in names]
    if len(names) <= 1:
        return "".join(names)
    if len(names) > 12:
        return ", ".join(names[:12]) + f" et {len(names) - 12} autres"
    return ", ".join(names[:-1]) + " et " + names[-1]


def close_text(role: str, boss: str, fight: str, names: list[str]) -> str:
    if not names:
        return (f"{role} 🔒 **Les inscriptions au raid sont closes.** Personne ne s'est inscrit : "
                f"**{boss}** se repose ce soir. Les inscriptions rouvrent à minuit !")
    n = len(names)
    return (f"{role} 🔒 **Les inscriptions au raid sont closes !** "
            f"{n} aventurier{'s' if n > 1 else ''} affronter{'ont' if n > 1 else 'a'} **{boss}** à **{fight}** : "
            f"{_names(names)}.\nRendez-vous ici pour suivre le combat en direct !")


def teaser_text(role: str, boss: str, fight: str, names: list[str], hp: int) -> str:
    return (f"{role} 🔥 **{boss} s'agite… l'assaut commence dans 5 minutes !**\n"
            f"Rendez-vous ici à **{fight}** pour suivre le combat **EN DIRECT** : {_names(names)} "
            f"{'vont' if len(names) > 1 else 'va'} tenter d'entamer ses **{format_int(hp)} PV**. "
            "Qui frappera le plus fort ? Qui tiendra la ligne ? Qui gardera l'équipe en vie ?\n"
            "Restez dans le coin, ça va secouer ! ⚔️")


def general_teaser_text(boss: str, channel_id: int, count: int) -> str:
    """Le rappel court du salon général, 5 min avant l'assaut."""
    return (f"🔥 **{boss} s'agite…** l'assaut commence dans **5 minutes** ! "
            f"{count} aventurier{'s' if count > 1 else ''} vont l'affronter : "
            f"venez suivre le combat en direct dans <#{channel_id}> ⚔️").replace(
        "1 aventurier vont", "1 aventurier va")


def countdown_text(role: str, seconds: int) -> str:
    if seconds <= 0:
        return f"{role} ⚔️ **C'EST PARTI !** Le combat s'engage…"
    if seconds >= 30:
        return f"{role} ⏳ **L'assaut commence dans 30 secondes !** Restez sur le salon pour ne rien manquer…"
    return f"{role} ⏳ **L'assaut commence dans {seconds} seconde{'s' if seconds > 1 else ''} !**"


def reopen_text(role: str, boss: str, hp: int, max_hp: int, close: str, fight: str) -> str:
    """Accompagne la bannière repostée à minuit : les boutons sont dessous."""
    return (f"{role} 🔓 **Les inscriptions au raid sont ouvertes !** **{boss}** vous attend "
            f"({format_int(hp)} / {format_int(max_hp)} PV).\n"
            f"🤝 **Rejoindre** juste en dessous, avant **{close}** : assaut à **{fight}**.")


def join_text(name: str, boss: str, count: int) -> str:
    """Une inscription, annoncée à tout le salon (08/12/2026)."""
    from discord.utils import escape_markdown

    bonus = min(50, max(0, (count - 1) * 5))
    tail = f" · bonus d'équipe **+{bonus} %**" if bonus else ""
    return (f"⚔️ **{escape_markdown(name)}** rejoint la bataille contre **{boss}** ! "
            f"({count} inscrit{'s' if count > 1 else ''}{tail})")


#: Secondes restantes montrées par le décompte (le message est modifié).
COUNTDOWN_STEPS = (20, 10, 5, 4, 3, 2, 1, 0)


def assault_recap_lines(contributions) -> tuple[list[str], list[str]]:
    """Fiche récap d'un assaut (07/12/2026, demande de l'auteur : on ne doit
    pas croire que seuls les dégâts comptent) : par joueur ⚔️ dégâts,
    🛡️ encaissé, 💚 soins et sa part (le calcul multi-métriques du raid), puis
    les distinctions « Rempart » et « Soutien » de la soirée."""
    from app.domain.services.reward_distribution_service import contribution_scores

    rows = list(contributions)
    scores = contribution_scores(rows)
    total = sum(scores.values()) or 1.0
    rows.sort(key=lambda c: scores[c.player_id], reverse=True)
    lines = [f"**{c.name}** — ⚔️ {format_int(c.damage_dealt)} · 🛡️ {format_int(c.damage_tanked)} · "
             f"💚 {format_int(c.hp_healed)} · **{round(100 * scores[c.player_id] / total)} %**"
             for c in rows]
    honors = []
    tank = max(rows, key=lambda c: c.damage_tanked, default=None)
    if tank is not None and tank.damage_tanked > 0:
        honors.append(f"🛡️ Rempart de la soirée : **{tank.name}** ({format_int(tank.damage_tanked)} encaissés)")
    healer = max(rows, key=lambda c: c.hp_healed, default=None)
    if healer is not None and healer.hp_healed > 0:
        honors.append(f"💚 Soutien de la soirée : **{healer.name}** ({format_int(healer.hp_healed)} PV soignés)")
    return lines, honors
