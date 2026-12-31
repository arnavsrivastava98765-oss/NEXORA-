import { useCallback, useEffect, useRef, useState } from 'react';

function stripMarkdownForSpeech(raw: string): string {
  return (raw || '')
    .replace(/```[\s\S]*?```/g, ' Code block omitted. ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]+\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/[*_~>]+/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim()
    .slice(0, 1200);
}

const VOICE_TUNING: Record<string, { rate: number; pitch: number }> = {
  signature: { rate: 1.03, pitch: 1.02 },
  professional: { rate: 1.0, pitch: 0.98 },
  executive: { rate: 1.08, pitch: 0.97 },
  genius: { rate: 0.99, pitch: 0.99 },
  focus: { rate: 1.12, pitch: 0.96 },
  playful: { rate: 1.06, pitch: 1.08 },
  sassy: { rate: 1.05, pitch: 1.03 },
  flirty: { rate: 0.98, pitch: 1.06 },
};

const STORAGE_KEY = 'nexora_auto_speak';

export function useFridayVoice(personalityId: string) {
  const [supported] = useState(
    () => typeof window !== 'undefined' && 'speechSynthesis' in window && typeof SpeechSynthesisUtterance !== 'undefined'
  );
  const [autoSpeak, setAutoSpeak] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    return window.localStorage.getItem(STORAGE_KEY) === '1';
  });
  const [speaking, setSpeaking] = useState(false);
  const [speakingId, setSpeakingId] = useState<string | null>(null);
  const [speakLevel, setSpeakLevel] = useState(0);
  const rafRef = useRef<number>(0);

  const toggleAutoSpeak = useCallback(() => {
    setAutoSpeak((prev) => {
      const next = !prev;
      if (typeof window !== 'undefined') window.localStorage.setItem(STORAGE_KEY, next ? '1' : '0');
      if (!next && supported) window.speechSynthesis.cancel();
      return next;
    });
  }, [supported]);

  const stop = useCallback(() => {
    if (supported) window.speechSynthesis.cancel();
    cancelAnimationFrame(rafRef.current);
    setSpeaking(false);
    setSpeakingId(null);
    setSpeakLevel(0);
  }, [supported]);

  const speak = useCallback(
    (text: string, msgId = 'live') => {
      if (!supported) return;
      const clean = stripMarkdownForSpeech(text);
      if (!clean) return;
      stop();

      const utt = new SpeechSynthesisUtterance(clean);
      const voices = window.speechSynthesis.getVoices();
      const preferred =
        voices.find((v) => /en[-_](GB|US|IE)/i.test(v.lang) && /natural|neural|google|aria|sonia|samantha|serena/i.test(v.name)) ||
        voices.find((v) => /^en/i.test(v.lang));
      if (preferred) utt.voice = preferred;

      const tune = VOICE_TUNING[personalityId] ?? VOICE_TUNING.signature;
      utt.rate = tune.rate;
      utt.pitch = tune.pitch;

      const startPulse = () => {
        const t0 = performance.now();
        const loop = (now: number) => {
          const dt = (now - t0) / 1000;
          // Natural syllable-cadence envelope synced to FRIDAY's crystal core
          const env = 0.28 + 0.34 * Math.abs(Math.sin(dt * 7.2)) + 0.2 * Math.abs(Math.sin(dt * 12.7));
          setSpeakLevel(Math.min(1, env));
          rafRef.current = requestAnimationFrame(loop);
        };
        rafRef.current = requestAnimationFrame(loop);
      };

      utt.onstart = () => {
        setSpeaking(true);
        setSpeakingId(msgId);
        startPulse();
      };
      utt.onend = () => stop();
      utt.onerror = () => stop();
      window.speechSynthesis.speak(utt);
    },
    [personalityId, stop, supported]
  );

  useEffect(() => stop, [stop]);

  return { supported, autoSpeak, toggleAutoSpeak, speaking, speakingId, speakLevel, speak, stop };
}
