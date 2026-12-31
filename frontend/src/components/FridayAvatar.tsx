import { useEffect, useId, useRef, useState } from 'react';
import * as THREE from 'three';

export type FridayState = 'idle' | 'streaming' | 'alert';
export type FridayMode = 'normal' | 'efficient' | 'ultra';

interface FridayAvatarProps {
  size?: number;
  state?: FridayState;
  mode?: FridayMode;
  statusLabel?: string;
  showTelemetry?: boolean;
  label?: string;
  className?: string;
}

/* ═══════════════════════════════════════════════════════════════════════════
   LAYER 1: 3D VOLUMETRIC NEURAL CORE & GRAVITATIONAL APERTURE SHADER
   Domain-warped 3D spherical plasma + concave recessed singularity +
   ACES Filmic tone mapping (zero flat yellow blobs, zero gray outer circle!)
   ═══════════════════════════════════════════════════════════════════════════ */
const CORE_VERT = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const CORE_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform vec2 uPointer;
  uniform vec3 uInk;     // deep dark jewel shadow anchor (reads crisply on porcelain!)
  uniform vec3 uDeep;    // rich saturated outer sheath
  uniform vec3 uMid;     // vivid molten/electric midtone
  uniform vec3 uHot;     // pinpoint incandescent ridge highlight
  uniform vec3 uAccent;  // secondary cinematic sheen
  uniform float uModeSpeed;
  uniform float uModeScale;
  varying vec2 vUv;

  float hash31(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
  }

  float noise3(vec3 p) {
    vec3 i = floor(p);
    vec3 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float n000 = hash31(i + vec3(0,0,0));
    float n100 = hash31(i + vec3(1,0,0));
    float n010 = hash31(i + vec3(0,1,0));
    float n110 = hash31(i + vec3(1,1,0));
    float n001 = hash31(i + vec3(0,0,1));
    float n101 = hash31(i + vec3(1,0,1));
    float n011 = hash31(i + vec3(0,1,1));
    float n111 = hash31(i + vec3(1,1,1));
    return mix(
      mix(mix(n000, n100, f.x), mix(n010, n110, f.x), f.y),
      mix(mix(n001, n101, f.x), mix(n011, n111, f.x), f.y),
      f.z
    );
  }

  float fbm3(vec3 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 4; i++) {
      v += a * noise3(p);
      p = p * 2.06 + vec3(1.7, -2.3, 0.9);
      a *= 0.48;
    }
    return v;
  }

  vec3 acesFilm(vec3 x) {
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
  }

  void main() {
    vec2 p = (vUv * 2.0 - 1.0) * 1.18;
    p -= uPointer * 0.035;
    float r = length(p);
    if (r > 1.05) discard;

    float t = uTime * (0.34 + uEnergy * 0.36) * uModeSpeed;
    float sphereR = 0.62 + 0.08 * uModeScale;

    // 3D sphere normal projection for real depth parallax inside the hologram
    vec2 sp = p / max(0.001, sphereR);
    float d2 = dot(sp, sp);
    float nz = sqrt(max(0.0, 1.0 - min(d2, 1.0)));
    vec3 n = normalize(vec3(sp, nz + 0.001));

    // Rotate 3D lookup space smoothly so swirling energy flows across a true sphere
    float ca = cos(t * 0.38);
    float sa = sin(t * 0.38);
    vec3 np = vec3(n.x * ca - n.z * sa, n.y, n.x * sa + n.z * ca);
    float cb = cos(t * 0.21 + 0.6);
    float sb = sin(t * 0.21 + 0.6);
    np = vec3(np.x, np.y * cb - np.z * sb, np.y * sb + np.z * cb);

    // Domain-warped 3D swirling neural tendrils (fine filaments, never flat blobs!)
    vec3 warp = vec3(
      fbm3(np * 2.8 + vec3(0.0, t * 0.22, 0.0)),
      fbm3(np * 2.8 + vec3(3.1, -t * 0.18, 1.4)),
      fbm3(np * 2.8 + vec3(-1.9, 0.8, t * 0.25))
    );
    float ridge1 = 1.0 - abs(fbm3(np * 3.6 + warp * 1.75 - vec3(t * 0.2, 0.0, 0.0)) * 2.0 - 1.0);
    float ridge2 = 1.0 - abs(fbm3(np * 6.2 - warp * 1.35 + vec3(0.0, t * 0.28, 0.0)) * 2.0 - 1.0);
    float filaments = pow(clamp(ridge1, 0.0, 1.0), 4.2) * 0.9 + pow(clamp(ridge2, 0.0, 1.0), 5.6) * 0.72;

    // Fine equatorial plasma swirl wrapping smoothly around the aperture
    float ang = atan(p.y, p.x);
    float swirlAngle = ang + (0.65 / max(0.22, r)) * 0.35 - t * 0.55;
    float radialSilk = pow(clamp(1.0 - abs(sin(swirlAngle * 3.0 + warp.x * 4.5)) , 0.0, 1.0), 3.6);
    float coreMask = exp(-pow((r - 0.31) / (0.21 + 0.06 * uModeScale), 2.0));
    float innerHalo = exp(-pow((r - 0.19) / 0.095, 2.0));

    // Recessed obsidian singularity aperture — small, sharp, architectural, NOT a cartoon eye!
    float apertureR = 0.145;
    float aperture = 1.0 - smoothstep(apertureR * 0.72, apertureR * 1.18, r);
    // Razor-thin incandescent photon rim hugging the recessed aperture
    float photonRim = exp(-pow((r - apertureR * 1.12) / 0.011, 2.0));
    float photonGlow = exp(-pow((r - apertureR * 1.16) / 0.052, 2.0));

    // Subtle floating volumetric atmosphere behind ribbons (melts strictly to 0.0 before edge!)
    float aura = exp(-pow(r / (0.56 + 0.09 * uModeScale), 2.15)) * (0.24 + 0.16 * warp.x);
    float sphereFade = smoothstep(sphereR * 1.32, sphereR * 0.42, r);
    float filIntensity = (filaments * 0.95 + radialSilk * 0.36 * coreMask) * sphereFade;

    // Build rich saturated cinema radiance — vivid molten metal/fire instead of faded cream wash!
    vec3 col = uInk * (0.22 * aura + 0.52 * innerHalo * 0.42);
    col += mix(uDeep, uMid, clamp(filIntensity * 1.25 + 0.15, 0.0, 1.0)) * (aura * 0.92 + coreMask * 0.85);
    col += uAccent * (filaments * 0.85 * (0.4 + 0.6 * sin(ang * 2.0 + t * 0.7)));
    col += uMid * (filIntensity * 1.75 + photonGlow * 1.15);
    col += uHot * (pow(clamp(filaments, 0.0, 1.0), 2.8) * 1.05 + photonRim * 1.9);

    // Subtle caustic rim specular along the outer edge of the internal plasma sphere
    float fresnel = pow(1.0 - nz, 2.8) * smoothstep(sphereR * 1.12, sphereR * 0.72, r) * 0.44;
    col += mix(uMid, uAccent, 0.45) * fresnel;

    // Deep obsidian optical core inside the recessed aperture (with rich jewel inner sheen)
    vec3 wellCol = mix(vec3(0.03, 0.024, 0.04), uDeep * 0.35, 0.38 + 0.22 * n.y);
    col = mix(col, wellCol, aperture * 0.96);

    // Tone-map with ACES Filmic, then gently restore saturation so white porcelain pops!
    col = acesFilm(col * (1.12 + 0.22 * uEnergy));
    float luma = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = clamp(mix(vec3(luma), col, 1.28), 0.0, 1.0);

    // Calculate clean feathered alpha — ZERO hard outer circle edge, ZERO gray square border!
    float edgeFade = 1.0 - smoothstep(0.68, 0.96, r);
    float rawAlpha =
      aperture * 0.98 +
      photonRim * 0.96 +
      photonGlow * 0.62 +
      filIntensity * 0.92 +
      coreMask * 0.34 +
      aura * 0.42 +
      fresnel * 0.42;
    float alpha = clamp(rawAlpha * edgeFade, 0.0, 0.98);
    gl_FragColor = vec4(col, alpha);
  }
`;

/* ═══════════════════════════════════════════════════════════════════════════
   LAYER 2: SCULPTED 3D STARK ENERGY RIBBONS (TubeGeometry along 3D orbits)
   Rich dark metallic sheath edge + blazing traveling incandescent core spine!
   Reads like photorealistic liquid glass / holographic fire on porcelain white.
   ═══════════════════════════════════════════════════════════════════════════ */
const RIBBON_VERT = /* glsl */ `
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

const RIBBON_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uSeed;
  uniform float uOpacity;
  uniform float uDashFreq;
  uniform float uArcSpan;
  uniform vec3 uInk;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uHot;
  uniform vec3 uAccent;
  varying vec2 vUv;
  varying vec3 vNormal;
  varying vec3 vViewPos;

  void main() {
    // Taper ends smoothly when tube is a partial orbital arc
    float endTaper = uArcSpan < 6.0
      ? smoothstep(0.0, 0.14, vUv.x) * (1.0 - smoothstep(0.86, 1.0, vUv.x))
      : 1.0;

    // Multi-harmonic traveling plasma pulses sweeping around the 3D ribbon
    float p1 = 0.5 + 0.5 * sin(vUv.x * 12.5663 - uTime * uSpeed + uSeed);
    float p2 = 0.5 + 0.5 * sin(vUv.x * 31.4159 + uTime * (uSpeed * 0.62) - uSeed * 1.7);
    float pulse = pow(p1, 2.2) * 0.72 + pow(p2, 3.6) * 0.48;

    // Optional precision telemetry dashes on etched outer data arcs
    float dash = uDashFreq > 0.5
      ? smoothstep(0.28, 0.42, 0.5 + 0.5 * sin(vUv.x * uDashFreq - uTime * uSpeed * 0.5 + uSeed))
      : 1.0;

    // 3D tube curvature shading: rich dark metallic rim + luminous hot center spine!
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);
    float sheath = pow(1.0 - ndv, 1.35);
    float spine = pow(ndv, 2.4);

    // Real depth attenuation so back-facing arcs recede subtly behind the core!
    float dist = length(vViewPos);
    float depthFade = mix(1.0, 0.34, clamp((dist - 3.9) / 2.2, 0.0, 1.0));

    // Vivid jewel-toned filament shading: saturated rim + blazing luminous center spine!
    vec3 col = mix(uDeep, uMid, smoothstep(0.05, 0.62, ndv * 0.8 + pulse * 0.42));
    col = mix(col, uAccent, smoothstep(0.45, 0.92, p2) * 0.46);
    col = mix(col, uHot, clamp(spine * pow(pulse, 1.9) * 0.82 + spine * 0.22, 0.0, 1.0));
    // Hair-thin crisp dark-sheath rim only on outermost grazing edge so tubes gleam off white
    col = mix(col, uInk, sheath * sheath * 0.22 * (1.0 - pulse * 0.45));

    float alpha = endTaper * dash * (0.42 + 0.58 * (pulse * 0.78 + spine * 0.4)) * uOpacity * depthFade;
    gl_FragColor = vec4(col, clamp(alpha, 0.0, 0.98));
  }
`;

/* ═══════════════════════════════════════════════════════════════════════════
   LAYER 3: 4-POINT DIAMOND STAR SPARK NODES (Ride directly on orbital curves!)
   Zero random confetti — authentic Stark HUD/neural intersection sparkles!
   ═══════════════════════════════════════════════════════════════════════════ */
const SPARK_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uPixelRatio;
  uniform float uBoost;
  attribute float aPhase;
  attribute float aSize;
  attribute float aModeWeight;
  varying float vTwinkle;
  varying float vWeight;

  void main() {
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mvPos;
    float tw = 0.45 + 0.55 * sin(uTime * 2.8 + aPhase * 6.28318);
    float flare = pow(tw, 3.0);
    float vis = mix(1.0, uBoost, aModeWeight);
    gl_PointSize = clamp(aSize * uPixelRatio * (4.6 / max(1.0, -mvPos.z)) * (0.72 + 0.58 * flare) * vis, 0.0, 26.0);
    vTwinkle = (0.35 + 0.65 * flare) * vis;
    vWeight = aModeWeight;
  }
`;

const SPARK_FRAG = /* glsl */ `
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uHot;
  uniform vec3 uAccent;
  varying float vTwinkle;
  varying float vWeight;

  void main() {
    vec2 uv = gl_PointCoord - 0.5;
    float d = length(uv);
    if (d > 0.5 || vTwinkle < 0.02) discard;

    // Crisp 4-point cinematic diamond diffraction spike + tiny luminous bead
    float core = exp(-d * d * 42.0);
    float spikeX = exp(-abs(uv.y) * 24.0) * exp(-abs(uv.x) * 4.8);
    float spikeY = exp(-abs(uv.x) * 24.0) * exp(-abs(uv.y) * 4.8);
    float halo = exp(-d * d * 12.0) * 0.42;
    float shape = core * 1.15 + (spikeX + spikeY) * 0.52 + halo;

    vec3 edgeCol = mix(uDeep, uAccent, vWeight * 0.6);
    vec3 col = mix(edgeCol, uMid, smoothstep(0.08, 0.55, shape));
    col = mix(col, uHot, smoothstep(0.52, 1.15, shape));

    gl_FragColor = vec4(col, clamp(shape * vTwinkle * 0.9, 0.0, 0.96));
  }
`;

/* ═══════════════════════════════════════════════════════════════════════════
   LAYER 4: OUTWARD-EVAPORATING EMBERS (Soft luminous motes drifting outward)
   ═══════════════════════════════════════════════════════════════════════════ */
const EMBER_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uPixelRatio;
  attribute float aPhase;
  attribute float aLife;
  attribute float aSwirl;
  attribute float aSize;
  varying float vAlpha;
  varying float vLifeT;

  void main() {
    float age = fract((uTime * uSpeed) / aLife + aPhase);
    float r = mix(0.32, 1.48, 1.0 - pow(1.0 - age, 1.45));
    vec3 dir = normalize(position);
    float tw = age * 1.5 * aSwirl;
    float cs = cos(tw);
    float sn = sin(tw);
    vec3 p = vec3(dir.x * cs - dir.z * sn, dir.y * mix(0.58, 0.95, age), dir.x * sn + dir.z * cs) * r;
    vec4 mvPos = modelViewMatrix * vec4(p, 1.0);
    gl_Position = projectionMatrix * mvPos;

    float fade = smoothstep(0.0, 0.14, age) * (1.0 - smoothstep(0.48, 0.98, age));
    gl_PointSize = clamp(aSize * uPixelRatio * (4.2 / max(1.0, -mvPos.z)) * (0.65 + 0.55 * (1.0 - age)), 1.0, 14.0);
    vAlpha = fade * 0.72;
    vLifeT = age;
  }
`;

const EMBER_FRAG = /* glsl */ `
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uHot;
  varying float vAlpha;
  varying float vLifeT;

  void main() {
    vec2 uv = gl_PointCoord - 0.5;
    float d = length(uv);
    if (d > 0.5) discard;
    float core = exp(-d * d * 26.0);
    float glow = exp(-d * d * 9.0) * 0.35;
    vec3 col = mix(uHot, mix(uMid, uDeep, 0.45), smoothstep(0.0, 0.88, vLifeT));
    gl_FragColor = vec4(col, clamp((core + glow) * vAlpha, 0.0, 0.88));
  }
`;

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

interface ModePalette {
  ink: string;
  deep: string;
  mid: string;
  hot: string;
  accent: string;
  speed: number;
  scale: number;
}

const MODE_PALETTES: Record<FridayMode, ModePalette> = {
  normal: {
    ink: '#451a03',    // burnished bronze shadow anchor
    deep: '#b45309',   // rich molten amber-gold
    mid: '#f59e0b',    // vivid Stark gold
    hot: '#fef3c7',    // warm sunlit champagne highlight
    accent: '#fb923c', // warm solar orange sheen
    speed: 1.0,
    scale: 1.02,
  },
  efficient: {
    ink: '#082f49',    // crisp precision navy
    deep: '#0369a1',   // deep laser sapphire
    mid: '#0ea5e9',    // vivid electric cyan-blue
    hot: '#e0f2fe',    // crisp cryo highlight
    accent: '#38bdf8', // luminous sky rim
    speed: 1.48,
    scale: 0.92,
  },
  ultra: {
    ink: '#2e1065',    // deep royal indigo-violet
    deep: '#6d28d9',   // cosmic royal purple
    mid: '#8b5cf6',    // luminous sovereign amethyst
    hot: '#fef08a',    // blazing white-gold supernova crest
    accent: '#f59e0b', // stark gold interlaced through violet!
    speed: 1.82,
    scale: 1.2,
  },
};

/**
 * Movie-scene FRIDAY volumetric neural core: 3D domain-warped singularity +
 * 34 interweaving sculpted energy ribbons (inspired by Stark F.R.I.D.A.Y. sphere),
 * orbital 4-point diamond spark nodes, and gentle outward-drifting embers.
 * Dramatically transforms color, density, speed, and energy across Normal / Efficient / Ultra.
 * Preserves the approved mini golden starburst chat/sidebar emblem untouched.
 */
export function FridayAvatar({
  size = 44,
  state = 'idle',
  mode = 'normal',
  statusLabel,
  showTelemetry = false,
  label = 'FRIDAY volumetric AI core',
  className = '',
}: FridayAvatarProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<FridayState>(state);
  const modeRef = useRef<FridayMode>(mode);
  const [webglOk, setWebglOk] = useState(true);
  const uid = useId().replace(/:/g, '');
  stateRef.current = state;
  modeRef.current = mode;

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

    const dpr = Math.min((window.devicePixelRatio || 1) * 1.25, 2.5);
    renderer.setPixelRatio(dpr);
    renderer.setSize(size, size);
    renderer.setClearColor(0x000000, 0);
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 24);
    camera.position.z = 4.65;

    const disposables: Array<{ dispose: () => void }> = [];
    const initPal = MODE_PALETTES[modeRef.current];

    // ─── LAYER 1: 3D Volumetric Domain-Warped Core & Singularity Well ───
    const coreGeo = new THREE.PlaneGeometry(3.05, 3.05);
    const coreMat = new THREE.ShaderMaterial({
      vertexShader: CORE_VERT,
      fragmentShader: CORE_FRAG,
      transparent: true,
      depthWrite: false,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uPointer: { value: new THREE.Vector2(0, 0) },
        uInk: { value: new THREE.Color(initPal.ink) },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uHot: { value: new THREE.Color(initPal.hot) },
        uAccent: { value: new THREE.Color(initPal.accent) },
        uModeSpeed: { value: initPal.speed },
        uModeScale: { value: initPal.scale },
      },
    });
    const coreMesh = new THREE.Mesh(coreGeo, coreMat);
    scene.add(coreMesh);
    disposables.push(coreGeo, coreMat);

    // ─── LAYER 2: 34 Sculpted Interweaving 3D Stark Energy Ribbons ───
    const rng = mulberry32(4217);
    const sphereGroup = new THREE.Group();
    scene.add(sphereGroup);

    interface RibbonEntry {
      mesh: THREE.Mesh;
      mat: THREE.ShaderMaterial;
      baseOp: number;
      rx: number;
      ry: number;
      rz: number;
      spinX: number;
      spinY: number;
      spinZ: number;
      ultraOnly: boolean;
      speed: number;
    }

    const ribbons: RibbonEntry[] = [];
    const sparkPos: number[] = [];
    const sparkPhase: number[] = [];
    const sparkSize: number[] = [];
    const sparkWeight: number[] = [];

    const addRibbon = (opts: {
      r: number;
      tube: number;
      arc: number;
      rx: number;
      ry: number;
      rz: number;
      op: number;
      spd: number;
      dash: number;
      spinX: number;
      spinY: number;
      spinZ: number;
      ultraOnly: boolean;
      sparkCount: number;
      wobble?: number;
    }) => {
      const segs = opts.arc >= Math.PI * 1.9 ? 112 : 84;
      const pts: THREE.Vector3[] = [];
      const wob = opts.wobble ?? 0;
      const euler = new THREE.Euler(opts.rx, opts.ry, opts.rz);
      const steps = opts.arc >= Math.PI * 1.95 ? segs : segs + 1;
      for (let s = 0; s < steps; s++) {
        const u = s / segs;
        const th = u * opts.arc;
        const dr = wob > 0 ? Math.sin(th * 3.0 + rng() * 0.01 + opts.rx) * wob : 0;
        const dy = wob > 0 ? Math.cos(th * 2.0 + opts.ry) * wob * 1.4 : 0;
        const p = new THREE.Vector3(
          Math.cos(th) * (opts.r + dr),
          dy,
          Math.sin(th) * (opts.r + dr)
        );
        pts.push(p);
      }
      const curve = new THREE.CatmullRomCurve3(pts, opts.arc >= Math.PI * 1.95);
      const rGeo = new THREE.TubeGeometry(curve, segs, opts.tube, 8, opts.arc >= Math.PI * 1.95);
      const rMat = new THREE.ShaderMaterial({
        vertexShader: RIBBON_VERT,
        fragmentShader: RIBBON_FRAG,
        transparent: true,
        depthWrite: false,
        uniforms: {
          uTime: { value: 0 },
          uSpeed: { value: opts.spd },
          uSeed: { value: rng() * 12.0 },
          uOpacity: { value: opts.ultraOnly ? 0.0 : opts.op },
          uDashFreq: { value: opts.dash },
          uArcSpan: { value: opts.arc },
          uInk: { value: new THREE.Color(initPal.ink) },
          uDeep: { value: new THREE.Color(initPal.deep) },
          uMid: { value: new THREE.Color(initPal.mid) },
          uHot: { value: new THREE.Color(initPal.hot) },
          uAccent: { value: new THREE.Color(initPal.accent) },
        },
      });
      const mesh = new THREE.Mesh(rGeo, rMat);
      mesh.rotation.copy(euler);
      sphereGroup.add(mesh);
      disposables.push(rGeo, rMat);
      ribbons.push({
        mesh,
        mat: rMat,
        baseOp: opts.op,
        rx: opts.rx,
        ry: opts.ry,
        rz: opts.rz,
        spinX: opts.spinX,
        spinY: opts.spinY,
        spinZ: opts.spinZ,
        ultraOnly: opts.ultraOnly,
        speed: opts.spd,
      });

      // Anchor 4-point diamond spark nodes directly ON this real 3D orbital curve!
      for (let k = 0; k < opts.sparkCount; k++) {
        const pt = curve.getPoint((k + rng() * 0.6) / opts.sparkCount);
        pt.applyEuler(euler);
        sparkPos.push(pt.x, pt.y, pt.z);
        sparkPhase.push(rng());
        sparkSize.push(4.2 + Math.pow(rng(), 1.6) * 8.6);
        sparkWeight.push(opts.ultraOnly ? 1.0 : 0.0);
      }
    };

    // 6 Primary Sculpted Glowing Energy Bands (the unmistakable Stark holographic globe frame!)
    const primaryAngles = [
      [0.32, 0.14, 0.0, 0.72, 0.019],
      [1.18, -0.42, 0.55, 0.80, 0.015],
      [-0.64, 0.52, -0.25, 0.88, 0.021],
      [0.14, -0.28, 1.05, 0.96, 0.014],
      [1.48, 0.36, 0.18, 1.04, 0.018],
      [-0.36, -0.68, 0.82, 0.62, 0.016],
    ];
    for (let i = 0; i < primaryAngles.length; i++) {
      const [rx, ry, rz, r, tube] = primaryAngles[i];
      addRibbon({
        r,
        tube,
        arc: i % 2 === 0 ? Math.PI * 2 : Math.PI * (1.35 + rng() * 0.38),
        rx,
        ry,
        rz,
        op: 0.9 + rng() * 0.08,
        spd: (i % 2 === 0 ? 1 : -1) * (0.75 + rng() * 0.6),
        dash: 0,
        spinX: (rng() - 0.5) * 0.12,
        spinY: (rng() > 0.5 ? 1 : -1) * (0.14 + rng() * 0.14),
        spinZ: (rng() - 0.5) * 0.1,
        ultraOnly: false,
        sparkCount: 8,
        wobble: 0.022,
      });
    }

    // 14 Secondary Woven Neural Meridian Filaments (crisp layered 3D lattice depth!)
    for (let i = 0; i < 14; i++) {
      const r = 0.44 + (i / 14) * 0.72 + (rng() - 0.5) * 0.05;
      addRibbon({
        r,
        tube: 0.0056 + rng() * 0.004,
        arc: i % 3 === 0 ? Math.PI * 2 : Math.PI * (0.85 + rng() * 0.92),
        rx: rng() * Math.PI,
        ry: rng() * Math.PI,
        rz: rng() * Math.PI,
        op: 0.68 + rng() * 0.24,
        spd: (rng() > 0.5 ? 1 : -1) * (0.9 + rng() * 1.1),
        dash: 0,
        spinX: (rng() - 0.5) * 0.2,
        spinY: (rng() - 0.5) * 0.24,
        spinZ: (rng() - 0.5) * 0.18,
        ultraOnly: false,
        sparkCount: 4,
        wobble: 0.035,
      });
    }

    // 8 Etched Segmented Precision Telemetry Arcs (Stark HUD sophistication!)
    for (let i = 0; i < 8; i++) {
      addRibbon({
        r: 0.74 + i * 0.068,
        tube: 0.0048 + (i % 2) * 0.0018,
        arc: Math.PI * (1.15 + rng() * 0.75),
        rx: 0.25 + rng() * 2.2,
        ry: rng() * Math.PI,
        rz: rng() * Math.PI,
        op: 0.62,
        spd: (i % 2 === 0 ? 1 : -1) * (0.55 + rng() * 0.55),
        dash: 26 + Math.floor(rng() * 34),
        spinX: (rng() - 0.5) * 0.14,
        spinY: (rng() > 0.5 ? 1 : -1) * (0.1 + rng() * 0.16),
        spinZ: (rng() - 0.5) * 0.1,
        ultraOnly: false,
        sparkCount: 3,
      });
    }

    // 6 Roaring Outer Sovereign Arcs (Wake up dramatically in ULTRA mode!)
    for (let i = 0; i < 6; i++) {
      addRibbon({
        r: 1.06 + i * 0.048,
        tube: 0.011 + (i % 2) * 0.005,
        arc: i % 2 === 0 ? Math.PI * 2 : Math.PI * 1.48,
        rx: (i * 0.52) % Math.PI,
        ry: (i * 0.88 - 0.6) % Math.PI,
        rz: (i * 0.37) % Math.PI,
        op: 0.86,
        spd: (i % 2 === 0 ? 1.4 : -1.25) * (0.9 + rng() * 0.4),
        dash: i === 2 || i === 5 ? 32 : 0,
        spinX: (rng() - 0.5) * 0.22,
        spinY: (i % 2 === 0 ? 1 : -1) * 0.28,
        spinZ: (rng() - 0.5) * 0.18,
        ultraOnly: true,
        sparkCount: 9,
        wobble: 0.028,
      });
    }

    // ─── LAYER 3: Orbital 4-Point Diamond Star Nodes ───
    const sGeo = new THREE.BufferGeometry();
    sGeo.setAttribute('position', new THREE.Float32BufferAttribute(sparkPos, 3));
    sGeo.setAttribute('aPhase', new THREE.Float32BufferAttribute(sparkPhase, 1));
    sGeo.setAttribute('aSize', new THREE.Float32BufferAttribute(sparkSize, 1));
    sGeo.setAttribute('aModeWeight', new THREE.Float32BufferAttribute(sparkWeight, 1));
    const sMat = new THREE.ShaderMaterial({
      vertexShader: SPARK_VERT,
      fragmentShader: SPARK_FRAG,
      transparent: true,
      depthWrite: false,
      uniforms: {
        uTime: { value: 0 },
        uPixelRatio: { value: dpr },
        uBoost: { value: modeRef.current === 'ultra' ? 1.0 : 0.0 },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uHot: { value: new THREE.Color(initPal.hot) },
        uAccent: { value: new THREE.Color(initPal.accent) },
      },
    });
    const sparks = new THREE.Points(sGeo, sMat);
    sphereGroup.add(sparks);
    disposables.push(sGeo, sMat);

    // ─── LAYER 4: 150 Gentle Outward-Evaporating Luminous Embers ───
    const eCount = 150;
    const ePos = new Float32Array(eCount * 3);
    const ePhase = new Float32Array(eCount);
    const eLife = new Float32Array(eCount);
    const eSwirl = new Float32Array(eCount);
    const eSize = new Float32Array(eCount);
    for (let i = 0; i < eCount; i++) {
      const u = rng() * 2 - 1;
      const th = rng() * Math.PI * 2;
      const sr = Math.sqrt(Math.max(0, 1 - u * u));
      ePos[i * 3] = sr * Math.cos(th);
      ePos[i * 3 + 1] = u * 0.9;
      ePos[i * 3 + 2] = sr * Math.sin(th);
      ePhase[i] = rng();
      eLife[i] = 5.4 + rng() * 4.2;
      eSwirl[i] = (rng() > 0.5 ? 1 : -1) * (0.45 + rng() * 0.65);
      eSize[i] = 2.0 + Math.pow(rng(), 1.9) * 4.8;
    }
    const eGeo = new THREE.BufferGeometry();
    eGeo.setAttribute('position', new THREE.BufferAttribute(ePos, 3));
    eGeo.setAttribute('aPhase', new THREE.BufferAttribute(ePhase, 1));
    eGeo.setAttribute('aLife', new THREE.BufferAttribute(eLife, 1));
    eGeo.setAttribute('aSwirl', new THREE.BufferAttribute(eSwirl, 1));
    eGeo.setAttribute('aSize', new THREE.BufferAttribute(eSize, 1));
    const eMat = new THREE.ShaderMaterial({
      vertexShader: EMBER_VERT,
      fragmentShader: EMBER_FRAG,
      transparent: true,
      depthWrite: false,
      uniforms: {
        uTime: { value: 0 },
        uSpeed: { value: initPal.speed },
        uPixelRatio: { value: dpr },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uHot: { value: new THREE.Color(initPal.hot) },
      },
    });
    const embers = new THREE.Points(eGeo, eMat);
    sphereGroup.add(embers);
    disposables.push(eGeo, eMat);

    // ─── Interaction & Smooth Mode Transition Loop ───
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
    let boost = modeRef.current === 'ultra' ? 1.0 : 0.0;
    const tgtInk = new THREE.Color();
    const tgtDeep = new THREE.Color();
    const tgtMid = new THREE.Color();
    const tgtHot = new THREE.Color();
    const tgtAcc = new THREE.Color();

    const tick = (now: number) => {
      const elapsed = prefersReduced ? 1.8 : (now - t0) / 1000;
      const st = stateRef.current;
      const m = modeRef.current;
      const pal = MODE_PALETTES[m];

      const targetEnergy = st === 'streaming' ? 1.0 : st === 'alert' ? 0.85 : m === 'ultra' ? 0.58 : m === 'efficient' ? 0.28 : 0.0;
      energy += (targetEnergy - energy) * 0.06;
      const targetBoost = m === 'ultra' ? 1.0 : 0.0;
      boost += (targetBoost - boost) * 0.07;

      if (st === 'alert') {
        tgtInk.set('#2a0612');
        tgtDeep.set('#9f1239');
        tgtMid.set('#e11d48');
        tgtHot.set('#fff1f2');
        tgtAcc.set('#fb7185');
      } else {
        tgtInk.set(pal.ink);
        tgtDeep.set(pal.deep);
        tgtMid.set(pal.mid);
        tgtHot.set(pal.hot);
        tgtAcc.set(pal.accent);
      }

      // Update core volumetric shader
      coreMat.uniforms.uTime.value = elapsed;
      coreMat.uniforms.uEnergy.value = energy;
      coreMat.uniforms.uInk.value.lerp(tgtInk, 0.08);
      coreMat.uniforms.uDeep.value.lerp(tgtDeep, 0.08);
      coreMat.uniforms.uMid.value.lerp(tgtMid, 0.08);
      coreMat.uniforms.uHot.value.lerp(tgtHot, 0.08);
      coreMat.uniforms.uAccent.value.lerp(tgtAcc, 0.08);
      coreMat.uniforms.uModeSpeed.value += (pal.speed - coreMat.uniforms.uModeSpeed.value) * 0.08;
      coreMat.uniforms.uModeScale.value += (pal.scale - coreMat.uniforms.uModeScale.value) * 0.08;

      curPtr.lerp(targetPtr, 0.06);
      coreMat.uniforms.uPointer.value.copy(curPtr);

      // Update spark nodes & outward embers
      sMat.uniforms.uTime.value = elapsed;
      sMat.uniforms.uBoost.value = boost;
      sMat.uniforms.uDeep.value.lerp(tgtDeep, 0.08);
      sMat.uniforms.uMid.value.lerp(tgtMid, 0.08);
      sMat.uniforms.uHot.value.lerp(tgtHot, 0.08);
      sMat.uniforms.uAccent.value.lerp(tgtAcc, 0.08);

      eMat.uniforms.uTime.value = elapsed;
      eMat.uniforms.uSpeed.value += (pal.speed * (1.0 + energy * 0.35) - eMat.uniforms.uSpeed.value) * 0.08;
      eMat.uniforms.uDeep.value.lerp(tgtDeep, 0.08);
      eMat.uniforms.uMid.value.lerp(tgtMid, 0.08);
      eMat.uniforms.uHot.value.lerp(tgtHot, 0.08);

      // Organic gyroscopic hover + mode scale breathing
      const spd = pal.speed * (1.0 + energy * 0.45);
      const targetScale = m === 'ultra' ? 1.07 : m === 'efficient' ? 0.94 : 1.0;
      const curScale = sphereGroup.scale.x + (targetScale - sphereGroup.scale.x) * 0.08;
      sphereGroup.scale.setScalar(curScale);
      sphereGroup.rotation.y = curPtr.x * 0.36 + (prefersReduced ? 0.2 : elapsed * 0.14 * spd);
      sphereGroup.rotation.x = -curPtr.y * 0.24 + (prefersReduced ? 0.1 : Math.sin(elapsed * 0.28) * 0.08);

      for (let i = 0; i < ribbons.length; i++) {
        const rb = ribbons[i];
        const wantOp = rb.ultraOnly ? boost * rb.baseOp : rb.baseOp * (m === 'ultra' ? 1.08 : 1.0);
        rb.mat.uniforms.uOpacity.value += (wantOp - rb.mat.uniforms.uOpacity.value) * 0.09;
        rb.mat.uniforms.uTime.value = elapsed;
        rb.mat.uniforms.uSpeed.value = rb.speed * spd;
        rb.mat.uniforms.uInk.value.lerp(tgtInk, 0.08);
        rb.mat.uniforms.uDeep.value.lerp(tgtDeep, 0.08);
        rb.mat.uniforms.uMid.value.lerp(tgtMid, 0.08);
        rb.mat.uniforms.uHot.value.lerp(tgtHot, 0.08);
        rb.mat.uniforms.uAccent.value.lerp(tgtAcc, 0.08);
        if (!prefersReduced) {
          rb.mesh.rotation.x = rb.rx + elapsed * rb.spinX * spd;
          rb.mesh.rotation.y = rb.ry + elapsed * rb.spinY * spd;
          rb.mesh.rotation.z = rb.rz + elapsed * rb.spinZ * spd;
        }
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

  /* Approved luxury jewelry-grade mini golden orbital crest for sidebar & chat replies (<= 40px) */
  if (!isHero) {
    const strokeA = state === 'alert' ? '#e11d48' : mode === 'efficient' ? '#0284c7' : mode === 'ultra' ? '#7c3aed' : '#d97706';
    const strokeB = state === 'alert' ? '#fb7185' : mode === 'efficient' ? '#38bdf8' : mode === 'ultra' ? '#c084fc' : '#f59e0b';
    const coreTop = state === 'alert' ? '#ffe4e6' : mode === 'efficient' ? '#e0f2fe' : '#fef3c7';
    return (
      <div
        role="img"
        aria-label={label}
        className={`relative inline-flex items-center justify-center shrink-0 select-none ${className}`}
        style={{ width: size, height: size }}
      >
        <svg viewBox="0 0 40 40" className="w-full h-full overflow-visible" aria-hidden="true">
          <defs>
            <radialGradient id={`fg-aura-${uid}`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor={strokeB} stopOpacity="0.48" />
              <stop offset="55%" stopColor={strokeA} stopOpacity="0.16" />
              <stop offset="100%" stopColor={strokeA} stopOpacity="0" />
            </radialGradient>
            <linearGradient id={`fg-ring-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#fde68a" />
              <stop offset="48%" stopColor={strokeB} />
              <stop offset="100%" stopColor={strokeA} />
            </linearGradient>
            <linearGradient id={`fg-star-${uid}`} x1="20%" y1="10%" x2="80%" y2="90%">
              <stop offset="0%" stopColor={coreTop} />
              <stop offset="52%" stopColor={strokeB} />
              <stop offset="100%" stopColor="#b45309" />
            </linearGradient>
          </defs>

          <circle cx="20" cy="20" r="18" fill={`url(#fg-aura-${uid})`} />

          <g className="friday-mini-ring" style={{ transformOrigin: '20px 20px' }}>
            <ellipse
              cx="20"
              cy="20"
              rx="16.2"
              ry="7.6"
              transform="rotate(-28 20 20)"
              fill="none"
              stroke={`url(#fg-ring-${uid})`}
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeOpacity="0.92"
            />
            <circle cx="34.2" cy="12.4" r="1.65" fill={coreTop} />
          </g>

          <g className="friday-mini-ring-rev" style={{ transformOrigin: '20px 20px' }}>
            <ellipse
              cx="20"
              cy="20"
              rx="16.2"
              ry="7.2"
              transform="rotate(34 20 20)"
              fill="none"
              stroke={strokeB}
              strokeWidth="1.3"
              strokeDasharray="24 8 10 8"
              strokeLinecap="round"
              strokeOpacity="0.82"
            />
            <ellipse
              cx="20"
              cy="20"
              rx="12.4"
              ry="12.4"
              fill="none"
              stroke={strokeA}
              strokeWidth="0.9"
              strokeDasharray="10 10"
              strokeOpacity="0.48"
            />
            <circle cx="6.6" cy="27.2" r="1.4" fill={strokeB} />
          </g>

          <path
            d="M20 11.4 L22.15 17.85 L28.6 20 L22.15 22.15 L20 28.6 L17.85 22.15 L11.4 20 L17.85 17.85 Z"
            fill={`url(#fg-star-${uid})`}
            stroke={coreTop}
            strokeWidth="0.55"
            strokeLinejoin="round"
          />
          <circle cx="20" cy="20" r="2.1" fill={coreTop} />
        </svg>
        {showTelemetry && state === 'streaming' && (
          <span
            aria-hidden="true"
            className="friday-dot absolute -bottom-0.5 w-1.5 h-1.5 rounded-full"
            style={{ background: strokeA }}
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
      {useShader ? (
        <div ref={hostRef} className="relative z-10 w-full h-full flex items-center justify-center" />
      ) : (
        <svg viewBox="0 0 120 120" className="relative z-10 w-[84%] h-[84%]" aria-hidden="true">
          <defs>
            <radialGradient id={`fb-${uid}`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor={MODE_PALETTES[mode].ink} />
              <stop offset="22%" stopColor={MODE_PALETTES[mode].hot} />
              <stop offset="52%" stopColor={MODE_PALETTES[mode].mid} />
              <stop offset="100%" stopColor={MODE_PALETTES[mode].deep} stopOpacity="0" />
            </radialGradient>
          </defs>
          <circle cx="60" cy="60" r="46" fill={`url(#fb-${uid})`} />
          <ellipse cx="60" cy="60" rx="50" ry="18" transform="rotate(-18 60 60)" fill="none" stroke={MODE_PALETTES[mode].mid} strokeWidth="2.2" />
          <ellipse cx="60" cy="60" rx="46" ry="16" transform="rotate(36 60 60)" fill="none" stroke={MODE_PALETTES[mode].deep} strokeWidth="1.6" />
        </svg>
      )}

      {statusLabel && <span className="sr-only">{statusLabel}</span>}
    </div>
  );
}
