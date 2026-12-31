import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ArtifactCanvas, extractArtifacts } from './components/ArtifactCanvas';

describe('ArtifactCanvas', () => {
  it('extracts HTML, SVG, Mermaid, and long code snippets', () => {
    const md = [
      '```html\n<h1>Hello</h1>\n```',
      '```mermaid\nflowchart TD\nA[Start] --> B[End]\n```',
      '```svg\n<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>\n```',
      '```py\nprint(1)\nprint(2)\n```',
    ].join('\n\n');
    const items = extractArtifacts(md, 'm1');
    expect(items.map((x) => x.kind)).toEqual(['html', 'mermaid', 'svg']);
  });

  it('renders HTML previews strictly inside sandbox without allow-same-origin', () => {
    render(
      <ArtifactCanvas
        artifact={{ id: 'a1', title: 'HTML Preview', kind: 'html', lang: 'html', code: '<p>Hi</p>' }}
        onClose={() => {}}
      />
    );
    const frame = screen.getByTitle('HTML Preview');
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
  });
});
