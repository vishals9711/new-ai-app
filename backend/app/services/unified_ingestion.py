"""Unified ingestion service for documents and repositories.

Provides a unified entry point for ingesting both traditional documents
(PDF, DOCX, etc.) and Git repositories with code analysis.
"""

import logging
import os
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.encryption import decrypt_token
from app.models.knowledge import Repository, KnowledgeBase
from app.models.connection import Connection
from app.ai_engine.client import get_ingestion_orchestrator
from app.services.document_processor import process_document_background

logger = logging.getLogger(__name__)


def get_github_token_for_user(db: Session, user_id: int) -> Optional[str]:
    """
    Get decrypted GitHub access token for a user.
    
    Args:
        db: Database session
        user_id: User ID
        
    Returns:
        Decrypted GitHub access token or None
    """
    connection = db.query(Connection).filter(
        Connection.user_id == user_id,
        Connection.provider == "github"
    ).first()
    
    if not connection:
        return None
    
    try:
        # Update last used timestamp
        connection.last_used_at = datetime.utcnow()
        db.commit()
        
        return decrypt_token(connection.access_token)
    except Exception as e:
        logger.error(f"Failed to decrypt GitHub token: {e}")
        return None


async def ingest_file(
    file_path: str,
    file_name: str,
    kb_id: int,
    task_id: int,
    document_id: Optional[int],
):
    """
    Ingest a document file (PDF, DOCX, etc.) - delegates to existing processor.
    
    Args:
        file_path: Path to the file in MinIO
        file_name: Original file name
        kb_id: Knowledge base ID
        task_id: Processing task ID
        document_id: Optional document ID
    """
    await process_document_background(
        file_path,
        file_name,
        kb_id,
        task_id,
        document_id,
    )


async def ingest_repository(
    repo_url: str,
    kb_id: int,
    repo_id: int,
    db: Session,
    branch: str = "main",
    user_id: Optional[int] = None,
):
    """
    Ingest a Git repository into Neo4j and vector store.
    
    Automatically uses GitHub token for private repository access if the user
    has a connected GitHub account.
    
    Args:
        repo_url: Git clone URL
        kb_id: Knowledge base ID
        repo_id: Repository record ID
        db: Database session
        branch: Branch to index (default: main)
        user_id: Optional user ID for authentication and data isolation
    """
    logger.info(f"Starting repository ingestion: {repo_url} for KB {kb_id} (user_id: {user_id})")
    
    # Get repository record
    repo = db.query(Repository).filter(Repository.id == repo_id).first()
    if not repo:
        logger.error(f"Repository {repo_id} not found")
        return
    
    # If no user_id provided, get it from the knowledge base
    if user_id is None:
        kb = db.query(KnowledgeBase).filter(KnowledgeBase.id == kb_id).first()
        if kb:
            user_id = kb.user_id
    
    # Get GitHub token if available
    github_token = None
    if user_id:
        github_token = get_github_token_for_user(db, user_id)
        if github_token:
            logger.info(f"Using GitHub token for authenticated cloning")
    
    # Update status to cloning
    repo.status = "cloning"
    db.commit()
    
    # Create temp directory for cloning
    clone_path = None
    
    try:
        # Get orchestrator with user_id for multi-tenant isolation
        orchestrator = get_ingestion_orchestrator(kb_id, user_id=user_id)
        
        # Clone repository (with authentication if token available)
        clone_path = orchestrator.clone_repository(
            repo_url=repo_url,
            branch=branch,
            github_token=github_token,
        )
        
        # Get commit hash
        try:
            import git
            git_repo = git.Repo(clone_path)
            commit_hash = git_repo.head.commit.hexsha
            repo.commit_hash = commit_hash
        except Exception as e:
            logger.warning(f"Could not get commit hash: {e}")
        
        # Update status to indexing
        repo.status = "indexing"
        db.commit()
        
        # Ingest the repository with user_id for data isolation
        result = orchestrator.ingest_repository(
            project_id=str(kb_id),
            repo_id=str(repo_id),
            repo_path=clone_path,
            user_id=str(user_id) if user_id else None,
        )
        
        # Update repository record with success
        repo.status = "ready"
        repo.last_indexed_at = datetime.utcnow()
        repo.neo4j_project_id = str(kb_id)
        repo.error_message = None
        db.commit()
        
        logger.info(f"Repository ingestion complete: {result}")
        
    except Exception as e:
        logger.error(f"Repository ingestion failed: {e}")
        
        # Update repository record with error
        repo.status = "error"
        repo.error_message = str(e)
        db.commit()
        
        raise
    
    finally:
        # Cleanup cloned repository
        if clone_path and os.path.exists(clone_path):
            try:
                orchestrator.cleanup_repository(clone_path)
            except Exception as e:
                logger.warning(f"Failed to cleanup repository: {e}")


async def reindex_repository(
    repo_id: int,
    db: Session,
    user_id: Optional[int] = None,
):
    """
    Re-index an existing repository.
    
    Args:
        repo_id: Repository record ID
        db: Database session
        user_id: Optional user ID for authentication
    """
    repo = db.query(Repository).filter(Repository.id == repo_id).first()
    if not repo:
        raise ValueError(f"Repository {repo_id} not found")
    
    # Clear existing Neo4j data for this repository
    from app.ai_engine.client import get_neo4j_client
    neo4j_client = get_neo4j_client()
    
    # Delete nodes for this repo
    cypher = """
    MATCH (n {repo_id: $repo_id})
    DETACH DELETE n
    """
    neo4j_client.query(cypher, {"repo_id": str(repo_id)})
    logger.info(f"Cleared existing Neo4j data for repository {repo_id}")
    
    # Re-ingest
    await ingest_repository(
        repo_url=repo.url,
        kb_id=repo.knowledge_base_id,
        repo_id=repo.id,
        db=db,
        branch=repo.branch or "main",
        user_id=user_id,
    )


def get_repository_stats(kb_id: int, user_id: Optional[int] = None) -> dict:
    """
    Get statistics about indexed repositories for a knowledge base.
    
    Args:
        kb_id: Knowledge base ID
        user_id: Optional user ID for filtering (multi-tenant)
    
    Returns:
        Dictionary with stats
    """
    from app.ai_engine.client import get_neo4j_client
    
    neo4j_client = get_neo4j_client()
    
    # Count nodes by type with optional user filtering
    if user_id:
        cypher = """
        MATCH (n {project_id: $project_id, user_id: $user_id})
        RETURN labels(n)[0] as label, count(n) as count
        ORDER BY count DESC
        """
        params = {"project_id": str(kb_id), "user_id": str(user_id)}
    else:
        cypher = """
        MATCH (n {project_id: $project_id})
        RETURN labels(n)[0] as label, count(n) as count
        ORDER BY count DESC
        """
        params = {"project_id": str(kb_id)}
    
    results = neo4j_client.query(cypher, params)
    
    stats = {
        "nodes_by_type": {r["label"]: r["count"] for r in results},
        "total_nodes": sum(r["count"] for r in results),
    }
    
    return stats
