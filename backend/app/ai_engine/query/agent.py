"""LangChain agent for query planning and answer synthesis."""

import logging
from typing import List, Dict, Any, Optional, AsyncIterator

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import RunnablePassthrough
from langchain_core.messages import HumanMessage, AIMessage

from app.core.config import settings
from .retrievers import HybridRetriever, GraphRetriever, VectorRetriever
from ..storage.metadata_index import MetadataIndex
from ..storage.neo4j_client import Neo4jClient
from ..storage.vector_store import VectorStore

logger = logging.getLogger(__name__)


QUERY_AGENT_SYSTEM_PROMPT = """You are an expert code assistant with deep knowledge of software architecture and programming patterns. 
You help developers understand codebases by analyzing code structure, relationships, and documentation.

When answering questions:
1. Be specific and reference actual code entities (functions, classes, files) when possible
2. Explain relationships between components when relevant
3. Provide code examples or snippets when helpful
4. If you don't have enough context, say so clearly

The retrieved context includes:
- Vector search results: Semantically similar code chunks
- Graph search results: Structurally related code entities with their relationships
- Expanded contexts: Code chunks enriched with their graph relationships

Use all available context to provide comprehensive answers."""


class QueryAgent:
    """Agent for processing queries using hybrid retrieval."""
    
    def __init__(
        self,
        neo4j_client: Neo4jClient,
        vector_store: VectorStore,
        metadata_index: Optional[MetadataIndex] = None,
        enable_graph_llm: bool = True,
        default_project_id: Optional[str] = None,
        default_user_id: Optional[str] = None,
    ):
        """
        Initialize query agent.
        
        Args:
            neo4j_client: Neo4jClient instance
            vector_store: VectorStore instance
            metadata_index: Optional MetadataIndex instance for fast lookups
            enable_graph_llm: Enable LLM-powered Cypher generation
            default_project_id: Default project ID for scoped queries
            default_user_id: Default user ID for multi-tenant isolation
        """
        self.neo4j_client = neo4j_client
        self.vector_store = vector_store
        self.metadata_index = metadata_index
        self.default_project_id = default_project_id
        self.default_user_id = default_user_id
        
        logger.info(f"Initializing QueryAgent with graph_llm={enable_graph_llm}, user_id={default_user_id}")
        
        # Initialize retrievers
        self.graph_retriever = GraphRetriever(
            neo4j_client,
            enable_llm=enable_graph_llm,
            default_project_id=default_project_id,
            default_user_id=default_user_id,
        )
        self.vector_retriever = VectorRetriever(
            vector_store,
            default_project_id=default_project_id,
            default_user_id=default_user_id,
        )
        self.hybrid_retriever = HybridRetriever(self.graph_retriever, self.vector_retriever)
        
        # Use hybrid retriever by default
        self.retriever = self.hybrid_retriever
        
        # Initialize LLM
        self.llm = self._init_llm()
        
        # Create prompt template
        self.prompt_template = ChatPromptTemplate.from_messages([
            ("system", QUERY_AGENT_SYSTEM_PROMPT),
            ("system", "Retrieved context:\n{context}"),
            MessagesPlaceholder(variable_name="chat_history"),
            ("human", "{question}"),
        ])
    
    def _init_llm(self):
        """Initialize the LLM for query answering."""
        # Try Google Gemini first
        if settings.GOOGLE_API_KEY:
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI
                return ChatGoogleGenerativeAI(
                    model=settings.GOOGLE_MODEL,
                    temperature=0.0,
                    google_api_key=settings.GOOGLE_API_KEY,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize Google LLM: {e}")
        
        # Fallback to OpenAI
        if settings.OPENAI_API_KEY and settings.OPENAI_API_KEY != "your-openai-api-key-here":
            try:
                from langchain_openai import ChatOpenAI
                return ChatOpenAI(
                    model=settings.OPENAI_MODEL,
                    temperature=0.0,
                    openai_api_key=settings.OPENAI_API_KEY,
                )
            except Exception as e:
                logger.warning(f"Failed to initialize OpenAI LLM: {e}")
        
        raise ValueError("No valid LLM configuration found. Set GOOGLE_API_KEY or OPENAI_API_KEY")
    
    def format_context(self, retrieval_results: Dict[str, Any]) -> str:
        """
        Format retrieval results into context string.
        
        Args:
            retrieval_results: Results from hybrid retriever
        
        Returns:
            Formatted context string
        """
        context_parts = []
        
        strategy = retrieval_results.get("strategy")
        if strategy:
            context_parts.append(f"## Retrieval Strategy: {strategy}\n")
        
        if not any([
            retrieval_results.get("vector_results"),
            retrieval_results.get("graph_results"),
            retrieval_results.get("expanded_contexts"),
        ]):
            return "No retrieved context."

        # Format vector results
        vector_results = retrieval_results.get("vector_results", [])
        if vector_results:
            context_parts.append("\n## Semantic Search Results:")
            for i, doc in enumerate(vector_results[:5], 1):
                metadata = doc.metadata
                context_parts.append(
                    f"\n{i}. [{metadata.get('chunk_type', 'Unknown')}] "
                    f"{metadata.get('name', 'Unnamed')} "
                    f"(uuid: {metadata.get('uuid', 'N/A')})"
                )
                context_parts.append(f"   File: {metadata.get('file', 'N/A')}")
                preview = doc.page_content.replace("\n", " ").strip()
                context_parts.append(f"   Preview: {preview[:220]}...")
        
        # Format graph results
        graph_results = retrieval_results.get("graph_results", [])
        if graph_results:
            context_parts.append("\n## Graph Search Results:")
            for i, result in enumerate(graph_results[:5], 1):
                node = result.get("node", {})
                relationships = result.get("relationships", [])
                node_type = node.get("type") or (node.get("labels", ["Unknown"])[0])
                context_parts.append(f"\n{i}. {node_type}: {node.get('name', 'N/A')} (uuid: {node.get('uuid', 'N/A')})")
                summary_text = node.get("summary") or node.get("description")
                if summary_text:
                    context_parts.append(f"   Summary: {summary_text[:200]}...")
                if relationships:
                    rels_preview = ", ".join(rel.get("rel", "rel") for rel in relationships[:5])
                    context_parts.append(f"   Relationships: {rels_preview}")
        
        # Format expanded contexts
        expanded_contexts = retrieval_results.get("expanded_contexts", [])
        if expanded_contexts:
            context_parts.append("\n## Expanded Context (Graph + Vector):")
            for i, ctx in enumerate(expanded_contexts[:3], 1):
                doc = ctx.get("document")
                graph_ctx = ctx.get("graph_context", {})
                if doc and graph_ctx:
                    node = graph_ctx.get("node", {})
                    node_type = node.get("type") or (node.get("labels", ["Unknown"])[0])
                    context_parts.append(
                        f"\n{i}. {node.get('name', 'N/A')} ({node_type}) "
                        f"(uuid: {node.get('uuid', 'N/A')})"
                    )
                    context_parts.append(f"   File: {doc.metadata.get('file', 'N/A')}")
                    outgoing = graph_ctx.get("outgoing_relationships", [])
                    incoming = graph_ctx.get("incoming_relationships", [])
                    if outgoing or incoming:
                        context_parts.append(f"   Connected to {len(outgoing)} outgoing and {len(incoming)} incoming relationships")
        
        return "\n".join(context_parts)
    
    def _convert_chat_history(self, chat_history: Optional[List[Dict[str, str]]]) -> List:
        """
        Convert chat history from list of dicts to LangChain message objects.
        """
        if not chat_history:
            return []
        
        messages = []
        for msg in chat_history:
            role = msg.get("role", "").lower()
            content = msg.get("content", "")
            
            if role == "user":
                messages.append(HumanMessage(content=content))
            elif role == "assistant":
                messages.append(AIMessage(content=content))
        
        return messages
    
    def query(
        self,
        question: str,
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        chat_history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        """
        Process a query and return an answer.
        
        Args:
            question: User question
            project_id: Optional project ID for scoped retrieval
            repo_id: Optional repository ID
            chat_history: Optional chat history
        
        Returns:
            Answer string
        """
        logger.info(f"Processing query: {question}")
        
        effective_project_id = project_id or self.default_project_id
        
        if effective_project_id:
            logger.debug(f"Performing retrieval for project_id: {effective_project_id}")
            retrieval_results = self.retriever.retrieve(
                question,
                k=5,
                project_id=effective_project_id,
                repo_id=repo_id,
            )
            context = self.format_context(retrieval_results)
        else:
            logger.info("No project_id provided - skipping retrieval")
            context = "No project context active. Answer based on conversation history only."
        
        langchain_messages = self._convert_chat_history(chat_history)
        
        chain = (
            {
                "question": RunnablePassthrough(),
                "chat_history": lambda x: langchain_messages,
                "context": lambda x: context
            }
            | self.prompt_template
            | self.llm
            | StrOutputParser()
        )
        
        answer = chain.invoke(question)
        logger.info(f"Generated answer (length: {len(answer)} characters)")
        
        return answer
    
    async def astream(
        self,
        question: str,
        *,
        project_id: Optional[str] = None,
        repo_id: Optional[str] = None,
        chat_history: Optional[List[Dict[str, str]]] = None,
    ) -> AsyncIterator[str]:
        """
        Process a query and stream the answer token by token.
        
        Args:
            question: User question
            project_id: Optional project ID for scoped retrieval
            repo_id: Optional repository ID
            chat_history: Optional chat history
        
        Yields:
            Token strings as they are generated
        """
        logger.info(f"Processing query with streaming: {question}")
        
        effective_project_id = project_id or self.default_project_id
        
        if effective_project_id:
            retrieval_results = self.retriever.retrieve(
                question,
                k=5,
                project_id=effective_project_id,
                repo_id=repo_id,
            )
            context = self.format_context(retrieval_results)
        else:
            context = "No project context active. Answer based on conversation history only."
        
        langchain_messages = self._convert_chat_history(chat_history)
        
        chain = (
            {
                "question": RunnablePassthrough(),
                "chat_history": lambda x: langchain_messages,
                "context": lambda x: context
            }
            | self.prompt_template
            | self.llm
            | StrOutputParser()
        )
        
        async for chunk in chain.astream(question):
            yield chunk

