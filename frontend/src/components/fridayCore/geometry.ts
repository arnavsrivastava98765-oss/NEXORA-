import * as THREE from 'three';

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
 * Generates up to 56,000 GPU-driven particles across 4 distinct same-color shade archetypes:
 *   0 = darker matte-rich anchor grain (cohesive darkness)
 *   1 = saturated midtone satin grain (plush orbital density)
 *   2 = soft wider glowing halo orb (radiant outward glow)
 *   3 = crisp bright pinpoint ember (HDR bloom spark)
 */
export function buildParticleFieldGeometry(count: number): THREE.BufferGeometry {
  const rng = mulberry32(133742);
  const pos = new Float32Array(count * 3);
  const aSeed = new Float32Array(count);
  const aAngle = new Float32Array(count);
  const aTiltX = new Float32Array(count);
  const aTiltY = new Float32Array(count);
  const aTiltZ = new Float32Array(count);
  const aRadius = new Float32Array(count);
  const aSpread = new Float32Array(count);
  const aSpeed = new Float32Array(count);
  const aLife = new Float32Array(count);
  const aType = new Float32Array(count);
  const aShadeKind = new Float32Array(count);
  const aSize = new Float32Array(count);

  // Medium-plush orbital bands matched with the volumetric plasma ribbons
  const bands = [
    { rx: 0.24, ry: 0.12, rz: 0.0, r: 0.56, spread: 0.036, spd: 1.0 },
    { rx: 1.08, ry: -0.36, rz: 0.42, r: 0.64, spread: 0.034, spd: -1.18 },
    { rx: -0.58, ry: 0.48, rz: -0.22, r: 0.72, spread: 0.040, spd: 0.88 },
    { rx: 0.12, ry: -0.22, rz: 1.12, r: 0.80, spread: 0.038, spd: -0.76 },
    { rx: 1.44, ry: 0.34, rz: 0.16, r: 0.88, spread: 0.044, spd: 0.68 },
    { rx: -0.38, ry: -0.68, rz: 0.78, r: 0.44, spread: 0.032, spd: 1.32 },
    { rx: 0.78, ry: 0.62, rz: -0.54, r: 0.96, spread: 0.048, spd: -0.58 },
    { rx: -1.24, ry: 0.18, rz: 0.34, r: 0.50, spread: 0.034, spd: -1.04 },
    { rx: 0.48, ry: -0.84, rz: -0.92, r: 1.04, spread: 0.056, spd: 0.52 },
  ];

  for (let i = 0; i < count; i++) {
    const seed = (i * 0.61803398875) % 1;
    aSeed[i] = seed;
    const roll = rng();
    const shadeRoll = rng();
    // Mix of darker anchors (26%), rich midtone (36%), soft glowing orbs (20%), crisp bright sparks (18%)
    aShadeKind[i] = shadeRoll < 0.26 ? 0 : shadeRoll < 0.62 ? 1 : shadeRoll < 0.82 ? 2 : 3;

    const gauss = ((rng() + rng() + rng()) / 3 - 0.5) * 2.4;

    if (roll < 0.58) {
      const b = bands[Math.floor(rng() * bands.length)];
      aType[i] = 0;
      aAngle[i] = rng() * Math.PI * 2;
      aTiltX[i] = b.rx + (rng() - 0.5) * 0.09;
      aTiltY[i] = b.ry + (rng() - 0.5) * 0.09;
      aTiltZ[i] = b.rz + (rng() - 0.5) * 0.09;
      aRadius[i] = b.r + gauss * b.spread;
      aSpread[i] = b.spread;
      aSpeed[i] = b.spd * (0.85 + rng() * 0.35);
      aLife[i] = 1.0;
      aSize[i] = 1.45 + Math.pow(rng(), 2.2) * 2.8;
    } else if (roll < 0.83) {
      const b = bands[Math.floor(rng() * 6)];
      aType[i] = 1;
      aAngle[i] = rng() * Math.PI * 2;
      aTiltX[i] = b.rx + (rng() - 0.5) * 0.34;
      aTiltY[i] = b.ry + (rng() - 0.5) * 0.34;
      aTiltZ[i] = b.rz + (rng() - 0.5) * 0.34;
      aRadius[i] = 0.29 + Math.pow(rng(), 0.72) * 0.66;
      aSpread[i] = 0.036 + rng() * 0.044;
      aSpeed[i] = (rng() > 0.5 ? 1 : -1) * (0.7 + rng() * 0.9);
      aLife[i] = 1.0;
      aSize[i] = 1.4 + Math.pow(rng(), 2.0) * 2.7;
    } else {
      aType[i] = 2;
      aAngle[i] = rng() * Math.PI * 2;
      aTiltX[i] = rng() * Math.PI;
      aTiltY[i] = rng() * Math.PI;
      aTiltZ[i] = rng() * Math.PI;
      aRadius[i] = 0.36 + rng() * 0.66;
      aSpread[i] = 0.08;
      aSpeed[i] = 0.6 + rng() * 0.95;
      aLife[i] = 0.85 + rng() * 0.95;
      aSize[i] = 1.6 + Math.pow(rng(), 1.9) * 3.2;
    }

    pos[i * 3] = 0;
    pos[i * 3 + 1] = 0;
    pos[i * 3 + 2] = 0;
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(aSeed, 1));
  geo.setAttribute('aAngle', new THREE.BufferAttribute(aAngle, 1));
  geo.setAttribute('aTiltX', new THREE.BufferAttribute(aTiltX, 1));
  geo.setAttribute('aTiltY', new THREE.BufferAttribute(aTiltY, 1));
  geo.setAttribute('aTiltZ', new THREE.BufferAttribute(aTiltZ, 1));
  geo.setAttribute('aRadius', new THREE.BufferAttribute(aRadius, 1));
  geo.setAttribute('aSpread', new THREE.BufferAttribute(aSpread, 1));
  geo.setAttribute('aSpeed', new THREE.BufferAttribute(aSpeed, 1));
  geo.setAttribute('aLife', new THREE.BufferAttribute(aLife, 1));
  geo.setAttribute('aType', new THREE.BufferAttribute(aType, 1));
  geo.setAttribute('aShadeKind', new THREE.BufferAttribute(aShadeKind, 1));
  geo.setAttribute('aSize', new THREE.BufferAttribute(aSize, 1));
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 0, 0), 2.3);
  return geo;
}

/**
 * Generates 22 sculpted, medium-weight, feathered plasma ribbon strips aligned to the 3D sphere.
 * Each ribbon is a soft twisted triangle strip (NOT a chunky shiny TubeGeometry noodle!) with
 * variable half-width (0.015–0.032) and distinct inner-vs-outer shade attribute (aInnerShade).
 */
export function buildVolumetricRibbonsGeometry(): THREE.BufferGeometry {
  const rng = mulberry32(77312);
  const positions: number[] = [];
  const uAttr: number[] = [];
  const vAttr: number[] = [];
  const seedAttr: number[] = [];
  const innerAttr: number[] = [];
  const ultraAttr: number[] = [];
  const indices: number[] = [];

  const configs: Array<{
    r: number; hw: number; rx: number; ry: number; rz: number; span: number; start: number; inner: number; ultra: number;
  }> = [
    // Inner glowing rings (brighter shade of same hue!)
    { r: 0.43, hw: 0.022, rx: 0.24, ry: 0.12, rz: 0.0, span: Math.PI * 1.92, start: 0.2, inner: 1.0, ultra: 0 },
    { r: 0.50, hw: 0.020, rx: -1.18, ry: 0.22, rz: 0.34, span: Math.PI * 1.78, start: 1.1, inner: 0.92, ultra: 0 },
    { r: 0.56, hw: 0.028, rx: 0.34, ry: -0.24, rz: 0.14, span: Math.PI * 1.98, start: 0.0, inner: 0.88, ultra: 0 },
    { r: 0.62, hw: 0.024, rx: 1.08, ry: -0.36, rz: 0.42, span: Math.PI * 1.65, start: 2.3, inner: 0.82, ultra: 0 },
    { r: 0.66, hw: 0.019, rx: -0.58, ry: 0.48, rz: -0.22, span: Math.PI * 1.92, start: 0.8, inner: 0.72, ultra: 0 },
    // Mid sculpted energy rings (rich balanced midtone shade!)
    { r: 0.72, hw: 0.030, rx: -0.44, ry: 0.56, rz: -0.18, span: Math.PI * 1.85, start: 1.7, inner: 0.60, ultra: 0 },
    { r: 0.76, hw: 0.022, rx: 0.12, ry: -0.22, rz: 1.12, span: Math.PI * 1.72, start: 0.5, inner: 0.56, ultra: 0 },
    { r: 0.81, hw: 0.027, rx: 1.38, ry: 0.38, rz: 0.14, span: Math.PI * 1.96, start: 3.1, inner: 0.48, ultra: 0 },
    { r: 0.86, hw: 0.020, rx: -0.82, ry: -0.62, rz: 0.68, span: Math.PI * 1.54, start: 0.9, inner: 0.42, ultra: 0 },
    { r: 0.90, hw: 0.026, rx: 0.74, ry: 0.58, rz: -0.52, span: Math.PI * 1.88, start: 2.4, inner: 0.36, ultra: 0 },
    // Outer sweeping framing rings (slightly darker burnished shade for depth!)
    { r: 0.95, hw: 0.024, rx: -0.26, ry: -0.78, rz: -0.88, span: Math.PI * 1.75, start: 1.2, inner: 0.22, ultra: 0 },
    { r: 0.99, hw: 0.018, rx: 0.92, ry: -0.18, rz: 0.96, span: Math.PI * 1.62, start: 3.6, inner: 0.16, ultra: 0 },
    { r: 1.03, hw: 0.026, rx: 0.46, ry: -0.84, rz: -0.44, span: Math.PI * 1.92, start: 0.3, inner: 0.10, ultra: 0 },
    { r: 1.06, hw: 0.016, rx: -1.42, ry: 0.44, rz: 0.26, span: Math.PI * 1.55, start: 2.1, inner: 0.06, ultra: 0 },
    { r: 0.69, hw: 0.021, rx: 1.56, ry: -0.52, rz: 0.78, span: Math.PI * 1.48, start: 1.4, inner: 0.68, ultra: 0 },
    { r: 0.59, hw: 0.017, rx: -0.96, ry: 0.72, rz: -0.64, span: Math.PI * 1.64, start: 0.6, inner: 0.78, ultra: 0 },
    // 6 ULTRA-exclusive roaring outer sovereign ribbons
    { r: 1.08, hw: 0.032, rx: 0.28, ry: 0.46, rz: -0.22, span: Math.PI * 1.98, start: 0.0, inner: 0.85, ultra: 1 },
    { r: 1.13, hw: 0.024, rx: -0.66, ry: -0.34, rz: 0.88, span: Math.PI * 1.72, start: 1.5, inner: 0.62, ultra: 1 },
    { r: 1.18, hw: 0.029, rx: 1.24, ry: 0.22, rz: -0.62, span: Math.PI * 1.88, start: 2.9, inner: 0.48, ultra: 1 },
    { r: 1.22, hw: 0.021, rx: -1.04, ry: 0.64, rz: 0.18, span: Math.PI * 1.58, start: 0.4, inner: 0.34, ultra: 1 },
    { r: 0.94, hw: 0.028, rx: 0.52, ry: -0.68, rz: 0.52, span: Math.PI * 1.84, start: 1.8, inner: 0.92, ultra: 1 },
    { r: 1.02, hw: 0.026, rx: -0.18, ry: 0.84, rz: -0.78, span: Math.PI * 1.66, start: 3.1, inner: 0.78, ultra: 1 },
  ];

  const segs = 76;
  const euler = new THREE.Euler();
  const center = new THREE.Vector3();
  const radial = new THREE.Vector3();
  const tangent = new THREE.Vector3();
  const normal = new THREE.Vector3();
  const sideA = new THREE.Vector3();
  const sideB = new THREE.Vector3();
  const vLeft = new THREE.Vector3();
  const vRight = new THREE.Vector3();
  let vOffset = 0;

  for (let cIdx = 0; cIdx < configs.length; cIdx++) {
    const cfg = configs[cIdx];
    const seed = rng();
    euler.set(cfg.rx, cfg.ry, cfg.rz);
    const wobFreq = 2.0 + Math.floor(rng() * 3.0);
    const wobAmp = 0.018 + rng() * 0.024;
    const twistRate = 1.6 + rng() * 2.2;

    for (let s = 0; s <= segs; s++) {
      const u = s / segs;
      const th = cfg.start + u * cfg.span;
      const dr = Math.sin(th * wobFreq + seed * 10.0) * wobAmp;
      const dy = Math.cos(th * 2.0 + seed * 6.0) * wobAmp * 1.2;
      const rad = cfg.r + dr;

      center.set(Math.cos(th) * rad, dy, Math.sin(th) * rad).applyEuler(euler);
      radial.copy(center).normalize();
      tangent.set(-Math.sin(th), 0, Math.cos(th)).applyEuler(euler).normalize();
      normal.crossVectors(tangent, radial).normalize();

      // Gentle 3D ribbon twist makes width shift organically around the orbit (never flat tape!)
      const tw = th * twistRate + seed * 6.28;
      const cs = Math.cos(tw);
      const sn = Math.sin(tw);
      sideA.copy(normal).multiplyScalar(cs);
      sideB.copy(radial).multiplyScalar(sn);
      sideA.add(sideB).normalize();

      // Subtle width modulation gives lush calligraphic plasma variance
      const hw = cfg.hw * (0.72 + 0.56 * (0.5 + 0.5 * Math.sin(u * Math.PI * 3.0 + seed * 9.0)));
      vLeft.copy(center).addScaledVector(sideA, -hw);
      vRight.copy(center).addScaledVector(sideA, hw);

      positions.push(vLeft.x, vLeft.y, vLeft.z, vRight.x, vRight.y, vRight.z);
      uAttr.push(u, u);
      vAttr.push(0, 1);
      seedAttr.push(seed, seed);
      innerAttr.push(cfg.inner, cfg.inner);
      ultraAttr.push(cfg.ultra, cfg.ultra);

      if (s < segs) {
        const i0 = vOffset + s * 2;
        indices.push(i0, i0 + 1, i0 + 2, i0 + 1, i0 + 3, i0 + 2);
      }
    }
    vOffset += (segs + 1) * 2;
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('aU', new THREE.Float32BufferAttribute(uAttr, 1));
  geo.setAttribute('aV', new THREE.Float32BufferAttribute(vAttr, 1));
  geo.setAttribute('aBandSeed', new THREE.Float32BufferAttribute(seedAttr, 1));
  geo.setAttribute('aInnerShade', new THREE.Float32BufferAttribute(innerAttr, 1));
  geo.setAttribute('aUltraOnly', new THREE.Float32BufferAttribute(ultraAttr, 1));
  geo.setIndex(indices);
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 0, 0), 2.0);
  return geo;
}

/**
 * Generates ~110 crisp inner 1px geodesic highlight hairlines riding inside the plush ribbons.
 */
export function buildHairlineFibersGeometry(fiberCount = 110, segmentsPerFiber = 48): THREE.BufferGeometry {
  const rng = mulberry32(99107);
  const segTotal = fiberCount * segmentsPerFiber;
  const pos = new Float32Array(segTotal * 2 * 3);
  const aLineT = new Float32Array(segTotal * 2);
  const aSeed = new Float32Array(segTotal * 2);
  const aUltraOnly = new Float32Array(segTotal * 2);

  let ptr = 0;
  let vptr = 0;
  const tmpA = new THREE.Vector3();
  const tmpB = new THREE.Vector3();
  const euler = new THREE.Euler();

  for (let f = 0; f < fiberCount; f++) {
    const ultraOnly = f >= fiberCount - 26 ? 1.0 : 0.0;
    const baseR = ultraOnly ? 0.94 + rng() * 0.30 : 0.40 + rng() * 0.64;
    const span = Math.PI * (0.95 + rng() * 1.15);
    const startA = rng() * Math.PI * 2;
    const wobFreq = 2.0 + Math.floor(rng() * 3.0);
    const wobAmp = 0.018 + rng() * 0.036;
    const seed = rng();
    euler.set(rng() * Math.PI, rng() * Math.PI, rng() * Math.PI);

    for (let s = 0; s < segmentsPerFiber; s++) {
      const t0 = s / segmentsPerFiber;
      const t1 = (s + 1) / segmentsPerFiber;
      const a0 = startA + t0 * span;
      const a1 = startA + t1 * span;
      const r0 = baseR + Math.sin(a0 * wobFreq + seed * 10.0) * wobAmp;
      const r1 = baseR + Math.sin(a1 * wobFreq + seed * 10.0) * wobAmp;
      tmpA.set(Math.cos(a0) * r0, Math.cos(a0 * 2.0 + seed * 6.0) * wobAmp * 1.5, Math.sin(a0) * r0).applyEuler(euler);
      tmpB.set(Math.cos(a1) * r1, Math.cos(a1 * 2.0 + seed * 6.0) * wobAmp * 1.5, Math.sin(a1) * r1).applyEuler(euler);

      pos[ptr++] = tmpA.x;
      pos[ptr++] = tmpA.y;
      pos[ptr++] = tmpA.z;
      pos[ptr++] = tmpB.x;
      pos[ptr++] = tmpB.y;
      pos[ptr++] = tmpB.z;

      aLineT[vptr] = t0;
      aSeed[vptr] = seed;
      aUltraOnly[vptr] = ultraOnly;
      vptr++;
      aLineT[vptr] = t1;
      aSeed[vptr] = seed;
      aUltraOnly[vptr] = ultraOnly;
      vptr++;
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aLineT', new THREE.BufferAttribute(aLineT, 1));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(aSeed, 1));
  geo.setAttribute('aUltraOnly', new THREE.BufferAttribute(aUltraOnly, 1));
  return geo;
}
