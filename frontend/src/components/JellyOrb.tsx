import { motion, useAnimationControls, useReducedMotion } from 'framer-motion';
import { useEffect, useId, useRef } from 'react';

export type JellyMood = 'idle' | 'thinking' | 'happy' | 'alert';
export type JellyShape = 'mochi' | 'ears' | 'sprout' | 'halo' | 'drop' | 'crown' | 'cat' | 'pebble';

export interface JellyOrbProps {
  hue?: number;
  size?: number;
  mood?: JellyMood;
  variant?: 'a' | 'b';
  shape?: JellyShape;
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
      const reach = Math.min(1, dist / 210);
      tx = (dx / dist) * item.maxShift * reach;
      ty = (dy / dist) * item.maxShift * reach;
    }
    item.curX += (tx - item.curX) * 0.16;
    item.curY += (ty - item.curY) * 0.16;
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

/* Smooth organic SVG jelly silhouettes inside a 64x64 viewBox */
const BODY_PATHS: Record<JellyShape, string> = {
  mochi: 'M32 10 C49 10, 56 22, 56 36 C56 49, 47 56, 32 56 C17 56, 8 49, 8 36 C8 22, 15 10, 32 10 Z',
  ears: 'M18 18 C12 7, 22 4, 26 13 C30 11, 34 11, 38 13 C42 4, 52 7, 46 18 C54 24, 56 32, 55 41 C54 51, 45 56, 32 56 C19 56, 10 51, 9 41 C8 32, 10 24, 18 18 Z',
  sprout: 'M32 12 C48 12, 55 24, 55 37 C55 50, 46 56, 32 56 C18 56, 9 50, 9 37 C9 24, 16 12, 32 12 Z',
  halo: 'M32 15 C47 15, 55 25, 55 37 C55 49, 46 56, 32 56 C18 56, 9 49, 9 37 C9 25, 17 15, 32 15 Z',
  drop: 'M32 6 C39 16, 54 24, 54 39 C54 50, 45 56, 32 56 C19 56, 10 50, 10 39 C10 24, 25 16, 32 6 Z',
  crown: 'M16 19 C15 11, 20 8, 25 14 C28 7, 36 7, 39 14 C44 8, 49 11, 48 19 C54 25, 56 33, 55 42 C53 51, 44 56, 32 56 C20 56, 11 51, 9 42 C8 33, 10 25, 16 19 Z',
  cat: 'M17 19 L14 7 L26 14 C30 13, 34 13, 38 14 L50 7 L47 19 C54 25, 56 33, 55 42 C53 51, 44 56, 32 56 C20 56, 11 51, 9 42 C8 33, 10 25, 17 19 Z',
  pebble: 'M33 11 C46 10, 56 19, 56 34 C56 48, 48 56, 31 56 C16 56, 8 49, 8 36 C8 22, 18 12, 33 11 Z',
};

/**
 * Living, cute, bouncy, cursor-tracking gummy-glass companion.
 * Reserved exclusively for subordinate personalities, ranked models, and the 8 specialist bots —
 * FRIDAY herself uses the matte obsidian-titanium <FridayAvatar /> sculpture.
 */
export function JellyOrb({
  hue = 286,
  size = 44,
  mood = 'idle',
  variant = 'a',
  shape = 'mochi',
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

  const coreHue = mood === 'alert' ? 18 : ((hue % 360) + 360) % 360;
  const shiftHue = (coreHue + 34) % 360;
  const rimHue = (coreHue + 318) % 360;
  // Deterministic staggered float phase so companions never bob in robotic unison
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
      : variant === 'a'
        ? 'jelly-float-a'
        : 'jelly-float-b';

  const shadowClass =
    mood === 'thinking'
      ? 'jelly-shadow-work'
      : variant === 'a'
        ? 'jelly-shadow-a'
        : 'jelly-shadow-b';

  const bodyPath = BODY_PATHS[shape];
  const bodyCy = shape === 'drop' ? 38 : shape === 'halo' ? 37 : 35.5;
  const eyeY = mood === 'happy' ? bodyCy - 1 : bodyCy - 1.5;

  return (
    <motion.div
      ref={rootRef}
      role={label ? 'img' : undefined}
      aria-label={label}
      onClick={() => {
        if (!reduced) {
          void controls.start({
            y: [0, -Math.max(6, size * 0.17), 0],
            rotate: [0, variant === 'a' ? 6 : -6, 0],
            transition: { type: 'spring', stiffness: 460, damping: 14, mass: 0.6 },
          });
        }
      }}
      className={`relative inline-flex flex-col items-center justify-end shrink-0 select-none ${className}`}
      style={{ width: size, height: size }}
      whileHover={
        reduced
          ? undefined
          : { scaleX: 1.13, scaleY: 0.87, rotate: variant === 'a' ? -4 : 4 }
      }
      whileTap={reduced ? undefined : { scaleX: 0.85, scaleY: 1.17 }}
      animate={controls}
      transition={{ type: 'spring', stiffness: 460, damping: 14, mass: 0.6 }}
    >
      {/* Grounded soft contact shadow — contracts as the jelly floats upward */}
      {size >= 24 && (
        <span
          aria-hidden="true"
          className={`pointer-events-none absolute bottom-0 rounded-full ${shadowClass}`}
          style={{
            width: Math.round(size * 0.66),
            height: Math.max(3, Math.round(size * 0.13)),
            animationDelay: `${phaseDelay}s`,
            background: `radial-gradient(closest-side, oklch(0.68 0.20 ${coreHue} / 0.44), rgba(0, 0, 0, 0.55) 70%, transparent 100%)`,
            filter: 'blur(2.5px)',
          }}
        />
      )}

      {/* Main animated glossy gummy body */}
      <div
        className={`relative w-full h-full flex items-center justify-center ${animClass}`}
        style={{ animationDelay: `${phaseDelay}s` }}
      >
        <svg
          viewBox="0 0 64 64"
          className="w-full h-full overflow-visible"
          aria-hidden="true"
        >
          <defs>
            <linearGradient id={`bg-${uid}`} x1="18%" y1="8%" x2="80%" y2="94%">
              <stop offset="0%" stopColor={`oklch(0.86 0.17 ${coreHue})`} stopOpacity="0.96" />
              <stop offset="52%" stopColor={`oklch(0.63 0.21 ${coreHue})`} stopOpacity="0.92" />
              <stop offset="100%" stopColor={`oklch(0.42 0.19 ${shiftHue})`} stopOpacity="0.98" />
            </linearGradient>

            <radialGradient id={`sub-${uid}`} cx="50%" cy="84%" r="58%">
              <stop offset="0%" stopColor={`oklch(0.92 0.19 ${shiftHue})`} stopOpacity="0.9" />
              <stop offset="60%" stopColor={`oklch(0.75 0.19 ${shiftHue})`} stopOpacity="0.18" />
              <stop offset="100%" stopColor={`oklch(0.75 0.19 ${shiftHue})`} stopOpacity="0" />
            </radialGradient>

            <radialGradient id={`rim-${uid}`} cx="80%" cy="28%" r="48%">
              <stop offset="0%" stopColor={`oklch(0.97 0.10 ${rimHue})`} stopOpacity="0.58" />
              <stop offset="100%" stopColor={`oklch(0.97 0.10 ${rimHue})`} stopOpacity="0" />
            </radialGradient>

            <radialGradient id={`top-${uid}`} cx="30%" cy="18%" r="42%">
              <stop offset="0%" stopColor="rgba(255,255,255,0.92)" />
              <stop offset="55%" stopColor="rgba(255,255,255,0.22)" />
              <stop offset="100%" stopColor="rgba(255,255,255,0)" />
            </radialGradient>
          </defs>

          {/* Optional cute floating halo ring for Security/Guardian bot */}
          {shape === 'halo' && (
            <ellipse
              cx="32"
              cy="8"
              rx="14"
              ry="3.6"
              fill="none"
              stroke={`oklch(0.93 0.12 ${coreHue} / 0.85)`}
              strokeWidth="2.4"
            />
          )}

          {/* Optional sprout leaf for Researcher / Explorer bot */}
          {shape === 'sprout' && (
            <g>
              <path
                d="M32 13 C32 7, 30 5, 29 3"
                stroke="#6ee7b7"
                strokeWidth="2.4"
                strokeLinecap="round"
                fill="none"
              />
              <path
                d="M30 8 C34 2, 42 3, 41 9 C38 11, 33 10, 30 8 Z"
                fill="#86efac"
              />
            </g>
          )}

          {/* Outer candy-glass body */}
          <path
            d={bodyPath}
            fill={`url(#bg-${uid})`}
            stroke="rgba(255,255,255,0.48)"
            strokeWidth="1.4"
          />

          {/* Warm subsurface bottom bounce */}
          <path d={bodyPath} fill={`url(#sub-${uid})`} />

          {/* Secondary cool rim glow */}
          <path d={bodyPath} fill={`url(#rim-${uid})`} />

          {/* Soft translucent top highlight */}
          <path d={bodyPath} fill={`url(#top-${uid})`} />

          {/* Crisp wet-glass curved specular pill */}
          <ellipse
            cx="22"
            cy="21"
            rx="8.2"
            ry="3.6"
            transform="rotate(-28 22 21)"
            fill="rgba(255,255,255,0.9)"
          />
          <circle cx="15.5" cy="28" r="2.1" fill="rgba(255,255,255,0.82)" />

          {/* Subtle bottom internal caustic arc */}
          <path
            d="M23 49 Q32 53.5 41 49"
            fill="none"
            stroke="rgba(255,255,255,0.42)"
            strokeWidth="2"
            strokeLinecap="round"
          />

          {/* Expressive living face with cursor-tracking pupils */}
          {showFace && size >= 20 && (
            <g ref={faceRef}>
              {/* Rosy jelly cheeks */}
              <ellipse cx="19.5" cy={eyeY + 5.8} rx="4.2" ry="2.2" fill="oklch(0.82 0.20 355 / 0.56)" />
              <ellipse cx="44.5" cy={eyeY + 5.8} rx="4.2" ry="2.2" fill="oklch(0.82 0.20 355 / 0.56)" />

              {/* Left & Right Eyes */}
              {mood === 'happy' ? (
                <>
                  <path
                    d={`M20.5 ${eyeY + 1.5} Q24 ${eyeY - 3.6} 27.5 ${eyeY + 1.5}`}
                    fill="none"
                    stroke="#18121f"
                    strokeWidth="2.8"
                    strokeLinecap="round"
                  />
                  <path
                    d={`M36.5 ${eyeY + 1.5} Q40 ${eyeY - 3.6} 43.5 ${eyeY + 1.5}`}
                    fill="none"
                    stroke="#18121f"
                    strokeWidth="2.8"
                    strokeLinecap="round"
                  />
                </>
              ) : (
                <>
                  {[24, 40].map((ex, i) => (
                    <g
                      key={ex}
                      className={mood === 'thinking' ? undefined : 'jelly-eye'}
                      style={{
                        transformBox: 'fill-box',
                        animationDelay: `${blinkDelay}s`,
                      }}
                    >
                      <ellipse cx={ex} cy={eyeY} rx="3.5" ry="4.4" fill="#18121f" />
                      {/* Double sparkle catchlights */}
                      <circle cx={ex - 1.1} cy={eyeY - 1.5} r="1.45" fill="#ffffff" />
                      <circle cx={ex + 1.1} cy={eyeY + 1.4} r="0.65" fill="rgba(255,255,255,0.78)" />
                      {mood === 'alert' && i === 0 && (
                        <line x1={ex - 4} y1={eyeY - 6} x2={ex + 3} y2={eyeY - 4.5} stroke="#18121f" strokeWidth="1.9" strokeLinecap="round" />
                      )}
                      {mood === 'alert' && i === 1 && (
                        <line x1={ex + 4} y1={eyeY - 6} x2={ex - 3} y2={eyeY - 4.5} stroke="#18121f" strokeWidth="1.9" strokeLinecap="round" />
                      )}
                    </g>
                  ))}
                </>
              )}

              {/* Cute expressive mouth */}
              {mood === 'thinking' ? (
                <circle cx="32" cy={eyeY + 6.4} r="2.2" fill="none" stroke="#18121f" strokeWidth="2.1" />
              ) : mood === 'alert' ? (
                <line x1="28.5" y1={eyeY + 6.8} x2="35.5" y2={eyeY + 6.8} stroke="#18121f" strokeWidth="2.2" strokeLinecap="round" />
              ) : (
                <path
                  d={`M28.2 ${eyeY + 5.2} Q32 ${eyeY + 9.2} 35.8 ${eyeY + 5.2}`}
                  fill="none"
                  stroke="#18121f"
                  strokeWidth="2.1"
                  strokeLinecap="round"
                />
              )}
            </g>
          )}
        </svg>
      </div>
    </motion.div>
  );
}
