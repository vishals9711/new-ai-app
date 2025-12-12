"""Retrievers for graph and vector stores."""

import logging
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.documents import Document

from app.core.config import settings
from ..storage.neo4j_client import Neo4jClient
from ..storage.vector_store import VectorStore

logger = logging.getLogger(__name__)


class GraphRetriever:
    """Retriever for Neo4j graph database with LLM Cypher fallback."""

    def __init__(
        self,
        neo4j_client: Neo4jClient,
        *,
        enable_llm: bool = True,
        default_project_id: Optional[str] = None,
        default_user_id: Optional[str] = None,
    ):
        """
        Initialize graph retriever.
        
        Args:
            neo4j_client: Neo4jClient instance
            enable_llm: Enable LLM-powered Cypher generation
            default_project_id: Default project ID for scoped queries
            default_user_id: Default user ID for multi-tenant isolation
        """
        self.neo4j_client = neo4j_client
        self.enable_llm = enable_llm
        self.cypher_llm = None
        self.project_id = default_project_id
        self.user_id = default_user_id
        
        if enable_llm and settings.GOOGLE_API_KEY:
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI
                self.cypher_llm = ChatGoogleGenerativeAI(
                    model=settings.GOOGLE_MODEL,
                    temperature=0.0,
                    google_api_key=settings.GOOGLE_API_KEY,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize Cypher LLM: {e}")

    def retrieve(
        self,
        query: str,
        limit: int = 5,
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve nodes and relationships from graph based on query."""
        logger.debug(f"Graph retrieval: query='{query}', limit={limit}")
        scope_project_id = project_id or self.project_id
        scope_user_id = user_id or self.user_id
        
        params = {
            "query": query,
            "limit": limit,
            "project_id": scope_project_id,
            "repo_id": repo_id,
            "user_id": scope_user_id,
        }
        
        # Build Cypher with user_id filtering for multi-tenant isolation
        cypher = """
        MATCH (n)
        WITH n, [
            coalesce(n['name'], ""),
            coalesce(n['description'], ""),
            coalesce(n['summary'], ""),
            coalesce(n['command'], ""),
            coalesce(n['module'], "")
        ] AS fields
        WHERE any(field IN fields WHERE toLower(field) CONTAINS toLower($query))
          AND ($project_id IS NULL OR n.project_id = $project_id)
          AND ($repo_id IS NULL OR n.repo_id = $repo_id)
          AND ($user_id IS NULL OR n.user_id = $user_id)
        OPTIONAL MATCH (n)-[r]->(related)
        RETURN n, collect(DISTINCT {rel: type(r), node: related}) as relationships
        LIMIT $limit
        """
        
        results = self.neo4j_client.query(cypher, params)
        logger.debug(f"Initial Cypher query returned {len(results)} results")
        
        # Try LLM-generated Cypher if no results
        if not results and self.cypher_llm:
            logger.info("No results from initial query, attempting LLM-generated Cypher")
            llm_cypher = self._llm_generate_cypher(query, limit, scope_project_id, scope_user_id)
            if llm_cypher:
                results = self.neo4j_client.query(llm_cypher)

        formatted_results = []
        for record in results:
            node = self._serialize_node(record.get("n"))
            relationships = self._serialize_related(record.get("relationships", []))
            formatted_results.append({
                "node": node,
                "relationships": relationships,
                "type": "graph",
            })

        logger.info(f"Graph retrieval returned {len(formatted_results)} results")
        return formatted_results

    def get_node_by_uuid(self, uuid: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Get a node and its relationships by UUID."""
        scope_user_id = user_id or self.user_id
        
        # Include user_id check for security
        if scope_user_id:
            cypher = """
            MATCH (n {uuid: $uuid, user_id: $user_id})
            OPTIONAL MATCH (n)-[r1]->(outgoing)
            OPTIONAL MATCH (incoming)-[r2]->(n)
            RETURN n,
                   collect(DISTINCT {rel: type(r1), node: outgoing}) as outgoing_rels,
                   collect(DISTINCT {rel: type(r2), node: incoming}) as incoming_rels
            """
            params = {"uuid": uuid, "user_id": scope_user_id}
        else:
            cypher = """
            MATCH (n {uuid: $uuid})
            OPTIONAL MATCH (n)-[r1]->(outgoing)
            OPTIONAL MATCH (incoming)-[r2]->(n)
            RETURN n,
                   collect(DISTINCT {rel: type(r1), node: outgoing}) as outgoing_rels,
                   collect(DISTINCT {rel: type(r2), node: incoming}) as incoming_rels
            """
            params = {"uuid": uuid}

        results = self.neo4j_client.query(cypher, params)
        if not results:
            return None

        record = results[0]
        return {
            "node": self._serialize_node(record.get("n")),
            "outgoing_relationships": self._serialize_related(record.get("outgoing_rels", [])),
            "incoming_relationships": self._serialize_related(record.get("incoming_rels", [])),
        }

    def _llm_generate_cypher(
        self,
        question: str,
        limit: int,
        project_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Optional[str]:
        """Generate Cypher query using LLM."""
        if not self.cypher_llm:
            return None
        
        # Build scope filters for the prompt
        scope_filters = []
        if project_id:
            scope_filters.append(f"n.project_id = '{project_id}'")
        if user_id:
            scope_filters.append(f"n.user_id = '{user_id}'")
        scope_clause = " AND ".join(scope_filters) if scope_filters else "1=1"
        
        prompt = f"""Generate a Neo4j Cypher query to answer this question about a codebase:
Question: {question}

The graph contains nodes like Function, Class, File, and Module with properties:
- name: entity name
- description: what it does
- file_path: location in codebase
- uuid: unique identifier
- project_id: project scope
- user_id: user scope (for multi-tenant isolation)

IMPORTANT: Always include this WHERE clause for security: {scope_clause}

Return only valid Cypher, no explanation. Use LIMIT {limit}.
Only use MATCH and RETURN, no write operations."""
        
        try:
            response = self.cypher_llm.invoke(prompt)
            cypher = response.content if hasattr(response, "content") else str(response)
            
            # Extract from code blocks
            if "```" in cypher:
                parts = cypher.split("```")
                cypher = parts[-2].strip() if len(parts) > 2 else parts[1].strip()
            
            cypher = cypher.strip().strip("`")
            return self._sanitize_cypher(cypher)
        except Exception as e:
            logger.error(f"Error generating Cypher: {e}")
            return None

    @staticmethod
    def _sanitize_cypher(cypher: str) -> Optional[str]:
        """Ensure Cypher is read-only."""
        if not cypher:
            return None
        lowered = cypher.lower()
        forbidden = ["create ", "delete ", "merge ", "set ", "drop ", "call "]
        if any(word in lowered for word in forbidden):
            return None
        if " return " not in f" {lowered} ":
            return None
        return cypher

    @staticmethod
    def _serialize_node(node: Any) -> Dict[str, Any]:
        if not node:
            return {}
        props = dict(node)
        labels = list(getattr(node, "labels", []))
        if labels and "type" not in props:
            props["type"] = labels[0]
        props["labels"] = labels
        return props

    def _serialize_related(self, related: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        serialized = []
        for rel in related:
            if not isinstance(rel, dict):
                continue
            serialized.append({
                "rel": rel.get("rel"),
                "node": self._serialize_node(rel.get("node")),
            })
        return serialized


class VectorRetriever:
    """Retriever for vector store."""

    def __init__(
        self,
        vector_store: VectorStore,
        *,
        default_project_id: Optional[str] = None,
        default_user_id: Optional[str] = None,
    ):
        """
        Initialize vector retriever.
        
        Args:
            vector_store: VectorStore instance
            default_project_id: Default project ID for scoped queries
            default_user_id: Default user ID for multi-tenant isolation
        """
        self.vector_store = vector_store
        self.project_id = default_project_id
        self.user_id = default_user_id

    def retrieve(
        self,
        query: str,
        k: int = 5,
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[Document]:
        logger.debug(f"Vector retrieval: query='{query}', k={k}")
        filters: Dict[str, Any] = {}
        
        scope_project_id = project_id or self.project_id
        scope_user_id = user_id or self.user_id
        
        if scope_project_id:
            filters["project_id"] = scope_project_id
        if repo_id:
            filters["repo_id"] = repo_id
        if scope_user_id:
            filters["user_id"] = scope_user_id
        
        filter_dict = filters or None
        results = self.vector_store.similarity_search(query, k=k, filter_dict=filter_dict)
        logger.info(f"Vector retrieval returned {len(results)} results")
        return results

    def retrieve_with_scores(
        self,
        query: str,
        k: int = 5,
        *,
        project_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[Tuple[Document, float]]:
        logger.debug(f"Vector retrieval with scores: query='{query}', k={k}")
        filters: Dict[str, Any] = {}
        
        scope_project_id = project_id or self.project_id
        scope_user_id = user_id or self.user_id
        
        if scope_project_id:
            filters["project_id"] = scope_project_id
        if scope_user_id:
            filters["user_id"] = scope_user_id
        
        return self.vector_store.similarity_search_with_score(query, k=k, filter_dict=filters if filters else None)


class HybridRetriever:
    """Hybrid retriever combining graph and vector search."""

    def __init__(self, graph_retriever: GraphRetriever, vector_retriever: VectorRetriever):
        self.graph_retriever = graph_retriever
        self.vector_retriever = vector_retriever

    def retrieve(
        self,
        query: str,
        k: int = 5,
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        logger.debug(f"Hybrid retrieval: query='{query}', k={k}")
        
        vector_results = self.vector_retriever.retrieve(
            query, k=k, project_id=project_id, repo_id=repo_id, user_id=user_id
        )
        graph_results = self.graph_retriever.retrieve(
            query, limit=k, project_id=project_id, repo_id=repo_id, user_id=user_id
        )

        # Expand context for vector results that have UUIDs
        expanded_contexts = []
        for doc in vector_results:
            uuid = doc.metadata.get("uuid")
            if not uuid:
                continue
            node_context = self.graph_retriever.get_node_by_uuid(uuid, user_id=user_id)
            if node_context:
                expanded_contexts.append({
                    "document": doc,
                    "graph_context": node_context,
                    "confidence": doc.metadata.get("confidence", 0.5),
                    "chunk_type": doc.metadata.get("chunk_type", doc.metadata.get("type")),
                })

        result = {
            "vector_results": vector_results,
            "graph_results": graph_results,
            "expanded_contexts": expanded_contexts,
        }
        logger.info(f"Hybrid retrieval: {len(vector_results)} vector, {len(graph_results)} graph, {len(expanded_contexts)} expanded")
        return result
