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
 * Generates 2,800 velocity-stretched motion-blur spark streaks (LineSegments).
 * Each streak stores a tail vertex (aEnd=0) and head vertex (aEnd=1); the vertex
 * shader evaluates both positions at (t - trailDt) and (t) along orbital + curl paths
 * so sparks visibly bend into sleek curved light ribbons and follow cursor gravity.
 */
export function buildVelocityStreaksGeometry(count = 2800): THREE.BufferGeometry {
  const rng = mulberry32(55109);
  const verts = count * 2;
  const pos = new Float32Array(verts * 3);
  const aSeed = new Float32Array(verts);
  const aAngle = new Float32Array(verts);
  const aTiltX = new Float32Array(verts);
  const aTiltY = new Float32Array(verts);
  const aTiltZ = new Float32Array(verts);
  const aRadius = new Float32Array(verts);
  const aSpeed = new Float32Array(verts);
  const aLife = new Float32Array(verts);
  const aEnd = new Float32Array(verts);
  const aKind = new Float32Array(verts);

  const bands = [
    { rx: 0.28, ry: 0.14, rz: 0.0, r: 0.78, spd: 1.15 },
    { rx: 1.12, ry: -0.34, rz: 0.45, r: 0.86, spd: -1.28 },
    { rx: -0.56, ry: 0.46, rz: -0.22, r: 0.94, spd: 0.95 },
    { rx: 0.14, ry: -0.24, rz: 1.08, r: 1.02, spd: -0.88 },
    { rx: 1.46, ry: 0.36, rz: 0.18, r: 1.10, spd: 0.78 },
    { rx: -0.38, ry: -0.66, rz: 0.80, r: 0.68, spd: 1.42 },
  ];

  for (let i = 0; i < count; i++) {
    const seed = (i * 0.61803398875) % 1;
    const isPlume = rng() > 0.56;
    const b = bands[Math.floor(rng() * bands.length)];
    const angle = rng() * Math.PI * 2;
    const tx = isPlume ? rng() * Math.PI : b.rx + (rng() - 0.5) * 0.16;
    const ty = isPlume ? rng() * Math.PI : b.ry + (rng() - 0.5) * 0.16;
    const tz = isPlume ? rng() * Math.PI : b.rz + (rng() - 0.5) * 0.16;
    const rad = isPlume ? 0.56 + rng() * 0.52 : b.r + (rng() - 0.5) * 0.09;
    const spd = (isPlume ? 0.85 + rng() * 1.1 : b.spd * (0.8 + rng() * 0.45));
    const life = isPlume ? 0.85 + rng() * 0.95 : 1.0;
    const kind = isPlume ? 1.0 : 0.0;

    for (let e = 0; e < 2; e++) {
      const idx = i * 2 + e;
      aSeed[idx] = seed;
      aAngle[idx] = angle;
      aTiltX[idx] = tx;
      aTiltY[idx] = ty;
      aTiltZ[idx] = tz;
      aRadius[idx] = rad;
      aSpeed[idx] = spd;
      aLife[idx] = life;
      aEnd[idx] = e;
      aKind[idx] = kind;
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(aSeed, 1));
  geo.setAttribute('aAngle', new THREE.BufferAttribute(aAngle, 1));
  geo.setAttribute('aTiltX', new THREE.BufferAttribute(aTiltX, 1));
  geo.setAttribute('aTiltY', new THREE.BufferAttribute(aTiltY, 1));
  geo.setAttribute('aTiltZ', new THREE.BufferAttribute(aTiltZ, 1));
  geo.setAttribute('aRadius', new THREE.BufferAttribute(aRadius, 1));
  geo.setAttribute('aSpeed', new THREE.BufferAttribute(aSpeed, 1));
  geo.setAttribute('aLife', new THREE.BufferAttribute(aLife, 1));
  geo.setAttribute('aEnd', new THREE.BufferAttribute(aEnd, 1));
  geo.setAttribute('aKind', new THREE.BufferAttribute(aKind, 1));
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 0, 0), 2.4);
  return geo;
}
