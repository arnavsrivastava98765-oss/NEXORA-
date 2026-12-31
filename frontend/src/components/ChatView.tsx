import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowUp,
  History,
  Mic,
  MicOff,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  Square,
  Trash2,
  X,
} from 'lucide-react';
import { apiFetch, hueFromSeed, streamChat } from '../api';
import { FridayAvatar } from './FridayAvatar';
import { JellyOrb, type JellyShape } from './JellyOrb';
import { MarkdownView } from './MarkdownView';
import type {
  ChatMessage,
  ConversationDetail,
  ConversationSummary,
  Personality,
  RankedModel,
  RoutingMode,
} from '../types';

interface SpeechRecLike {
  lang: string;
  interimResults: boolean;
  onresult: ((ev: { results: ArrayLike<{ 0: { transcript: string } }> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

interface ChatViewProps {
  personalities: Personality[];
  defaultPersonality: string;
  routingMode: RoutingMode;
  onChangeRoutingMode: (mode: RoutingMode) => void;
  rankedModels: RankedModel[];
  onRefreshModels: () => void;
  onOpenSettings: () => void;
}

export function ChatView({
  personalities,
  defaultPersonality,
  routingMode,
  onChangeRoutingMode,
  rankedModels,
  onRefreshModels,
  onOpenSettings,
}: ChatViewProps) {
  const [convs, setConvs] = useState<ConversationSummary[]>([]);
  const [searchQ, setSearchQ] = useState('');
  const [active, setActive] = useState<ConversationDetail | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [streamDraft, setStreamDraft] = useState('');
  const [streamPhase, setStreamPhase] = useState<string>('Thinking...');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [disclosure, setDisclosure] = useState<{
    provider: string;
    model: string;
    has_attachments: boolean;
    message: string;
    pendingText: string;
  } | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState<string | null>(null);
  const [showModelPicker, setShowModelPicker] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const recRef = useRef<SpeechRecLike | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const pickerWrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!showModelPicker) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setShowModelPicker(false);
    };
    const onDown = (e: MouseEvent) => {
      if (pickerWrapRef.current && !pickerWrapRef.current.contains(e.target as Node)) {
        setShowModelPicker(false);
      }
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('mousedown', onDown);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('mousedown', onDown);
    };
  }, [showModelPicker]);

  const loadConvs = async (q = searchQ) => {
    const qs = q.trim() ? `?q=${encodeURIComponent(q.trim())}` : '';
    const rows = await apiFetch<ConversationSummary[]>(`/conversations${qs}`);
    setConvs(rows);
  };

  useEffect(() => {
    loadConvs().catch(() => {});
  }, []);

  useEffect(() => {
    const t = setTimeout(() => {
      loadConvs(searchQ).catch(() => {});
    }, 200);
    return () => clearTimeout(t);
  }, [searchQ]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: streaming ? 'auto' : 'smooth' });
  }, [active?.messages.length, streamDraft, streaming]);

  const openConv = async (id: string) => {
    setErrorMsg(null);
    const detail = await apiFetch<ConversationDetail>(`/conversations/${id}`);
    setActive(detail);
    setShowHistory(false);
  };

  const createConv = async (personality = defaultPersonality): Promise<ConversationDetail> => {
    const created = await apiFetch<ConversationSummary>('/conversations', {
      method: 'POST',
      body: JSON.stringify({ title: 'New Conversation', personality, provider: 'auto', model: 'auto' }),
    });
    const detail = await apiFetch<ConversationDetail>(`/conversations/${created.id}`);
    setActive(detail);
    await loadConvs();
    return detail;
  };

  const deleteConv = async (id: string) => {
    await apiFetch(`/conversations/${id}`, { method: 'DELETE' });
    if (active?.id === id) setActive(null);
    await loadConvs();
  };

  const updateActive = async (patch: Partial<Pick<ConversationSummary, 'personality' | 'provider' | 'model' | 'title'>>) => {
    if (!active) return;
    await apiFetch(`/conversations/${active.id}`, { method: 'PATCH', body: JSON.stringify(patch) });
    const detail = await apiFetch<ConversationDetail>(`/conversations/${active.id}`);
    setActive(detail);
    await loadConvs();
  };

  const handleUpload = async (file: File) => {
    let target = active;
    if (!target) target = await createConv();
    const form = new FormData();
    form.append('file', file);
    try {
      await apiFetch(`/conversations/${target.id}/attachments`, { method: 'POST', body: form });
      await openConv(target.id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Attachment upload failed.');
    }
  };

  const sendMessage = async (textOverride?: string, confirmHosted = false) => {
    const text = (textOverride ?? input).trim();
    if (!text || streaming) return;
    setErrorMsg(null);
    setDisclosure(null);

    let target = active;
    if (!target) target = await createConv();

    const optimisticUser: ChatMessage = {
      id: `tmp-${Date.now()}`,
      role: 'user',
      content: text,
      status: 'complete',
    };
    setActive((prev) => (prev ? { ...prev, messages: [...prev.messages, optimisticUser] } : prev));
    if (!textOverride) setInput('');
    setStreaming(true);
    setStreamDraft('');
    setStreamPhase('Thinking...');

    const ac = new AbortController();
    abortRef.current = ac;

    try {
      await streamChat(
        target.id,
        {
          content: text,
          provider: target.provider,
          model: target.model,
          personality: target.personality,
          routing_mode: routingMode,
          confirm_hosted_transfer: confirmHosted,
        },
        ac.signal,
        {
          onMeta: () => setStreamPhase((p) => (p === 'Reviewing & finalizing...' ? p : 'Thinking...')),
          onThinking: (t) => setStreamPhase(t.stage || 'Reasoning...'),
          onDelta: (d) => { setStreamPhase(''); setStreamDraft((prev) => prev + d); },
          onHostedDisclosure: (detail) => {
            setActive((prev) =>
              prev ? { ...prev, messages: prev.messages.filter((m) => m.id !== optimisticUser.id) } : prev
            );
            setDisclosure({ ...detail, pendingText: text });
            setStreaming(false);
          },
          onError: (msg) => setErrorMsg(msg),
          onDone: async () => {
            setStreaming(false);
            setStreamDraft('');
            await openConv(target!.id);
            await loadConvs();
          },
        }
      );
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setErrorMsg(err instanceof Error ? err.message : 'Streaming failed.');
        if ((err as { status?: number }).status === 503 && !textOverride) {
          setInput(text);
        }
      }
      setStreaming(false);
      await openConv(target.id).catch(() => {});
    } finally {
      abortRef.current = null;
    }
  };

  const toggleVoice = () => {
    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecLike;
      webkitSpeechRecognition?: new () => SpeechRecLike;
    };
    const Ctor = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!Ctor) {
      setVoiceNote('Speech recognition is unavailable in this browser.');
      return;
    }
    if (listening && recRef.current) {
      recRef.current.stop();
      setListening(false);
      return;
    }
    setVoiceNote('Listening manually — audio may be processed by your browser vendor.');
    const rec = new Ctor();
    rec.lang = 'en-US';
    rec.interimResults = false;
    rec.onresult = (ev) => {
      const spoken = ev.results?.[0]?.[0]?.transcript || '';
      if (spoken) setInput((prev) => (prev ? `${prev} ${spoken}` : spoken));
    };
    rec.onerror = () => setListening(false);
    rec.onend = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    rec.start();
  };

  const activePersonalityId = active?.personality || defaultPersonality;
  const activePersonality = personalities.find((p) => p.id === activePersonalityId) || personalities[0];
  const isEmpty = !active || (active.messages.length === 0 && !streaming);

  const composerEl = (
    <div className="w-full max-w-2xl mx-auto">
      {active && active.attachments.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px]">
          {active.attachments.map((a) => (
            <span key={a.id} className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-0.5 font-mono text-[var(--ink-secondary)]">
              <Paperclip className="w-3 h-3" />
              {a.filename}
            </span>
          ))}
        </div>
      )}
      {voiceNote && <div className="mb-1.5 text-[11px] text-[var(--ink-muted)] px-1">{voiceNote}</div>}

      <div className="composer-shell flex items-end gap-1.5 px-2.5 py-2">
        <input
          ref={fileRef}
          type="file"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) handleUpload(f);
            e.target.value = '';
          }}
        />
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          aria-label="Attach text file"
          className="focus-ring p-2 rounded-full text-[var(--ink-muted)] hover:text-[var(--ink-primary)] hover:bg-[rgba(20,22,27,0.06)] transition"
        >
          <Paperclip className="w-4 h-4" />
        </button>
        <button
          type="button"
          onClick={toggleVoice}
          aria-label={listening ? 'Stop voice dictation' : 'Start manual voice dictation'}
          className={`focus-ring p-2 rounded-full transition ${
            listening
              ? 'bg-[rgba(190,18,60,0.12)] text-[var(--status-err)]'
              : 'text-[var(--ink-muted)] hover:text-[var(--ink-primary)] hover:bg-[rgba(20,22,27,0.06)]'
          }`}
        >
          {listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
        </button>
        <textarea
          rows={1}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              sendMessage();
            }
          }}
          placeholder="Ask FRIDAY anything..."
          aria-label="Message FRIDAY"
          className="flex-1 resize-none bg-transparent py-2 text-[14.5px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] outline-none max-h-36"
        />
        {streaming ? (
          <button
            type="button"
            onClick={() => abortRef.current?.abort()}
            aria-label="Stop streaming"
            className="focus-ring rounded-full bg-[var(--status-err)] p-2.5 text-white hover:brightness-110 transition"
          >
            <Square className="w-3.5 h-3.5 fill-current" />
          </button>
        ) : (
          <button
            type="button"
            disabled={!input.trim()}
            onClick={() => sendMessage()}
            aria-label="Send message"
            className="focus-ring btn-primary p-2.5"
          >
            <ArrowUp className="w-4 h-4" />
          </button>
        )}
      </div>
    </div>
  );

  return (
    <div className="relative flex h-full min-h-0">
      {/* Slide-out History Drawer — soft frosted light stone panel */}
      {showHistory && (
        <aside className="absolute md:relative inset-y-0 left-0 z-20 w-72 shrink-0 border-r border-[var(--border-subtle)] bg-[rgba(248,247,244,0.96)] backdrop-blur-md flex flex-col">
          <div className="p-3 border-b border-[var(--border-subtle)] flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)]" />
              <input
                type="text"
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
                placeholder="Search chats..."
                aria-label="Search conversations"
                className="focus-ring field w-full pl-8 pr-2.5 py-1.5 text-xs"
              />
            </div>
            <button
              type="button"
              onClick={() => setShowHistory(false)}
              aria-label="Close history"
              className="focus-ring p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-2 space-y-0.5">
            {convs.length === 0 ? (
              <p className="px-3 py-6 text-xs text-[var(--ink-muted)]">No conversations yet.</p>
            ) : (
              convs.map((c) => {
                const p = personalities.find((x) => x.id === c.personality);
                const isAct = active?.id === c.id;
                return (
                  <div
                    key={c.id}
                    onClick={() => openConv(c.id)}
                    className={`group flex items-center gap-2.5 rounded-lg px-2.5 py-2 cursor-pointer transition ${
                      isAct
                        ? 'bg-[rgba(20,22,27,0.08)] text-[var(--ink-primary)]'
                        : 'hover:bg-[rgba(20,22,27,0.045)] text-[var(--ink-secondary)]'
                    }`}
                  >
                    <JellyOrb hue={p?.tint_hue ?? 278} size={18} showFace={false} />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[12.5px] font-medium">{c.title}</div>
                      <div className="text-[11px] text-[var(--ink-muted)]">{c.message_count} messages</div>
                    </div>
                    <button
                      type="button"
                      aria-label={`Delete ${c.title}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        deleteConv(c.id);
                      }}
                      className="focus-ring opacity-0 group-hover:opacity-100 p-1 rounded text-[var(--ink-muted)] hover:text-[var(--status-err)]"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </aside>
      )}

      {/* Main Stage */}
      <div className="relative flex-1 flex flex-col min-w-0 min-h-0">
        {/* Ultra-slim Minimal Header */}
        <header className="relative z-30 h-14 shrink-0 px-3 sm:px-5 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setShowHistory((v) => !v)}
              aria-label="Toggle chat history"
              className="focus-ring btn-quiet inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 text-xs whitespace-nowrap shrink-0"
            >
              <History className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden sm:inline">History</span>
              {convs.length > 0 && <span className="text-[var(--ink-muted)] tabular-nums">{convs.length}</span>}
            </button>
            <button
              type="button"
              onClick={() => createConv().catch((e) => setErrorMsg(e.message))}
              aria-label="New chat"
              className="focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 sm:px-3 py-1.5 text-xs whitespace-nowrap shrink-0"
            >
              <Plus className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden sm:inline">New</span>
            </button>
          </div>

          <div ref={pickerWrapRef} className="relative flex items-center gap-1.5 sm:gap-2 shrink-0">
            <select
              aria-label="Routing filter"
              value={routingMode}
              onChange={(e) => onChangeRoutingMode(e.target.value as RoutingMode)}
              className="focus-ring btn-quiet hidden sm:inline-block px-3 py-1.5 text-xs"
            >
              <option value="all">All models</option>
              <option value="free_only">Free &amp; local</option>
              <option value="local_only">Local only</option>
            </select>
            <button
              type="button"
              aria-expanded={showModelPicker}
              onClick={() => setShowModelPicker((v) => !v)}
              className="focus-ring btn-quiet inline-flex items-center gap-2 px-2.5 sm:px-3 py-1.5 text-xs text-[var(--ink-primary)] whitespace-nowrap shrink-0"
            >
              <JellyOrb hue={active?.provider === 'auto' ? 328 : hueFromSeed(active?.model || 'auto')} size={18} shape="mochi" showFace={false} />
              <span className="tabular-nums sm:hidden">{rankedModels.length > 0 ? rankedModels.length : 'Models'}</span>
              <span className="tabular-nums hidden sm:inline">{rankedModels.length > 0 ? `${rankedModels.length} models` : 'Connect model'}</span>
            </button>

            {/* Floating frosted-porcelain Cute Living Jelly Model Popover (never shifts hero!) */}
            {showModelPicker && (
              <div
                role="dialog"
                aria-label="Model selector"
                className="popover-in absolute right-0 top-[calc(100%+10px)] z-40 w-[min(700px,calc(100vw-4.5rem))] rounded-2xl border border-[var(--border-strong)] bg-[rgba(255,255,255,0.95)] backdrop-blur-xl shadow-[0_24px_60px_rgba(20,22,27,0.18)] p-4 sm:p-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2.5 mb-4">
                  <div className="text-xs text-[var(--ink-secondary)]">
                    Ranked by reported capabilities and real observed reliability.
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      aria-label="Mobile routing filter"
                      value={routingMode}
                      onChange={(e) => onChangeRoutingMode(e.target.value as RoutingMode)}
                      className="focus-ring btn-quiet sm:hidden px-2.5 py-1 text-[11px]"
                    >
                      <option value="all">All models</option>
                      <option value="free_only">Free &amp; local</option>
                      <option value="local_only">Local only</option>
                    </select>
                    <button
                      type="button"
                      onClick={onRefreshModels}
                      className="focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 py-1 text-[11px]"
                    >
                      <RefreshCw className="w-3 h-3" /> Refresh
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowModelPicker(false)}
                      aria-label="Close model picker"
                      className="focus-ring p-1 text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                {rankedModels.length === 0 ? (
                  <div className="flex flex-wrap items-center justify-between gap-3 py-2 text-xs text-[var(--ink-secondary)]">
                    <span>Add a free NVIDIA NIM key (or Gemini, Groq, OpenRouter, or Ollama) in Settings to unlock models.</span>
                    <button type="button" onClick={onOpenSettings} className="focus-ring btn-primary px-3.5 py-1.5 text-xs">
                      Open Settings
                    </button>
                  </div>
                ) : (
                  <div className="grid grid-cols-3 sm:grid-cols-5 md:grid-cols-6 gap-x-1.5 gap-y-3 max-h-[52vh] overflow-y-auto pb-1 pr-1">
                    {(() => {
                      const shapes: JellyShape[] = ['crown', 'mochi', 'ears', 'sprout', 'halo', 'drop', 'cat', 'pebble'];
                      return (
                        <>
                          <button
                            type="button"
                            onClick={() => {
                              updateActive({ provider: 'auto', model: 'auto' });
                              setShowModelPicker(false);
                            }}
                            className={`focus-ring jelly-seat ${!active || active.provider === 'auto' ? 'jelly-seat-active' : ''}`}
                          >
                            <JellyOrb hue={328} size={42} shape="crown" mood={!active || active.provider === 'auto' ? 'ready' : 'idle'} />
                            <span className="text-[11px] font-medium">Auto</span>
                            {(!active || active.provider === 'auto') && (
                              <span
                                className="h-[2.5px] w-6 rounded-full"
                                style={{ background: 'oklch(0.66 0.22 328)' }}
                                aria-hidden="true"
                              />
                            )}
                          </button>
                          {rankedModels.slice(0, 18).map((m, idx) => {
                            const selected = active?.provider === m.provider && active?.model === m.id;
                            const mHue = Math.round(((idx + 1) * 137.508 + 328) % 360);
                            return (
                              <button
                                key={`${m.provider}:${m.id}`}
                                type="button"
                                title={`${m.display_name} — ${m.reasons.join(', ')}`}
                                onClick={() => {
                                  updateActive({ provider: m.provider, model: m.id });
                                  setShowModelPicker(false);
                                }}
                                className={`focus-ring jelly-seat ${selected ? 'jelly-seat-active' : ''}`}
                              >
                                <JellyOrb
                                  hue={mHue}
                                  size={40}
                                  shape={shapes[(idx + 1) % shapes.length]}
                                  variant={idx % 2 === 0 ? 'a' : 'b'}
                                  mood={selected ? 'ready' : 'idle'}
                                  delay={-(idx * 0.45)}
                                />
                                <span className={`text-[11px] max-w-[92px] truncate ${selected ? 'font-medium text-[var(--ink-primary)]' : ''}`}>
                                  {m.display_name.split('/').pop()}
                                </span>
                                {selected && (
                                  <span
                                    className="h-[2px] w-5 rounded-full"
                                    style={{ background: `oklch(0.76 0.16 ${mHue})` }}
                                    aria-hidden="true"
                                  />
                                )}
                              </button>
                            );
                          })}
                        </>
                      );
                    })()}
                  </div>
                )}
              </div>
            )}
          </div>
        </header>

        {/* Stage / Thread */}
        {isEmpty ? (
          <div className="hero-shade flex-1 overflow-y-auto px-4 sm:px-6 flex flex-col items-center justify-center">
            <div className="w-full max-w-3xl flex flex-col items-center text-center py-4 sm:py-8">
              {/* Movie-accurate molten-gold holographic FRIDAY sphere slowly revolving above chat */}
              <div className="-my-4 sm:my-0 scale-[0.76] sm:scale-100 origin-center sm:mb-2">
                <FridayAvatar
                  size={256}
                  state={streaming ? 'streaming' : errorMsg ? 'alert' : 'idle'}
                  statusLabel={errorMsg ? 'Active alert' : streaming ? 'Responding' : 'Standby'}
                  label="FRIDAY molten-gold neural hologram"
                />
              </div>

              {/* Minimal live state indicator tucked quietly beneath the sphere */}
              <div className="inline-flex items-center gap-2 text-[10.5px] font-medium tracking-[0.2em] uppercase text-[var(--ink-muted)] mt-2 mb-1.5">
                <span
                  aria-hidden="true"
                  className="w-1.5 h-1.5 rounded-full friday-dot"
                  style={{ background: errorMsg ? 'var(--status-err)' : streaming ? '#f59e0b' : '#d97706' }}
                />
                <span>{errorMsg ? 'Alert' : streaming ? 'Responding' : 'Standby'}</span>
              </div>

              <h1 className="font-display text-[32px] sm:text-[46px] font-semibold leading-[1.06] tracking-[-0.032em] text-[var(--ink-primary)] mb-2 text-balance">
                Hi, I&apos;m FRIDAY.
              </h1>
              <p className="text-[13.5px] sm:text-[14.5px] text-[var(--ink-secondary)] max-w-md mb-6 sm:mb-7">
                {activePersonality?.tagline ?? 'Poised, sharp, playful, and charming by default.'}
              </p>

              {/* Floating pure-white tactile command bar */}
              <div className="w-full mb-7 sm:mb-8">{composerEl}</div>

              {/* Open-air collectible 3D gummy Jelly Companion mood shelf */}
              <div className="relative w-full max-w-3xl" role="group" aria-label="Personality modes">
                <div className="grid grid-cols-4 sm:flex sm:flex-wrap items-end justify-center gap-x-1 sm:gap-x-3.5 gap-y-2.5 sm:gap-y-3 pb-2.5">
                  {personalities.map((p, idx) => {
                    const shapes: JellyShape[] = ['crown', 'pebble', 'ears', 'sprout', 'mochi', 'cat', 'drop', 'halo'];
                    const candyHues: Record<string, number> = {
                      signature: 328,
                      professional: 222,
                      executive: 50,
                      genius: 172,
                      focus: 140,
                      playful: 28,
                      sassy: 10,
                      flirty: 348,
                    };
                    const pHue = candyHues[p.id] ?? p.tint_hue;
                    const isSel = activePersonalityId === p.id;
                    return (
                      <button
                        key={p.id}
                        type="button"
                        title={p.tagline}
                        onClick={() => (active ? updateActive({ personality: p.id }) : createConv(p.id))}
                        className={`focus-ring jelly-seat ${isSel ? 'jelly-seat-active' : ''}`}
                      >
                        <JellyOrb
                          hue={pHue}
                          size={isSel ? 58 : 48}
                          shape={shapes[idx % shapes.length]}
                          variant={idx % 2 === 0 ? 'a' : 'b'}
                          mood={isSel ? 'ready' : 'idle'}
                          delay={-(idx * 0.55)}
                        />
                        <span className={`text-[11px] sm:text-[11.5px] transition-colors ${isSel ? 'font-semibold text-[var(--ink-primary)]' : 'text-[var(--ink-muted)]'}`}>
                          {p.id === 'signature' ? 'Signature' : p.label}
                        </span>
                        <span
                          className="h-[2.5px] w-6 rounded-full transition-opacity duration-200"
                          style={{
                            background: `oklch(0.68 0.22 ${pHue})`,
                            opacity: isSel ? 1 : 0,
                          }}
                          aria-hidden="true"
                        />
                      </button>
                    );
                  })}
                </div>
                <div
                  className="jelly-shelf-line"
                  style={{
                    background: `linear-gradient(90deg, transparent 0%, oklch(0.66 0.20 ${
                      ({ signature: 328, professional: 222, executive: 50, genius: 172, focus: 140, playful: 28, sassy: 10, flirty: 348 } as Record<string, number>)[activePersonality?.id || 'signature'] ?? 328
                    } / 0.42) 50%, transparent 100%)`,
                  }}
                  aria-hidden="true"
                />
              </div>

              {rankedModels.length === 0 && (
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="focus-ring mt-6 text-xs text-[var(--ink-muted)] hover:text-[var(--ink-primary)] transition-colors underline underline-offset-4 decoration-[rgba(20,22,27,0.28)]"
                >
                  Connect a model in Settings to start chatting
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto px-5 py-8">
              <div className="max-w-3xl mx-auto space-y-6">
                {active!.messages.map((m) => (
                  <div
                    key={m.id}
                    className={`flex gap-3.5 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
                  >
                    {m.role !== 'user' && (
                      <FridayAvatar size={28} state={m.status === 'error' ? 'alert' : 'idle'} className="mt-1" />
                    )}
                    <div
                      className={
                        m.role === 'user'
                          ? 'rounded-2xl bg-[var(--bg-elevated)] border border-[var(--border-subtle)] px-4 py-2.5 max-w-[80%] text-[14.5px] whitespace-pre-wrap'
                          : 'flex-1 min-w-0 max-w-[72ch]'
                      }
                    >
                      {m.role === 'user' ? (
                        m.content
                      ) : (
                        <MarkdownView content={m.content || (m.error_message ? `Error: ${m.error_message}` : '')} />
                      )}
                    </div>
                  </div>
                ))}

                {streaming && (
                  <div className="flex gap-3.5">
                    <FridayAvatar size={28} state="streaming" className="mt-1" />
                    <div className="flex-1 min-w-0 max-w-[72ch]">
                      {streamDraft ? (
                        <MarkdownView content={streamDraft} />
                      ) : (
                        <div className="flex items-center gap-2.5 py-0.5">
                          <div className="inline-flex items-center gap-1.5" aria-hidden="true">
                            <JellyOrb hue={28} size={30} shape="ears" prop="lens" mood="thinking" delay={0} />
                            <JellyOrb hue={172} size={30} shape="sprout" prop="specs" mood="thinking" delay={-0.25} />
                            <JellyOrb hue={328} size={30} shape="halo" prop="shield" mood="thinking" delay={-0.5} />
                          </div>
                          <span className="text-sm text-[var(--ink-secondary)]">
                            {streamPhase || 'Thinking...'}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                )}
                <div ref={endRef} />
              </div>
            </div>

            <footer className="shrink-0 px-5 py-4 border-t border-[var(--border-subtle)] bg-[rgba(244,243,239,0.88)] backdrop-blur-md">
              {composerEl}
            </footer>
          </>
        )}

        {/* Hosted disclosure & errors */}
        {disclosure && (
          <div className="mx-5 mb-3 max-w-2xl self-center w-full panel px-4 py-3 flex flex-wrap items-center justify-between gap-3 border-[rgba(245,185,66,0.35)]">
            <div className="flex items-start gap-2.5 text-xs">
              <AlertTriangle className="w-4 h-4 text-[var(--status-warn)] shrink-0 mt-0.5" />
              <div>
                <div className="font-medium text-[var(--ink-primary)]">Hosted transfer confirmation</div>
                <div className="text-[var(--ink-secondary)] mt-0.5">{disclosure.message}</div>
              </div>
            </div>
            <div className="flex gap-2">
              <button type="button" onClick={() => setDisclosure(null)} className="focus-ring btn-quiet px-3 py-1 text-xs">
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  await apiFetch('/preferences', { method: 'PUT', body: JSON.stringify({ require_hosted_confirmation: false }) }).catch(() => {});
                  await sendMessage(disclosure.pendingText, true);
                }}
                className="focus-ring btn-primary px-3 py-1 text-xs"
              >
                Always allow
              </button>
              <button
                type="button"
                onClick={() => sendMessage(disclosure.pendingText, true)}
                className="focus-ring rounded-full bg-[var(--status-warn)] px-3 py-1 text-xs font-semibold text-[#09090b]"
              >
                Once
              </button>
            </div>
          </div>
        )}

        {errorMsg && (
          <div className="mx-5 mb-3 max-w-2xl self-center w-full panel px-4 py-2.5 text-xs flex items-center justify-between gap-3 border-[rgba(248,113,113,0.35)]">
            <span className="text-[var(--ink-primary)]">{errorMsg}</span>
            <div className="flex items-center gap-2 shrink-0">
              {rankedModels.length === 0 && (
                <button type="button" onClick={onOpenSettings} className="focus-ring btn-primary px-3 py-1 text-[11px]">
                  Connect
                </button>
              )}
              <button type="button" onClick={() => setErrorMsg(null)} aria-label="Dismiss error" className="text-[var(--ink-muted)] hover:text-[var(--ink-primary)]">
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
