import {
  Download,
  ExternalLink,
  Globe,
  KeyRound,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { AccountVaultPanel, MemoryPanel } from './BenchAndAccountPanels';
import { JellyOrb } from './JellyOrb';
import type {
  IntegrationItem,
  McpServerItem,
  MediaJob,
  Personality,
  Preferences,
  ProviderConfig,
  ProviderStatus,
  ResearchRun,
} from '../types';

export function ResearchView() {
  const [query, setQuery] = useState('');
  const [runs, setRuns] = useState<ResearchRun[]>([]);
  const [busy, setBusy] = useState(false);

  const load = async () => setRuns(await apiFetch<ResearchRun[]>('/research'));
  useEffect(() => { load().catch(() => {}); }, []);

  const search = async () => {
    if (!query.trim()) return;
    setBusy(true);
    try {
      await apiFetch('/research', { method: 'POST', body: JSON.stringify({ query: query.trim() }) });
      setQuery('');
      await load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto px-6 py-8">
      <div className="max-w-3xl mx-auto space-y-8">
        <header>
          <h1 className="font-display text-2xl font-medium tracking-tight">Research</h1>
          <p className="text-sm text-[var(--ink-secondary)] mt-1.5">
            SSRF-hardened search via SearXNG or Brave Search API. Citations stay tied strictly to retrieved pages.
          </p>
        </header>

        <div className="flex gap-2">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && search()}
            placeholder="Search docs or topics..."
            className="focus-ring field flex-1 px-3.5 py-2.5 text-sm"
          />
          <button
            type="button"
            disabled={busy || !query.trim()}
            onClick={search}
            className="focus-ring btn-primary inline-flex items-center gap-1.5 px-4 py-2 text-sm"
          >
            <Search className="w-4 h-4" /> {busy ? 'Searching...' : 'Search'}
          </button>
        </div>

        <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
          {runs.map((r) => (
            <div key={r.id} className="py-5 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-medium">{r.query}</div>
                  <div className="text-xs text-[var(--ink-muted)] mt-0.5">
                    {r.provider} — {r.status.replace(/_/g, ' ')}
                  </div>
                </div>
                <div className="flex gap-2">
                  <a href={`/api/v1/research/${r.id}/export?format=md`} className="focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 py-1 text-xs">
                    <Download className="w-3 h-3" /> MD
                  </a>
                  <a href={`/api/v1/research/${r.id}/export?format=pdf`} className="focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 py-1 text-xs">
                    <Download className="w-3 h-3" /> PDF
                  </a>
                </div>
              </div>
              {r.error_message && <p className="text-xs text-[var(--status-warn)]">{r.error_message}</p>}
              {r.sources.map((s) => (
                <div key={s.id} className="pt-2 pl-3 border-l border-[var(--border-strong)] text-xs space-y-0.5">
                  <a href={s.url} target="_blank" rel="noreferrer" className="text-[var(--accent)] hover:underline inline-flex items-center gap-1">
                    <Globe className="w-3 h-3" /> {s.title} <ExternalLink className="w-3 h-3" />
                  </a>
                  <p className="text-[var(--ink-secondary)]">{s.excerpt}</p>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function MediaView() {
  const [kind, setKind] = useState<'image' | 'video'>('image');
  const [prompt, setPrompt] = useState('');
  const [jobs, setJobs] = useState<MediaJob[]>([]);

  const load = async () => setJobs(await apiFetch<MediaJob[]>('/media/jobs'));
  useEffect(() => { load().catch(() => {}); }, []);

  const submit = async () => {
    if (!prompt.trim()) return;
    await apiFetch('/media/jobs', { method: 'POST', body: JSON.stringify({ kind, prompt: prompt.trim() }) });
    setPrompt('');
    await load();
  };

  return (
    <div className="h-full overflow-y-auto px-6 py-8">
      <div className="max-w-3xl mx-auto space-y-8">
        <header>
          <h1 className="font-display text-2xl font-medium tracking-tight">Media &amp; Voice</h1>
          <p className="text-sm text-[var(--ink-secondary)] mt-1.5">
            Image and video jobs stay honestly disabled until provider credentials and execution are configured. Voice dictation runs manually from Chat.
          </p>
        </header>

        <div className="space-y-3">
          <div className="flex gap-2">
            {(['image', 'video'] as const).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => setKind(k)}
                className={`focus-ring btn-quiet px-3.5 py-1.5 text-xs ${kind === k ? 'bg-[rgba(20,22,27,0.09)] text-[var(--ink-primary)] border-[var(--border-strong)] font-medium' : ''}`}
              >
                {k === 'image' ? 'Image' : 'Video'}
              </button>
            ))}
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Describe the asset..."
              className="focus-ring field flex-1 px-3.5 py-2 text-sm"
            />
            <button type="button" onClick={submit} className="focus-ring btn-primary px-4 py-2 text-xs">
              Queue
            </button>
          </div>
        </div>

        <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
          {jobs.map((j) => (
            <div key={j.id} className="py-3 text-xs">
              <div className="font-medium">
                {j.prompt} <span className="ml-2 font-mono text-[var(--status-warn)]">{j.status}</span>
              </div>
              {j.error_message && <div className="text-[var(--ink-muted)] mt-0.5">{j.error_message}</div>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const ENV_VAR_LABELS: Record<string, string> = {
  nvidia: 'NVIDIA_API_KEY',
  openrouter: 'OPENROUTER_API_KEY',
  groq: 'GROQ_API_KEY',
  cloudflare: 'CLOUDFLARE_API_TOKEN',
  openai: 'OPENAI_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
  gemini: 'GEMINI_API_KEY',
  gemini_cloud: 'GEMINI_CLOUD_API_KEY',
  sarvam: 'SARVAM_API_KEY',
  apinex: 'APINEX_API_KEY',
  deepseek: 'DEEPSEEK_API_KEY',
  custom_openai: 'CUSTOM_OPENAI_API_KEY',
};

interface SettingsViewProps {
  personalities: Personality[];
  prefs: Preferences;
  cloudMode?: boolean;
  onPrefsChanged: (p: Preferences) => void;
  onModelsChanged: () => void;
}

export function SettingsView({
  personalities,
  prefs,
  cloudMode = false,
  onPrefsChanged,
  onModelsChanged,
}: SettingsViewProps) {
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [providerCfg, setProviderCfg] = useState<ProviderConfig>({
    custom_openai_base_url: '',
    custom_openai_name: 'Custom OpenAI-Compatible',
    cloudflare_account_id: '',
  });
  const [integrations, setIntegrations] = useState<IntegrationItem[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerItem[]>([]);
  const [secretInputs, setSecretInputs] = useState<Record<string, string>>({});
  const [discoverMsg, setDiscoverMsg] = useState<Record<string, string>>({});
  const [showMoreProviders, setShowMoreProviders] = useState(false);
  const [mcpName, setMcpName] = useState('');
  const [mcpEndpoint, setMcpEndpoint] = useState('');
  const [banner, setBanner] = useState<string | null>(null);

  const loadAll = async () => {
    const [p, pcfg, ints, mcps] = await Promise.all([
      apiFetch<ProviderStatus[]>('/providers'),
      apiFetch<ProviderConfig>('/providers/config'),
      apiFetch<IntegrationItem[]>('/integrations/status'),
      apiFetch<McpServerItem[]>('/mcp/servers'),
    ]);
    setProviders(p);
    setProviderCfg(pcfg);
    setIntegrations(ints);
    setMcpServers(mcps);
  };

  useEffect(() => { loadAll().catch(() => {}); }, []);

  const connectOpenRouterPkce = async () => {
    try {
      setBanner('Opening OpenRouter authorization...');
      const origin = encodeURIComponent(window.location.origin);
      const res = await apiFetch<{ auth_url: string }>(`/providers/openrouter/oauth/start?origin=${origin}`);
      window.location.assign(res.auth_url);
    } catch (err) {
      setBanner(err instanceof Error ? err.message : 'Unable to start OpenRouter OAuth.');
    }
  };

  const discover = async (pid: string) => {
    setDiscoverMsg((prev) => ({ ...prev, [pid]: 'Checking...' }));
    try {
      const res = await apiFetch<{ verification_status: string; models: unknown[]; error: string | null }>(
        `/providers/${pid}/discover`,
        { method: 'POST' }
      );
      setDiscoverMsg((prev) => ({
        ...prev,
        [pid]: res.error ? res.error : `Connected — ${res.models.length} model(s) discovered.`,
      }));
      await loadAll();
      onModelsChanged();
    } catch (err) {
      setDiscoverMsg((prev) => ({ ...prev, [pid]: err instanceof Error ? err.message : 'Check failed.' }));
    }
  };

  const saveSecret = async (slot: string, alsoDiscover = false) => {
    const val = (secretInputs[slot] || '').trim();
    if (!val) return;
    try {
      await apiFetch(`/providers/${slot}/secret`, { method: 'PUT', body: JSON.stringify({ value: val }) });
      setSecretInputs((prev) => ({ ...prev, [slot]: '' }));
      setBanner(`Saved '${slot}' key in OS Credential Manager.`);
      if (alsoDiscover) {
        await discover(slot);
      } else {
        await loadAll();
        onModelsChanged();
      }
    } catch (err) {
      setBanner(err instanceof Error ? err.message : 'Could not store secret.');
    }
  };

  const saveProviderCfg = async (patch: Partial<ProviderConfig>) => {
    try {
      const updated = await apiFetch<ProviderConfig>('/providers/config', {
        method: 'PUT',
        body: JSON.stringify(patch),
      });
      setProviderCfg(updated);
      setBanner('Saved endpoint settings.');
      await loadAll();
      onModelsChanged();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : 'Invalid endpoint setting.');
    }
  };

  const savePrefs = async (patch: Partial<Preferences>) => {
    onPrefsChanged(await apiFetch<Preferences>('/preferences', { method: 'PUT', body: JSON.stringify(patch) }));
  };

  const addMcp = async () => {
    if (!mcpName.trim() || !mcpEndpoint.trim()) return;
    await apiFetch('/mcp/servers', {
      method: 'POST',
      body: JSON.stringify({ name: mcpName.trim(), transport: 'stdio', endpoint: mcpEndpoint.trim(), requires_approval: true }),
    });
    setMcpName('');
    setMcpEndpoint('');
    await loadAll();
  };

  const primaryOrder = cloudMode ? ['nvidia', 'openrouter'] : ['nvidia', 'openrouter', 'ollama'];
  const primaryProviders = providers
    .filter((p) => primaryOrder.includes(p.id))
    .sort((a, b) => primaryOrder.indexOf(a.id) - primaryOrder.indexOf(b.id));
  const otherProviders = providers.filter((p) => !primaryOrder.includes(p.id) && !(cloudMode && p.id === 'ollama'));

  return (
    <div className="h-full overflow-y-auto px-6 py-8">
      <div className="max-w-3xl mx-auto space-y-10">
        <header>
          <h1 className="font-display text-2xl font-medium tracking-tight">Settings</h1>
          {cloudMode ? (
            <p className="text-sm text-[var(--ink-secondary)] mt-1.5">
              Running in <strong>Cloud mode (Vercel)</strong>. API keys cannot be saved from this web box on serverless Linux — set{' '}
              <code className="font-mono">NVIDIA_API_KEY</code> in{' '}
              <a
                href="https://vercel.com/arnavvv/nexora-/settings/environment-variables"
                target="_blank"
                rel="noreferrer"
                className="text-[var(--accent)] underline underline-offset-2"
              >
                Vercel → Environment Variables
              </a>
              , then click <strong>Deployments → Redeploy</strong>.
            </p>
          ) : (
            <p className="text-sm text-[var(--ink-secondary)] mt-1.5">
              Running locally on your PC with zero extra downloads needed. Paste a free <strong>NVIDIA NIM</strong> key below to unlock Llama, DeepSeek, Mistral, Gemma &amp; Nemotron. Keys live only in OS Credential Manager or <code className="font-mono">.env</code>.
            </p>
          )}
        </header>

        {banner && (
          <div className="panel px-4 py-2.5 text-xs border-[var(--accent-ring)] text-[var(--ink-primary)]">
            {banner}
          </div>
        )}

        {/* Primary Connections (Linear-grade hairline rows!) */}
        <section className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
          {primaryProviders.map((p) => (
            <div key={p.id} className="py-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <JellyOrb
                    hue={p.id === 'nvidia' ? 138 : p.id === 'ollama' ? 186 : 328}
                    size={46}
                    shape={p.id === 'nvidia' ? 'crown' : p.id === 'ollama' ? 'sprout' : 'ears'}
                    prop={p.id === 'nvidia' ? 'check' : p.id === 'ollama' ? 'specs' : 'headphones'}
                    mood={p.verification_status === 'reachable' || p.configured ? 'ready' : 'idle'}
                  />
                  <div>
                    <div className="text-sm font-medium">
                      {p.label}
                      {p.id === 'nvidia' && (
                        <span className="ml-2 text-xs text-[var(--status-ok)]">Recommended</span>
                      )}
                    </div>
                    <div className="text-xs text-[var(--ink-muted)] flex items-center gap-1.5 mt-0.5">
                      <span
                        className="w-1.5 h-1.5 rounded-full inline-block"
                        style={{
                          background:
                            p.verification_status === 'reachable' || p.configured
                              ? 'var(--status-ok)'
                              : p.verification_status === 'error'
                                ? 'var(--status-err)'
                                : 'var(--ink-muted)',
                        }}
                      />
                      <span>{p.verification_status.replace(/_/g, ' ')}</span>
                      {p.secret_source !== 'none' && <span className="text-[var(--ink-secondary)]">({p.secret_source})</span>}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  {p.supports_oauth_pkce && (
                    <button type="button" onClick={connectOpenRouterPkce} className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs">
                      <KeyRound className="w-3.5 h-3.5" /> Connect OpenRouter
                    </button>
                  )}
                  <button type="button" onClick={() => discover(p.id)} className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3 py-1.5 text-xs">
                    <RefreshCw className="w-3.5 h-3.5" /> Discover
                  </button>
                </div>
              </div>

              {(discoverMsg[p.id] || p.last_error) && (
                <div className="text-xs text-[var(--ink-secondary)] pl-11">
                  {discoverMsg[p.id] || p.last_error}
                </div>
              )}

              {p.id === 'nvidia' && (
                <div className="space-y-2 pl-11">
                  {cloudMode ? (
                    <div className="text-xs text-[var(--ink-secondary)]">
                      {p.configured ? (
                        <span className="text-[var(--status-ok)]">
                          Detected <code className="font-mono">NVIDIA_API_KEY</code> from environment. Click <strong>Discover</strong> to verify live models.
                        </span>
                      ) : (
                        <>
                          Add <code className="font-mono">NVIDIA_API_KEY</code> (Production + Preview) in{' '}
                          <a
                            href="https://vercel.com/arnavvv/nexora-/settings/environment-variables"
                            target="_blank"
                            rel="noreferrer"
                            className="text-[var(--accent)] underline underline-offset-2"
                          >
                            Vercel → Environment Variables
                          </a>
                          , then click <strong>Redeploy</strong>.
                        </>
                      )}
                    </div>
                  ) : (
                    <>
                      <div className="flex gap-2">
                        <input
                          type="password"
                          placeholder="Paste your NVIDIA NIM API key (nvapi-...)"
                          value={secretInputs.nvidia || ''}
                          onChange={(e) => setSecretInputs((prev) => ({ ...prev, nvidia: e.target.value }))}
                          onKeyDown={(e) => e.key === 'Enter' && saveSecret('nvidia', true)}
                          className="focus-ring field flex-1 px-3 py-1.5 text-xs font-mono"
                        />
                        <button type="button" onClick={() => saveSecret('nvidia', true)} className="focus-ring btn-primary px-3.5 text-xs">
                          Save &amp; Discover
                        </button>
                      </div>
                      <div className="text-[11px] text-[var(--ink-muted)]">
                        Get or rotate a free key at{' '}
                        <a href="https://build.nvidia.com" target="_blank" rel="noreferrer" className="text-[var(--accent)] underline underline-offset-2">
                          build.nvidia.com
                        </a>{' '}
                        (no credit card, prototyping rate limit up to ~40 RPM). Saved straight to Windows Credential Manager.
                      </div>
                    </>
                  )}
                </div>
              )}

              {p.id === 'openrouter' && (
                <div className="space-y-2 pl-11">
                  {cloudMode ? (
                    <div className="text-xs text-[var(--ink-secondary)]">
                      {p.configured ? (
                        <span className="text-[var(--status-ok)]">
                          Detected <code className="font-mono">OPENROUTER_API_KEY</code> from environment.
                        </span>
                      ) : (
                        <>
                          Optional: add <code className="font-mono">OPENROUTER_API_KEY</code> in Vercel Environment Variables and Redeploy.
                        </>
                      )}
                    </div>
                  ) : (
                    <>
                      <div className="flex gap-2">
                        <input
                          type="password"
                          placeholder="Or paste an OpenRouter API key"
                          value={secretInputs.openrouter || ''}
                          onChange={(e) => setSecretInputs((prev) => ({ ...prev, openrouter: e.target.value }))}
                          className="focus-ring field flex-1 px-3 py-1.5 text-xs"
                        />
                        <button type="button" onClick={() => saveSecret('openrouter', true)} className="focus-ring btn-quiet px-3.5 text-xs">
                          Save
                        </button>
                      </div>
                      <div className="text-[11px] text-[var(--ink-muted)]">
                        If browser sign-in gets blocked, create a free key at{' '}
                        <a href="https://openrouter.ai/keys" target="_blank" rel="noreferrer" className="text-[var(--accent)] underline underline-offset-2">
                          openrouter.ai/keys
                        </a>{' '}
                        and paste it above (saved straight to Windows Credential Manager).
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          ))}
        </section>

        {/* More Providers */}
        <section className="space-y-3">
          <button
            type="button"
            onClick={() => setShowMoreProviders((v) => !v)}
            className="focus-ring w-full flex items-center justify-between text-sm font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
          >
            <span>More providers (Groq, Gemini, Cloudflare, OpenAI, Anthropic, Custom URL)</span>
            <span className="text-xs text-[var(--ink-muted)]">{showMoreProviders ? 'Hide' : 'Show'}</span>
          </button>
          {showMoreProviders && (
            <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
              {otherProviders.map((p) => (
                <div key={p.id} className="py-3 space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="w-44 text-xs font-medium">{p.label}</div>
                    {cloudMode ? (
                      <div className="flex-1 min-w-40 text-[11px] font-mono text-[var(--ink-muted)]">
                        {ENV_VAR_LABELS[p.id] || p.id.toUpperCase()} (
                        {p.configured
                          ? 'set'
                          : p.secret_source !== 'none'
                            ? 'key set · missing URL/ID'
                            : 'not set in Vercel env'}
                        )
                      </div>
                    ) : (
                      <>
                        <input
                          type="password"
                          placeholder={`${p.label} API key`}
                          value={secretInputs[p.id] || ''}
                          onChange={(e) => setSecretInputs((prev) => ({ ...prev, [p.id]: e.target.value }))}
                          className="focus-ring field flex-1 min-w-40 px-2.5 py-1.5 text-xs"
                        />
                        <button type="button" onClick={() => saveSecret(p.id, true)} className="focus-ring btn-quiet px-3 py-1 text-xs">Save</button>
                      </>
                    )}
                    <button type="button" onClick={() => discover(p.id)} className="focus-ring btn-quiet px-3 py-1 text-xs">Test</button>
                  </div>
                  {p.id === 'cloudflare' && (
                    <div className="flex flex-wrap items-center gap-2 pl-0 sm:pl-46">
                      <input
                        type="text"
                        placeholder="Cloudflare Account ID"
                        value={providerCfg.cloudflare_account_id}
                        onChange={(e) => setProviderCfg((prev) => ({ ...prev, cloudflare_account_id: e.target.value }))}
                        className="focus-ring field flex-1 min-w-40 px-2.5 py-1.5 text-xs font-mono"
                      />
                      <button
                        type="button"
                        onClick={() => saveProviderCfg({ cloudflare_account_id: providerCfg.cloudflare_account_id })}
                        className="focus-ring btn-quiet px-3 py-1 text-xs"
                      >
                        Save ID
                      </button>
                    </div>
                  )}
                  {p.id === 'custom_openai' && (
                    <div className="flex flex-wrap items-center gap-2 pl-0 sm:pl-46">
                      <input
                        type="text"
                        placeholder="https://api.example.com/v1"
                        value={providerCfg.custom_openai_base_url}
                        onChange={(e) => setProviderCfg((prev) => ({ ...prev, custom_openai_base_url: e.target.value }))}
                        className="focus-ring field flex-1 min-w-40 px-2.5 py-1.5 text-xs font-mono"
                      />
                      <button
                        type="button"
                        onClick={() => saveProviderCfg({ custom_openai_base_url: providerCfg.custom_openai_base_url })}
                        className="focus-ring btn-quiet px-3 py-1 text-xs"
                      >
                        Save URL
                      </button>
                    </div>
                  )}
                  {(discoverMsg[p.id] || p.note) && (
                    <div className="text-[11px] text-[var(--ink-muted)]">{discoverMsg[p.id] || p.note}</div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Defaults & Privacy */}
        <section className="pt-6 border-t border-[var(--border-subtle)] space-y-4">
          <h2 className="font-display text-base font-medium">FRIDAY defaults &amp; privacy</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <select
              aria-label="Default personality"
              value={prefs.default_personality}
              onChange={(e) => savePrefs({ default_personality: e.target.value })}
              className="focus-ring field px-3 py-2 text-xs"
            >
              {personalities.map((p) => (
                <option key={p.id} value={p.id}>{p.label}</option>
              ))}
            </select>
            <label className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
              <input
                type="checkbox"
                checked={prefs.require_hosted_confirmation}
                onChange={(e) => savePrefs({ require_hosted_confirmation: e.target.checked })}
              />
              Ask before sending data to hosted providers
            </label>
          </div>
          <textarea
            rows={2}
            value={prefs.user_instructions}
            onChange={(e) => onPrefsChanged({ ...prefs, user_instructions: e.target.value })}
            onBlur={() => savePrefs({ user_instructions: prefs.user_instructions })}
            placeholder="Personal instructions for FRIDAY..."
            className="focus-ring field w-full px-3 py-2 text-xs"
          />
        </section>

        {/* Persistent Memory & RAG */}
        <div className="pt-6 border-t border-[var(--border-subtle)]">
          <MemoryPanel />
        </div>

        {/* Optional Accounts, Encrypted BYOK Vault & Cloud Sandbox */}
        <div className="pt-6 border-t border-[var(--border-subtle)]">
          <AccountVaultPanel />
        </div>

        {/* Integrations */}
        <section className="pt-6 border-t border-[var(--border-subtle)] space-y-3">
          <h2 className="font-display text-base font-medium">Integrations</h2>
          <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
            {integrations.map((i) => (
              <div key={i.id} className="py-2.5 flex items-center justify-between gap-3 text-xs">
                <div>
                  <span className="font-medium">{i.label}</span>
                  <span className="ml-2 text-[var(--ink-muted)]">{i.detail}</span>
                </div>
                <span className="text-xs text-[var(--ink-muted)] shrink-0">{i.status.replace(/_/g, ' ')}</span>
              </div>
            ))}
          </div>
        </section>

        {/* MCP Registry */}
        <section className="pt-6 border-t border-[var(--border-subtle)] space-y-3">
          <h2 className="font-display text-base font-medium">MCP registry</h2>
          <p className="text-xs text-[var(--ink-muted)]">Registered servers are never auto-launched or auto-installed.</p>
          <div className="flex gap-2">
            <input type="text" placeholder="Name" value={mcpName} onChange={(e) => setMcpName(e.target.value)} className="focus-ring field w-36 px-2.5 py-1.5 text-xs" />
            <input type="text" placeholder="Command or URL" value={mcpEndpoint} onChange={(e) => setMcpEndpoint(e.target.value)} className="focus-ring field flex-1 px-2.5 py-1.5 text-xs font-mono" />
            <button type="button" onClick={addMcp} className="focus-ring btn-quiet px-3.5 text-xs">Add</button>
          </div>
          {mcpServers.map((s) => (
            <div key={s.name} className="text-xs text-[var(--ink-secondary)]">
              <span className="font-medium text-[var(--ink-primary)]">{s.name}</span> ({s.transport}) — {s.status.replace(/_/g, ' ')}
            </div>
          ))}
        </section>

        {/* Local Data */}
        <section className="pt-6 border-t border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-3 text-xs">
          <span className="text-[var(--ink-muted)]">Stored locally in %LOCALAPPDATA%\Nexora (no API secrets in exports).</span>
          <div className="flex gap-2">
            <a href="/api/v1/data/export" download="nexora-export.json" className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3 py-1.5 text-xs">
              <Download className="w-3.5 h-3.5" /> Export JSON
            </a>
            <button
              type="button"
              onClick={async () => {
                if (!window.confirm('Delete all local conversations?')) return;
                await apiFetch('/data/conversations', { method: 'DELETE' });
                setBanner('Deleted all local conversations.');
              }}
              className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-3 py-1.5 text-xs text-[var(--status-err)]"
            >
              <Trash2 className="w-3.5 h-3.5" /> Purge chats
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
