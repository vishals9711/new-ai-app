"""Pydantic schemas for connection operations."""

from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field


class ConnectionResponse(BaseModel):
    """Schema for connection response."""
    id: int
    provider: str
    provider_username: Optional[str]
    provider_email: Optional[str]
    scopes: Optional[List[str]]
    metadata: Optional[Dict[str, Any]]
    created_at: datetime
    last_used_at: Optional[datetime]
    
    class Config:
        from_attributes = True


class ConnectionListResponse(BaseModel):
    """Schema for list of connections."""
    connections: List[ConnectionResponse]


class OAuthAuthorizeResponse(BaseModel):
    """Schema for OAuth authorize response."""
    authorize_url: str
    state: str


class OAuthCallbackRequest(BaseModel):
    """Schema for OAuth callback request."""
    code: str
    state: str


class ProviderInfo(BaseModel):
    """Schema for available provider info."""
    name: str
    display_name: str
    description: str
    scopes: List[str]
    is_connected: bool = False
    username: Optional[str] = None


class AvailableProvidersResponse(BaseModel):
    """Schema for available providers response."""
    providers: List[ProviderInfo]

