"""Neo4j client for graph database operations."""

import json
import logging
from typing import Dict, List, Any, Optional

from neo4j import GraphDatabase

from app.core.config import settings

logger = logging.getLogger(__name__)


class Neo4jClient:
    """Client for interacting with Neo4j graph database."""
    
    def __init__(
        self,
        uri: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
    ):
        """
        Initialize Neo4j client.
        
        Args:
            uri: Neo4j connection URI (uses settings if None)
            user: Neo4j username (uses settings if None)
            password: Neo4j password (uses settings if None)
        """
        self.uri = uri or settings.NEO4J_URI
        self.user = user or settings.NEO4J_USER
        self.password = password or settings.NEO4J_PASSWORD
        
        logger.debug(f"Initializing Neo4j client: URI={self.uri}, user={self.user}")
        self.driver = GraphDatabase.driver(self.uri, auth=(self.user, self.password))
    
    def close(self):
        """Close the Neo4j driver connection."""
        if self.driver:
            logger.debug("Closing Neo4j driver connection")
            self.driver.close()
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
    
    def test_connection(self) -> bool:
        """Test the Neo4j connection."""
        logger.debug("Testing Neo4j connection...")
        try:
            with self.driver.session() as session:
                result = session.run("RETURN 1 as test")
                success = result.single()["test"] == 1
                if success:
                    logger.info("Neo4j connection test successful")
                return success
        except Exception as e:
            error_msg = str(e)
            logger.error(f"Neo4j connection test failed: {error_msg}")
            if "Cannot resolve address" in error_msg:
                logger.warning("Check your NEO4J_URI configuration")
            elif "authentication failure" in error_msg.lower():
                logger.warning("Authentication failed. Check NEO4J_USER and NEO4J_PASSWORD")
            return False
    
    def create_node(
        self,
        label: str,
        properties: Dict[str, Any],
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        doc_id: Optional[str] = None,
    ) -> str:
        """
        Create a node in Neo4j.
        
        Args:
            label: Node label (e.g., "Function", "Class")
            properties: Node properties dictionary (must include "uuid")
        
        Returns:
            The UUID of the created node
        """
        if "uuid" not in properties:
            raise ValueError("Properties must include 'uuid' field")
        payload = dict(properties)
        if project_id:
            payload.setdefault("project_id", project_id)
        if repo_id:
            payload.setdefault("repo_id", repo_id)
        if doc_id:
            payload.setdefault("doc_id", doc_id)
        
        # Sanitize properties to ensure Neo4j compatibility
        sanitized = self._sanitize_properties(payload)
        
        with self.driver.session() as session:
            query = f"""
            MERGE (n:{label} {{uuid: $uuid}})
            SET n += $properties
            RETURN n.uuid as uuid
            """
            logger.debug(f"Creating node: {label} with uuid {properties.get('uuid')}")
            result = session.run(query, uuid=sanitized["uuid"], properties=sanitized)
            uuid = result.single()["uuid"]
            logger.debug(f"Successfully created node: {label} with uuid {uuid}")
            return uuid
    
    def _sanitize_properties(self, props: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure Neo4j node properties are primitives or arrays of primitives."""
        sanitized = {}
        for key, value in props.items():
            sanitized[key] = self._coerce_value(value)
        return sanitized

    def _coerce_value(self, value: Any):
        """Coerce a value to a Neo4j-compatible type."""
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, (list, tuple, set)):
            coerced = []
            for v in value:
                if isinstance(v, (str, int, float, bool)) or v is None:
                    coerced.append(v)
                elif isinstance(v, dict):
                    coerced.append(json.dumps(v, ensure_ascii=False))
                else:
                    coerced.append(str(v))
            return coerced
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    
    def create_relationship(
        self,
        from_uuid: str,
        rel_type: str,
        to_uuid: str,
        properties: Optional[Dict[str, Any]] = None
    ):
        """
        Create a relationship between two nodes.
        
        Args:
            from_uuid: UUID of the source node
            rel_type: Relationship type (e.g., "DEFINES", "CALLS")
            to_uuid: UUID of the target node
            properties: Optional relationship properties
        """
        with self.driver.session() as session:
            logger.debug(f"Creating relationship: {rel_type} from {from_uuid} to {to_uuid}")
            if properties:
                sanitized_props = self._sanitize_properties(properties)
                query = """
                MATCH (a {uuid: $from_uuid}), (b {uuid: $to_uuid})
                MERGE (a)-[r:%s]->(b)
                SET r += $properties
                """ % rel_type
                session.run(query, from_uuid=from_uuid, to_uuid=to_uuid, properties=sanitized_props)
            else:
                query = """
                MATCH (a {uuid: $from_uuid}), (b {uuid: $to_uuid})
                MERGE (a)-[r:%s]->(b)
                """ % rel_type
                session.run(query, from_uuid=from_uuid, to_uuid=to_uuid)
            logger.debug(f"Successfully created relationship: {rel_type}")
    
    def query(self, cypher: str, parameters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """
        Execute a Cypher query and return results.
        
        Args:
            cypher: Cypher query string
            parameters: Query parameters
        
        Returns:
            List of result dictionaries
        """
        logger.debug(f"Executing Cypher query: {cypher[:200]}...")
        with self.driver.session() as session:
            result = session.run(cypher, parameters or {})
            records = [dict(record) for record in result]
            logger.debug(f"Cypher query returned {len(records)} results")
            return records

    def ensure_indexes(self):
        """Create commonly-used indexes if they do not already exist."""
        index_statements = [
            "CREATE INDEX project_id_index IF NOT EXISTS FOR (n) ON (n.project_id)",
            "CREATE INDEX repo_id_index IF NOT EXISTS FOR (n) ON (n.repo_id)",
            "CREATE INDEX doc_id_index IF NOT EXISTS FOR (n) ON (n.doc_id)",
            "CREATE INDEX user_id_index IF NOT EXISTS FOR (n) ON (n.user_id)",
            "CREATE INDEX repo_status_index IF NOT EXISTS FOR (r:Repository) ON (r.project_id, r.status)",
            "CREATE INDEX file_project_repo_index IF NOT EXISTS FOR (f:File) ON (f.project_id, f.repo_id)",
            "CREATE INDEX user_project_index IF NOT EXISTS FOR (n) ON (n.user_id, n.project_id)",
        ]
        with self.driver.session() as session:
            for statement in index_statements:
                try:
                    session.run(statement)
                except Exception as exc:
                    logger.debug(f"Index statement failed ({statement}): {exc}")
    
    def clear_project(self, project_id: str):
        """
        Clear all nodes and relationships for a specific project.
        
        Args:
            project_id: Project ID to clear
        """
        logger.warning(f"Clearing Neo4j data for project: {project_id}")
        with self.driver.session() as session:
            session.run("MATCH (n {project_id: $project_id}) DETACH DELETE n", {"project_id": project_id})
            logger.info(f"Cleared data for project: {project_id}")

    def clear_database(self, confirm: bool = False):
        """
        Clear all nodes and relationships from the database.
        
        Args:
            confirm: Must be True to actually clear the database
        """
        if not confirm:
            raise ValueError("Must set confirm=True to clear database")
        
        logger.warning("Clearing Neo4j database - all nodes and relationships will be deleted")
        with self.driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n")
            logger.info("Database cleared successfully")

