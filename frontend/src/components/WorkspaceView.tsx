import Editor from '@monaco-editor/react';
import { Eye, FileCode, Folder, GitBranch, History, Save, Search, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import type { FileRevisionItem, ProjectInfo, TreeEntry, WorkspaceFile } from '../types';

interface WorkspaceViewProps {
  activeProject: ProjectInfo | null;
  onProjectChanged: (proj: ProjectInfo) => void;
}

export function WorkspaceView({ activeProject, onProjectChanged }: WorkspaceViewProps) {
  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  const [newName, setNewName] = useState('');
  const [newPath, setNewPath] = useState('');
  const [entries, setEntries] = useState<TreeEntry[]>([]);
  const [tabs, setTabs] = useState<WorkspaceFile[]>([]);
  const [activeTabPath, setActiveTabPath] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [searchQ, setSearchQ] = useState('');
  const [searchHits, setSearchHits] = useState<Array<{ path: string; line: number; preview: string }>>([]);
  const [revisions, setRevisions] = useState<FileRevisionItem[]>([]);
  const [showPreview, setShowPreview] = useState(false);
  const [gitInfo, setGitInfo] = useState<{ is_git_repo: boolean; branch?: string; changes?: string[]; message?: string } | null>(null);
  const [notice, setNotice] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const loadProjects = async () => setProjects(await apiFetch<ProjectInfo[]>('/projects'));

  const loadTreeAndGit = async () => {
    try {
      const t = await apiFetch<{ project: ProjectInfo; entries: TreeEntry[] }>('/workspace/tree');
      setEntries(t.entries);
      setGitInfo(await apiFetch('/workspace/git'));
    } catch (err) {
      setNotice({ type: 'err', text: err instanceof Error ? err.message : 'Unable to load workspace.' });
    }
  };

  useEffect(() => { loadProjects().catch(() => {}); }, []);
  useEffect(() => { if (activeProject) loadTreeAndGit(); }, [activeProject?.id]);

  const addProject = async () => {
    if (!newName.trim() || !newPath.trim()) return;
    setNotice(null);
    try {
      const proj = await apiFetch<ProjectInfo>('/projects', {
        method: 'POST',
        body: JSON.stringify({ name: newName.trim(), root_path: newPath.trim() }),
      });
      setNewName('');
      setNewPath('');
      await loadProjects();
      onProjectChanged(proj);
      setNotice({ type: 'ok', text: `Opened '${proj.name}'.` });
    } catch (err) {
      setNotice({ type: 'err', text: err instanceof Error ? err.message : 'Failed to open workspace.' });
    }
  };

  const openFile = async (relPath: string) => {
    setNotice(null);
    try {
      const f = await apiFetch<WorkspaceFile>(`/workspace/file?path=${encodeURIComponent(relPath)}`);
      setTabs((prev) => (prev.some((t) => t.path === f.path) ? prev.map((t) => (t.path === f.path ? f : t)) : [...prev, f]));
      setDrafts((prev) => ({ ...prev, [f.path]: f.content }));
      setActiveTabPath(f.path);
      setRevisions(await apiFetch<FileRevisionItem[]>(`/workspace/revisions?path=${encodeURIComponent(relPath)}`));
    } catch (err) {
      setNotice({ type: 'err', text: err instanceof Error ? err.message : 'Cannot open file.' });
    }
  };

  const saveActive = async () => {
    if (!activeTabPath) return;
    const tab = tabs.find((t) => t.path === activeTabPath);
    if (!tab) return;
    setNotice(null);
    try {
      const res = await apiFetch<{ path: string; sha256: string }>('/workspace/file', {
        method: 'PUT',
        body: JSON.stringify({
          path: tab.path,
          content: drafts[tab.path] ?? tab.content,
          expected_sha256: tab.sha256,
          reason: 'editor save',
        }),
      });
      setTabs((prev) =>
        prev.map((t) => (t.path === tab.path ? { ...t, sha256: res.sha256, content: drafts[tab.path] ?? t.content } : t))
      );
      setRevisions(await apiFetch<FileRevisionItem[]>(`/workspace/revisions?path=${encodeURIComponent(tab.path)}`));
      setNotice({ type: 'ok', text: `Saved ${tab.path} (${res.sha256.slice(0, 8)}).` });
    } catch (err) {
      setNotice({ type: 'err', text: err instanceof Error ? err.message : 'Save failed.' });
    }
  };

  const runSearch = async () => {
    if (!searchQ.trim()) return;
    const res = await apiFetch<{ matches: Array<{ path: string; line: number; preview: string }> }>(
      `/workspace/search?q=${encodeURIComponent(searchQ.trim())}`
    );
    setSearchHits(res.matches);
  };

  const activeTab = tabs.find((t) => t.path === activeTabPath) || null;
  const activeContent = activeTab ? (drafts[activeTab.path] ?? activeTab.content) : '';
  const isDirty = activeTab ? activeContent !== activeTab.content : false;
  const canStaticPreview = activeTab?.language === 'html';

  return (
    <div className="flex h-full min-h-0">
      <aside className="w-64 shrink-0 border-r border-[var(--border-subtle)] bg-[rgba(248,247,244,0.92)] flex flex-col min-h-0">
        <div className="p-3 border-b border-[var(--border-subtle)] space-y-2">
          <div className="text-xs font-medium text-[var(--ink-secondary)]">Workspace</div>
          {projects.length > 0 && (
            <select
              aria-label="Switch workspace project"
              value={activeProject?.id || ''}
              onChange={async (e) => {
                onProjectChanged(await apiFetch<ProjectInfo>(`/projects/${e.target.value}/activate`, { method: 'POST' }));
              }}
              className="focus-ring field w-full px-2.5 py-1.5 text-xs"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          )}
          <input
            type="text"
            placeholder="Project name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className="focus-ring field w-full px-2.5 py-1.5 text-xs"
          />
          <input
            type="text"
            placeholder="Folder path"
            value={newPath}
            onChange={(e) => setNewPath(e.target.value)}
            className="focus-ring field w-full px-2.5 py-1.5 text-xs font-mono"
          />
          <button type="button" onClick={addProject} className="focus-ring btn-primary w-full py-1.5 text-xs">
            Open folder
          </button>
        </div>

        {activeProject && (
          <div className="p-2 border-b border-[var(--border-subtle)] flex gap-1.5">
            <input
              type="text"
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && runSearch()}
              placeholder="Find in files..."
              className="focus-ring field flex-1 px-2.5 py-1 text-xs"
            />
            <button type="button" onClick={runSearch} aria-label="Search workspace" className="focus-ring btn-quiet p-1.5">
              <Search className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        <div className="flex-1 overflow-y-auto p-2 space-y-0.5 text-xs">
          {searchHits.length > 0 && (
            <div className="mb-2 pb-2 border-b border-[var(--border-subtle)]">
              <div className="flex justify-between px-1.5 mb-1 text-[11px] text-[var(--accent)]">
                <span>{searchHits.length} hits</span>
                <button type="button" onClick={() => setSearchHits([])} className="text-[var(--ink-muted)] hover:text-[var(--ink-primary)]">clear</button>
              </div>
              {searchHits.map((h, i) => (
                <button
                  key={`${h.path}:${h.line}:${i}`}
                  type="button"
                  onClick={() => openFile(h.path)}
                  className="focus-ring w-full text-left rounded-md px-2 py-1 hover:bg-[rgba(20,22,27,0.05)]"
                >
                  <div className="font-mono text-[10.5px] truncate">{h.path}:{h.line}</div>
                  <div className="truncate text-[10px] text-[var(--ink-muted)]">{h.preview}</div>
                </button>
              ))}
            </div>
          )}

          {entries.length === 0 ? (
            <p className="px-2 py-4 text-[var(--ink-muted)]">
              {activeProject ? 'No visible files.' : 'Open a folder above to browse files.'}
            </p>
          ) : (
            entries.map((entry) => (
              <button
                key={entry.path}
                type="button"
                disabled={entry.type === 'dir'}
                onClick={() => entry.type === 'file' && openFile(entry.path)}
                style={{ paddingLeft: `${8 + entry.depth * 12}px` }}
                className={`focus-ring w-full flex items-center gap-1.5 rounded-md py-1 pr-2 text-left transition ${
                  activeTabPath === entry.path
                    ? 'bg-[rgba(20,22,27,0.09)] text-[var(--ink-primary)] font-medium'
                    : entry.type === 'dir'
                      ? 'text-[var(--ink-secondary)] cursor-default'
                      : 'text-[var(--ink-secondary)] hover:bg-[rgba(20,22,27,0.045)] hover:text-[var(--ink-primary)]'
                }`}
              >
                {entry.type === 'dir' ? (
                  <Folder className="w-3.5 h-3.5 text-[var(--ink-muted)] shrink-0" />
                ) : (
                  <FileCode className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                )}
                <span className="truncate">{entry.name}</span>
              </button>
            ))
          )}
        </div>

        {gitInfo && (
          <div className="px-3 py-2 border-t border-[var(--border-subtle)] text-[11px] text-[var(--ink-muted)]">
            {gitInfo.is_git_repo ? (
              <span className="inline-flex items-center gap-1.5 font-mono">
                <GitBranch className="w-3.5 h-3.5 text-[var(--status-ok)]" />
                {gitInfo.branch} ({gitInfo.changes?.length ?? 0})
              </span>
            ) : (
              <span>No Git repo</span>
            )}
          </div>
        )}
      </aside>

      <div className="flex-1 flex flex-col min-w-0 min-h-0">
        <div className="h-11 shrink-0 flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[rgba(255,255,255,0.72)] px-2">
          <div className="flex items-center gap-1 overflow-x-auto min-w-0">
            {tabs.map((t) => (
              <div
                key={t.path}
                onClick={() => setActiveTabPath(t.path)}
                className={`flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs cursor-pointer ${
                  t.path === activeTabPath ? 'bg-[#15171c] text-[#f4f3ef]' : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
                }`}
              >
                <span className="truncate max-w-40 font-mono">
                  {t.path.split('/').pop()}
                  {(drafts[t.path] ?? t.content) !== t.content ? ' *' : ''}
                </span>
                <button
                  type="button"
                  aria-label={`Close ${t.path}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    setTabs((prev) => prev.filter((x) => x.path !== t.path));
                    if (activeTabPath === t.path) setActiveTabPath(null);
                  }}
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
            ))}
          </div>
          {activeTab && (
            <div className="flex items-center gap-1.5 shrink-0">
              {canStaticPreview && (
                <button type="button" onClick={() => setShowPreview((v) => !v)} className="focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 py-1 text-xs">
                  <Eye className="w-3.5 h-3.5" /> Preview
                </button>
              )}
              <button type="button" disabled={!isDirty} onClick={saveActive} className="focus-ring btn-primary inline-flex items-center gap-1 px-3 py-1 text-xs">
                <Save className="w-3.5 h-3.5" /> Save
              </button>
            </div>
          )}
        </div>

        {notice && (
          <div className={`px-4 py-1.5 text-xs border-b border-[var(--border-subtle)] ${notice.type === 'err' ? 'text-[var(--status-err)]' : 'text-[var(--status-ok)]'}`}>
            {notice.text}
          </div>
        )}

        <div className="flex-1 min-h-0 flex">
          <div className="flex-1 min-w-0">
            {activeTab ? (
              <Editor
                height="100%"
                theme="vs-dark"
                language={activeTab.language}
                value={activeContent}
                onChange={(val) => setDrafts((prev) => ({ ...prev, [activeTab.path]: val ?? '' }))}
                options={{
                  fontSize: 13,
                  fontFamily: 'JetBrains Mono, monospace',
                  minimap: { enabled: false },
                  scrollBeyondLastLine: false,
                  wordWrap: 'on',
                  automaticLayout: true,
                }}
              />
            ) : (
              <div className="h-full flex items-center justify-center text-sm text-[var(--ink-muted)] px-6 text-center">
                Select a file to edit in Monaco.
              </div>
            )}
          </div>

          {showPreview && canStaticPreview && (
            <div className="w-1/2 border-l border-[var(--border-subtle)] flex flex-col bg-white">
              <div className="px-3 py-1.5 bg-[var(--bg-elevated)] border-b border-[var(--border-subtle)] text-[11px] text-[var(--status-warn)]">
                Inert sandboxed HTML preview (no same-origin access)
              </div>
              <iframe title="Sandboxed static HTML preview" sandbox="allow-scripts" srcDoc={activeContent} className="flex-1 w-full border-0" />
            </div>
          )}
        </div>

        {activeTab && revisions.length > 0 && (
          <div className="border-t border-[var(--border-subtle)] bg-[rgba(255,255,255,0.78)] px-3 py-1.5 flex items-center gap-3 overflow-x-auto text-[11px] font-mono text-[var(--ink-muted)]">
            <span className="inline-flex items-center gap-1 text-[var(--ink-secondary)] shrink-0">
              <History className="w-3 h-3" /> History:
            </span>
            {revisions.slice(0, 6).map((r) => (
              <span key={r.id} className="shrink-0">{r.sha256_after.slice(0, 8)} ({r.reason})</span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
