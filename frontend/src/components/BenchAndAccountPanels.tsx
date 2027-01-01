import { Activity, BarChart3, Brain, KeyRound, Loader2, LogOut, Plus, ShieldCheck, Square, Trash2, UserCheck } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { apiFetch } from '../api';
import type {
  AuthStatus,
  BenchmarkResult,
  CloudSandboxStatus,
  MemoryItem,
  ProbeRunResult,
  ProviderHealthSummary,
  RoutingMode,
} from '../types';

export function BenchmarkPanel({ routingMode }: { routingMode: RoutingMode }) {
  const [results, setResults] = useState<BenchmarkResult[]>([]);
  const [provHealth, setProvHealth] = useState<ProviderHealthSummary[]>([]);
  const [running, setRunning] = useState(false);
  const [probing, setProbing] = useState(false);
  const [scanProgress, setScanProgress] = useState<{
    done: number;
    total: number;
    live: number;
    cooldown: number;
    dead: number;
    skipped: number;
    wave: number;
  } | null>(null);
  const cancelScanRef = useRef(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const loadHealth = async () => {
    try {
      const rankedRes = await apiFetch<{ provider_health?: ProviderHealthSummary[] }>(`/models/ranked?mode=${routingMode}`);
      if (rankedRes.provider_health) setProvHealth(rankedRes.provider_health);
    } catch {
      // Ignore transient load error
    }
  };

  useEffect(() => {
    apiFetch<BenchmarkResult[]>('/models/benchmarks')
      .then(setResults)
      .catch(() => {});
    loadHealth();
  }, [routingMode]);

  const stopScan = () => {
    cancelScanRef.current = true;
  };

  const scanAllNow = async () => {
    cancelScanRef.current = false;
    setProbing(true);
    setErr(null);
    setNotice(null);
    const seen = new Set<string>();
    const skippedSet = new Set<string>();
    const blocked = new Set<string>();
    let totalLive = 0;
    let totalCd = 0;
    let totalDead = 0;
    let totalCatalog = 0;
    let wave = 0;

    try {
      while (!cancelScanRef.current && wave < 50) {
        wave += 1;
        const res = await apiFetch<ProbeRunResult>('/models/probe', {
          method: 'POST',
          body: JSON.stringify({
            routing_mode: routingMode,
            per_provider: 6,
            max_total: 24,
            exclude_keys: Array.from(seen),
            blocked_buckets: Array.from(blocked),
            include_live: false,
          }),
        });
        if (res.provider_health) setProvHealth(res.provider_health);
        for (const k of res.scanned_keys || []) seen.add(k);
        for (const k of res.skipped_keys || []) skippedSet.add(k);
        for (const b of res.blocked_buckets || []) blocked.add(b);
        totalLive += res.live_count;
        totalCd += res.cooldown_count;
        totalDead += res.dead_count;
        if (res.total_catalog) totalCatalog = res.total_catalog;
        const doneCount = seen.size + skippedSet.size;
        const denom = totalCatalog || doneCount + (res.remaining_count ?? 0);
        setScanProgress({
          done: Math.min(doneCount, denom),
          total: denom,
          live: totalLive,
          cooldown: totalCd,
          dead: totalDead,
          skipped: skippedSet.size,
          wave,
        });
        if (
          (res.remaining_count ?? 0) <= 0 ||
          (res.probed_count === 0 && (res.skipped_keys?.length ?? 0) === 0)
        ) {
          break;
        }
      }
      const statusVerb = cancelScanRef.current ? 'Stopped' : 'Scan complete';
      if (!cancelScanRef.current && totalLive > 0) {
        setNotice(
          `${statusVerb} across ${wave} wave(s): ${totalLive} LIVE, ${totalCd} cooldown, ${totalDead} dead, ${skippedSet.size} skipped — auto-evaluating top LIVE models…`
        );
        setProbing(false);
        await runNow();
        return;
      }
      setNotice(
        `${statusVerb} across ${wave} wave(s): ${totalLive} LIVE, ${totalCd} cooldown (429/timeout), ${totalDead} dead, ${skippedSet.size} skipped via fast circuit breaker.`
      );
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Full catalog scan failed.');
    } finally {
      setProbing(false);
    }
  };

  const runNow = async () => {
    setRunning(true);
    setErr(null);
    setNotice(null);
    try {
      const fresh = await apiFetch<BenchmarkResult[]>('/models/benchmarks/run', {
        method: 'POST',
        body: JSON.stringify({ routing_mode: routingMode, max_models: 12 }),
      });
      setResults((prev) => {
        const map = new Map(prev.map((r) => [`${r.provider}:${r.model}`, r]));
        fresh.forEach((r) => map.set(`${r.provider}:${r.model}`, r));
        return Array.from(map.values()).sort(
          (a, b) =>
            (a.infra_error ? 1 : 0) - (b.infra_error ? 1 : 0) ||
            b.score_pct - a.score_pct ||
            (a.avg_latency_ms ?? 99999) - (b.avg_latency_ms ?? 99999)
        );
      });
      const evalOk = fresh.filter((f) => !f.infra_error).length;
      const evalSkip = fresh.length - evalOk;
      setNotice(`Evaluated ${fresh.length} models round-robin — ${evalOk} scored cleanly, ${evalSkip} skipped for quota/infra errors.`);
      await loadHealth();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Benchmark failed.');
    } finally {
      setRunning(false);
    }
  };

  const resetMetrics = async () => {
    setErr(null);
    setNotice(null);
    setScanProgress(null);
    try {
      const res = await apiFetch<{ cleared: number; cleared_breakers?: number; cleared_infra_benchmarks?: number }>(
        '/models/metrics/reset',
        { method: 'POST' }
      );
      setResults((prev) => prev.filter((r) => !r.infra_error && (r.suite_version ?? 1) >= 2));
      setNotice(
        `Reset ${res.cleared} metrics, ${res.cleared_breakers ?? 0} circuit breakers, and ${res.cleared_infra_benchmarks ?? 0} bogus 429/old rows. Ready for a clean sweep.`
      );
      await loadHealth();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not reset stats.');
    }
  };

  const scanPct =
    scanProgress && scanProgress.total > 0
      ? Math.min(100, Math.round((scanProgress.done / scanProgress.total) * 100))
      : 0;

  return (
    <section className="panel p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-display text-base font-medium flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-[var(--accent)]" />
            Ranker v2 · Full Catalog Scanner &amp; Eval Leaderboard
          </h2>
          <p className="text-xs text-[var(--ink-muted)] mt-0.5">
            Wave-scans every model (200–1,000+) in parallel across providers, short-circuits dead 429/403 buckets in &lt;1s, and ranks LIVE winners cleanly.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={running || probing}
            onClick={resetMetrics}
            className="focus-ring btn-quiet px-3 py-1.5 text-xs"
          >
            Reset stats
          </button>
          {probing ? (
            <button
              type="button"
              onClick={stopScan}
              className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs text-amber-800 border-amber-500/40"
            >
              <Square className="w-3 h-3 fill-current" />
              Stop scan
            </button>
          ) : (
            <button
              type="button"
              disabled={running}
              onClick={scanAllNow}
              className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-medium"
            >
              <Activity className="w-3.5 h-3.5 text-emerald-700" />
              Scan &amp; Rank All
            </button>
          )}
          <button
            type="button"
            disabled={running || probing}
            onClick={runNow}
            className="focus-ring btn-primary inline-flex items-center gap-1.5 px-4 py-1.5 text-xs"
          >
            {running && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {running ? 'Evaluating...' : 'Eval Top Live'}
          </button>
        </div>
      </div>

      {scanProgress && (
        <div className="space-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-black/[0.02] px-3.5 py-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono tabular-nums text-[var(--ink-secondary)]">
            <span>
              {probing ? `Wave ${scanProgress.wave} scanning…` : `Finished in ${scanProgress.wave} wave(s)`}{' '}
              · <strong>{scanProgress.done} / {scanProgress.total}</strong> ({scanPct}%)
            </span>
            <span>
              <strong className="text-emerald-700">{scanProgress.live} LIVE</strong>
              {' · '}{scanProgress.cooldown} cd
              {' · '}{scanProgress.dead} dead
              {' · '}{scanProgress.skipped} skipped
            </span>
          </div>
          <div className="h-1.5 w-full rounded-full bg-black/[0.08] overflow-hidden">
            <div
              className="h-full rounded-full bg-emerald-600 transition-all duration-300"
              style={{ width: `${scanPct}%` }}
            />
          </div>
        </div>
      )}

      {provHealth.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {provHealth.map((ph) => (
            <span
              key={ph.provider}
              className="font-mono text-[10.5px] px-2.5 py-1 rounded-full border border-[var(--border-subtle)] bg-white/60 text-[var(--ink-secondary)] tabular-nums"
            >
              <strong className="uppercase">{ph.provider}</strong>:{' '}
              <span className={ph.live > 0 ? 'text-emerald-700 font-semibold' : ''}>{ph.live} live</span>
              {ph.cooldown > 0 ? ` · ${ph.cooldown} cd` : ''}
              {ph.dead > 0 ? ` · ${ph.dead} dead` : ''}
              {ph.circuit_open ? ' · paused' : ''}
            </span>
          ))}
        </div>
      )}

      {notice && <div className="text-xs text-[var(--ink-secondary)] bg-black/[0.03] rounded-lg px-3 py-2">{notice}</div>}
      {err && <div className="text-xs text-[var(--status-err)]">{err}</div>}

      {results.length === 0 ? (
        <p className="text-xs text-[var(--ink-muted)]">
          Click <strong>Scan &amp; Rank All</strong> to sweep every model across all providers and automatically score the top LIVE winners.
        </p>
      ) : (
        <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
          {results.slice(0, 16).map((r) => {
            const isInfra = Boolean(r.infra_error);
            const firstDetail = r.tasks?.[0]?.detail;
            return (
              <div key={`${r.provider}:${r.model}`} className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="min-w-0">
                  <div className="font-medium truncate text-[var(--ink-primary)]">{r.model}</div>
                  <div className="text-[11px] text-[var(--ink-muted)] truncate">
                    {isInfra ? (
                      <>
                        {r.provider} · skipped ({firstDetail || r.error_label || 'infra error'})
                      </>
                    ) : (
                      <>
                        {r.provider} · {r.passed_count}/{r.total_tasks} passed
                        {r.avg_ttft_ms != null ? ` · TTFT ${Math.round(r.avg_ttft_ms)}ms` : ''}
                        {r.avg_latency_ms != null ? ` · avg ${Math.round(r.avg_latency_ms)}ms` : ''}
                        {r.avg_tps != null ? ` · ${r.avg_tps.toFixed(0)} tok/s` : ''}
                      </>
                    )}
                  </div>
                </div>
                {isInfra ? (
                  <span className="font-mono text-[10.5px] px-2.5 py-0.5 rounded-full border border-amber-500/30 bg-amber-500/10 text-amber-800 shrink-0">
                    {r.error_label || 'Infra Skip'}
                  </span>
                ) : (
                  <span
                    className="font-mono text-xs px-2.5 py-0.5 rounded-full border border-[var(--border-subtle)] tabular-nums shrink-0"
                    style={{
                      color: r.score_pct >= 75 ? 'var(--status-ok)' : r.score_pct >= 50 ? 'var(--status-warn)' : 'var(--status-err)',
                    }}
                  >
                    {r.score_pct}%
                  </span>
                )}
              </div>
            );
          })}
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
