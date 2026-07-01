import unittest
import os
import sys
import json
import sqlite3
import shutil

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Set test environment DB path before importing servers
os.environ["DB_PATH"] = "./test_mcp_memory.db"

from mcp_servers.memory_server import init_db, mem_write_observation, mem_get_recent, run_tfidf_search
from mcp_servers.discovery_server import analyze_python_file, analyze_js_ts_file, init_discovery_db
from context_engine.engine import estimate_tokens, optimize_context

class TestMemoryAndDiscovery(unittest.TestCase):
    
    @classmethod
    def setUpClass(cls):
        # Ensure database is clean
        if os.path.exists("./test_mcp_memory.db"):
            os.remove("./test_mcp_memory.db")
        init_db()
        init_discovery_db()

    @classmethod
    def tearDownClass(cls):
        if os.path.exists("./test_mcp_memory.db"):
            os.remove("./test_mcp_memory.db")

    def test_database_and_memory_write(self):
        # Verify writing memories
        resp = mem_write_observation(
            content="Use React hooks for components",
            project_id="test-project",
            tags="frontend, react"
        )
        self.assertTrue("Successfully" in resp or "already exists" in resp)
        
        # Verify recent list
        recent = mem_get_recent(project_id="test-project")
        self.assertIn("React hooks", recent)

    def test_local_tfidf_vector_search(self):
        memories = [
            {"id": 1, "content": "Database operations should use transactions"},
            {"id": 2, "content": "Vite React styling is configured via Vanilla CSS"},
            {"id": 3, "content": "Write secure API authentication flow using JWT"}
        ]
        
        # Match query "React styling"
        results = run_tfidf_search("React styling", memories)
        self.assertEqual(results[0]["id"], 2)
        self.assertTrue(results[0]["similarity"] > 0)
        
        # Match query "database transaction"
        results_db = run_tfidf_search("database transaction", memories)
        self.assertEqual(results_db[0]["id"], 1)

    def test_python_ast_parser(self):
        py_code = """
import os
from math import sqrt

class Calculator:
    def add(self, a, b):
        # TODO: Add check for overflow
        return a + b

def calculate():
    return sqrt(4)
"""
        analysis = analyze_python_file(py_code)
        self.assertIn("os", analysis["imports"])
        self.assertEqual(len(analysis["classes"]), 1)
        self.assertEqual(analysis["classes"][0]["name"], "Calculator")
        self.assertEqual(analysis["classes"][0]["methods"], ["add"])
        self.assertEqual(len(analysis["todos"]), 1)
        self.assertIn("overflow", analysis["todos"][0]["text"])

    def test_js_ts_regex_parser(self):
        js_code = """
import { useState } from 'react';
const auth = require('./services/auth');

export const loginUser = async (req, res) => {
    // TODO: Verify JWT signature
    app.post('/api/login', (req, res) => {
        db.query("SELECT * FROM users");
    });
};
"""
        analysis = analyze_js_ts_file(js_code)
        self.assertIn("react", analysis["imports"])
        self.assertIn("./services/auth", analysis["imports"])
        self.assertEqual(len(analysis["endpoints"]), 1)
        self.assertEqual(analysis["endpoints"][0]["method"], "POST")
        self.assertEqual(analysis["endpoints"][0]["path"], "/api/login")
        self.assertEqual(len(analysis["todos"]), 1)

    def test_token_optimizer(self):
        query = "How to write validation?"
        context = {
            "query": query,
            "project_id": "test",
            "memories": [
                {"content": "a" * 1000},
                {"content": "b" * 1000},
                {"content": "c" * 1000}
            ],
            "code_insights": []
        }
        
        # Optimize with budget = 650 tokens (~2600 chars)
        optimized = optimize_context(context, max_tokens=650)
        # It should drop the third memory block to fit inside the budget
        self.assertLess(optimized["token_estimate"], 650)
        self.assertEqual(len(optimized["memories"]), 2)

    def test_semantic_deduplication(self):
        from unittest.mock import patch
        
        # Define a mock embedding generator
        def mock_embed(text):
            if "backend" in text.lower() or "api" in text.lower():
                return [1.0, 0.0, 0.0]
            if "frontend" in text.lower():
                return [0.0, 1.0, 0.0]
            return [0.0, 0.0, 1.0]
            
        with patch("mcp_servers.memory_server.get_api_embedding", side_effect=mock_embed):
            # Clear any memories for this project first
            conn = sqlite3.connect("./test_mcp_memory.db")
            conn.cursor().execute("DELETE FROM memories WHERE project_id = 'sem-project'")
            conn.commit()
            conn.close()
            
            # 1. Write the first observation
            resp1 = mem_write_observation(
                content="FastAPI backend is running",
                project_id="sem-project",
                tags="backend"
            )
            self.assertTrue("Successfully stored" in resp1)
            
            # 2. Write a semantically similar observation (triggers mock_embed similarity)
            resp2 = mem_write_observation(
                content="FastAPI api is running",
                project_id="sem-project",
                tags="api"
            )
            self.assertTrue("already exists" in resp2)
            self.assertIn("incremented confidence", resp2)

    def test_yaml_export_import(self):
        from cli import export_db, import_db
        import yaml
        
        # 1. Clear memories in test DB
        test_db = "./test_mcp_memory.db"
        test_yaml = "./test_ai_memory.yaml"
        
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM memories")
        
        # Insert a sample memory row directly
        cursor.execute("""
            INSERT INTO memories (
                project_id, type, content, tags, reasoning, alternatives, 
                confidence, timestamp, embedding
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "yaml-test", "decision", "Use React/Vite", "frontend", "Fast builds", 
            "Webpack", 1.5, "2026-06-26T15:30:00", json.dumps([0.1, 0.2, 0.3])
        ))
        conn.commit()
        conn.close()
        
        # 2. Export to test YAML
        if os.path.exists(test_yaml):
            os.remove(test_yaml)
            
        success_export = export_db(test_db, test_yaml)
        self.assertTrue(success_export)
        self.assertTrue(os.path.exists(test_yaml))
        
        # Verify YAML content structure
        with open(test_yaml, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        self.assertEqual(data["version"], 1)
        self.assertEqual(len(data["memories"]), 1)
        self.assertEqual(data["memories"][0]["project_id"], "yaml-test")
        self.assertEqual(data["memories"][0]["embedding"], [0.1, 0.2, 0.3])
        
        # 3. Clear database table to simulate restoring
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM memories")
        conn.commit()
        conn.close()
        
        # 4. Import from YAML
        success_import = import_db(test_db, test_yaml, merge=False)
        self.assertTrue(success_import)
        
        # 5. Query and assert
        conn = sqlite3.connect(test_db)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM memories WHERE project_id = 'yaml-test'")
        rows = cursor.fetchall()
        conn.close()
        
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], "Use React/Vite")
        self.assertEqual(rows[0]["confidence"], 1.5)
        self.assertEqual(json.loads(rows[0]["embedding"]), [0.1, 0.2, 0.3])
        
        # Clean up test YAML
        if os.path.exists(test_yaml):
            os.remove(test_yaml)

    def test_staleness_and_validation(self):
        from mcp_servers.memory_server import mem_write_observation, mem_validate, calculate_staleness
        import datetime
        
        # 1. Write an observation
        test_db = "./test_mcp_memory.db"
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM memories WHERE project_id = 'stale-test'")
        conn.commit()
        conn.close()
        
        resp = mem_write_observation(
            content="Memory validation test",
            project_id="stale-test",
            tags="test"
        )
        self.assertTrue("Successfully" in resp)
        
        # Query row to see if last_validated is set initially to timestamp
        conn = sqlite3.connect(test_db)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM memories WHERE project_id = 'stale-test'")
        row = cursor.fetchone()
        conn.close()
        
        self.assertIsNotNone(row["last_validated"])
        self.assertEqual(row["last_validated"], row["timestamp"])
        
        # 2. Test calculate_staleness with various periods
        now = datetime.datetime.now()
        
        # Fresh: today
        res_fresh = calculate_staleness(now.isoformat(), now.isoformat())
        self.assertEqual(res_fresh["status"], "fresh")
        self.assertEqual(res_fresh["days_since_validation"], 0)
        
        # Warming: 40 days ago
        warming_time = (now - datetime.timedelta(days=40)).isoformat()
        res_warming = calculate_staleness(warming_time, warming_time)
        self.assertEqual(res_warming["status"], "warming")
        self.assertEqual(res_warming["days_since_validation"], 40)
        
        # Stale: 100 days ago
        stale_time = (now - datetime.timedelta(days=100)).isoformat()
        res_stale = calculate_staleness(stale_time, stale_time)
        self.assertEqual(res_stale["status"], "stale")
        self.assertEqual(res_stale["days_since_validation"], 100)
        
        # 3. Perform manual validation using tool
        mem_id = row["id"]
        val_resp = mem_validate(mem_id)
        self.assertIn("Successfully validated", val_resp)
        
        # Confirm last_validated was updated
        conn = sqlite3.connect(test_db)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT last_validated, timestamp FROM memories WHERE id = ?", (mem_id,))
        updated_row = cursor.fetchone()
        conn.close()
        
        self.assertNotEqual(updated_row["last_validated"], updated_row["timestamp"])

    def test_benchmark_execution(self):
        from benchmark import run_benchmark
        # Run the benchmark
        report = run_benchmark()
        # Verify the report contents
        self.assertIsNotNone(report)
        self.assertIn("codebase_stats", report)
        self.assertIn("benchmarks", report)
        self.assertIn("summary", report)
        self.assertTrue(report["codebase_stats"]["files_scanned"] > 0)
        self.assertTrue(report["summary"]["average_token_savings_pct"] >= 0)
        
        # Verify report file exists
        self.assertTrue(os.path.exists("./benchmark_report.json"))
        # Clean up
        if os.path.exists("./benchmark_report.json"):
            os.remove("./benchmark_report.json")

    def test_memory_pruning(self):
        from mcp_servers.memory_server import mem_write_observation, mem_prune
        import datetime
        
        test_db = "./test_mcp_memory.db"
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM memories WHERE project_id = 'prune-test'")
        conn.commit()
        conn.close()
        
        # 1. Write an observation
        resp1 = mem_write_observation(
            content="Prune test current observation",
            project_id="prune-test",
            tags="test"
        )
        self.assertTrue("Successfully" in resp1)
        
        # 2. Write another observation
        resp2 = mem_write_observation(
            content="Prune test stale observation",
            project_id="prune-test",
            tags="test"
        )
        self.assertTrue("Successfully" in resp2)
        
        # Extract row ID of the second one
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM memories WHERE project_id = 'prune-test' AND content = 'Prune test stale observation'")
        stale_id = cursor.fetchone()[0]
        
        # Backdate it
        backdate = (datetime.datetime.now() - datetime.timedelta(days=100)).isoformat()
        cursor.execute(
            "UPDATE memories SET timestamp = ?, last_validated = ? WHERE id = ?",
            (backdate, backdate, stale_id)
        )
        conn.commit()
        conn.close()
        
        # 3. Run dry_run prune (should identify 1 memory)
        res_dry = mem_prune("prune-test", max_days=90, max_confidence=1.0, dry_run=True)
        self.assertIn("Found 1 memories eligible for pruning", res_dry)
        self.assertIn("Prune test stale observation", res_dry)
        
        # 4. Run execute prune (should delete 1 memory)
        res_execute = mem_prune("prune-test", max_days=90, max_confidence=1.0, dry_run=False)
        self.assertIn("Successfully pruned (deleted) 1 memories", res_execute)
        
        # 5. Verify database contents
        conn = sqlite3.connect(test_db)
        cursor = conn.cursor()
        cursor.execute("SELECT content FROM memories WHERE project_id = 'prune-test'")
        rows = cursor.fetchall()
        conn.close()
        
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "Prune test current observation")

if __name__ == "__main__":
    unittest.main()
