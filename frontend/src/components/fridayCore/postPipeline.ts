import * as THREE from 'three';
import { BLUR_FRAG, BRIGHT_FRAG, COMPOSITE_FRAG, FS_VERT } from './shaders';

/**
 * Custom alpha-preserving HDR dual-scale separable bloom + ACES Filmic composer.
 * Standard Three.js UnrealBloomPass overwrites alpha to 1.0 (black box on porcelain white).
 * This pipeline preserves premultiplied RGBA end-to-end with zero dark box or square clip.
 */
export class AlphaBloomPipeline {
  private readonly hdrRT: THREE.WebGLRenderTarget;
  private readonly brightRT: THREE.WebGLRenderTarget;
  private readonly blurH1: THREE.WebGLRenderTarget;
  private readonly blurV1: THREE.WebGLRenderTarget;
  private readonly blurH2: THREE.WebGLRenderTarget;
  private readonly blurV2: THREE.WebGLRenderTarget;

  private readonly quadGeo: THREE.PlaneGeometry;
  private readonly fsCam: THREE.OrthographicCamera;
  private readonly fsScene: THREE.Scene;
  private readonly fsMesh: THREE.Mesh;

  private readonly brightMat: THREE.ShaderMaterial;
  private readonly blurMat: THREE.ShaderMaterial;
  private readonly compMat: THREE.ShaderMaterial;

  private readonly w: number;
  private readonly h: number;

  constructor(renderer: THREE.WebGLRenderer, width: number, height: number, dpr: number) {
    this.w = Math.max(2, Math.floor(width * dpr));
    this.h = Math.max(2, Math.floor(height * dpr));

    const canHalfFloat =
      renderer.capabilities.isWebGL2 &&
      (renderer.extensions.has('EXT_color_buffer_float') ||
        renderer.extensions.has('EXT_color_buffer_half_float'));
    const rtType = canHalfFloat ? THREE.HalfFloatType : THREE.UnsignedByteType;

    const mkRT = (rw: number, rh: number) =>
      new THREE.WebGLRenderTarget(Math.max(2, rw), Math.max(2, rh), {
        type: rtType,
        format: THREE.RGBAFormat,
        minFilter: THREE.LinearFilter,
        magFilter: THREE.LinearFilter,
        depthBuffer: true,
        stencilBuffer: false,
      });

    this.hdrRT = mkRT(this.w, this.h);
    this.brightRT = mkRT(this.w >> 1, this.h >> 1);
    this.blurH1 = mkRT(this.w >> 1, this.h >> 1);
    this.blurV1 = mkRT(this.w >> 1, this.h >> 1);
    this.blurH2 = mkRT(this.w >> 2, this.h >> 2);
    this.blurV2 = mkRT(this.w >> 2, this.h >> 2);

    this.quadGeo = new THREE.PlaneGeometry(2, 2);
    this.fsCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    this.fsScene = new THREE.Scene();

    this.brightMat = new THREE.ShaderMaterial({
      vertexShader: FS_VERT,
      fragmentShader: BRIGHT_FRAG,
      depthTest: false,
      depthWrite: false,
      uniforms: {
        tInput: { value: null },
        uThreshold: { value: canHalfFloat ? 0.68 : 0.56 },
      },
    });
    this.blurMat = new THREE.ShaderMaterial({
      vertexShader: FS_VERT,
      fragmentShader: BLUR_FRAG,
      depthTest: false,
      depthWrite: false,
      uniforms: {
        tInput: { value: null },
        uDir: { value: new THREE.Vector2(1, 0) },
      },
    });
    this.compMat = new THREE.ShaderMaterial({
      vertexShader: FS_VERT,
      fragmentShader: COMPOSITE_FRAG,
      depthTest: false,
      depthWrite: false,
      uniforms: {
        tScene: { value: this.hdrRT.texture },
        tBloomTight: { value: this.blurV1.texture },
        tBloomWide: { value: this.blurV2.texture },
        uBloomStrength: { value: 0.75 },
      },
    });

    this.fsMesh = new THREE.Mesh(this.quadGeo, this.brightMat);
    this.fsScene.add(this.fsMesh);
  }

  render(
    renderer: THREE.WebGLRenderer,
    scene: THREE.Scene,
    camera: THREE.Camera,
    bloomStrength: number
  ) {
    // 1. Render transparent linear HDR scene into hdrRT
    renderer.setRenderTarget(this.hdrRT);
    renderer.setClearColor(0x000000, 0);
    renderer.clear(true, true, false);
    renderer.render(scene, camera);

    // 2. Extract HDR highlights strictly where alpha > 0
    this.fsMesh.material = this.brightMat;
    this.brightMat.uniforms.tInput.value = this.hdrRT.texture;
    renderer.setRenderTarget(this.brightRT);
    renderer.clear(true, false, false);
    renderer.render(this.fsScene, this.fsCam);

    // 3. Tight half-res separable Gaussian blur
    this.fsMesh.material = this.blurMat;
    const hw = Math.max(2, this.w >> 1);
    const hh = Math.max(2, this.h >> 1);
    this.blurMat.uniforms.tInput.value = this.brightRT.texture;
    this.blurMat.uniforms.uDir.value.set(1.25 / hw, 0);
    renderer.setRenderTarget(this.blurH1);
    renderer.clear(true, false, false);
    renderer.render(this.fsScene, this.fsCam);

    this.blurMat.uniforms.tInput.value = this.blurH1.texture;
    this.blurMat.uniforms.uDir.value.set(0, 1.25 / hh);
    renderer.setRenderTarget(this.blurV1);
    renderer.clear(true, false, false);
    renderer.render(this.fsScene, this.fsCam);

    // 4. Wide quarter-res separable Gaussian blur
    const qw = Math.max(2, this.w >> 2);
    const qh = Math.max(2, this.h >> 2);
    this.blurMat.uniforms.tInput.value = this.blurV1.texture;
    this.blurMat.uniforms.uDir.value.set(2.2 / qw, 0);
    renderer.setRenderTarget(this.blurH2);
    renderer.clear(true, false, false);
    renderer.render(this.fsScene, this.fsCam);

    this.blurMat.uniforms.tInput.value = this.blurH2.texture;
    this.blurMat.uniforms.uDir.value.set(0, 2.2 / qh);
    renderer.setRenderTarget(this.blurV2);
    renderer.clear(true, false, false);
    renderer.render(this.fsScene, this.fsCam);

    // 5. Final alpha-preserving ACES Filmic + subtle optical CA composite to screen
    this.fsMesh.material = this.compMat;
    this.compMat.uniforms.uBloomStrength.value = bloomStrength;
    renderer.setRenderTarget(null);
    renderer.clear(true, false, false);
    renderer.render(this.fsScene, this.fsCam);
  }

  dispose() {
    this.hdrRT.dispose();
    this.brightRT.dispose();
    this.blurH1.dispose();
    this.blurV1.dispose();
    this.blurH2.dispose();
    this.blurV2.dispose();
    this.quadGeo.dispose();
    this.brightMat.dispose();
    this.blurMat.dispose();
    this.compMat.dispose();
  }
}
