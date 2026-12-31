import { Code2, Copy, Download, Eye, Monitor, RefreshCw, Smartphone, X, Check } from 'lucide-react';
import { useMemo, useState } from 'react';

export interface ArtifactItem {
  id: string;
  title: string;
  kind: 'html' | 'svg' | 'mermaid' | 'code';
  lang: string;
  code: string;
}

const PREVIEWABLE_LANGS = new Set(['html', 'htm', 'svg', 'mermaid']);

export function extractArtifacts(markdown: string, prefix = 'art'): ArtifactItem[] {
  const out: ArtifactItem[] = [];
  const fenceRe = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
  let match: RegExpExecArray | null;
  let idx = 0;
  while ((match = fenceRe.exec(markdown || '')) !== null) {
    const lang = (match[1] || 'text').toLowerCase();
    const code = (match[2] || '').trim();
    if (!code) continue;
    const isHtml = lang === 'html' || lang === 'htm' || (/<!doctype html|<html|<body|<div/i.test(code) && lang === 'xml');
    const isSvg = lang === 'svg' || (/^\s*<svg[\s>]/i.test(code) && code.includes('</svg>'));
    const isMermaid = lang === 'mermaid';
    if (isHtml || isSvg || isMermaid || code.split('\n').length >= 6) {
      const kind: ArtifactItem['kind'] = isHtml ? 'html' : isSvg ? 'svg' : isMermaid ? 'mermaid' : 'code';
      const title =
        kind === 'html'
          ? 'HTML Preview'
          : kind === 'svg'
          ? 'SVG Vector'
          : kind === 'mermaid'
          ? 'Mermaid Diagram'
          : `${lang.toUpperCase()} Snippet`;
      out.push({ id: `${prefix}-${idx++}`, title, kind, lang, code });
    }
  }
  return out;
}

function escapeXml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** Zero-dependency safe SVG renderer for basic Mermaid flowcharts & sequence diagrams. */
function renderMermaidSvg(code: string): string {
  const lines = code
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith('%%'));
  const first = (lines[0] || '').toLowerCase();
  const isLR = first.includes(' lr') || first.includes(' rl');
  const body = lines.slice(first.startsWith('flowchart') || first.startsWith('graph') ? 1 : 0);

  const nodes = new Map<string, string>();
  const edges: Array<{ from: string; to: string; label: string }> = [];
  const cleanLabel = (raw: string) => raw.replace(/^[\[\(\{"'`]+|[\]\)\}"'`]+$/g, '').trim();

  for (const line of body) {
    const m = line.match(
      /^([A-Za-z0-9_]+)(?:\s*[\[({"]+([^\]\)}"]*)[\]\)}"]+)?\s*(?:--+>|==+>|-\.+->)\s*(?:\|([^|]+)\|)?\s*([A-Za-z0-9_]+)(?:\s*[\[({"]+([^\]\)}"]*)[\]\)}"]+)?/
    );
    if (m) {
      const [, a, aLab, eLab, b, bLab] = m;
      if (!nodes.has(a) || aLab) nodes.set(a, cleanLabel(aLab || nodes.get(a) || a));
      if (!nodes.has(b) || bLab) nodes.set(b, cleanLabel(bLab || nodes.get(b) || b));
      edges.push({ from: a, to: b, label: (eLab || '').trim() });
    }
  }

  const nodeIds = Array.from(nodes.keys());
  if (nodeIds.length === 0) {
    return `<div style="font-family:Inter,sans-serif;padding:24px;color:#52525b;font-size:13px">Could not parse diagram edges — view source tab for raw Mermaid syntax.</div>`;
  }

  const boxW = 168;
  const boxH = 48;
  const gap = 52;
  const pad = 28;
  const pos = new Map<string, { x: number; y: number }>();

  nodeIds.forEach((id, i) => {
    const col = isLR ? i : 0;
    const row = isLR ? 0 : i;
    pos.set(id, {
      x: pad + col * (boxW + gap),
      y: pad + row * (boxH + gap),
    });
  });

  const width = isLR ? pad * 2 + nodeIds.length * boxW + Math.max(0, nodeIds.length - 1) * gap : pad * 2 + boxW + 120;
  const height = isLR ? pad * 2 + boxH + 80 : pad * 2 + nodeIds.length * boxH + Math.max(0, nodeIds.length - 1) * gap;

  const edgeSvgs = edges
    .map((e) => {
      const p1 = pos.get(e.from);
      const p2 = pos.get(e.to);
      if (!p1 || !p2) return '';
      const x1 = isLR ? p1.x + boxW : p1.x + boxW / 2;
      const y1 = isLR ? p1.y + boxH / 2 : p1.y + boxH;
      const x2 = isLR ? p2.x : p2.x + boxW / 2;
      const y2 = isLR ? p2.y + boxH / 2 : p2.y;
      const mx = (x1 + x2) / 2;
      const my = (y1 + y2) / 2;
      return `
        <line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#475569" stroke-width="1.6" marker-end="url(#arr)" />
        ${e.label ? `<rect x="${mx - 28}" y="${my - 10}" width="56" height="18" rx="9" fill="#ffffff" stroke="#e2e8f0" /><text x="${mx}" y="${my + 3}" text-anchor="middle" font-size="10" font-family="Inter,sans-serif" fill="#475569">${escapeXml(e.label.slice(0, 14))}</text>` : ''}
      `;
    })
    .join('');

  const nodeSvgs = nodeIds
    .map((id) => {
      const p = pos.get(id)!;
      const lbl = escapeXml((nodes.get(id) || id).slice(0, 22));
      return `
        <g>
          <rect x="${p.x}" y="${p.y}" width="${boxW}" height="${boxH}" rx="12" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.4" />
          <text x="${p.x + boxW / 2}" y="${p.y + boxH / 2 + 4}" text-anchor="middle" font-size="12" font-weight="600" font-family="Inter,sans-serif" fill="#15171c">${lbl}</text>
        </g>
      `;
    })
    .join('');

  return `<!doctype html><html><body style="margin:0;background:#f4f3ef;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:12px;">
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="100%" style="max-width:${Math.max(width, 420)}px;height:auto;">
      <defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#475569"/></marker></defs>
      ${edgeSvgs}
      ${nodeSvgs}
    </svg>
  </body></html>`;
}

function buildSandboxSrcDoc(artifact: ArtifactItem): string {
  if (artifact.kind === 'mermaid') {
    return renderMermaidSvg(artifact.code);
  }
  if (artifact.kind === 'svg') {
    return `<!doctype html><html><body style="margin:0;background:#f4f3ef;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:16px;">${artifact.code}</body></html>`;
  }
  if (artifact.kind === 'html') {
    if (/<!doctype|<html/i.test(artifact.code)) return artifact.code;
    return `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font-family:Inter,system-ui,sans-serif;margin:0;padding:20px;background:#ffffff;color:#15171c;}</style></head><body>${artifact.code}</body></html>`;
  }
  return `<!doctype html><html><body style="margin:0;padding:20px;background:#15171c;color:#e2e8f0;font-family:'JetBrains Mono',monospace;font-size:12.5px;white-space:pre-wrap;line-height:1.55;">${escapeXml(artifact.code)}</body></html>`;
}

interface ArtifactCanvasProps {
  artifact: ArtifactItem;
  onClose: () => void;
}

export function ArtifactCanvas({ artifact, onClose }: ArtifactCanvasProps) {
  const canPreview = PREVIEWABLE_LANGS.has(artifact.lang) || artifact.kind !== 'code';
  const [tab, setTab] = useState<'preview' | 'code'>(canPreview ? 'preview' : 'code');
  const [viewport, setViewport] = useState<'desktop' | 'mobile'>('desktop');
  const [refreshKey, setRefreshKey] = useState(0);
  const [copied, setCopied] = useState(false);

  const srcDoc = useMemo(() => buildSandboxSrcDoc(artifact), [artifact]);

  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(artifact.code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      // clipboard unavailable
    }
  };

  const downloadFile = () => {
    const ext = artifact.kind === 'html' ? 'html' : artifact.kind === 'svg' ? 'svg' : artifact.kind === 'mermaid' ? 'mmd' : artifact.lang || 'txt';
    const blob = new Blob([artifact.code], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `nexora-artifact.${ext}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <aside
      aria-label="Live Artifact Canvas"
      className="absolute inset-0 z-30 lg:relative lg:inset-auto lg:w-[46%] xl:w-[44%] shrink-0 border-l border-[var(--border-subtle)] bg-[var(--bg-surface)] flex flex-col shadow-[0_0_40px_rgba(20,22,27,0.12)] lg:shadow-none"
    >
      <div className="h-14 shrink-0 px-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
        <div className="min-w-0 flex items-center gap-2">
          <span className="font-display text-sm font-semibold truncate">{artifact.title}</span>
          <span className="text-[10.5px] font-mono px-2 py-0.5 rounded-full bg-[rgba(20,22,27,0.06)] text-[var(--ink-muted)]">
            {artifact.lang}
          </span>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {canPreview && (
            <div className="inline-flex rounded-full border border-[var(--border-subtle)] p-0.5 mr-1">
              <button
                type="button"
                onClick={() => setTab('preview')}
                className={`focus-ring px-2.5 py-1 text-[11px] rounded-full inline-flex items-center gap-1 ${tab === 'preview' ? 'bg-[#15171c] text-white' : 'text-[var(--ink-muted)]'}`}
              >
                <Eye className="w-3 h-3" /> Preview
              </button>
              <button
                type="button"
                onClick={() => setTab('code')}
                className={`focus-ring px-2.5 py-1 text-[11px] rounded-full inline-flex items-center gap-1 ${tab === 'code' ? 'bg-[#15171c] text-white' : 'text-[var(--ink-muted)]'}`}
              >
                <Code2 className="w-3 h-3" /> Code
              </button>
            </div>
          )}
          {tab === 'preview' && canPreview && (
            <>
              <button
                type="button"
                onClick={() => setViewport((v) => (v === 'desktop' ? 'mobile' : 'desktop'))}
                aria-label="Toggle desktop or mobile preview"
                className="focus-ring p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
              >
                {viewport === 'desktop' ? <Smartphone className="w-3.5 h-3.5" /> : <Monitor className="w-3.5 h-3.5" />}
              </button>
              <button
                type="button"
                onClick={() => setRefreshKey((k) => k + 1)}
                aria-label="Reload preview"
                className="focus-ring p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </>
          )}
          <button
            type="button"
            onClick={copyCode}
            aria-label="Copy artifact code"
            className="focus-ring p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-[var(--status-ok)]" /> : <Copy className="w-3.5 h-3.5" />}
          </button>
          <button
            type="button"
            onClick={downloadFile}
            aria-label="Download artifact"
            className="focus-ring p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
          >
            <Download className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Artifact Canvas"
            className="focus-ring p-1.5 rounded-lg text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-auto bg-[#f4f3ef] flex justify-center">
        {tab === 'preview' && canPreview ? (
          <iframe
            key={refreshKey}
            title={artifact.title}
            sandbox="allow-scripts"
            srcDoc={srcDoc}
            className={`h-full border-0 bg-white transition-all duration-200 ${
              viewport === 'mobile' ? 'w-[390px] max-w-full border-x border-[var(--border-subtle)] shadow-lg' : 'w-full'
            }`}
          />
        ) : (
          <pre className="w-full h-full m-0 p-4 overflow-auto bg-[#15171c] text-[#e2e8f0] font-mono text-[12.5px] leading-relaxed">
            <code>{artifact.code}</code>
          </pre>
        )}
      </div>
    </aside>
  );
}
