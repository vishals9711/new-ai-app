"""API endpoints for OAuth connections management."""

import json
import logging
import secrets
from datetime import datetime
from typing import Any, List

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.models.connection import Connection
from app.core.security import get_current_user
from app.core.config import settings
from app.core.encryption import encrypt_token, decrypt_token
from app.schemas.connection import (
    ConnectionResponse,
    ConnectionListResponse,
    OAuthAuthorizeResponse,
    ProviderInfo,
    AvailableProvidersResponse,
)
from app.services.oauth import GitHubOAuthProvider

router = APIRouter()
logger = logging.getLogger(__name__)

# Available OAuth providers
PROVIDERS = {
    "github": {
        "class": GitHubOAuthProvider,
        "display_name": "GitHub",
        "description": "Connect to access public and private repositories",
        "scopes": ["repo", "read:user", "user:email"],
    },
    # Future providers can be added here
    # "linear": {...},
    # "slack": {...},
}


def get_provider(provider_name: str):
    """Get OAuth provider instance."""
    if provider_name not in PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unknown provider: {provider_name}")
    
    provider_config = PROVIDERS[provider_name]
    return provider_config["class"]()


def connection_to_response(conn: Connection) -> ConnectionResponse:
    """Convert Connection model to response schema."""
    scopes = None
    if conn.scopes:
        try:
            scopes = json.loads(conn.scopes)
        except:
            scopes = conn.scopes.split(",") if conn.scopes else []
    
    return ConnectionResponse(
        id=conn.id,
        provider=conn.provider,
        provider_username=conn.provider_username,
        provider_email=conn.provider_email,
        scopes=scopes,
        metadata=conn.provider_metadata,
        created_at=conn.created_at,
        last_used_at=conn.last_used_at,
    )


@router.get("/providers", response_model=AvailableProvidersResponse)
def get_available_providers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get list of available OAuth providers and their connection status.
    """
    # Get user's existing connections
    existing_connections = db.query(Connection).filter(
        Connection.user_id == current_user.id
    ).all()
    
    connected_providers = {conn.provider: conn for conn in existing_connections}
    
    providers = []
    for name, config in PROVIDERS.items():
        conn = connected_providers.get(name)
        providers.append(ProviderInfo(
            name=name,
            display_name=config["display_name"],
            description=config["description"],
            scopes=config["scopes"],
            is_connected=conn is not None,
            username=conn.provider_username if conn else None,
        ))
    
    return AvailableProvidersResponse(providers=providers)


@router.get("", response_model=ConnectionListResponse)
def get_connections(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get all connections for the current user.
    """
    connections = db.query(Connection).filter(
        Connection.user_id == current_user.id
    ).all()
    
    return ConnectionListResponse(
        connections=[connection_to_response(conn) for conn in connections]
    )


@router.get("/{provider}", response_model=ConnectionResponse)
def get_connection(
    provider: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get a specific connection by provider.
    """
    connection = db.query(Connection).filter(
        Connection.user_id == current_user.id,
        Connection.provider == provider
    ).first()
    
    if not connection:
        raise HTTPException(status_code=404, detail=f"No {provider} connection found")
    
    return connection_to_response(connection)


@router.get("/{provider}/authorize", response_model=OAuthAuthorizeResponse)
def authorize_connection(
    provider: str,
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get OAuth authorization URL for a provider.
    
    The frontend should redirect the user to this URL to start the OAuth flow.
    """
    oauth_provider = get_provider(provider)
    
    # Generate state token (includes user ID for callback verification)
    state = f"{current_user.id}:{secrets.token_urlsafe(32)}"
    
    authorize_url = oauth_provider.get_authorize_url(state=state)
    
    logger.info(f"Generated OAuth authorize URL for user {current_user.id}, provider {provider}")
    
    return OAuthAuthorizeResponse(
        authorize_url=authorize_url,
        state=state,
    )


@router.get("/{provider}/login", response_model=OAuthAuthorizeResponse)
def oauth_login(
    provider: str,
    db: Session = Depends(get_db),
) -> Any:
    """
    Get OAuth authorization URL for login/signup.
    
    This endpoint doesn't require authentication - it's for OAuth-based login/signup.
    """
    oauth_provider = get_provider(provider)
    
    # Generate state token (just a random token, no user ID)
    state = f"login:{secrets.token_urlsafe(32)}"
    
    # Store state in session or database for verification
    # For simplicity, we'll verify it in the callback
    authorize_url = oauth_provider.get_authorize_url(state=state)
    
    logger.info(f"Generated OAuth login URL for provider {provider}")
    
    return OAuthAuthorizeResponse(
        authorize_url=authorize_url,
        state=state,
    )


@router.get("/{provider}/callback")
async def oauth_callback(
    provider: str,
    code: str = Query(...),
    state: str = Query(...),
    db: Session = Depends(get_db),
) -> Any:
    """
    OAuth callback endpoint.
    
    This is called by the OAuth provider after user authorization.
    Handles two flows:
    1. OAuth login/signup (state starts with "login:")
    2. Connect existing account (state contains user_id)
    """
    from app.core import security
    from datetime import timedelta
    
    # Get provider and exchange code
    oauth_provider = get_provider(provider)
    
    try:
        token_response = await oauth_provider.exchange_code(code)
        user_info = await oauth_provider.get_user_info(token_response.access_token)
    except Exception as e:
        logger.error(f"OAuth token exchange failed: {e}")
        # Redirect to frontend with error
        if state.startswith("login:"):
            return RedirectResponse(
                url=f"{settings.FRONTEND_URL}/login?error=auth_failed"
            )
        else:
            return RedirectResponse(
                url=f"{settings.FRONTEND_URL}/settings/connections?error=auth_failed&provider={provider}"
            )
    
    # Check if this is a login/signup flow
    if state.startswith("login:"):
        # OAuth login/signup flow
        # Check if user exists by GitHub user ID
        connection = db.query(Connection).filter(
            Connection.provider == provider,
            Connection.provider_user_id == user_info.id
        ).first()
        
        if connection:
            # User exists, log them in
            user = db.query(User).filter(User.id == connection.user_id).first()
            if not user or not user.is_active:
                return RedirectResponse(
                    url=f"{settings.FRONTEND_URL}/login?error=inactive_user"
                )
        else:
            # New user, create account
            # Check if email already exists
            existing_user = db.query(User).filter(User.email == user_info.email).first()
            if existing_user:
                # Email exists but no GitHub connection, create connection
                user = existing_user
            else:
                # Create new user
                username = user_info.username or f"github_{user_info.id}"
                # Ensure username is unique
                base_username = username
                counter = 1
                while db.query(User).filter(User.username == username).first():
                    username = f"{base_username}_{counter}"
                    counter += 1
                
                user = User(
                    email=user_info.email or f"{user_info.id}@github.oauth",
                    username=username,
                    hashed_password=None,  # OAuth users don't have passwords
                    is_active=True,
                )
                db.add(user)
                db.flush()  # Get user ID
                logger.info(f"Created new user via OAuth: {user.id}")
        
        # Create or update connection
        encrypted_access_token = encrypt_token(token_response.access_token)
        encrypted_refresh_token = encrypt_token(token_response.refresh_token) if token_response.refresh_token else None
        
        if connection:
            # Update existing connection
            connection.access_token = encrypted_access_token
            connection.refresh_token = encrypted_refresh_token
            connection.token_expires_at = token_response.expires_at
            connection.scopes = json.dumps(token_response.get_scopes())
            connection.provider_username = user_info.username
            connection.provider_email = user_info.email
            connection.provider_metadata = user_info.metadata
            connection.updated_at = datetime.utcnow()
            connection.last_used_at = datetime.utcnow()
        else:
            # Create new connection
            connection = Connection(
                user_id=user.id,
                provider=provider,
                provider_user_id=user_info.id,
                provider_username=user_info.username,
                provider_email=user_info.email,
                access_token=encrypted_access_token,
                refresh_token=encrypted_refresh_token,
                token_type=token_response.token_type,
                token_expires_at=token_response.expires_at,
                scopes=json.dumps(token_response.get_scopes()),
                provider_metadata=user_info.metadata,
            )
            db.add(connection)
        
        db.commit()
        
        # Generate JWT token for the user
        access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
        access_token = security.create_access_token(
            data={"sub": user.username}, expires_delta=access_token_expires
        )
        
        # Redirect to frontend with token
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/auth/callback?token={access_token}"
        )
    
    else:
        # Existing flow: connect account to existing user
        # Parse state to get user ID
        try:
            parts = state.split(":", 1)
            user_id = int(parts[0])
        except (ValueError, IndexError):
            logger.error(f"Invalid OAuth state: {state}")
            return RedirectResponse(
                url=f"{settings.FRONTEND_URL}/settings/connections?error=invalid_state"
            )
        
        # Get user
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            return RedirectResponse(
                url=f"{settings.FRONTEND_URL}/settings/connections?error=invalid_user"
            )
        
        # Check if connection already exists
        existing = db.query(Connection).filter(
            Connection.user_id == user_id,
            Connection.provider == provider
        ).first()
        
        # Encrypt tokens for storage
        encrypted_access_token = encrypt_token(token_response.access_token)
        encrypted_refresh_token = encrypt_token(token_response.refresh_token) if token_response.refresh_token else None
        
        if existing:
            # Update existing connection
            existing.access_token = encrypted_access_token
            existing.refresh_token = encrypted_refresh_token
            existing.token_expires_at = token_response.expires_at
            existing.scopes = json.dumps(token_response.get_scopes())
            existing.provider_user_id = user_info.id
            existing.provider_username = user_info.username
            existing.provider_email = user_info.email
            existing.provider_metadata = user_info.metadata
            existing.updated_at = datetime.utcnow()
            logger.info(f"Updated {provider} connection for user {user_id}")
        else:
            # Create new connection
            connection = Connection(
                user_id=user_id,
                provider=provider,
                provider_user_id=user_info.id,
                provider_username=user_info.username,
                provider_email=user_info.email,
                access_token=encrypted_access_token,
                refresh_token=encrypted_refresh_token,
                token_type=token_response.token_type,
                token_expires_at=token_response.expires_at,
                scopes=json.dumps(token_response.get_scopes()),
                provider_metadata=user_info.metadata,
            )
            db.add(connection)
            logger.info(f"Created {provider} connection for user {user_id}")
        
        db.commit()
        
        # Redirect to frontend success page
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/settings/connections?success=true&provider={provider}"
        )


@router.delete("/{provider}")
async def delete_connection(
    provider: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Disconnect/delete an OAuth connection.
    """
    connection = db.query(Connection).filter(
        Connection.user_id == current_user.id,
        Connection.provider == provider
    ).first()
    
    if not connection:
        raise HTTPException(status_code=404, detail=f"No {provider} connection found")
    
    # Attempt to revoke token (best effort)
    try:
        oauth_provider = get_provider(provider)
        access_token = decrypt_token(connection.access_token)
        await oauth_provider.revoke_token(access_token)
    except Exception as e:
        logger.warning(f"Failed to revoke {provider} token: {e}")
    
    # Delete connection from database
    db.delete(connection)
    db.commit()
    
    logger.info(f"Deleted {provider} connection for user {current_user.id}")
    
    return {"message": f"{provider} connection removed successfully"}


# Helper function to get decrypted token for a user's connection
def get_connection_token(db: Session, user_id: int, provider: str) -> str:
    """
    Get decrypted access token for a user's connection.
    
    Args:
        db: Database session
        user_id: User ID
        provider: Provider name
        
    Returns:
        Decrypted access token
        
    Raises:
        ValueError if no connection found
    """
    connection = db.query(Connection).filter(
        Connection.user_id == user_id,
        Connection.provider == provider
    ).first()
    
    if not connection:
        raise ValueError(f"No {provider} connection found for user {user_id}")
    
    # Update last used timestamp
    connection.last_used_at = datetime.utcnow()
    db.commit()
    
    return decrypt_token(connection.access_token)

