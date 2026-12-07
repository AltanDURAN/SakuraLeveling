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


def countdown_text(role: str, seconds: int) -> str:
    if seconds <= 0:
        return f"{role} ⚔️ **C'EST PARTI !** Le combat s'engage…"
    if seconds >= 30:
        return f"{role} ⏳ **L'assaut commence dans 30 secondes !** Restez sur le salon pour ne rien manquer…"
    return f"{role} ⏳ **L'assaut commence dans {seconds} seconde{'s' if seconds > 1 else ''} !**"


def reopen_text(role: str, boss: str, hp: int, max_hp: int, close: str, fight: str) -> str:
    return (f"{role} 🔓 **Les inscriptions au raid sont ouvertes !** **{boss}** vous attend "
            f"({format_int(hp)} / {format_int(max_hp)} PV).\n"
            f"Cliquez sur « Rejoindre » sous son message avant **{close}** : assaut à **{fight}**.")


#: Secondes restantes montrées par le décompte (le message est modifié).
COUNTDOWN_STEPS = (20, 10, 5, 4, 3, 2, 1, 0)
