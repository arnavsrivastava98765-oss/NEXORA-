/* ═══════════════════════════════════════════════════════════════════════════
   FRIDAY CINEMA ENGINE — TRUE HDR ADDITIVE + PHYSICAL OPTICAL SHADERS
   Designed for the seamless smoked-slate -> porcelain studio cyclorama so
   glowing energy, glass softboxes, velocity-stretched motion-blur streaks,
   and floor caustics behave like real physical light!
   ═══════════════════════════════════════════════════════════════════════════ */

export const CINEMA_CORE_VERT = /* glsl */ `
  varying vec2 vUv;
  varying vec3 vRayDir;
  varying vec3 vCamPos;
  void main() {
    vUv = uv;
    vec4 wp = modelMatrix * vec4(position, 1.0);
    vCamPos = cameraPosition;
    vRayDir = normalize(wp.xyz - cameraPosition);
    gl_Position = projectionMatrix * viewMatrix * wp;
  }
`;

/**
 * Blazing HDR raymarched plasma shell trapped inside the optical crystal sphere.
 * Features deep glossy obsidian singularity, razor incandescent photon ring,
 * Doppler-like asymmetric brightness, and cursor/voice reactivity.
 */
export const CINEMA_CORE_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform float uAudio;
  uniform float uSteps;
  uniform float uModeSpeed;
  uniform float uModeScale;
  uniform vec2 uPointer;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  varying vec2 vUv;
  varying vec3 vRayDir;
  varying vec3 vCamPos;

  float gyroid(vec3 p) {
    return dot(sin(p), cos(p.yzx));
  }

  float plasmaTurb(vec3 p, float t) {
    float v = 0.0;
    float a = 0.52;
    vec3 q = p;
    for (int i = 0; i < 4; i++) {
      float g = abs(gyroid(q + vec3(t * 0.28, -t * 0.22, t * 0.16)));
      v += a * (1.0 - smoothstep(0.0, 1.28, g));
      q = q * 2.12 + vec3(1.8, -2.3, 1.2);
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

    float pulse = 1.0 + uAudio * 0.09 + sin(uTime * 1.45) * 0.015;
    float outerR = 0.72 * uModeScale * pulse;
    float innerR = 0.215 * (1.0 - uEnergy * 0.08 + uAudio * 0.06);

    float b = dot(ro, rd);
    float c = dot(ro, ro) - outerR * outerR;
    float h = b * b - c;
    if (h < 0.0) discard;
    float sq = sqrt(h);
    float tStart = max(0.0, -b - sq);
    float tEnd = -b + sq;
    if (tEnd <= tStart) discard;

    float tFlow = uTime * (0.48 + uEnergy * 0.42 + uAudio * 0.6) * uModeSpeed;
    mat3 spin = rotY(tFlow * 0.34 + uPointer.x * 0.55) * rotX(tFlow * 0.16 - uPointer.y * 0.38);

    int maxSteps = int(uSteps);
    float segLen = (tEnd - tStart) / float(maxSteps);
    float jitter = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453);
    float t = tStart + segLen * jitter;

    vec3 accum = vec3(0.0);
    float trans = 1.0;

    float closest = length(ro + rd * max(0.0, -b));
    float wellMask = 1.0 - smoothstep(innerR * 0.74, innerR * 1.14, closest);

    for (int i = 0; i < 24; i++) {
      if (i >= maxSteps || trans < 0.02) break;
      vec3 pos = ro + rd * t;
      float r = length(pos);

      vec3 dirToCore = -pos / max(0.08, r);
      float lensWarp = 0.075 * smoothstep(outerR * 0.9, innerR, r);
      vec3 sp = spin * (pos + dirToCore * lensWarp);

      float shell = exp(-pow((r - outerR * 0.56) / (outerR * 0.25), 2.0));
      float innerBand = exp(-pow((r - innerR * 1.52) / 0.115, 2.0));
      float edgeSoft = smoothstep(outerR, outerR * 0.38, r);
      float eq = exp(-pow(sp.y / (0.24 * uModeScale), 2.0));

      float turb = plasmaTurb(sp * (4.3 / max(0.75, uModeScale)), tFlow);
      float fil = pow(clamp(turb, 0.0, 1.0), 2.25);

      float doppler = 0.85 + 0.32 * smoothstep(-0.5, 0.5, -pos.x);
      float dens = (shell * (0.22 + 1.12 * fil) + innerBand * (0.48 + 0.95 * fil) + eq * fil * 0.52) * edgeSoft * doppler;
      dens *= smoothstep(innerR * 0.76, innerR * 1.22, r);

      if (dens > 0.006) {
        float stepA = 1.0 - exp(-dens * segLen * (3.2 + 0.8 * uEnergy + uAudio * 0.9));
        float heat = clamp(fil * 1.15 + innerBand * 0.48 + uEnergy * 0.16 + uAudio * 0.25, 0.0, 1.0);

        vec3 col = mix(uDeep, uMid, smoothstep(0.05, 0.50, heat));
        col = mix(col, uBright, smoothstep(0.45, 0.84, heat));
        vec3 emit = uHot * pow(heat, 3.6) * (1.28 + 0.55 * uEnergy + 0.85 * uAudio);
        accum += trans * stepA * (col * 1.05 + emit);
        trans *= (1.0 - stepA * 0.84);
      }
      t += segLen;
    }

    // Razor-deep glossy obsidian singularity core framed by a crisp blazing photon ring (zero white blowout!)
    vec3 wellCol = vec3(0.004, 0.005, 0.010);
    float photonRing = exp(-pow((closest - innerR * 1.05) / 0.009, 2.0));
    float photonHalo = exp(-pow((closest - innerR * 1.12) / 0.048, 2.0));
    float outerLensRing = exp(-pow((closest - outerR * 0.92) / 0.018, 2.0)) * 0.36;

    accum = mix(accum, wellCol, wellMask * 0.99);
    accum += mix(uBright, uHot, 0.58) * (photonRing * (2.05 + 0.65 * uEnergy + uAudio * 0.9) + photonHalo * 0.42);
    accum += mix(uMid, uBright, 0.5) * outerLensRing;

    float alpha = clamp(max(1.0 - trans, wellMask * 0.99) + photonRing * 0.92 + photonHalo * 0.38 + outerLensRing * 0.42, 0.0, 1.0);
    float quadFade = smoothstep(outerR * 1.02, outerR * 0.78, closest);
    accum *= quadFade;
    alpha *= quadFade;

    gl_FragColor = vec4(accum, alpha);
  }
`;

/**
 * Physical crystal lens rim sheen (Schlick Fresnel + subtle spectral edge dispersion)
 * Wraps the glowing core in Leica/Vision-Pro glass without breaking alpha transparency.
 */
export const GLASS_RIM_VERT = /* glsl */ `
  varying vec3 vNormal;
  varying vec3 vViewPos;
  void main() {
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    vViewPos = -mvPos.xyz;
    vNormal = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * mvPos;
  }
`;

export const GLASS_RIM_FRAG = /* glsl */ `
  uniform vec3 uBright;
  uniform vec3 uHot;
  uniform vec2 uPointer;
  varying vec3 vNormal;
  varying vec3 vViewPos;

  void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);
    float fresnel = pow(1.0 - ndv, 3.2);

    // Sculpted overhead studio key + left cool rim reflection
    vec3 keyDir = normalize(vec3(0.35 + uPointer.x * 0.25, 0.85, 0.55));
    vec3 rimDir = normalize(vec3(-0.78, 0.35, 0.42));
    float specKey = pow(max(0.0, dot(reflect(-keyDir, N), V)), 48.0);
    float specRim = pow(max(0.0, dot(reflect(-rimDir, N), V)), 22.0);

    vec3 glassCol = mix(uBright, uHot, 0.55) * fresnel * 1.35;
    glassCol += vec3(1.0, 0.98, 0.94) * (specKey * 2.4 + specRim * 0.85);
    // Subtle prismatic glass dispersion right at the extreme grazing lip
    float disp = pow(1.0 - ndv, 5.5) * 0.38;
    glassCol += vec3(0.95, 0.72, 1.0) * disp * 0.65;

    float alpha = clamp(fresnel * 0.56 + specKey * 0.85 + specRim * 0.35, 0.0, 0.92);
    gl_FragColor = vec4(glassCol * alpha, alpha);
  }
`;

/**
 * Velocity-stretched motion-blur spark streaks (Doctor Strange / Interstellar style!).
 * Computes real orbital + curl-noise positions at (t) for head and (t - trailDt) for tail,
 * plus bends smoothly toward the user's cursor like a live magnetic gravity well!
 */
export const STREAK_VERT = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uEnergy;
  uniform float uAudio;
  uniform float uModeScale;
  uniform float uStreakCut;
  uniform vec2 uPointer;

  attribute float aSeed;
  attribute float aAngle;
  attribute float aTiltX;
  attribute float aTiltY;
  attribute float aTiltZ;
  attribute float aRadius;
  attribute float aSpeed;
  attribute float aLife;
  attribute float aEnd;   // 0.0 = tail (dim/cool), 1.0 = head (blazing HDR!)
  attribute float aKind;  // 0 = tight orbital arc streak, 1 = outward flying comet spark

  varying float vEnd;
  varying float vAlpha;
  varying float vHeat;
  varying float vKind;

  vec3 curl3(vec3 p, float t) {
    return vec3(
      sin(p.y * 2.6 + t) - cos(p.z * 2.6 - t * 0.8),
      sin(p.z * 2.6 + t * 0.9) - cos(p.x * 2.6 + t * 0.7),
      sin(p.x * 2.6 - t * 0.85) - cos(p.y * 2.6 + t * 0.65)
    );
  }

  vec3 rotEuler(vec3 p, float rx, float ry, float rz) {
    float cx = cos(rx), sx = sin(rx);
    float cy = cos(ry), sy = sin(ry);
    float cz = cos(rz), sz = sin(rz);
    p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);
    p = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
    return vec3(p.x * cz - p.y * sz, p.x * sz + p.y * cz, p.z);
  }

  vec3 evalPos(float tEval, out float heatOut, out float lifeFadeOut) {
    vec3 p;
    if (aKind < 0.5) {
      float th = aAngle + tEval * aSpeed * (0.62 + 0.35 * uEnergy + 0.45 * uAudio);
      float r = (aRadius + sin(th * 3.0 + aSeed * 15.0) * 0.032) * uModeScale;
      vec3 local = vec3(cos(th) * r, sin(th * 2.0 + aSeed * 11.0) * 0.06, sin(th) * r);
      p = rotEuler(local, aTiltX + tEval * 0.05, aTiltY + tEval * 0.08, aTiltZ);
      p += curl3(p * 1.5, tEval * 0.42) * 0.035;
      heatOut = 0.45 + 0.55 * pow(0.5 + 0.5 * sin(th * 2.0 - tEval * 1.8 + aSeed * 12.0), 2.2);
      lifeFadeOut = 1.0;
    } else {
      float age = fract((tEval * 0.20 * (0.7 + 0.35 * abs(aSpeed))) / max(0.45, aLife) + aSeed);
      float r = mix(aRadius * 0.72 * uModeScale, 1.58 * uModeScale, 1.0 - pow(1.0 - age, 1.6));
      float th = aAngle + age * (3.1 + abs(aSpeed) * 1.2) * (aSeed > 0.5 ? 1.0 : -1.0);
      vec3 dir = rotEuler(vec3(cos(th), sin(aSeed * 21.0) * 0.44, sin(th)), aTiltX, aTiltY, aTiltZ);
      p = normalize(dir) * r;
      p += curl3(p * 1.6 + aSeed * 2.9, tEval * 0.4) * (0.04 + 0.22 * age);
      heatOut = (1.0 - age * 0.65);
      lifeFadeOut = smoothstep(0.0, 0.08, age) * (1.0 - smoothstep(0.52, 0.98, age));
    }

    // Live magnetic cursor gravity pulls nearby streaks gently toward pointer!
    vec3 cursorWorld = vec3(uPointer.x * 1.35, uPointer.y * 1.05, 0.25);
    vec3 toCur = cursorWorld - p;
    float dCur = length(toCur);
    float pull = exp(-dCur * dCur * 1.45) * 0.14;
    p += toCur * pull;
    return p;
  }

  void main() {
    float vis = smoothstep(uStreakCut + 0.04, uStreakCut - 0.01, aSeed);
    if (vis < 0.01) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      vAlpha = 0.0;
      return;
    }

    float tBase = uTime * uSpeed;
    // Motion-blur trail length scales smoothly with speed & energy (longer roaring streaks in Ultra!)
    float trailDt = (0.065 + 0.045 * uEnergy + 0.055 * uAudio) * (0.7 + 0.6 * fract(aSeed * 7.13));
    float tEval = tBase - (1.0 - aEnd) * trailDt;

    float heat;
    float lifeFade;
    vec3 p = evalPos(tEval, heat, lifeFade);

    vec4 mvPos = modelViewMatrix * vec4(p, 1.0);
    gl_Position = projectionMatrix * mvPos;

    float xyDist = length(p.xy);
    float rearOcc = p.z < 0.05 ? smoothstep(0.18, 0.25, xyDist) : 1.0;
    float depthDim = mix(1.0, 0.36, clamp((-mvPos.z - 3.4) / 2.6, 0.0, 1.0));

    vEnd = aEnd;
    vHeat = heat;
    vKind = aKind;
    vAlpha = vis * lifeFade * rearOcc * depthDim * mix(0.0, 0.92, pow(aEnd, 1.35));
  }
`;

export const STREAK_FRAG = /* glsl */ `
  uniform float uEnergy;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  varying float vEnd;
  varying float vAlpha;
  varying float vHeat;
  varying float vKind;

  void main() {
    if (vAlpha < 0.008) discard;
    vec3 col = mix(uDeep, uMid, smoothstep(0.0, 0.48, vEnd * 0.8 + vHeat * 0.25));
    col = mix(col, uBright, smoothstep(0.35, 0.85, vEnd));
    col += uHot * pow(vEnd, 3.0) * (1.45 + 0.85 * uEnergy + vKind * 0.45);
    gl_FragColor = vec4(col * vAlpha, vAlpha);
  }
`;

/**
 * Medium-weight feathered additive plasma ribbons (darker outer edge -> glowing inner spine).
 */
export const PLASMA_RIBBON_VERT = /* glsl */ `
  attribute float aU;
  attribute float aV;
  attribute float aBandSeed;
  attribute float aInnerShade;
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

export const PLASMA_RIBBON_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform float uBoost;
  uniform float uEnergy;
  uniform float uAudio;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  uniform vec3 uHot;
  varying float vU;
  varying float vV;
  varying float vSeed;
  varying float vInner;
  varying float vUltraOnly;
  varying float vDepth;
  varying vec3 vObjPos;

  float hash21(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float vnoise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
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
    float rearOcc = vObjPos.z < 0.06 ? smoothstep(0.18, 0.25, length(vObjPos.xy)) : 1.0;

    float across = sin(vV * 3.14159265);
    float body = pow(clamp(across, 0.0, 1.0), 1.6);
    float spine = pow(clamp(across, 0.0, 1.0), 4.5);
    float endFade = smoothstep(0.0, 0.14, vU) * (1.0 - smoothstep(0.86, 1.0, vU));

    float n1 = vnoise(vec2(vU * 16.0 - uTime * uSpeed * (0.7 + vSeed * 0.4), vV * 3.5 + vSeed * 9.0));
    float n2 = vnoise(vec2(vU * 34.0 + uTime * uSpeed * 0.45, vV * 5.0 - vSeed * 5.0));
    float tex = 0.55 + 0.45 * (n1 * 0.65 + n2 * 0.35);

    float p1 = 0.5 + 0.5 * sin(vU * 12.5663 - uTime * uSpeed * (0.85 + vSeed * 0.6) + vSeed * 18.0);
    float pulse = pow(p1, 2.4);
    float depthDim = mix(1.0, 0.32, clamp((vDepth - 3.5) / 2.6, 0.0, 1.0));

    vec3 col = mix(uDeep, uMid, 0.4 + 0.6 * vInner);
    col = mix(col, uBright, clamp(spine * 0.72 + pulse * 0.38, 0.0, 1.0));
    col += uHot * spine * pow(pulse, 1.6) * (1.85 + 0.9 * uEnergy + uAudio * 0.8);

    float a = vis * endFade * rearOcc * depthDim * body * tex * (0.28 + 0.62 * pulse + 0.16 * vInner);
    gl_FragColor = vec4(col * a, a);
  }
`;

/**
 * Animated caustic light bounce pool cast onto the studio surface below the floating orb!
 */
export const CAUSTIC_VERT = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

export const CAUSTIC_FRAG = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform vec3 uDeep;
  uniform vec3 uMid;
  uniform vec3 uBright;
  varying vec2 vUv;

  float causticWave(vec2 p, float t) {
    float v = 0.0;
    v += sin(p.x * 8.0 + t * 1.1) * cos(p.y * 8.0 - t * 0.8);
    v += sin((p.x + p.y) * 6.5 - t * 1.3) * 0.6;
    v += cos(length(p) * 14.0 - t * 1.8) * 0.75;
    return smoothstep(0.25, 1.45, abs(v));
  }

  void main() {
    vec2 p = vUv * 2.0 - 1.0;
    float r = length(p);
    if (r > 1.0) discard;
    float radial = exp(-r * r * 3.8);
    float ring = exp(-pow((r - 0.38) / 0.18, 2.0)) * 0.65;
    float c = causticWave(p * 1.15, uTime);
    vec3 col = mix(uDeep, uMid, smoothstep(0.0, 0.7, radial + ring * 0.35));
    col = mix(col, uBright, c * (0.55 + 0.25 * uEnergy));
    float a = clamp((radial * 0.32 + ring * c * 0.28) * (1.0 - smoothstep(0.58, 0.98, r)), 0.0, 0.48);
    gl_FragColor = vec4(col * a, a);
  }
`;
