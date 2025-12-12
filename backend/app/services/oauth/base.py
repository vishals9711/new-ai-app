"""Base OAuth provider interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, List, Dict, Any


@dataclass
class TokenResponse:
    """OAuth token response."""
    access_token: str
    token_type: str = "bearer"
    refresh_token: Optional[str] = None
    expires_in: Optional[int] = None  # Seconds until expiration
    expires_at: Optional[datetime] = None
    scope: Optional[str] = None
    
    def get_scopes(self) -> List[str]:
        """Get scopes as list."""
        if not self.scope:
            return []
        return self.scope.split(",") if "," in self.scope else self.scope.split(" ")


@dataclass
class UserInfo:
    """User information from OAuth provider."""
    id: str
    username: Optional[str] = None
    email: Optional[str] = None
    name: Optional[str] = None
    avatar_url: Optional[str] = None
    profile_url: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class OAuthProvider(ABC):
    """Abstract base class for OAuth providers."""
    
    # Provider identifier (e.g., "github", "linear")
    provider_name: str = ""
    
    # OAuth endpoints
    authorize_url: str = ""
    token_url: str = ""
    user_info_url: str = ""
    
    # Default scopes
    default_scopes: List[str] = []
    
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
    ):
        """
        Initialize OAuth provider.
        
        Args:
            client_id: OAuth client ID
            client_secret: OAuth client secret
            redirect_uri: OAuth callback URI
        """
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
    
    @abstractmethod
    def get_authorize_url(self, state: str, scopes: Optional[List[str]] = None) -> str:
        """
        Get the authorization URL for the OAuth flow.
        
        Args:
            state: State parameter for CSRF protection
            scopes: Optional list of scopes (uses default_scopes if not provided)
            
        Returns:
            Authorization URL to redirect user to
        """
        pass
    
    @abstractmethod
    async def exchange_code(self, code: str) -> TokenResponse:
        """
        Exchange authorization code for access token.
        
        Args:
            code: Authorization code from callback
            
        Returns:
            TokenResponse with access token and metadata
        """
        pass
    
    @abstractmethod
    async def refresh_token(self, refresh_token: str) -> TokenResponse:
        """
        Refresh an expired access token.
        
        Args:
            refresh_token: Refresh token
            
        Returns:
            New TokenResponse with fresh access token
        """
        pass
    
    @abstractmethod
    async def get_user_info(self, access_token: str) -> UserInfo:
        """
        Get user information from the provider.
        
        Args:
            access_token: Valid access token
            
        Returns:
            UserInfo with user details
        """
        pass
    
    @abstractmethod
    async def revoke_token(self, access_token: str) -> bool:
        """
        Revoke an access token (if supported by provider).
        
        Args:
            access_token: Token to revoke
            
        Returns:
            True if revocation succeeded
        """
        pass

