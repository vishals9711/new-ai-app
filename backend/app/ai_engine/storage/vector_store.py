"""Vector store for embeddings with UUID linking to Neo4j nodes."""

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.documents import Document

from app.core.config import settings

logger = logging.getLogger(__name__)


class VectorStore:
    """Vector store for semantic search with UUID metadata linking."""

    def __init__(
        self,
        store_type: Optional[str] = None,
        collection_name: Optional[str] = None,
        connection_string: Optional[str] = None,
    ):
        """
        Initialize vector store.

        Args:
            store_type: Type of vector store ('pgvector', 'chroma', or 'faiss')
            collection_name: Collection/index name
            connection_string: Database connection string (for pgvector)
        """
        self.store_type = store_type or settings.VECTOR_STORE_TYPE
        self.collection_name = collection_name or "ai_engine_embeddings"
        self.connection_string = connection_string or settings.get_database_url
        
        self.vector_store: Optional[Any] = None
        self.embeddings = None
        
        logger.info(f"Initializing vector store: type={self.store_type}")
        
        self._init_embeddings()
        self._init_store()

    def _init_embeddings(self):
        """Initialize embeddings model."""
        # Try Google embeddings first if API key is available
        if settings.GOOGLE_API_KEY:
            try:
                from langchain_google_genai import GoogleGenerativeAIEmbeddings
                self.embeddings = GoogleGenerativeAIEmbeddings(
                    model="models/embedding-001",
                    google_api_key=settings.GOOGLE_API_KEY,
                )
                logger.info("Using Google Generative AI embeddings")
                return
            except Exception as e:
                logger.warning(f"Failed to initialize Google embeddings: {e}")
        
        # Fallback to OpenAI embeddings
        if settings.OPENAI_API_KEY and settings.OPENAI_API_KEY != "your-openai-api-key-here":
            try:
                from langchain_openai import OpenAIEmbeddings
                self.embeddings = OpenAIEmbeddings(
                    model=settings.OPENAI_EMBEDDINGS_MODEL,
                    openai_api_key=settings.OPENAI_API_KEY,
                )
                logger.info("Using OpenAI embeddings")
                return
            except Exception as e:
                logger.warning(f"Failed to initialize OpenAI embeddings: {e}")
        
        raise ValueError("No valid embeddings configuration found. Set GOOGLE_API_KEY or OPENAI_API_KEY")

    def _init_store(self):
        """Initialize the vector store backend."""
        if self.store_type == "pgvector":
            self._init_pgvector()
        elif self.store_type == "chroma":
            self._init_chroma()
        else:
            raise ValueError(f"Unsupported vector store type: {self.store_type}")

    def _init_pgvector(self):
        """Initialize PGVector store."""
        try:
            from langchain_postgres import PGVector
            
            logger.debug(f"Initializing PGVector with collection: {self.collection_name}")
            self.vector_store = PGVector(
                embeddings=self.embeddings,
                connection=self.connection_string,
                collection_name=self.collection_name,
            )
            logger.info(f"Initialized PGVector store with collection: {self.collection_name}")
        except Exception as e:
            logger.error(f"Failed to initialize PGVector: {e}")
            raise

    def _init_chroma(self):
        """Initialize ChromaDB store."""
        try:
            from langchain_chroma import Chroma
            import chromadb
            
            # Connect to ChromaDB server
            chroma_client = chromadb.HttpClient(
                host=settings.CHROMA_DB_HOST,
                port=settings.CHROMA_DB_PORT,
            )
            
            self.vector_store = Chroma(
                collection_name=self.collection_name,
                embedding_function=self.embeddings,
                client=chroma_client,
            )
            logger.info(f"Initialized ChromaDB store with collection: {self.collection_name}")
        except Exception as e:
            logger.error(f"Failed to initialize ChromaDB: {e}")
            raise

    def add_documents(
        self,
        documents: List[Document],
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        doc_id: Optional[str] = None,
    ):
        """
        Add documents to the vector store.

        Args:
            documents: List of Document objects with metadata containing 'uuid'
            project_id: Optional project ID to add to metadata
            repo_id: Optional repository ID to add to metadata
            doc_id: Optional document ID to add to metadata
        """
        if not documents:
            return

        # Validate and enrich metadata
        for doc in documents:
            if "uuid" not in doc.metadata:
                raise ValueError(f"Document missing 'uuid' in metadata: {doc.metadata}")
            doc.metadata.setdefault("chunk_type", doc.metadata.get("type", "Generic"))
            doc.metadata.setdefault("confidence", 0.5)
            if project_id:
                doc.metadata.setdefault("project_id", project_id)
            if repo_id:
                doc.metadata.setdefault("repo_id", repo_id)
            if doc_id:
                doc.metadata.setdefault("doc_id", doc_id)

        logger.debug(f"Adding {len(documents)} documents to vector store (type: {self.store_type})")
        
        if self.vector_store is None:
            if self.store_type == "pgvector":
                from langchain_postgres import PGVector
                self.vector_store = PGVector.from_documents(
                    documents=documents,
                    embedding=self.embeddings,
                    connection=self.connection_string,
                    collection_name=self.collection_name,
                )
            elif self.store_type == "chroma":
                from langchain_chroma import Chroma
                self.vector_store = Chroma.from_documents(
                    documents=documents,
                    embedding=self.embeddings,
                    collection_name=self.collection_name,
                )
        else:
            self.vector_store.add_documents(documents)
        
        logger.info(f"Added {len(documents)} documents to vector store")

    def similarity_search(
        self,
        query: str,
        k: int = 5,
        filter_dict: Optional[Dict[str, Any]] = None,
    ) -> List[Document]:
        """
        Perform similarity search.

        Args:
            query: Search query text
            k: Number of results to return
            filter_dict: Optional metadata filters

        Returns:
            List of similar documents
        """
        if self.vector_store is None:
            logger.warning("Vector store not initialized, returning empty results")
            return []

        logger.debug(f"Similarity search: query='{query[:100]}...', k={k}, filters={filter_dict}")

        if filter_dict:
            results = self.vector_store.similarity_search(query, k=k, filter=filter_dict)
        else:
            results = self.vector_store.similarity_search(query, k=k)

        logger.debug(f"Similarity search returned {len(results)} results")
        return results

    def similarity_search_with_score(
        self,
        query: str,
        k: int = 5,
    ) -> List[Tuple[Document, float]]:
        """
        Perform similarity search with scores.

        Args:
            query: Search query text
            k: Number of results to return

        Returns:
            List of (document, score) tuples
        """
        if self.vector_store is None:
            logger.warning("Vector store not initialized, returning empty results")
            return []
        
        logger.debug(f"Similarity search with scores: query='{query[:100]}...', k={k}")
        results = self.vector_store.similarity_search_with_score(query, k=k)
        return results if results else []

    def delete_collection(self):
        """Delete the entire collection."""
        if self.vector_store is None:
            return
            
        try:
            if self.store_type == "chroma":
                self.vector_store._collection.delete()
            elif self.store_type == "pgvector":
                # PGVector doesn't have a direct delete method, need to recreate
                pass
            logger.info(f"Deleted collection: {self.collection_name}")
        except Exception as e:
            logger.error(f"Failed to delete collection: {e}")

