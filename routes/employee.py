"""Employee Blueprint (Phase 5: dashboard shell only)."""
from flask import Blueprint, render_template

from utils.decorators import employee_required

bp = Blueprint("employee", __name__, url_prefix="/employee")


@bp.route("/dashboard")
@employee_required
def dashboard():
    return render_template("employee/dashboard.html")