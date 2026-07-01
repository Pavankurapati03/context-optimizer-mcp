import React, { useState, useEffect, useCallback } from 'react';

const API_BASE = 'http://127.0.0.1:8000/api';

const NAV_FILTERS = [
  { label: 'All Memories', value: '', dotColor: '#555' },
  { label: 'Observations', value: 'observation', dotColor: '#f5a623' },
  { label: 'Summaries', value: 'session_summary', dotColor: '#4d9de0' },
  { label: 'Decisions', value: 'decision', dotColor: '#9b72e8' },
  { label: 'Mistakes', value: 'mistake', dotColor: '#e54d4d' },
];

export default function App() {
  const [projects, setProjects] = useState(['my-agent-mem-default']);
  const [selectedProject, setSelectedProject] = useState('my-agent-mem-default');
  const [stats, setStats] = useState({
    total_memories: 0,
    type_breakdown: { observation: 0, session_summary: 0, decision: 0, mistake: 0, discovery_note: 0 },
    discovery_summary: null,
    last_scanned: null,
    growth: [],
    tokens_saved_estimate: 0,
  });
  const [memories, setMemories] = useState([]);
  const [filterType, setFilterType] = useState('');
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const [repoPath, setRepoPath] = useState('');
  const [discoveryResult, setDiscoveryResult] = useState('');
  const [scanningRepo, setScanningRepo] = useState(false);

  const [userQuery, setUserQuery] = useState('');
  const [queryResponse, setQueryResponse] = useState('');
  const [queryContextStats, setQueryContextStats] = useState(null);
  const [querying, setQuerying] = useState(false);

  const [newMem, setNewMem] = useState({
    type: 'observation',
    content: '',
    tags: '',
    reasoning: '',
    alternatives: '',
    issue: '',
    root_cause: '',
    fix: '',
  });

  const fetchProjects = async () => {
    try {
      const res = await fetch(`${API_BASE}/projects`);
      const data = await res.json();
      if (data.projects?.length > 0) {
        setProjects(data.projects);
        if (selectedProject === 'my-agent-mem-default' && !data.projects.includes('my-agent-mem-default')) {
          setSelectedProject(data.projects[0]);
        }
      }
    } catch {}
  };

  const fetchStats = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/stats?project_id=${selectedProject}`);
      const data = await res.json();
      setStats(data);
    } catch {}
  }, [selectedProject]);

  const fetchMemories = useCallback(async () => {
    try {
      const url = filterType
        ? `${API_BASE}/memories?project_id=${selectedProject}&type=${filterType}`
        : `${API_BASE}/memories?project_id=${selectedProject}`;
      const res = await fetch(url);
      const data = await res.json();
      setMemories(data);
    } catch {}
  }, [selectedProject, filterType]);

  useEffect(() => { fetchProjects(); }, []);
  useEffect(() => { fetchStats(); fetchMemories(); }, [selectedProject, filterType, fetchStats, fetchMemories]);

  useEffect(() => {
    if (!autoRefresh) return;
    const interval = setInterval(() => {
      fetchStats(); fetchMemories(); fetchProjects();
    }, 8000);
    return () => clearInterval(interval);
  }, [autoRefresh, fetchStats, fetchMemories]);

  const handleFormChange = (e) => setNewMem({ ...newMem, [e.target.name]: e.target.value });

  const handleCreateMemory = async (e) => {
    e.preventDefault();
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/memories`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project_id: selectedProject, ...newMem }),
      });
      const result = await res.json();
      if (result.status === 'success') {
        setIsModalOpen(false);
        setNewMem({ type: 'observation', content: '', tags: '', reasoning: '', alternatives: '', issue: '', root_cause: '', fix: '' });
        fetchStats(); fetchMemories(); fetchProjects();
      }
    } catch (err) {
      alert('Failed to log memory: ' + err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteMemory = async (id) => {
    if (!confirm('Delete this memory card?')) return;
    try {
      const res = await fetch(`${API_BASE}/memories/${id}`, { method: 'DELETE' });
      const result = await res.json();
      if (result.status === 'success') { fetchStats(); fetchMemories(); }
    } catch {}
  };

  const handleValidateMemory = async (id) => {
    try {
      const res = await fetch(`${API_BASE}/memories/${id}/validate`, { method: 'POST' });
      const result = await res.json();
      if (result.status === 'success') { fetchStats(); fetchMemories(); }
    } catch (err) {
      console.error('Failed to validate memory:', err);
    }
  };

  const handleScanRepo = async () => {
    if (!repoPath.trim()) return alert('Please enter a directory path.');
    setScanningRepo(true);
    setDiscoveryResult('Scanning directory...');
    try {
      const response = await fetch(`${API_BASE}/discover`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: repoPath }),
      });
      const data = await response.json();
      if (data.status === 'success') {
        const s = data.summary;
        setDiscoveryResult(
          `✓ Scanned: ${data.project_id}\n` +
          `  Files: ${s.total_files} total (${s.python_files} Python · ${s.js_ts_files} JS/TS)\n` +
          `  API Endpoints: ${s.endpoints_count}\n` +
          `  DB Queries: ${s.db_queries_count}\n` +
          `  TODOs / Technical Debt: ${s.todos_count}\n` +
          `  Blueprint cached to SQLite.`
        );
        setSelectedProject(data.project_id);
        fetchStats(); fetchMemories(); fetchProjects();
      } else {
        setDiscoveryResult('✗ Scan failed: ' + (data.detail || 'Unknown error'));
      }
    } catch (err) {
      setDiscoveryResult('✗ ' + err.message);
    } finally {
      setScanningRepo(false);
    }
  };

  const handleQuery = async (e) => {
    e.preventDefault();
    if (!userQuery.trim()) return;
    setQuerying(true);
    setQueryResponse('Retrieving context...');
    try {
      const res = await fetch(`${API_BASE}/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: userQuery, project_id: selectedProject, max_tokens: 3000 }),
      });
      const data = await res.json();
      setQueryResponse(data.response);
      setQueryContextStats({ provider: data.provider, confidence: data.confidence, tokens_used: data.stats.tokens_used, tokens_saved: data.stats.tokens_saved });
    } catch (err) {
      setQueryResponse('✗ ' + err.message);
    } finally {
      setQuerying(false);
    }
  };

  const formatDate = (iso) => {
    try {
      const d = new Date(iso);
      return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ' · ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    } catch { return iso; }
  };

  const DIST_COLORS = {
    observation: '#f5a623',
    session_summary: '#4d9de0',
    decision: '#9b72e8',
    mistake: '#e54d4d',
    discovery_note: '#4dab7e',
  };

  return (
    <div className="app-container">
      {/* ── SIDEBAR ── */}
      <aside className="sidebar">
        <div className="logo-container">
          <div className="logo-icon" />
          <span className="logo-text">my-agent-mem</span>
        </div>

        <div className="project-select-container">
          <span className="label">Workspace</span>
          <select
            className="select-dropdown"
            value={selectedProject}
            onChange={(e) => setSelectedProject(e.target.value)}
          >
            {projects.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </div>

        <nav className="nav-links">
          <span className="nav-section-label">Filters</span>
          {NAV_FILTERS.map(({ label, value, dotColor }) => (
            <button
              key={value}
              className={`nav-item ${filterType === value ? 'active' : ''}`}
              onClick={() => setFilterType(value)}
            >
              <span className="nav-dot" style={{ background: dotColor }} />
              {label}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <span className="label">Sync</span>
          <label className="sync-toggle">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            Live refresh (8s)
          </label>
        </div>
      </aside>

      {/* ── MAIN ── */}
      <main className="main-content">
        {/* Header */}
        <header className="dashboard-header">
          <div className="welcome-section">
            <h1>Memory Dashboard</h1>
            <p>Persistent context and codebase reverse-engineering console</p>
          </div>
          <div className="header-actions">
            <button className="btn btn-secondary" onClick={() => {
              const name = prompt('Enter a Project ID:');
              if (name) setSelectedProject(name.trim());
            }}>
              + New Project
            </button>
            <button className="btn" onClick={() => setIsModalOpen(true)}>
              + Log Memory
            </button>
          </div>
        </header>

        {/* Stats */}
        <section className="metrics-grid">
          <div className="metric-card">
            <span className="metric-title">Total Memories</span>
            <span className="metric-value accent">{stats.total_memories}</span>
            <span className="metric-footer">Across {projects.length} workspace{projects.length !== 1 ? 's' : ''}</span>
          </div>
          <div className="metric-card">
            <span className="metric-title">Tokens Saved</span>
            <span className="metric-value">{stats.tokens_saved_estimate.toLocaleString()}</span>
            <span className="metric-footer">Estimated via context engine</span>
          </div>
          <div className="metric-card">
            <span className="metric-title">API Endpoints</span>
            <span className="metric-value accent">{stats.discovery_summary?.endpoints_count ?? 0}</span>
            <span className="metric-footer">From AST codebase scans</span>
          </div>
          <div className="metric-card">
            <span className="metric-title">Technical Debt</span>
            <span className="metric-value">{stats.discovery_summary?.todos_count ?? 0}</span>
            <span className="metric-footer">TODOs & FIXMEs found</span>
          </div>
        </section>

        {/* Charts */}
        <section className="charts-container">
          {/* Growth Chart */}
          <div className="chart-card">
            <div className="chart-header">
              <span className="chart-title">Memory Growth</span>
              <span className="chart-subtitle">Cumulative records over time</span>
            </div>
            {stats.growth?.length > 0 ? (
              <svg className="growth-chart-svg" viewBox="0 0 500 160">
                <line x1="40" y1="20" x2="480" y2="20" className="grid-line" />
                <line x1="40" y1="70" x2="480" y2="70" className="grid-line" />
                <line x1="40" y1="120" x2="480" y2="120" className="grid-line" />
                {(() => {
                  const pts = stats.growth;
                  const maxC = Math.max(...pts.map(p => p.count), 1);
                  const step = pts.length > 1 ? 420 / (pts.length - 1) : 420;
                  const coord = (i, c) => ({ x: 40 + i * step, y: 130 - (c / maxC) * 100 });
                  let line = '', area = 'M 40 130 ';
                  pts.forEach((p, i) => {
                    const { x, y } = coord(i, p.count);
                    line += i === 0 ? `M ${x} ${y} ` : `L ${x} ${y} `;
                    area += `L ${x} ${y} `;
                  });
                  area += `L ${40 + (pts.length - 1) * step} 130 Z`;
                  return (
                    <>
                      <path d={area} className="chart-area" />
                      <path d={line} className="chart-line" />
                      {pts.map((p, i) => {
                        const { x, y } = coord(i, p.count);
                        return (
                          <g key={i}>
                            <circle cx={x} cy={y} r="3.5" className="chart-dot" />
                            <text x={x} y="152" fill="#444" fontSize="8" textAnchor="middle">{p.date.slice(5)}</text>
                            <text x={x} y={y - 7} fill="#888" fontSize="8" fontWeight="600" textAnchor="middle">{p.count}</text>
                          </g>
                        );
                      })}
                    </>
                  );
                })()}
              </svg>
            ) : (
              <div style={{ height: 160, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-muted)', background: 'var(--bg-raised)', borderRadius: 'var(--radius)', fontSize: '0.82rem' }}>
                No data yet — log your first memory above
              </div>
            )}
          </div>

          {/* Distribution */}
          <div className="chart-card">
            <div className="chart-header">
              <span className="chart-title">Distribution</span>
              <span className="chart-subtitle">By type</span>
            </div>
            <div className="distribution-chart-bar-list">
              {Object.entries(stats.type_breakdown).map(([type, val]) => {
                const pct = Math.round((val / (stats.total_memories || 1)) * 100);
                return (
                  <div key={type} className="bar-row">
                    <span className="bar-label">{type.replace('_', ' ')}</span>
                    <div className="bar-track">
                      <div className={`bar-fill bar-${type}`} style={{ width: `${Math.max(pct, val > 0 ? 8 : 0)}%` }} />
                    </div>
                    <span className="bar-value">{val}</span>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* Codebase Scanner */}
        <section className="query-card">
          <div className="chart-header">
            <span className="chart-title">Local Codebase Scanner</span>
            <span className="chart-subtitle">Paste an absolute directory path to extract structural blueprint</span>
          </div>
          <div className="search-box">
            <input
              type="text"
              className="input-text"
              placeholder="C:/Users/you/Projects/my-app"
              value={repoPath}
              onChange={(e) => setRepoPath(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleScanRepo()}
            />
            <button className="btn" onClick={handleScanRepo} disabled={scanningRepo}>
              {scanningRepo ? <div className="spinner" /> : 'Scan'}
            </button>
          </div>
          {discoveryResult && (
            <div className="response-box">{discoveryResult}</div>
          )}
        </section>

        {/* Context Engine Sandbox */}
        <section className="query-card">
          <div className="chart-header">
            <span className="chart-title">Context Engine Sandbox</span>
            <span className="chart-subtitle">Query the AI's memory and codebase context directly</span>
          </div>
          <form className="search-box" onSubmit={handleQuery}>
            <input
              type="text"
              className="input-text"
              placeholder="Why did we use SQLite? Where is the login logic?"
              value={userQuery}
              onChange={(e) => setUserQuery(e.target.value)}
            />
            <button className="btn" type="submit" disabled={querying}>
              {querying ? <div className="spinner" /> : 'Query'}
            </button>
          </form>
          {queryResponse && (
            <div className="response-box">
              {queryContextStats && (
                <div className="response-header-row">
                  <span className="provider-badge">{queryContextStats.provider}</span>
                  <div className="response-stats">
                    <span>{queryContextStats.tokens_used} tokens used</span>
                    <span>{queryContextStats.tokens_saved} saved</span>
                    <span>conf: {queryContextStats.confidence}</span>
                  </div>
                </div>
              )}
              {queryResponse}
            </div>
          )}
        </section>

        {/* Memory Logs */}
        <section className="logs-section">
          <div className="logs-header">
            <span className="chart-title">Persistent Memory Logs</span>
            <span className="logs-count">{memories.length} {filterType ? filterType.replace('_', ' ') : 'total'}</span>
          </div>

          {memories.length > 0 ? (
            <div className="logs-grid">
              {memories.map((m) => (
                <div key={m.id} className="log-card">
                  <div className="log-header">
                    <div className="badge-and-meta" style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                      <span className={`badge badge-${m.type}`}>{m.type.replace('_', ' ')}</span>
                      {m.status && m.status !== 'fresh' && (
                        <span className={`staleness-badge staleness-${m.status}`} style={{
                          fontSize: '0.7rem',
                          padding: '1px 6px',
                          borderRadius: '3px',
                          fontWeight: '600',
                          textTransform: 'uppercase',
                          background: m.status === 'stale' ? '#e54d4d22' : '#f5a62322',
                          color: m.status === 'stale' ? '#e54d4d' : '#f5a623',
                          border: m.status === 'stale' ? '1px solid #e54d4d44' : '1px solid #f5a62344'
                        }}>
                          {m.status} ({m.days_since_validation}d unverified)
                        </span>
                      )}
                      <span className="log-date">{formatDate(m.timestamp)}</span>
                    </div>
                    <div className="log-actions">
                      <button className="icon-btn validate-btn" style={{ marginRight: '6px', color: 'var(--amber)', fontWeight: 'bold' }} title="Verify / Validate Memory" onClick={() => handleValidateMemory(m.id)}>
                        ✓
                      </button>
                      <button className="icon-btn" title="Delete" onClick={() => handleDeleteMemory(m.id)}>
                        ✕
                      </button>
                    </div>
                  </div>

                  <div className="log-content">{m.content}</div>

                  {m.type === 'decision' && (m.reasoning || m.alternatives) && (
                    <div className="log-details">
                      {m.reasoning && (
                        <div className="detail-row">
                          <span className="detail-label">Reasoning</span>
                          <span className="detail-value">{m.reasoning}</span>
                        </div>
                      )}
                      {m.alternatives && (
                        <div className="detail-row">
                          <span className="detail-label">Alternatives considered</span>
                          <span className="detail-value">{m.alternatives}</span>
                        </div>
                      )}
                    </div>
                  )}

                  {m.type === 'mistake' && (m.root_cause || m.fix) && (
                    <div className="log-details" style={{ borderColor: 'var(--red)' }}>
                      {m.root_cause && (
                        <div className="detail-row">
                          <span className="detail-label">Root cause</span>
                          <span className="detail-value">{m.root_cause}</span>
                        </div>
                      )}
                      {m.fix && (
                        <div className="detail-row">
                          <span className="detail-label">Fix</span>
                          <span className="detail-value">{m.fix}</span>
                        </div>
                      )}
                    </div>
                  )}

                  {m.tags && (
                    <div className="log-tags">
                      {m.tags.split(',').map((t) => (
                        <span key={t} className="tag">#{t.trim()}</span>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="empty-state">
              <div className="empty-state-icon">◻</div>
              No memory records found for <strong>{selectedProject}</strong>.<br />
              Log your first entry above or scan a codebase to generate a blueprint.
            </div>
          )}
        </section>
      </main>

      {/* ── MODAL ── */}
      {isModalOpen && (
        <div className="modal-overlay" onClick={(e) => e.target === e.currentTarget && setIsModalOpen(false)}>
          <form className="modal-content" onSubmit={handleCreateMemory}>
            <div className="modal-header">
              <h3>Log New Memory</h3>
              <button type="button" className="icon-btn" onClick={() => setIsModalOpen(false)} style={{ fontSize: '1rem' }}>✕</button>
            </div>

            <div className="form-group">
              <label className="label">Type</label>
              <select className="select-dropdown" name="type" value={newMem.type} onChange={handleFormChange}>
                <option value="observation">Observation</option>
                <option value="session_summary">Session Summary</option>
                <option value="decision">Design Decision</option>
                <option value="mistake">Bug / Failed Approach</option>
              </select>
            </div>

            <div className="form-group">
              <label className="label">
                {newMem.type === 'decision' && 'Decision Statement'}
                {newMem.type === 'mistake' && 'Bug Description'}
                {newMem.type === 'observation' && 'Observation'}
                {newMem.type === 'session_summary' && 'Session Summary'}
              </label>
              <textarea className="form-textarea" name="content" required placeholder="Describe what happened..." value={newMem.content} onChange={handleFormChange} />
            </div>

            {newMem.type === 'observation' && (
              <div className="form-group">
                <label className="label">Tags (comma-separated)</label>
                <input type="text" className="input-text" name="tags" placeholder="auth, db, nextjs" value={newMem.tags} onChange={handleFormChange} />
              </div>
            )}

            {newMem.type === 'decision' && (
              <div className="form-row">
                <div className="form-group">
                  <label className="label">Reasoning</label>
                  <textarea className="form-textarea" name="reasoning" placeholder="Why this was chosen..." value={newMem.reasoning} onChange={handleFormChange} />
                </div>
                <div className="form-group">
                  <label className="label">Alternatives</label>
                  <textarea className="form-textarea" name="alternatives" placeholder="Other options rejected..." value={newMem.alternatives} onChange={handleFormChange} />
                </div>
              </div>
            )}

            {newMem.type === 'mistake' && (
              <div className="form-row">
                <div className="form-group">
                  <label className="label">Root Cause</label>
                  <textarea className="form-textarea" name="root_cause" placeholder="Why the bug happened..." value={newMem.root_cause} onChange={handleFormChange} />
                </div>
                <div className="form-group">
                  <label className="label">Fix</label>
                  <textarea className="form-textarea" name="fix" placeholder="How it was resolved..." value={newMem.fix} onChange={handleFormChange} />
                </div>
              </div>
            )}

            <div className="modal-actions">
              <button type="button" className="btn btn-secondary" onClick={() => setIsModalOpen(false)}>Cancel</button>
              <button type="submit" className="btn" disabled={loading}>
                {loading ? <div className="spinner" /> : 'Save Memory'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
