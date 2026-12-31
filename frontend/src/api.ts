let csrfToken = '';
const AUTH_KEY = 'nexora_access_passcode';
let authToken = typeof window !== 'undefined' ? window.sessionStorage.getItem(AUTH_KEY) || '' : '';

export function setCsrfToken(token: string) {
  csrfToken = token;
}

export function setAuthToken(token: string) {
  authToken = token.trim();
  if (typeof window !== 'undefined') {
    if (authToken) window.sessionStorage.setItem(AUTH_KEY, authToken);
    else window.sessionStorage.removeItem(AUTH_KEY);
  }
}

export function getAuthToken(): string {
  return authToken;
}

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method || 'GET').toUpperCase();
  if (method !== 'GET' && method !== 'HEAD' && csrfToken) {
    headers.set('X-Nexora-CSRF', csrfToken);
  }
  if (authToken) {
    headers.set('Authorization', `Bearer ${authToken}`);
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(`/api/v1${path}`, { credentials: 'same-origin', ...init, headers });
  if (!resp.ok) {
    let payload: unknown = null;
    let msg = `Request failed (${resp.status})`;
    try {
      payload = await resp.json();
      if (payload && typeof payload === 'object' && 'detail' in payload) {
        const d = (payload as { detail: unknown }).detail;
        if (typeof d === 'string') msg = d;
        else if (d && typeof d === 'object' && 'message' in d) msg = String((d as { message: string }).message);
      }
    } catch {
      msg = await resp.text().catch(() => msg);
    }
    throw new ApiError(resp.status, msg, payload);
  }
  const ctype = resp.headers.get('content-type') || '';
  if (ctype.includes('application/json')) {
    return (await resp.json()) as T;
  }
  return (await resp.text()) as T;
}

export interface StreamCallbacks {
  onUserSaved?: (data: { message_id: string; title: string }) => void;
  onMeta?: (data: { provider: string; model: string; hosted: boolean; personality: string; role_agent?: string }) => void;
  onThinking?: (data: { provider: string; model: string; stage?: string }) => void;
  onFallback?: (data: { provider: string; model: string; reason: string }) => void;
  onSquadEvent?: (data: {
    kind: 'tools' | 'plan' | 'drafts';
    difficulty?: string;
    memory_saved?: boolean;
    tools?: Array<{ tool: string; status: string; summary: string }>;
    workers?: Array<{ role: string; subtask: string; status: string; latency_ms?: number | null }>;
  }) => void;
  onDelta?: (text: string) => void;
  onError?: (message: string) => void;
  onDone?: (data: {
    message_id: string;
    status: string;
    provider_used: string | null;
    model_used: string | null;
    usage: { prompt_tokens: number | null; completion_tokens: number | null; total_tokens: number | null; cost_usd: number | null };
    latency_ms: number;
    hosted_disclosed: boolean;
    role_agent?: string | null;
    work_trace?: Record<string, unknown> | null;
  }) => void;
  onHostedDisclosure?: (detail: { provider: string; model: string; has_attachments: boolean; message: string }) => void;
}

export async function streamChat(
  conversationId: string,
  body: Record<string, unknown>,
  signal: AbortSignal,
  cb: StreamCallbacks
): Promise<void> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
  };
  if (csrfToken) headers['X-Nexora-CSRF'] = csrfToken;
  if (authToken) headers['Authorization'] = `Bearer ${authToken}`;

  const resp = await fetch(`/api/v1/conversations/${conversationId}/stream`, {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (resp.status === 409) {
    const json = await resp.json().catch(() => null);
    const detail = json?.detail;
    if (detail?.code === 'HOSTED_DISCLOSURE_REQUIRED') {
      cb.onHostedDisclosure?.(detail);
      return;
    }
    throw new ApiError(409, typeof detail === 'string' ? detail : detail?.message || 'Conflict', json);
  }
  if (!resp.ok || !resp.body) {
    const json = await resp.json().catch(() => null);
    throw new ApiError(resp.status, json?.detail || `Stream failed (${resp.status})`, json);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split('\n\n');
    buffer = frames.pop() || '';
    for (const frame of frames) {
      let event = 'message';
      let dataStr = '';
      for (const line of frame.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim();
        else if (line.startsWith('data:')) dataStr += line.slice(5).trim();
      }
      if (!dataStr) continue;
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(dataStr);
      } catch {
        continue;
      }
      if (event === 'user_saved') cb.onUserSaved?.(parsed as never);
      else if (event === 'meta') cb.onMeta?.(parsed as never);
      else if (event === 'thinking') cb.onThinking?.(parsed as never);
      else if (event === 'fallback') cb.onFallback?.(parsed as never);
      else if (event === 'squad_event') cb.onSquadEvent?.(parsed as never);
      else if (event === 'delta' && typeof parsed.text === 'string') cb.onDelta?.(parsed.text);
      else if (event === 'error' && typeof parsed.message === 'string') cb.onError?.(parsed.message);
      else if (event === 'done') cb.onDone?.(parsed as never);
    }
  }
}

export function hueFromSeed(seed: string): number {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  // Keep hues inside refined iris / indigo / rose-violet / cool-teal palette
  const palette = [278, 262, 245, 294, 315, 224, 198, 286, 330, 172];
  return palette[Math.abs(h) % palette.length];
}
