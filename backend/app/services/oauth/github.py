"""GitHub OAuth provider implementation."""

import logging
from datetime import datetime, timedelta
from typing import Optional, List
from urllib.parse import urlencode

import httpx

from app.core.config import settings
from .base import OAuthProvider, TokenResponse, UserInfo

logger = logging.getLogger(__name__)


class GitHubOAuthProvider(OAuthProvider):
    """GitHub OAuth provider for repository access."""
    
    provider_name = "github"
    authorize_url = "https://github.com/login/oauth/authorize"
    token_url = "https://github.com/login/oauth/access_token"
    user_info_url = "https://api.github.com/user"
    
    # Default scopes for repository access
    default_scopes = ["repo", "read:user", "user:email"]
    
    def __init__(
        self,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        redirect_uri: Optional[str] = None,
    ):
        """
        Initialize GitHub OAuth provider.
        
        Uses settings if credentials not provided.
        """
        super().__init__(
            client_id=client_id or settings.GITHUB_CLIENT_ID,
            client_secret=client_secret or settings.GITHUB_CLIENT_SECRET,
            redirect_uri=redirect_uri or settings.GITHUB_REDIRECT_URI,
        )
    
    def get_authorize_url(self, state: str, scopes: Optional[List[str]] = None) -> str:
        """
        Get GitHub authorization URL.
        
        Args:
            state: State parameter for CSRF protection
            scopes: Optional list of scopes
            
        Returns:
            GitHub authorization URL
        """
        scope_list = scopes or self.default_scopes
        
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(scope_list),
            "state": state,
            "allow_signup": "true",
        }
        
        return f"{self.authorize_url}?{urlencode(params)}"
    
    async def exchange_code(self, code: str) -> TokenResponse:
        """
        Exchange authorization code for GitHub access token.
        
        Args:
            code: Authorization code from callback
            
        Returns:
            TokenResponse with access token
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_url,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                },
                headers={
                    "Accept": "application/json",
                },
            )
            
            if response.status_code != 200:
                logger.error(f"GitHub token exchange failed: {response.text}")
                raise ValueError(f"Token exchange failed: {response.status_code}")
            
            data = response.json()
            
            if "error" in data:
                logger.error(f"GitHub OAuth error: {data.get('error_description', data['error'])}")
                raise ValueError(data.get("error_description", data["error"]))
            
            # GitHub tokens don't expire by default, but we set a long expiry
            # for consistency with other providers
            return TokenResponse(
                access_token=data["access_token"],
                token_type=data.get("token_type", "bearer"),
                refresh_token=data.get("refresh_token"),
                scope=data.get("scope"),
                # GitHub tokens don't expire, set to 1 year
                expires_at=datetime.utcnow() + timedelta(days=365),
            )
    
    async def refresh_token(self, refresh_token: str) -> TokenResponse:
        """
        Refresh GitHub access token.
        
        Note: GitHub OAuth apps don't use refresh tokens by default.
        GitHub Apps with user-to-server tokens do support refresh.
        
        Args:
            refresh_token: Refresh token
            
        Returns:
            New TokenResponse
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_url,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
                headers={
                    "Accept": "application/json",
                },
            )
            
            if response.status_code != 200:
                logger.error(f"GitHub token refresh failed: {response.text}")
                raise ValueError(f"Token refresh failed: {response.status_code}")
            
            data = response.json()
            
            if "error" in data:
                raise ValueError(data.get("error_description", data["error"]))
            
            return TokenResponse(
                access_token=data["access_token"],
                token_type=data.get("token_type", "bearer"),
                refresh_token=data.get("refresh_token"),
                scope=data.get("scope"),
                expires_at=datetime.utcnow() + timedelta(days=365),
            )
    
    async def get_user_info(self, access_token: str) -> UserInfo:
        """
        Get GitHub user information.
        
        Args:
            access_token: Valid GitHub access token
            
        Returns:
            UserInfo with GitHub profile data
        """
        async with httpx.AsyncClient() as client:
            # Get user profile
            response = await client.get(
                self.user_info_url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            
            if response.status_code != 200:
                logger.error(f"GitHub user info failed: {response.text}")
                raise ValueError(f"Failed to get user info: {response.status_code}")
            
            data = response.json()
            
            # Get user emails (may need separate API call)
            email = data.get("email")
            if not email:
                email = await self._get_primary_email(client, access_token)
            
            return UserInfo(
                id=str(data["id"]),
                username=data.get("login"),
                email=email,
                name=data.get("name"),
                avatar_url=data.get("avatar_url"),
                profile_url=data.get("html_url"),
                metadata={
                    "bio": data.get("bio"),
                    "company": data.get("company"),
                    "location": data.get("location"),
                    "public_repos": data.get("public_repos"),
                    "followers": data.get("followers"),
                    "following": data.get("following"),
                },
            )
    
    async def _get_primary_email(self, client: httpx.AsyncClient, access_token: str) -> Optional[str]:
        """Get user's primary email from GitHub."""
        try:
            response = await client.get(
                "https://api.github.com/user/emails",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                },
            )
            
            if response.status_code == 200:
                emails = response.json()
                for email in emails:
                    if email.get("primary"):
                        return email.get("email")
                # Fallback to first email
                if emails:
                    return emails[0].get("email")
        except Exception as e:
            logger.warning(f"Failed to get GitHub emails: {e}")
        
        return None
    
    async def revoke_token(self, access_token: str) -> bool:
        """
        Revoke GitHub access token.
        
        Note: This requires the token to have been issued by a GitHub App,
        not an OAuth App. OAuth App tokens can only be revoked by the user.
        
        Args:
            access_token: Token to revoke
            
        Returns:
            True if revocation succeeded (or token was already invalid)
        """
        try:
            async with httpx.AsyncClient() as client:
                # GitHub OAuth Apps don't support programmatic revocation
                # This is a best-effort attempt for GitHub Apps
                response = await client.delete(
                    f"https://api.github.com/applications/{self.client_id}/token",
                    auth=(self.client_id, self.client_secret),
                    json={"access_token": access_token},
                    headers={
                        "Accept": "application/vnd.github+json",
                    },
                )
                
                return response.status_code in [204, 404]
        except Exception as e:
            logger.warning(f"Token revocation failed: {e}")
            return False
    
    async def get_user_repos(self, access_token: str, per_page: int = 100) -> List[dict]:
        """
        Get user's repositories (including private ones if scope allows).
        
        Args:
            access_token: Valid GitHub access token
            per_page: Number of repos per page
            
        Returns:
            List of repository dictionaries
        """
        repos = []
        page = 1
        
        async with httpx.AsyncClient() as client:
            while True:
                response = await client.get(
                    "https://api.github.com/user/repos",
                    params={
                        "per_page": per_page,
                        "page": page,
                        "sort": "updated",
                        "direction": "desc",
                    },
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/vnd.github+json",
                    },
                )
                
                if response.status_code != 200:
                    break
                
                data = response.json()
                if not data:
                    break
                
                repos.extend(data)
                
                # Check if there are more pages
                if len(data) < per_page:
                    break
                
                page += 1
                
                # Safety limit
                if page > 10:
                    break
        
        return repos

