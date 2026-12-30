import {
  Bot,
  Code2,
  Globe,
  MessageSquare,
  Settings,
  Sparkles,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { apiFetch, setCsrfToken } from './api';
import { AgentsView } from './components/AgentsView';
import { ChatView } from './components/ChatView';
import { MediaView, ResearchView, SettingsView } from './components/ExtraViews';
import { FridayAvatar } from './components/FridayAvatar';
import { WorkspaceView } from './components/WorkspaceView';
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
  const [oauthMsg, setOauthMsg] = useState<string | null>(null);
  const bootedRef = useRef(false);

  const loadModels = async (mode: RoutingMode = prefs.routing_mode, refresh = false) => {
    try {
      const res = await apiFetch<{ models: RankedModel[] }>(
        `/models/ranked?role=CHAT&mode=${mode}&refresh=${refresh ? 'true' : 'false'}`
      );
      setRankedModels(res.models);
    } catch {
      // No configured providers yet — handled quietly in UI
    }
  };

  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    (async () => {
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
        setBootError(err instanceof Error ? err.message : 'Backend unreachable on 127.0.0.1:8000.');
      }
    })();
  }, []);

  const handleRoutingMode = async (mode: RoutingMode) => {
    const updated = await apiFetch<Preferences>('/preferences', {
      method: 'PUT',
      body: JSON.stringify({ routing_mode: mode }),
    });
    setPrefs(updated);
    await loadModels(mode, false);
  };

  return (
    <div className="h-full flex bg-[var(--bg-canvas)] text-[var(--ink-primary)] overflow-hidden">
      {/* Quiet Obsidian Navigation Rail (Linear-grade restraint) */}
      <nav
        aria-label="Primary navigation"
        className="w-14 sm:w-[196px] shrink-0 border-r border-[var(--border-subtle)] bg-[var(--bg-rail)] flex flex-col justify-between py-4 px-2 sm:px-3"
      >
        <div className="space-y-6">
          <button
            type="button"
            onClick={() => setSection('chat')}
            aria-label="NEXORA FRIDAY Home"
            className="focus-ring w-full flex items-center justify-center sm:justify-start gap-2.5 px-1 sm:px-2 py-1"
          >
            <FridayAvatar size={26} state="idle" label="NEXORA FRIDAY logo" />
            <span className="hidden sm:inline font-display font-semibold text-[15px] tracking-tight text-[var(--ink-primary)]">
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
                  className={`focus-ring w-full flex items-center justify-center sm:justify-start gap-2.5 rounded-lg px-2 sm:px-2.5 py-2 text-[13px] transition ${
                    active
                      ? 'bg-[rgba(255,255,255,0.07)] text-white font-medium'
                      : 'text-[var(--ink-secondary)] hover:text-white hover:bg-[rgba(255,255,255,0.035)]'
                  }`}
                >
                  <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-[var(--accent)]' : 'text-[var(--ink-muted)]'}`} />
                  <span className="hidden sm:inline">{item.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="px-1 sm:px-2 pt-3 border-t border-[var(--border-subtle)] flex items-center justify-center sm:justify-start gap-2 text-[11px] text-[var(--ink-muted)]">
          <span
            className="w-1.5 h-1.5 rounded-full shrink-0"
            style={{ background: bootError ? 'var(--status-err)' : 'var(--status-ok)' }}
            title={bootError ? 'Backend offline' : 'Loopback backend online'}
          />
          <span className="hidden sm:inline truncate">
            {bootError ? 'Backend offline' : session?.loopback_only ? 'Local · 127.0.0.1' : 'Network'}
          </span>
        </div>
      </nav>

      {/* Main Canvas */}
      <main className="flex-1 min-w-0 min-h-0 flex flex-col">
        {bootError && (
          <div className="border-b border-[var(--border-subtle)] bg-[rgba(248,113,113,0.08)] px-5 py-2 text-xs text-[var(--status-err)]">
            {bootError} Start FastAPI on <code className="font-mono">127.0.0.1:8000</code>.
          </div>
        )}
        {oauthMsg && (
          <div className="border-b border-[var(--border-subtle)] bg-[var(--accent-soft)] px-5 py-2 text-xs flex items-center justify-between gap-3">
            <span>{oauthMsg}</span>
            <button type="button" onClick={() => setOauthMsg(null)} className="text-[var(--ink-secondary)] hover:text-white">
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
              onOpenSettings={() => setSection('settings')}
            />
          )}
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
              onPrefsChanged={setPrefs}
              onModelsChanged={() => loadModels(prefs.routing_mode, true)}
            />
          )}
        </div>
      </main>
    </div>
  );
}
