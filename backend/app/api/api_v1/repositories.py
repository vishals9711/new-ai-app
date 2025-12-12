"""API endpoints for Git repository management."""

import logging
import re
from typing import List, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.core.security import get_current_user
from app.models.knowledge import KnowledgeBase, Repository, ProcessingTask
from app.schemas.repository import (
    RepositoryCreate,
    RepositoryResponse,
    RepositoryStats,
    ReindexRequest,
)
from app.services.unified_ingestion import (
    ingest_repository,
    reindex_repository,
    get_repository_stats,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def extract_repo_name(url: str) -> str:
    """Extract repository name from Git URL."""
    # Handle HTTPS URLs
    if url.endswith('.git'):
        url = url[:-4]
    
    parsed = urlparse(url)
    if parsed.path:
        # Get last part of path
        parts = parsed.path.strip('/').split('/')
        if parts:
            return parts[-1]
    
    # Fallback: use hash of URL
    return f"repo-{hash(url) % 10000}"


@router.post("/{kb_id}/repositories", response_model=RepositoryResponse)
async def add_repository(
    kb_id: int,
    repo_in: RepositoryCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Add a Git repository to a knowledge base and start indexing.
    """
    # Verify knowledge base exists and belongs to user
    kb = db.query(KnowledgeBase).filter(
        KnowledgeBase.id == kb_id,
        KnowledgeBase.user_id == current_user.id
    ).first()
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    # Check if repository already exists
    existing = db.query(Repository).filter(
        Repository.knowledge_base_id == kb_id,
        Repository.url == repo_in.url
    ).first()
    
    if existing:
        raise HTTPException(
            status_code=400,
            detail="Repository already exists in this knowledge base"
        )
    
    # Extract repo name if not provided
    name = repo_in.name or extract_repo_name(repo_in.url)
    
    # Create repository record
    repo = Repository(
        name=name,
        url=repo_in.url,
        branch=repo_in.branch,
        knowledge_base_id=kb_id,
        status="pending",
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    
    logger.info(f"Created repository {repo.id}: {repo.name} for KB {kb_id}")
    
    # Start ingestion in background
    background_tasks.add_task(
        ingest_repository,
        repo_url=repo.url,
        kb_id=kb_id,
        repo_id=repo.id,
        db=db,
        branch=repo.branch,
    )
    
    return repo


@router.get("/{kb_id}/repositories", response_model=List[RepositoryResponse])
def get_repositories(
    kb_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get all repositories for a knowledge base.
    """
    # Verify knowledge base exists and belongs to user
    kb = db.query(KnowledgeBase).filter(
        KnowledgeBase.id == kb_id,
        KnowledgeBase.user_id == current_user.id
    ).first()
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    repositories = db.query(Repository).filter(
        Repository.knowledge_base_id == kb_id
    ).all()
    
    return repositories


@router.get("/{kb_id}/repositories/{repo_id}", response_model=RepositoryResponse)
def get_repository(
    kb_id: int,
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get a specific repository.
    """
    # Verify access
    kb = db.query(KnowledgeBase).filter(
        KnowledgeBase.id == kb_id,
        KnowledgeBase.user_id == current_user.id
    ).first()
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    repo = db.query(Repository).filter(
        Repository.id == repo_id,
        Repository.knowledge_base_id == kb_id
    ).first()
    
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    
    return repo


@router.delete("/{kb_id}/repositories/{repo_id}")
async def delete_repository(
    kb_id: int,
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Delete a repository and its indexed data.
    """
    # Verify access
    kb = db.query(KnowledgeBase).filter(
        KnowledgeBase.id == kb_id,
        KnowledgeBase.user_id == current_user.id
    ).first()
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    repo = db.query(Repository).filter(
        Repository.id == repo_id,
        Repository.knowledge_base_id == kb_id
    ).first()
    
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    
    # Clear Neo4j data for this repository
    try:
        from app.ai_engine.client import get_neo4j_client
        neo4j_client = get_neo4j_client()
        cypher = """
        MATCH (n {repo_id: $repo_id})
        DETACH DELETE n
        """
        neo4j_client.query(cypher, {"repo_id": str(repo_id)})
        logger.info(f"Cleared Neo4j data for repository {repo_id}")
    except Exception as e:
        logger.error(f"Failed to clear Neo4j data: {e}")
    
    # Delete repository record
    db.delete(repo)
    db.commit()
    
    return {"message": "Repository deleted successfully"}


@router.post("/{kb_id}/repositories/{repo_id}/reindex")
async def reindex_repo(
    kb_id: int,
    repo_id: int,
    reindex_request: ReindexRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Re-index a repository.
    """
    # Verify access
    kb = db.query(KnowledgeBase).filter(
        KnowledgeBase.id == kb_id,
        KnowledgeBase.user_id == current_user.id
    ).first()
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    repo = db.query(Repository).filter(
        Repository.id == repo_id,
        Repository.knowledge_base_id == kb_id
    ).first()
    
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    
    if repo.status == "indexing" or repo.status == "cloning":
        raise HTTPException(
            status_code=400,
            detail="Repository is already being indexed"
        )
    
    # Update status
    repo.status = "pending"
    repo.error_message = None
    db.commit()
    
    # Start reindexing in background
    background_tasks.add_task(
        reindex_repository,
        repo_id=repo_id,
        db=db,
    )
    
    return {"message": "Reindex started", "repo_id": repo_id}


@router.get("/{kb_id}/repositories/stats", response_model=RepositoryStats)
def get_repo_stats(
    kb_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get statistics about indexed repositories for a knowledge base.
    """
    # Verify access
    kb = db.query(KnowledgeBase).filter(
        KnowledgeBase.id == kb_id,
        KnowledgeBase.user_id == current_user.id
    ).first()
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    try:
        stats = get_repository_stats(kb_id)
        return stats
    except Exception as e:
        logger.error(f"Failed to get repository stats: {e}")
        return RepositoryStats(nodes_by_type={}, total_nodes=0)

