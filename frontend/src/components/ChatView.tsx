import { useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import {
  AlertTriangle,
  ArrowUp,
  ChevronDown,
  ChevronUp,
  History,
  Image as ImageIcon,
  Layers,
  Mic,
  MicOff,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  Square,
  Trash2,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { apiFetch, hueFromSeed, streamChat } from '../api';
import { useFridayVoice } from '../hooks/useFridayVoice';
import { ArtifactCanvas, extractArtifacts, type ArtifactItem } from './ArtifactCanvas';
import { FridayAvatar } from './FridayAvatar';
import { JellyOrb, type JellyShape } from './JellyOrb';
import { MarkdownView } from './MarkdownView';
import type {
  ChatMessage,
  ConversationDetail,
  ConversationSummary,
  PerformanceMode,
  Personality,
  RankedModel,
  RoutingMode,
  WorkTrace,
} from '../types';

const PERF_MODES: Array<{
  id: PerformanceMode;
  label: string;
  hint: string;
  dot: string;
  textColor: string;
  pillStyle: string;
}> = [
  {
    id: 'normal',
    label: 'Normal',
    hint: 'Balanced routing and everyday depth',
    dot: '#fbbf24',
    textColor: 'text-[#fef3c7]',
    pillStyle: 'bg-[#15171c] shadow-[0_4px_14px_rgba(217,119,6,0.28)]',
  },
  {
    id: 'efficient',
    label: 'Efficient',
    hint: 'Fastest healthy model, tight concise replies',
    dot: '#7dd3fc',
    textColor: 'text-[#f0f9ff]',
    pillStyle: 'bg-[linear-gradient(135deg,#0c4a6e,#0284c7)] shadow-[0_4px_14px_rgba(2,132,199,0.34)]',
  },
  {
    id: 'ultra',
    label: 'Ultra',
    hint: 'Strongest leader, adaptive full squad (up to all 8 bots), deep token budget',
    dot: '#fde68a',
    textColor: 'text-[#fefce8]',
    pillStyle: 'bg-[linear-gradient(135deg,#3b0764,#6d28d9)] shadow-[0_4px_18px_rgba(124,58,237,0.38)]',
  },
];

function readSavedPerfMode(): PerformanceMode {
  if (typeof window === 'undefined') return 'normal';
  const raw = window.localStorage.getItem('nexora_perf_mode');
  return raw === 'efficient' || raw === 'ultra' ? raw : 'normal';
}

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
  modelsRefreshing?: boolean;
  modelsStatus?: string | null;
  onOpenSettings: () => void;
}

export function ChatView({
  personalities,
  defaultPersonality,
  routingMode,
  onChangeRoutingMode,
  rankedModels,
  onRefreshModels,
  modelsRefreshing = false,
  modelsStatus = null,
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
  const [modelSearch, setModelSearch] = useState('');
  const [modelProviderFilter, setModelProviderFilter] = useState<string>('all');
  const [modelHealthFilter, setModelHealthFilter] = useState<'all' | 'live' | 'unverified' | 'issue' | 'utility'>('all');
  const [perfMode, setPerfMode] = useState<PerformanceMode>(readSavedPerfMode);
  const [audioLevel, setAudioLevel] = useState(0);
  const [activeArtifact, setActiveArtifact] = useState<ArtifactItem | null>(null);
  const [openWorkIds, setOpenWorkIds] = useState<Record<string, boolean>>({});
  const [liveWork, setLiveWork] = useState<WorkTrace | null>(null);
  const audioCleanupRef = useRef<(() => void) | null>(null);
  const voice = useFridayVoice(active?.personality || defaultPersonality);
  const combinedAudioLevel = Math.max(audioLevel, voice.speakLevel);

  useEffect(() => () => { audioCleanupRef.current?.(); }, []);

  const selectPerfMode = (next: PerformanceMode) => {
    setPerfMode(next);
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('nexora_perf_mode', next);
    }
  };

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
    setLiveWork(null);

    const ac = new AbortController();
    abortRef.current = ac;
    let draftAccum = '';

    try {
      await streamChat(
        target.id,
        {
          content: text,
          provider: target.provider,
          model: target.model,
          personality: target.personality,
          routing_mode: routingMode,
          performance_mode: perfMode,
          confirm_hosted_transfer: confirmHosted,
        },
        ac.signal,
        {
          onMeta: () => setStreamPhase((p) => (p === 'Reviewing & finalizing...' ? p : 'Thinking...')),
          onThinking: (t) => setStreamPhase(t.stage || 'Reasoning...'),
          onSquadEvent: (ev) => {
            setLiveWork((prev) => ({
              difficulty: ev.difficulty ?? prev?.difficulty,
              memory_saved: ev.memory_saved ?? prev?.memory_saved,
              tools: ev.tools ?? prev?.tools,
              squad: ev.workers ?? prev?.squad,
            }));
          },
          onDelta: (d) => {
            draftAccum += d;
            setStreamPhase('');
            setStreamDraft((prev) => prev + d);
          },
          onHostedDisclosure: (detail) => {
            setActive((prev) =>
              prev ? { ...prev, messages: prev.messages.filter((m) => m.id !== optimisticUser.id) } : prev
            );
            setDisclosure({ ...detail, pendingText: text });
            setStreaming(false);
          },
          onError: (msg) => setErrorMsg(msg),
          onDone: async (donePayload) => {
            setStreaming(false);
            setStreamDraft('');
            setLiveWork(null);
            if (voice.autoSpeak && draftAccum.trim()) {
              voice.speak(draftAccum, donePayload.message_id || 'latest');
            }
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
      audioCleanupRef.current?.();
      audioCleanupRef.current = null;
      setAudioLevel(0);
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
    const stopAudio = () => {
      audioCleanupRef.current?.();
      audioCleanupRef.current = null;
      setAudioLevel(0);
      setListening(false);
    };
    rec.onerror = stopAudio;
    rec.onend = stopAudio;
    recRef.current = rec;
    setListening(true);
    rec.start();

    // Optional live mic amplitude pulse for FRIDAY (only runs while manually dictating!)
    if (navigator.mediaDevices?.getUserMedia && typeof AudioContext !== 'undefined') {
      navigator.mediaDevices
        .getUserMedia({ audio: true })
        .then((stream) => {
          const ctx = new AudioContext();
          const src = ctx.createMediaStreamSource(stream);
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 128;
          src.connect(analyser);
          const buf = new Uint8Array(analyser.frequencyBinCount);
          let alive = true;
          let raf = 0;
          const meter = () => {
            if (!alive) return;
            analyser.getByteTimeDomainData(buf);
            let sum = 0;
            for (let i = 0; i < buf.length; i++) {
              const v = (buf[i] - 128) / 128;
              sum += v * v;
            }
            const rms = Math.sqrt(sum / buf.length);
            setAudioLevel(Math.min(1, rms * 4.5));
            raf = requestAnimationFrame(meter);
          };
          meter();
          audioCleanupRef.current = () => {
            alive = false;
            cancelAnimationFrame(raf);
            stream.getTracks().forEach((t) => t.stop());
            ctx.close().catch(() => {});
          };
        })
        .catch(() => {});
    }
  };

  const activePersonalityId = active?.personality || defaultPersonality;
  const activePersonality = personalities.find((p) => p.id === activePersonalityId) || personalities[0];
  const activePerf = PERF_MODES.find((m) => m.id === perfMode) ?? PERF_MODES[0];
  const isEmpty = !active || (active.messages.length === 0 && !streaming);

  const modeSwitcher = (layoutGroup: string, compact = false) => (
    <div
      role="radiogroup"
      aria-label="FRIDAY performance mode"
      className={`inline-flex items-center rounded-full border border-[rgba(20,22,27,0.12)] bg-[rgba(255,255,255,0.82)] backdrop-blur-md shadow-[0_2px_10px_rgba(20,22,27,0.06)] ${
        compact ? 'p-0.5 gap-0.5' : 'p-1 gap-1'
      }`}
    >
      {PERF_MODES.map((m) => {
        const isOn = perfMode === m.id;
        return (
          <button
            key={m.id}
            type="button"
            role="radio"
            aria-checked={isOn}
            title={m.hint}
            onClick={() => selectPerfMode(m.id)}
            className={`focus-ring relative inline-flex items-center gap-1.5 rounded-full font-medium whitespace-nowrap transition-colors cursor-pointer ${
              compact ? 'px-2.5 py-1 text-[11px]' : 'px-3.5 py-1.5 text-[12px]'
            } ${isOn ? m.textColor : 'text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'}`}
          >
            {isOn && (
              <motion.span
                layoutId={layoutGroup}
                transition={{ type: 'spring', stiffness: 440, damping: 34 }}
                className={`absolute inset-0 rounded-full ${m.pillStyle}`}
                aria-hidden="true"
              />
            )}
            <span
              aria-hidden="true"
              className="relative z-10 w-1.5 h-1.5 rounded-full shrink-0"
              style={{
                background: isOn ? m.dot : m.id === 'normal' ? '#d97706' : m.id === 'efficient' ? '#0284c7' : '#7c3aed',
                opacity: isOn ? 1 : 0.72,
              }}
            />
            <span className="relative z-10">{m.label}</span>
          </button>
        );
      })}
    </div>
  );

  const composerEl = (
    <div className="w-full max-w-2xl mx-auto">
      {active && active.attachments.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px]">
          {active.attachments.map((a) => (
            <span key={a.id} className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-0.5 font-mono text-[var(--ink-secondary)]">
              {a.is_image ? <ImageIcon className="w-3 h-3 text-[var(--accent)]" /> : <Paperclip className="w-3 h-3" />}
              {a.filename}
            </span>
          ))}
        </div>
      )}
      {voiceNote && <div className="mb-1.5 text-[11px] text-[var(--ink-muted)] px-1">{voiceNote}</div>}

      <div
        className="composer-shell flex items-end gap-1.5 px-2.5 py-2"
        onDragOver={(e) => {
          if (e.dataTransfer?.types?.includes('Files')) e.preventDefault();
        }}
        onDrop={(e) => {
          const f = e.dataTransfer?.files?.[0];
          if (f) {
            e.preventDefault();
            handleUpload(f);
          }
        }}
      >
        <input
          ref={fileRef}
          type="file"
          accept=".txt,.md,.json,.py,.ts,.tsx,.js,.jsx,.css,.html,.csv,.yaml,.yml,.toml,.sql,.log,.png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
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
          aria-label="Attach text file or screenshot image"
          title="Attach text file or screenshot (or paste/drop image)"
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
          onPaste={(e) => {
            const item = Array.from(e.clipboardData?.items || []).find((i) => i.type.startsWith('image/'));
            if (item) {
              const file = item.getAsFile();
              if (file) {
                e.preventDefault();
                handleUpload(new File([file], `pasted-${Date.now()}.png`, { type: file.type || 'image/png' }));
              }
            }
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              sendMessage();
            }
          }}
          placeholder="Ask FRIDAY..."
          aria-label="Message FRIDAY"
          className="flex-1 min-w-0 resize-none bg-transparent py-2 text-[14px] sm:text-[14.5px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] placeholder:truncate outline-none max-h-36"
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

      {/* Main Stage — full-bleed cyclorama wraps header + hero seamlessly when empty */}
      <div
        data-mode={perfMode}
        className={`relative flex-1 flex flex-col min-w-0 min-h-0 ${isEmpty ? 'hero-cyclorama' : ''}`}
      >
        {/* Ultra-slim Minimal Header — floats seamlessly over dark sweep on empty hero */}
        <header
          className={`relative z-30 h-14 shrink-0 px-3 sm:px-5 flex items-center justify-between gap-2 ${
            isEmpty ? 'hero-header-on-dark' : 'border-b border-[var(--border-subtle)]'
          }`}
        >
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
            {voice.supported && (
              <button
                type="button"
                onClick={voice.toggleAutoSpeak}
                aria-label={voice.autoSpeak ? 'Mute FRIDAY voice' : 'Enable FRIDAY auto-speak voice'}
                title={voice.autoSpeak ? 'FRIDAY voice replies ON' : 'FRIDAY voice replies OFF'}
                className={`focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 py-1.5 text-xs whitespace-nowrap shrink-0 ${
                  voice.autoSpeak ? 'border-[rgba(20,22,27,0.28)]' : ''
                }`}
              >
                {voice.autoSpeak ? <Volume2 className="w-3.5 h-3.5 shrink-0" /> : <VolumeX className="w-3.5 h-3.5 shrink-0" />}
              </button>
            )}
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

            {/* Floating frosted-porcelain Full Ranked Model Directory (ALL models #1..#N, 60fps) */}
            {showModelPicker && (() => {
              const provLabel = (p: string) =>
                p === 'custom_openai'
                  ? 'xAI / Custom'
                  : p === 'nvidia'
                    ? 'NVIDIA'
                    : p === 'openai'
                      ? 'OpenAI'
                      : p === 'gemini'
                        ? 'Gemini'
                        : p === 'gemini_cloud'
                          ? 'Gemini Cloud'
                          : p === 'groq'
                          ? 'Groq'
                          : p === 'openrouter'
                            ? 'OpenRouter'
                            : p === 'anthropic'
                              ? 'Anthropic'
                              : p === 'sarvam'
                                ? 'Sarvam AI'
                                : p === 'apinex'
                                  ? 'APInex'
                                  : p === 'deepseek'
                                    ? 'DeepSeek'
                                    : p === 'cloudflare'
                                      ? 'Cloudflare'
                                      : p;
              const provCounts = new Map<string, number>();
              let liveCount = 0;
              let unverifiedCount = 0;
              let issueCount = 0;
              let utilityCount = 0;
              let chatTotal = 0;
              for (const rm of rankedModels) {
                if (rm.is_utility) {
                  utilityCount += 1;
                  continue;
                }
                chatTotal += 1;
                provCounts.set(rm.provider, (provCounts.get(rm.provider) ?? 0) + 1);
                const hs = rm.health_state || 'unverified';
                if (hs === 'live') liveCount += 1;
                else if (hs === 'cooldown' || hs === 'dead') issueCount += 1;
                else unverifiedCount += 1;
              }
              const activeHealthTab = modelHealthFilter;
              const provList = Array.from(provCounts.entries()).sort((a, b) => b[1] - a[1]);
              const qLow = modelSearch.trim().toLowerCase();
              const useStrengthRanking = activeHealthTab === 'all';
              const filteredModels = rankedModels
                .filter((rm) => {
                  if (activeHealthTab === 'utility') {
                    if (!rm.is_utility) return false;
                  } else {
                    if (rm.is_utility) return false;
                    const hs = rm.health_state || 'unverified';
                    if (activeHealthTab === 'live' && hs !== 'live') return false;
                    if (activeHealthTab === 'unverified' && hs !== 'unverified') return false;
                    if (activeHealthTab === 'issue' && hs !== 'cooldown' && hs !== 'dead') return false;
                  }
                  if (modelProviderFilter !== 'all' && rm.provider !== modelProviderFilter) return false;
                  if (!qLow) return true;
                  return (
                    rm.display_name.toLowerCase().includes(qLow) ||
                    rm.id.toLowerCase().includes(qLow) ||
                    rm.provider.toLowerCase().includes(qLow) ||
                    String(useStrengthRanking ? (rm.strength_rank ?? rm.rank) : rm.rank) === qLow
                  );
                })
                .sort((a, b) =>
                  useStrengthRanking
                    ? (a.strength_rank ?? a.rank) - (b.strength_rank ?? b.rank)
                    : a.rank - b.rank
                );
              const errBadge = (k?: string | null) =>
                k === 'quota_429'
                  ? '429 Limit'
                  : k === 'billing_402'
                    ? '402 Credits'
                    : k === 'forbidden_403'
                      ? '403 Denied'
                      : k === 'auth_401'
                        ? '401 Key'
                        : k === 'not_found_404'
                          ? '404 Dead'
                          : k === 'not_enabled_400'
                            ? '400 Disabled'
                            : k === 'timeout'
                              ? 'Timeout'
                              : k === 'empty'
                                ? 'Empty'
                                : '';

              return (
                <div
                  role="dialog"
                  aria-label="Model selector"
                  className="popover-in absolute right-0 top-[calc(100%+10px)] z-40 w-[min(640px,calc(100vw-1.5rem))] rounded-2xl border border-[var(--border-strong)] bg-[rgba(255,255,255,0.97)] backdrop-blur-xl shadow-[0_24px_60px_rgba(20,22,27,0.2)] p-3.5 sm:p-4 flex flex-col max-h-[76vh]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5 shrink-0">
                    <div>
                      <div className="text-xs font-semibold text-[var(--ink-primary)] tabular-nums">
                        {chatTotal} Chat Models{utilityCount > 0 ? ` · ${utilityCount} non-chat` : ''} · Ranked #1 to #{rankedModels.length}
                      </div>
                      <div className="text-[11px] text-[var(--ink-muted)]">
                        {useStrengthRanking
                          ? 'Strength Ranking · Strongest AI models first (all providers, regardless of live status)'
                          : activeHealthTab === 'live'
                            ? 'Live Ranking · Working right now (exact FRIDAY auto-router order)'
                            : 'Score 0–100 · Live & reliability order'}
                        {modelsStatus && (
                          <span className="ml-2 text-emerald-700 font-medium">· {modelsStatus}</span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <select
                        aria-label="Mobile routing filter"
                        value={routingMode}
                        onChange={(e) => onChangeRoutingMode(e.target.value as RoutingMode)}
                        className="focus-ring btn-quiet sm:hidden px-2 py-1 text-[11px]"
                      >
                        <option value="all">All</option>
                        <option value="free_only">Free</option>
                        <option value="local_only">Local</option>
                      </select>
                      <button
                        type="button"
                        onClick={onRefreshModels}
                        disabled={modelsRefreshing}
                        className="focus-ring btn-quiet inline-flex items-center gap-1 px-2.5 py-1 text-[11px] disabled:opacity-60"
                      >
                        <RefreshCw className={`w-3 h-3 ${modelsRefreshing ? 'animate-spin' : ''}`} /> {modelsRefreshing ? 'Refreshing' : 'Refresh'}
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
                    <>
                      {/* Search + provider filter chips */}
                      <div className="space-y-2 mb-2.5 shrink-0">
                        <div className="relative">
                          <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)]" />
                          <input
                            type="text"
                            value={modelSearch}
                            onChange={(e) => setModelSearch(e.target.value)}
                            placeholder={`Search all ${rankedModels.length} models by name, provider, or rank...`}
                            aria-label="Search ranked models"
                            className="focus-ring field w-full pl-8 pr-3 py-1.5 text-xs"
                          />
                        </div>
                        {/* Health tabs — default All Chat so 170+ ready models are NEVER hidden */}
                        <div className="flex flex-wrap items-center gap-1">
                          {(
                            [
                              ['all', `All Chat (${chatTotal})`],
                              ['live', `Live (${liveCount})`],
                              ['unverified', `Ready / Untested (${unverifiedCount})`],
                              ['issue', `Cooldown / Dead (${issueCount})`],
                              ...(utilityCount > 0 ? ([['utility', `Non-Chat (${utilityCount})`]] as const) : []),
                            ] as const
                          ).map(([tabId, label]) => (
                            <button
                              key={tabId}
                              type="button"
                              onClick={() => setModelHealthFilter(tabId)}
                              className={`focus-ring rounded-full px-2.5 py-0.5 text-[10.5px] font-semibold border transition tabular-nums ${
                                activeHealthTab === tabId
                                  ? tabId === 'live'
                                    ? 'bg-emerald-700 text-white border-emerald-700'
                                    : tabId === 'issue'
                                      ? 'bg-amber-700 text-white border-amber-700'
                                      : 'bg-[#15171c] text-white border-[#15171c]'
                                  : 'border-[var(--border-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                              }`}
                            >
                              {label}
                            </button>
                          ))}
                        </div>
                        <div className="flex flex-wrap items-center gap-1">
                          <button
                            type="button"
                            onClick={() => setModelProviderFilter('all')}
                            className={`focus-ring rounded-full px-2.5 py-0.5 text-[10.5px] font-medium border transition ${
                              modelProviderFilter === 'all'
                                ? 'bg-[#15171c] text-white border-[#15171c]'
                                : 'border-[var(--border-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                            }`}
                          >
                            All ({chatTotal})
                          </button>
                          {provList.map(([pid, cnt]) => (
                            <button
                              key={pid}
                              type="button"
                              onClick={() => setModelProviderFilter(pid)}
                              className={`focus-ring rounded-full px-2.5 py-0.5 text-[10.5px] font-medium border transition tabular-nums ${
                                modelProviderFilter === pid
                                  ? 'bg-[#15171c] text-white border-[#15171c]'
                                  : 'border-[var(--border-subtle)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
                              }`}
                            >
                              {provLabel(pid)} ({cnt})
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* Auto row */}
                      <button
                        type="button"
                        onClick={() => {
                          updateActive({ provider: 'auto', model: 'auto' });
                          setShowModelPicker(false);
                        }}
                        className={`focus-ring w-full mb-1.5 shrink-0 flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-left transition ${
                          !active || active.provider === 'auto'
                            ? 'border-[rgba(20,22,27,0.3)] bg-[rgba(21,23,28,0.06)]'
                            : 'border-[var(--border-subtle)] hover:bg-[rgba(20,22,27,0.03)]'
                        }`}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <JellyOrb hue={328} size={28} shape="crown" mood={!active || active.provider === 'auto' ? 'ready' : 'idle'} />
                          <div className="min-w-0">
                            <div className="text-xs font-semibold text-[var(--ink-primary)]">Auto (Recommended)</div>
                            <div className="text-[10.5px] text-[var(--ink-muted)] truncate">
                              FRIDAY picks #1 live healthy model &amp; auto-fails over across all {rankedModels.length}
                            </div>
                          </div>
                        </div>
                        {(!active || active.provider === 'auto') && (
                          <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-[#15171c] text-white shrink-0">
                            Active
                          </span>
                        )}
                      </button>

                      {/* Complete scrollable ranked list #1..#N (zero truncation!) */}
                      <div className="flex-1 min-h-0 overflow-y-auto divide-y divide-[var(--border-subtle)] border border-[var(--border-subtle)] rounded-xl bg-white/80">
                        {filteredModels.length === 0 ? (
                          <div className="py-6 text-center text-xs text-[var(--ink-muted)]">
                            No models match &ldquo;{modelSearch}&rdquo;.
                          </div>
                        ) : (
                          filteredModels.map((m) => {
                            const selected = active?.provider === m.provider && active?.model === m.id;
                            const mHue = hueFromSeed(`${m.provider}:${m.id}`);
                            const hs = m.health_state || 'unverified';
                            const dotColor =
                              hs === 'live'
                                ? '#10b981'
                                : hs === 'cooldown'
                                  ? '#f59e0b'
                                  : hs === 'dead'
                                    ? '#ef4444'
                                    : '#94a3b8';
                            const bd = m.score_breakdown;
                            const tipBreakdown = bd
                              ? ` · Cap ${bd.capability} / Eval ${bd.eval} / Live ${bd.health} / Fit ${bd.fit}`
                              : '';
                            const eTag = errBadge(m.last_error_kind);
                            const displayRank = useStrengthRanking ? (m.strength_rank ?? m.rank) : m.rank;
                            const displayScore = useStrengthRanking ? (m.strength_score ?? m.heuristic_score) : m.heuristic_score;
                            const rankColor =
                              displayRank === 1
                                ? '#b45309'
                                : displayRank === 2
                                  ? '#475569'
                                  : displayRank === 3
                                    ? '#9a3412'
                                    : 'var(--ink-muted)';
                            return (
                              <button
                                key={`${m.provider}:${m.id}`}
                                type="button"
                                title={`#${displayRank} ${m.display_name} (${m.provider}) — ${useStrengthRanking ? 'Strength' : 'Live'} ${displayScore}/100 [${hs.toUpperCase()}]${tipBreakdown} · ${m.reasons.join(', ')}`}
                                onClick={() => {
                                  updateActive({ provider: m.provider, model: m.id });
                                  setShowModelPicker(false);
                                }}
                                className={`focus-ring w-full flex items-center gap-2.5 px-3 py-2 text-left transition ${
                                  selected
                                    ? 'bg-[rgba(21,23,28,0.08)]'
                                    : hs === 'dead'
                                      ? 'opacity-65 hover:opacity-100 hover:bg-[rgba(20,22,27,0.03)]'
                                      : 'hover:bg-[rgba(20,22,27,0.035)]'
                                }`}
                              >
                                <span
                                  className="w-9 shrink-0 font-mono text-[11px] font-semibold tabular-nums text-right"
                                  style={{ color: rankColor }}
                                >
                                  #{displayRank}
                                </span>
                                {displayRank <= 10 ? (
                                  <JellyOrb hue={mHue} size={22} shape="mochi" showFace={false} mood={selected ? 'ready' : 'idle'} />
                                ) : (
                                  <span
                                    aria-hidden="true"
                                    className="w-5 h-5 rounded-full shrink-0 border border-black/10"
                                    style={{
                                      background: `radial-gradient(circle at 32% 30%, oklch(0.88 0.12 ${mHue}), oklch(0.66 0.18 ${mHue}))`,
                                    }}
                                  />
                                )}
                                <div className="min-w-0 flex-1">
                                  <div className="flex items-center gap-1.5 min-w-0">
                                    <span
                                      aria-label={`Status ${hs}`}
                                      className="w-1.5 h-1.5 rounded-full shrink-0"
                                      style={{ backgroundColor: dotColor }}
                                    />
                                    <span className={`text-xs truncate ${selected ? 'font-semibold text-[var(--ink-primary)]' : 'font-medium text-[var(--ink-primary)]'}`}>
                                      {m.display_name.split('/').pop()}
                                    </span>
                                    <span className="shrink-0 text-[9.5px] uppercase tracking-wide px-1.5 py-0.5 rounded bg-[rgba(20,22,27,0.05)] text-[var(--ink-muted)] font-mono">
                                      {provLabel(m.provider)}
                                    </span>
                                    {m.tier === 'free' && (
                                      <span className="shrink-0 text-[9.5px] font-mono px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-800">
                                        free
                                      </span>
                                    )}
                                    {eTag && (hs === 'cooldown' || hs === 'dead') && (
                                      <span className="shrink-0 text-[9.5px] font-mono px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-800">
                                        {eTag}
                                      </span>
                                    )}
                                  </div>
                                  <div className="text-[10px] text-[var(--ink-muted)] truncate">
                                    {bd
                                      ? `Cap ${bd.capability} · Eval ${bd.eval} · Live ${bd.health} · Fit ${bd.fit}`
                                      : m.reasons.slice(0, 3).join(' · ')}
                                  </div>
                                </div>
                                <div className="shrink-0 text-right font-mono tabular-nums">
                                  <div className="text-[11px] font-semibold text-[var(--ink-secondary)]">
                                    {displayScore.toFixed(1)}
                                  </div>
                                  {(m.ttft_ms != null || m.avg_latency_ms != null) && (
                                    <div className="text-[9.5px] text-[var(--ink-muted)]">
                                      {Math.round(m.ttft_ms ?? m.avg_latency_ms ?? 0)}ms
                                    </div>
                                  )}
                                </div>
                              </button>
                            );
                          })
                        )}
                      </div>
                      <div className="pt-2 text-[10.5px] text-[var(--ink-muted)] flex items-center justify-between shrink-0 tabular-nums">
                        <span>Showing {filteredModels.length} of {rankedModels.length} models</span>
                        <span>Score combines evals, live reliability &amp; tier hints</span>
                      </div>
                    </>
                  )}
                </div>
              );
            })()}
          </div>
        </header>

        {/* Stage / Thread */}
        {isEmpty ? (
          <div className="flex-1 overflow-y-auto px-4 sm:px-6 flex flex-col items-center justify-start sm:justify-center">
            <div className="w-full max-w-3xl flex flex-col items-center text-center pt-0 pb-5 sm:py-2">
              {/* Full-Cinema FRIDAY: crystal softbox shell + raymarched core + streaks + caustics + 3 Ultra satellites */}
              <div className="-my-12 sm:-my-9 scale-[0.72] sm:scale-100 origin-center pointer-events-none">
                <FridayAvatar
                  size={388}
                  mode={perfMode}
                  audioLevel={combinedAudioLevel}
                  state={streaming || voice.speaking ? 'streaming' : errorMsg ? 'alert' : 'idle'}
                  statusLabel={errorMsg ? 'Active alert' : voice.speaking ? 'Speaking' : streaming ? 'Responding' : 'Standby'}
                  label={`FRIDAY ${activePerf.label} mode cinema core`}
                />
              </div>

              {/* Crisp status tucked cleanly onto bright porcelain daylight (>10:1 contrast) */}
              <div className="inline-flex items-center gap-2 text-[10.5px] font-semibold tracking-[0.2em] uppercase text-[var(--ink-secondary)] mt-4 sm:mt-3 mb-1">
                <span
                  aria-hidden="true"
                  className="w-1.5 h-1.5 rounded-full friday-dot"
                  style={{
                    background: errorMsg
                      ? 'var(--status-err)'
                      : perfMode === 'efficient'
                      ? '#0284c7'
                      : perfMode === 'ultra'
                      ? '#7c3aed'
                      : '#d97706',
                  }}
                />
                <span>{errorMsg ? 'Alert' : streaming ? 'Responding' : `${activePerf.label} mode`}</span>
              </div>

              <h1 className="font-display text-[30px] sm:text-[44px] font-semibold leading-[1.06] tracking-[-0.032em] text-[var(--ink-primary)] mb-1.5 text-balance">
                Hi, I&apos;m FRIDAY.
              </h1>
              <p className="text-[13px] sm:text-[14px] text-[var(--ink-secondary)] max-w-md mb-4">
                {activePersonality?.tagline ?? 'Poised, sharp, playful, sassy & effortlessly self-assured.'}
              </p>

              {/* Real Normal / Efficient / Ultra Performance Switcher */}
              <div className="flex flex-col items-center gap-1.5 mb-5">
                {modeSwitcher('friday-mode-hero')}
                <span className="text-[11px] text-[var(--ink-muted)]">{activePerf.hint}</span>
              </div>

              {/* Floating pure-white tactile command bar */}
              <div className="w-full mb-6 sm:mb-7">{composerEl}</div>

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

              <div className="sm:hidden w-full text-right pr-1 pt-2 text-[10px] font-medium tracking-[0.04em] text-[var(--ink-muted)] opacity-75">
                -by Arnavvv
              </div>
            </div>
          </div>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto px-5 py-8">
              <div className="max-w-3xl mx-auto space-y-6">
                {active!.messages.map((m) => {
                  const artifacts = m.role === 'assistant' ? extractArtifacts(m.content, m.id) : [];
                  const wt = m.work_trace;
                  const hasWork = Boolean(
                    wt && ((wt.squad && wt.squad.length > 0) || (wt.tools && wt.tools.length > 0) || wt.vision_images || wt.memory_saved)
                  );
                  const workOpen = Boolean(openWorkIds[m.id]);
                  const isSpeakingThis = voice.speakingId === m.id && voice.speaking;

                  return (
                    <div
                      key={m.id}
                      className={`flex gap-3.5 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
                    >
                      {m.role !== 'user' && (
                        <FridayAvatar size={28} mode={perfMode} state={isSpeakingThis ? 'streaming' : m.status === 'error' ? 'alert' : 'idle'} className="mt-1" />
                      )}
                      <div
                        className={
                          m.role === 'user'
                            ? 'rounded-2xl bg-[var(--bg-elevated)] border border-[var(--border-subtle)] px-4 py-2.5 max-w-[80%] text-[14.5px] whitespace-pre-wrap'
                            : 'flex-1 min-w-0 max-w-[72ch] space-y-2'
                        }
                      >
                        {m.role === 'user' ? (
                          m.content
                        ) : (
                          <>
                            <MarkdownView content={m.content || (m.error_message ? `Error: ${m.error_message}` : '')} />

                            {(artifacts.length > 0 || hasWork || (voice.supported && m.content)) && (
                              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                {artifacts.slice(0, 3).map((art) => (
                                  <button
                                    key={art.id}
                                    type="button"
                                    onClick={() => setActiveArtifact(art)}
                                    className="focus-ring inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:border-[var(--border-strong)] transition"
                                  >
                                    <Layers className="w-3 h-3 text-[var(--accent)]" />
                                    Open {art.title}
                                  </button>
                                ))}
                                {hasWork && (
                                  <button
                                    type="button"
                                    onClick={() => setOpenWorkIds((p) => ({ ...p, [m.id]: !p[m.id] }))}
                                    className="focus-ring inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[rgba(20,22,27,0.03)] px-2.5 py-1 text-[11px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)] transition"
                                  >
                                    {workOpen ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                                    View work
                                    {wt?.squad && wt.squad.length > 0 ? ` (${wt.squad.length} bots)` : ''}
                                  </button>
                                )}
                                {voice.supported && m.content && (
                                  <button
                                    type="button"
                                    onClick={() => (isSpeakingThis ? voice.stop() : voice.speak(m.content, m.id))}
                                    aria-label={isSpeakingThis ? 'Stop speaking' : 'Read reply aloud'}
                                    className="focus-ring inline-flex items-center gap-1 rounded-full px-2 py-1 text-[11px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)] transition"
                                  >
                                    {isSpeakingThis ? <VolumeX className="w-3 h-3 text-[var(--status-err)]" /> : <Volume2 className="w-3 h-3" />}
                                    {isSpeakingThis ? 'Stop' : 'Speak'}
                                  </button>
                                )}
                              </div>
                            )}

                            {hasWork && workOpen && wt && (
                              <div className="rounded-xl border border-[var(--border-subtle)] bg-[rgba(255,255,255,0.75)] px-3.5 py-2.5 space-y-2 text-[11.5px]">
                                <div className="flex flex-wrap items-center gap-2 text-[10.5px] uppercase tracking-wider text-[var(--ink-muted)]">
                                  <span>{wt.performance_mode || 'normal'} mode</span>
                                  {wt.difficulty && <span>· {wt.difficulty}</span>}
                                  {wt.vision_images ? <span>· {wt.vision_images} image(s)</span> : null}
                                  {wt.memory_saved ? <span className="text-[var(--status-ok)]">· saved to memory</span> : null}
                                </div>
                                {wt.tools && wt.tools.length > 0 && (
                                  <div className="space-y-1">
                                    {wt.tools.map((t, ti) => (
                                      <div key={`${t.tool}-${ti}`} className="flex items-center gap-2 text-[var(--ink-secondary)]">
                                        <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: t.status === 'ok' ? 'var(--status-ok)' : 'var(--ink-muted)' }} />
                                        <span className="font-mono text-[10.5px]">{t.tool}</span>
                                        <span className="text-[var(--ink-muted)] truncate">{t.summary}</span>
                                      </div>
                                    ))}
                                  </div>
                                )}
                                {wt.squad && wt.squad.length > 0 && (
                                  <div className="space-y-1 border-t border-[var(--border-subtle)] pt-1.5">
                                    {wt.squad.map((w, wi) => (
                                      <div key={`${w.role}-${wi}`} className="flex items-start justify-between gap-2">
                                        <div className="min-w-0 flex items-center gap-2">
                                          <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: w.status === 'complete' ? 'var(--status-ok)' : 'var(--status-err)' }} />
                                          <span className="font-semibold text-[10.5px]">{w.role}</span>
                                          <span className="text-[var(--ink-muted)] truncate">{w.subtask}</span>
                                        </div>
                                        {w.latency_ms != null && (
                                          <span className="font-mono text-[10px] text-[var(--ink-muted)] shrink-0 tabular-nums">{w.latency_ms}ms</span>
                                        )}
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </div>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}

                {streaming && (
                  <div className="flex gap-3.5">
                    <FridayAvatar size={28} mode={perfMode} state="streaming" className="mt-1" />
                    <div className="flex-1 min-w-0 max-w-[72ch] space-y-2">
                      {streamDraft ? (
                        <MarkdownView content={streamDraft} />
                      ) : (
                        <div className="space-y-2">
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
                          {liveWork?.squad && liveWork.squad.length > 0 && (
                            <div className="flex flex-wrap gap-1.5 text-[10.5px]">
                              {liveWork.squad.map((w, idx) => (
                                <span key={`${w.role}-${idx}`} className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 text-[var(--ink-secondary)]">
                                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: w.status === 'complete' ? 'var(--status-ok)' : w.status === 'failed' ? 'var(--status-err)' : '#d97706' }} />
                                  {w.role}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                )}
                <div ref={endRef} />
              </div>
            </div>

            <footer className="shrink-0 px-5 py-3.5 border-t border-[var(--border-subtle)] bg-[rgba(244,243,239,0.88)] backdrop-blur-md space-y-2">
              <div className="max-w-2xl mx-auto flex items-center justify-between gap-2">
                {modeSwitcher('friday-mode-footer', true)}
                <span className="hidden sm:inline text-[11px] text-[var(--ink-muted)] truncate">{activePerf.hint}</span>
              </div>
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

      {/* Slide-over Live Artifact Canvas */}
      {activeArtifact && (
        <ArtifactCanvas artifact={activeArtifact} onClose={() => setActiveArtifact(null)} />
      )}
    </div>
  );
}
