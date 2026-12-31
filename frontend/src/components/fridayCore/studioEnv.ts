import * as THREE from 'three';

/**
 * Generates a procedural HDR Studio Softbox Environment map via PMREMGenerator.
 * Gives the outer crystal glass shell and machined micro-bezels genuine curved
 * Apple / Leica / Octane softbox reflections with zero external HDR downloads.
 */
export function buildStudioEnvironment(renderer: THREE.WebGLRenderer): THREE.Texture {
  const envScene = new THREE.Scene();
  envScene.background = new THREE.Color('#090b10');

  const panelGeo = new THREE.PlaneGeometry(1, 1);

  const addSoftbox = (
    pos: [number, number, number],
    lookAt: [number, number, number],
    scale: [number, number],
    color: string,
    intensity: number
  ) => {
    const mat = new THREE.MeshBasicMaterial({
      color: new THREE.Color(color).multiplyScalar(intensity),
      side: THREE.DoubleSide,
    });
    const m = new THREE.Mesh(panelGeo, mat);
    m.position.set(pos[0], pos[1], pos[2]);
    m.scale.set(scale[0], scale[1], 1);
    m.lookAt(lookAt[0], lookAt[1], lookAt[2]);
    envScene.add(m);
  };

  // Large curved overhead key softbox (gives iconic glossy upper lens arc!)
  addSoftbox([0.6, 5.2, 3.2], [0, 0, 0], [8.5, 3.2], '#fff7eb', 5.2);
  // Crisp narrow left rim strip (razor metallic bevel highlight!)
  addSoftbox([-6.0, 1.4, 2.4], [0, 0, 0], [1.4, 7.5], '#dbeafe', 4.4);
  // Warm right accent kicker
  addSoftbox([6.2, -0.8, 1.8], [0, 0, 0], [1.8, 6.2], '#fde68a', 3.6);
  // Back crown halo bar
  addSoftbox([0.0, 3.4, -5.8], [0, 0, 0], [10.0, 1.2], '#f8fafc', 3.2);
  // Subtle bright porcelain studio floor bounce underneath the floating sphere
  addSoftbox([0.0, -5.0, 1.0], [0, 0, 0], [12.0, 12.0], '#e8e5de', 1.4);

  const pmrem = new THREE.PMREMGenerator(renderer);
  pmrem.compileEquirectangularShader();
  const rt = pmrem.fromScene(envScene, 0.035);

  envScene.traverse((obj) => {
    if (obj instanceof THREE.Mesh) {
      if (Array.isArray(obj.material)) obj.material.forEach((mm) => mm.dispose());
      else obj.material.dispose();
    }
  });
  panelGeo.dispose();
  pmrem.dispose();

  return rt.texture;
}
