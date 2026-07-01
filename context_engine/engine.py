import os
import json
import sqlite3
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

DB_PATH = os.getenv("DB_PATH", "./mcp_memory.db")

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# --- TOKEN ESTIMATION ---

def estimate_tokens(text: str) -> int:
    """Estimates the token count based on a 4-character per token approximation."""
    if not text:
        return 0
    return max(1, len(text) // 4)

# --- CONTEXT RETRIEVAL ---

def retrieve_context(query: str, project_id: str) -> Dict[str, Any]:
    """Retrieves relevant memory logs and discovery metadata for the given query and project."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 1. Fetch memories from SQLite
    cursor.execute("SELECT * FROM memories WHERE project_id = ?", (project_id,))
    mem_rows = cursor.fetchall()
    
    # 2. Fetch cached discovery metadata from SQLite
    cursor.execute("SELECT metadata FROM discovery_cache WHERE project_id = ?", (project_id,))
    disc_row = cursor.fetchone()
    conn.close()
    
    memories = []
    for r in mem_rows:
        memories.append({
            "id": r["id"],
            "type": r["type"],
            "content": r["content"],
            "tags": r["tags"],
            "reasoning": r["reasoning"],
            "alternatives": r["alternatives"],
            "issue": r["issue"],
            "root_cause": r["root_cause"],
            "fix": r["fix"],
            "timestamp": r["timestamp"]
        })
        
    discovery_metadata = json.loads(disc_row["metadata"]) if disc_row else {}
    
    # Simple search on memories (TF-IDF fallback or substring match as query pre-filter)
    # Let's use a basic substring/token overlap scoring for preliminary relevance
    query_words = set(query.lower().split())
    scored_memories = []
    for m in memories:
        # compute simple overlap score
        text_content = f"{m['content']} {m['tags'] or ''} {m['reasoning'] or ''} {m['issue'] or ''}"
        words = set(text_content.lower().split())
        overlap = len(query_words.intersection(words))
        score = overlap / len(query_words) if query_words else 0.0
        scored_memories.append((m, score))
        
    # Sort by overlap score descending
    scored_memories.sort(key=lambda x: x[1], reverse=True)
    relevant_memories = [item[0] for item in scored_memories[:10]] # keep top 10
    
    # Extract matching code components from discovery metadata
    relevant_code = []
    if discovery_metadata:
        files = discovery_metadata.get("files", {})
        for rel_path, file_info in files.items():
            # Check if filename or contents match query keywords
            if any(word in rel_path.lower() for word in query_words):
                relevant_code.append({
                    "file": rel_path,
                    "type": "file_path",
                    "details": f"File is part of the project structure. Extracted elements: {list(file_info.keys())}"
                })
            
            # Check for endpoint matches
            for ep in file_info.get("endpoints", []):
                if any(word in ep["path"].lower() for word in query_words):
                    relevant_code.append({
                        "file": rel_path,
                        "type": "endpoint",
                        "details": f"API Endpoint: {ep['method']} {ep['path']}"
                    })
                    
            # Check for TODO matches
            for td in file_info.get("todos", []):
                if any(word in td["text"].lower() for word in query_words):
                    relevant_code.append({
                        "file": rel_path,
                        "type": "todo",
                        "details": f"Technical Debt Line {td['line']}: {td['text']}"
                    })
                    
    return {
        "query": query,
        "project_id": project_id,
        "memories": relevant_memories,
        "code_insights": relevant_code[:10] # limit to 10 insights
    }

# --- CONTEXT OPTIMIZATION ---

def optimize_context(context: Dict[str, Any], max_tokens: int = 3000) -> Dict[str, Any]:
    """Prunes and ranks the context elements to stay within the token budget."""
    optimized_memories = []
    optimized_insights = []
    
    current_tokens = estimate_tokens(context["query"]) + 100 # base prompt overhead
    
    # 1. Add memories within budget
    for mem in context["memories"]:
        mem_str = json.dumps(mem)
        mem_tokens = estimate_tokens(mem_str)
        if current_tokens + mem_tokens < max_tokens:
            optimized_memories.append(mem)
            current_tokens += mem_tokens
        else:
            break
            
    # 2. Add code insights within remaining budget
    for insight in context["code_insights"]:
        insight_str = json.dumps(insight)
        insight_tokens = estimate_tokens(insight_str)
        if current_tokens + insight_tokens < max_tokens:
            optimized_insights.append(insight)
            current_tokens += insight_tokens
        else:
            break
            
    return {
        "query": context["query"],
        "project_id": context["project_id"],
        "memories": optimized_memories,
        "code_insights": optimized_insights,
        "token_estimate": current_tokens,
        "tokens_saved": estimate_tokens(json.dumps(context)) - current_tokens
    }

# --- RESPONSE GENERATION ---

def generate_response(query: str, optimized_context: Dict[str, Any]) -> Dict[str, Any]:
    """Generates the context-aware response using configured LLMs."""
    gemini_key = os.getenv("GEMINI_API_KEY")
    openai_key = os.getenv("OPENAI_API_KEY")
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    
    # Format the prompt
    context_str = json.dumps({
        "relevant_memories": optimized_context["memories"],
        "codebase_insights": optimized_context["code_insights"]
    }, indent=2)
    
    prompt = f"""You are a persistent coding assistant. Use the following project context to answer the query.

### PROJECT CONTEXT
{context_str}

### USER QUERY
{query}

Provide a helpful, precise developer response. If you notice relevant past decisions, mistakes, or codebase details from the context, reference them explicitly.
"""

    confidence_score = 0.5
    
    # 1. Try Gemini
    if gemini_key:
        try:
            import google.generativeai as genai
            genai.configure(api_key=gemini_key)
            model = genai.GenerativeModel("gemini-1.5-flash")
            response = model.generate_content(prompt)
            confidence_score = 0.9
            return {
                "provider": "Gemini",
                "response": response.text,
                "confidence": confidence_score,
                "context_stats": {
                    "tokens_used": optimized_context["token_estimate"],
                    "tokens_saved": optimized_context["tokens_saved"]
                }
            }
        except Exception as e:
            print(f"Gemini generation error: {e}")
            
    # 2. Try OpenAI
    if openai_key:
        try:
            from openai import OpenAI
            client = OpenAI(api_key=openai_key)
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You are a helpful coding assistant with access to persistent memory and discovery tools."},
                    {"role": "user", "content": prompt}
                ]
            )
            confidence_score = 0.95
            return {
                "provider": "OpenAI",
                "response": response.choices[0].message.content,
                "confidence": confidence_score,
                "context_stats": {
                    "tokens_used": optimized_context["token_estimate"],
                    "tokens_saved": optimized_context["tokens_saved"]
                }
            }
        except Exception as e:
            print(f"OpenAI generation error: {e}")
            
    # 3. Try Anthropic
    if anthropic_key:
        try:
            import anthropic
            client = anthropic.Anthropic(api_key=anthropic_key)
            response = client.messages.create(
                model="claude-3-5-haiku-20241022",
                max_tokens=1024,
                messages=[
                    {"role": "user", "content": prompt}
                ]
            )
            confidence_score = 0.95
            return {
                "provider": "Anthropic",
                "response": response.content[0].text,
                "confidence": confidence_score,
                "context_stats": {
                    "tokens_used": optimized_context["token_estimate"],
                    "tokens_saved": optimized_context["tokens_saved"]
                }
            }
        except Exception as e:
            print(f"Anthropic generation error: {e}")
            
    # Fallback/Local Search Mock Mode
    fallback_response = (
        "### SYSTEM STATUS: Local-Only Mock Retrieval Mode\n"
        "*(No LLM API keys configured. Set GEMINI_API_KEY or OPENAI_API_KEY in `.env` to enable AI reasoning)*\n\n"
        f"I searched local memories and codebase structures for project **{optimized_context['project_id']}** matching your query. Here is what I found:\n\n"
    )
    
    if optimized_context["memories"]:
        fallback_response += "#### Relevant Memories Extracted:\n"
        for m in optimized_context["memories"]:
            fallback_response += f"- **[{m['type'].upper()}]** {m['content']} *(Timestamp: {m['timestamp']})*\n"
            if m.get("reasoning"):
                fallback_response += f"  - Reasoning: {m['reasoning']}\n"
            if m.get("fix"):
                fallback_response += f"  - Resolved via: {m['fix']}\n"
        fallback_response += "\n"
        
    if optimized_context["code_insights"]:
        fallback_response += "#### Codebase Discoveries:\n"
        for c in optimized_context["code_insights"]:
            fallback_response += f"- **[{c['type'].upper()}]** in `{c['file']}`: {c['details']}\n"
            
    if not optimized_context["memories"] and not optimized_context["code_insights"]:
        fallback_response += "No direct matches found in memories or codebase scans for this query."
        
    return {
        "provider": "Local Fallback Engine",
        "response": fallback_response,
        "confidence": 0.6,
        "context_stats": {
            "tokens_used": optimized_context["token_estimate"],
            "tokens_saved": optimized_context["tokens_saved"]
        }
    }
