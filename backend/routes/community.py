"""Dashboard endpoints for the starboard (starboard.py), boost rewards (boosts.py) and the leave
message (farewell.py), for official groups and custom bots."""
from flask import Blueprint, jsonify, request

from .. import boosts, farewell, starboard
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit

community_bp = Blueprint("community", __name__, url_prefix="/api")
_MODULES = {"starboard": starboard, "boosts": boosts, "leave": farewell}


@community_bp.errorhandler(starboard.StarboardError)
@community_bp.errorhandler(boosts.BoostError)
@community_bp.errorhandler(farewell.LeaveError)
def _refused(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status


def _register(name, module):
    def read(ref):
        return jsonify(module.overview(ref))

    def save(ref):
        module.save_settings(ref, request.get_json(silent=True) or {})
        return jsonify(module.overview(ref))
    read.__name__, save.__name__ = f"{name}_overview", f"{name}_save"
    dual_route(community_bp, f"/{name}", ["GET"])(rate_limit(requests_per_minute=60)(read))
    dual_route(community_bp, f"/{name}", ["PUT"])(rate_limit(requests_per_minute=30)(save))


for _name, _module in _MODULES.items():
    _register(_name, _module)
