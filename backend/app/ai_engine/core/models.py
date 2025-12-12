"""Pydantic models for structured LLM output."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class FunctionMetadata(BaseModel):
    """Metadata for a function extracted from code."""

    name: str = Field(description="The name of the function")
    description: str = Field(description="Description of what the function does")
    inputs: List[str] = Field(default_factory=list, description="Input parameters")
    outputs: str = Field(default="", description="Return type or output description")
    calls: List[str] = Field(default_factory=list, description="Functions called by this function")
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score (0-1)")


class ClassMetadata(BaseModel):
    """Metadata for a class extracted from code."""

    name: str = Field(description="The name of the class")
    description: str = Field(description="Description of what the class represents")
    methods: List[str] = Field(default_factory=list, description="Methods defined in the class")
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score (0-1)")


class RelationshipMetadata(BaseModel):
    """Metadata for a relationship between code entities."""

    source: str = Field(description="Source entity name")
    target_hint: str = Field(description="Target entity hint or name")
    type: str = Field(description="Type of relationship (e.g., CALLS, IMPORTS, INHERITS)")
    rationale: str = Field(description="Explanation of the relationship")


class CodeMetadata(BaseModel):
    """Structured metadata extracted from a code chunk."""

    chunk_summary: str = Field(description="Concise overview of the chunk (<= 80 words)")
    functions: List[FunctionMetadata] = Field(default_factory=list, description="Functions found in the chunk")
    classes: List[ClassMetadata] = Field(default_factory=list, description="Classes found in the chunk")
    imports: List[str] = Field(default_factory=list, description="Module names imported in the chunk")
    relationships: List[RelationshipMetadata] = Field(
        default_factory=list, description="Relationships between entities"
    )
    confidence: float = Field(ge=0.0, le=1.0, description="Overall confidence score (0-1)")


class TextChunkSummary(BaseModel):
    """Summary of a text/documentation chunk."""

    summary: str = Field(description="Summary of the text chunk")
    topics: List[str] = Field(default_factory=list, description="High-level topic tags (<=5)")

