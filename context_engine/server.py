import os
import sys
import json
import sqlite3
import webbrowser
import threading
import time
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional, List, Dict, Any

from dotenv import load_dotenv

# Load variables
load_dotenv()

# Add root directory to python path for local imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from context_engine.engine import retrieve_context, optimize_context, generate_response, estimate_tokens
from mcp_servers.memory_server import DB_PATH, get_api_embedding, find_duplicate, init_db, calculate_staleness
from mcp_servers.discovery_server import init_discovery_db

# Initialize database schemas
init_db()
init_discovery_db()

app = FastAPI(title="my-agent-mem Context Engine & Dashboard Backend")

# Enable CORS for frontend dashboard communication
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# --- REQUEST SCHEMAS ---

class MemoryCreate(BaseModel):
    project_id: str
    type: str
    content: str
    tags: Optional[str] = None
    reasoning: Optional[str] = None
    alternatives: Optional[str] = None
    issue: Optional[str] = None
    root_cause: Optional[str] = None
    fix: Optional[str] = None

class QueryRequest(BaseModel):
    query: str
    project_id: str
    max_tokens: Optional[int] = 3000

class DiscoverRequest(BaseModel):
    path: str

# --- BACKEND ENDPOINTS ---

@app.get("/api/projects")
def get_projects():
    """Lists all active projects tracked in the memory or discovery cache."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Merge projects from memories and discovery_cache
        cursor.execute("SELECT DISTINCT project_id FROM memories")
        mem_projects = [r["project_id"] for r in cursor.fetchall()]
        
        cursor.execute("SELECT DISTINCT project_id FROM discovery_cache")
        disc_projects = [r["project_id"] for r in cursor.fetchall()]
        
        conn.close()
        
        all_projects = list(set(mem_projects + disc_projects))
        # Default fallback if empty
        if not all_projects:
            all_projects = ["my-agent-mem-default"]
            
        return {"projects": sorted(all_projects)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/stats")
def get_stats(project_id: str):
    """Calculates dashboard statistics for the specified project."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 1. Total memories
        cursor.execute("SELECT COUNT(*) FROM memories WHERE project_id = ?", (project_id,))
        total_count = cursor.fetchone()[0]
        
        # 2. Type distribution
        cursor.execute(
            "SELECT type, COUNT(*) as count FROM memories WHERE project_id = ? GROUP BY type",
            (project_id,)
        )
        distribution = {r["type"]: r["count"] for r in cursor.fetchall()}
        
        # Ensure all types exist in response
        all_types = ["observation", "session_summary", "decision", "mistake", "discovery_note"]
        type_breakdown = {t: distribution.get(t, 0) for t in all_types}
        
        # 3. Codebase metrics from discovery cache
        cursor.execute("SELECT metadata, last_scanned FROM discovery_cache WHERE project_id = ?", (project_id,))
        disc_row = cursor.fetchone()
        
        discovery_summary = None
        last_scanned = None
        if disc_row:
            metadata = json.loads(disc_row["metadata"])
            discovery_summary = metadata.get("summary")
            last_scanned = disc_row["last_scanned"]
            
        # 4. Memory Growth Over Time
        cursor.execute(
            "SELECT substr(timestamp, 1, 10) as date, COUNT(*) as count "
            "FROM memories WHERE project_id = ? GROUP BY date ORDER BY date ASC",
            (project_id,)
        )
        growth_rows = cursor.fetchall()
        growth_data = [{"date": r["date"], "count": r["count"]} for r in growth_rows]
        
        # 5. Token metrics (estimations of total context saved)
        # Assuming each optimized retrieval saves an average of 1500 tokens
        # We can fetch the count of memories to derive knowledge savings.
        tokens_saved = total_count * 1250 # mock metric for "knowledge reuse"
        
        conn.close()
        
        return {
            "project_id": project_id,
            "total_memories": total_count,
            "type_breakdown": type_breakdown,
            "discovery_summary": discovery_summary,
            "last_scanned": last_scanned,
            "growth": growth_data,
            "tokens_saved_estimate": tokens_saved,
            "tokens_used_estimate": total_count * 250
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/memories")
def list_memories(project_id: str, type: Optional[str] = None):
    """Lists memories for a project, optionally filtered by type."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        if type:
            cursor.execute(
                "SELECT * FROM memories WHERE project_id = ? AND type = ? ORDER BY timestamp DESC",
                (project_id, type)
            )
        else:
            cursor.execute(
                "SELECT * FROM memories WHERE project_id = ? ORDER BY timestamp DESC",
                (project_id,)
            )
            
        rows = cursor.fetchall()
        conn.close()
        
        memories = []
        for r in rows:
            last_val_str = r["last_validated"] if "last_validated" in r.keys() else None
            staleness = calculate_staleness(r["timestamp"], last_val_str)
            memories.append({
                "id": r["id"],
                "project_id": r["project_id"],
                "type": r["type"],
                "content": r["content"],
                "tags": r["tags"],
                "reasoning": r["reasoning"],
                "alternatives": r["alternatives"],
                "issue": r["issue"],
                "root_cause": r["root_cause"],
                "fix": r["fix"],
                "confidence": r["confidence"],
                "timestamp": r["timestamp"],
                "last_validated": last_val_str or r["timestamp"],
                "days_since_validation": staleness["days_since_validation"],
                "status": staleness["status"]
            })
        return memories
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/memories")
def create_memory(data: MemoryCreate):
    """Creates a new memory card, automatically generating embeddings if configured."""
    try:
        import datetime
        timestamp = datetime.datetime.now().isoformat()
        
        # Compile text for embedding
        embed_content = data.content
        if data.type == "decision":
            embed_content = f"Decision: {data.content}\nReasoning: {data.reasoning}\nAlternatives: {data.alternatives}"
        elif data.type == "mistake":
            embed_content = f"Mistake: {data.content}\nRoot Cause: {data.root_cause}\nFix: {data.fix}"
            
        embedding = get_api_embedding(embed_content)
        embedding_str = json.dumps(embedding) if embedding else None
        
        dup_id = find_duplicate(data.project_id, data.type, data.content, embedding)
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        if dup_id:
            # Update existing
            cursor.execute("""
                UPDATE memories SET 
                    timestamp = ?, tags = ?, reasoning = ?, alternatives = ?, 
                    issue = ?, root_cause = ?, fix = ?, embedding = ?, confidence = confidence + 0.1 
                WHERE id = ?
            """, (timestamp, data.tags, data.reasoning, data.alternatives, 
                  data.issue, data.root_cause, data.fix, embedding_str, dup_id))
            mem_id = dup_id
            action = "updated"
        else:
            # Insert new
            cursor.execute("""
                INSERT INTO memories (
                    project_id, type, content, tags, reasoning, alternatives, 
                    issue, root_cause, fix, timestamp, embedding
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (data.project_id, data.type, data.content, data.tags, data.reasoning, data.alternatives,
                  data.issue, data.root_cause, data.fix, timestamp, embedding_str))
            mem_id = cursor.lastrowid
            action = "created"
            
        conn.commit()
        conn.close()
        
        return {"status": "success", "id": mem_id, "action": action}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: int):
    """Removes a specific memory card."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        conn.commit()
        conn.close()
        return {"status": "success", "message": f"Memory {memory_id} deleted."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/query")
def run_query_flow(req: QueryRequest):
    """Executes the contextual query flow: Retrieval -> Optimization -> LLM Generation."""
    try:
        raw_ctx = retrieve_context(req.query, req.project_id)
        opt_ctx = optimize_context(raw_ctx, req.max_tokens)
        result = generate_response(req.query, opt_ctx)
        return {
            "query": req.query,
            "optimized_context": opt_ctx,
            "response": result["response"],
            "provider": result["provider"],
            "confidence": result["confidence"],
            "stats": result["context_stats"]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/discover")
def run_discovery(req: DiscoverRequest):
    """Scans codebase directory, runs parser extraction, caches metadata, and saves memory card."""
    try:
        root_path = os.path.abspath(req.path)
        if not os.path.exists(root_path):
            raise HTTPException(status_code=400, detail=f"Path '{root_path}' does not exist.")
            
        project_id = os.path.basename(root_path)
        from mcp_servers.discovery_server import scan_repository, save_project_to_cache
        
        # Scan files
        metadata = scan_repository(root_path)
        save_project_to_cache(project_id, metadata)
        
        # Save a summary observation card
        conn = get_db_connection()
        cursor = conn.cursor()
        
        summary = metadata["summary"]
        content = (
            f"Scanned codebase workspace. "
            f"Total files: {summary['total_files']} ({summary['python_files']} Python, {summary['js_ts_files']} JS/TS). "
            f"API Endpoints: {summary['endpoints_count']}, DB Queries: {summary['db_queries_count']}, TODOs/Technical Debt: {summary['todos_count']}."
        )
        
        cursor.execute(
            "SELECT id FROM memories WHERE project_id = ? AND type = ?",
            (project_id, "discovery_note")
        )
        row = cursor.fetchone()
        
        import datetime
        timestamp = datetime.datetime.now().isoformat()
        if row:
            cursor.execute(
                "UPDATE memories SET timestamp = ?, content = ? WHERE id = ?",
                (timestamp, content, row["id"])
            )
        else:
            cursor.execute(
                "INSERT INTO memories (project_id, type, content, timestamp) VALUES (?, ?, ?, ?)",
                (project_id, "discovery_note", content, timestamp)
            )
            
        conn.commit()
        conn.close()
        
        return {
            "status": "success",
            "project_id": project_id,
            "summary": summary
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/memories/{memory_id}/validate")
def validate_memory(memory_id: int):
    """Mark a specific memory as validated, resetting its staleness decay."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Check if memory exists
        cursor.execute("SELECT id FROM memories WHERE id = ?", (memory_id,))
        if not cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=404, detail=f"Memory ID {memory_id} not found.")
            
        import datetime
        timestamp = datetime.datetime.now().isoformat()
        cursor.execute(
            "UPDATE memories SET last_validated = ? WHERE id = ?",
            (timestamp, memory_id)
        )
        conn.commit()
        conn.close()
        
        return {"status": "success", "message": f"Memory {memory_id} validated successfully.", "last_validated": timestamp}
    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# --- STATIC FILES FOR DASHBOARD ---

# Attempt to mount production dashboard build if it exists
dashboard_dist = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "dist"))
if os.path.exists(dashboard_dist):
    app.mount("/", StaticFiles(directory=dashboard_dist, html=True), name="dashboard")

# --- AUTO LAUNCH CONFIG ---

def launch_browser():
    """Waits for server to start, then opens the dashboard browser window."""
    time.sleep(2)
    url = "http://127.0.0.1:8000"
    # Fallback to dev server if production static build doesn't exist
    if not os.path.exists(dashboard_dist):
        url = "http://localhost:5173"
    print(f"\n[AUTO-LAUNCH] Opening dashboard in browser: {url}\n")
    webbrowser.open(url)

if __name__ == "__main__":
    import uvicorn
    
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "127.0.0.1")
    auto_launch = os.getenv("DASHBOARD_AUTO_LAUNCH", "true").lower() == "true"
    
    if auto_launch:
        threading.Thread(target=launch_browser, daemon=True).start()
        
    uvicorn.run("server:app", host=host, port=port, reload=True)
