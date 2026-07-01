import os
import sys
import json
import sqlite3
from typing import List, Dict, Any

# Ensure project root is in path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from context_engine.engine import estimate_tokens, retrieve_context, optimize_context
from mcp_servers.memory_server import DB_PATH

SIMULATED_QUERIES = [
    # Narrow / Specific Codebase Details
    "CORS error on frontend connecting to port 8000",
    "Where is the SQLite DB path configured?",
    "FastAPI app initialization and middleware setup",
    "Vite server port configuration on port 5173",
    "What models are used to calculate embeddings?",
    "Default values for confidence score columns",
    "Which file defines the custom CLI commands?",
    "How to run unittest for memory and discovery?",
    
    # Broad / Architectural / Structural Questions
    "Design decisions of SQLite database local storage",
    "Comparison between SQLite and postgres database",
    "Discovery module blueprint AST scanner structure",
    "Context retrieval and optimization token budgets",
    "How memory server deduplicates items semantically",
    "Staleness validation status badges on dashboard",
    "Git version control using YAML import and export"
]

def scan_codebase_tokens(root_dir: str) -> Dict[str, Any]:
    """Scans the directory for source files and counts estimated tokens."""
    exclude_dirs = {
        'node_modules', '.git', 'dist', '__pycache__', 'venv', '.venv',
        'build', '.gemini', '.agents', '.system_generated', 'brain'
    }
    exclude_files = {'mcp_memory.db', 'test_mcp_memory.db', 'benchmark_report.json', 'ai-memory.yaml'}
    allowed_extensions = {
        '.py', '.js', '.jsx', '.ts', '.tsx', '.json', '.html', '.css', '.md', '.txt', '.env', '.template'
    }
    
    total_files = 0
    total_chars = 0
    file_details = []
    
    for root, dirs, files in os.walk(root_dir):
        # Prune excluded directories
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        
        for file in files:
            if file in exclude_files:
                continue
                
            _, ext = os.path.splitext(file)
            if ext in allowed_extensions or file.startswith('.'):
                file_path = os.path.join(root, file)
                try:
                    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                        char_count = len(content)
                        total_chars += char_count
                        total_files += 1
                        file_details.append({
                            'file': os.path.relpath(file_path, root_dir),
                            'chars': char_count,
                            'tokens': estimate_tokens(content)
                        })
                except Exception:
                    # Ignore binary or read-protected files
                    continue
                    
    return {
        'total_files': total_files,
        'total_chars': total_chars,
        'total_tokens': estimate_tokens(" " * total_chars),
        'files': file_details
    }

def run_benchmark():
    root_dir = os.path.dirname(os.path.abspath(__file__))
    
    # 1. Scan codebase size
    print("Scanning codebase files...")
    codebase_stats = scan_codebase_tokens(root_dir)
    raw_tokens = codebase_stats['total_tokens']
    
    # 2. Find active project ID
    project_id = "MCP Proj"
    if os.path.exists(DB_PATH):
        try:
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT project_id FROM memories")
            rows = cursor.fetchall()
            conn.close()
            if rows:
                project_id = rows[0][0]
        except Exception:
            pass
            
    print(f"Benchmarking against project workspace: '{project_id}'")
    
    # Pricing configs (per 1M input tokens)
    GEMINI_1_5_PRO_COST = 1.25
    OPENAI_GPT4O_COST = 2.50
    
    query_benchmarks = []
    total_saved_pct = 0.0
    total_saved_tokens = 0
    
    for query in SIMULATED_QUERIES:
        # Retrieve context from engine
        context = retrieve_context(query, project_id)
        # Optimize context
        optimized = optimize_context(context, max_tokens=3000)
        
        opt_tokens = optimized['token_estimate']
        saved_tokens = max(0, raw_tokens - opt_tokens)
        saved_pct = (saved_tokens / raw_tokens * 100) if raw_tokens > 0 else 0.0
        
        cost_saved_gemini = (saved_tokens / 1_000_000) * GEMINI_1_5_PRO_COST
        cost_saved_openai = (saved_tokens / 1_000_000) * OPENAI_GPT4O_COST
        
        total_saved_tokens += saved_tokens
        total_saved_pct += saved_pct
        
        query_benchmarks.append({
            'query': query,
            'raw_codebase_tokens': raw_tokens,
            'optimized_context_tokens': opt_tokens,
            'tokens_saved': saved_tokens,
            'pct_saved': round(saved_pct, 2),
            'cost_saved_gemini': round(cost_saved_gemini, 6),
            'cost_saved_openai': round(cost_saved_openai, 6)
        })
        
    pcts = [qb['pct_saved'] for qb in query_benchmarks]
    saved = [qb['tokens_saved'] for qb in query_benchmarks]
    
    min_pct = min(pcts)
    max_pct = max(pcts)
    median_pct = sorted(pcts)[len(pcts) // 2]
    
    min_saved = min(saved)
    max_saved = max(saved)
    median_saved = sorted(saved)[len(saved) // 2]
    
    avg_saved_pct = total_saved_pct / len(SIMULATED_QUERIES)
    avg_saved_tokens = total_saved_tokens // len(SIMULATED_QUERIES)
    
    # Financial projections (per 1,000 queries)
    projected_savings_gemini = (total_saved_tokens / len(SIMULATED_QUERIES)) * 1000 / 1_000_000 * GEMINI_1_5_PRO_COST
    projected_savings_openai = (total_saved_tokens / len(SIMULATED_QUERIES)) * 1000 / 1_000_000 * OPENAI_GPT4O_COST
    
    report = {
        'codebase_stats': {
            'files_scanned': codebase_stats['total_files'],
            'total_chars': codebase_stats['total_chars'],
            'total_tokens': raw_tokens
        },
        'benchmarks': query_benchmarks,
        'summary': {
            'average_token_savings_pct': round(avg_saved_pct, 2),
            'average_tokens_saved': avg_saved_tokens,
            'min_token_savings_pct': round(min_pct, 2),
            'max_token_savings_pct': round(max_pct, 2),
            'median_token_savings_pct': round(median_pct, 2),
            'savings_per_1k_queries_gemini_usd': round(projected_savings_gemini, 2),
            'savings_per_1k_queries_openai_usd': round(projected_savings_openai, 2)
        }
    }
    
    # Save JSON report
    report_path = os.path.join(root_dir, 'benchmark_report.json')
    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
        
    # Print ASCII Report
    print("\n" + "="*70)
    print("                  MCP CONTEXT OPTIMIZATION BENCHMARK")
    print("="*70)
    print(f"Codebase Files Scanned :  {codebase_stats['total_files']}")
    print(f"Total Codebase Size    :  {raw_tokens:,} tokens ({codebase_stats['total_chars']:,} characters)")
    print("-"*70)
    print(f"SIMULATED QUERY RUNS (Showing first 3 of {len(SIMULATED_QUERIES)}):")
    print("-"*70)
    
    for idx, qb in enumerate(query_benchmarks[:3]):
        print(f"Query #{idx+1}: '{qb['query']}'")
        print(f"    |- Optimized Context  : {qb['optimized_context_tokens']:,} tokens")
        print(f"    |- Context Reduction  : {qb['pct_saved']}%")
        print(f"    |- Tokens Saved       : {qb['tokens_saved']:,} tokens")
        print(f"    |- Cost Saved (Gemini): ${qb['cost_saved_gemini']:.5f}")
        print(f"    |- Cost Saved (OpenAI): ${qb['cost_saved_openai']:.5f}\n")
        
    print("-"*70)
    print("PERFORMANCE SUMMARY:")
    print("-"*70)
    print(f"Token Context Savings Range     :  {min_pct:.2f}% to {max_pct:.2f}%")
    print(f"Median Context Savings          :  {median_pct:.2f}%")
    print(f"Average Context Savings         :  {avg_saved_pct:.2f}%")
    print(f"Average Tokens Saved per Query  :  {avg_saved_tokens:,} tokens")
    print(f"Savings per 1,000 Queries:")
    print(f"    |- Google Gemini 1.5 Pro      :  ${projected_savings_gemini:.2f} USD")
    print(f"    |- OpenAI GPT-4o              :  ${projected_savings_openai:.2f} USD")
    print("="*70)
    print(f"Detailed JSON report saved to: benchmark_report.json")
    print("="*70 + "\n")
    
    return report

if __name__ == "__main__":
    run_benchmark()
