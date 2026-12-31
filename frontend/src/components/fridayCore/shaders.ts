/* ═══════════════════════════════════════════════════════════════════════════
   HYPER-REALISTIC FRIDAY CORE — GLSL SHADERS (Multi-Shade Thick Volumetric Edition)
   1. 3D Raymarched Volumetric Plasma Shell & Concave Obsidian Singularity
   2. Sculpted Feathered Plasma Ribbon Bands (Medium-thick, soft noise edges, NOT plastic tubes!)
   3. 4-Archetype GPU Particle Field (Dark anchor / Midtone satin / Soft glow orb / Hot spark)
      — all within different shades & glow intensities of the SAME mode color!
   4. Subtle Inner 1px Geodesic Highlight Hairlines
   5. Alpha-Preserving Dual-Scale HDR Bloom + ACES Filmic Composite
   ═══════════════════════════════════════════════════════════════════════════ */

export const VOLUMETRIC_VERT = /* glsl */ `
  varying vec2 vUv;
  varying vec3 vRayDir;
  varying vec3 vCamPos;
  void main() {
    vUv = uv;
    vec4 worldPos = modelMatrix * vec4(position, 1.0);
    vCamPos = cameraPosition;
    vRayDir = normalize(worldPos.xyz - cameraPosition);
    gl_Position = projectionMatrix * viewMatrix * worldPos;
  }
`;

export const VOLUMETRIC_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform float uSteps;
  uniform float uModeSpeed;
  uniform float uModeScale;
  uniform vec2 uPointer;
  uniform vec3 uInk;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  uniform vec3 uAccent;
  varying vec2 vUv;
  varying vec3 vRayDir;
  varying vec3 vCamPos;

  float gyroid(vec3 p) {
    return dot(sin(p), cos(p.yzx));
  }

  float turb3(vec3 p, float t) {
    float v = 0.0;
    float a = 0.52;
    vec3 q = p;
    for (int i = 0; i < 4; i++) {
      float g = abs(gyroid(q + vec3(t * 0.22, -t * 0.17, t * 0.13)));
      v += a * (1.0 - smoothstep(0.0, 1.35, g));
      q = q * 2.08 + vec3(1.9, -2.4, 1.3);
      a *= 0.48;
    }
    return v;
  }

  mat3 rotY(float a) {
    float c = cos(a), s = sin(a);
    return mat3(c, 0.0, -s, 0.0, 1.0, 0.0, s, 0.0, c);
  }
  mat3 rotX(float a) {
    float c = cos(a), s = sin(a);
    return mat3(1.0, 0.0, 0.0, 0.0, c, s, 0.0, -s, c);
  }

  void main() {
    vec3 ro = vCamPos;
    vec3 rd = normalize(vRayDir);

    float outerR = 0.96 * uModeScale;
    float innerR = 0.21;

    float b = dot(ro, rd);
    float c = dot(ro, ro) - outerR * outerR;
    float h = b * b - c;
    if (h < 0.0) discard;
    float sq = sqrt(h);
    float tStart = max(0.0, -b - sq);
    float tEnd = -b + sq;
    if (tEnd <= tStart) discard;

    float tFlow = uTime * (0.36 + uEnergy * 0.34) * uModeSpeed;
    mat3 spin = rotY(tFlow * 0.28 + uPointer.x * 0.5) * rotX(tFlow * 0.15 - uPointer.y * 0.35);

    int maxSteps = int(uSteps);
    float segLen = (tEnd - tStart) / float(maxSteps);
    float jitter = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453);
    float t = tStart + segLen * jitter;

    vec3 accum = vec3(0.0);
    float trans = 1.0;

    float closest = length(ro + rd * max(0.0, -b));
    float coreShadow = 1.0 - smoothstep(innerR * 0.72, innerR * 1.18, closest);

    for (int i = 0; i < 24; i++) {
      if (i >= maxSteps || trans < 0.025) break;
      vec3 pos = ro + rd * t;
      float r = length(pos);

      vec3 dirToCore = -pos / max(0.08, r);
      float warp = 0.068 * smoothstep(outerR * 0.85, innerR, r);
      vec3 samplePos = spin * (pos + dirToCore * warp);

      // Slightly thicker, plush inner & mid volumetric rings (distinct inner vs outer shade!)
      float shell = exp(-pow((r - outerR * 0.54) / (outerR * 0.25), 2.0));
      float innerBand = exp(-pow((r - innerR * 1.56) / 0.135, 2.0));
      float edgeSoft = smoothstep(outerR, outerR * 0.38, r);

      float eq = exp(-pow(samplePos.y / (0.31 * uModeScale), 2.0));
      float f = turb3(samplePos * (3.9 / max(0.75, uModeScale)), tFlow);
      float ridge = pow(clamp(f, 0.0, 1.0), 2.35);

      float dens = (shell * (0.28 + 1.05 * ridge) + innerBand * (0.45 + 0.85 * ridge) + eq * ridge * 0.44) * edgeSoft;
      dens *= smoothstep(innerR * 0.78, innerR * 1.24, r);

      if (dens > 0.006) {
        float stepAlpha = 1.0 - exp(-dens * segLen * (3.1 + 0.65 * uEnergy));
        float radialNorm = smoothstep(innerR * 1.25, outerR * 0.88, r);
        float heat = clamp(ridge * 1.18 + (1.0 - radialNorm) * 0.38 + uEnergy * 0.14, 0.0, 1.0);

        // Cohesive 5-shade single-hue ramp: inner rings gleam brighter, outer shell carries darker rich depth!
        vec3 baseCol = mix(uInk, uDeep, smoothstep(0.04, 0.36, heat));
        baseCol = mix(baseCol, uMid, smoothstep(0.26, 0.66, heat));
        baseCol = mix(baseCol, uBright, smoothstep(0.55, 0.88, heat) * (1.0 - radialNorm * 0.35));
        baseCol = mix(baseCol, uAccent, smoothstep(0.45, 0.85, eq * ridge) * 0.42);
        vec3 emit = uHot * pow(heat, 3.2) * (1.55 + 0.85 * uEnergy);
        vec3 volCol = baseCol * (0.62 + 0.72 * trans) + emit;

        accum += trans * stepAlpha * volCol;
        trans *= (1.0 - stepAlpha * 0.88);
      }
      t += segLen;
    }

    // Crisp recessed dark optical singularity well framed by a fuller blazing photon ring
    float wellAlpha = coreShadow * 0.99;
    float photonRing = exp(-pow((closest - innerR * 1.09) / 0.015, 2.0));
    float photonAura = exp(-pow((closest - innerR * 1.16) / 0.068, 2.0));
    vec3 wellCol = mix(vec3(0.006, 0.005, 0.009), uInk * 0.34, 0.28);

    accum = mix(accum, wellCol, wellAlpha);
    accum += mix(uBright, uHot, 0.62) * (photonRing * (2.5 + 0.75 * uEnergy) + photonAura * 0.72);
    float alpha = clamp(max((1.0 - trans) * 0.97, wellAlpha) + photonRing * 0.95 + photonAura * 0.42, 0.0, 1.0);

    float quadEdge = smoothstep(outerR * 1.02, outerR * 0.76, closest);
    accum *= quadEdge;
    alpha *= quadEdge;

    gl_FragColor = vec4(accum, alpha);
  }
`;

/* ═══════════════════════════════════════════════════════════════════════════
   SCULPTED FEATHERED PLASMA RIBBONS (Medium-weight, textured volumetric glow!)
   Zero chunky smooth plastic tubes — soft noisy feathered edges with darker
   outer rim and brighter glowing inner shade of the SAME color family!
   ═══════════════════════════════════════════════════════════════════════════ */
export const RIBBON_VERT = /* glsl */ `
  attribute float aU;
  attribute float aV;
  attribute float aBandSeed;
  attribute float aInnerShade; // 0 = darker outer ring shade, 1 = brighter inner ring shade
  attribute float aUltraOnly;
  varying float vU;
  varying float vV;
  varying float vSeed;
  varying float vInner;
  varying float vUltraOnly;
  varying float vDepth;
  varying vec3 vObjPos;

  void main() {
    vU = aU;
    vV = aV;
    vSeed = aBandSeed;
    vInner = aInnerShade;
    vUltraOnly = aUltraOnly;
    vObjPos = position;
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    vDepth = -mvPos.z;
    gl_Position = projectionMatrix * mvPos;
  }
`;

export const RIBBON_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uBoost;
  uniform float uEnergy;
  uniform vec3 uInk;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  uniform vec3 uAccent;

  varying float vU;
  varying float vV;
  varying float vSeed;
  varying float vInner;
  varying float vUltraOnly;
  varying float vDepth;
  varying vec3 vObjPos;

  float hash21(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
  }
  float vnoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(
      mix(hash21(i), hash21(i + vec2(1.0, 0.0)), f.x),
      mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), f.x),
      f.y
    );
  }

  void main() {
    float vis = mix(1.0, uBoost, vUltraOnly);
    if (vis < 0.01) discard;

    // Occlude back-hemisphere ribbons passing behind the dark obsidian singularity aperture
    float xyDist = length(vObjPos.xy);
    float rearOcc = vObjPos.z < 0.08 ? smoothstep(0.16, 0.25, xyDist) : 1.0;

    // Soft feathered cross-section (thick lush glowing body fading softly to airy edges!)
    float across = sin(vV * 3.14159265);
    float body = pow(clamp(across, 0.0, 1.0), 1.45);
    float spine = pow(clamp(across, 0.0, 1.0), 4.2);

    // Taper smoothly at arc ends when partial arc
    float endFade = smoothstep(0.0, 0.14, vU) * (1.0 - smoothstep(0.86, 1.0, vU));

    // Organic flowing plasma texture inside each ribbon (never flat plastic!)
    float flow1 = vnoise(vec2(vU * 14.0 - uTime * uSpeed * (0.65 + vSeed * 0.45), vV * 3.5 + vSeed * 12.0));
    float flow2 = vnoise(vec2(vU * 32.0 + uTime * uSpeed * 0.42, vV * 6.0 - vSeed * 7.0));
    float tex = 0.58 + 0.42 * (flow1 * 0.65 + flow2 * 0.35);

    // Multi-harmonic luminous pulse waves sweeping smoothly around the band
    float p1 = 0.5 + 0.5 * sin(vU * 12.5663 - uTime * uSpeed * (0.8 + vSeed * 0.6) + vSeed * 18.0);
    float p2 = 0.5 + 0.5 * sin(vU * 25.1327 + uTime * uSpeed * 0.55 - vSeed * 11.0);
    float pulse = pow(p1, 2.2) * 0.72 + pow(p2, 3.0) * 0.38;

    // Rich depth attenuation so rear rings feel slightly darker & recessed behind front rings!
    float depthDim = mix(1.0, 0.34, clamp((vDepth - 3.6) / 2.5, 0.0, 1.0));

    // SAME COLOR, DISTINCT SHADES: darker rich outer edge -> main mid hue -> brighter glowing inner spine!
    // Outer rings (vInner=0) carry slightly darker burnished shade; inner rings (vInner=1) glow brighter!
    vec3 rimCol = mix(uInk, uDeep, 0.58 + 0.25 * vInner);
    vec3 coreCol = mix(uDeep, uMid, 0.45 + 0.55 * vInner);
    vec3 glowCol = mix(uMid, uBright, 0.35 + 0.65 * vInner);

    vec3 col = mix(rimCol, coreCol, body);
    col = mix(col, glowCol, clamp(spine * (0.45 + 0.55 * pulse) + pulse * 0.28, 0.0, 1.0));
    // Interlace accent softly on inner/ultra bands
    col = mix(col, uAccent, (vUltraOnly * 0.68 + vInner * 0.16) * spine);
    // HDR luminous spine triggers silky bloom aura
    col += uHot * spine * pow(pulse, 1.7) * (0.85 + 0.6 * uEnergy);

    float alpha = vis * endFade * rearOcc * depthDim * body * tex * (0.42 + 0.56 * pulse + 0.22 * vInner);
    alpha = clamp(alpha, 0.0, 0.92);
    if (alpha < 0.008) discard;

    gl_FragColor = vec4(col * alpha, alpha);
  }
`;

export const PARTICLE_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uEnergy;
  uniform float uModeScale;
  uniform float uParticleCut;
  uniform float uPixelRatio;
  uniform float uFocusDist;
  uniform float uAperture;
  uniform float uTurbulence;

  attribute float aSeed;
  attribute float aAngle;
  attribute float aTiltX;
  attribute float aTiltY;
  attribute float aTiltZ;
  attribute float aRadius;
  attribute float aSpread;
  attribute float aSpeed;
  attribute float aLife;
  attribute float aType;      // 0 = shell band, 1 = polar arc, 2 = outward plume
  attribute float aShadeKind; // 0 = darker matte anchor, 1 = rich midtone, 2 = glowing halo orb, 3 = hot spark
  attribute float aSize;

  varying float vAlpha;
  varying float vHeat;
  varying float vCoC;
  varying float vType;
  varying float vShadeKind;
  varying float vSeed;

  vec3 curl3(vec3 p, float t) {
    float s1 = sin(p.y * 2.7 + t);
    float c1 = cos(p.z * 2.7 - t * 0.8);
    float s2 = sin(p.z * 2.7 + t * 0.9);
    float c2 = cos(p.x * 2.7 + t * 0.7);
    float s3 = sin(p.x * 2.7 - t * 0.85);
    float c3 = cos(p.y * 2.7 + t * 0.65);
    return vec3(s1 - c1, s2 - c2, s3 - c3);
  }

  vec3 rotEuler(vec3 p, float rx, float ry, float rz) {
    float cx = cos(rx), sx = sin(rx);
    float cy = cos(ry), sy = sin(ry);
    float cz = cos(rz), sz = sin(rz);
    p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);
    p = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
    return vec3(p.x * cz - p.y * sz, p.x * sz + p.y * cz, p.z);
  }

  void main() {
    float vis = smoothstep(uParticleCut + 0.04, uParticleCut - 0.01, aSeed);
    if (vis < 0.01) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      gl_PointSize = 0.0;
      vAlpha = 0.0;
      return;
    }

    float t = uTime * uSpeed;
    float lifeT = 0.0;
    vec3 p;

    if (aType < 0.5) {
      // Type 0: Plush medium-thick sculpted magnetic bands (darker edges, brighter inner core)
      float th = aAngle + t * aSpeed * (0.28 + 0.14 * uEnergy);
      float wob = sin(th * 3.0 + aSeed * 19.0 + t * 0.4) * aSpread * 0.42;
      float r = (aRadius + wob) * uModeScale;
      vec3 local = vec3(cos(th) * r, sin(th * 2.0 + aSeed * 11.0) * aSpread * 0.52, sin(th) * r);
      p = rotEuler(local, aTiltX + t * 0.035, aTiltY + t * 0.055, aTiltZ);
      p += curl3(p * 1.5, t * 0.45) * (0.014 + 0.024 * uTurbulence);
      vHeat = 0.25 + 0.75 * pow(0.5 + 0.5 * sin(th * 2.0 - t * 1.3 + aSeed * 15.0), 2.4);
      lifeT = 0.25;
    } else if (aType < 1.5) {
      // Type 1: Rich interwoven polar neural streams wrapping closely around the core
      float th = aAngle - t * aSpeed * 0.40;
      float r = (aRadius + sin(th * 4.0 + aSeed * 25.0) * aSpread * 0.34) * uModeScale;
      float lat = sin(th * 2.0 + aSeed * 6.28318) * 0.54;
      vec3 local = vec3(cos(th) * r * cos(lat), sin(lat) * r, sin(th) * r * cos(lat));
      p = rotEuler(local, aTiltX - t * 0.04, aTiltY + t * 0.06, aTiltZ + t * 0.02);
      p += curl3(p * 1.8, t * 0.55) * (0.012 + 0.022 * uTurbulence);
      vHeat = 0.42 + 0.58 * pow(0.5 + 0.5 * sin(th * 3.0 + t * 1.7 + aSeed * 9.0), 2.5);
      lifeT = 0.15;
    } else {
      // Type 2: Outward-emerging curl-noise plumes mixing darker matte grains & glowing sparks!
      float age = fract((t * 0.15 * (0.65 + 0.35 * aSpeed)) / max(0.4, aLife) + aSeed);
      lifeT = age;
      float launchR = aRadius * 0.78 * uModeScale;
      float th = aAngle + age * (2.5 + aSpeed * 1.1) * (aSeed > 0.5 ? 1.0 : -1.0);
      float baseR = mix(launchR, 1.56 * uModeScale, 1.0 - pow(1.0 - age, 1.55));
      vec3 dir = rotEuler(vec3(cos(th), sin(aSeed * 18.0) * 0.50, sin(th)), aTiltX, aTiltY, aTiltZ);
      p = normalize(dir) * baseR;
      p += curl3(p * 1.7 + aSeed * 3.1, t * 0.38) * (0.045 + 0.21 * age * (0.55 + uTurbulence));
      vHeat = (1.0 - age * 0.65) * (0.68 + 0.32 * sin(age * 9.0 + aSeed * 20.0));
    }

    vec4 mvPos = modelViewMatrix * vec4(p, 1.0);
    float dist = -mvPos.z;
    gl_Position = projectionMatrix * mvPos;

    float xyDist = length(p.xy);
    float rearOcclusion = p.z < 0.08 ? smoothstep(0.16, 0.25, xyDist) : 1.0;

    float coc = clamp(abs(dist - uFocusDist) * uAperture, 0.0, 1.0);
    vCoC = coc;
    vType = aType;
    vShadeKind = aShadeKind;
    vSeed = aSeed;

    float lifeFade = aType > 1.5
      ? smoothstep(0.0, 0.08, lifeT) * (1.0 - smoothstep(0.46, 0.96, lifeT))
      : 1.0;

    // Slight thinning on outward plumes so individual dark/bright/glowy shades are clearly visible!
    float plumeThin = aType > 1.5 ? smoothstep(0.28, 0.32, fract(aSeed * 17.3)) : 1.0;

    float shimmer = 0.78 + 0.22 * sin(t * 2.1 + aSeed * 43.0);
    float depthDim = mix(1.0, 0.42, clamp((dist - 3.6) / 2.6, 0.0, 1.0));

    // Medium-rich sizing per archetype (zero invisible specks, zero giant polka dots!)
    float kindScale = aShadeKind < 0.5 ? 1.18 : aShadeKind < 1.5 ? 1.15 : aShadeKind < 2.5 ? 1.65 : 0.95;
    float sharpSize = aSize * kindScale * uPixelRatio * (3.9 / max(1.0, dist));
    float maxPx = aShadeKind < 2.5 && aShadeKind >= 1.5 ? 8.2 : 6.0;
    gl_PointSize = clamp(sharpSize * (1.0 + coc * 0.65), 1.35, maxPx);

    float energyConserv = 1.0 / (1.0 + coc * 0.65);
    float baseOp = aShadeKind < 0.5 ? 0.76 : aShadeKind < 1.5 ? 0.66 : aShadeKind < 2.5 ? 0.46 : 0.92;
    vAlpha = vis * lifeFade * shimmer * depthDim * baseOp * energyConserv * rearOcclusion * plumeThin;
  }
`;

/**
 * 4 distinct same-color particle shades & glow profiles:
 *   0 = darker low-glow anchor grain (builds cohesive darkness matching ribbons)
 *   1 = medium rich satin grain (fills plush orbital bands)
 *   2 = soft wider glowing orb (radiates lush halo light around rings & plumes)
 *   3 = crisp bright pinpoint ember (breaks HDR threshold for optical bloom!)
 */
export const PARTICLE_FRAG = /* glsl */ `
  uniform vec3 uInk;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  uniform vec3 uAccent;
  uniform float uEnergy;

  varying float vAlpha;
  varying float vHeat;
  varying float vCoC;
  varying float vType;
  varying float vShadeKind;
  varying float vSeed;

  void main() {
    if (vAlpha < 0.008) discard;
    vec2 uv = gl_PointCoord - 0.5;
    float d = length(uv);
    if (d > 0.5) discard;

    float profile;
    vec3 col;

    if (vShadeKind < 0.5) {
      // Archetype 0: Darker, crisper, less glowy anchor grain (deepest shade of mode color)
      profile = exp(-d * d * 20.0);
      col = mix(uInk, uDeep, 0.35 + 0.55 * vHeat);
    } else if (vShadeKind < 1.5) {
      // Archetype 1: Medium rich satin grain (slightly lighter shade, gentle softness)
      profile = exp(-d * d * 15.0);
      col = mix(uDeep, uMid, 0.30 + 0.65 * vHeat);
    } else if (vShadeKind < 2.5) {
      // Archetype 2: Soft glowing halo orb (feathered wide falloff — ZERO flat polka-dot edge!)
      float core = exp(-d * d * 16.0);
      float halo = exp(-d * d * 6.5) * 0.62;
      profile = core * 0.65 + halo;
      col = mix(uMid, uBright, 0.45 + 0.55 * vHeat);
      col += mix(uBright, uHot, 0.35) * (0.45 + 0.35 * uEnergy) * core;
    } else {
      // Archetype 3: Crisp hot incandescent spark (brightest shade, ignites soft HDR bloom!)
      float core = exp(-d * d * 28.0);
      float rim = exp(-d * d * 9.5) * 0.45;
      profile = core + rim;
      col = mix(uBright, uHot, 0.55 + 0.45 * vHeat);
      col += uHot * (1.25 + 0.85 * uEnergy) * core;
    }

    // Subtle accent weaving on polar/inner streams
    float useAcc = vType > 0.5 && vType < 1.5 ? smoothstep(0.45, 0.88, vSeed) * 0.42 : 0.08;
    col = mix(col, uAccent, useAcc * vHeat);

    float a = clamp(profile * vAlpha, 0.0, 0.96);
    if (a < 0.008) discard;
    gl_FragColor = vec4(col * a, a);
  }
`;

export const FIBER_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  attribute float aLineT;
  attribute float aSeed;
  attribute float aUltraOnly;
  varying float vT;
  varying float vSeed;
  varying float vUltraOnly;
  varying float vDepth;
  varying vec3 vObjPos;
  void main() {
    vObjPos = position;
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mvPos;
    vT = aLineT;
    vSeed = aSeed;
    vUltraOnly = aUltraOnly;
    vDepth = -mvPos.z;
  }
`;

export const FIBER_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uBoost;
  uniform float uEnergy;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  uniform vec3 uAccent;
  varying float vT;
  varying float vSeed;
  varying float vUltraOnly;
  varying float vDepth;
  varying vec3 vObjPos;
  void main() {
    float vis = mix(1.0, uBoost, vUltraOnly);
    if (vis < 0.01) discard;
    float xyDist = length(vObjPos.xy);
    float rearOcc = vObjPos.z < 0.08 ? smoothstep(0.16, 0.25, xyDist) : 1.0;
    float pulse = pow(0.5 + 0.5 * sin(vT * 18.849 - uTime * uSpeed * (0.9 + vSeed * 0.8) + vSeed * 25.0), 4.0);
    float fadeEnd = smoothstep(0.0, 0.10, vT) * (1.0 - smoothstep(0.90, 1.0, vT));
    float depthDim = mix(1.0, 0.28, clamp((vDepth - 3.6) / 2.6, 0.0, 1.0));
    vec3 col = mix(uMid, uBright, 0.4 + 0.6 * pulse);
    col = mix(col, uAccent, vUltraOnly * 0.65);
    col += uHot * pulse * (0.95 + 0.45 * uEnergy);
    float a = vis * rearOcc * fadeEnd * depthDim * (0.24 + 0.52 * pulse);
    gl_FragColor = vec4(col * a, a);
  }
`;

/* ═══════════════════════════════════════════════════════════════════════════
   ALPHA-PRESERVING HDR BLOOM & ACES FILMIC COMPOSITE SHADERS
   ═══════════════════════════════════════════════════════════════════════════ */

export const FS_VERT = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = vec4(position.xy, 0.0, 1.0);
  }
`;

export const BRIGHT_FRAG = /* glsl */ `
  uniform sampler2D tInput;
  uniform float uThreshold;
  varying vec2 vUv;
  void main() {
    vec4 s = texture2D(tInput, vUv);
    float luma = dot(s.rgb, vec3(0.2126, 0.7152, 0.0722));
    float knee = max(0.0, luma - uThreshold) / max(0.0001, luma);
    float soft = smoothstep(uThreshold * 0.55, uThreshold * 1.45, luma);
    vec3 outRgb = s.rgb * clamp(knee * 0.92 + soft * 0.52, 0.0, 1.8);
    float outA = s.a * clamp(soft * 0.85, 0.0, 1.0);
    gl_FragColor = vec4(outRgb, outA);
  }
`;

export const BLUR_FRAG = /* glsl */ `
  uniform sampler2D tInput;
  uniform vec2 uDir;
  varying vec2 vUv;
  void main() {
    vec4 sum = texture2D(tInput, vUv) * 0.227027;
    sum += texture2D(tInput, vUv + uDir * 1.384615) * 0.316216;
    sum += texture2D(tInput, vUv - uDir * 1.384615) * 0.316216;
    sum += texture2D(tInput, vUv + uDir * 3.230769) * 0.070270;
    sum += texture2D(tInput, vUv - uDir * 3.230769) * 0.070270;
    gl_FragColor = sum;
  }
`;

export const COMPOSITE_FRAG = /* glsl */ `
  uniform sampler2D tScene;
  uniform sampler2D tBloomTight;
  uniform sampler2D tBloomWide;
  uniform float uBloomStrength;
  varying vec2 vUv;

  vec3 acesFilm(vec3 x) {
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
  }

  void main() {
    vec2 centered = vUv * 2.0 - 1.0;
    float r = length(centered);

    vec2 caDir = centered * smoothstep(0.30, 0.94, r) * 0.0020;
    vec4 sc = texture2D(tScene, vUv);
    float sR = texture2D(tScene, vUv + caDir).r;
    float sB = texture2D(tScene, vUv - caDir).b;
    vec3 sceneRgb = vec3(mix(sc.r, sR, 0.52), sc.g, mix(sc.b, sB, 0.52));

    vec4 bTight = texture2D(tBloomTight, vUv);
    vec4 bWide = texture2D(tBloomWide, vUv);

    // Rich outward colored glow around ribbons & sparks (zero black box!)
    vec3 premulRgb = sceneRgb + (bTight.rgb * 0.62 + bWide.rgb * 0.38) * uBloomStrength;
    float alpha = clamp(sc.a + (bTight.a * 0.28 + bWide.a * 0.16) * uBloomStrength, 0.0, 1.0);

    vec3 straight = premulRgb / max(alpha, 0.0008);
    vec3 mapped = acesFilm(straight * 0.60);
    float luma = dot(mapped, vec3(0.2126, 0.7152, 0.0722));
    mapped = clamp(mix(vec3(luma), mapped, 1.40), 0.0, 1.0);
    vec3 srgb = pow(mapped, vec3(1.0 / 2.2));

    float dither = (fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5) / 255.0;
    srgb = clamp(srgb + dither, 0.0, 1.0);

    float edgeMask = 1.0 - smoothstep(0.76, 0.99, r);
    alpha *= edgeMask;

    gl_FragColor = vec4(srgb * alpha, alpha);
  }
`;
