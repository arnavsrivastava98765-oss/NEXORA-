import DOMPurify from 'dompurify';
import { marked } from 'marked';
import { Check, Copy } from 'lucide-react';
import { useMemo, useState } from 'react';

marked.setOptions({
  gfm: true,
  breaks: true,
});

interface MarkdownViewProps {
  content: string;
}

/**
 * Safely render untrusted model/file Markdown via marked + strict DOMPurify allowlist.
 * Blocks scripts, event handlers, iframes, javascript: URLs, and raw object/embed tags.
 */
export function MarkdownView({ content }: MarkdownViewProps) {
  const [copied, setCopied] = useState(false);

  const sanitizedHtml = useMemo(() => {
    const rawHtml = marked.parse(content || '', { async: false }) as string;
    return DOMPurify.sanitize(rawHtml, {
      FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'form', 'input', 'textarea', 'button'],
      FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover', 'style'],
      ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i,
    });
  }, [content]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard unavailable in restricted browser context
    }
  };

  return (
    <div className="group relative">
      <div className="friday-md" dangerouslySetInnerHTML={{ __html: sanitizedHtml }} />
      <button
        type="button"
        onClick={handleCopy}
        aria-label="Copy message text"
        className="focus-ring opacity-0 group-hover:opacity-100 focus:opacity-100 transition-opacity absolute -top-2 -right-2 inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] shadow-sm"
      >
        {copied ? <Check className="w-3 h-3 text-[var(--status-ok)]" /> : <Copy className="w-3 h-3" />}
        {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  );
}
