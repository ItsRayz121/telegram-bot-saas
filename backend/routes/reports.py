"""Member reports and raid review for official groups and custom bots (same URLs, same answers)."""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity

from .. import raid_review, report_review as rr
from ..group_ref import dual_route
from ..middleware.rate_limit import rate_limit

reports_bp = Blueprint("reports", __name__)


@rate_limit(requests_per_minute=60)
def list_reports(ref):
    """Newest first, without the saved messages (those come with one report)."""
    model, base = rr.query(ref)
    status = request.args.get("status")
    q = base.filter(model.status == status) if status in ("open", "resolved") else base
    limit = max(1, min(100, request.args.get("limit", 50, type=int)))
    offset = max(0, request.args.get("offset", 0, type=int))
    rows = q.order_by(model.created_at.desc(), model.id.desc()).offset(offset).limit(limit).all()
    return jsonify({"reports": [r.to_dict() for r in rows], "total": q.count(),
                    "open": base.filter(model.status == "open").count()})


@rate_limit(requests_per_minute=60)
def get_report(ref, report_id):
    model, base = rr.query(ref)
    row = base.filter(model.id == report_id).first()
    if not row:
        return jsonify({"error": "Report not found"}), 404
    times = base.filter(model.reported_user_id == row.reported_user_id).count() if row.reported_user_id else 0
    reward, penalty = rr.amounts(ref.settings)
    return jsonify({"report": {**row.to_dict(), "details": row.details, "times_reported": times},
                    "reward_xp": reward, "penalty_xp": penalty,
                    "xp_on": bool(ref.section("levels").get("enabled", True))})


@rate_limit(requests_per_minute=30)
def review_report(ref, report_id):
    outcome = (request.get_json(silent=True) or {}).get("outcome")
    if outcome not in ("good", "false"):
        return jsonify({"error": "outcome must be good or false"}), 400
    row = rr.decide(ref, report_id, outcome, int(get_jwt_identity()))
    if row is None:
        return jsonify({"error": "This report was already reviewed"}), 409
    return jsonify({"report": row.to_dict()})


@rate_limit(requests_per_minute=30)
def review_raid(ref, event_id):
    """verdict: "real" | "false" | null (undo)."""
    verdict = (request.get_json(silent=True) or {}).get("verdict")
    if verdict not in ("real", "false", None):
        return jsonify({"error": "verdict must be real, false or null"}), 400
    out = raid_review.review(ref, event_id, verdict)
    if out is None:
        return jsonify({"error": "Event not found"}), 404
    return jsonify(out)


for path, view, method in (("/reports", list_reports, "GET"), ("/reports/<int:report_id>", get_report, "GET"),
                           ("/reports/<int:report_id>/review", review_report, "POST"),
                           ("/raid-events/<int:event_id>/review", review_raid, "POST")):
    dual_route(reports_bp, path, [method])(view)
