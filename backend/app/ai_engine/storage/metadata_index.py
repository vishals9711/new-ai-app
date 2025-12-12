"""Lightweight metadata index for fast entity lookups without Neo4j queries."""

import json
import logging
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


class MetadataIndex:
    """Fast in-memory index for entity metadata (functions, classes, files, etc.)."""

    def __init__(
        self,
        index_path: Optional[str] = None,
    ):
        """
        Initialize metadata index.
        
        Args:
            index_path: Path to JSON file for persistence
        """
        self.index_path = Path(index_path) if index_path else None
        self._lock = Lock()
        
        # In-memory index structure
        self.functions: Dict[str, Dict[str, Any]] = {}
        self.classes: Dict[str, Dict[str, Any]] = {}
        self.files: Dict[str, Dict[str, Any]] = {}
        self.entities_by_file: Dict[str, Set[str]] = {}
        self.imports: Dict[str, Set[str]] = {}
        
        # Load existing index if it exists
        if self.index_path and self.index_path.exists():
            self.load()
            logger.info(f"Loaded metadata index from {self.index_path}")
        else:
            logger.info("Starting with empty metadata index")

    def _project_key(self, project_id: Optional[str]) -> str:
        return project_id or "__default__"

    def _entity_key(self, project_id: Optional[str], name: str) -> str:
        return f"{self._project_key(project_id)}::{name.lower()}"

    def _file_key(self, project_id: Optional[str], file_path: str) -> str:
        return f"{self._project_key(project_id)}::{file_path}"

    def add_function(
        self,
        name: str,
        uuid: str,
        file_path: str,
        description: str = "",
        inputs: str = "",
        outputs: str = "",
        language: str = "",
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
    ):
        """Add a function to the index."""
        key = self._entity_key(project_id, name)
        self.functions[key] = {
            "name": name,
            "uuid": uuid,
            "file_path": file_path,
            "description": description,
            "inputs": inputs,
            "outputs": outputs,
            "language": language,
            "type": "function",
            "project_id": project_id,
            "repo_id": repo_id,
        }
        
        # Track entities by file
        file_key = self._file_key(project_id, file_path)
        if file_key not in self.entities_by_file:
            self.entities_by_file[file_key] = set()
        self.entities_by_file[file_key].add(name)

    def add_class(
        self,
        name: str,
        uuid: str,
        file_path: str,
        description: str = "",
        methods: str = "",
        language: str = "",
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
    ):
        """Add a class to the index."""
        key = self._entity_key(project_id, name)
        self.classes[key] = {
            "name": name,
            "uuid": uuid,
            "file_path": file_path,
            "description": description,
            "methods": methods,
            "language": language,
            "type": "class",
            "project_id": project_id,
            "repo_id": repo_id,
        }
        
        # Track entities by file
        file_key = self._file_key(project_id, file_path)
        if file_key not in self.entities_by_file:
            self.entities_by_file[file_key] = set()
        self.entities_by_file[file_key].add(name)

    def add_file(
        self,
        file_path: str,
        uuid: str,
        language: str = "",
        name: Optional[str] = None,
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
    ):
        """Add a file to the index."""
        file_key = self._file_key(project_id, file_path)
        self.files[file_key] = {
            "path": file_path,
            "uuid": uuid,
            "language": language,
            "name": name or Path(file_path).name,
            "type": "file",
            "project_id": project_id,
            "repo_id": repo_id,
        }

    def search_functions(
        self,
        query: str,
        limit: int = 10,
        *,
        project_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search functions by name (case-insensitive substring match)."""
        query_lower = query.lower()
        results = []
        
        for func in self.functions.values():
            if project_id and func.get("project_id") != project_id:
                continue
            key = func.get("name", "").lower()
            if query_lower in key or query_lower in func.get("description", "").lower():
                results.append(func)
                if len(results) >= limit:
                    break
        
        return results

    def search_classes(
        self,
        query: str,
        limit: int = 10,
        *,
        project_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search classes by name (case-insensitive substring match)."""
        query_lower = query.lower()
        results = []
        
        for cls in self.classes.values():
            if project_id and cls.get("project_id") != project_id:
                continue
            key = cls.get("name", "").lower()
            if query_lower in key or query_lower in cls.get("description", "").lower():
                results.append(cls)
                if len(results) >= limit:
                    break
        
        return results

    def find_entity(self, name: str, *, project_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Find an entity (function or class) by exact name (case-insensitive)."""
        key = self._entity_key(project_id, name)
        if key in self.functions:
            return self.functions[key]
        if key in self.classes:
            return self.classes[key]
        return None

    def search_files(
        self,
        query: str,
        limit: int = 10,
        *,
        project_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search files by path or name (case-insensitive substring match)."""
        query_lower = query.lower()
        results = []
        
        for file_info in self.files.values():
            if project_id and file_info.get("project_id") != project_id:
                continue
            if (
                query_lower in file_info.get("path", "").lower()
                or query_lower in file_info.get("name", "").lower()
            ):
                results.append(file_info)
                if len(results) >= limit:
                    break
        
        return results

    def find_by_file(self, file_path: str, *, project_id: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
        """Find all entities in a file."""
        entities = {
            "functions": [],
            "classes": [],
        }
        
        file_key = self._file_key(project_id, file_path)
        entity_names = self.entities_by_file.get(file_key, set())
        for name in entity_names:
            entity = self.find_entity(name, project_id=project_id)
            if entity:
                if entity["type"] == "function":
                    entities["functions"].append(entity)
                elif entity["type"] == "class":
                    entities["classes"].append(entity)
        
        return entities

    def save(self):
        """Save index to disk as JSON."""
        if not self.index_path:
            return
            
        with self._lock:
            data = {
                "functions": self.functions,
                "classes": self.classes,
                "files": self.files,
                "entities_by_file": {k: list(v) for k, v in self.entities_by_file.items()},
                "imports": {k: list(v) for k, v in self.imports.items()},
            }
            
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            
            with open(self.index_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            
            logger.info(f"Saved metadata index to {self.index_path}")

    def load(self):
        """Load index from disk."""
        if not self.index_path or not self.index_path.exists():
            return
        
        with self._lock:
            try:
                with open(self.index_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                
                self.functions = data.get("functions", {})
                self.classes = data.get("classes", {})
                self.files = data.get("files", {})
                self.entities_by_file = {k: set(v) for k, v in data.get("entities_by_file", {}).items()}
                self.imports = {k: set(v) for k, v in data.get("imports", {}).items()}
                
                logger.debug(f"Loaded {len(self.functions)} functions, {len(self.classes)} classes")
            except Exception as e:
                logger.error(f"Error loading metadata index: {e}")

    def clear(self):
        """Clear the index."""
        self.functions = {}
        self.classes = {}
        self.files = {}
        self.entities_by_file = {}
        self.imports = {}
        logger.info("Cleared metadata index")

    def get_stats(self) -> Dict[str, int]:
        """Get statistics about the index."""
        return {
            "functions": len(self.functions),
            "classes": len(self.classes),
            "files": len(self.files),
        }

