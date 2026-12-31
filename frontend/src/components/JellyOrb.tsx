import { motion, useAnimationControls, useReducedMotion } from 'framer-motion';
import { memo, useEffect, useId, useRef } from 'react';

export type JellyMood = 'idle' | 'ready' | 'thinking' | 'happy' | 'alert';
export type JellyShape = 'mochi' | 'ears' | 'sprout' | 'halo' | 'drop' | 'crown' | 'cat' | 'pebble';
export type JellyProp = 'none' | 'draft' | 'headphones' | 'lens' | 'specs' | 'shield' | 'check' | 'beret' | 'pencil';

export interface JellyOrbProps {
  hue?: number;
  size?: number;
  mood?: JellyMood;
  variant?: 'a' | 'b';
  shape?: JellyShape;
  prop?: JellyProp;
  showFace?: boolean;
  delay?: number;
  label?: string;
  className?: string;
}

/* Single shared lightweight cursor tracker so 16+ living jellies track your mouse at 60fps
   with ZERO React re-renders per pointer event! */
interface TrackedEye {
  el: HTMLElement;
  group: SVGGElement;
  maxShift: number;
  curX: number;
  curY: number;
}

const trackedEyes = new Set<TrackedEye>();
let ptrX = -9999;
let ptrY = -9999;
let rafHandle = 0;
let listenersAttached = false;

function stepEyes() {
  let moving = false;
  trackedEyes.forEach((item) => {
    const rect = item.el.getBoundingClientRect();
    let tx = 0;
    let ty = 0;
    if (ptrX > -9000 && rect.width > 0) {
      const cx = rect.left + rect.width * 0.5;
      const cy = rect.top + rect.height * 0.5;
      const dx = ptrX - cx;
      const dy = ptrY - cy;
      const dist = Math.hypot(dx, dy) || 1;
      const reach = Math.min(1, dist / 200);
      tx = (dx / dist) * item.maxShift * reach;
      ty = (dy / dist) * item.maxShift * reach;
    }
    item.curX += (tx - item.curX) * 0.18;
    item.curY += (ty - item.curY) * 0.18;
    item.group.setAttribute('transform', `translate(${item.curX.toFixed(2)}, ${item.curY.toFixed(2)})`);
    if (Math.abs(tx - item.curX) > 0.04 || Math.abs(ty - item.curY) > 0.04) {
      moving = true;
    }
  });
  if (moving || trackedEyes.size > 0) {
    rafHandle = requestAnimationFrame(stepEyes);
  } else {
    rafHandle = 0;
  }
}

function attachGlobalPointer() {
  if (listenersAttached || typeof window === 'undefined') return;
  if (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    return;
  }
  listenersAttached = true;
  window.addEventListener(
    'pointermove',
    (e) => {
      ptrX = e.clientX;
      ptrY = e.clientY;
    },
    { passive: true }
  );
  window.addEventListener(
    'pointerleave',
    () => {
      ptrX = -9999;
      ptrY = -9999;
    },
    { passive: true }
  );
}

/* Plump Pop-Mart / Pixar collectible silhouettes inside a 64x64 viewBox */
const BODY_PATHS: Record<JellyShape, string> = {
  mochi: 'M32 11 C50 11, 58 23, 58 37 C58 50, 48 57, 32 57 C16 57, 6 50, 6 37 C6 23, 14 11, 32 11 Z',
  ears: 'M17 19 C10 6, 22 3, 27 13 C30 11, 34 11, 37 13 C42 3, 54 6, 47 19 C56 25, 58 33, 57 42 C55 52, 46 57, 32 57 C18 57, 9 52, 7 42 C6 33, 8 25, 17 19 Z',
  sprout: 'M32 13 C50 13, 57 25, 57 38 C57 51, 47 57, 32 57 C17 57, 7 51, 7 38 C7 25, 14 13, 32 13 Z',
  halo: 'M32 16 C49 16, 57 26, 57 38 C57 50, 47 57, 32 57 C17 57, 7 50, 7 38 C7 26, 15 16, 32 16 Z',
  drop: 'M32 6 C41 17, 56 25, 56 40 C56 51, 46 57, 32 57 C18 57, 8 51, 8 40 C8 25, 23 17, 32 6 Z',
  crown: 'M15 20 C14 11, 20 8, 25 14 C28 6, 36 6, 39 14 C44 8, 50 11, 49 20 C56 26, 58 34, 57 43 C55 52, 45 57, 32 57 C19 57, 9 52, 7 43 C6 34, 8 26, 15 20 Z',
  cat: 'M16 20 L12 6 L26 14 C30 13, 34 13, 38 14 L52 6 L48 20 C56 26, 58 34, 57 43 C55 52, 45 57, 32 57 C19 57, 9 52, 7 43 C6 34, 8 26, 16 20 Z',
  pebble: 'M33 12 C48 11, 58 20, 58 35 C58 49, 49 57, 31 57 C15 57, 6 50, 6 37 C6 23, 17 13, 33 12 Z',
};

function renderEarHollows(shape: JellyShape) {
  if (shape === 'ears') {
    return (
      <g opacity="0.58">
        <ellipse cx="19.5" cy="12" rx="3.1" ry="4.6" transform="rotate(-18 19.5 12)" fill="#fff5f7" />
        <ellipse cx="44.5" cy="12" rx="3.1" ry="4.6" transform="rotate(18 44.5 12)" fill="#fff5f7" />
      </g>
    );
  }
  if (shape === 'cat') {
    return (
      <g opacity="0.64">
        <path d="M16.5 16.5 L15 9.8 L22.2 14 Z" fill="#ffe4ec" />
        <path d="M47.5 16.5 L49 9.8 L41.8 14 Z" fill="#ffe4ec" />
      </g>
    );
  }
  if (shape === 'crown') {
    return (
      <g>
        <circle cx="17.8" cy="10.2" r="2.1" fill="#fffbeb" stroke="rgba(217,119,6,0.45)" strokeWidth="0.9" />
        <circle cx="32" cy="7.2" r="2.6" fill="#fef3c7" stroke="rgba(217,119,6,0.52)" strokeWidth="0.9" />
        <circle cx="46.2" cy="10.2" r="2.1" fill="#fffbeb" stroke="rgba(217,119,6,0.45)" strokeWidth="0.9" />
      </g>
    );
  }
  return null;
}

function renderWorkProp(prop: JellyProp, eyeY: number, uid: string) {
  switch (prop) {
    case 'headphones':
      return (
        <g pointerEvents="none">
          <path d="M8 36 C8 12, 56 12, 56 36" fill="none" stroke="rgba(20,22,27,0.18)" strokeWidth="5.2" strokeLinecap="round" transform="translate(0 1.4)" />
          <path d="M8 35 C8 11, 56 11, 56 35" fill="none" stroke="#222633" strokeWidth="3.6" strokeLinecap="round" />
          <path d="M14 21 C23 11, 41 11, 50 21" fill="none" stroke="rgba(255,255,255,0.28)" strokeWidth="1.2" strokeLinecap="round" />
          <rect x="2.5" y="29.5" width="8.5" height="14" rx="4.2" fill="#1e222e" stroke="rgba(255,255,255,0.4)" strokeWidth="1" />
          <rect x="5" y="32" width="2.2" height="9" rx="1.1" fill="rgba(255,255,255,0.26)" />
          <rect x="53" y="29.5" width="8.5" height="14" rx="4.2" fill="#1e222e" stroke="rgba(255,255,255,0.4)" strokeWidth="1" />
          <rect x="55.5" y="32" width="2.2" height="9" rx="1.1" fill="rgba(255,255,255,0.26)" />
        </g>
      );
    case 'specs':
      return (
        <g pointerEvents="none">
          <circle cx="23" cy={eyeY} r="7.2" fill="rgba(255,255,255,0.18)" stroke="#1b1f2a" strokeWidth="2.1" />
          <circle cx="41" cy={eyeY} r="7.2" fill="rgba(255,255,255,0.18)" stroke="#1b1f2a" strokeWidth="2.1" />
          <path d={`M19 ${eyeY - 4} L22 ${eyeY - 1}`} stroke="rgba(255,255,255,0.72)" strokeWidth="1.3" strokeLinecap="round" />
          <path d={`M37 ${eyeY - 4} L40 ${eyeY - 1}`} stroke="rgba(255,255,255,0.72)" strokeWidth="1.3" strokeLinecap="round" />
          <path d={`M30.2 ${eyeY - 0.5} Q32 ${eyeY - 2.6} 33.8 ${eyeY - 0.5}`} fill="none" stroke="#1b1f2a" strokeWidth="2" strokeLinecap="round" />
        </g>
      );
    case 'draft':
      return (
        <g pointerEvents="none" transform="translate(49, 43) rotate(-10) scale(0.92)">
          <polygon points="0,14 14,14 0,0" fill="rgba(20,22,27,0.16)" transform="translate(1 1.5)" />
          <polygon points="0,14 14,14 0,0" fill={`url(#metal-${uid})`} stroke="#1e222e" strokeWidth="1.4" strokeLinejoin="round" />
          <polygon points="3.2,11 7.8,11 3.2,6.4" fill="rgba(255,255,255,0.55)" stroke="#1e222e" strokeWidth="1" />
        </g>
      );
    case 'lens':
      return (
        <g pointerEvents="none" transform="translate(50, 41) scale(0.92)">
          <ellipse cx="4" cy="14" rx="7.5" ry="2.1" fill="rgba(20,22,27,0.15)" />
          <line x1="7" y1="7" x2="13.5" y2="13.5" stroke="#1f2432" strokeWidth="3.6" strokeLinecap="round" />
          <circle cx="3" cy="3" r="6.2" fill="rgba(219,234,254,0.72)" stroke="#1f2432" strokeWidth="2.1" />
          <path d="M0 1.4 Q1.2 -1 3.6 -0.8" fill="none" stroke="#ffffff" strokeWidth="1.5" strokeLinecap="round" />
        </g>
      );
    case 'shield':
      return (
        <g pointerEvents="none" transform="translate(48, 40) scale(0.94)">
          <path d="M7 1 L14 3.6 V8.6 C14 12.6 10.8 15.2 7 16.8 C3.2 15.2 0 12.6 0 8.6 V3.6 Z" fill="rgba(20,22,27,0.18)" transform="translate(0.8 1.4)" />
          <path d="M7 0 L14 2.8 V7.8 C14 12 10.8 14.6 7 16.2 C3.2 14.6 0 12 0 7.8 V2.8 Z" fill={`url(#em-${uid})`} stroke="#065f46" strokeWidth="1.4" strokeLinejoin="round" />
          <path d="M4.1 8 L6.2 10.1 L10.2 5.8" fill="none" stroke="#ffffff" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
        </g>
      );
    case 'check':
      return (
        <g pointerEvents="none" transform="translate(48, 41) scale(0.94)">
          <circle cx="7.4" cy="8.2" r="7.2" fill="rgba(20,22,27,0.16)" />
          <circle cx="7" cy="7" r="7.2" fill={`url(#em-${uid})`} stroke="#065f46" strokeWidth="1.4" />
          <path d="M3.9 7.2 L6.1 9.5 L10.5 4.8" fill="none" stroke="#ffffff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        </g>
      );
    case 'beret':
      return (
        <g pointerEvents="none" transform="translate(15, 2) rotate(-12 17 10) scale(1.06)">
          <ellipse cx="17" cy="14" rx="14.5" ry="3.2" fill="rgba(20,22,27,0.22)" />
          <ellipse cx="17" cy="10.8" rx="15.5" ry="7.4" fill="#232836" stroke="rgba(255,255,255,0.22)" strokeWidth="0.9" />
          <ellipse cx="13" cy="8.2" rx="6.5" ry="2.2" fill="rgba(255,255,255,0.26)" />
          <path d="M17 4 L18.2 0.2" stroke="#181b25" strokeWidth="2.5" strokeLinecap="round" />
        </g>
      );
    case 'pencil':
      return (
        <g pointerEvents="none" transform="translate(52, 31) rotate(22) scale(0.95)">
          <rect x="0.8" y="1" width="6.2" height="17" rx="1.6" fill="rgba(20,22,27,0.16)" />
          <rect x="0" y="0" width="6.2" height="16.5" rx="1.5" fill="#fde047" stroke="#854d0e" strokeWidth="1.1" />
          <rect x="0" y="0" width="6.2" height="4.4" rx="1.3" fill="#fb7185" stroke="#881337" strokeWidth="1" />
          <rect x="0" y="3.8" width="6.2" height="2" fill="#e5e7eb" />
          <polygon points="0,16.5 6.2,16.5 3.1,22" fill="#f5d0a9" stroke="#854d0e" strokeWidth="1" strokeLinejoin="round" />
          <polygon points="2.1,20.2 4.1,20.2 3.1,22" fill="#1e222e" />
        </g>
      );
    default:
      return null;
  }
}

/**
 * Collectible 6-layer Pop-Mart / Pixar 3D gummy-glass companion:
 *   - Two-stage chromatic caustic desk shadow
 *   - Deep inset refractive jelly wall thickness
 *   - Subsurface velvet belly scatter + dual softbox reflections + Fresnel rim
 *   - Suspended drifting internal air bubbles
 *   - Sculpted inner ear hollows, pearl crown tips, veined sprout, halo shadow
 *   - Glass-marble kawaii eyes (iris bounce + twin catchlights) + airbrushed cheeks
 *   - Shared 60fps cursor-tracking eye loop (zero React re-renders per pixel)
 */
function JellyOrbInner({
  hue = 328,
  size = 48,
  mood = 'idle',
  variant = 'a',
  shape = 'mochi',
  prop = 'none',
  showFace = true,
  delay,
  label,
  className = '',
}: JellyOrbProps) {
  const reduced = useReducedMotion();
  const uid = useId().replace(/:/g, '');
  const rootRef = useRef<HTMLDivElement | null>(null);
  const faceRef = useRef<SVGGElement | null>(null);
  const controls = useAnimationControls();

  const coreHue = mood === 'alert' ? 14 : ((hue % 360) + 360) % 360;
  const shiftHue = (coreHue + 26) % 360;
  const bounceHue = (coreHue + 334) % 360;
  const phaseDelay = delay ?? -((coreHue % 37) * 0.13);
  const blinkDelay = -((coreHue % 19) * 0.24);

  useEffect(() => {
    if (!showFace || reduced || size < 24) return;
    const el = rootRef.current;
    const group = faceRef.current;
    if (!el || !group) return;
    attachGlobalPointer();
    const entry: TrackedEye = {
      el,
      group,
      maxShift: 2.35,
      curX: 0,
      curY: 0,
    };
    trackedEyes.add(entry);
    if (!rafHandle) rafHandle = requestAnimationFrame(stepEyes);
    return () => {
      trackedEyes.delete(entry);
    };
  }, [showFace, reduced, size]);

  const animClass =
    mood === 'thinking'
      ? 'jelly-work'
      : mood === 'ready'
        ? 'jelly-ready'
        : variant === 'a'
          ? 'jelly-float-a'
          : 'jelly-float-b';

  const shadowClass =
    mood === 'thinking'
      ? 'jelly-shadow-work'
      : mood === 'ready'
        ? 'jelly-shadow-ready'
        : variant === 'a'
          ? 'jelly-shadow-a'
          : 'jelly-shadow-b';

  const bodyPath = BODY_PATHS[shape];
  // Kawaii collectible golden ratio: slightly lower, wider-set eyes read 10x cuter
  const bodyCy = shape === 'drop' ? 40 : shape === 'halo' ? 39 : 37.5;
  const eyeY = mood === 'happy' ? bodyCy - 0.5 : bodyCy - 0.2;
  const isPlayfulSmile = shape === 'cat' || shape === 'halo';

  return (
    <motion.div
      ref={rootRef}
      role={label ? 'img' : undefined}
      aria-label={label}
      onClick={() => {
        if (!reduced) {
          void controls.start({
            y: [0, -Math.max(8, size * 0.2), 0],
            rotate: [0, variant === 'a' ? 8 : -8, 0],
            scaleX: [1, 0.87, 1.1, 1],
            scaleY: [1, 1.15, 0.9, 1],
            transition: { type: 'spring', stiffness: 460, damping: 13, mass: 0.6 },
          });
        }
      }}
      className={`relative inline-flex flex-col items-center justify-end shrink-0 select-none ${className}`}
      style={{ width: size, height: size }}
      whileHover={
        reduced
          ? undefined
          : { scaleX: 1.14, scaleY: 0.86, rotate: variant === 'a' ? -4.5 : 4.5 }
      }
      whileTap={reduced ? undefined : { scaleX: 0.83, scaleY: 1.19 }}
      animate={controls}
      transition={{ type: 'spring', stiffness: 460, damping: 13, mass: 0.6 }}
    >
      {/* Layer 1: Two-stage chromatic caustic desk shadow (dark contact core + sunlit candy bounce) */}
      {size >= 24 && (
        <span
          aria-hidden="true"
          className={`pointer-events-none absolute -bottom-[3px] rounded-full ${shadowClass}`}
          style={{
            width: Math.round(size * 0.78),
            height: Math.max(5, Math.round(size * 0.19)),
            animationDelay: `${phaseDelay}s`,
            background: `radial-gradient(closest-side, rgba(20, 22, 27, 0.26) 0%, oklch(0.68 0.26 ${coreHue} / 0.64) 48%, oklch(0.76 0.22 ${shiftHue} / 0.22) 76%, transparent 100%)`,
            filter: 'blur(3.2px)',
          }}
        />
      )}

      {/* Animated glossy 3D gummy figure */}
      <div
        className={`relative w-full h-full flex items-center justify-center ${animClass}`}
        style={{ animationDelay: `${phaseDelay}s` }}
      >
        <svg viewBox="0 0 64 64" className="w-full h-full overflow-visible" aria-hidden="true">
          <defs>
            {/* Outer thick candy glass shell */}
            <linearGradient id={`shell-${uid}`} x1="18%" y1="4%" x2="82%" y2="96%">
              <stop offset="0%" stopColor={`oklch(0.95 0.12 ${coreHue})`} stopOpacity="0.98" />
              <stop offset="44%" stopColor={`oklch(0.74 0.22 ${coreHue})`} stopOpacity="0.96" />
              <stop offset="82%" stopColor={`oklch(0.58 0.24 ${shiftHue})`} stopOpacity="0.98" />
              <stop offset="100%" stopColor={`oklch(0.46 0.22 ${shiftHue})`} stopOpacity="1" />
            </linearGradient>

            {/* Inner velvet subsurface scatter (backlit gummy core!) */}
            <radialGradient id={`core-${uid}`} cx="50%" cy="68%" r="48%">
              <stop offset="0%" stopColor={`oklch(0.96 0.14 ${bounceHue})`} stopOpacity="0.88" />
              <stop offset="56%" stopColor={`oklch(0.84 0.20 ${coreHue})`} stopOpacity="0.34" />
              <stop offset="100%" stopColor={`oklch(0.52 0.22 ${shiftHue})`} stopOpacity="0" />
            </radialGradient>

            {/* Studio overhead softbox glow */}
            <radialGradient id={`top-${uid}`} cx="34%" cy="18%" r="48%">
              <stop offset="0%" stopColor="rgba(255,255,255,0.96)" />
              <stop offset="48%" stopColor="rgba(255,255,255,0.28)" />
              <stop offset="100%" stopColor="rgba(255,255,255,0)" />
            </radialGradient>

            {/* Airbrushed soft radial cheek blush */}
            <radialGradient id={`cheek-${uid}`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="oklch(0.74 0.26 12 / 0.72)" />
              <stop offset="65%" stopColor="oklch(0.78 0.22 12 / 0.28)" />
              <stop offset="100%" stopColor="oklch(0.78 0.22 12 / 0)" />
            </radialGradient>

            {/* Eye iris colored bounce reflection */}
            <radialGradient id={`eye-${uid}`} cx="50%" cy="78%" r="52%">
              <stop offset="0%" stopColor={`oklch(0.78 0.22 ${coreHue})`} stopOpacity="0.92" />
              <stop offset="65%" stopColor={`oklch(0.45 0.18 ${coreHue})`} stopOpacity="0.24" />
              <stop offset="100%" stopColor="#14161e" stopOpacity="0" />
            </radialGradient>

            {/* Integrated prop metallic & emerald gradients */}
            <linearGradient id={`metal-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#fef9c3" />
              <stop offset="100%" stopColor="#fde047" />
            </linearGradient>
            <linearGradient id={`em-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#34d399" />
              <stop offset="100%" stopColor="#059669" />
            </linearGradient>

            {/* Clip inner bubbles & glass thickness neatly inside the gummy silhouette */}
            <clipPath id={`clip-${uid}`}>
              <path d={bodyPath} />
            </clipPath>
          </defs>

          {/* Halo shadow cast onto head + beveled metallic floating halo */}
          {shape === 'halo' && (
            <g>
              <ellipse cx="32" cy="17.5" rx="11" ry="2.1" fill="rgba(20,22,27,0.16)" />
              <ellipse cx="32" cy="8.5" rx="14.5" ry="3.8" fill="none" stroke={`oklch(0.84 0.18 ${coreHue})`} strokeWidth="3.2" />
              <ellipse cx="32" cy="7.8" rx="14.5" ry="3.8" fill="none" stroke="rgba(255,255,255,0.72)" strokeWidth="1.2" />
            </g>
          )}

          {/* Veined translucent glossy sprout leaf */}
          {shape === 'sprout' && (
            <g>
              <ellipse cx="32" cy="13.5" rx="4" ry="1.3" fill="rgba(20,22,27,0.18)" />
              <path d="M32 14 C32 8, 30 5, 29 3" stroke="#15803d" strokeWidth="2.8" strokeLinecap="round" fill="none" />
              <path d="M30 8.5 C36 0.5, 45.5 2, 43 9.8 C39 12.8, 33 11, 30 8.5 Z" fill="#4ade80" stroke="#15803d" strokeWidth="1.1" />
              <path d="M31.5 8.2 Q36.5 6.4 40.5 6.2" fill="none" stroke="rgba(255,255,255,0.68)" strokeWidth="1.1" strokeLinecap="round" />
            </g>
          )}

          {/* Layer 2: Base gummy candy glass silhouette with thick refractive edge */}
          <path
            d={bodyPath}
            fill={`url(#shell-${uid})`}
            stroke={`oklch(0.42 0.20 ${shiftHue} / 0.44)`}
            strokeWidth="1.5"
          />

          {/* Layer 3: Inset bright inner wall + velvet belly glow */}
          <g clipPath={`url(#clip-${uid})`}>
            {/* Thick translucent glass inner shadow framing the silhouette */}
            <path
              d={bodyPath}
              fill="none"
              stroke={`oklch(0.42 0.22 ${shiftHue} / 0.34)`}
              strokeWidth="6.2"
            />
            <path
              d={bodyPath}
              fill="none"
              stroke="rgba(255,255,255,0.48)"
              strokeWidth="2.4"
              transform="translate(0 -0.6)"
            />
            {/* Velvet subsurface scatter */}
            <path d={bodyPath} fill={`url(#core-${uid})`} />
            {/* Overhead softbox diffuse wash */}
            <path d={bodyPath} fill={`url(#top-${uid})`} />

            {/* Layer 5: Tiny suspended internal air bubbles drifting inside the jelly! */}
            <g className="jelly-bubbles" style={{ animationDelay: `${phaseDelay}s` }}>
              <circle cx="15" cy="43" r="1.9" fill="rgba(255,255,255,0.42)" />
              <circle cx="49" cy="28" r="1.4" fill="rgba(255,255,255,0.38)" />
              <circle cx="47" cy="47" r="2.3" fill="rgba(255,255,255,0.28)" />
            </g>
          </g>

          {/* Sculpted inner ear hollows / pearl crown tips */}
          {renderEarHollows(shape)}

          {/* Layer 4: Curved dual studio softbox window reflection + Fresnel rim curve */}
          <path
            d="M14.5 28.5 C16.5 18.5, 23 14.2, 31.5 14"
            fill="none"
            stroke="rgba(255,255,255,0.92)"
            strokeWidth="3.2"
            strokeLinecap="round"
            opacity="0.88"
          />
          <ellipse
            cx="21"
            cy="21"
            rx="7.4"
            ry="3.1"
            transform="rotate(-32 21 21)"
            fill="rgba(255,255,255,0.92)"
          />
          <circle cx="14.2" cy="31.5" r="2.1" fill="rgba(255,255,255,0.88)" />
          {/* Delicate bottom caustic glass rim */}
          <path
            d="M21 51.5 Q32 56.2 43 51.5"
            fill="none"
            stroke="rgba(255,255,255,0.68)"
            strokeWidth="2.4"
            strokeLinecap="round"
          />

          {/* Layer 6: Pop-Mart kawaii glass-marble face with cursor-tracking pupils */}
          {showFace && size >= 20 && (
            <g ref={faceRef}>
              {/* Airbrushed soft radial rosy cheeks (no hard sharp oval sticker!) */}
              <ellipse cx="16.8" cy={eyeY + 6.4} rx="7.2" ry="4.4" fill={`url(#cheek-${uid})`} />
              <ellipse cx="47.2" cy={eyeY + 6.4} rx="7.2" ry="4.4" fill={`url(#cheek-${uid})`} />

              {mood === 'happy' ? (
                <>
                  <path d={`M18.2 ${eyeY + 1.5} Q22.5 ${eyeY - 4.4} 26.8 ${eyeY + 1.5}`} fill="none" stroke="#181b25" strokeWidth="3.1" strokeLinecap="round" />
                  <path d={`M37.2 ${eyeY + 1.5} Q41.5 ${eyeY - 4.4} 45.8 ${eyeY + 1.5}`} fill="none" stroke="#181b25" strokeWidth="3.1" strokeLinecap="round" />
                </>
              ) : (
                <>
                  {[22.2, 41.8].map((ex, i) => (
                    <g
                      key={ex}
                      className={mood === 'thinking' ? undefined : 'jelly-eye'}
                      style={{
                        transformBox: 'fill-box',
                        animationDelay: `${blinkDelay}s`,
                      }}
                    >
                      {/* Deep glossy glass-marble obsidian eye */}
                      <ellipse cx={ex} cy={eyeY} rx="4.5" ry="5.5" fill="#151721" />
                      {/* Colored lower crescent bounce matching jelly's own hue! */}
                      <ellipse cx={ex} cy={eyeY + 1.2} rx="3.5" ry="3.8" fill={`url(#eye-${uid})`} />
                      {/* Twin curved Pixar softbox catchlights */}
                      <ellipse cx={ex - 1.45} cy={eyeY - 2.0} rx="1.9" ry="1.55" transform={`rotate(-18 ${ex - 1.45} ${eyeY - 2.0})`} fill="#ffffff" />
                      <circle cx={ex + 1.45} cy={eyeY + 1.9} r="0.9" fill="rgba(255,255,255,0.92)" />
                      <circle cx={ex + 1.9} cy={eyeY - 0.9} r="0.52" fill="rgba(255,255,255,0.72)" />
                      {mood === 'alert' && i === 0 && (
                        <line x1={ex - 4.6} y1={eyeY - 6.8} x2={ex + 3.2} y2={eyeY - 5.2} stroke="#181b25" strokeWidth="2.1" strokeLinecap="round" />
                      )}
                      {mood === 'alert' && i === 1 && (
                        <line x1={ex + 4.6} y1={eyeY - 6.8} x2={ex - 3.2} y2={eyeY - 5.2} stroke="#181b25" strokeWidth="2.1" strokeLinecap="round" />
                      )}
                    </g>
                  ))}
                </>
              )}

              {/* Expressive cute mouth */}
              {mood === 'thinking' ? (
                <circle cx="32" cy={eyeY + 6.4} r="2.35" fill="#fb7185" fillOpacity="0.45" stroke="#181b25" strokeWidth="2" />
              ) : mood === 'alert' ? (
                <line x1="28.2" y1={eyeY + 6.9} x2="35.8" y2={eyeY + 6.9} stroke="#181b25" strokeWidth="2.3" strokeLinecap="round" />
              ) : mood === 'ready' ? (
                <g>
                  <path
                    d={`M26.6 ${eyeY + 4.6} Q32 ${eyeY + 11.4} 37.4 ${eyeY + 4.6} Z`}
                    fill="#9f1239"
                    stroke="#181b25"
                    strokeWidth="1.75"
                    strokeLinejoin="round"
                  />
                  {/* Tiny cute pink tongue peek */}
                  <ellipse cx="32" cy={eyeY + 7.7} rx="3.1" ry="1.6" fill="#fda4af" />
                </g>
              ) : isPlayfulSmile ? (
                <path
                  d={`M27.2 ${eyeY + 5.2} Q29.6 ${eyeY + 8.6} 32 ${eyeY + 5.6} Q34.4 ${eyeY + 8.6} 36.8 ${eyeY + 5.2}`}
                  fill="none"
                  stroke="#181b25"
                  strokeWidth="2.15"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              ) : (
                <path
                  d={`M28 ${eyeY + 5.3} Q32 ${eyeY + 9.4} 36 ${eyeY + 5.3}`}
                  fill="none"
                  stroke="#181b25"
                  strokeWidth="2.15"
                  strokeLinecap="round"
                />
              )}

              {/* Thick-rimmed glasses track smoothly with face */}
              {prop === 'specs' && renderWorkProp('specs', eyeY, uid)}
            </g>
          )}

          {/* Integrated shaded work accessories for Agents bots */}
          {size >= 28 && prop !== 'none' && prop !== 'specs' && renderWorkProp(prop, eyeY, uid)}

          {/* Ready-state golden sparkle (and hover-revealed sparkle on idle) */}
          {size >= 34 && (
            <path
              className={mood === 'ready' ? 'jelly-twinkle' : 'jelly-ready-spark'}
              d="M54.5 7.5 L55.9 11.4 L59.8 12.8 L55.9 14.2 L54.5 18.1 L53.1 14.2 L49.2 12.8 L53.1 11.4 Z"
              fill={mood === 'ready' ? '#f59e0b' : `oklch(0.72 0.24 ${coreHue})`}
              stroke="rgba(255,255,255,0.85)"
              strokeWidth="0.6"
            />
          )}
        </svg>
      </div>
    </motion.div>
  );
}

export const JellyOrb = memo(JellyOrbInner);
