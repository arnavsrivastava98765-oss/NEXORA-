import { Brain, CheckCircle2, Plus, ShieldAlert, Terminal, Trash2, XCircle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { BenchmarkPanel } from './BenchAndAccountPanels';
import { JellyOrb, type JellyProp, type JellyShape } from './JellyOrb';

const ROLE_SHAPES: Record<string, JellyShape> = {
  ARCHITECT: 'crown',
  DEVELOPER: 'ears',
  DEBUGGER: 'pebble',
  RESEARCHER: 'sprout',
  SECURITY: 'halo',
  TESTER: 'mochi',
  DESIGNER: 'drop',
  DOCUMENTATION: 'cat',
};

const ROLE_PROPS: Record<string, JellyProp> = {
  ARCHITECT: 'draft',
  DEVELOPER: 'headphones',
  DEBUGGER: 'lens',
  RESEARCHER: 'specs',
  SECURITY: 'shield',
  TESTER: 'check',
  DESIGNER: 'beret',
  DOCUMENTATION: 'pencil',
};

const ROLE_HUES: Record<string, number> = {
  ARCHITECT: 225,
  DEVELOPER: 268,
  DEBUGGER: 26,
  RESEARCHER: 188,
  SECURITY: 160,
  TESTER: 118,
  DESIGNER: 335,
  DOCUMENTATION: 48,
};
import type {
  AgentTask,
  ApprovalItem,
  RoleBrainPack,
  RoleSpec,
  RoutingMode,
  SandboxAction,
  SandboxRun,
  SessionInfo,
} from '../types';

interface AgentsViewProps {
  session: SessionInfo | null;
  routingMode: RoutingMode;
}

export function AgentsView({ session, routingMode }: AgentsViewProps) {
  const [roles, setRoles] = useState<RoleSpec[]>([]);
  const [brainPacks, setBrainPacks] = useState<RoleBrainPack[]>([]);
  const [editingRole, setEditingRole] = useState<string>('DEVELOPER');
  const [showBrainEditor, setShowBrainEditor] = useState(false);
  const [draftInstructions, setDraftInstructions] = useState('');
  const [draftLessons, setDraftLessons] = useState<string[]>([]);
  const [newLesson, setNewLesson] = useState('');
  const [brainSavedMsg, setBrainSavedMsg] = useState<string | null>(null);
  const [teachDraft, setTeachDraft] = useState<{ role: string; text: string } | null>(null);
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [sandboxActions, setSandboxActions] = useState<SandboxAction[]>([]);
  const [sandboxRuns, setSandboxRuns] = useState<SandboxRun[]>([]);

  const [title, setTitle] = useState('');
  const [goal, setGoal] = useState('');
  const [contextFiles, setContextFiles] = useState('');
  const [selectedRoles, setSelectedRoles] = useState<string[]>(['ARCHITECT', 'DEVELOPER', 'SECURITY', 'TESTER']);
  const [allowHosted, setAllowHosted] = useState(false);
  const [running, setRunning] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadAll = async () => {
    const [r, bp, t, a, sa, sr] = await Promise.all([
      apiFetch<RoleSpec[]>('/agents/roles'),
      apiFetch<RoleBrainPack[]>('/agents/brain-packs'),
      apiFetch<AgentTask[]>('/tasks'),
      apiFetch<ApprovalItem[]>('/approvals'),
      apiFetch<SandboxAction[]>('/sandbox/actions'),
      apiFetch<SandboxRun[]>('/sandbox/runs'),
    ]);
    setRoles(r);
    setBrainPacks(bp);
    setTasks(t);
    setApprovals(a);
    setSandboxActions(sa);
    setSandboxRuns(sr);
  };

  useEffect(() => {
    loadAll().catch(() => {});
  }, []);

  useEffect(() => {
    const found = brainPacks.find((b) => b.role === editingRole);
    if (found) {
      setDraftInstructions(found.custom_instructions);
      setDraftLessons(found.lessons);
    }
  }, [editingRole, brainPacks]);

  const saveBrainPack = async () => {
    setErrorMsg(null);
    setBrainSavedMsg(null);
    try {
      const updated = await apiFetch<RoleBrainPack>(`/agents/brain-packs/${editingRole}`, {
        method: 'PUT',
        body: JSON.stringify({
          custom_instructions: draftInstructions,
          lessons: draftLessons,
        }),
      });
      setBrainPacks((prev) => prev.map((b) => (b.role === updated.role ? updated : b)));
      setBrainSavedMsg(`Saved ${updated.label} Brain Pack.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to save Brain Pack.');
    }
  };

  const teachBot = async (role: string, lessonText: string) => {
    const cleaned = lessonText.trim();
    if (cleaned.length < 3) return;
    setErrorMsg(null);
    try {
      const updated = await apiFetch<RoleBrainPack>(`/agents/brain-packs/${role}/lessons`, {
        method: 'POST',
        body: JSON.stringify({ lesson: cleaned }),
      });
      setBrainPacks((prev) => prev.map((b) => (b.role === updated.role ? updated : b)));
      setTeachDraft(null);
      setBrainSavedMsg(`Added lesson to ${updated.label}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to save lesson.');
    }
  };

  const launchTask = async () => {
    if (!title.trim() || !goal.trim()) return;
    setRunning(true);
    setErrorMsg(null);
    try {
      await apiFetch('/tasks', {
        method: 'POST',
        body: JSON.stringify({
          title: title.trim(),
          goal: goal.trim(),
          roles: selectedRoles,
          context_files: contextFiles.split(',').map((s) => s.trim()).filter(Boolean),
          routing_mode: routingMode,
          confirm_hosted_transfer: allowHosted,
        }),
      });
      setTitle('');
      setGoal('');
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Task failed.');
    } finally {
      setRunning(false);
    }
  };

  const decide = async (id: string, decision: 'approve' | 'reject') => {
    setErrorMsg(null);
    try {
      await apiFetch(`/approvals/${id}/decide`, { method: 'POST', body: JSON.stringify({ decision }) });
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Approval action failed.');
    }
  };

  const requestSandbox = async (actionKey: string) => {
    setErrorMsg(null);
    try {
      await apiFetch('/sandbox/request', { method: 'POST', body: JSON.stringify({ action_key: actionKey }) });
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Sandbox request failed.');
    }
  };

  const executeSandbox = async (runId: string) => {
    setErrorMsg(null);
    try {
      await apiFetch(`/sandbox/runs/${runId}/execute`, { method: 'POST' });
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Execution blocked.');
    }
  };

  return (
    <div className="h-full overflow-y-auto px-6 py-8">
      <div className="max-w-4xl mx-auto space-y-10">
        <header>
          <h1 className="font-display text-2xl font-medium tracking-tight">Agents &amp; Approvals</h1>
          <p className="text-sm text-[var(--ink-secondary)] mt-1.5 max-w-2xl">
            Eight specialized jelly bots coordinated by FRIDAY. Nothing writes to disk or runs in a sandbox without explicit approval.
          </p>
        </header>

        {errorMsg && (
          <div className="panel px-4 py-2.5 text-xs border-[rgba(248,113,113,0.35)]">{errorMsg}</div>
        )}

        {/* Open-air collectible living Jelly Crew Shelf */}
        <section className="space-y-4">
          <div className="grid grid-cols-4 sm:grid-cols-8 items-end gap-x-1 sm:gap-x-2 gap-y-4 pb-2">
            {roles.map((r, i) => {
              const active = selectedRoles.includes(r.id);
              return (
                <button
                  key={r.id}
                  type="button"
                  title={`${r.tagline} — tools: ${r.allowed_tools.join(', ')}`}
                  onClick={() =>
                    setSelectedRoles((prev) =>
                      prev.includes(r.id) ? prev.filter((x) => x !== r.id) : [...prev, r.id]
                    )
                  }
                  className={`focus-ring jelly-seat ${active ? 'jelly-seat-active' : 'opacity-65 hover:opacity-100'}`}
                >
                  <JellyOrb
                    hue={ROLE_HUES[r.id] ?? r.tint_hue}
                    size={active ? 66 : 54}
                    shape={ROLE_SHAPES[r.id] || 'mochi'}
                    prop={ROLE_PROPS[r.id] || 'none'}
                    variant={i % 2 === 0 ? 'a' : 'b'}
                    mood={active ? 'ready' : 'idle'}
                    delay={-(i * 0.52)}
                  />
                  <span className={`text-[11px] sm:text-xs truncate max-w-full ${active ? 'font-semibold text-[var(--ink-primary)]' : 'text-[var(--ink-secondary)]'}`}>
                    {r.label}
                  </span>
                  <span
                    className="h-[2.5px] w-6 rounded-full transition-opacity duration-200"
                    style={{
                      background: `oklch(0.66 0.22 ${ROLE_HUES[r.id] ?? r.tint_hue})`,
                      opacity: active ? 1 : 0,
                    }}
                    aria-hidden="true"
                  />
                </button>
              );
            })}
          </div>
          <div className="jelly-shelf-line" aria-hidden="true" />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-[var(--ink-muted)] tabular-nums">
              Active squad ({selectedRoles.length}): {selectedRoles.map((s) => s.charAt(0) + s.slice(1).toLowerCase()).join(', ') || 'none'}
            </p>
            <button
              type="button"
              onClick={() => setShowBrainEditor((v) => !v)}
              className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs"
            >
              <Brain className="w-3.5 h-3.5 text-[var(--accent)]" />
              {showBrainEditor ? 'Hide Brain Packs' : 'Customize Brain Packs'}
            </button>
          </div>

          {showBrainEditor && (
            <div className="panel p-4 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap gap-1.5">
                  {brainPacks.map((bp) => (
                    <button
                      key={bp.role}
                      type="button"
                      onClick={() => {
                        setEditingRole(bp.role);
                        setBrainSavedMsg(null);
                      }}
                      className={`focus-ring btn-quiet px-2.5 py-1 text-[11px] ${
                        editingRole === bp.role
                          ? 'bg-[rgba(20,22,27,0.08)] text-[var(--ink-primary)] border-[var(--border-strong)] font-medium'
                          : 'text-[var(--ink-muted)]'
                      }`}
                    >
                      {bp.label} ({bp.lessons.length})
                    </button>
                  ))}
                </div>
                {brainSavedMsg && (
                  <span className="text-[11px] text-[var(--status-ok)]">{brainSavedMsg}</span>
                )}
              </div>

              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-[var(--ink-secondary)]">
                  Custom instructions for {editingRole} (stored locally; never overrides safety or honesty)
                </label>
                <textarea
                  rows={3}
                  value={draftInstructions}
                  onChange={(e) => setDraftInstructions(e.target.value)}
                  placeholder="e.g., Prefer strict TypeScript, minimal diffs, Vitest tests, and concise trade-offs."
                  className="focus-ring field w-full px-3 py-2 text-xs"
                />
              </div>

              <div className="space-y-2">
                <div className="text-[11px] font-medium text-[var(--ink-secondary)]">
                  Learned lessons ({draftLessons.length})
                </div>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={newLesson}
                    onChange={(e) => setNewLesson(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && newLesson.trim().length >= 3) {
                        setDraftLessons((prev) => [...prev, newLesson.trim()]);
                        setNewLesson('');
                      }
                    }}
                    placeholder="Add a rule this bot should remember next time..."
                    className="focus-ring field flex-1 px-3 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      if (newLesson.trim().length < 3) return;
                      setDraftLessons((prev) => [...prev, newLesson.trim()]);
                      setNewLesson('');
                    }}
                    className="focus-ring btn-quiet inline-flex items-center gap-1 px-3 py-1.5 text-xs"
                  >
                    <Plus className="w-3.5 h-3.5" /> Add
                  </button>
                </div>
                {draftLessons.length > 0 && (
                  <ul className="space-y-1">
                    {draftLessons.map((ls, idx) => (
                      <li
                        key={`${idx}-${ls.slice(0, 12)}`}
                        className="flex items-center justify-between gap-2 text-xs text-[var(--ink-secondary)] bg-[var(--bg-input)] border border-[var(--border-subtle)] rounded-md px-2.5 py-1.5"
                      >
                        <span className="min-w-0 truncate">{ls}</span>
                        <button
                          type="button"
                          aria-label="Remove lesson"
                          onClick={() => setDraftLessons((prev) => prev.filter((_, i) => i !== idx))}
                          className="focus-ring text-[var(--ink-muted)] hover:text-[var(--status-err)] shrink-0"
                        >
                          <Trash2 className="w-3 h-3" />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="flex justify-end">
                <button type="button" onClick={saveBrainPack} className="focus-ring btn-primary px-4 py-1.5 text-xs">
                  Save {editingRole} Brain Pack
                </button>
              </div>
            </div>
          )}
        </section>

        {/* Task Composer (clean hairline form) */}
        <section className="pt-6 border-t border-[var(--border-subtle)] space-y-3">
          <h2 className="font-display text-base font-medium">New supervised task</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <input
              type="text"
              placeholder="Task title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="focus-ring field px-3.5 py-2 text-sm"
            />
            <input
              type="text"
              placeholder="Relative context files (comma-separated)"
              value={contextFiles}
              onChange={(e) => setContextFiles(e.target.value)}
              className="focus-ring field px-3.5 py-2 text-sm font-mono"
            />
          </div>
          <textarea
            rows={3}
            placeholder="Describe the change or review goal..."
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            className="focus-ring field w-full px-3.5 py-2.5 text-sm"
          />
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <label className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)] cursor-pointer">
              <input type="checkbox" checked={allowHosted} onChange={(e) => setAllowHosted(e.target.checked)} />
              Allow sending selected files to a hosted provider
            </label>
            <button
              type="button"
              disabled={running || !title.trim() || !goal.trim()}
              onClick={launchTask}
              className="focus-ring btn-primary px-4 py-2 text-xs"
            >
              {running ? 'Running...' : `Run ${selectedRoles.length} role(s)`}
            </button>
          </div>
        </section>

        {/* Approvals List */}
        <section className="pt-6 border-t border-[var(--border-subtle)] space-y-3">
          <h2 className="font-display text-base font-medium flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-[var(--status-warn)]" />
            Approvals
            <span className="text-xs font-normal text-[var(--ink-muted)] tabular-nums">
              {approvals.filter((a) => a.status === 'pending').length} pending
            </span>
          </h2>
          {approvals.length === 0 ? (
            <p className="text-xs text-[var(--ink-muted)]">No approval requests yet.</p>
          ) : (
            <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
              {approvals.map((a) => (
                <div key={a.id} className="py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-xs font-medium">
                      {a.summary}
                      {a.destructive && <span className="ml-2 text-[var(--status-err)]">destructive</span>}
                    </div>
                    <div className="text-[11px] font-mono text-[var(--ink-muted)] mt-0.5 truncate max-w-xl">
                      {a.kind} · {a.status}
                    </div>
                  </div>
                  {a.status === 'pending' && (
                    <div className="flex gap-2">
                      <button type="button" onClick={() => decide(a.id, 'reject')} className="focus-ring btn-quiet inline-flex items-center gap-1 px-3 py-1 text-xs">
                        <XCircle className="w-3.5 h-3.5 text-[var(--status-err)]" /> Reject
                      </button>
                      <button type="button" onClick={() => decide(a.id, 'approve')} className="focus-ring btn-accent inline-flex items-center gap-1 px-3 py-1 text-xs">
                        <CheckCircle2 className="w-3.5 h-3.5" /> Approve
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Task Diffs */}
        {tasks.length > 0 && (
          <section className="pt-6 border-t border-[var(--border-subtle)] space-y-4">
            <h2 className="font-display text-base font-medium">Task history</h2>
            {tasks.map((t) => (
              <div key={t.id} className="panel p-4 space-y-3">
                <div className="flex justify-between gap-2">
                  <div>
                    <div className="text-sm font-medium">{t.title}</div>
                    <div className="text-xs text-[var(--ink-secondary)] mt-0.5">{t.outcome_summary}</div>
                  </div>
                  <span className="text-[11px] font-mono text-[var(--ink-muted)]">{t.status}</span>
                </div>
                <div className="flex flex-wrap gap-2">
                  {t.role_runs.map((rr) => (
                    <span key={rr.id} className="inline-flex items-center gap-1.5 text-[11px] font-mono text-[var(--ink-secondary)] bg-[var(--bg-input)] border border-[var(--border-subtle)] rounded-md px-2 py-1">
                      <span>{rr.role}: {rr.status}{rr.model_used ? ` · ${rr.model_used}` : ''}</span>
                      {rr.status === 'complete' && (
                        <button
                          type="button"
                          onClick={() => setTeachDraft({ role: rr.role, text: '' })}
                          className="focus-ring text-[var(--accent)] hover:underline ml-1"
                        >
                          Teach
                        </button>
                      )}
                    </span>
                  ))}
                </div>
                {teachDraft && t.role_runs.some((rr) => rr.role === teachDraft.role) && (
                  <div className="flex gap-2 items-center">
                    <input
                      type="text"
                      value={teachDraft.text}
                      onChange={(e) => setTeachDraft({ ...teachDraft, text: e.target.value })}
                      onKeyDown={(e) => e.key === 'Enter' && teachBot(teachDraft.role, teachDraft.text)}
                      placeholder={`Save a permanent lesson for ${teachDraft.role}...`}
                      className="focus-ring field flex-1 px-3 py-1.5 text-xs"
                    />
                    <button
                      type="button"
                      onClick={() => teachBot(teachDraft.role, teachDraft.text)}
                      className="focus-ring btn-primary px-3 py-1.5 text-xs"
                    >
                      Save lesson
                    </button>
                    <button
                      type="button"
                      onClick={() => setTeachDraft(null)}
                      className="focus-ring btn-quiet px-2.5 py-1.5 text-xs"
                    >
                      Cancel
                    </button>
                  </div>
                )}
                {t.proposed_edits.map((ed, idx) => (
                  <div key={idx} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-input)] p-3 space-y-1.5">
                    <div className="text-xs font-mono">
                      {ed.role} → {ed.path} {!ed.valid && `(blocked: ${ed.validation_error})`}
                    </div>
                    {ed.diff && <pre className="text-[11px] font-mono overflow-x-auto text-[var(--ink-secondary)]">{ed.diff}</pre>}
                  </div>
                ))}
              </div>
            ))}
          </section>
        )}

        {/* Sandbox Runner */}
        <section className="pt-6 border-t border-[var(--border-subtle)] space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-display text-base font-medium flex items-center gap-2">
                <Terminal className="w-4 h-4 text-[var(--accent)]" />
                Docker sandbox runner
              </h2>
              <p className="text-xs text-[var(--ink-muted)] mt-0.5">{session?.sandbox.reason}</p>
            </div>
            <span className={`text-xs font-medium ${session?.sandbox.available ? 'text-[var(--status-ok)]' : 'text-[var(--status-warn)]'}`}>
              {session?.sandbox.available ? 'Available' : 'Unavailable'}
            </span>
          </div>
          <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
            {sandboxActions.map((act) => (
              <div key={act.action_key} className="py-2.5 flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-xs font-medium">{act.label}</div>
                  <div className="text-[10.5px] font-mono text-[var(--ink-muted)] truncate">{act.rendered_command}</div>
                </div>
                <button type="button" onClick={() => requestSandbox(act.action_key)} className="focus-ring btn-quiet shrink-0 px-3 py-1 text-xs">
                  Request
                </button>
              </div>
            ))}
          </div>
          {sandboxRuns.map((sr) => (
            <div key={sr.id} className="panel p-3 text-xs space-y-1.5">
              <div className="flex items-center justify-between gap-2 font-mono">
                <span>{sr.action_key} · {sr.status} {sr.exit_code != null ? `(exit ${sr.exit_code})` : ''}</span>
                {sr.status === 'awaiting_approval' && (
                  <button type="button" onClick={() => executeSandbox(sr.id)} className="focus-ring btn-primary px-2.5 py-1 text-[11px]">
                    Execute
                  </button>
                )}
              </div>
              {sr.stderr && <pre className="text-[11px] text-[var(--status-warn)] whitespace-pre-wrap">{sr.stderr}</pre>}
              {sr.stdout && <pre className="text-[11px] text-[var(--ink-secondary)] whitespace-pre-wrap">{sr.stdout}</pre>}
            </div>
          ))}
        </section>

        {/* Measured Model Benchmark Leaderboard */}
        <BenchmarkPanel routingMode={routingMode} />
      </div>
    </div>
  );
}
