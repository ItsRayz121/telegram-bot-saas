"""Guildizer configuration — loads from environment only. No Telegizer coupling."""
import os
from dotenv import load_dotenv

load_dotenv()

# Public address of the Guildizer web API. The bot worker builds links to it too ("Add to
# a server", re-add links), and used to send people to localhost when the variable was only
# set on the web service. On Railway the default is the live address; elsewhere localhost.
_DEFAULT_API = ("https://guild-api.telegizer.com" if os.getenv("RAILWAY_ENVIRONMENT_ID")
                or os.getenv("RAILWAY_ENVIRONMENT") else "http://localhost:5000")


class Config:
    # Discord
    DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")
    DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
    DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
    DISCORD_REDIRECT_URI = (os.getenv("DISCORD_REDIRECT_URI")
                            or f"{os.getenv('BACKEND_URL') or _DEFAULT_API}/auth/discord/callback")
    # Permission bitfield requested when inviting the bot to a server.
    # Empty -> a sensible default computed in discord_api.bot_invite_permissions().
    DISCORD_BOT_PERMISSIONS = os.getenv("DISCORD_BOT_PERMISSIONS", "")

    # AI assistant (optional — all AI features degrade gracefully when unset).
    # Provider-agnostic: pick the backend via GUILDIZER_AI_PROVIDER.
    #   openai      -> OpenAI Chat Completions (default; gpt-4o-mini does text + vision)
    #   openrouter  -> OpenAI-compatible gateway (e.g. DeepSeek for cheap text)
    #   anthropic   -> Claude (legacy / fallback)
    AI_PROVIDER = os.getenv("GUILDIZER_AI_PROVIDER", "openai").strip().lower()
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
    OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")  # legacy provider
    # Text model. Empty -> a sensible per-provider default (ai._text_model()).
    AI_MODEL = os.getenv("GUILDIZER_AI_MODEL", "")
    # Vision/NSFW image moderation always needs a vision-capable model. When an
    # OpenAI key is present this model is used for images regardless of the text
    # provider, so DeepSeek-on-OpenRouter users still get working image checks.
    VISION_MODEL = os.getenv("GUILDIZER_VISION_MODEL", "gpt-4o-mini")
    AI_MAX_TOKENS = int(os.getenv("GUILDIZER_AI_MAX_TOKENS", "600"))

    # twitterapi.io — shared platform key for X raid auto-verify (owners can also
    # bring their own account-level key from the dashboard). Optional: absent = manual.
    TWITTERAPI_IO_KEY = os.getenv("TWITTERAPI_IO_KEY", "")

    # Billing — NOWPayments (reuse the account; separate webhook endpoint)
    NOWPAYMENTS_API_KEY = os.getenv("NOWPAYMENTS_API_KEY", "")
    NOWPAYMENTS_IPN_SECRET = os.getenv("NOWPAYMENTS_IPN_SECRET", "")
    PRO_PRICE_USD = float(os.getenv("PRO_PRICE_USD", "9"))
    PRO_PERIOD_DAYS = int(os.getenv("PRO_PERIOD_DAYS", "30"))

    # Database (own DB — never shared with Telegizer)
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///instance/guildizer.db")

    # Platform admins — comma-separated Discord user ids with admin-panel access.
    ADMIN_USER_IDS = {
        int(x) for x in os.getenv("ADMIN_USER_IDS", "").replace(" ", "").split(",") if x.isdigit()
    }

    # Super-admin bridge: a Telegizer super-admin reaches the Guildizer admin
    # panel using their existing telegizer.com email login (NO Discord login).
    # We trust the main site as the identity provider by validating the caller's
    # token against its own /api/auth/me — so we never import Telegizer code or
    # share a database; we just call its public endpoint. TELEGIZER_API_URL must
    # be the main BACKEND API base, i.e. https://api.telegizer.com — NOT the
    # www/frontend host https://telegizer.com (that's Vercel, which has no /api
    # route and will 404, silently disabling the bridge). Empty = bridge disabled.
    # Default to the known Telegizer backend API base so the bridge keeps working
    # even if the env var is dropped on a redeploy (the recurring cause of
    # "Guildizer Admin Access Required"). Override only if the API host differs.
    TELEGIZER_API_URL = (os.getenv("TELEGIZER_API_URL") or "https://api.telegizer.com").rstrip("/")

    # Shared with the Telegizer backend (same value on both services). Signs the
    # "Continue with Discord" tickets and authenticates our server-to-server calls
    # to Telegizer (DM card: name + referral stats). Empty = both are off.
    BRIDGE_SECRET = os.getenv("GUILDIZER_BRIDGE_SECRET", "")

    # Fernet key for encrypting custom-bot tokens at rest (crypto.py).
    # Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # If unset, crypto.py derives a key from SECRET_KEY (dev fallback only).
    ENCRYPTION_KEY = os.getenv("GUILDIZER_ENCRYPTION_KEY", "")

    # App
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me")
    FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")
    # Path on the frontend the Discord OAuth flow returns to. Guildizer lives as a
    # section inside telegizer.com, so this is "/guildizer" in production.
    GUILDIZER_FRONTEND_PATH = os.getenv("GUILDIZER_FRONTEND_PATH", "/guildizer")
    BACKEND_URL = os.getenv("BACKEND_URL") or _DEFAULT_API
    PORT = int(os.getenv("PORT", "5000"))

    # Session cookie. In production (cross-site frontend/api domains) set
    # SESSION_COOKIE_SECURE=true and SESSION_COOKIE_SAMESITE=None.
    SESSION_COOKIE_NAME = os.getenv("SESSION_COOKIE_NAME", "guildizer_session")
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
    SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
    SESSION_MAX_AGE = int(os.getenv("SESSION_MAX_AGE", str(60 * 60 * 24 * 14)))  # 14 days

    # Kill switches, read on every call so a Railway variable change takes effect
    # on the next restart without a code deploy.
    @staticmethod
    def activity_enabled() -> bool:
        """Dashboard inside Discord (Activity login + "Open in Discord" buttons). On by default;
        set GUILDIZER_ACTIVITY_ENABLED=0 to switch it off. If Activities aren't set up in the
        Developer Portal yet, "Open in Discord" falls back to the web link."""
        return os.getenv("GUILDIZER_ACTIVITY_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def welcome_enabled() -> bool:
        """Post a "here's your dashboard" message when the official bot joins a server."""
        return os.getenv("GUILDIZER_WELCOME_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def privacy_delete_enabled() -> bool:
        """The "Delete my data" button on /privacy. Set GUILDIZER_PRIVACY_DELETE_ENABLED=0 to
        hide it; /privacy then shows the data and points to the contact page instead."""
        return os.getenv("GUILDIZER_PRIVACY_DELETE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def ai_optout_enabled() -> bool:
        """Honour /privacy AI opt-outs on the message path. Set GUILDIZER_AI_OPTOUT_ENABLED=0 to
        stop checking them (opted-out members get AI replies again; their choice stays saved)."""
        return os.getenv("GUILDIZER_AI_OPTOUT_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def live_pulse_enabled() -> bool:
        """Live bits on a server's dashboard: bot online dot, live member count, latest
        moderation actions. Set GUILDIZER_LIVE_PULSE_ENABLED=0 to hide them."""
        return os.getenv("GUILDIZER_LIVE_PULSE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def private_log_channel_enabled() -> bool:
        """"Create a private channel for me" on the log / alert pickers: the bot creates a
        staff-only text channel in the server. Set GUILDIZER_PRIVATE_LOG_CHANNEL_ENABLED=0
        to hide the button and refuse the request (existing channels are untouched)."""
        return os.getenv("GUILDIZER_PRIVATE_LOG_CHANNEL_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def full_access_invite_enabled() -> bool:
        """Offer "Full access (Administrator)" next to the normal add link. Set
        GUILDIZER_FULL_ACCESS_INVITE_ENABLED=0 and ?access=full asks for the normal
        limited set again. Servers that already granted Administrator keep it."""
        return os.getenv("GUILDIZER_FULL_ACCESS_INVITE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    @classmethod
    def require_bot_token(cls) -> str:
        if not cls.DISCORD_BOT_TOKEN:
            raise RuntimeError(
                "DISCORD_BOT_TOKEN is not set. Copy .env.example to .env and fill it in."
            )
        return cls.DISCORD_BOT_TOKEN
