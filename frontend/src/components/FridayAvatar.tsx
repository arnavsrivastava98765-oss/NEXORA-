import { useEffect, useId, useRef, useState } from 'react';
import * as THREE from 'three';

export type FridayState = 'idle' | 'streaming' | 'alert';

interface FridayAvatarProps {
  size?: number;
  state?: FridayState;
  statusLabel?: string;
  showTelemetry?: boolean;
  label?: string;
  className?: string;
}

const PARTICLE_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform float uPixelRatio;
  attribute float aPhase;
  attribute float aHeat;
  attribute float aSize;
  varying float vHeat;
  varying float vAlpha;

  void main() {
    vec3 p = position;
    float r = length(p);
    // Serene slow spherical breathing & organic drift
    float breath = sin(uTime * (0.68 + uEnergy * 0.65) + aPhase * 6.2831 + r * 3.1);
    float swirl = uTime * (0.065 + uEnergy * 0.14) * (0.4 + 0.6 * (1.0 - min(r / 1.3, 1.0)));
    float cs = cos(swirl);
    float sn = sin(swirl);
    vec3 spun = vec3(p.x * cs - p.z * sn, p.y, p.x * sn + p.z * cs);
    vec3 displaced = spun * (1.0 + breath * (0.018 + uEnergy * 0.025));

    vec4 mvPos = modelViewMatrix * vec4(displaced, 1.0);
    gl_Position = projectionMatrix * mvPos;

    float twinkle = 0.72 + 0.28 * sin(uTime * (1.1 + uEnergy * 0.9) + aPhase * 19.3);
    float pt = aSize * uPixelRatio * (4.1 / max(1.0, -mvPos.z)) * (0.85 + 0.25 * twinkle + uEnergy * 0.14);
    gl_PointSize = clamp(pt, 1.2, 22.0);

    vHeat = clamp(aHeat + 0.12 * twinkle * uEnergy, 0.0, 1.0);
    vAlpha = clamp((0.28 + 0.56 * aHeat) * twinkle, 0.14, 0.92);
  }
`;

const PARTICLE_FRAG = /* glsl */ `
  uniform vec3 uDeepColor;
  uniform vec3 uMidColor;
  uniform vec3 uHotColor;
  varying float vHeat;
  varying float vAlpha;

  void main() {
    vec2 uv = gl_PointCoord - 0.5;
    float d = length(uv);
    if (d > 0.5) discard;
    // Soft luminous exponential glow — zero blocky pixels
    float core = exp(-d * d * 18.0);
    float halo = pow(max(0.0, 1.0 - d * 2.0), 2.3) * 0.55;
    float intensity = core + halo;

    vec3 col = mix(uDeepColor, uMidColor, smoothstep(0.05, 0.55, vHeat));
    col = mix(col, uHotColor, smoothstep(0.58, 0.98, vHeat));
    gl_FragColor = vec4(col * intensity, intensity * vAlpha);
  }
`;

const BAND_VERT = /* glsl */ `
  varying vec2 vUv;
  varying vec3 vNormal;
  varying vec3 vViewPos;
  void main() {
    vUv = uv;
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    vViewPos = -mvPos.xyz;
    vNormal = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * mvPos;
  }
`;

const BAND_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uSeed;
  uniform float uOpacity;
  uniform vec3 uDeepColor;
  uniform vec3 uMidColor;
  uniform vec3 uHotColor;
  varying vec2 vUv;
  varying vec3 vNormal;
  varying vec3 vViewPos;

  void main() {
    // Traveling plasma energy streaks along the golden orbital bands
    float p1 = 0.5 + 0.5 * sin(vUv.x * 26.0 - uTime * uSpeed + uSeed);
    float p2 = 0.5 + 0.5 * sin(vUv.x * 58.0 + uTime * (uSpeed * 0.6) - uSeed * 2.1);
    float packet = pow(p1, 2.2) * 0.68 + pow(p2, 3.0) * 0.42;

    // Cross-section soft tube glow
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float edge = pow(abs(dot(N, V)), 0.75);

    vec3 col = mix(uDeepColor, uMidColor, 0.4 + 0.6 * packet);
    col = mix(col, uHotColor, pow(packet, 2.4) * 0.72);
    float alpha = (0.16 + 0.84 * packet) * edge * uOpacity;
    gl_FragColor = vec4(col, alpha);
  }
`;

const CORE_IRIS_VERT = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const CORE_IRIS_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform vec3 uDeepColor;
  uniform vec3 uMidColor;
  uniform vec3 uHotColor;
  varying vec2 vUv;

  void main() {
    vec2 p = vUv * 2.0 - 1.0;
    float d = length(p);
    float ang = atan(p.y, p.x);

    // Reference Age-of-Ultron hollow dark center iris ringed by glowing molten solar filaments
    float innerRing = exp(-pow((d - 0.24) / 0.085, 2.0));
    float midRing = exp(-pow((d - 0.44) / 0.14, 2.0)) * 0.58;
    float outerHaze = exp(-pow((d - 0.52) / 0.34, 2.0)) * 0.26;
    float rays = 0.65 + 0.35 * sin(ang * 14.0 + uTime * 0.7 + d * 12.0);
    float fine = 0.7 + 0.3 * sin(ang * 29.0 - uTime * 0.95 - d * 18.0);
    float glow = (innerRing * (1.15 + 0.25 * uEnergy) + midRing * rays + outerHaze * fine);

    // Dark recessed center void so it reads like a true living AI iris/pupil
    float pupilMask = smoothstep(0.08, 0.22, d);
    glow *= pupilMask;
    float fadeOut = 1.0 - smoothstep(0.72, 1.0, d);
    glow *= fadeOut;

    vec3 col = mix(uDeepColor, uMidColor, smoothstep(0.12, 0.62, glow));
    col = mix(col, uHotColor, smoothstep(0.68, 1.25, glow));
    gl_FragColor = vec4(col, clamp(glow, 0.0, 0.96));
  }
`;

const SHELL_FRAG = /* glsl */ `
  uniform vec3 uMidColor;
  uniform vec3 uDeepColor;
  uniform float uTime;
  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying vec2 vUv;

  void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float fresnel = pow(1.0 - abs(dot(N, V)), 3.8);
    float wisp = 0.45 + 0.55 * sin(vUv.y * 22.0 - uTime * 0.45 + vUv.x * 11.0);
    float breakUp = smoothstep(0.25, 0.9, 0.5 + 0.5 * sin(vUv.x * 17.0 + uTime * 0.3) * cos(vUv.y * 13.0));
    vec3 col = mix(uDeepColor, uMidColor, fresnel * wisp);
    gl_FragColor = vec4(col, fresnel * wisp * breakUp * 0.22);
  }
`;

const FILAMENT_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  attribute float aT;
  attribute float aSeed;
  varying float vGlow;
  varying float vT;

  void main() {
    vT = aT;
    float wave = sin(aT * 10.0 - uTime * (1.1 + uEnergy * 1.4) + aSeed * 6.2831);
    float pulse = pow(0.5 + 0.5 * wave, 2.4);
    vGlow = 0.28 + 0.72 * pulse;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const FILAMENT_FRAG = /* glsl */ `
  uniform vec3 uMidColor;
  uniform vec3 uHotColor;
  varying float vGlow;
  varying float vT;

  void main() {
    float endFade = smoothstep(0.0, 0.14, vT) * (1.0 - smoothstep(0.84, 1.0, vT));
    vec3 col = mix(uMidColor, uHotColor, pow(vGlow, 1.8));
    gl_FragColor = vec4(col, vGlow * endFade * 0.56);
  }
`;

/* Deterministic PRNG so neural clusters stay composed and beautiful across reloads */
function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Movie-accurate Age-of-Ultron / Stark molten-gold holographic FRIDAY neural sphere.
 * Continuously revolves in serene slow motion with warm additive amber light over
 * a seamless feathered smoky depth cushion (never harsh, never blinding, never irritating
 * on the porcelain-white studio stage).
 */
export function FridayAvatar({
  size = 44,
  state = 'idle',
  statusLabel,
  showTelemetry = false,
  label = 'FRIDAY molten-gold neural hologram',
  className = '',
}: FridayAvatarProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<FridayState>(state);
  const [webglOk, setWebglOk] = useState(true);
  const uid = useId().replace(/:/g, '');
  stateRef.current = state;

  const isHero = size >= 96;
  const useShader = isHero && webglOk;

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
    renderer.setClearColor(0x000000, 0);
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 26);
    camera.position.z = 3.95;

    const disposables: Array<{ dispose: () => void }> = [];
    const root = new THREE.Group();
    scene.add(root);

    // Palette targets (rich non-glare molten amber-gold, copper bronze, soft cream highlights)
    const deepGold = new THREE.Color('#9a3412');
    const midGold = new THREE.Color('#f59e0b');
    const hotGold = new THREE.Color('#fef08a');

    // Layer 1: Hollow molten-gold central iris billboard (faces camera for true movie pupil look!)
    const irisGeo = new THREE.PlaneGeometry(1.18, 1.18);
    const irisMat = new THREE.ShaderMaterial({
      vertexShader: CORE_IRIS_VERT,
      fragmentShader: CORE_IRIS_FRAG,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uDeepColor: { value: deepGold.clone() },
        uMidColor: { value: midGold.clone() },
        uHotColor: { value: hotGold.clone() },
      },
    });
    const irisMesh = new THREE.Mesh(irisGeo, irisMat);
    scene.add(irisMesh);
    disposables.push(irisGeo, irisMat);

    // Dark recessed center pupil backing behind iris with soft feathered alpha edge
    const voidGeo = new THREE.CircleGeometry(0.115, 32);
    const voidMat = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      vertexShader: CORE_IRIS_VERT,
      fragmentShader: `
        varying vec2 vUv;
        void main() {
          float d = length(vUv * 2.0 - 1.0);
          float a = (1.0 - smoothstep(0.45, 1.0, d)) * 0.90;
          gl_FragColor = vec4(0.05, 0.035, 0.02, a);
        }
      `,
    });
    const voidMesh = new THREE.Mesh(voidGeo, voidMat);
    voidMesh.position.z = -0.02;
    scene.add(voidMesh);
    disposables.push(voidGeo, voidMat);

    // Layer 2: 3,800 organically clustered golden neural particles across volumetric shells
    const rng = mulberry32(42197);
    const count = 3800;
    const positions = new Float32Array(count * 3);
    const phases = new Float32Array(count);
    const heats = new Float32Array(count);
    const sizes = new Float32Array(count);

    // Generate 14 neural "continent" hotspot centers on the sphere so dust clusters like the film!
    const centers: THREE.Vector3[] = [];
    for (let c = 0; c < 14; c++) {
      const u = rng() * 2 - 1;
      const th = rng() * Math.PI * 2;
      const sr = Math.sqrt(Math.max(0, 1 - u * u));
      centers.push(new THREE.Vector3(sr * Math.cos(th), u, sr * Math.sin(th)).normalize());
    }

    const tmpV = new THREE.Vector3();
    for (let i = 0; i < count; i++) {
      const mode = rng();
      let radius = 1.05;
      if (mode < 0.24) {
        // Inner core blazing ring & halo dust
        radius = 0.22 + Math.pow(rng(), 1.3) * 0.42;
      } else if (mode < 0.56) {
        // Mid branching cloud shell
        radius = 0.56 + rng() * 0.46;
      } else {
        // Outer clustered neural meridian shell + wispy edge corona
        radius = 0.96 + (rng() - 0.36) * 0.32;
      }

      if (rng() < 0.72) {
        // Cluster around hotspot continents for authentic organic glowing patchiness
        const ctr = centers[Math.floor(rng() * centers.length)];
        const jitter = new THREE.Vector3((rng() - 0.5) * 0.95, (rng() - 0.5) * 0.95, (rng() - 0.5) * 0.95);
        tmpV.copy(ctr).multiplyScalar(1.3).add(jitter).normalize().multiplyScalar(radius);
      } else {
        // Equatorial / meridian golden band dust
        const bandAng = rng() * Math.PI * 2;
        const spread = (rng() - 0.5) * 0.22;
        const bandIdx = i % 3;
        if (bandIdx === 0) {
          tmpV.set(Math.cos(bandAng) * radius, spread, Math.sin(bandAng) * radius);
        } else if (bandIdx === 1) {
          tmpV.set(Math.cos(bandAng) * radius, Math.sin(bandAng) * radius, spread);
        } else {
          tmpV.set(spread, Math.sin(bandAng) * radius, Math.cos(bandAng) * radius);
        }
      }

      positions[i * 3] = tmpV.x;
      positions[i * 3 + 1] = tmpV.y;
      positions[i * 3 + 2] = tmpV.z;
      phases[i] = rng();
      heats[i] = Math.pow(rng(), mode < 0.24 ? 0.65 : 1.05);
      sizes[i] = mode < 0.24 ? 3.8 + rng() * 4.5 : 2.1 + Math.pow(rng(), 2.2) * 6.2;
    }

    const pGeo = new THREE.BufferGeometry();
    pGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    pGeo.setAttribute('aPhase', new THREE.BufferAttribute(phases, 1));
    pGeo.setAttribute('aHeat', new THREE.BufferAttribute(heats, 1));
    pGeo.setAttribute('aSize', new THREE.BufferAttribute(sizes, 1));

    const pMat = new THREE.ShaderMaterial({
      vertexShader: PARTICLE_VERT,
      fragmentShader: PARTICLE_FRAG,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uPixelRatio: { value: dpr },
        uDeepColor: { value: deepGold.clone() },
        uMidColor: { value: midGold.clone() },
        uHotColor: { value: hotGold.clone() },
      },
    });
    const particleCloud = new THREE.Points(pGeo, pMat);
    root.add(particleCloud);
    disposables.push(pGeo, pMat);

    // Layer 3: 54 curved radiating & bridging neural filaments (organic electrical tendrils!)
    const filPos: number[] = [];
    const filT: number[] = [];
    const filSeed: number[] = [];
    const filSteps = 14;
    for (let f = 0; f < 54; f++) {
      const a = centers[f % centers.length].clone();
      const b = f < 30
        ? a.clone().multiplyScalar(0.24) // radiating straight out from hollow core
        : centers[(f * 5 + 3) % centers.length].clone().multiplyScalar(0.95 + rng() * 0.14); // outer neural bridge
      const start = b;
      const end = f < 30 ? a.clone().multiplyScalar(0.92 + rng() * 0.18) : a.clone().multiplyScalar(0.96);
      const mid = start.clone().lerp(end, 0.5).add(
        new THREE.Vector3((rng() - 0.5) * 0.34, (rng() - 0.5) * 0.34, (rng() - 0.5) * 0.34)
      );
      if (f >= 30) mid.normalize().multiplyScalar(1.04 + rng() * 0.08);
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end);
      const pts = curve.getPoints(filSteps);
      const seed = rng();
      for (let s = 0; s < filSteps; s++) {
        filPos.push(pts[s].x, pts[s].y, pts[s].z, pts[s + 1].x, pts[s + 1].y, pts[s + 1].z);
        filT.push(s / filSteps, (s + 1) / filSteps);
        filSeed.push(seed, seed);
      }
    }
    const fGeo = new THREE.BufferGeometry();
    fGeo.setAttribute('position', new THREE.Float32BufferAttribute(filPos, 3));
    fGeo.setAttribute('aT', new THREE.Float32BufferAttribute(filT, 1));
    fGeo.setAttribute('aSeed', new THREE.Float32BufferAttribute(filSeed, 1));
    const fMat = new THREE.ShaderMaterial({
      vertexShader: FILAMENT_VERT,
      fragmentShader: FILAMENT_FRAG,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uMidColor: { value: midGold.clone() },
        uHotColor: { value: hotGold.clone() },
      },
    });
    const filaments = new THREE.LineSegments(fGeo, fMat);
    root.add(filaments);
    disposables.push(fGeo, fMat);

    // Layer 4: 4 intersecting volumetric translucent golden orbital meridian bands (movie-matched sweep!)
    const bandConfigs = [
      { r: 1.04, tube: 0.044, rx: Math.PI * 0.42, ry: -0.26, rz: 0.0, op: 0.72, speed: 0.85, seed: 0.4 },
      { r: 1.01, tube: 0.028, rx: Math.PI * 0.14, ry: 0.68, rz: 0.5, op: 0.62, speed: -0.68, seed: 2.1 },
      { r: 0.80, tube: 0.030, rx: Math.PI * 0.55, ry: 0.34, rz: -0.4, op: 0.66, speed: 0.95, seed: 4.0 },
      { r: 1.11, tube: 0.015, rx: -0.35, ry: 0.18, rz: 0.82, op: 0.74, speed: -0.52, seed: 5.2 },
    ];
    const bands: Array<{ mesh: THREE.Mesh; mat: THREE.ShaderMaterial; cfg: typeof bandConfigs[number] }> = [];
    for (const cfg of bandConfigs) {
      const bGeo = new THREE.TorusGeometry(cfg.r, cfg.tube, 12, 128);
      const bMat = new THREE.ShaderMaterial({
        vertexShader: BAND_VERT,
        fragmentShader: BAND_FRAG,
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        uniforms: {
          uTime: { value: 0 },
          uSpeed: { value: cfg.speed },
          uSeed: { value: cfg.seed },
          uOpacity: { value: cfg.op },
          uDeepColor: { value: deepGold.clone() },
          uMidColor: { value: midGold.clone() },
          uHotColor: { value: hotGold.clone() },
        },
      });
      const bMesh = new THREE.Mesh(bGeo, bMat);
      bMesh.rotation.set(cfg.rx, cfg.ry, cfg.rz);
      root.add(bMesh);
      bands.push({ mesh: bMesh, mat: bMat, cfg });
      disposables.push(bGeo, bMat);
    }

    // Layer 5: Subtle outer golden Fresnel energy envelope wrapping the whole sphere
    const shellGeo = new THREE.SphereGeometry(1.13, 36, 36);
    const shellMat = new THREE.ShaderMaterial({
      vertexShader: BAND_VERT,
      fragmentShader: SHELL_FRAG,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      uniforms: {
        uTime: { value: 0 },
        uMidColor: { value: midGold.clone() },
        uDeepColor: { value: deepGold.clone() },
      },
    });
    const shellMesh = new THREE.Mesh(shellGeo, shellMat);
    root.add(shellMesh);
    disposables.push(shellGeo, shellMat);

    const prefersReduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const targetPtr = new THREE.Vector2(0, 0);
    const curPtr = new THREE.Vector2(0, 0);
    const onMove = (e: PointerEvent) => {
      const rect = host.getBoundingClientRect();
      const nx = ((e.clientX - (rect.left + rect.width * 0.5)) / window.innerWidth) * 2.0;
      const ny = -((e.clientY - (rect.top + rect.height * 0.5)) / window.innerHeight) * 2.0;
      targetPtr.set(THREE.MathUtils.clamp(nx, -1, 1), THREE.MathUtils.clamp(ny, -1, 1));
    };
    window.addEventListener('pointermove', onMove, { passive: true });

    let rafId = 0;
    const t0 = performance.now();
    let energy = 0;

    const tgtDeep = new THREE.Color();
    const tgtMid = new THREE.Color();
    const tgtHot = new THREE.Color();

    const tick = (now: number) => {
      const elapsed = prefersReduced ? 1.5 : (now - t0) / 1000;
      const st = stateRef.current;
      const targetEnergy = st === 'streaming' ? 1.0 : st === 'alert' ? 0.65 : 0.0;
      energy += (targetEnergy - energy) * 0.04;

      if (st === 'alert') {
        tgtDeep.set('#9f1239');
        tgtMid.set('#f43f5e');
        tgtHot.set('#fecdd3');
      } else if (st === 'streaming') {
        tgtDeep.set('#b45309');
        tgtMid.set('#fbbf24');
        tgtHot.set('#fffbeb');
      } else {
        tgtDeep.set('#9a3412');
        tgtMid.set('#f59e0b');
        tgtHot.set('#fde68a');
      }

      [pMat, irisMat].forEach((m) => {
        m.uniforms.uDeepColor.value.lerp(tgtDeep, 0.05);
        m.uniforms.uMidColor.value.lerp(tgtMid, 0.05);
        m.uniforms.uHotColor.value.lerp(tgtHot, 0.05);
        m.uniforms.uTime.value = elapsed;
        m.uniforms.uEnergy.value = energy;
      });
      fMat.uniforms.uMidColor.value.lerp(tgtMid, 0.05);
      fMat.uniforms.uHotColor.value.lerp(tgtHot, 0.05);
      fMat.uniforms.uTime.value = elapsed;
      fMat.uniforms.uEnergy.value = energy;
      shellMat.uniforms.uMidColor.value.lerp(tgtMid, 0.05);
      shellMat.uniforms.uDeepColor.value.lerp(tgtDeep, 0.05);
      shellMat.uniforms.uTime.value = elapsed;

      // Calm hypnotic continuous slow motion — never fast, flashy, or distracting!
      curPtr.lerp(targetPtr, 0.045);
      const speedMult = 1.0 + energy * 0.55;

      if (!prefersReduced) {
        root.rotation.y = elapsed * 0.11 * speedMult + curPtr.x * 0.32;
        root.rotation.x = Math.sin(elapsed * 0.07) * 0.14 - curPtr.y * 0.22;
        root.rotation.z = Math.cos(elapsed * 0.05) * 0.06;

        bands.forEach((b, idx) => {
          b.mat.uniforms.uDeepColor.value.lerp(tgtDeep, 0.05);
          b.mat.uniforms.uMidColor.value.lerp(tgtMid, 0.05);
          b.mat.uniforms.uHotColor.value.lerp(tgtHot, 0.05);
          b.mat.uniforms.uTime.value = elapsed;
          const dir = idx % 2 === 0 ? 1 : -1;
          b.mesh.rotation.z = b.cfg.rz + elapsed * (0.045 + idx * 0.015) * dir * speedMult;
          b.mesh.rotation.x = b.cfg.rx + Math.sin(elapsed * 0.08 + idx) * 0.05;
        });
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
      disposables.forEach((d) => d.dispose());
      renderer.dispose();
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement);
      }
    };
  }, [size, useShader]);

  const miniAccent = state === 'alert' ? '#f43f5e' : '#f59e0b';

  /* Continuous slow-revolving molten-gold mini iris for sidebar & chat messages (<= 40px) */
  if (!isHero) {
    return (
      <div
        role="img"
        aria-label={label}
        className={`relative inline-flex items-center justify-center shrink-0 select-none ${className}`}
        style={{ width: size, height: size }}
      >
        <svg viewBox="0 0 40 40" className="w-full h-full" aria-hidden="true">
          <defs>
            <radialGradient id={`fg-${uid}`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="#0c0906" />
              <stop offset="28%" stopColor="#140d06" />
              <stop offset="44%" stopColor="#fde68a" />
              <stop offset="62%" stopColor={miniAccent} />
              <stop offset="88%" stopColor="#7c2d12" />
              <stop offset="100%" stopColor="#140d08" />
            </radialGradient>
          </defs>
          <circle cx="20" cy="20" r="18" fill="#120e0a" />
          <circle cx="20" cy="20" r="16.5" fill="none" stroke={miniAccent} strokeOpacity="0.6" strokeWidth="1.2" strokeDasharray="11 5 6 4" className="friday-mini-ring" style={{ transformOrigin: '20px 20px' }} />
          <circle cx="20" cy="20" r="13" fill={`url(#fg-${uid})`} />
          <circle cx="20" cy="20" r="13" fill="none" stroke="#fef08a" strokeOpacity="0.45" strokeWidth="0.9" strokeDasharray="4 6" className="friday-mini-ring-rev" style={{ transformOrigin: '20px 20px' }} />
        </svg>
        {showTelemetry && state === 'streaming' && (
          <span
            aria-hidden="true"
            className="friday-dot absolute -bottom-0.5 w-2 h-2 rounded-full bg-[#f59e0b]"
          />
        )}
      </div>
    );
  }

  return (
    <div
      role="img"
      aria-label={label}
      className={`relative inline-flex items-center justify-center shrink-0 select-none ${className}`}
      style={{ width: size, height: size }}
    >
      {/* Seamless feathered smoky-obsidian halo cushion — zero hard border, lets true additive
          molten-gold light glow softly and comfortably on the warm porcelain-white stage! */}
      <span
        aria-hidden="true"
        className="pointer-events-none absolute -inset-4 rounded-full friday-halo-breathe"
        style={{
          background:
            state === 'alert'
              ? 'radial-gradient(closest-side, rgba(28,10,14,0.92) 0%, rgba(36,12,18,0.74) 44%, rgba(36,16,22,0.28) 70%, rgba(20,16,12,0) 100%)'
              : 'radial-gradient(closest-side, rgba(16,12,8,0.94) 0%, rgba(24,18,11,0.78) 46%, rgba(44,30,14,0.26) 72%, rgba(24,18,10,0) 100%)',
        }}
      />
      {/* Gentle warm ambient gold spill fading smoothly into the surrounding white stage */}
      <span
        aria-hidden="true"
        className="pointer-events-none absolute -inset-8 rounded-full"
        style={{
          background:
            state === 'alert'
              ? 'radial-gradient(closest-side, rgba(244,63,94,0.14) 0%, rgba(244,63,94,0) 76%)'
              : 'radial-gradient(closest-side, rgba(245,158,11,0.16) 0%, rgba(245,158,11,0) 76%)',
        }}
      />

      {/* Live WebGL movie-accurate molten-gold neural hologram */}
      {useShader ? (
        <div ref={hostRef} className="relative z-10 w-full h-full flex items-center justify-center" />
      ) : (
        <svg viewBox="0 0 120 120" className="relative z-10 w-[82%] h-[82%]" aria-hidden="true">
          <defs>
            <radialGradient id={`fb-${uid}`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="#0c0906" />
              <stop offset="28%" stopColor="#fde68a" />
              <stop offset="56%" stopColor="#f59e0b" />
              <stop offset="86%" stopColor="#9a3412" stopOpacity="0.25" />
              <stop offset="100%" stopColor="#9a3412" stopOpacity="0" />
            </radialGradient>
          </defs>
          <circle cx="60" cy="60" r="48" fill={`url(#fb-${uid})`} />
          <ellipse cx="60" cy="60" rx="46" ry="20" transform="rotate(-24 60 60)" fill="none" stroke="#fbbf24" strokeOpacity="0.7" strokeWidth="1.6" />
          <ellipse cx="60" cy="60" rx="44" ry="18" transform="rotate(34 60 60)" fill="none" stroke="#f59e0b" strokeOpacity="0.6" strokeWidth="1.4" />
          <circle cx="60" cy="60" r="10" fill="#0c0906" stroke="#fde68a" strokeWidth="2.4" />
        </svg>
      )}

      {statusLabel && <span className="sr-only">{statusLabel}</span>}
    </div>
  );
}
