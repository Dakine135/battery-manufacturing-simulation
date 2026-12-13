// Shared Three.js plumbing for the 3D pages: renderer + camera + orbit controls, HTML labels, a seeded RNG.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/OrbitControls.js';

export function makeStage(el, { pos = [0, 80, 240], target = [0, 0, 0], fov = 40, bg = 0x0c0e12 } = {}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true }); // keep the last frame so printing captures it
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  el.appendChild(renderer.domElement);
  const scene = new THREE.Scene(); scene.background = new THREE.Color(bg);
  const camera = new THREE.PerspectiveCamera(fov, 1, 0.5, 20000); camera.position.set(...pos);
  const controls = new OrbitControls(camera, renderer.domElement); controls.enableDamping = true; controls.target.set(...target);
  scene.add(new THREE.HemisphereLight(0xdde6ff, 0x1a1c20, 1.7));
  const key = new THREE.DirectionalLight(0xffffff, 2.4); key.position.set(80, 160, 120); scene.add(key);
  const rim = new THREE.DirectionalLight(0x8fb1ff, 0.8); rim.position.set(-120, -40, -100); scene.add(rim);
  const resize = () => { const w = el.clientWidth, h = el.clientHeight; renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix() };
  new ResizeObserver(resize).observe(el); resize();
  const subs = []; const clock = new THREE.Clock();
  // Pause rendering when the canvas is off screen.
  let visible = true; new IntersectionObserver(e => { visible = e[0].isIntersecting }).observe(el);
  renderer.setAnimationLoop(() => {
    const dt = Math.min(clock.getDelta(), 0.1); if (!visible) return;
    controls.update(); subs.forEach(fn => fn(dt)); renderer.render(scene, camera);
  });
  return { renderer, scene, camera, controls, onFrame: fn => subs.push(fn), key };
}

// HTML labels that follow 3-D points. items: [[text, [x,y,z]], ...]
export function labelLayer(layer, camera, el) {
  let items = []; const v = new THREE.Vector3();
  return {
    set(list) { layer.innerHTML = ''; items = list.map(([t, p, cls]) => { const d = document.createElement('div'); d.className = 'lab3d ' + (cls || ''); d.textContent = t; layer.appendChild(d); return { d, p: new THREE.Vector3(...p) } }) },
    update() {
      const w = el.clientWidth, h = el.clientHeight;
      items.forEach(({ d, p }) => { v.copy(p).project(camera); const off = v.z > 1; d.style.display = off ? 'none' : ''; d.style.transform = `translate(-50%,-50%) translate(${(v.x + 1) / 2 * w}px,${(1 - v.y) / 2 * h}px)` });
    },
  };
}

export function rng(seed) { // mulberry32
  let a = seed >>> 0;
  return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296 };
}
export const hex = c => new THREE.Color(c);
