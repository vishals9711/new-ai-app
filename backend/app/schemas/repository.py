"""Pydantic schemas for repository operations."""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, HttpUrl


class RepositoryCreate(BaseModel):
    """Schema for creating a new repository."""
    url: str = Field(..., description="Git clone URL")
    name: Optional[str] = Field(None, description="Repository name (extracted from URL if not provided)")
    branch: str = Field("main", description="Branch to index")


class RepositoryUpdate(BaseModel):
    """Schema for updating a repository."""
    branch: Optional[str] = Field(None, description="Branch to index")


class RepositoryResponse(BaseModel):
    """Schema for repository response."""
    id: int
    name: str
    url: str
    branch: str
    knowledge_base_id: int
    neo4j_project_id: Optional[str]
    status: str
    error_message: Optional[str]
    last_indexed_at: Optional[datetime]
    commit_hash: Optional[str]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class RepositoryStats(BaseModel):
    """Schema for repository statistics."""
    nodes_by_type: dict
    total_nodes: int


class ReindexRequest(BaseModel):
    """Schema for reindex request."""
    reset_checkpoints: bool = Field(False, description="Reset ingestion checkpoints")

