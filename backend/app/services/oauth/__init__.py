"""OAuth providers for external service integrations."""

from .base import OAuthProvider, TokenResponse, UserInfo
from .github import GitHubOAuthProvider

__all__ = [
    "OAuthProvider",
    "TokenResponse",
    "UserInfo",
    "GitHubOAuthProvider",
]

