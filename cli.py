import os
import sys
import json
import argparse
import sqlite3
import yaml
from dotenv import load_dotenv

# Load env variables
load_dotenv()

DEFAULT_DB_PATH = os.getenv("DB_PATH", "./mcp_memory.db")
DEFAULT_YAML_PATH = "./ai-memory.yaml"

def export_db(db_path: str, yaml_path: str):
    """Exports SQLite memories to a human-readable YAML file."""
    if not os.path.exists(db_path):
        print(f"Error: Database file does not exist at '{db_path}'. Make sure it exists or initialize it first.")
        return False
        
    print(f"Reading from database: {db_path}...")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    # Check if table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='memories'")
    if not cursor.fetchone():
        print("Error: 'memories' table not found in database. Nothing to export.")
        conn.close()
        return False
        
    cursor.execute("SELECT * FROM memories")
    rows = cursor.fetchall()
    conn.close()
    
    memories = []
    for r in rows:
        # Load embedding JSON to Python list
        embedding_val = None
        if r['embedding']:
            try:
                embedding_val = json.loads(r['embedding'])
            except Exception:
                pass
                
        last_val_str = r['last_validated'] if 'last_validated' in r.keys() else r['timestamp']
        memories.append({
            'project_id': r['project_id'],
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
            'embedding': embedding_val
        })
        
    data = {
        'version': 1,
        'memories': memories
    }
    
    print(f"Writing {len(memories)} memories to: {yaml_path}...")
    with open(yaml_path, 'w', encoding='utf-8') as f:
        yaml.dump(data, f, sort_keys=False, default_flow_style=None)
        
    print("Export completed successfully!")
    return True

def import_db(db_path: str, yaml_path: str, merge: bool):
    """Imports memories from a YAML file to the SQLite database."""
    if not os.path.exists(yaml_path):
        print(f"Error: YAML file does not exist at '{yaml_path}'")
        return False
        
    print(f"Reading from YAML file: {yaml_path}...")
    with open(yaml_path, 'r', encoding='utf-8') as f:
        try:
            data = yaml.safe_load(f)
        except Exception as e:
            print(f"Error: Failed to parse YAML file. Details: {e}")
            return False
            
    if not data or 'memories' not in data:
        print("Error: Invalid YAML format. Missing 'memories' list.")
        return False
        
    memories = data['memories']
    print(f"Found {len(memories)} memories in YAML file.")
    
    # Import memory server utilities dynamically to reuse deduplication
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    from mcp_servers.memory_server import init_db, find_duplicate
    
    # Initialize DB (creates table if not exists)
    init_db()
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    if not merge:
        print("Mode: Rebuild (clearing existing memories)...")
        cursor.execute("DELETE FROM memories")
        conn.commit()
        
    inserted_count = 0
    updated_count = 0
    
    for m in memories:
        project_id = m.get('project_id', '')
        type_ = m.get('type', '')
        content = m.get('content', '')
        tags = m.get('tags')
        reasoning = m.get('reasoning')
        alternatives = m.get('alternatives')
        issue = m.get('issue')
        root_cause = m.get('root_cause')
        fix = m.get('fix')
        confidence = m.get('confidence', 1.0)
        timestamp = m.get('timestamp', '')
        last_validated = m.get('last_validated', timestamp)
        
        embedding = m.get('embedding')
        embedding_str = json.dumps(embedding) if embedding else None
        
        if merge:
            # Check for duplicates using semantic/exact match
            dup_id = find_duplicate(project_id, type_, content, embedding)
            if dup_id:
                # Update existing row
                cursor.execute("""
                    UPDATE memories SET 
                        timestamp = ?, last_validated = ?, tags = ?, reasoning = ?, alternatives = ?,
                        issue = ?, root_cause = ?, fix = ?, embedding = ?, confidence = confidence + 0.1
                    WHERE id = ?
                """, (timestamp, last_validated, tags, reasoning, alternatives, issue, root_cause, fix, embedding_str, dup_id))
                updated_count += 1
                continue
                
        # Insert row
        cursor.execute("""
            INSERT INTO memories (
                project_id, type, content, tags, reasoning, alternatives, 
                issue, root_cause, fix, confidence, timestamp, last_validated, embedding
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (project_id, type_, content, tags, reasoning, alternatives,
              issue, root_cause, fix, confidence, timestamp, last_validated, embedding_str))
        inserted_count += 1
        
    conn.commit()
    conn.close()
    
    if merge:
        print(f"Import completed: Merged {inserted_count} new entries, updated {updated_count} existing entries.")
    else:
        print(f"Import completed: Restored {inserted_count} entries cleanly.")
    return True

def prune_db(db_path: str, project_id: str, days: int, confidence: float, execute: bool):
    """Finds and deletes low-confidence, stale memories."""
    if not os.path.exists(db_path):
        print(f"Error: Database file does not exist at '{db_path}'")
        return False
        
    # Get distinct project IDs if not specified
    projects = []
    if not project_id:
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT project_id FROM memories")
            projects = [row[0] for row in cursor.fetchall()]
            conn.close()
        except Exception:
            pass
        if not projects:
            projects = ["MCP Proj"] # Default fallback
    else:
        projects = [project_id]
        
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    from mcp_servers.memory_server import mem_prune
    
    dry_run = not execute
    for pid in projects:
        print(f"Running prune check for project workspace '{pid}'...")
        res = mem_prune(pid, max_days=days, max_confidence=confidence, dry_run=dry_run)
        print(res)
        
    return True

def main():
    parser = argparse.ArgumentParser(description="MCP Codebase Memory Database CLI Tool")
    subparsers = parser.add_subparsers(dest="command", required=True, help="Command to run")
    
    # Export Parser
    export_parser = subparsers.add_parser("export", help="Export SQLite memories to a YAML file")
    export_parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Path to local SQLite DB")
    export_parser.add_argument("--output", default=DEFAULT_YAML_PATH, help="Path to output YAML file")
    
    # Import Parser
    import_parser = subparsers.add_parser("import", help="Import YAML memories into SQLite DB")
    import_parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Path to local SQLite DB")
    import_parser.add_argument("--input", default=DEFAULT_YAML_PATH, help="Path to input YAML file")
    import_parser.add_argument("--merge", action="store_true", help="Merge with existing database instead of rebuilding")
    
    # Prune Parser
    prune_parser = subparsers.add_parser("prune", help="Prune (delete) old, low-confidence memories")
    prune_parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Path to local SQLite DB")
    prune_parser.add_argument("--project", default=None, help="Project ID to prune (defaults to all)")
    prune_parser.add_argument("--days", type=int, default=90, help="Prune memories older than this number of days (default: 90)")
    prune_parser.add_argument("--confidence", type=float, default=1.0, help="Prune memories with confidence <= this value (default: 1.0)")
    prune_parser.add_argument("--execute", action="store_true", help="Execute the deletion instead of a dry run")
    
    args = parser.parse_args()
    
    # Force DB_PATH env variable so memory_server imports use the parameter passed
    os.environ["DB_PATH"] = args.db
    
    if args.command == "export":
        success = export_db(args.db, args.output)
        sys.exit(0 if success else 1)
    elif args.command == "import":
        success = import_db(args.db, args.input, args.merge)
        sys.exit(0 if success else 1)
    elif args.command == "prune":
        success = prune_db(args.db, args.project, args.days, args.confidence, args.execute)
        sys.exit(0 if success else 1)

if __name__ == "__main__":
    main()
