"""Guildizer Flask API (Phase 0).

Standalone web service for the dashboard. Runs separately from the Discord bot
(see bot.py). Zero imports from the Telegizer codebase.
"""
from urllib.parse import urlparse

from flask import Flask, jsonify, request
from flask_cors import CORS

from admin_api import admin_bp
from auth import auth_bp
from automation_api import automation_bp
from billing_api import billing_bp
from backups_api import backups_bp
from boosts_api import boosts_bp
from campaigns_api import campaigns_bp
from config import Config
from content_api import content_bp
from crm_api import crm_bp
from custom_bots_api import custom_bots_bp
from database import init_db
from growth_api import growth_bp
from guilds_api import guilds_bp
from knowledge_api import knowledge_bp
from campaign_workspace import workspace_bp
from raid_auto_api import raid_auto_bp
from analytics_insights import insights_bp
from leveling_api import leveling_bp
from command_table_api import command_table_bp
from protection_api import protection_bp
from shared_bans_api import shared_bans_bp
from appeals_api import appeals_bp
from social_alerts_api import social_alerts_bp
from engagement_api import engagement_bp
from giveaways_api import giveaways_bp
from quizzes_api import quizzes_bp
from rewards_api import rewards_bp
from spam_list_api import spam_list_bp
from self_roles_api import self_roles_bp
from roles_api import roles_bp
from role_apps_api import role_apps_bp
from approvals_api import approvals_bp
from settings_api import settings_bp
from starboard_api import starboard_bp
from team_api import team_bp
from bot_sharing import bot_sharing_bp
from notifications_api import notifications_extra_bp
from ui_prefs_api import ui_prefs_bp
from tickets_api import tickets_bp
from ai_settings_api import ai_settings_bp


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = Config.SECRET_KEY

    # Allow the Vite dev server + (later) the production dashboard.
    CORS(app, resources={r"/*": {"origins": [Config.FRONTEND_URL]}}, supports_credentials=True)

    # CSRF defense-in-depth: state-changing requests from a browser must come
    # from our own frontend. Server-to-server callers (NOWPayments IPN, inbound
    # webhooks) send no Origin header, so they pass untouched.
    _allowed_origin = urlparse(Config.FRONTEND_URL).netloc.lower()

    @app.before_request
    def _reject_cross_site_writes():
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        origin = request.headers.get("Origin")
        if not origin:
            return None
        host = urlparse(origin).netloc.lower()
        if host == _allowed_origin:
            return None
        # The dashboard running inside Discord (Activity) is served from our own
        # app's proxy host, <client_id>.discordsays.com. Exactly that host, never
        # another app's.
        if Config.DISCORD_CLIENT_ID and host == f"{Config.DISCORD_CLIENT_ID}.discordsays.com".lower():
            return None
        return jsonify(error="cross_origin_rejected"), 403

    @app.after_request
    def _security_headers(resp):
        # JSON API only: nothing here should ever be framed, sniffed or rendered.
        resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none';")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

    if Config.SECRET_KEY == "dev-secret-change-me" and Config.SESSION_COOKIE_SECURE:
        # Secure cookies are only enabled in production; a public default key would let
        # anyone forge a session. Loud, but not fatal: crashing would take the live API down.
        app.logger.critical("FLASK_SECRET_KEY is unset/default in a production-like config — "
                            "Guildizer sessions are forgeable. Set FLASK_SECRET_KEY now.")

    init_db()

    app.register_blueprint(auth_bp)
    app.register_blueprint(workspace_bp)
    app.register_blueprint(raid_auto_bp)
    app.register_blueprint(insights_bp)
    app.register_blueprint(guilds_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(protection_bp)
    app.register_blueprint(shared_bans_bp)
    app.register_blueprint(appeals_bp)
    app.register_blueprint(social_alerts_bp)
    app.register_blueprint(giveaways_bp)
    app.register_blueprint(quizzes_bp)
    app.register_blueprint(rewards_bp)
    app.register_blueprint(spam_list_bp)
    app.register_blueprint(engagement_bp)
    app.register_blueprint(self_roles_bp)
    app.register_blueprint(roles_bp)
    app.register_blueprint(role_apps_bp)
    app.register_blueprint(approvals_bp)
    app.register_blueprint(tickets_bp)
    app.register_blueprint(starboard_bp)
    app.register_blueprint(boosts_bp)
    app.register_blueprint(backups_bp)
    app.register_blueprint(leveling_bp)
    app.register_blueprint(command_table_bp)
    app.register_blueprint(campaigns_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(custom_bots_bp)
    app.register_blueprint(content_bp)
    app.register_blueprint(automation_bp)
    app.register_blueprint(growth_bp)
    app.register_blueprint(crm_bp)
    app.register_blueprint(knowledge_bp)
    app.register_blueprint(team_bp)
    app.register_blueprint(bot_sharing_bp)
    app.register_blueprint(notifications_extra_bp)
    app.register_blueprint(ui_prefs_bp)
    app.register_blueprint(ai_settings_bp)

    @app.get("/")
    def root():
        return jsonify(service="guildizer-api", status="ok")

    @app.get("/health")
    def health():
        return jsonify(
            service="guildizer-api",
            status="healthy",
            discord_client_id=Config.DISCORD_CLIENT_ID or None,
        )

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=Config.PORT, debug=True)
