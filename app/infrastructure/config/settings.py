from pydantic_settings import BaseSettings, SettingsConfigDict


# Valeur sentinelle : si admin_session_secret reste à ça, la webapp refuse de démarrer.
# Un secret connu publiquement permet de forger un cookie admin et de bypass l'auth.
ADMIN_SESSION_SECRET_DEFAULT = "dev-secret-change-in-prod"


class Settings(BaseSettings):
    discord_token: str
    database_url: str
    env: str = "development"
    debug: bool = True
    beta_channel_id: int
    encounter_channel_id: int
    # Salons où les commandes joueur sont autorisées (env COMMAND_CHANNELS,
    # IDs séparés par virgule). Vide → rétrocompat : on retombe sur
    # [beta_channel_id].
    command_channels: str = ""
    # Channel dédié aux world bosses. Optionnel pour rester rétrocompatible
    # avec les .env existants qui n'ont pas encore l'ID. Si 0/None, fallback
    # vers encounter_channel_id (les bosses sortent dans le même canal).
    boss_channel_id: int = 0
    # Salon des GROS événements (EVENT_CHANNEL_ID). Les petits — coffre, petite
    # fille, forge sacrée — paraissent dans le salon général
    # (`rank_announce_channel_id`) : réglage `channel` de chaque événement dans
    # events.json (décision de l'auteur, 10/11/2026). Défaut = salon général.
    event_channel_id: int = 1485329709201096796
    # Rôle mentionné à chaque événement (EVENT_PING_ROLE_ID). 0 = pas de mention.
    event_ping_role_id: int = 0
    # Salon des défis de rôle (/defi) : programme du jour à minuit, résultats
    # le dimanche à 20 h. Défaut = salon général (choix de l'auteur, 25/10/2026).
    # Override possible via ROLE_TRIAL_CHANNEL_ID dans .env ; 0 = pas d'annonce.
    role_trial_channel_id: int = 1485329709201096796
    # Salon des annonces de PROMOTION de rang (épreuve réussie). Défaut = salon
    # général (choix de l'auteur, 26/10/2026). Override via
    # RANK_ANNOUNCE_CHANNEL_ID ; 0 = pas d'annonce.
    rank_announce_channel_id: int = 1485329709201096796
    # Invitation au serveur, affichée sur la page d'accueil du site (vide = pas
    # de bouton).
    discord_invite_url: str = ""
    # Serveur Discord principal (pour la gestion des rôles via l'admin web).
    # 0 = feature de gestion de rôles désactivée.
    discord_guild_id: int = 0
    # Salon d'accueil des nouveaux membres (on_member_join, nécessite l'intent
    # SERVER MEMBERS). 0 = désactivé.
    welcome_channel_id: int = 0
    # Salon du règlement : panneau « J'accepte le règlement » posté par le bot
    # (accepter ouvre le jeu, cf. rules_gate). 0 = pas de panneau.
    rules_channel_id: int = 1485372597360267364
    # Salon du tutoriel (/tuto + panneau « Commencer le tutoriel »).
    tutorial_channel_id: int = 1485370580881375343
    # Salon de la tour solo : le bot y épingle le guide de la tour (le guide du
    # world boss va dans `boss_channel_id`). 0 = pas de guide.
    tower_channel_id: int = 1485373559105655095
    # Salon des records : tableau mis à jour chaque nuit à minuit (heure de
    # Paris) et records tombés dans la nuit. 0 = pas de salon.
    records_channel_id: int = 1568684357819048008
    # Salon des cartes à collectionner (« gambling addict ») : on y ouvre les
    # boosters de Sorn, en public ; le guide y est épinglé. 0 = pas de salon.
    gambling_channel_id: int = 1485330022914068652
    # Rôle attribué automatiquement à chaque nouveau membre (ex : "Sakura
    # Leveling"). 0 = pas d'attribution auto. Le bot doit avoir "Gérer les
    # rôles" et être au-dessus de ce rôle dans la hiérarchie.
    default_member_role_id: int = 0
    # Rôle "chad" : toggle via /chad, mentionné (@chad) par le bouton
    # "Demander de l'aide" des encounters. 0 = feature désactivée (fallback
    # sur l'ancienne liste DB). Le bot doit avoir "Gérer les rôles" et être
    # au-dessus de ce rôle dans la hiérarchie.
    chad_role_id: int = 0
    # Rôles Discord de RANG (accès aux zones de farm gaté par palier). Format
    # env RANK_ROLE_IDS : "F:123,E:456,D:...,C:...,B:...,A:...,S:...,SS:...,SSS:...".
    # Le Rang F se reçoit en ACCEPTANT LE RÈGLEMENT (parcours d'arrivée,
    # `app/bot/access.py`) ; les suivants à l'épreuve (`/epreuve`) ou par
    # `/admin set_rank`. Le bot doit avoir "Gérer les rôles" et être AU-DESSUS.
    rank_role_ids: str = ""
    # Rôle « Aventurier » (08/11/2026) : tutoriel fini ou passé. Il ouvre le
    # reste du serveur (général, annonces, raid, événements, records…), cf.
    # `/admin acces`. 0 = rôle non donné.
    adventurer_role_id: int = 0
    # URL publique du webapp skill tree (utilisée par le bouton 'Vue détaillée'
    # de /skill). Sans valeur, on retombe sur l'URL locale http://localhost:8000.
    webapp_base_url: str = "http://localhost:8000"
    # Dossier des sauvegardes de la nuit (scripts/backup_db.sh), surveillé par
    # l'alerte « Sauvegarde en retard ». Vide = non surveillé (poste de dev).
    backup_dir: str = ""
    admin_discord_ids: str = ""

    # Discord OAuth2 — utilisé par la webapp admin pour authentifier les
    # utilisateurs via leur compte Discord. Récupère client_id/secret
    # depuis la Discord Developer Portal (section OAuth2 de l'app).
    discord_client_id: str = ""
    discord_client_secret: str = ""
    # URL publique du redirect OAuth (à enregistrer dans Discord Portal
    # > OAuth2 > Redirects). Ex : http://151.80.233.231:8001/admin/auth/callback
    oauth_redirect_uri: str = "http://localhost:8001/admin/auth/callback"
    # Clé pour signer les cookies de session admin. Générer avec
    # `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
    # Le défaut est volontairement reconnaissable : la webapp refuse de démarrer
    # tant qu'on ne l'a pas redéfini dans .env (assert_safe_secret()).
    admin_session_secret: str = ADMIN_SESSION_SECRET_DEFAULT

    # Cookies de session/oauth en `Secure` (HTTPS only). Mettre à True en prod
    # derrière TLS. Laisser False en local HTTP (sinon le cookie n'est jamais
    # envoyé et le login boucle).
    admin_cookie_secure: bool = False

    # Si True, les éditions de contenu via l'admin web sont commitées + poussées
    # sur git (beta). Nécessite une clé de déploiement write sur le VPS.
    # Désactivé par défaut : le contenu est tout de même écrit dans les JSON
    # locaux (reseed-safe) même sans push.
    content_git_push: bool = False

    # Génération d'images d'items. "pollinations" (gratuit sans clé, défaut) ou
    # "cloudflare" (Workers AI — meilleure qualité + negative prompts, gratuit
    # avec un compte). Si "cloudflare" mais creds absents → repli pollinations.
    image_gen_provider: str = "pollinations"   # pollinations | cloudflare | google
    image_gen_model: str = ""           # override optionnel du modèle
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    google_api_key: str = ""            # Google AI Studio (Gemini/Imagen)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def command_channel_ids(self) -> list[int]:
        """Salons autorisés pour les commandes joueur. Fallback sur le canal
        beta si non configuré (rétrocompat)."""
        if not self.command_channels.strip():
            return [self.beta_channel_id]
        return [
            int(part.strip())
            for part in self.command_channels.split(",")
            if part.strip()
        ]

    @property
    def cards_channel(self) -> str:
        """« le salon des cartes », cliquable quand il est réglé (01/12/2026,
        demande de l'auteur : la Prochaine étape mène au salon)."""
        return f"<#{self.gambling_channel_id}>" if self.gambling_channel_id else "le salon des cartes"

    @property
    def rank_roles(self) -> dict[str, int]:
        """Mapping rang (F, E, D, C, B, A, S, SS, SSS) → Discord role id.
        Parsé depuis RANK_ROLE_IDS. Vide → feature de rang désactivée."""
        out: dict[str, int] = {}
        for part in self.rank_role_ids.split(","):
            part = part.strip()
            if not part or ":" not in part:
                continue
            rank, _, rid = part.partition(":")
            rank, rid = rank.strip().upper(), rid.strip()
            if rank and rid.isdigit():
                out[rank] = int(rid)
        return out

    @property
    def admin_ids(self) -> list[int]:
        if not self.admin_discord_ids:
            return []
        return [
            int(part.strip())
            for part in self.admin_discord_ids.split(",")
            if part.strip()
        ]

    def assert_safe_admin_secret(self) -> None:
        """Refuse de démarrer si le secret de signature de cookie est resté au défaut.
        Sans ça, n'importe qui peut forger un cookie admin via le secret public du repo."""
        if self.admin_session_secret == ADMIN_SESSION_SECRET_DEFAULT:
            raise RuntimeError(
                "admin_session_secret est au défaut public — refuse de démarrer. "
                "Générez un secret : python -c 'import secrets; print(secrets.token_urlsafe(32))' "
                "et définissez ADMIN_SESSION_SECRET dans .env."
            )


settings = Settings()