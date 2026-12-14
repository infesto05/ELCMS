"""Reusable authorization decorators.

Usage (decorator order matters: route() must be the outermost one):

    @bp.route("/something")
    @admin_required
    def something(): ...
"""
from functools import wraps

from flask import abort, g, redirect, url_for


def login_required(view):
    """Any logged-in user. Anonymous visitors are sent to /login."""
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.get("user") is None:
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped_view


def _role_required(role):
    """Build a decorator that requires one specific role."""
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            user = g.get("user")
            if user is None:
                return redirect(url_for("auth.login"))   # not logged in
            if user["role"] != role:
                abort(403)                               # wrong role
            return view(*args, **kwargs)
        return wrapped_view
    return decorator


admin_required = _role_required("admin")
employee_required = _role_required("employee")