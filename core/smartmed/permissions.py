from rest_framework.permissions import SAFE_METHODS, BasePermission


def role_of(user):
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser:
        return "admin"
    profile = getattr(user, "profile", None)
    return profile.role if profile else "viewer"


class RolePermission(BasePermission):
    """Admin, Store Manager, Viewer. Safe methods for all roles; writes per view."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        allowed = getattr(view, "write_roles", ("admin", "store_manager"))
        return role_of(request.user) in allowed


class AdminWritePermission(RolePermission):
    write_roles = ("admin",)


def require_role(user, *roles):
    return role_of(user) in roles
