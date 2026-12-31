import { BarChart3, Brain, KeyRound, Loader2, LogOut, Plus, ShieldCheck, Trash2, UserCheck } from 'lucide-react';
import { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import type { AuthStatus, BenchmarkResult, CloudSandboxStatus, MemoryItem, RoutingMode } from '../types';

export function BenchmarkPanel({ routingMode }: { routingMode: RoutingMode }) {
  const [results, setResults] = useState<BenchmarkResult[]>([]);
  const [running, setRunning] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<BenchmarkResult[]>('/models/benchmarks')
      .then(setResults)
      .catch(() => {});
  }, []);

  const runNow = async () => {
    setRunning(true);
    setErr(null);
    try {
      const fresh = await apiFetch<BenchmarkResult[]>('/models/benchmarks/run', {
        method: 'POST',
        body: JSON.stringify({ routing_mode: routingMode, max_models: 4 }),
      });
      setResults((prev) => {
        const map = new Map(prev.map((r) => [`${r.provider}:${r.model}`, r]));
        fresh.forEach((r) => map.set(`${r.provider}:${r.model}`, r));
        return Array.from(map.values()).sort(
          (a, b) => b.score_pct - a.score_pct || (a.avg_latency_ms ?? 99999) - (b.avg_latency_ms ?? 99999)
        );
      });
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Benchmark failed.');
    } finally {
      setRunning(false);
    }
  };

  const resetMetrics = async () => {
    setErr(null);
    try {
      await apiFetch<{ cleared: number }>('/models/metrics/reset', { method: 'POST' });
      setErr('Cleared old run stats — refresh Models or send a prompt to test top flagships fresh.');
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not reset stats.');
    }
  };

  return (
    <section className="panel p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-display text-base font-medium flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-[var(--accent)]" />
            Measured Model Leaderboard
          </h2>
          <p className="text-xs text-[var(--ink-muted)] mt-0.5">
            Live 4-task suite (Strict JSON, Logic Trap, Python AST, Instruction Follow) using your connected keys. Feeds straight into FRIDAY&apos;s ranker.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={running}
            onClick={resetMetrics}
            className="focus-ring btn-quiet px-3 py-1.5 text-xs"
          >
            Reset stats
          </button>
          <button
            type="button"
            disabled={running}
            onClick={runNow}
            className="focus-ring btn-primary inline-flex items-center gap-1.5 px-4 py-1.5 text-xs"
          >
            {running && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {running ? 'Benchmarking...' : 'Run Benchmark'}
          </button>
        </div>
      </div>

      {err && <div className="text-xs text-[var(--status-err)]">{err}</div>}

      {results.length === 0 ? (
        <p className="text-xs text-[var(--ink-muted)]">
          No measured benchmarks yet. Run once to replace cold-start heuristics with real scores.
        </p>
      ) : (
        <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
          {results.slice(0, 12).map((r) => (
            <div key={`${r.provider}:${r.model}`} className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="min-w-0">
                <div className="font-medium truncate text-[var(--ink-primary)]">{r.model}</div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  {r.provider} · {r.passed_count}/{r.total_tasks} passed
                  {r.avg_ttft_ms != null ? ` · TTFT ${Math.round(r.avg_ttft_ms)}ms` : ''}
                  {r.avg_latency_ms != null ? ` · avg ${Math.round(r.avg_latency_ms)}ms` : ''}
                </div>
              </div>
              <span
                className="font-mono text-xs px-2.5 py-0.5 rounded-full border border-[var(--border-subtle)] tabular-nums"
                style={{
                  color: r.score_pct >= 75 ? 'var(--status-ok)' : r.score_pct >= 50 ? 'var(--status-warn)' : 'var(--status-err)',
                }}
              >
                {r.score_pct}%
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export function MemoryPanel() {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [draft, setDraft] = useState('');
  const [category, setCategory] = useState('fact');
  const [err, setErr] = useState<string | null>(null);

  const load = async () => {
    const rows = await apiFetch<MemoryItem[]>('/memory');
    setItems(rows);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const add = async () => {
    if (draft.trim().length < 3) return;
    setErr(null);
    try {
      await apiFetch('/memory', {
        method: 'POST',
        body: JSON.stringify({ content: draft.trim(), category }),
      });
      setDraft('');
      await load();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not save memory.');
    }
  };

  const remove = async (id: string) => {
    await apiFetch(`/memory/${id}`, { method: 'DELETE' });
    setItems((prev) => prev.filter((x) => x.id !== id));
  };

  return (
    <section className="space-y-4">
      <div>
        <h2 className="font-display text-base font-medium flex items-center gap-2">
          <Brain className="w-4 h-4 text-[var(--accent)]" />
          Persistent Memory &amp; RAG
        </h2>
        <p className="text-xs text-[var(--ink-muted)] mt-0.5">
          Private to your browser or signed-in account. Say &ldquo;Remember that&hellip;&rdquo; in Chat or add facts below; FRIDAY recalls the most relevant items automatically.
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        <input
          type="text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="e.g. I prefer TypeScript strict mode and concise explanations"
          className="focus-ring field flex-1 min-w-[220px] px-3 py-1.5 text-xs"
        />
        <select
          aria-label="Memory category"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          className="focus-ring field px-2.5 py-1.5 text-xs"
        >
          <option value="fact">Fact</option>
          <option value="preference">Preference</option>
          <option value="project">Project</option>
        </select>
        <button type="button" onClick={add} className="focus-ring btn-primary inline-flex items-center gap-1 px-3.5 py-1.5 text-xs">
          <Plus className="w-3.5 h-3.5" /> Save
        </button>
      </div>
      {err && <div className="text-xs text-[var(--status-err)]">{err}</div>}

      <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
        {items.length === 0 ? (
          <p className="py-3 text-xs text-[var(--ink-muted)]">No saved memories yet.</p>
        ) : (
          items.map((m) => (
            <div key={m.id} className="py-2.5 flex items-start justify-between gap-3 text-xs">
              <div className="min-w-0">
                <span className="font-mono text-[10.5px] uppercase tracking-wider text-[var(--ink-muted)] mr-2">{m.category}</span>
                <span className="text-[var(--ink-primary)]">{m.content}</span>
              </div>
              <button
                type="button"
                onClick={() => remove(m.id)}
                aria-label="Delete memory"
                className="focus-ring p-1 text-[var(--ink-muted)] hover:text-[var(--status-err)] shrink-0"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))
        )}
      </div>
    </section>
  );
}

export function AccountVaultPanel() {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [cloudSb, setCloudSb] = useState<CloudSandboxStatus | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [msg, setMsg] = useState<string | null>(null);

  const load = async () => {
    setLoadErr(null);
    const [aRes, sbRes] = await Promise.allSettled([
      apiFetch<AuthStatus>('/auth/status'),
      apiFetch<CloudSandboxStatus>('/sandbox/cloud/status'),
    ]);
    if (aRes.status === 'fulfilled') setAuth(aRes.value);
    else setAuth(null);
    if (sbRes.status === 'fulfilled') setCloudSb(sbRes.value);
    else setCloudSb(null);
    if (aRes.status === 'rejected' || sbRes.status === 'rejected') {
      setLoadErr('Live backend needs restart (or cloud deploy) to report status for these new endpoints.');
    }
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const submit = async () => {
    setMsg(null);
    try {
      const path = mode === 'login' ? '/auth/login' : '/auth/register';
      await apiFetch(path, {
        method: 'POST',
        body: JSON.stringify(mode === 'login' ? { email, password } : { email, password, display_name: name || 'Creator' }),
      });
      setEmail('');
      setPassword('');
      setMsg(mode === 'login' ? 'Signed in.' : 'Account created and signed in.');
      await load();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : 'Auth request failed.');
    }
  };

  const logout = async () => {
    await apiFetch('/auth/logout', { method: 'POST' });
    setMsg('Signed out — back to guest browser session.');
    await load();
  };

  return (
    <section className="space-y-4">
      <div>
        <h2 className="font-display text-base font-medium flex items-center gap-2">
          <UserCheck className="w-4 h-4 text-[var(--accent)]" />
          Optional Account, BYOK Vault &amp; Cloud Sandbox
        </h2>
        <p className="text-xs text-[var(--ink-muted)] mt-0.5">
          Guest mode works with zero login. Sign in to sync chats &amp; memories across devices (requires persistent Postgres in cloud).
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 text-xs">
        <div className="panel p-3.5 space-y-1">
          <div className="font-medium flex items-center gap-1.5">
            <KeyRound className="w-3.5 h-3.5 text-[var(--accent)]" />
            Encrypted BYOK Vault
          </div>
          <div className="text-[var(--ink-muted)]">
            {auth?.byok_vault_reason || (loadErr ? 'Pending backend restart or deploy (set NEXORA_KEY_SECRET + cryptography).' : 'Checking...')}
          </div>
        </div>
        <div className="panel p-3.5 space-y-1">
          <div className="font-medium flex items-center gap-1.5">
            <ShieldCheck className="w-3.5 h-3.5 text-[var(--accent)]" />
            Cloud Code Sandbox
          </div>
          <div className="text-[var(--ink-muted)]">
            {cloudSb?.reason || (loadErr ? 'Pending backend restart or deploy (set E2B_API_KEY or CLOUD_SANDBOX_URL).' : 'Checking...')}
          </div>
        </div>
      </div>

      {auth?.signed_in && auth.user ? (
        <div className="panel px-4 py-3 flex items-center justify-between gap-3 text-xs">
          <div>
            Signed in as <strong>{auth.user.display_name}</strong> ({auth.user.email})
          </div>
          <button type="button" onClick={logout} className="focus-ring btn-quiet inline-flex items-center gap-1 px-3 py-1">
            <LogOut className="w-3.5 h-3.5" /> Sign out
          </button>
        </div>
      ) : (
        <div className="panel p-4 space-y-3 text-xs">
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setMode('login')}
              className={`focus-ring btn-quiet px-3 py-1 ${mode === 'login' ? 'font-semibold text-[var(--ink-primary)] border-[var(--border-strong)]' : 'text-[var(--ink-muted)]'}`}
            >
              Sign in
            </button>
            <button
              type="button"
              onClick={() => setMode('register')}
              className={`focus-ring btn-quiet px-3 py-1 ${mode === 'register' ? 'font-semibold text-[var(--ink-primary)] border-[var(--border-strong)]' : 'text-[var(--ink-muted)]'}`}
            >
              Create account
            </button>
          </div>
          <div className={`grid gap-2 ${mode === 'register' ? 'sm:grid-cols-3' : 'sm:grid-cols-2'}`}>
            {mode === 'register' && (
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Display name"
                className="focus-ring field px-3 py-1.5 text-xs"
              />
            )}
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="Email"
              className="focus-ring field px-3 py-1.5 text-xs"
            />
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={mode === 'register' ? 'Password (8+ chars)' : 'Password'}
              className="focus-ring field px-3 py-1.5 text-xs"
            />
          </div>
          <div className="flex items-center gap-3">
            <button type="button" onClick={submit} className="focus-ring btn-primary px-4 py-1.5 text-xs">
              {mode === 'login' ? 'Sign in' : 'Create account'}
            </button>
            {msg && <span className="text-[var(--ink-secondary)]">{msg}</span>}
          </div>
        </div>
      )}
    </section>
  );
}
