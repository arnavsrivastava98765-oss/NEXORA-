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
    float a = 0.50;
    for (int i = 0; i < 4; i++) {
      v += a * noise(p);
      p = p * 2.03 + vec3(0.19, -0.21, 0.29);
      a *= 0.48;
    }
    return v;
  }

  void main() {
    vec3 p = position;
    float t = uTime * (0.24 + uEnergy * 0.55);
    float n1 = fbm(normalize(p) * 1.35 + vec3(t * 0.28, -t * 0.20, t * 0.16));
    float n2 = fbm(normalize(p) * 2.5 - vec3(t * 0.18, t * 0.22, -t * 0.14) + n1 * 0.45);
    // Crisp architectural silhouette — subtle silky breath instead of bumpy edge noise
    float disp = (n1 * 0.65 + n2 * 0.35 - 0.5) * (0.048 + uEnergy * 0.085);

    vec3 ptrDir = normalize(vec3(uPointer.x * 0.72, uPointer.y * 0.72, 1.0));
    float pull = max(0.0, dot(normalize(p), ptrDir));
    disp += pow(pull, 3.6) * 0.028;

    vec3 displaced = p + normal * disp;
    vNoise = n1 * 0.62 + n2 * 0.38;

    vec4 mvPos = modelViewMatrix * vec4(displaced, 1.0);
    vViewPos = -mvPos.xyz;
    vNormal = normalize(normalMatrix * normalize(normal + (displaced - p) * 0.24));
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
    float fresnel = pow(1.0 - ndotv, 3.4);
    float satinRim = pow(1.0 - ndotv, 1.65);

    // Anodized dark brushed obsidian-titanium core
    vec3 obsidian = vec3(0.056, 0.058, 0.066);
    float brushed = 0.5 + 0.5 * sin(N.y * 62.0 + vNoise * 5.2);
    float grain = smoothstep(0.28, 0.85, vNoise);

    // Broad softbox studio key (top-left) + whisper sapphire edge fill (bottom-right)
    vec3 L1 = normalize(vec3(-0.55, 0.76, 0.78));
    vec3 L2 = normalize(vec3(0.84, -0.36, 0.42));
    vec3 H1 = normalize(L1 + V);
    vec3 H2 = normalize(L2 + V);

    float diff1 = max(dot(N, L1), 0.0);
    float specBroad = pow(max(dot(N, H1), 0.0), 14.0);
    float specSharp = pow(max(dot(N, H1), 0.0), 82.0);
    float specFill = pow(max(dot(N, H2), 0.0), 18.0);

    float band = 0.5 + 0.5 * sin(vNoise * 6.0 + uTime * 0.28);
    vec3 edgeTint = mix(uAccent, uAccent2, 0.36 + band * 0.32);

    vec3 col = obsidian;
    col += vec3(0.11, 0.115, 0.128) * diff1 * (0.72 + brushed * 0.18);
    col += edgeTint * satinRim * (0.14 + uEnergy * 0.18);
    col += edgeTint * fresnel * (0.76 + uEnergy * 0.42);
    col += vec3(0.95, 0.94, 0.92) * specBroad * 0.22;
    col += vec3(0.98, 0.97, 0.95) * specSharp * 0.58;
    col += uAccent * specFill * 0.26;
    col += vec3(0.90, 0.91, 0.94) * grain * 0.065;
    col += vec3(0.96, 0.96, 0.98) * pow(1.0 - ndotv, 6.2) * 0.34;

    gl_FragColor = vec4(col, 1.0);
  }
`;

/**
 * FRIDAY Living Neural Core — real-time 60fps Three.js GLSL liquid titanium-obsidian
 * sculpture (architectural contrast against the cute gummy-glass JellyOrb crew).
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
    renderer.toneMappingExposure = 1.06;
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 20);
    camera.position.z = 4.25;

    const group = new THREE.Group();
    scene.add(group);

    const geo = new THREE.IcosahedronGeometry(0.92, 56);
    const mat = new THREE.ShaderMaterial({
      vertexShader: VERTEX_SHADER,
      fragmentShader: FRAGMENT_SHADER,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uPointer: { value: new THREE.Vector2(0, 0) },
        uAccent: { value: new THREE.Color('#6ea8fe') },
        uAccent2: { value: new THREE.Color('#f2f1ee') },
      },
    });
    const mesh = new THREE.Mesh(geo, mat);
    group.add(mesh);

    // Precision machined gyroscopic orbital rings (executive architectural signature)
    const ringGeo1 = new THREE.TorusGeometry(1.18, 0.011, 16, 128);
    const ringMat1 = new THREE.MeshBasicMaterial({
      color: new THREE.Color('#d7d9e0'),
      transparent: true,
      opacity: 0.42,
    });
    const ring1 = new THREE.Mesh(ringGeo1, ringMat1);
    ring1.rotation.x = Math.PI * 0.39;
    ring1.rotation.y = -0.28;
    group.add(ring1);

    const ringGeo2 = new THREE.TorusGeometry(1.31, 0.008, 12, 128);
    const ringMat2 = new THREE.MeshBasicMaterial({
      color: new THREE.Color('#6ea8fe'),
      transparent: true,
      opacity: 0.28,
    });
    const ring2 = new THREE.Mesh(ringGeo2, ringMat2);
    ring2.rotation.x = Math.PI * 0.56;
    ring2.rotation.y = 0.42;
    group.add(ring2);

    // Subtle precision node spark orbiting the outer sapphire ring
    const sparkGeo = new THREE.SphereGeometry(0.026, 12, 12);
    const sparkMat = new THREE.MeshBasicMaterial({ color: new THREE.Color('#f2f1ee') });
    const spark = new THREE.Mesh(sparkGeo, sparkMat);
    spark.position.set(1.31, 0, 0);
    ring2.add(spark);

    const prefersReduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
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
      const targetEnergy = st === 'streaming' ? 1.0 : st === 'alert' ? 0.65 : 0.0;
      energy += (targetEnergy - energy) * 0.06;

      mat.uniforms.uTime.value = elapsed;
      mat.uniforms.uEnergy.value = energy;
      mat.uniforms.uPointer.value.lerp(targetPtr, 0.06);

      if (st === 'alert') {
        mat.uniforms.uAccent.value.lerp(new THREE.Color('#fb7185'), 0.08);
        mat.uniforms.uAccent2.value.lerp(new THREE.Color('#fbbf24'), 0.08);
        ringMat2.color.lerp(new THREE.Color('#fb7185'), 0.08);
        ringMat2.opacity = 0.42;
      } else if (st === 'streaming') {
        mat.uniforms.uAccent.value.lerp(new THREE.Color('#6ea8fe'), 0.08);
        mat.uniforms.uAccent2.value.lerp(new THREE.Color('#bae6fd'), 0.08);
        ringMat2.color.lerp(new THREE.Color('#6ea8fe'), 0.08);
        ringMat2.opacity = 0.56;
      } else {
        mat.uniforms.uAccent.value.lerp(new THREE.Color('#6ea8fe'), 0.05);
        mat.uniforms.uAccent2.value.lerp(new THREE.Color('#f2f1ee'), 0.05);
        ringMat2.color.lerp(new THREE.Color('#6ea8fe'), 0.05);
        ringMat2.opacity = 0.28;
      }

      if (!prefersReduced) {
        const px = mat.uniforms.uPointer.value.x;
        const py = mat.uniforms.uPointer.value.y;
        const spinBoost = st === 'streaming' ? 1.85 : 1.0;
        mesh.rotation.y = elapsed * 0.14 * spinBoost + px * 0.26;
        mesh.rotation.x = Math.sin(elapsed * 0.11) * 0.10 - py * 0.18;
        ring1.rotation.z = elapsed * 0.18 * spinBoost;
        ring1.rotation.x = Math.PI * 0.39 - py * 0.24;
        ring1.rotation.y = -0.28 + px * 0.24;
        ring2.rotation.z = -elapsed * 0.26 * spinBoost;
        ring2.rotation.x = Math.PI * 0.56 + py * 0.18;
        ring2.rotation.y = 0.42 - px * 0.2;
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
      ringGeo1.dispose();
      ringMat1.dispose();
      ringGeo2.dispose();
      ringMat2.dispose();
      sparkGeo.dispose();
      sparkMat.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement);
      }
    };
  }, [size, useShader]);

  const fallbackGrad =
    state === 'alert'
      ? 'radial-gradient(circle at 32% 28%, #fde68a 0%, #fb7185 36%, #1f0a0e 78%, #0d0d0f 100%)'
      : state === 'streaming'
        ? 'radial-gradient(circle at 30% 24%, #f2f1ee 0%, #6ea8fe 32%, #131c2b 74%, #0d0d0f 100%)'
        : 'radial-gradient(circle at 30% 24%, #f2f1ee 0%, #8692a6 26%, #1c1d21 66%, #0d0d0f 100%)';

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
            border: '1px solid rgba(242,241,238,0.18)',
            boxShadow: 'inset 0 1px 4px rgba(255,255,255,0.38), 0 8px 22px rgba(0,0,0,0.48)',
          }}
        />
      )}
      {showTelemetry && state === 'streaming' && (
        <span
          aria-hidden="true"
          className="friday-dot absolute -bottom-1 w-2 h-2 rounded-full bg-[var(--accent)]"
        />
      )}
    </div>
  );
}
