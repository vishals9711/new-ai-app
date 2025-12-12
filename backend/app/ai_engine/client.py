"""Client factory for AI engine components.

Provides easy-to-use factory functions for creating AI engine instances
scoped to specific knowledge bases and users for multi-tenant isolation.
"""

import logging
from typing import Optional

from app.core.config import settings
from .storage.neo4j_client import Neo4jClient
from .storage.vector_store import VectorStore
from .storage.metadata_index import MetadataIndex
from .query.agent import QueryAgent
from .ingestion.orchestrator import IngestionOrchestrator

logger = logging.getLogger(__name__)

# Global client instances (lazily initialized)
_neo4j_client: Optional[Neo4jClient] = None
_metadata_index: Optional[MetadataIndex] = None


def get_neo4j_client() -> Neo4jClient:
    """
    Get or create a shared Neo4j client.
    
    Returns:
        Neo4jClient instance
    """
    global _neo4j_client
    
    if _neo4j_client is None:
        logger.info("Initializing shared Neo4j client")
        _neo4j_client = Neo4jClient(
            uri=settings.NEO4J_URI,
            user=settings.NEO4J_USER,
            password=settings.NEO4J_PASSWORD,
        )
        # Ensure indexes are created (including user_id index)
        _neo4j_client.ensure_indexes()
    
    return _neo4j_client


def get_vector_store(kb_id: int, store_type: Optional[str] = None) -> VectorStore:
    """
    Get a vector store scoped to a knowledge base.
    
    Args:
        kb_id: Knowledge base ID
        store_type: Optional override for vector store type
    
    Returns:
        VectorStore instance for the knowledge base
    """
    collection_name = f"kb_{kb_id}_code"
    
    return VectorStore(
        store_type=store_type or settings.VECTOR_STORE_TYPE,
        collection_name=collection_name,
    )


def get_metadata_index(kb_id: int) -> MetadataIndex:
    """
    Get a metadata index scoped to a knowledge base.
    
    Args:
        kb_id: Knowledge base ID
    
    Returns:
        MetadataIndex instance for the knowledge base
    """
    index_path = f"/tmp/metadata_index_kb_{kb_id}.json"
    return MetadataIndex(index_path=index_path)


def get_query_agent(
    kb_id: int,
    *,
    user_id: Optional[int] = None,
    enable_graph_llm: bool = True,
) -> QueryAgent:
    """
    Get a QueryAgent scoped to a knowledge base and optionally a user.
    
    Args:
        kb_id: Knowledge base ID
        user_id: Optional user ID for multi-tenant isolation
        enable_graph_llm: Enable LLM-powered Cypher generation
    
    Returns:
        QueryAgent instance for the knowledge base
    """
    neo4j_client = get_neo4j_client()
    vector_store = get_vector_store(kb_id)
    metadata_index = get_metadata_index(kb_id)
    if user_id is None:
        #throw an error
        raise ValueError("User ID is required to create a QueryAgent")
    
    return QueryAgent(
        neo4j_client=neo4j_client,
        vector_store=vector_store,
        metadata_index=metadata_index,
        enable_graph_llm=enable_graph_llm,
        default_project_id=str(kb_id),
        default_user_id=str(user_id),
    )


def get_ingestion_orchestrator(
    kb_id: int,
    user_id: Optional[int] = None,
) -> IngestionOrchestrator:
    """
    Get an IngestionOrchestrator scoped to a knowledge base and user.
    
    Args:
        kb_id: Knowledge base ID
        user_id: Optional user ID for multi-tenant data isolation
    
    Returns:
        IngestionOrchestrator instance for the knowledge base
    """
    neo4j_client = get_neo4j_client()
    vector_store = get_vector_store(kb_id)
    metadata_index = get_metadata_index(kb_id)
    
    return IngestionOrchestrator(
        neo4j_client=neo4j_client,
        vector_store=vector_store,
        metadata_index=metadata_index,
        user_id=user_id,
    )


def test_neo4j_connection() -> bool:
    """
    Test the Neo4j connection.
    
    Returns:
        True if connection is successful
    """
    try:
        client = get_neo4j_client()
        return client.test_connection()
    except Exception as e:
        logger.error(f"Neo4j connection test failed: {e}")
        return False


def clear_knowledge_base_graph(kb_id: int, user_id: Optional[int] = None):
    """
    Clear all Neo4j data for a knowledge base.
    
    Args:
        kb_id: Knowledge base ID to clear
        user_id: Optional user ID for scoped clearing
    """
    neo4j_client = get_neo4j_client()
    
    if user_id:
        # Clear only data for specific user
        cypher = """
        MATCH (n {project_id: $project_id, user_id: $user_id})
        DETACH DELETE n
        """
        neo4j_client.query(cypher, {
            "project_id": str(kb_id),
            "user_id": str(user_id),
        })
        logger.info(f"Cleared Neo4j data for knowledge base {kb_id} (user {user_id})")
    else:
        neo4j_client.clear_project(str(kb_id))
        logger.info(f"Cleared Neo4j data for knowledge base {kb_id}")


def clear_user_graph_data(user_id: int):
    """
    Clear all Neo4j data for a specific user (across all knowledge bases).
    
    Args:
        user_id: User ID to clear data for
    """
    neo4j_client = get_neo4j_client()
    
    cypher = """
    MATCH (n {user_id: $user_id})
    DETACH DELETE n
    """
    neo4j_client.query(cypher, {"user_id": str(user_id)})
    logger.info(f"Cleared all Neo4j data for user {user_id}")


def shutdown():
    """Shutdown and cleanup AI engine resources."""
    global _neo4j_client
    
    if _neo4j_client is not None:
        logger.info("Closing Neo4j client")
        _neo4j_client.close()
        _neo4j_client = None
