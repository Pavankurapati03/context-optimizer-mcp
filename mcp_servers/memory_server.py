import os
import sqlite3
import json
import math
import datetime
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

from mcp.server.fastmcp import FastMCP

# Initialize FastMCP Server
mcp = FastMCP("my-agent-mem")

# Database Path
DB_PATH = os.getenv("DB_PATH", "./mcp_memory.db")

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    # Create memories table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL,
        type TEXT NOT NULL,
        content TEXT NOT NULL,
        tags TEXT,
        reasoning TEXT,
        alternatives TEXT,
        issue TEXT,
        root_cause TEXT,
        fix TEXT,
        confidence REAL DEFAULT 1.0,
        timestamp TEXT NOT NULL,
        embedding TEXT,
        last_validated TEXT
    )
    """)
    # Check if last_validated column exists (for backward compatibility)
    cursor.execute("PRAGMA table_info(memories)")
    columns = [row[1] for row in cursor.fetchall()]
    if "last_validated" not in columns:
        cursor.execute("ALTER TABLE memories ADD COLUMN last_validated TEXT")
        cursor.execute("UPDATE memories SET last_validated = timestamp WHERE last_validated IS NULL")
        
    conn.commit()
    conn.close()

# Initialize DB on import
init_db()

# --- EMBEDDING UTILITIES ---

def get_api_embedding(text: str) -> Optional[List[float]]:
    """Generates embedding using Gemini or OpenAI API if configured."""
    gemini_key = os.getenv("GEMINI_API_KEY")
    openai_key = os.getenv("OPENAI_API_KEY")
    
    if gemini_key:
        try:
            import google.generativeai as genai
            genai.configure(api_key=gemini_key)
            result = genai.embed_content(
                model="models/text-embedding-004",
                content=text,
                task_type="retrieval_document"
            )
            return result['embedding']
        except Exception as e:
            print(f"Gemini embedding error: {e}")
            
    if openai_key:
        try:
            from openai import OpenAI
            client = OpenAI(api_key=openai_key)
            response = client.embeddings.create(
                input=[text],
                model="text-embedding-3-small"
            )
            return response.data[0].embedding
        except Exception as e:
            print(f"OpenAI embedding error: {e}")
            
    return None

# --- TF-IDF FALLBACK VECTORIZER ---

def tokenize(text: str) -> List[str]:
    import re
    words = re.findall(r'[a-zA-Z0-9]+', text.lower())
    stopwords = {
        'the', 'a', 'an', 'and', 'or', 'but', 'is', 'are', 'was', 'were', 
        'to', 'of', 'in', 'on', 'at', 'by', 'for', 'with', 'about', 'against', 
        'between', 'into', 'through', 'during', 'before', 'after', 'above', 
        'below', 'from', 'up', 'down', 'in', 'out', 'off', 'over', 'under', 
        'again', 'further', 'then', 'once', 'this', 'that', 'these', 'those'
    }
    return [w for w in words if w not in stopwords and len(w) > 1]

def compute_tf(tokens: List[str]) -> Dict[str, float]:
    tf_dict = {}
    for token in tokens:
        tf_dict[token] = tf_dict.get(token, 0) + 1
    total = len(tokens) if len(tokens) > 0 else 1
    return {k: v / total for k, v in tf_dict.items()}

def run_tfidf_search(query: str, memories: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Runs a local vector TF-IDF cosine similarity search."""
    if not memories:
        return []
        
    query_tokens = tokenize(query)
    if not query_tokens:
        # If query has no valid tokens, return memories without ranking
        return [{**mem, 'similarity': 0.0} for mem in memories]
        
    # Build Corpus
    corpus_tokens = [tokenize(mem['content']) for mem in memories]
    
    # Document frequency
    df = {}
    for tokens in corpus_tokens:
        unique_tokens = set(tokens)
        for token in unique_tokens:
            df[token] = df.get(token, 0) + 1
            
    num_docs = len(memories)
    idf = {}
    for token, count in df.items():
        idf[token] = math.log((1 + num_docs) / (1 + count)) + 1.0
        
    # Calculate vectors
    doc_vectors = []
    for tokens in corpus_tokens:
        doc_tf = compute_tf(tokens)
        doc_vectors.append({token: tf_val * idf.get(token, 0.0) for token, tf_val in doc_tf.items()})
        
    query_tf = compute_tf(query_tokens)
    query_vector = {token: tf_val * idf.get(token, 0.0) for token, tf_val in query_tf.items()}
    
    # Cosine Similarity
    def get_cosine_sim(v1, v2):
        dot = 0.0
        for token, val in v1.items():
            if token in v2:
                dot += val * v2[token]
        mag1 = math.sqrt(sum(v**2 for v in v1.values()))
        mag2 = math.sqrt(sum(v**2 for v in v2.values()))
        if mag1 == 0.0 or mag2 == 0.0:
            return 0.0
        return dot / (mag1 * mag2)
        
    ranked_memories = []
    for idx, mem in enumerate(memories):
        sim = get_cosine_sim(query_vector, doc_vectors[idx])
        ranked_memories.append({**mem, 'similarity': round(sim, 4)})
        
    # Sort by similarity descending
    ranked_memories.sort(key=lambda x: x['similarity'], reverse=True)
    return ranked_memories

# --- DEDUPLICATION ---

def find_duplicate(project_id: str, type_: str, content: str, embedding: Optional[List[float]] = None) -> Optional[int]:
    """Checks if a similar memory exists to prevent duplication (semantic threshold >= 0.85)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 1. Exact match first (fast and offline)
    cursor.execute(
        "SELECT id FROM memories WHERE project_id = ? AND type = ? AND content = ?",
        (project_id, type_, content)
    )
    row = cursor.fetchone()
    if row:
        conn.close()
        return row['id']
        
    # 2. Semantic match if embedding is available
    if embedding:
        cursor.execute(
            "SELECT id, embedding FROM memories WHERE project_id = ? AND type = ? AND embedding IS NOT NULL",
            (project_id, type_)
        )
        rows = cursor.fetchall()
        for r in rows:
            try:
                stored_emb = json.loads(r['embedding'])
                if stored_emb and len(stored_emb) == len(embedding):
                    # compute similarity
                    dot = sum(a*b for a, b in zip(embedding, stored_emb))
                    mag1 = math.sqrt(sum(a*a for a in embedding))
                    mag2 = math.sqrt(sum(b*b for b in stored_emb))
                    sim = dot / (mag1 * mag2) if mag1 > 0 and mag2 > 0 else 0.0
                    if sim >= 0.85:
                        conn.close()
                        return r['id']
            except Exception:
                continue
                
    conn.close()
    return None

def calculate_staleness(timestamp: str, last_validated: Optional[str]) -> Dict[str, Any]:
    """Calculates days since validation and computes a status string."""
    try:
        val_time_str = last_validated or timestamp
        val_time = datetime.datetime.fromisoformat(val_time_str)
        delta = datetime.datetime.now() - val_time
        days = max(0, delta.days)
    except Exception:
        days = 0
        
    if days < 30:
        status = "fresh"
    elif days < 90:
        status = "warming"
    else:
        status = "stale"
        
    return {
        "days_since_validation": days,
        "status": status
    }

# --- TOOLS ---

@mcp.tool()
def mem_write_observation(content: str, project_id: str, tags: str) -> str:
    """
    Store an observation (bug, findings, or codebase note) in persistent memory.
    - content: The core observation text
    - project_id: Unique identifier for the codebase/project
    - tags: Comma-separated list of tags
    """
    try:
        embedding = get_api_embedding(content)
        dup_id = find_duplicate(project_id, "observation", content, embedding)
        conn = get_db_connection()
        cursor = conn.cursor()
        timestamp = datetime.datetime.now().isoformat()
        embedding_str = json.dumps(embedding) if embedding else None
        
        if dup_id:
            cursor.execute(
                "UPDATE memories SET timestamp = ?, last_validated = ?, tags = ?, embedding = ?, confidence = confidence + 0.1 WHERE id = ?",
                (timestamp, timestamp, tags, embedding_str, dup_id)
            )
            msg = f"Observation already exists. Updated timestamp and incremented confidence level for memory ID {dup_id}."
        else:
            cursor.execute(
                "INSERT INTO memories (project_id, type, content, tags, timestamp, last_validated, embedding) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, "observation", content, tags, timestamp, timestamp, embedding_str)
            )
            msg = f"Successfully stored observation. Memory ID: {cursor.lastrowid}"
            
        conn.commit()
        conn.close()
        return msg
    except Exception as e:
        return f"Error writing observation: {str(e)}"

@mcp.tool()
def mem_write_session_summary(summary: str, project_id: str) -> str:
    """
    Store a session summary (end-of-task summary) to preserve context across sessions.
    - summary: The text summary of the work done in this session
    - project_id: Unique identifier for the project
    """
    try:
        embedding = get_api_embedding(summary)
        dup_id = find_duplicate(project_id, "session_summary", summary, embedding)
        conn = get_db_connection()
        cursor = conn.cursor()
        timestamp = datetime.datetime.now().isoformat()
        embedding_str = json.dumps(embedding) if embedding else None
        
        if dup_id:
            cursor.execute(
                "UPDATE memories SET timestamp = ?, last_validated = ?, embedding = ? WHERE id = ?",
                (timestamp, timestamp, embedding_str, dup_id)
            )
            msg = f"Session summary already exists. Updated timestamp for memory ID {dup_id}."
        else:
            cursor.execute(
                "INSERT INTO memories (project_id, type, content, timestamp, last_validated, embedding) VALUES (?, ?, ?, ?, ?, ?)",
                (project_id, "session_summary", summary, timestamp, timestamp, embedding_str)
            )
            msg = f"Successfully stored session summary. Memory ID: {cursor.lastrowid}"
            
        conn.commit()
        conn.close()
        return msg
    except Exception as e:
        return f"Error writing session summary: {str(e)}"

@mcp.tool()
def mem_write_decision(decision: str, reasoning: str, alternatives: str, project_id: str) -> str:
    """
    Store a design or architectural decision with the underlying reasoning.
    - decision: The decision that was made
    - reasoning: Rationale for making this choice
    - alternatives: Alternatives considered and why they were rejected
    - project_id: Unique identifier for the project
    """
    try:
        combined_text = f"Decision: {decision}\nReasoning: {reasoning}\nAlternatives: {alternatives}"
        embedding = get_api_embedding(combined_text)
        dup_id = find_duplicate(project_id, "decision", decision, embedding)
        conn = get_db_connection()
        cursor = conn.cursor()
        timestamp = datetime.datetime.now().isoformat()
        embedding_str = json.dumps(embedding) if embedding else None
        
        if dup_id:
            cursor.execute(
                "UPDATE memories SET timestamp = ?, last_validated = ?, reasoning = ?, alternatives = ?, embedding = ? WHERE id = ?",
                (timestamp, timestamp, reasoning, alternatives, embedding_str, dup_id)
            )
            msg = f"Decision already exists. Updated details for memory ID {dup_id}."
        else:
            cursor.execute(
                "INSERT INTO memories (project_id, type, content, reasoning, alternatives, timestamp, last_validated, embedding) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, "decision", decision, reasoning, alternatives, timestamp, timestamp, embedding_str)
            )
            msg = f"Successfully stored decision. Memory ID: {cursor.lastrowid}"
            
        conn.commit()
        conn.close()
        return msg
    except Exception as e:
        return f"Error writing decision: {str(e)}"

@mcp.tool()
def mem_log_mistake(issue: str, root_cause: str, fix: str, project_id: str) -> str:
    """
    Log a mistake, failed approach, or bug along with the root cause and resolution.
    - issue: Description of the mistake/issue
    - root_cause: Why it happened
    - fix: How it was resolved or should be avoided in the future
    - project_id: Unique identifier for the project
    """
    try:
        combined_text = f"Mistake: {issue}\nRoot Cause: {root_cause}\nFix: {fix}"
        embedding = get_api_embedding(combined_text)
        dup_id = find_duplicate(project_id, "mistake", issue, embedding)
        conn = get_db_connection()
        cursor = conn.cursor()
        timestamp = datetime.datetime.now().isoformat()
        embedding_str = json.dumps(embedding) if embedding else None
        
        if dup_id:
            cursor.execute(
                "UPDATE memories SET timestamp = ?, last_validated = ?, root_cause = ?, fix = ?, embedding = ? WHERE id = ?",
                (timestamp, timestamp, root_cause, fix, embedding_str, dup_id)
            )
            msg = f"Mistake log already exists. Updated root cause and fix for memory ID {dup_id}."
        else:
            cursor.execute(
                "INSERT INTO memories (project_id, type, content, root_cause, fix, timestamp, last_validated, embedding) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, "mistake", issue, root_cause, fix, timestamp, timestamp, embedding_str)
            )
            msg = f"Successfully stored mistake log. Memory ID: {cursor.lastrowid}"
            
        conn.commit()
        conn.close()
        return msg
    except Exception as e:
        return f"Error logging mistake: {str(e)}"

@mcp.tool()
def mem_validate(memory_id: int) -> str:
    """
    Mark a specific memory as validated/current, resetting its staleness decay.
    - memory_id: The database ID of the memory to validate
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        timestamp = datetime.datetime.now().isoformat()
        cursor.execute(
            "UPDATE memories SET last_validated = ? WHERE id = ?",
            (timestamp, memory_id)
        )
        conn.commit()
        conn.close()
        return f"Successfully validated memory ID {memory_id}."
    except Exception as e:
        return f"Error validating memory: {str(e)}"

@mcp.tool()
def mem_search(query: str, project_id: str) -> str:
    """
    Search memories semantically using embeddings or TF-IDF.
    - query: Search string
    - project_id: Unique identifier for the project
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM memories WHERE project_id = ?", (project_id,))
        rows = cursor.fetchall()
        conn.close()
        
        if not rows:
            return f"No memories found for project_id: '{project_id}'"
            
        memories = []
        for r in rows:
            last_val_str = r['last_validated'] if 'last_validated' in r.keys() else None
            memories.append({
                'id': r['id'],
                'type': r['type'],
                'content': r['content'],
                'tags': r['tags'],
                'reasoning': r['reasoning'],
                'alternatives': r['alternatives'],
                'issue': r['issue'],
                'root_cause': r['root_cause'],
                'fix': r['fix'],
                'confidence': r['confidence'],
                'timestamp': r['timestamp'],
                'last_validated': last_val_str,
                'embedding': json.loads(r['embedding']) if r['embedding'] else None
            })
            
        # Try semantic search using API embedding if key available
        query_embedding = get_api_embedding(query)
        if query_embedding:
            # Rank using cosine similarity on API embeddings
            ranked = []
            for mem in memories:
                if mem['embedding'] and len(mem['embedding']) == len(query_embedding):
                    # compute similarity
                    v1, v2 = query_embedding, mem['embedding']
                    dot = sum(a*b for a, b in zip(v1, v2))
                    mag1 = math.sqrt(sum(a*a for a in v1))
                    mag2 = math.sqrt(sum(b*b for b in v2))
                    sim = dot / (mag1 * mag2) if mag1 > 0 and mag2 > 0 else 0.0
                else:
                    sim = 0.0
                ranked.append({**mem, 'similarity': round(sim, 4)})
            ranked.sort(key=lambda x: x['similarity'], reverse=True)
        else:
            # Fallback to local TF-IDF search
            ranked = run_tfidf_search(query, memories)
            
        # Format results nicely
        output = [f"--- Search Results for '{query}' (Project: {project_id}) ---"]
        for item in ranked[:5]: # Return top 5
            score_type = "Embedding Sim" if query_embedding else "TF-IDF Sim"
            staleness = calculate_staleness(item['timestamp'], item['last_validated'])
            staleness_str = f" | Status: {staleness['status']} (validated {staleness['days_since_validation']} days ago)"
            header = f"[{item['type'].upper()}] (ID: {item['id']}) - Score: {item['similarity']} ({score_type}) - Time: {item['timestamp']}{staleness_str}"
            details = [header, f"Content: {item['content']}"]
            if item['tags']:
                details.append(f"Tags: {item['tags']}")
            if item['type'] == 'decision':
                details.append(f"Reasoning: {item['reasoning']}")
                details.append(f"Alternatives: {item['alternatives']}")
            elif item['type'] == 'mistake':
                details.append(f"Root Cause: {item['root_cause']}")
                details.append(f"Fix: {item['fix']}")
            output.append("\n".join(details))
            
        return "\n\n".join(output)
    except Exception as e:
        return f"Error during memory search: {str(e)}"

@mcp.tool()
def mem_get_recent(project_id: str) -> str:
    """
    Retrieve the most recent memories for a project.
    - project_id: Unique identifier for the project
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM memories WHERE project_id = ? ORDER BY timestamp DESC LIMIT 10",
            (project_id,)
        )
        rows = cursor.fetchall()
        conn.close()
        
        if not rows:
            return f"No memories found for project_id: '{project_id}'"
            
        output = [f"--- Recent Memories (Project: {project_id}) ---"]
        for r in rows:
            last_val_str = r['last_validated'] if 'last_validated' in r.keys() else None
            staleness = calculate_staleness(r['timestamp'], last_val_str)
            staleness_str = f" | Status: {staleness['status']} (validated {staleness['days_since_validation']} days ago)"
            header = f"[{r['type'].upper()}] (ID: {r['id']}) - Time: {r['timestamp']}{staleness_str}"
            details = [header, f"Content: {r['content']}"]
            if r['tags']:
                details.append(f"Tags: {r['tags']}")
            if r['type'] == 'decision':
                details.append(f"Reasoning: {r['reasoning']}")
            elif r['type'] == 'mistake':
                details.append(f"Root Cause: {r['root_cause']}")
            output.append("\n".join(details))
            
        return "\n\n".join(output)
    except Exception as e:
        return f"Error retrieving recent memories: {str(e)}"

@mcp.tool()
def mem_get_by_type(type: str, project_id: str) -> str:
    """
    Retrieve memories filtered by memory type and project.
    - type: The memory type (observation, session_summary, decision, mistake, discovery_note)
    - project_id: Unique identifier for the project
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM memories WHERE project_id = ? AND type = ? ORDER BY timestamp DESC",
            (project_id, type)
        )
        rows = cursor.fetchall()
        conn.close()
        
        if not rows:
            return f"No memories of type '{type}' found for project_id: '{project_id}'"
            
        output = [f"--- Memories of type '{type.upper()}' (Project: {project_id}) ---"]
        for r in rows:
            header = f"(ID: {r['id']}) - Time: {r['timestamp']}"
            details = [header, f"Content: {r['content']}"]
            if r['tags']:
                details.append(f"Tags: {r['tags']}")
            if type == 'decision':
                details.append(f"Reasoning: {r['reasoning']}")
                details.append(f"Alternatives: {r['alternatives']}")
            elif type == 'mistake':
                details.append(f"Root Cause: {r['root_cause']}")
                details.append(f"Fix: {r['fix']}")
            output.append("\n".join(details))
            
        return "\n\n".join(output)
    except Exception as e:
        return f"Error retrieving memories by type: {str(e)}"

@mcp.tool()
def mem_prune(project_id: str, max_days: int = 90, max_confidence: float = 1.0, dry_run: bool = True) -> str:
    """
    Find and delete old, low-confidence memories that have not been validated recently.
    - project_id: Unique identifier for the project
    - max_days: Find memories where last_validated (or timestamp) is older than this number of days
    - max_confidence: Find memories with confidence score less than or equal to this (default 1.0)
    - dry_run: If True, only count matching entries. If False, execute deletion.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Calculate the threshold timestamp
        threshold_date = datetime.datetime.now() - datetime.timedelta(days=max_days)
        threshold_iso = threshold_date.isoformat()
        
        # Fetch matching records
        cursor.execute("""
            SELECT id, type, content, confidence, COALESCE(last_validated, timestamp) as val_time
            FROM memories 
            WHERE project_id = ? 
              AND confidence <= ? 
              AND val_time < ?
        """, (project_id, max_confidence, threshold_iso))
        
        rows = cursor.fetchall()
        count = len(rows)
        
        if count == 0:
            conn.close()
            return f"No memories found matching pruning criteria (older than {max_days} days and confidence <= {max_confidence})."
            
        if dry_run:
            details = [f"Dry Run: Found {count} memories eligible for pruning:"]
            for r in rows:
                details.append(f"  - ID: {r[0]} | Type: {r[1]} | Confidence: {r[3]} | Last Validated: {r[4][:10]} | Content: {r[2][:50]}...")
            conn.close()
            return "\n".join(details)
            
        # Execute deletion
        ids_to_delete = [r[0] for r in rows]
        placeholders = ','.join('?' for _ in ids_to_delete)
        cursor.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", ids_to_delete)
        conn.commit()
        conn.close()
        
        return f"Successfully pruned (deleted) {count} memories from project '{project_id}'."
    except Exception as e:
        return f"Error during memory pruning: {str(e)}"

if __name__ == "__main__":
    import sys
    # Initialize DB on start
    init_db()
    # Run server
    mcp.run()
