"""Token authentication with server-side expiry + request IP helper."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework import exceptions


class ExpiringTokenAuthentication(TokenAuthentication):
    """DRF token auth that expires tokens older than TOKEN_TTL_SECONDS."""

    keyword = "Token"

    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        ttl = int(getattr(settings, "TOKEN_TTL_SECONDS", 28800))
        if token.created < timezone.now() - timedelta(seconds=ttl):
            token.delete()
            raise exceptions.AuthenticationFailed("Token has expired. Login again.")
        return user, token


def client_ip(request):
    """Best-effort client IP for audit and lockout records."""
    if request is None:
        return "unknown"
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or "unknown"
    return (request.META.get("REMOTE_ADDR") or "unknown")[:64]


def token_is_valid(key):
    """Return the user for a non-expired token key, else None."""
    if not key:
        return None
    try:
        token = Token.objects.select_related("user").filter(key=key).first()
    except Exception:
        return None
    if not token or not token.user.is_active:
        return None
    ttl = int(getattr(settings, "TOKEN_TTL_SECONDS", 28800))
    if token.created < timezone.now() - timedelta(seconds=ttl):
        token.delete()
        return None
    return token.user
