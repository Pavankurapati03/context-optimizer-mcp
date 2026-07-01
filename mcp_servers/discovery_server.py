import os
import re
import ast
import json
import sqlite3
import datetime
from typing import List, Dict, Any, Optional, Set
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

from mcp.server.fastmcp import FastMCP

# Initialize FastMCP Server
mcp = FastMCP("module-discovery")

# Database Path (for caching)
DB_PATH = os.getenv("DB_PATH", "./mcp_memory.db")

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_discovery_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS discovery_cache (
        project_id TEXT PRIMARY KEY,
        metadata TEXT NOT NULL,
        last_scanned TEXT NOT NULL
    )
    """)
    conn.commit()
    conn.close()

# Initialize Discovery Table
init_discovery_db()

# --- FILE PARSERS ---

def analyze_python_file(content: str) -> Dict[str, Any]:
    try:
        tree = ast.parse(content)
    except Exception as e:
        return {"error": f"AST parse error: {str(e)}"}
        
    imports = []
    classes = []
    functions = []
    db_queries = []
    todos = []
    validations = []

    lines = content.splitlines()
    for idx, line in enumerate(lines):
        line_num = idx + 1
        if "todo" in line.lower() or "fixme" in line.lower():
            todos.append({"line": line_num, "text": line.strip()})
        if any(kw in line.lower() for kw in ["select ", "insert ", "update ", "delete ", "execute("]):
            db_queries.append({"line": line_num, "text": line.strip()})
        if any(kw in line.lower() for kw in ["validate", "schema", "permission", "authenticate", "authorize", "login_required"]):
            validations.append({"line": line_num, "text": line.strip()})

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                imports.append(name.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for name in node.names:
                imports.append(f"{module}.{name.name}")
        elif isinstance(node, ast.ClassDef):
            classes.append({
                "name": node.name,
                "methods": [n.name for n in node.body if isinstance(n, ast.FunctionDef)],
                "line": node.lineno
            })
        elif isinstance(node, ast.FunctionDef):
            functions.append({
                "name": node.name,
                "args": [arg.arg for arg in node.args.args],
                "line": node.lineno
            })
            
    return {
        "imports": imports,
        "classes": classes,
        "functions": functions,
        "db_queries": db_queries,
        "validations": validations,
        "todos": todos
    }

def analyze_js_ts_file(content: str) -> Dict[str, Any]:
    imports = []
    exports = []
    functions = []
    classes = []
    endpoints = []
    db_queries = []
    todos = []
    validations = []

    lines = content.splitlines()
    
    # Regex matches
    import_regex = re.compile(r'(?:import\s+(?:.*?\s+from\s+)?[\'"]([^\'"]+)[\'"])|(?:require\([\'"]([^\'"]+)[\'"]\))')
    export_regex = re.compile(r'export\s+(?:default\s+)?(?:const|class|function|let|var)?\s*([a-zA-Z0-9_$]+)')
    func_regex = re.compile(r'(?:function\s+([a-zA-Z0-9_$]+)\s*\()|(?:const|let|var)\s+([a-zA-Z0-9_$]+)\s*=\s*(?:\([^)]*\)|[a-zA-Z0-9_$]+)\s*=>')
    class_regex = re.compile(r'class\s+([a-zA-Z0-9_$]+)')
    
    # Express endpoint pattern e.g. app.get('/route', ...), router.post(...)
    endpoint_regex = re.compile(r'(?:app|router|server)\.(get|post|put|delete|patch|options|use)\s*\(\s*[\'"]([^\'"]+)[\'"]')
    
    for idx, line in enumerate(lines):
        line_num = idx + 1
        
        # Imports
        imp_match = import_regex.search(line)
        if imp_match:
            imp = imp_match.group(1) or imp_match.group(2)
            if imp:
                imports.append(imp)
                
        # Exports
        exp_match = export_regex.search(line)
        if exp_match:
            exports.append(exp_match.group(1))
            
        # Functions
        func_match = func_regex.search(line)
        if func_match:
            func = func_match.group(1) or func_match.group(2)
            if func:
                functions.append({"name": func, "line": line_num})
                
        # Classes
        class_match = class_regex.search(line)
        if class_match:
            classes.append({"name": class_match.group(1), "line": line_num})
            
        # Endpoints
        end_match = endpoint_regex.search(line)
        if end_match:
            endpoints.append({
                "method": end_match.group(1).upper(),
                "path": end_match.group(2),
                "line": line_num
            })
            
        # DB queries (SQL keywords or ORM queries)
        if any(kw in line.lower() for kw in ["select ", "insert ", "update ", "delete ", "findone", "findmany", "prisma.", "db.query"]):
            db_queries.append({"line": line_num, "text": line.strip()})
            
        # Validations and permission checks
        if any(kw in line.lower() for kw in ["validate", "joi", "yup", "zod", "isauthenticated", "isadmin", "checkpermission", "jwt.verify", "req.user"]):
            validations.append({"line": line_num, "text": line.strip()})
            
        # TODOs
        if "todo" in line.lower() or "fixme" in line.lower():
            todos.append({"line": line_num, "text": line.strip()})
            
    return {
        "imports": imports,
        "exports": exports,
        "functions": functions,
        "classes": classes,
        "endpoints": endpoints,
        "db_queries": db_queries,
        "validations": validations,
        "todos": todos
    }

def analyze_sqlite_db(db_path: str) -> Dict[str, Any]:
    """Inspects a SQLite database structure safely in READ-ONLY mode."""
    try:
        # Strict read-only mode using sqlite3 URI parameter
        db_uri = f"file:{db_path}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        cursor = conn.cursor()
        
        # Get all table names
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall() if not row[0].startswith("sqlite_")]
        
        db_schema = {}
        for table in tables:
            cursor.execute(f"PRAGMA table_info({table})")
            columns = []
            for col in cursor.fetchall():
                columns.append({
                    "cid": col[0],
                    "name": col[1],
                    "type": col[2],
                    "notnull": col[3],
                    "dflt_value": col[4],
                    "pk": col[5]
                })
            db_schema[table] = columns
            
        conn.close()
        return {"tables": db_schema}
    except Exception as e:
        return {"error": f"Failed to scan SQLite DB: {str(e)}"}

# --- DIRECTORY TRAVERSAL ---

def scan_repository(root_path: str) -> Dict[str, Any]:
    project_metadata = {
        "root_path": root_path,
        "files": {},
        "summary": {
            "total_files": 0,
            "python_files": 0,
            "js_ts_files": 0,
            "sqlite_dbs": 0,
            "todos_count": 0,
            "endpoints_count": 0,
            "db_queries_count": 0
        }
    }
    
    exclude_dirs = {
        "node_modules", ".git", "venv", "env", "__pycache__", 
        "dist", "build", ".next", ".gemini", "artifacts", "brain"
    }
    exclude_files = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml"}
    
    for root, dirs, files in os.walk(root_path):
        # Exclude directories in-place
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        
        for file in files:
            if file in exclude_files:
                continue
                
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, root_path).replace("\\", "/")
            
            ext = os.path.splitext(file)[1].lower()
            analysis = None
            
            try:
                if ext == ".py":
                    with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                        analysis = analyze_python_file(f.read())
                    project_metadata["summary"]["python_files"] += 1
                elif ext in [".js", ".jsx", ".ts", ".tsx"]:
                    with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                        analysis = analyze_js_ts_file(f.read())
                    project_metadata["summary"]["js_ts_files"] += 1
                elif ext in [".db", ".sqlite", ".sqlite3"]:
                    analysis = analyze_sqlite_db(full_path)
                    project_metadata["summary"]["sqlite_dbs"] += 1
            except Exception as e:
                analysis = {"error": f"Read error: {str(e)}"}
                
            if analysis:
                project_metadata["files"][rel_path] = analysis
                project_metadata["summary"]["total_files"] += 1
                
                # Accumulate counts
                project_metadata["summary"]["todos_count"] += len(analysis.get("todos", []))
                project_metadata["summary"]["endpoints_count"] += len(analysis.get("endpoints", []))
                project_metadata["summary"]["db_queries_count"] += len(analysis.get("db_queries", []))
                
    return project_metadata

# --- CACHE HELPERS ---

def load_cached_project(project_id: str) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT metadata FROM discovery_cache WHERE project_id = ?", (project_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        return json.loads(row["metadata"])
    return None

def save_project_to_cache(project_id: str, metadata: Dict[str, Any]):
    conn = get_db_connection()
    cursor = conn.cursor()
    timestamp = datetime.datetime.now().isoformat()
    cursor.execute(
        "INSERT OR REPLACE INTO discovery_cache (project_id, metadata, last_scanned) VALUES (?, ?, ?)",
        (project_id, json.dumps(metadata), timestamp)
    )
    conn.commit()
    conn.close()

# --- MCP TOOLS ---

@mcp.tool()
def discover_repo(root_path: str) -> str:
    """
    Scans a local repository directory, runs structural analysis, and caches metadata.
    - root_path: Absolute path to the repository root
    """
    # Normalize paths
    root_path = os.path.abspath(root_path)
    if not os.path.exists(root_path):
        return f"Error: Path '{root_path}' does not exist."
        
    project_id = os.path.basename(root_path)
    try:
        metadata = scan_repository(root_path)
        save_project_to_cache(project_id, metadata)
        
        summary = metadata["summary"]
        report = (
            f"Successfully scanned repository: {project_id}\n"
            f"Root Path: {root_path}\n"
            f"- Total files scanned: {summary['total_files']} "
            f"({summary['python_files']} Python, {summary['js_ts_files']} JS/TS)\n"
            f"- SQLite databases found: {summary['sqlite_dbs']}\n"
            f"- API Endpoints detected: {summary['endpoints_count']}\n"
            f"- DB Queries detected: {summary['db_queries_count']}\n"
            f"- TODOs/debt items: {summary['todos_count']}\n"
            f"Metadata cached in project database."
        )
        return report
    except Exception as e:
        return f"Error scanning repository: {str(e)}"

@mcp.tool()
def analyze_file(file_path: str) -> str:
    """
    Analyzes a single source file (Python or JS/TS) using AST or pattern scans.
    - file_path: Absolute path to the file
    """
    file_path = os.path.abspath(file_path)
    if not os.path.exists(file_path):
        return f"Error: File '{file_path}' does not exist."
        
    ext = os.path.splitext(file_path)[1].lower()
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
            
        if ext == ".py":
            analysis = analyze_python_file(content)
        elif ext in [".js", ".jsx", ".ts", ".tsx"]:
            analysis = analyze_js_ts_file(content)
        elif ext in [".db", ".sqlite", ".sqlite3"]:
            analysis = analyze_sqlite_db(file_path)
        else:
            return f"Unsupported file type '{ext}' for detailed analysis."
            
        return json.dumps(analysis, indent=2)
    except Exception as e:
        return f"Error analyzing file: {str(e)}"

@mcp.tool()
def extract_endpoints(root_path: str) -> str:
    """
    Extracts all API endpoints defined in the project.
    - root_path: Absolute path to the repository root
    """
    root_path = os.path.abspath(root_path)
    project_id = os.path.basename(root_path)
    
    metadata = load_cached_project(project_id) or scan_repository(root_path)
    
    endpoints = []
    for rel_path, analysis in metadata.get("files", {}).items():
        file_endpoints = analysis.get("endpoints", [])
        for ep in file_endpoints:
            endpoints.append({
                "file": rel_path,
                "method": ep["method"],
                "path": ep["path"],
                "line": ep["line"]
            })
            
    if not endpoints:
        return f"No API endpoints found in project '{project_id}'."
        
    output = [f"--- API Endpoints in '{project_id}' ---"]
    for ep in endpoints:
        output.append(f"{ep['method']} {ep['path']} ({ep['file']}:{ep['line']})")
        
    return "\n".join(output)

@mcp.tool()
def extract_dependencies(root_path: str) -> str:
    """
    Extracts third-party dependencies from standard package files (package.json or requirements.txt).
    - root_path: Absolute path to the repository root
    """
    root_path = os.path.abspath(root_path)
    package_json = os.path.join(root_path, "package.json")
    requirements_txt = os.path.join(root_path, "requirements.txt")
    
    output = []
    if os.path.exists(package_json):
        try:
            with open(package_json, "r", encoding="utf-8") as f:
                data = json.load(f)
            deps = data.get("dependencies", {})
            dev_deps = data.get("devDependencies", {})
            
            output.append("--- Node Dependencies (package.json) ---")
            if deps:
                output.append("Production:")
                for k, v in deps.items():
                    output.append(f"  - {k}: {v}")
            if dev_deps:
                output.append("Development:")
                for k, v in dev_deps.items():
                    output.append(f"  - {k}: {v}")
        except Exception as e:
            output.append(f"Error reading package.json: {str(e)}")
            
    if os.path.exists(requirements_txt):
        try:
            with open(requirements_txt, "r", encoding="utf-8") as f:
                lines = f.readlines()
            output.append("--- Python Dependencies (requirements.txt) ---")
            for line in lines:
                cleaned = line.strip()
                if cleaned and not cleaned.startswith("#"):
                    output.append(f"  - {cleaned}")
        except Exception as e:
            output.append(f"Error reading requirements.txt: {str(e)}")
            
    if not output:
        return f"No dependency configuration files found in '{root_path}'."
        
    return "\n".join(output)

@mcp.tool()
def trace_flow(entry_point: str) -> str:
    """
    Traces references and code flows starting from an entry point.
    - entry_point: Absolute or relative path to the starting code file
    """
    entry_point = os.path.abspath(entry_point)
    if not os.path.exists(entry_point):
        return f"Error: Entry point file '{entry_point}' does not exist."
        
    # Determine project root path by climbing directories until package.json/requirements.txt or git is found
    root_path = os.path.dirname(entry_point)
    while root_path and root_path != os.path.dirname(root_path):
        if any(os.path.exists(os.path.join(root_path, f)) for f in ["package.json", "requirements.txt", ".git"]):
            break
        root_path = os.path.dirname(root_path)
        
    project_id = os.path.basename(root_path)
    metadata = load_cached_project(project_id) or scan_repository(root_path)
    
    # Trace logic based on internal imports
    rel_entry = os.path.relpath(entry_point, root_path).replace("\\", "/")
    
    visited: Set[str] = set()
    flow_lines = []
    
    def dfs(current_file: str, depth: int = 0):
        if current_file in visited or depth > 4: # limit depth to prevent loops/clutter
            return
        visited.add(current_file)
        indent = "  " * depth
        
        file_analysis = metadata.get("files", {}).get(current_file, {})
        flow_lines.append(f"{indent}-> {current_file}")
        
        # Check imports in this file
        imports = file_analysis.get("imports", [])
        for imp in imports:
            # Try to resolve imports to internal files
            # For simplicity, search files whose relative paths end with or match the import string
            matched_file = None
            for p in metadata.get("files", {}).keys():
                base_name = os.path.splitext(os.path.basename(p))[0]
                # Match e.g. import './components/Login' with 'src/components/Login.jsx'
                if imp.endswith(base_name) or base_name == os.path.basename(imp):
                    matched_file = p
                    break
            
            if matched_file and matched_file not in visited:
                dfs(matched_file, depth + 1)
                
    dfs(rel_entry)
    
    output = [
        f"--- Flow Trace for '{os.path.basename(entry_point)}' ---",
        "Dependency Import Path:"
    ] + flow_lines
    
    # Detect Layer Type
    has_ui = any("react" in str(metadata.get("files", {}).get(f, {}).get("imports", [])).lower() or f.endswith(".jsx") or f.endswith(".tsx") for f in visited)
    has_api = any(len(metadata.get("files", {}).get(f, {}).get("endpoints", [])) > 0 for f in visited)
    has_db = any(len(metadata.get("files", {}).get(f, {}).get("db_queries", [])) > 0 or f.endswith((".db", ".sqlite")) for f in visited)
    
    output.append("\nFlow Categorization:")
    layers = []
    if has_ui: layers.append("UI (Frontend)")
    if has_api: layers.append("API (Routing)")
    if has_db: layers.append("DB (Data Access)")
    
    output.append(" -> ".join(layers) if layers else "General Logic")
    
    return "\n".join(output)

@mcp.tool()
def generate_report(module_name: str) -> str:
    """
    Generates a structured architecture markdown report for the given project module.
    - module_name: The name/identifier of the module (project_id)
    """
    metadata = load_cached_project(module_name)
    if not metadata:
        return f"No metadata found for module '{module_name}'. Run discover_repo(root_path) first."
        
    summary = metadata["summary"]
    files = metadata.get("files", {})
    
    # Detect database tables if database was scanned
    db_tables_report = []
    endpoints_report = []
    todos_report = []
    
    for rel_path, analysis in files.items():
        # Tables
        if "tables" in analysis:
            for tbl, cols in analysis["tables"].items():
                db_tables_report.append(f"##### Table: `{tbl}`")
                for c in cols[:5]: # top 5 columns
                    pk_str = " (PK)" if c['pk'] else ""
                    db_tables_report.append(f"- `{c['name']}`: {c['type']}{pk_str}")
                if len(cols) > 5:
                    db_tables_report.append(f"- ... and {len(cols) - 5} more columns")
        
        # Endpoints
        file_eps = analysis.get("endpoints", [])
        for ep in file_eps:
            endpoints_report.append(f"- **{ep['method']}** `{ep['path']}` (in `{rel_path}`) ")
            
        # TODOs
        file_todos = analysis.get("todos", [])
        for td in file_todos:
            todos_report.append(f"- `{rel_path}:{td['line']}`: {td['text']}")
            
    report = [
        f"# Architecture & Discovery Report: {module_name}",
        f"**Generated on**: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## Summary Metrics",
        f"- **Total Scanned Files**: {summary['total_files']}",
        f"- **Language Distribution**: {summary['python_files']} Python files, {summary['js_ts_files']} JavaScript/TypeScript files",
        f"- **SQLite Databases Detected**: {summary['sqlite_dbs']}",
        f"- **API Endpoints Extracted**: {summary['endpoints_count']}",
        f"- **Database Access Points**: {summary['db_queries_count']}",
        f"- **Technical Debt (TODOs)**: {summary['todos_count']}",
        ""
    ]
    
    if endpoints_report:
        report += [
            "## Extracted API Endpoints",
            "\n".join(endpoints_report),
            ""
        ]
        
    if db_tables_report:
        report += [
            "## Database Schema & Tables",
            "\n".join(db_tables_report),
            ""
        ]
        
    if todos_report:
        report += [
            "## Technical Debt & TODOs",
            "\n".join(todos_report[:10]), # limit to 10
            ""
        ]
        
    return "\n".join(report)

if __name__ == "__main__":
    init_discovery_db()
    mcp.run()
