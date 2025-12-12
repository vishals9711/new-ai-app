import json
import base64
import logging
from typing import List, AsyncGenerator
from sqlalchemy.orm import Session
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.messages import HumanMessage, AIMessage
from langchain_core.output_parsers import StrOutputParser
from app.core.config import settings
from app.models.chat import Message
from app.models.knowledge import KnowledgeBase, Document, Repository
from app.services.vector_store import VectorStoreFactory
from app.services.embedding.embedding_factory import EmbeddingsFactory
from app.services.llm.llm_factory import LLMFactory

logger = logging.getLogger(__name__)


def has_indexed_repositories(db: Session, kb_ids: List[int]) -> bool:
    """Check if any knowledge base has indexed repositories."""
    count = db.query(Repository).filter(
        Repository.knowledge_base_id.in_(kb_ids),
        Repository.status == "ready"
    ).count()
    return count > 0


async def generate_response_with_agent(
    query: str,
    messages: dict,
    knowledge_base_id: int,
    chat_id: int,
    db: Session
) -> AsyncGenerator[str, None]:
    """
    Generate response using the QueryAgent (for knowledge bases with repositories).
    Uses hybrid graph + vector retrieval for code-aware responses.
    """
    from app.ai_engine.client import get_query_agent
    
    try:
        # Create user message
        user_message = Message(
            content=query,
            role="user",
            chat_id=chat_id
        )
        db.add(user_message)
        db.commit()
        
        # Create bot message placeholder
        bot_message = Message(
            content="",
            role="assistant",
            chat_id=chat_id
        )
        db.add(bot_message)
        db.commit()
        
        # Convert chat history
        chat_history = []
        for message in messages.get("messages", []):
            if message["role"] == "user":
                chat_history.append({"role": "user", "content": message["content"]})
            elif message["role"] == "assistant":
                content = message["content"]
                if "__LLM_RESPONSE__" in content:
                    content = content.split("__LLM_RESPONSE__")[-1]
                chat_history.append({"role": "assistant", "content": content})
        
        # Get QueryAgent
        agent = get_query_agent(knowledge_base_id)
        
        full_response = ""
        
        # Stream response from agent
        async for chunk in agent.astream(
            query,
            project_id=str(knowledge_base_id),
            chat_history=chat_history,
        ):
            full_response += chunk
            # Escape for streaming format
            escaped_chunk = chunk.replace('"', '\\"').replace('\n', '\\n')
            yield f'0:"{escaped_chunk}"\n'
        
        # Update bot message content
        bot_message.content = full_response
        db.commit()
        
        # Yield finish marker
        yield 'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\n'
        
    except Exception as e:
        error_message = f"Error generating response: {str(e)}"
        logger.error(error_message, exc_info=True)
        yield f'3:{{"text":"{error_message}"}}\n'
        
        if 'bot_message' in locals():
            bot_message.content = error_message
            db.commit()


async def generate_response(
    query: str,
    messages: dict,
    knowledge_base_ids: List[int],
    chat_id: int,
    db: Session
) -> AsyncGenerator[str, None]:
    """
    Generate response using the appropriate strategy:
    - If knowledge base has indexed repositories, use QueryAgent (graph + vector)
    - Otherwise, use traditional document RAG
    """
    try:
        # Check if any KB has indexed repositories
        if has_indexed_repositories(db, knowledge_base_ids):
            logger.info(f"Using QueryAgent for KB IDs: {knowledge_base_ids}")
            # Use the first KB with repositories for agent
            async for chunk in generate_response_with_agent(
                query,
                messages,
                knowledge_base_ids[0],
                chat_id,
                db
            ):
                yield chunk
            return
        
        # Fall back to traditional document RAG
        logger.info(f"Using traditional RAG for KB IDs: {knowledge_base_ids}")
        
        # Create user message
        user_message = Message(
            content=query,
            role="user",
            chat_id=chat_id
        )
        db.add(user_message)
        db.commit()
        
        # Create bot message placeholder
        bot_message = Message(
            content="",
            role="assistant",
            chat_id=chat_id
        )
        db.add(bot_message)
        db.commit()
        
        # Get knowledge bases and their documents
        knowledge_bases = (
            db.query(KnowledgeBase)
            .filter(KnowledgeBase.id.in_(knowledge_base_ids))
            .all()
        )
        
        # Initialize embeddings
        embeddings = EmbeddingsFactory.create()
        
        # Create a vector store for each knowledge base
        vector_stores = []
        for kb in knowledge_bases:
            documents = db.query(Document).filter(Document.knowledge_base_id == kb.id).all()
            if documents:
                # Use the factory to create the appropriate vector store
                vector_store = VectorStoreFactory.create(
                    store_type=settings.VECTOR_STORE_TYPE,
                    collection_name=f"kb_{kb.id}",
                    embedding_function=embeddings,
                )
                try:
                    logger.info(f"Collection kb_{kb.id} count: {vector_store._store._collection.count()}")
                except:
                    pass
                vector_stores.append(vector_store)
        
        if not vector_stores:
            error_msg = "I don't have any knowledge base to help answer your question."
            yield f'0:"{error_msg}"\n'
            yield 'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\n'
            bot_message.content = error_msg
            db.commit()
            return
        
        # Use first vector store for now
        retriever = vector_stores[0].as_retriever()
        
        # Initialize the language model
        llm = LLMFactory.create()
        
        # Build chat history
        chat_history = []
        for message in messages["messages"]:
            if message["role"] == "user":
                chat_history.append(HumanMessage(content=message["content"]))
            elif message["role"] == "assistant":
                content = message["content"]
                if "__LLM_RESPONSE__" in content:
                    content = content.split("__LLM_RESPONSE__")[-1]
                chat_history.append(AIMessage(content=content))

        # Step 1: Contextualize question using chat history
        contextualize_q_prompt = ChatPromptTemplate.from_messages([
            ("system", "Given a chat history and the latest user question which might reference context in the chat history, formulate a standalone question which can be understood without the chat history. Do NOT answer the question, just reformulate it if needed and otherwise return it as is."),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}")
        ])
        
        # Create contextualized question
        contextualize_chain = contextualize_q_prompt | llm | StrOutputParser()
        
        # Get the standalone question
        if chat_history:
            standalone_question = await contextualize_chain.ainvoke({
                "input": query,
                "chat_history": chat_history
            })
        else:
            standalone_question = query
        
        # Step 2: Retrieve relevant documents
        retrieved_docs = await retriever.ainvoke(standalone_question)
        
        # Send context to client
        if retrieved_docs:
            serializable_context = []
            for doc in retrieved_docs:
                serializable_doc = {
                    "page_content": doc.page_content.replace('"', '\\"'),
                    "metadata": doc.metadata,
                }
                serializable_context.append(serializable_doc)
            
            escaped_context = json.dumps({"context": serializable_context})
            base64_context = base64.b64encode(escaped_context.encode()).decode()
            separator = "__LLM_RESPONSE__"
            
            yield f'0:"{base64_context}{separator}"\n'
            full_response = base64_context + separator
        else:
            full_response = ""
        
        # Step 3: Format context for QA
        context_text = "\n\n".join([f"- {doc.page_content}" for doc in retrieved_docs])
        
        # QA prompt
        qa_prompt = ChatPromptTemplate.from_messages([
            ("system", (
                "You are given a user question, and please write clean, concise and accurate answer to the question. "
                "You will be given a set of related contexts to the question, which are numbered sequentially starting from 1. "
                "Each context has an implicit reference number based on its position in the array (first context is 1, second is 2, etc.). "
                "Please use these contexts and cite them using the format [citation:x] at the end of each sentence where applicable. "
                "Your answer must be correct, accurate and written by an expert using an unbiased and professional tone. "
                "Please limit to 1024 tokens. Do not give any information that is not related to the question, and do not repeat. "
                "Say 'information is missing on' followed by the related topic, if the given context do not provide sufficient information. "
                "If a sentence draws from multiple contexts, please list all applicable citations, like [citation:1][citation:2]. "
                "Other than code and specific names and citations, your answer must be written in the same language as the question. "
                "Be concise.\n\nContext: {context}\n\n"
                "Remember: Cite contexts by their position number (1 for first context, 2 for second, etc.) and don't blindly "
                "repeat the contexts verbatim."
            )),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}")
        ])
        
        # Create QA chain using LCEL
        qa_chain = qa_prompt | llm | StrOutputParser()
        
        # Stream the response
        async for chunk in qa_chain.astream({
            "input": query,
            "context": context_text,
            "chat_history": chat_history
        }):
            full_response += chunk
            escaped_chunk = chunk.replace('"', '\\"').replace('\n', '\\n')
            yield f'0:"{escaped_chunk}"\n'
            
        # Update bot message content
        bot_message.content = full_response
        db.commit()
            
    except Exception as e:
        error_message = f"Error generating response: {str(e)}"
        logger.error(error_message, exc_info=True)
        yield f'3:{{"text":"{error_message}"}}\n'
        
        if 'bot_message' in locals():
            bot_message.content = error_message
            db.commit()
    finally:
        db.close()
