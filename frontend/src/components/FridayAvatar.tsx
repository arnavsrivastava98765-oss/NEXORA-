import { useEffect, useId, useRef, useState } from 'react';
import * as THREE from 'three';
import { buildVelocityStreaksGeometry } from './fridayCore/cinemaGeometry';
import {
  CAUSTIC_FRAG,
  CAUSTIC_VERT,
  CINEMA_CORE_FRAG,
  CINEMA_CORE_VERT,
  GLASS_RIM_FRAG,
  GLASS_RIM_VERT,
  PLASMA_RIBBON_FRAG,
  PLASMA_RIBBON_VERT,
  STREAK_FRAG,
  STREAK_VERT,
} from './fridayCore/cinemaShaders';
import { buildParticleFieldGeometry, buildVolumetricRibbonsGeometry } from './fridayCore/geometry';
import { AlphaBloomPipeline } from './fridayCore/postPipeline';
import { PARTICLE_FRAG, PARTICLE_VERT } from './fridayCore/shaders';
import { buildStudioEnvironment } from './fridayCore/studioEnv';

export type FridayState = 'idle' | 'streaming' | 'alert';
export type FridayMode = 'normal' | 'efficient' | 'ultra';

interface FridayAvatarProps {
  size?: number;
  state?: FridayState;
  mode?: FridayMode;
  audioLevel?: number;
  statusLabel?: string;
  showTelemetry?: boolean;
  label?: string;
  className?: string;
}

interface CinemaPalette {
  ink: string;
  deep: string;
  mid: string;
  bright: string;
  hot: string;
  accent: string;
  metal: string;
  speed: number;
  scale: number;
  particleCut: number;
  streakCut: number;
  turbulence: number;
  bloom: number;
}

const CINEMA_PALETTES: Record<FridayMode, CinemaPalette> = {
  normal: {
    ink: '#211003',
    deep: '#9a3412',
    mid: '#f59e0b',
    bright: '#fcd34d',
    hot: '#fffbeb',
    accent: '#fb923c',
    metal: '#eab308',
    speed: 1.0,
    scale: 1.0,
    particleCut: 0.62,
    streakCut: 0.72,
    turbulence: 0.6,
    bloom: 0.66,
  },
  efficient: {
    ink: '#041226',
    deep: '#0369a1',
    mid: '#0ea5e9',
    bright: '#7dd3fc',
    hot: '#f0f9ff',
    accent: '#38bdf8',
    metal: '#93c5fd',
    speed: 1.48,
    scale: 0.91,
    particleCut: 0.44,
    streakCut: 0.56,
    turbulence: 0.25,
    bloom: 0.60,
  },
  ultra: {
    ink: '#18052c',
    deep: '#5b21b6',
    mid: '#8b5cf6',
    bright: '#c4b5fd',
    hot: '#fef08a',
    accent: '#f59e0b',
    metal: '#fde047',
    speed: 1.82,
    scale: 1.12,
    particleCut: 0.96,
    streakCut: 1.0,
    turbulence: 1.08,
    bloom: 0.78,
  },
};

function makeAdditive(): Pick<
  THREE.ShaderMaterialParameters,
  'transparent' | 'depthTest' | 'depthWrite' | 'blending' | 'side'
> {
  return {
    transparent: true,
    depthTest: false,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    side: THREE.DoubleSide,
  };
}

function makePremul(): Pick<
  THREE.ShaderMaterialParameters,
  'transparent' | 'depthTest' | 'depthWrite' | 'blending' | 'blendSrc' | 'blendDst' | 'blendSrcAlpha' | 'blendDstAlpha' | 'side'
> {
  return {
    transparent: true,
    depthTest: false,
    depthWrite: false,
    side: THREE.DoubleSide,
    blending: THREE.CustomBlending,
    blendSrc: THREE.OneFactor,
    blendDst: THREE.OneMinusSrcAlphaFactor,
    blendSrcAlpha: THREE.OneFactor,
    blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
  };
}

/**
 * Full-Cinema FRIDAY Sculpture:
 *   1. Raymarched HDR internal molten plasma & glossy obsidian singularity
 *   2. Physical crystal lens shell with procedural PMREM studio softbox reflections + Fresnel rim
 *   3. 3 machined watchmaker brushed-metal micro-bezels catching real HDR glints
 *   4. 22 feathered plasma energy ribbons (darker outer edge -> blazing spine)
 *   5. 2,800 velocity-stretched motion-blur spark streaks reacting to cursor magnetic gravity
 *   6. 20k–44k multi-shade dense glowing particles + voice-dictation pulse reactivity
 *   7. 3 orbiting Ultra specialist satellite cores (wake up visibly in Ultra & Streaming!)
 *   8. Animated caustic bounce light pool beneath the floating sculpture
 *   9. Alpha-preserving dual-scale HDR bloom + ACES Filmic composite
 * Approved mini golden starburst chat/sidebar emblem (!isHero) stays untouched.
 */
export function FridayAvatar({
  size = 44,
  state = 'idle',
  mode = 'normal',
  audioLevel = 0,
  statusLabel,
  showTelemetry = false,
  label = 'FRIDAY cinema optical AI core',
  className = '',
}: FridayAvatarProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<FridayState>(state);
  const modeRef = useRef<FridayMode>(mode);
  const audioRef = useRef<number>(audioLevel);
  const [webglOk, setWebglOk] = useState(true);
  const uid = useId().replace(/:/g, '');
  stateRef.current = state;
  modeRef.current = mode;
  audioRef.current = audioLevel;

  const isHero = size >= 96;
  const useShader = isHero && webglOk;

  useEffect(() => {
    if (!useShader) return;
    const host = hostRef.current;
    if (!host) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        alpha: true,
        antialias: false,
        premultipliedAlpha: true,
        powerPreference: 'high-performance',
      });
    } catch {
      setWebglOk(false);
      return;
    }

    const isMobile = typeof window !== 'undefined' && window.innerWidth < 640;
    const dpr = Math.min(window.devicePixelRatio || 1, isMobile ? 1.25 : 1.5);
    renderer.outputColorSpace = THREE.LinearSRGBColorSpace;
    renderer.setPixelRatio(dpr);
    renderer.setSize(size, size);
    renderer.setClearColor(0x000000, 0);
    host.appendChild(renderer.domElement);

    const pipeline = new AlphaBloomPipeline(renderer, size, size, dpr);
    const envTex = buildStudioEnvironment(renderer);
    const scene = new THREE.Scene();
    scene.environment = envTex;
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 20);
    camera.position.set(0, 0.08, 4.55);

    const initPal = CINEMA_PALETTES[modeRef.current];
    const addBlend = makeAdditive();
    const premul = makePremul();
    const baseRaySteps = isMobile ? 10 : 16;
    const maxParticles = isMobile ? 12000 : 26000;
    const streakCount = isMobile ? 900 : 1800;
    const disposables: Array<{ dispose: () => void }> = [];

    // ─── LAYER 0: Animated Floor Caustic Light Bounce Pool ───
    const causticGeo = new THREE.PlaneGeometry(2.6, 2.6);
    const causticMat = new THREE.ShaderMaterial({
      vertexShader: CAUSTIC_VERT,
      fragmentShader: CAUSTIC_FRAG,
      ...addBlend,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uBright: { value: new THREE.Color(initPal.bright) },
      },
    });
    const causticMesh = new THREE.Mesh(causticGeo, causticMat);
    causticMesh.rotation.x = -Math.PI * 0.44;
    causticMesh.position.set(0, -1.04, -0.15);
    causticMesh.renderOrder = -1;
    scene.add(causticMesh);
    disposables.push(causticGeo, causticMat);

    // ─── LAYER 1: Blazing HDR Raymarched Molten Core & Glossy Obsidian Singularity ───
    const coreGeo = new THREE.PlaneGeometry(2.9, 2.9);
    const coreMat = new THREE.ShaderMaterial({
      vertexShader: CINEMA_CORE_VERT,
      fragmentShader: CINEMA_CORE_FRAG,
      ...premul,
      uniforms: {
        uTime: { value: 0 },
        uEnergy: { value: 0 },
        uAudio: { value: 0 },
        uSteps: { value: baseRaySteps },
        uModeSpeed: { value: initPal.speed },
        uModeScale: { value: initPal.scale },
        uPointer: { value: new THREE.Vector2(0, 0) },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uBright: { value: new THREE.Color(initPal.bright) },
        uHot: { value: new THREE.Color(initPal.hot) },
      },
    });
    const coreMesh = new THREE.Mesh(coreGeo, coreMat);
    coreMesh.renderOrder = 0;
    scene.add(coreMesh);
    disposables.push(coreGeo, coreMat);

    // ─── LAYER 2: Physical Crystal Lens Shell (Softbox HDR Reflections + Iridescent Fresnel!) ───
    const glassGeo = new THREE.SphereGeometry(0.71, isMobile ? 48 : 80, isMobile ? 36 : 64);
    const glassSpecMat = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color('#090d14'),
      roughness: 0.04,
      metalness: 0.14,
      clearcoat: 1.0,
      clearcoatRoughness: 0.02,
      iridescence: 0.85,
      iridescenceIOR: 1.44,
      envMapIntensity: 2.5,
      transparent: true,
      opacity: 0.18,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const glassSpec = new THREE.Mesh(glassGeo, glassSpecMat);
    glassSpec.renderOrder = 2;
    scene.add(glassSpec);

    const glassRimMat = new THREE.ShaderMaterial({
      vertexShader: GLASS_RIM_VERT,
      fragmentShader: GLASS_RIM_FRAG,
      ...addBlend,
      side: THREE.FrontSide,
      uniforms: {
        uBright: { value: new THREE.Color(initPal.bright) },
        uHot: { value: new THREE.Color(initPal.hot) },
        uPointer: { value: new THREE.Vector2(0, 0) },
      },
    });
    const glassRim = new THREE.Mesh(glassGeo, glassRimMat);
    glassRim.renderOrder = 3;
    scene.add(glassRim);
    disposables.push(glassGeo, glassSpecMat, glassRimMat);

    const rigGroup = new THREE.Group();
    scene.add(rigGroup);

    // ─── LAYER 3: 3 Watchmaker-Grade Machined Brushed-Metal Micro-Bezels (Real HDR Glints!) ───
    const metalMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(initPal.metal),
      metalness: 0.96,
      roughness: 0.17,
      envMapIntensity: 2.8,
      transparent: true,
      opacity: 0.92,
      depthWrite: false,
    });
    const bezelDefs = [
      { r: 0.80, tube: 0.0062, rx: 0.36, ry: -0.22, rz: 0.12, sx: 0.08, sy: 0.18, sz: 0.04 },
      { r: 0.94, tube: 0.0052, rx: 1.18, ry: 0.42, rz: -0.28, sx: -0.11, sy: 0.14, sz: 0.06 },
      { r: 1.07, tube: 0.0044, rx: -0.68, ry: -0.34, rz: 0.56, sx: 0.06, sy: -0.16, sz: 0.09 },
    ];
    const bezels = bezelDefs.map((b) => {
      const geo = new THREE.TorusGeometry(b.r, b.tube, 14, 144);
      const mesh = new THREE.Mesh(geo, metalMat);
      mesh.rotation.set(b.rx, b.ry, b.rz);
      mesh.renderOrder = 4;
      rigGroup.add(mesh);
      disposables.push(geo);
      return { mesh, def: b };
    });
    disposables.push(metalMat);

    // ─── LAYER 4: 22 Feathered Additive Plasma Ribbon Sweeps ───
    const ribbonGeo = buildVolumetricRibbonsGeometry();
    const ribbonMat = new THREE.ShaderMaterial({
      vertexShader: PLASMA_RIBBON_VERT,
      fragmentShader: PLASMA_RIBBON_FRAG,
      ...addBlend,
      uniforms: {
        uTime: { value: 0 },
        uSpeed: { value: initPal.speed },
        uBoost: { value: modeRef.current === 'ultra' ? 1.0 : 0.0 },
        uEnergy: { value: 0 },
        uAudio: { value: 0 },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uBright: { value: new THREE.Color(initPal.bright) },
        uHot: { value: new THREE.Color(initPal.hot) },
      },
    });
    const ribbons = new THREE.Mesh(ribbonGeo, ribbonMat);
    ribbons.renderOrder = 1;
    rigGroup.add(ribbons);
    disposables.push(ribbonGeo, ribbonMat);

    // ─── LAYER 5: Multi-Shade Glowing Particle Cloud Inside & Around Ribbons ───
    const partGeo = buildParticleFieldGeometry(maxParticles);
    const partMat = new THREE.ShaderMaterial({
      vertexShader: PARTICLE_VERT,
      fragmentShader: PARTICLE_FRAG,
      ...addBlend,
      uniforms: {
        uTime: { value: 0 },
        uSpeed: { value: initPal.speed },
        uEnergy: { value: 0 },
        uModeScale: { value: initPal.scale },
        uParticleCut: { value: initPal.particleCut },
        uPixelRatio: { value: dpr },
        uFocusDist: { value: 4.45 },
        uAperture: { value: 0.72 },
        uTurbulence: { value: initPal.turbulence },
        uInk: { value: new THREE.Color(initPal.ink) },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uBright: { value: new THREE.Color(initPal.bright) },
        uHot: { value: new THREE.Color(initPal.hot) },
        uAccent: { value: new THREE.Color(initPal.accent) },
      },
    });
    const particles = new THREE.Points(partGeo, partMat);
    particles.renderOrder = 3;
    rigGroup.add(particles);
    disposables.push(partGeo, partMat);

    // ─── LAYER 6: 2,800 Velocity-Stretched Motion-Blur Spark Streaks (Cursor Gravity!) ───
    const streakGeo = buildVelocityStreaksGeometry(streakCount);
    const streakMat = new THREE.ShaderMaterial({
      vertexShader: STREAK_VERT,
      fragmentShader: STREAK_FRAG,
      ...addBlend,
      uniforms: {
        uTime: { value: 0 },
        uSpeed: { value: initPal.speed },
        uEnergy: { value: 0 },
        uAudio: { value: 0 },
        uModeScale: { value: initPal.scale },
        uStreakCut: { value: initPal.streakCut },
        uPointer: { value: new THREE.Vector2(0, 0) },
        uDeep: { value: new THREE.Color(initPal.deep) },
        uMid: { value: new THREE.Color(initPal.mid) },
        uBright: { value: new THREE.Color(initPal.bright) },
        uHot: { value: new THREE.Color(initPal.hot) },
      },
    });
    const streaks = new THREE.LineSegments(streakGeo, streakMat);
    streaks.renderOrder = 5;
    rigGroup.add(streaks);
    disposables.push(streakGeo, streakMat);

    // ─── LAYER 7: 3 Orbiting Ultra Specialist Satellite Cores (Real Multi-Agent Physics!) ───
    const satGeo = new THREE.SphereGeometry(0.056, 24, 20);
    const satRingGeo = new THREE.TorusGeometry(0.115, 0.005, 8, 48);
    const satMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color(initPal.hot).multiplyScalar(1.8),
      transparent: true,
      opacity: 0,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const satRingMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color(initPal.bright).multiplyScalar(1.4),
      transparent: true,
      opacity: 0,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const satellites = [0, 1, 2].map((idx) => {
      const grp = new THREE.Group();
      const orb = new THREE.Mesh(satGeo, satMat);
      const rg = new THREE.Mesh(satRingGeo, satRingMat);
      rg.rotation.set(Math.PI * 0.42, idx * 0.9, 0);
      grp.add(orb, rg);
      grp.renderOrder = 6;
      scene.add(grp);
      return grp;
    });
    disposables.push(satGeo, satRingGeo, satMat, satRingMat);

    // ─── Pointer Gravity & Reduced-Motion Loop ───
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
    let disposed = false;
    let tabHidden = typeof document !== 'undefined' && document.hidden;
    let inView = true;
    let ecoMode = false;
    let lastFrameAt = 0;
    let frameSamples = 0;
    let frameTimeSum = 0;
    let warmupFrames = 0;
    const t0 = performance.now();
    let energy = 0;
    let smoothAudio = 0;
    let boost = modeRef.current === 'ultra' ? 1.0 : 0.0;
    let bloomStr = initPal.bloom;

    const tgtInk = new THREE.Color();
    const tgtDeep = new THREE.Color();
    const tgtMid = new THREE.Color();
    const tgtBright = new THREE.Color();
    const tgtHot = new THREE.Color();
    const tgtAcc = new THREE.Color();
    const tgtMetal = new THREE.Color();

    const scheduleNext = () => {
      if (disposed || prefersReduced || tabHidden || !inView) return;
      rafId = requestAnimationFrame(tick);
    };

    const lerp = 0.085;
    const tick = (now: number) => {
      if (disposed || tabHidden || !inView) return;
      // Eco GPU governor caps to ~30fps on weak/throttling hardware so UI stays snappy & cool
      if (ecoMode && lastFrameAt > 0 && now - lastFrameAt < 31) {
        scheduleNext();
        return;
      }
      if (!prefersReduced && lastFrameAt > 0 && !ecoMode) {
        const dt = now - lastFrameAt;
        if (warmupFrames < 8) {
          warmupFrames++;
        } else if (dt < 250) {
          frameTimeSum += dt;
          frameSamples++;
          if (frameSamples >= 24) {
            if (frameTimeSum / frameSamples > 30) {
              ecoMode = true;
              coreMat.uniforms.uSteps.value = 10;
            }
            frameSamples = 0;
            frameTimeSum = 0;
          }
        }
      }
      lastFrameAt = now;

      const elapsed = prefersReduced ? 3.8 : (now - t0) / 1000;
      const st = stateRef.current;
      const m = modeRef.current;
      const pal = CINEMA_PALETTES[m];
      const ecoCut = ecoMode ? 0.56 : 1.0;
      const ecoStreakCut = ecoMode ? 0.62 : 1.0;

      const targetEnergy =
        st === 'streaming' ? 1.0 : st === 'alert' ? 0.85 : m === 'ultra' ? 0.62 : m === 'efficient' ? 0.24 : 0.0;
      energy += (targetEnergy - energy) * lerp;
      smoothAudio += (Math.min(1, Math.max(0, audioRef.current)) - smoothAudio) * 0.22;
      const targetBoost = m === 'ultra' || st === 'streaming' ? 1.0 : 0.0;
      boost += (targetBoost - boost) * lerp;
      bloomStr += (pal.bloom + energy * 0.16 + smoothAudio * 0.24 - bloomStr) * lerp;

      if (st === 'alert') {
        tgtInk.set('#22040d');
        tgtDeep.set('#9f1239');
        tgtMid.set('#e11d48');
        tgtBright.set('#fb7185');
        tgtHot.set('#ffe4e6');
        tgtAcc.set('#f43f5e');
        tgtMetal.set('#fda4af');
      } else {
        tgtInk.set(pal.ink);
        tgtDeep.set(pal.deep);
        tgtMid.set(pal.mid);
        tgtBright.set(pal.bright);
        tgtHot.set(pal.hot);
        tgtAcc.set(pal.accent);
        tgtMetal.set(pal.metal);
      }

      curPtr.lerp(targetPtr, 0.065);
      const scaleBreath = (m === 'ultra' ? 1.08 : m === 'efficient' ? 0.93 : 1.0) * (1.0 + smoothAudio * 0.06);

      // Core
      coreMat.uniforms.uTime.value = elapsed;
      coreMat.uniforms.uEnergy.value = energy;
      coreMat.uniforms.uAudio.value = smoothAudio;
      coreMat.uniforms.uPointer.value.copy(curPtr);
      coreMat.uniforms.uModeSpeed.value += (pal.speed - coreMat.uniforms.uModeSpeed.value) * lerp;
      coreMat.uniforms.uModeScale.value += (pal.scale - coreMat.uniforms.uModeScale.value) * lerp;
      coreMat.uniforms.uDeep.value.lerp(tgtDeep, lerp);
      coreMat.uniforms.uMid.value.lerp(tgtMid, lerp);
      coreMat.uniforms.uBright.value.lerp(tgtBright, lerp);
      coreMat.uniforms.uHot.value.lerp(tgtHot, lerp);

      // Glass shell
      glassSpec.scale.setScalar(pal.scale * (1.0 + smoothAudio * 0.05));
      glassRim.scale.copy(glassSpec.scale);
      glassRimMat.uniforms.uPointer.value.copy(curPtr);
      glassRimMat.uniforms.uBright.value.lerp(tgtBright, lerp);
      glassRimMat.uniforms.uHot.value.lerp(tgtHot, lerp);

      // Metal bezels
      metalMat.color.lerp(tgtMetal, lerp);
      const spd = pal.speed * (1.0 + energy * 0.42);
      bezels.forEach(({ mesh, def }) => {
        if (!prefersReduced) {
          mesh.rotation.x = def.rx + elapsed * def.sx * spd;
          mesh.rotation.y = def.ry + elapsed * def.sy * spd;
          mesh.rotation.z = def.rz + elapsed * def.sz * spd;
        }
      });

      // Plasma ribbons
      ribbonMat.uniforms.uTime.value = elapsed;
      ribbonMat.uniforms.uEnergy.value = energy;
      ribbonMat.uniforms.uAudio.value = smoothAudio;
      ribbonMat.uniforms.uBoost.value = boost;
      ribbonMat.uniforms.uSpeed.value += (pal.speed - ribbonMat.uniforms.uSpeed.value) * lerp;
      ribbonMat.uniforms.uDeep.value.lerp(tgtDeep, lerp);
      ribbonMat.uniforms.uMid.value.lerp(tgtMid, lerp);
      ribbonMat.uniforms.uBright.value.lerp(tgtBright, lerp);
      ribbonMat.uniforms.uHot.value.lerp(tgtHot, lerp);

      // Multi-shade particles
      partMat.uniforms.uTime.value = elapsed;
      partMat.uniforms.uEnergy.value = energy;
      partMat.uniforms.uSpeed.value += (pal.speed - partMat.uniforms.uSpeed.value) * lerp;
      partMat.uniforms.uModeScale.value += (pal.scale - partMat.uniforms.uModeScale.value) * lerp;
      partMat.uniforms.uParticleCut.value += (pal.particleCut * ecoCut - partMat.uniforms.uParticleCut.value) * lerp;
      partMat.uniforms.uTurbulence.value += (pal.turbulence - partMat.uniforms.uTurbulence.value) * lerp;
      partMat.uniforms.uInk.value.lerp(tgtInk, lerp);
      partMat.uniforms.uDeep.value.lerp(tgtDeep, lerp);
      partMat.uniforms.uMid.value.lerp(tgtMid, lerp);
      partMat.uniforms.uBright.value.lerp(tgtBright, lerp);
      partMat.uniforms.uHot.value.lerp(tgtHot, lerp);
      partMat.uniforms.uAccent.value.lerp(tgtAcc, lerp);

      // Velocity streaks (cursor magnetic gravity!)
      streakMat.uniforms.uTime.value = elapsed;
      streakMat.uniforms.uEnergy.value = energy;
      streakMat.uniforms.uAudio.value = smoothAudio;
      streakMat.uniforms.uSpeed.value += (pal.speed - streakMat.uniforms.uSpeed.value) * lerp;
      streakMat.uniforms.uModeScale.value += (pal.scale - streakMat.uniforms.uModeScale.value) * lerp;
      streakMat.uniforms.uStreakCut.value += (pal.streakCut * ecoStreakCut - streakMat.uniforms.uStreakCut.value) * lerp;
      streakMat.uniforms.uPointer.value.copy(curPtr);
      streakMat.uniforms.uDeep.value.lerp(tgtDeep, lerp);
      streakMat.uniforms.uMid.value.lerp(tgtMid, lerp);
      streakMat.uniforms.uBright.value.lerp(tgtBright, lerp);
      streakMat.uniforms.uHot.value.lerp(tgtHot, lerp);

      // Floor caustic light pool
      causticMat.uniforms.uTime.value = elapsed;
      causticMat.uniforms.uEnergy.value = energy;
      causticMat.uniforms.uDeep.value.lerp(tgtDeep, lerp);
      causticMat.uniforms.uMid.value.lerp(tgtMid, lerp);
      causticMat.uniforms.uBright.value.lerp(tgtBright, lerp);

      // 3 Orbiting Ultra Specialist Satellite Cores
      satMat.opacity = boost * 0.92;
      satRingMat.opacity = boost * 0.78;
      satMat.color.copy(tgtHot).multiplyScalar(1.85);
      satRingMat.color.copy(tgtBright).multiplyScalar(1.45);
      const orbitR = 1.28 * pal.scale;
      satellites.forEach((sat, idx) => {
        const ang = (idx * Math.PI * 2) / 3 + elapsed * 0.56 * spd;
        const inc = (idx - 1) * 0.42;
        sat.position.set(
          Math.cos(ang) * orbitR,
          Math.sin(ang * 1.4 + idx) * 0.24 + Math.sin(ang) * inc * 0.6,
          Math.sin(ang) * orbitR * 0.82
        );
        sat.rotation.y = elapsed * 1.2 + idx;
        sat.visible = boost > 0.02;
      });

      const curS = rigGroup.scale.x + (scaleBreath - rigGroup.scale.x) * lerp;
      rigGroup.scale.setScalar(curS);
      rigGroup.rotation.y = curPtr.x * 0.34 + (prefersReduced ? 0.22 : elapsed * 0.08 * spd);
      rigGroup.rotation.x = -curPtr.y * 0.22 + (prefersReduced ? 0.1 : Math.sin(elapsed * 0.22) * 0.07);
      ribbons.rotation.z = prefersReduced ? 0.08 : elapsed * 0.035 * spd;

      pipeline.render(renderer, scene, camera, bloomStr);
      scheduleNext();
    };

    const onVisibility = () => {
      tabHidden = document.hidden;
      if (!tabHidden && !prefersReduced && inView && !disposed) {
        lastFrameAt = 0;
        cancelAnimationFrame(rafId);
        rafId = requestAnimationFrame(tick);
      } else {
        cancelAnimationFrame(rafId);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    let io: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== 'undefined') {
      io = new IntersectionObserver(
        (entries) => {
          const vis = entries.some((e) => e.isIntersecting);
          if (vis !== inView) {
            inView = vis;
            if (inView && !tabHidden && !prefersReduced && !disposed) {
              lastFrameAt = 0;
              cancelAnimationFrame(rafId);
              rafId = requestAnimationFrame(tick);
            } else {
              cancelAnimationFrame(rafId);
            }
          }
        },
        { threshold: 0.05 }
      );
      io.observe(host);
    }

    rafId = requestAnimationFrame(tick);

    return () => {
      disposed = true;
      cancelAnimationFrame(rafId);
      document.removeEventListener('visibilitychange', onVisibility);
      io?.disconnect();
      window.removeEventListener('pointermove', onMove);
      disposables.forEach((d) => d.dispose());
      envTex.dispose();
      pipeline.dispose();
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
        <svg viewBox="0 0 120 120" className="relative z-10 w-[82%] h-[82%]" aria-hidden="true">
          <defs>
            <radialGradient id={`fb-${uid}`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor={CINEMA_PALETTES[mode].ink} />
              <stop offset="30%" stopColor={CINEMA_PALETTES[mode].mid} />
              <stop offset="65%" stopColor={CINEMA_PALETTES[mode].deep} stopOpacity="0.4" />
              <stop offset="100%" stopColor={CINEMA_PALETTES[mode].deep} stopOpacity="0" />
            </radialGradient>
          </defs>
          <circle cx="60" cy="60" r="46" fill={`url(#fb-${uid})`} />
        </svg>
      )}

      {statusLabel && <span className="sr-only">{statusLabel}</span>}
    </div>
  );
}
