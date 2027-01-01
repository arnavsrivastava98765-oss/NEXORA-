import { motion } from 'framer-motion';
import {
  Bot,
  Code2,
  Globe,
  MessageSquare,
  Settings,
  Sparkles,
} from 'lucide-react';
import { Suspense, lazy, useEffect, useRef, useState } from 'react';
import { ApiError, apiFetch, setAuthToken, setCsrfToken } from './api';
import { ChatView } from './components/ChatView';
import { FridayAvatar } from './components/FridayAvatar';

const WorkspaceView = lazy(() =>
  import('./components/WorkspaceView').then((m) => ({ default: m.WorkspaceView }))
);
const AgentsView = lazy(() =>
  import('./components/AgentsView').then((m) => ({ default: m.AgentsView }))
);
const ResearchView = lazy(() =>
  import('./components/ExtraViews').then((m) => ({ default: m.ResearchView }))
);
const MediaView = lazy(() =>
  import('./components/ExtraViews').then((m) => ({ default: m.MediaView }))
);
const SettingsView = lazy(() =>
  import('./components/ExtraViews').then((m) => ({ default: m.SettingsView }))
);
import type {
  NavSection,
  Personality,
  Preferences,
  ProjectInfo,
  RankedModel,
  RoutingMode,
  SessionInfo,
} from './types';

const NAV_ITEMS: Array<{ id: NavSection; label: string; icon: typeof MessageSquare }> = [
  { id: 'chat', label: 'Chat', icon: MessageSquare },
  { id: 'workspace', label: 'Workspace', icon: Code2 },
  { id: 'agents', label: 'Agents', icon: Bot },
  { id: 'research', label: 'Research', icon: Globe },
  { id: 'media', label: 'Media', icon: Sparkles },
  { id: 'settings', label: 'Settings', icon: Settings },
];

export default function App() {
  const [section, setSection] = useState<NavSection>('chat');
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [personalities, setPersonalities] = useState<Personality[]>([]);
  const [prefs, setPrefs] = useState<Preferences>({
    default_personality: 'signature',
    routing_mode: 'all',
    user_instructions: '',
    role_overrides: {},
    require_hosted_confirmation: true,
  });
  const [rankedModels, setRankedModels] = useState<RankedModel[]>([]);
  const [activeProject, setActiveProject] = useState<ProjectInfo | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [authLocked, setAuthLocked] = useState(false);
  const [passcodeInput, setPasscodeInput] = useState('');
  const [oauthMsg, setOauthMsg] = useState<string | null>(null);
  const [modelsRefreshing, setModelsRefreshing] = useState(false);
  const [modelsStatus, setModelsStatus] = useState<string | null>(null);
  const bootedRef = useRef(false);
  const autoProbingRef = useRef(false);

  const autoProbeNewProviders = async (
    models: RankedModel[],
    untestedProviders: string[],
    mode: RoutingMode
  ) => {
    if (autoProbingRef.current || untestedProviders.length === 0) return;
    const key = `nexora_autoprobed:${[...untestedProviders].sort().join(',')}`;
    try {
      if (window.sessionStorage.getItem(key) === '1') return;
    } catch {
      // ignore storage errors
    }
    autoProbingRef.current = true;
    const targetSet = new Set(untestedProviders);
    const excludeKeys = models
      .filter((m) => !targetSet.has(m.provider))
      .map((m) => `${m.provider}:${m.id}`);
    setModelsStatus(`Auto-testing ${untestedProviders.join(', ')}…`);
    let addedLive = 0;
    try {
      for (let wave = 0; wave < 4; wave += 1) {
        const res = await apiFetch<{
          live_count?: number;
          scanned_keys?: string[];
          results?: Array<{ provider: string; model: string; ok?: boolean }>;
        }>('/models/probe', {
          method: 'POST',
          body: JSON.stringify({
            routing_mode: mode,
            per_provider: 2,
            max_total: 4,
            include_live: false,
            exclude_keys: excludeKeys,
          }),
        });
        const items = res.results || [];
        if (items.length === 0) break;
        for (const it of items) {
          excludeKeys.push(`${it.provider}:${it.model}`);
        }
        addedLive += Number(res.live_count || 0);
      }
      try {
        window.sessionStorage.setItem(key, '1');
      } catch {
        // ignore storage errors
      }
      const refreshed = await apiFetch<{ models: RankedModel[] }>(
        `/models/ranked?role=CHAT&mode=${mode}&refresh=false`
      );
      setRankedModels(refreshed.models);
      setModelsStatus(
        addedLive > 0
          ? `Auto-connected ${untestedProviders.join(', ')} · +${addedLive} live`
          : `Auto-checked ${untestedProviders.join(', ')}`
      );
    } catch {
      setModelsStatus(null);
    } finally {
      autoProbingRef.current = false;
    }
  };

  const loadModels = async (mode: RoutingMode = prefs.routing_mode, refresh = false) => {
    if (refresh) setModelsRefreshing(true);
    try {
      const res = await apiFetch<{
        models: RankedModel[];
        errors?: Record<string, string>;
        untested_providers?: string[];
      }>(`/models/ranked?role=CHAT&mode=${mode}&refresh=${refresh ? 'true' : 'false'}`);
      setRankedModels(res.models);
      const isCloud = Boolean(session?.cloud_mode);
      const errEntries = Object.entries(res.errors || {}).filter(
        ([pid]) => !(isCloud && pid === 'ollama')
      );
      if (refresh) {
        const liveCount = res.models.filter((m) => m.health_state === 'live').length;
        setModelsStatus(
          errEntries.length > 0
            ? `Refreshed · ${res.models.length} models (${liveCount} live) · ${errEntries.length} key notice`
            : `Refreshed · ${res.models.length} models (${liveCount} live)`
        );
      }
      const untested = (res.untested_providers || []).filter(
        (pid) => !(isCloud && pid === 'ollama')
      );
      if (untested.length > 0) {
        void autoProbeNewProviders(res.models, untested, mode);
      }
    } catch {
      if (refresh) setModelsStatus('Could not refresh models — please retry.');
    } finally {
      if (refresh) setModelsRefreshing(false);
    }
  };

  const bootstrap = async () => {
    setBootError(null);
    setAuthLocked(false);
    try {
      const s = await apiFetch<SessionInfo>('/session');
      setCsrfToken(s.csrf_token);
      setSession(s);
      setActiveProject(s.active_project);

      const [pers, pr] = await Promise.all([
        apiFetch<Personality[]>('/personalities'),
        apiFetch<Preferences>('/preferences'),
      ]);
      setPersonalities(pers);
      setPrefs(pr);

      const params = new URLSearchParams(window.location.search);
      const isOpenRouterCallback =
        window.location.pathname === '/oauth/openrouter' || params.get('oauth') === 'openrouter';
      if (isOpenRouterCallback && params.get('code') && params.get('state')) {
        try {
          await apiFetch('/providers/openrouter/oauth/exchange', {
            method: 'POST',
            body: JSON.stringify({ code: params.get('code'), state: params.get('state') }),
          });
          setOauthMsg('OpenRouter connected. Key saved in OS Credential Manager.');
          window.history.replaceState({}, '', '/');
          await loadModels(pr.routing_mode, true);
          return;
        } catch (err) {
          setOauthMsg(err instanceof Error ? err.message : 'OpenRouter sign-in failed.');
        } finally {
          window.history.replaceState({}, '', '/');
        }
      } else if (isOpenRouterCallback && params.get('error')) {
        setOauthMsg(`OpenRouter sign-in cancelled or failed: ${params.get('error')}`);
        window.history.replaceState({}, '', '/');
      }
      await loadModels(pr.routing_mode, false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuthLocked(true);
        return;
      }
      setBootError(err instanceof Error ? err.message : 'Backend unreachable.');
    }
  };

  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    void bootstrap();
  }, []);

  const handleRoutingMode = async (mode: RoutingMode) => {
    const updated = await apiFetch<Preferences>('/preferences', {
      method: 'PUT',
      body: JSON.stringify({ routing_mode: mode }),
    });
    setPrefs(updated);
    await loadModels(mode, false);
  };

  if (authLocked) {
    return (
      <div className="h-full flex items-center justify-center bg-[var(--bg-canvas)] text-[var(--ink-primary)] px-6">
        <div className="panel w-full max-w-sm p-6 space-y-4">
          <div className="flex items-center gap-3">
            <FridayAvatar size={36} state="idle" label="NEXORA FRIDAY lock" />
            <div>
              <h1 className="font-display text-lg font-medium">NEXORA — Access Gate</h1>
              <p className="text-xs text-[var(--ink-muted)]">Enter your NEXORA access passcode to unlock FRIDAY.</p>
            </div>
          </div>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!passcodeInput.trim()) return;
              setAuthToken(passcodeInput);
              setPasscodeInput('');
              void bootstrap();
            }}
          >
            <input
              type="password"
              value={passcodeInput}
              onChange={(e) => setPasscodeInput(e.target.value)}
              placeholder="Access passcode"
              className="focus-ring field w-full px-3.5 py-2 text-sm font-mono"
            />
            <button type="submit" className="focus-ring btn-primary w-full py-2 text-sm">
              Unlock
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="h-full flex stage-backdrop text-[var(--ink-primary)] overflow-hidden">
      {/* Sculpted Dark Graphite Navigation Rail — intentional white + dark studio contrast */}
      <nav
        aria-label="Primary navigation"
        className="w-14 sm:w-[196px] shrink-0 border-r border-[var(--bg-rail-border)] bg-[var(--bg-rail)] text-[var(--ink-on-dark)] flex flex-col justify-between py-4 px-2 sm:px-3"
      >
        <div className="space-y-6">
          <button
            type="button"
            onClick={() => setSection('chat')}
            aria-label="NEXORA FRIDAY Home"
            className="focus-ring w-full flex items-center justify-center sm:justify-start gap-2.5 px-1 sm:px-2 py-1"
          >
            <FridayAvatar size={26} state="idle" label="NEXORA FRIDAY logo" />
            <span className="hidden sm:inline font-display font-semibold text-[15px] tracking-tight text-[#f8f7f4]">
              NEXORA
            </span>
          </button>

          <div className="flex flex-col gap-0.5">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = section === item.id;
              return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                aria-label={item.label}
                aria-current={active ? 'page' : undefined}
                className={`focus-ring relative w-full flex items-center justify-center sm:justify-start gap-2.5 rounded-lg px-2 sm:px-2.5 py-2 text-[13px] transition-colors ${
                  active ? 'text-[#f8f7f4] font-medium' : 'text-[var(--ink-on-dark-muted)] hover:text-[#f8f7f4]'
                }`}
              >
                {active && (
                  <motion.span
                    layoutId="nav-active-pill"
                    transition={{ type: 'spring', stiffness: 460, damping: 36 }}
                    className="absolute inset-0 rounded-lg bg-[var(--bg-rail-active)]"
                    aria-hidden="true"
                  />
                )}
                <Icon className={`relative z-10 w-4 h-4 shrink-0 ${active ? 'text-[#f8f7f4]' : 'text-[var(--ink-on-dark-muted)]'}`} />
                <span className="relative z-10 hidden sm:inline">{item.label}</span>
              </button>
              );
            })}
          </div>
        </div>

        <div className="px-1 sm:px-2 pt-3 border-t border-[var(--bg-rail-border)] flex items-center justify-center sm:justify-start gap-2 text-[11px] text-[var(--ink-on-dark-muted)]">
          <span
            className="w-1.5 h-1.5 rounded-full shrink-0"
            style={{ background: bootError ? '#fb7185' : '#4ade80' }}
            title={bootError ? 'Backend offline' : 'Loopback backend online'}
          />
          <span className="hidden sm:inline truncate">
            {bootError ? 'Offline' : session?.cloud_mode ? 'Cloud' : session?.loopback_only ? 'Local' : 'Connected'}
          </span>
        </div>
      </nav>

      {/* Main Canvas */}
      <main className="flex-1 min-w-0 min-h-0 flex flex-col">
        {bootError && (
          <div className="border-b border-[var(--border-subtle)] bg-[rgba(248,113,113,0.08)] px-5 py-2 text-xs text-[var(--status-err)]">
            {bootError}
          </div>
        )}
        {oauthMsg && (
          <div className="border-b border-[var(--border-subtle)] bg-[var(--accent-soft)] px-5 py-2 text-xs flex items-center justify-between gap-3">
            <span>{oauthMsg}</span>
            <button type="button" onClick={() => setOauthMsg(null)} className="text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]">
              Dismiss
            </button>
          </div>
        )}

        <div className="flex-1 min-h-0">
          {section === 'chat' && (
            <ChatView
              personalities={personalities}
              defaultPersonality={prefs.default_personality}
              routingMode={prefs.routing_mode}
              onChangeRoutingMode={handleRoutingMode}
              rankedModels={rankedModels}
              onRefreshModels={() => loadModels(prefs.routing_mode, true)}
              modelsRefreshing={modelsRefreshing}
              modelsStatus={modelsStatus}
              onOpenSettings={() => setSection('settings')}
            />
          )}
          <Suspense
            fallback={
              <div className="h-full flex items-center justify-center text-xs text-[var(--ink-muted)]">
                Loading view...
              </div>
            }
          >
            {section === 'workspace' && (
              <WorkspaceView
                activeProject={activeProject}
                onProjectChanged={(p) => setActiveProject(p)}
              />
            )}
            {section === 'agents' && (
              <AgentsView session={session} routingMode={prefs.routing_mode} />
            )}
            {section === 'research' && <ResearchView />}
            {section === 'media' && <MediaView />}
            {section === 'settings' && (
              <SettingsView
                personalities={personalities}
                prefs={prefs}
                cloudMode={Boolean(session?.cloud_mode)}
                onPrefsChanged={setPrefs}
                onModelsChanged={() => loadModels(prefs.routing_mode, true)}
              />
            )}
          </Suspense>
        </div>

        <span
          aria-label="Created by Arnavvv"
          className="hidden sm:block pointer-events-none select-none fixed bottom-2 right-3.5 z-10 text-[10.5px] font-medium tracking-[0.04em] text-[var(--ink-muted)] opacity-75"
        >
          -by Arnavvv
        </span>
      </main>
    </div>
  );
}
