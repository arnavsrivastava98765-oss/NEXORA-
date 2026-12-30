import { motion, useReducedMotion } from 'framer-motion';

export type JellyMood = 'idle' | 'thinking' | 'happy' | 'alert';

interface JellyOrbProps {
  hue?: number;
  size?: number;
  mood?: JellyMood;
  variant?: 'a' | 'b';
  showFace?: boolean;
  label?: string;
  className?: string;
}

/**
 * Ultra-shiny, translucent, squishy gummy-glass AI model & role bot avatar.
 * Reserved for subordinate AI models, personalities, and the 8 role bots —
 * FRIDAY herself uses the sleek <FridayAvatar /> commander portrait instead.
 */
export function JellyOrb({
  hue = 286,
  size = 44,
  mood = 'idle',
  variant = 'a',
  showFace = true,
  label,
  className = '',
}: JellyOrbProps) {
  const reduced = useReducedMotion();
  const animClass =
    mood === 'thinking'
      ? 'jelly-thinking'
      : variant === 'a'
        ? 'jelly-idle-a'
        : 'jelly-idle-b';

  const coreHue = mood === 'alert' ? 22 : hue;
  const eyeSize = Math.max(3, Math.round(size * 0.115));
  const eyeGap = Math.max(6, Math.round(size * 0.25));
  const blushW = Math.max(4, Math.round(size * 0.15));

  return (
    <motion.div
      role={label ? 'img' : undefined}
      aria-label={label}
      className={`relative inline-flex items-center justify-center shrink-0 select-none ${className}`}
      style={{ width: size, height: size }}
      whileHover={reduced ? undefined : { scaleX: 1.13, scaleY: 0.87, rotate: variant === 'a' ? -4 : 4 }}
      whileTap={reduced ? undefined : { scaleX: 0.86, scaleY: 1.15 }}
      transition={{ type: 'spring', stiffness: 460, damping: 14, mass: 0.65 }}
    >
      {/* Juicy colored subsurface drop glow */}
      <div
        aria-hidden="true"
        className="absolute inset-0 rounded-full blur-lg opacity-65 pointer-events-none"
        style={{
          background: `radial-gradient(circle at 50% 60%, oklch(0.76 0.22 ${coreHue} / 0.78), transparent 72%)`,
          transform: 'translateY(16%) scale(0.95)',
        }}
      />

      {/* Main hyper-glossy translucent gummy body */}
      <div
        className={`relative w-full h-full overflow-hidden ${animClass}`}
        style={{
          borderRadius: '56% 44% 44% 56% / 60% 48% 52% 40%',
          background: `
            radial-gradient(95% 75% at 28% 20%, oklch(0.99 0.05 ${coreHue} / 0.88) 0%, transparent 40%),
            radial-gradient(90% 80% at 52% 84%, oklch(0.88 0.20 ${(coreHue + 28) % 360} / 0.90) 0%, transparent 52%),
            radial-gradient(65% 55% at 78% 24%, oklch(0.92 0.14 ${(coreHue + 320) % 360} / 0.55) 0%, transparent 60%),
            linear-gradient(155deg, oklch(0.78 0.19 ${coreHue} / 0.86) 0%, oklch(0.52 0.19 ${(coreHue + 20) % 360} / 0.90) 64%, oklch(0.32 0.15 ${(coreHue + 34) % 360} / 0.96) 100%)
          `,
          boxShadow: `
            inset 0 3px 8px oklch(1 0.03 ${coreHue} / 0.78),
            inset 0 -7px 14px oklch(0.20 0.12 ${(coreHue + 28) % 360} / 0.65),
            inset 2px 0 8px oklch(0.95 0.12 ${(coreHue + 320) % 360} / 0.35),
            0 8px 22px oklch(0.50 0.18 ${coreHue} / 0.36)
          `,
          border: `1.5px solid oklch(0.98 0.05 ${coreHue} / 0.52)`,
        }}
      >
        {/* Bright curved candy-glass top sheen */}
        <div
          aria-hidden="true"
          className="absolute pointer-events-none"
          style={{
            top: '10%',
            left: '14%',
            width: '40%',
            height: '21%',
            borderRadius: '999px',
            background: 'linear-gradient(180deg, oklch(1 0 0 / 0.92), oklch(1 0 0 / 0.12))',
            transform: 'rotate(-24deg)',
          }}
        />
        {/* Secondary specular sparkle dot */}
        <div
          aria-hidden="true"
          className="absolute rounded-full pointer-events-none"
          style={{
            top: '29%',
            left: '11%',
            width: Math.max(2.5, size * 0.085),
            height: Math.max(2.5, size * 0.085),
            background: 'oklch(1 0 0 / 0.88)',
            boxShadow: '0 0 6px oklch(1 0 0 / 0.8)',
          }}
        />
        {/* Bottom internal bounce rim */}
        <div
          aria-hidden="true"
          className="absolute pointer-events-none"
          style={{
            bottom: '8%',
            right: '16%',
            width: '38%',
            height: '11%',
            borderRadius: '999px',
            background: `oklch(0.95 0.14 ${(coreHue + 32) % 360} / 0.55)`,
            filter: 'blur(2px)',
            transform: 'rotate(-10deg)',
          }}
        />

        {/* Cute expressive face */}
        {showFace && (
          <div
            aria-hidden="true"
            className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none"
            style={{ paddingTop: Math.round(size * 0.10) }}
          >
            <div className="flex items-center" style={{ gap: eyeGap }}>
              {[0, 1].map((idx) => (
                <div
                  key={idx}
                  className={mood === 'thinking' ? '' : 'jelly-eye'}
                  style={{
                    width: eyeSize,
                    height: mood === 'happy' ? Math.max(2.5, Math.round(eyeSize * 0.62)) : Math.round(eyeSize * 1.2),
                    borderRadius: mood === 'happy' ? '999px 999px 2px 2px' : '999px',
                    background: 'oklch(0.14 0.04 280 / 0.94)',
                    boxShadow: '0 1px 1px oklch(1 0 0 / 0.35)',
                    position: 'relative',
                  }}
                >
                  {mood !== 'happy' && (
                    <>
                      <span
                        className="absolute rounded-full"
                        style={{
                          top: '14%',
                          left: '18%',
                          width: Math.max(1.5, eyeSize * 0.42),
                          height: Math.max(1.5, eyeSize * 0.42),
                          background: 'oklch(1 0 0 / 0.98)',
                        }}
                      />
                      <span
                        className="absolute rounded-full"
                        style={{
                          bottom: '18%',
                          right: '18%',
                          width: Math.max(1, eyeSize * 0.22),
                          height: Math.max(1, eyeSize * 0.22),
                          background: 'oklch(1 0 0 / 0.72)',
                        }}
                      />
                    </>
                  )}
                </div>
              ))}
            </div>
            {size >= 30 && (
              <div
                className="relative flex items-center justify-between"
                style={{ width: eyeGap + eyeSize * 3.4, marginTop: 1 }}
              >
                <span
                  style={{
                    width: blushW,
                    height: Math.max(2.5, blushW * 0.56),
                    borderRadius: '999px',
                    background: 'oklch(0.84 0.20 355 / 0.52)',
                    filter: 'blur(0.7px)',
                  }}
                />
                {mood === 'idle' || mood === 'happy' ? (
                  <span
                    style={{
                      width: Math.max(5, Math.round(size * 0.13)),
                      height: Math.max(3, Math.round(size * 0.065)),
                      borderBottom: '1.8px solid oklch(0.14 0.04 280 / 0.74)',
                      borderRadius: '0 0 999px 999px',
                      marginTop: -2,
                    }}
                  />
                ) : mood === 'thinking' ? (
                  <span
                    style={{
                      width: Math.max(4, Math.round(size * 0.085)),
                      height: Math.max(4, Math.round(size * 0.085)),
                      borderRadius: '999px',
                      border: '1.6px solid oklch(0.14 0.04 280 / 0.72)',
                      marginTop: -1,
                    }}
                  />
                ) : (
                  <span
                    style={{
                      width: Math.max(5, Math.round(size * 0.11)),
                      height: 2,
                      background: 'oklch(0.14 0.04 280 / 0.78)',
                      borderRadius: '999px',
                    }}
                  />
                )}
                <span
                  style={{
                    width: blushW,
                    height: Math.max(2.5, blushW * 0.56),
                    borderRadius: '999px',
                    background: 'oklch(0.84 0.20 355 / 0.52)',
                    filter: 'blur(0.7px)',
                  }}
                />
              </div>
            )}
          </div>
        )}
      </div>
    </motion.div>
  );
}
