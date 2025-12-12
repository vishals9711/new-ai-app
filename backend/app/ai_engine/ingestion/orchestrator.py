"""Orchestrator for ingestion pipeline - coordinates parsing and dual storage."""

import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import List, Dict, Any, Optional
from urllib.parse import urlparse, urlunparse

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
import git

from app.core.config import settings
from ..core.utils import generate_uuid, get_file_type
from ..storage.neo4j_client import Neo4jClient
from ..storage.vector_store import VectorStore
from ..storage.metadata_index import MetadataIndex

logger = logging.getLogger(__name__)


class IngestionOrchestrator:
    """Orchestrates the ingestion pipeline for Git repositories."""
    
    def __init__(
        self,
        neo4j_client: Neo4jClient,
        vector_store: VectorStore,
        metadata_index: Optional[MetadataIndex] = None,
        user_id: Optional[int] = None,
    ):
        """
        Initialize orchestrator.
        
        Args:
            neo4j_client: Neo4jClient instance
            vector_store: VectorStore instance
            metadata_index: Optional MetadataIndex instance for fast lookups
            user_id: Optional user ID for multi-user isolation
        """
        self.neo4j_client = neo4j_client
        self.vector_store = vector_store
        self.metadata_index = metadata_index
        self.user_id = user_id
        
        # Initialize text splitter for code chunking
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=2000,
            chunk_overlap=200,
            separators=["\nclass ", "\ndef ", "\n\n", "\n", " "],
        )
    
    def _get_authenticated_url(self, repo_url: str, github_token: Optional[str] = None) -> str:
        """
        Insert authentication token into repository URL for private repo access.
        
        Args:
            repo_url: Original repository URL
            github_token: GitHub access token
            
        Returns:
            URL with embedded authentication
        """
        if not github_token:
            return repo_url
        
        parsed = urlparse(repo_url)
        
        # Only add token for HTTPS URLs
        if parsed.scheme != "https":
            return repo_url
        
        # Insert token as username in URL
        # Format: https://{token}@github.com/user/repo.git
        authenticated_url = urlunparse((
            parsed.scheme,
            f"{github_token}@{parsed.netloc}",
            parsed.path,
            parsed.params,
            parsed.query,
            parsed.fragment,
        ))
        
        return authenticated_url
    
    def clone_repository(
        self,
        repo_url: str,
        branch: str = "main",
        target_path: Optional[str] = None,
        github_token: Optional[str] = None,
    ) -> str:
        """
        Clone a Git repository with optional authentication for private repos.
        
        Args:
            repo_url: Git clone URL
            branch: Branch to checkout
            target_path: Optional target directory (uses temp dir if None)
            github_token: Optional GitHub token for private repository access
        
        Returns:
            Path to cloned repository
        """
        # Ensure clone path directory exists
        clone_base = settings.REPO_CLONE_PATH
        os.makedirs(clone_base, exist_ok=True)
        
        if target_path is None:
            target_path = tempfile.mkdtemp(prefix="repo_", dir=clone_base)
        
        # Ensure target doesn't exist
        if os.path.exists(target_path):
            shutil.rmtree(target_path)
        
        # Get authenticated URL if token provided
        clone_url = self._get_authenticated_url(repo_url, github_token)
        
        # Log without exposing token
        logger.info(f"Cloning repository: {repo_url} (branch: {branch}, authenticated: {github_token is not None})")
        
        try:
            repo = git.Repo.clone_from(
                clone_url,
                target_path,
                branch=branch,
                depth=1,  # Shallow clone for faster ingestion
            )
            commit_hash = repo.head.commit.hexsha
            logger.info(f"Cloned repository to {target_path} (commit: {commit_hash[:8]})")
            return target_path
        except git.GitCommandError as e:
            # Don't log the full error as it may contain the token
            error_msg = str(e)
            if github_token and github_token in error_msg:
                error_msg = error_msg.replace(github_token, "[REDACTED]")
            logger.error(f"Failed to clone repository: {error_msg}")
            raise ValueError(f"Failed to clone repository. Check URL and permissions.")
        except Exception as e:
            logger.error(f"Failed to clone repository: {e}")
            raise
    
    def get_tracked_files(self, repo_path: str) -> List[str]:
        """
        Get list of tracked files using git ls-files.
        
        This respects .gitignore and only returns files tracked by git.
        
        Args:
            repo_path: Path to repository root
            
        Returns:
            List of relative file paths
        """
        try:
            repo = git.Repo(repo_path)
            # Get all tracked files (respects .gitignore)
            tracked_files = repo.git.ls_files().splitlines()
            logger.info(f"Found {len(tracked_files)} tracked files via git ls-files")
            return tracked_files
        except Exception as e:
            logger.warning(f"Failed to get tracked files via git, falling back to walk: {e}")
            return []
    
    def should_skip_file(self, file_path: str, repo_path: str) -> bool:
        """
        Determine if a file should be skipped during ingestion.
        
        This is a fallback for when git ls-files is not available.
        """
        path = Path(file_path)
        rel_path = path.relative_to(repo_path) if repo_path else path
        
        # Skip hidden files and directories (except .github)
        if any(part.startswith('.') for part in rel_path.parts):
            if '.github' not in rel_path.parts:
                return True
        
        # Skip common non-code directories
        skip_dirs = {
            'node_modules', '__pycache__', '.git', '.venv', 'venv',
            'dist', 'build', '.next', '.cache', 'coverage', '.pytest_cache',
            'vendor', 'target', 'out', 'bin', 'obj', 'eggs', '*.egg-info',
        }
        if any(part in skip_dirs for part in rel_path.parts):
            return True
        
        # Skip lockfiles
        lockfiles = {
            'pnpm-lock.yaml', 'package-lock.json', 'yarn.lock', 
            'Cargo.lock', 'poetry.lock', 'Gemfile.lock', 'composer.lock'
        }
        if path.name in lockfiles:
            return True
        
        # Skip binary and non-text files
        binary_extensions = {
            # Images
            '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp', '.bmp',
            # Fonts
            '.woff', '.woff2', '.ttf', '.eot', '.otf',
            # Documents
            '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
            # Archives
            '.zip', '.tar', '.gz', '.rar', '.7z', '.bz2',
            # Binaries
            '.exe', '.dll', '.so', '.dylib', '.bin',
            # Compiled
            '.pyc', '.pyo', '.class', '.jar', '.war', '.o', '.a',
            # Database
            '.db', '.sqlite', '.sqlite3',
            # Media
            '.mp3', '.mp4', '.wav', '.avi', '.mov', '.flv',
        }
        if path.suffix.lower() in binary_extensions:
            return True
        
        return False
    
    def is_text_file(self, file_path: str) -> bool:
        """
        Check if a file is a text file by reading its first bytes.
        
        Args:
            file_path: Path to file
            
        Returns:
            True if file appears to be text
        """
        try:
            with open(file_path, 'rb') as f:
                chunk = f.read(8192)
                # Check for null bytes (binary indicator)
                if b'\x00' in chunk:
                    return False
                # Try to decode as UTF-8
                try:
                    chunk.decode('utf-8')
                    return True
                except UnicodeDecodeError:
                    return False
        except Exception:
            return False
    
    def parse_file(
        self,
        file_path: str,
        repo_path: str,
        project_id: str,
        repo_id: str,
        user_id: Optional[str] = None,
    ) -> tuple[List[tuple], List[Document]]:
        """
        Parse a single file into nodes and documents.
        
        Returns:
            Tuple of (nodes for Neo4j, documents for vector store)
        """
        nodes = []
        documents = []
        
        # Use instance user_id if not provided
        effective_user_id = user_id or (str(self.user_id) if self.user_id else None)
        
        try:
            path = Path(file_path)
            rel_path = str(path.relative_to(repo_path))
            file_type = get_file_type(file_path)
            
            # Check if it's a text file
            if not self.is_text_file(file_path):
                logger.debug(f"Skipping binary file: {rel_path}")
                return [], []
            
            # Read file content
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read()
            except UnicodeDecodeError:
                logger.debug(f"Skipping file with encoding issues: {rel_path}")
                return [], []
            
            if not content.strip():
                return [], []
            
            # Create file node
            file_uuid = generate_uuid("file-")
            file_node = ("File", {
                "uuid": file_uuid,
                "name": path.name,
                "path": rel_path,
                "language": file_type,
                "project_id": project_id,
                "repo_id": repo_id,
                "user_id": effective_user_id,
            })
            nodes.append(file_node)
            
            # Split content into chunks
            chunks = self.text_splitter.split_text(content)
            
            for i, chunk in enumerate(chunks):
                chunk_uuid = generate_uuid("chunk-")
                
                # Create document for vector store
                doc = Document(
                    page_content=chunk,
                    metadata={
                        "uuid": chunk_uuid,
                        "file": rel_path,
                        "file_uuid": file_uuid,
                        "chunk_index": i,
                        "type": "CodeChunk",
                        "language": file_type,
                        "project_id": project_id,
                        "repo_id": repo_id,
                        "user_id": effective_user_id,
                    }
                )
                documents.append(doc)
                
                # Create chunk node for Neo4j
                chunk_node = ("Chunk", {
                    "uuid": chunk_uuid,
                    "file_path": rel_path,
                    "chunk_index": i,
                    "type": "CodeChunk",
                    "language": file_type,
                    "project_id": project_id,
                    "repo_id": repo_id,
                    "user_id": effective_user_id,
                    "content_preview": chunk[:200] + "..." if len(chunk) > 200 else chunk,
                })
                nodes.append(chunk_node)
                
                # Create relationship from file to chunk
                nodes.append(("RELATIONSHIP", file_uuid, "CONTAINS", chunk_uuid))
            
            # Update metadata index if available
            if self.metadata_index:
                self.metadata_index.add_file(
                    file_path=rel_path,
                    uuid=file_uuid,
                    language=file_type,
                    project_id=project_id,
                    repo_id=repo_id,
                )
            
            logger.debug(f"Parsed {rel_path}: {len(chunks)} chunks")
            
        except Exception as e:
            logger.error(f"Error parsing file {file_path}: {e}")
        
        return nodes, documents
    
    def store_nodes(self, nodes: List[tuple], project_id: str, repo_id: str, user_id: Optional[str] = None):
        """Store nodes and relationships in Neo4j."""
        relationships = []
        node_items = []
        
        for item in nodes:
            if isinstance(item, tuple):
                if item[0] == "RELATIONSHIP":
                    _, from_uuid, rel_type, to_uuid = item
                    relationships.append((from_uuid, rel_type, to_uuid))
                else:
                    label, props = item
                    node_items.append((label, props))
        
        # Store nodes
        for label, props in node_items:
            try:
                self.neo4j_client.create_node(
                    label, props,
                    project_id=project_id,
                    repo_id=repo_id,
                )
            except Exception as e:
                logger.error(f"Error creating node {label}: {e}")
        
        # Store relationships
        for from_uuid, rel_type, to_uuid in relationships:
            try:
                self.neo4j_client.create_relationship(from_uuid, rel_type, to_uuid)
            except Exception as e:
                logger.error(f"Error creating relationship {rel_type}: {e}")
    
    def store_documents(
        self,
        documents: List[Document],
        project_id: str,
        repo_id: str,
    ):
        """Store documents in vector store."""
        if documents:
            try:
                self.vector_store.add_documents(
                    documents,
                    project_id=project_id,
                    repo_id=repo_id,
                )
                logger.debug(f"Stored {len(documents)} documents in vector store")
            except Exception as e:
                logger.error(f"Error storing documents in vector store: {e}")
    
    def ingest_repository(
        self,
        *,
        project_id: str,
        repo_id: str,
        repo_path: str,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Ingest a repository - parse all files and store in Neo4j and vector store.
        
        Uses git ls-files to respect .gitignore and only process tracked files.
        
        Args:
            project_id: Project ID (knowledge base ID)
            repo_id: Repository ID
            repo_path: Path to repository root
            user_id: Optional user ID for multi-user isolation
        
        Returns:
            Statistics about the ingestion
        """
        logger.info(f"Starting ingestion of repository: {repo_path}")
        logger.info(f"  Project ID: {project_id}, Repo ID: {repo_id}, User ID: {user_id}")
        
        # Use instance user_id if not provided
        effective_user_id = user_id or (str(self.user_id) if self.user_id else None)
        
        # Create repository node in Neo4j
        repo_node_props = {
            "uuid": repo_id,
            "path": repo_path,
            "project_id": project_id,
            "status": "indexing",
        }
        if effective_user_id:
            repo_node_props["user_id"] = effective_user_id
            
        self.neo4j_client.create_node("Repository", repo_node_props, project_id=project_id)
        
        all_nodes = []
        all_documents = []
        files_processed = 0
        files_skipped = 0
        
        # Try to use git ls-files for .gitignore-aware file listing
        tracked_files = self.get_tracked_files(repo_path)
        
        if tracked_files:
            # Use git ls-files output
            logger.info(f"Processing {len(tracked_files)} tracked files (via git ls-files)")
            
            for rel_path in tracked_files:
                file_path = os.path.join(repo_path, rel_path)
                
                if not os.path.isfile(file_path):
                    continue
                
                # Additional filtering for binary files not caught by gitignore
                if self.should_skip_file(file_path, repo_path):
                    files_skipped += 1
                    continue
                
                nodes, documents = self.parse_file(
                    file_path, repo_path, project_id, repo_id, effective_user_id
                )
                all_nodes.extend(nodes)
                all_documents.extend(documents)
                files_processed += 1
        else:
            # Fallback: walk repository with manual filtering
            logger.info("Using manual file walk (git ls-files not available)")
            
            for root, dirs, files in os.walk(repo_path):
                # Filter out skipped directories
                dirs[:] = [d for d in dirs if not self.should_skip_file(os.path.join(root, d), repo_path)]
                
                for file in files:
                    file_path = os.path.join(root, file)
                    
                    if self.should_skip_file(file_path, repo_path):
                        files_skipped += 1
                        continue
                    
                    nodes, documents = self.parse_file(
                        file_path, repo_path, project_id, repo_id, effective_user_id
                    )
                    all_nodes.extend(nodes)
                    all_documents.extend(documents)
                    files_processed += 1
        
        # Store in Neo4j
        node_count = len([n for n in all_nodes if isinstance(n, tuple) and n[0] != 'RELATIONSHIP'])
        rel_count = len([n for n in all_nodes if isinstance(n, tuple) and n[0] == 'RELATIONSHIP'])
        logger.info(f"Storing {node_count} nodes and {rel_count} relationships in Neo4j...")
        self.store_nodes(all_nodes, project_id, repo_id, effective_user_id)
        
        # Store in vector store
        logger.info(f"Storing {len(all_documents)} documents in vector store...")
        self.store_documents(all_documents, project_id, repo_id)
        
        # Save metadata index if available
        if self.metadata_index:
            self.metadata_index.save()
            stats = self.metadata_index.get_stats()
            logger.info(f"Metadata index: {stats}")
        
        result = {
            "files_processed": files_processed,
            "files_skipped": files_skipped,
            "nodes_created": node_count,
            "relationships_created": rel_count,
            "documents_created": len(all_documents),
        }
        
        logger.info(f"Ingestion complete: {result}")
        return result
    
    def cleanup_repository(self, repo_path: str):
        """Remove cloned repository directory."""
        if os.path.exists(repo_path):
            shutil.rmtree(repo_path)
            logger.info(f"Cleaned up repository: {repo_path}")
