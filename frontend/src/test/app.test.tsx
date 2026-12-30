import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { FridayAvatar } from '../components/FridayAvatar';
import { JellyOrb } from '../components/JellyOrb';
import { MarkdownView } from '../components/MarkdownView';

describe('NEXORA UI security & components', () => {
  it('sanitizes XSS payloads in MarkdownView', () => {
    const { container } = render(
      <MarkdownView content={'Hello **Sir**\n\n<script>window.__xss=1</script><img src="x" onerror="alert(1)" />'} />
    );
    expect(container.querySelector('script')).toBeNull();
    const img = container.querySelector('img');
    if (img) {
      expect(img.getAttribute('onerror')).toBeNull();
    }
    expect(screen.getByText('Sir')).toBeInTheDocument();
  });

  it('renders accessible JellyOrb avatar and sleek FridayAvatar commander', () => {
    render(
      <>
        <JellyOrb label="Subordinate jelly bot" hue={284} size={48} mood="happy" />
        <FridayAvatar label="FRIDAY AI commander" size={120} state="streaming" showTelemetry />
      </>
    );
    expect(screen.getByRole('img', { name: 'Subordinate jelly bot' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'FRIDAY AI commander' })).toBeInTheDocument();
  });
});
