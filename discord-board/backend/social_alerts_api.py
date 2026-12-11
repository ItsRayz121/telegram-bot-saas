"""Dashboard endpoints for social alerts (social_alerts.py)."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

import access
import social_alerts
from auth import login_required
from models import Guild

social_alerts_bp = Blueprint("social_alerts", __name__)
BASE = "/api/guilds/<int:guild_id>/social-alerts"


@social_alerts_bp.errorhandler(social_alerts.AlertError)
def _alert_error(exc):
    return jsonify(error=exc.code, message=exc.message), exc.status


def guild_route(bp, path, methods):
    """Signed-in managers of the server only; the view gets the Guild and the JSON body."""
    def deco(fn):
        @login_required
        def view(guild_id, **kw):
            ok, err = access.manage_or_403(g.db, g.user_id, guild_id)
            if not ok:
                return err
            body = request.get_json(silent=True)
            return fn(g.db.get(Guild, guild_id), body if isinstance(body, dict) else {}, **kw)
        bp.add_url_rule(path, fn.__name__, view, methods=methods)
        return fn
    return deco


@guild_route(social_alerts_bp, BASE, ["GET"])
def list_alerts(guild, body):
    return jsonify(social_alerts.overview(g.db, guild))


@guild_route(social_alerts_bp, BASE, ["POST"])
def create_alert(guild, body):
    return jsonify(alert=social_alerts.create(g.db, guild, g.user_id, body).to_dict()), 201


@guild_route(social_alerts_bp, BASE + "/<int:alert_id>", ["PUT"])
def update_alert(guild, body, alert_id):
    row = social_alerts.get(g.db, guild.id, alert_id)
    return jsonify(alert=social_alerts.update(g.db, guild, row, body).to_dict())


@guild_route(social_alerts_bp, BASE + "/<int:alert_id>", ["DELETE"])
def delete_alert(guild, body, alert_id):
    g.db.delete(social_alerts.get(g.db, guild.id, alert_id))
    g.db.commit()
    return jsonify(ok=True)


@guild_route(social_alerts_bp, BASE + "/<int:alert_id>/test", ["POST"])
def test_alert(guild, body, alert_id):
    social_alerts.send_test(g.db, guild, social_alerts.get(g.db, guild.id, alert_id))
    return jsonify(ok=True)
