"""Connection model for OAuth connections to external services."""

from datetime import datetime
from sqlalchemy import Column, Integer, String, ForeignKey, Text, DateTime, JSON, UniqueConstraint
from sqlalchemy.orm import relationship

from app.models.base import Base, TimestampMixin


class Connection(Base, TimestampMixin):
    """OAuth connection to external service (GitHub, Linear, etc.)."""
    __tablename__ = "connections"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    # Provider identification
    provider = Column(String(50), nullable=False, index=True)  # github, linear, slack, jira
    provider_user_id = Column(String(255))  # External user ID from provider
    provider_username = Column(String(255))  # e.g., GitHub username
    provider_email = Column(String(255))  # Email from provider
    
    # OAuth tokens (encrypted)
    access_token = Column(Text, nullable=False)  # Encrypted access token
    refresh_token = Column(Text)  # Encrypted refresh token (if available)
    token_type = Column(String(50), default="bearer")  # Token type (usually "bearer")
    token_expires_at = Column(DateTime)  # When access token expires
    
    # OAuth metadata
    scopes = Column(Text)  # JSON array of granted scopes
    provider_metadata = Column(JSON)  # Provider-specific metadata (avatar URL, etc.)
    
    # Timestamps
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    last_used_at = Column(DateTime)  # Last time this connection was used
    
    # Relationships
    user = relationship("User", back_populates="connections")

    __table_args__ = (
        # Each user can only have one connection per provider
        UniqueConstraint('user_id', 'provider', name='uq_user_provider'),
    )

    def __repr__(self):
        return f"<Connection {self.provider}:{self.provider_username} (user_id={self.user_id})>"

