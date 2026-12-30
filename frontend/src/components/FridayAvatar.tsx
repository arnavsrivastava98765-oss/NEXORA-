import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';

export type FridayState = 'idle' | 'streaming' | 'alert';

interface FridayAvatarProps {
  size?: number;
  state?: FridayState;
  showTelemetry?: boolean;
  label?: string;
  className?: string;
}

const VERTEX_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform vec2 uPointer;

  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying float vNoise;

  // Compact 3D value noise (fast, smooth, GPU-only)
  float hash(vec3 p) {
    p = fract(p * 0.3183099 + 0.1);
    p *= 17.0;
    return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
  }

  float noise(vec3 x) {
    vec3 i = floor(x);
    vec3 f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    return mix(
      mix(mix(hash(i + vec3(0,0,0)), hash(i + vec3(1,0,0)), f.x),
          mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
      mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x),
          mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y),
      f.z
    );
  }

  float fbm(vec3 p) {
    float v = 0.0;
    float a = 0.52;
    for (int i = 0; i < 4; i++) {
      v += a * noise(p);
      p = p * 2.04 + vec3(0.17, -0.23, 0.31);
      a *= 0.48;
    }
    return v;
  }

  void main() {
    vec3 p = position;
    float t = uTime * (0.34 + uEnergy * 0.65);
    float n1 = fbm(normalize(p) * 1.65 + vec3(t * 0.42, -t * 0.31, t * 0.25));
    float n2 = fbm(normalize(p) * 3.1 - vec3(t * 0.28, t * 0.36, -t * 0.2) + n1 * 0.8);
    float disp = (n1 * 0.62 + n2 * 0.38 - 0.5) * (0.22 + uEnergy * 0.16);

    // Subtle pointer attraction pull for living presence
    vec3 ptrDir = normalize(vec3(uPointer.x * 0.9, uPointer.y * 0.9, 1.0));
    float pull = max(0.0, dot(normalize(p), ptrDir));
    disp += pow(pull, 3.0) * 0.065;

    vec3 displaced = p + normal * disp;
    vNoise = n1 * 0.65 + n2 * 0.35;

    vec4 mvPos = modelViewMatrix * vec4(displaced, 1.0);
    vViewPos = -mvPos.xyz;
    vNormal = normalize(normalMatrix * normalize(normal + (displaced - p) * 0.4));
    gl_Position = projectionMatrix * mvPos;
  }
`;

const FRAGMENT_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform vec3 uAccent;
  uniform vec3 uAccent2;

  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying float vNoise;

  void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float ndotv = clamp(dot(N, V), 0.0, 1.0);
    float fresnel = pow(1.0 - ndotv, 2.65);
    float coreRim = pow(1.0 - ndotv, 1.35);

    // Sculpted obsidian-chrome base
    vec3 obsidian = vec3(0.032, 0.032, 0.045);

    // Studio key, cool fill, and caustic specular lights
    vec3 L1 = normalize(vec3(-0.65, 0.78, 0.72));
    vec3 L2 = normalize(vec3(0.85, -0.35, 0.48));
    vec3 H1 = normalize(L1 + V);
    vec3 H2 = normalize(L2 + V);

    float spec1 = pow(max(dot(N, H1), 0.0), 46.0);
    float spec2 = pow(max(dot(N, H2), 0.0), 22.0);
    float sheen = smoothstep(0.32, 0.78, vNoise);

    // Prismatic chromatic caustic band (subtle, editorial, never neon soup)
    float band = 0.5 + 0.5 * sin(vNoise * 9.0 + uTime * 0.45);
    vec3 iris = mix(uAccent, uAccent2, band);

    vec3 col = obsidian;
    col += iris * coreRim * (0.28 + uEnergy * 0.25);
    col += iris * fresnel * (1.15 + uEnergy * 0.55);
    col += vec3(0.96, 0.96, 1.0) * spec1 * 1.15;
    col += uAccent2 * spec2 * 0.55;
    col += iris * sheen * 0.16;

    // Slight crisp inner horizon lift for liquid glass depth
    col += vec3(0.92, 0.91, 1.0) * pow(1.0 - ndotv, 5.0) * 0.42;

    gl_FragColor = vec4(col, 1.0);
  }
`;

/**
 * FRIDAY Living Neural Core — real-time 60fps Three.js GLSL liquid-obsidian
 * sculpture (zero cartoon SVG face). Falls back gracefully to a sleek CSS
 * matte-obsidian specular orb when WebGL is unavailable (e.g. jsdom tests).
 */
export function FridayAvatar({
  size = 44,
  state = 'idle',
  showTelemetry = false,
  label = 'FRIDAY AI commander',
  className = '',
}: FridayAvatarProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<FridayState>(state);
  const [webglOk, setWebglOk] = useState(true);
  stateRef.current = state;

  // Use real WebGL shader on hero / medium orbs (keep tiny icons feather-light)
  const useShader = size >= 96 && webglOk;

  useEffect(() => {
    if (!useShader) return;
    const host = hostRef.current;
    if (!host) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'high-performance' });
    } catch {
      setWebglOk(false);
      return;
    }

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(dpr);
    renderer.setSize(size, size);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 20);
    camera.position.z = 3.65;

    const geo = new THREE.IcosahedronGeometry(1.0, 48);
    const mat = new THREE.ShaderMaterial({
      vertexShader: VERTEX_SHADER,
      fragmentShader: FRAGMENT_SHADER,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uPointer: { value: new THREE.Vector2(0, 0) },
        uAccent: { value: new THREE.Color('#8b7cff') },
        uAccent2: { value: new THREE.Color('#e0a8ff') },
      },
    });
    const mesh = new THREE.Mesh(geo, mat);
    scene.add(mesh);

    const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const targetPtr = new THREE.Vector2(0, 0);
    const onMove = (e: PointerEvent) => {
      const rect = host.getBoundingClientRect();
      const nx = ((e.clientX - (rect.left + rect.width / 2)) / window.innerWidth) * 2.2;
      const ny = -((e.clientY - (rect.top + rect.height / 2)) / window.innerHeight) * 2.2;
      targetPtr.set(THREE.MathUtils.clamp(nx, -1, 1), THREE.MathUtils.clamp(ny, -1, 1));
    };
    window.addEventListener('pointermove', onMove, { passive: true });

    let rafId = 0;
    const t0 = performance.now();
    let energy = 0;

    const tick = (now: number) => {
      const elapsed = prefersReduced ? 0.4 : (now - t0) / 1000;
      const st = stateRef.current;
      const targetEnergy = st === 'streaming' ? 1.0 : st === 'alert' ? 0.6 : 0.0;
      energy += (targetEnergy - energy) * 0.06;

      mat.uniforms.uTime.value = elapsed;
      mat.uniforms.uEnergy.value = energy;
      mat.uniforms.uPointer.value.lerp(targetPtr, 0.06);

      if (st === 'alert') {
        mat.uniforms.uAccent.value.lerp(new THREE.Color('#f87171'), 0.08);
        mat.uniforms.uAccent2.value.lerp(new THREE.Color('#fbbf24'), 0.08);
      } else if (st === 'streaming') {
        mat.uniforms.uAccent.value.lerp(new THREE.Color('#a78bfa'), 0.08);
        mat.uniforms.uAccent2.value.lerp(new THREE.Color('#f0abfc'), 0.08);
      } else {
        mat.uniforms.uAccent.value.lerp(new THREE.Color('#8b7cff'), 0.05);
        mat.uniforms.uAccent2.value.lerp(new THREE.Color('#e0a8ff'), 0.05);
      }

      if (!prefersReduced) {
        mesh.rotation.y = elapsed * 0.16 + mat.uniforms.uPointer.value.x * 0.3;
        mesh.rotation.x = Math.sin(elapsed * 0.12) * 0.15 - mat.uniforms.uPointer.value.y * 0.25;
      }

      renderer.render(scene, camera);
      if (!prefersReduced) {
        rafId = requestAnimationFrame(tick);
      }
    };
    rafId = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener('pointermove', onMove);
      geo.dispose();
      mat.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement);
      }
    };
  }, [size, useShader]);

  const fallbackGrad =
    state === 'alert'
      ? 'radial-gradient(circle at 32% 28%, #fde68a 0%, #ef4444 36%, #18080b 78%, #070709 100%)'
      : state === 'streaming'
        ? 'radial-gradient(circle at 32% 28%, #fdf4ff 0%, #a78bfa 34%, #1a1230 74%, #07070a 100%)'
        : 'radial-gradient(circle at 32% 26%, #f4f4f6 0%, #8b7cff 28%, #151422 68%, #070709 100%)';

  return (
    <div
      role="img"
      aria-label={label}
      className={`relative inline-flex items-center justify-center shrink-0 select-none ${className}`}
      style={{ width: size, height: size }}
    >
      {useShader ? (
        <div ref={hostRef} className="w-full h-full flex items-center justify-center" />
      ) : (
        <div
          aria-hidden="true"
          className="w-full h-full rounded-full"
          style={{
            background: fallbackGrad,
            border: '1px solid rgba(255,255,255,0.16)',
            boxShadow: 'inset 0 1px 4px rgba(255,255,255,0.35), 0 8px 24px rgba(0,0,0,0.55)',
          }}
        />
      )}
      {showTelemetry && state === 'streaming' && (
        <span
          aria-hidden="true"
          className="absolute -bottom-1 w-2 h-2 rounded-full bg-[var(--accent)] animate-pulse"
        />
      )}
    </div>
  );
}
