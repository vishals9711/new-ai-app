"""Utility functions for AI engine."""

import uuid
from pathlib import Path


def generate_uuid(prefix: str = "") -> str:
    """
    Generate a UUID with optional prefix.
    
    Args:
        prefix: Optional prefix (e.g., "fn-", "cls-")
    
    Returns:
        UUID string with prefix
    """
    u = str(uuid.uuid4())
    return f"{prefix}{u}" if prefix else u


def get_file_type(file_path: str) -> str:
    """
    Determine file type from path.
    
    Args:
        file_path: Path to file
    
    Returns:
        File type string (e.g., "python", "javascript", "markdown")
    """
    path = Path(file_path)
    ext = path.suffix.lower()
    name = path.name.lower()
    
    if name == "package.json":
        return "package_json"
    elif name == "dockerfile":
        return "dockerfile"
    elif ext in [".yml", ".yaml"]:
        return "yaml"
    elif ext in [".md", ".mdx"]:
        return "markdown"
    elif ext == ".py":
        return "python"
    elif ext in [".js", ".mjs", ".cjs"]:
        return "javascript"
    elif ext in [".ts", ".tsx"]:
        return "typescript"
    else:
        return "generic"

