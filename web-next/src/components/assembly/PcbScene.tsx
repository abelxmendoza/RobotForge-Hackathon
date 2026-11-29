'use client';

import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js';
import { kicadAsset, type KiCadPart, type PcbLayout } from '@/lib/pcbLayout';
import styles from './PcbWorkbench.module.css';

function disposeModel(model: THREE.Object3D) {
  const resources = new Set<THREE.BufferGeometry | THREE.Material | THREE.Texture>();
  model.traverse((node) => {
    if (!(node instanceof THREE.Mesh)) return;
    resources.add(node.geometry);
    for (const material of Array.isArray(node.material) ? node.material : [node.material]) {
      resources.add(material);
      for (const value of Object.values(material)) {
        if (value instanceof THREE.Texture) resources.add(value);
      }
    }
  });
  resources.forEach((resource) => resource.dispose());
}

type SceneState = {
  board: THREE.Mesh;
  parts: THREE.Group;
  hullMaterial: THREE.MeshBasicMaterial;
  load: (path: string) => Promise<THREE.Group>;
  frameBoard: (width: number, depth: number) => void;
  draw: () => void;
};

export default function PcbScene({ layout, catalog, showHulls }: {
  layout: PcbLayout;
  catalog: ReadonlyMap<string, KiCadPart>;
  showHulls: boolean;
}) {
  const host = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<SceneState | null>(null);
  const [error, setError] = useState('');
  const [modelStatus, setModelStatus] = useState('');

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch {
      setError('The 3D preview requires WebGL. Placement editing and export are still available.');
      return;
    }
    let disposed = false;
    const scene = new THREE.Scene();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setClearColor(0x101c2b);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    const pmrem = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    const environment = pmrem.fromScene(room, 0.04);
    room.dispose();
    pmrem.dispose();
    scene.environment = environment.texture;

    const light = new THREE.DirectionalLight(0xffffff, 2);
    light.position.set(0.15, 0.25, 0.1);
    scene.add(light);
    const board = new THREE.Mesh(
      new THREE.BoxGeometry(1, 0.0016, 1),
      new THREE.MeshStandardMaterial({ color: 0x18745e, roughness: 0.68 }),
    );
    board.position.y = -0.0008;
    const parts = new THREE.Group();
    scene.add(board, parts);

    const camera = new THREE.PerspectiveCamera(38, 1, 0.0001, 10);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.minDistance = 0.003;
    controls.maxDistance = 3;
    const draw = () => renderer.render(scene, camera);
    controls.addEventListener('change', draw);
    const frameBoard = (width: number, depth: number) => {
      const span = Math.max(width / Math.min(camera.aspect, 1), depth);
      camera.position.set(span * 0.65, span * 1.1, span * 1.05);
      controls.target.set(0, 0, 0);
      controls.update();
    };
    renderer.domElement.setAttribute('aria-label', '3D circuit board. Drag to orbit and scroll or pinch to zoom.');
    renderer.domElement.setAttribute('role', 'img');
    el.append(renderer.domElement);
    const resize = () => {
      if (!el.clientWidth || !el.clientHeight) return;
      renderer.setSize(el.clientWidth, el.clientHeight);
      camera.aspect = el.clientWidth / el.clientHeight;
      camera.updateProjectionMatrix();
      draw();
    };
    frameBoard(0.1, 0.07);
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(el);

    const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
    const models = new Map<string, Promise<THREE.Group>>();
    const loaded = new Set<THREE.Group>();
    const load = (path: string) => {
      const cached = models.get(path);
      if (cached) return cached;
      const pending = loader.loadAsync(kicadAsset(path)).then(({ scene: model }) => {
        if (disposed) disposeModel(model);
        else loaded.add(model);
        return model;
      }).catch((failure: unknown) => {
        models.delete(path);
        throw failure;
      });
      models.set(path, pending);
      return pending;
    };
    const hullMaterial = new THREE.MeshBasicMaterial({
      color: 0x55e8ff,
      wireframe: true,
      transparent: true,
      opacity: 0.72,
      depthTest: false,
    });
    sceneRef.current = { board, parts, hullMaterial, load, frameBoard, draw };
    return () => {
      disposed = true;
      sceneRef.current = null;
      observer.disconnect();
      controls.dispose();
      loaded.forEach(disposeModel);
      disposeModel(board);
      hullMaterial.dispose();
      environment.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, []);

  useEffect(() => {
    const state = sceneRef.current;
    if (!state) return;
    const width = layout.widthMm / 1000;
    const depth = layout.depthMm / 1000;
    state.board.scale.set(width, 1, depth);
    state.frameBoard(width, depth);
    state.draw();
  }, [layout.widthMm, layout.depthMm]);

  useEffect(() => {
    const state = sceneRef.current;
    if (!state) return;
    let current = true;
    state.parts.clear();
    const tasks: Promise<void>[] = [];
    for (const placement of layout.placements) {
      const part = catalog.get(placement.partId);
      if (!part) continue;
      const group = new THREE.Group();
      group.position.set(placement.xMm / 1000, 0, placement.zMm / 1000);
      // Coordinates follow glTF's Y-up axes. Models are already in metres.
      group.rotation.y = placement.yawDeg * Math.PI / 180;
      state.parts.add(group);
      const visual = state.load(part.web).catch(() => state.load(part.engine));
      tasks.push(visual.then((model) => {
        if (current) {
          group.add(model.clone());
          state.draw();
        }
      }));
      if (showHulls) {
        tasks.push(state.load(part.collision).then((model) => {
          if (!current) return;
          const overlay = model.clone();
          overlay.traverse((node) => {
            if (node instanceof THREE.Mesh) {
              node.material = state.hullMaterial;
              node.renderOrder = 1;
            }
          });
          group.add(overlay);
          state.draw();
        }));
      }
    }
    state.draw();
    setModelStatus(tasks.length ? 'Loading KiCad models…' : '');
    void Promise.allSettled(tasks).then((results) => {
      if (!current) return;
      const failures = results.filter((result) => result.status === 'rejected').length;
      setModelStatus(failures ? `${failures} model or hull download(s) failed. Check your connection and reopen the workbench to retry.` : '');
    });
    return () => { current = false; };
  }, [catalog, layout.placements, showHulls]);

  return (
    <>
      <div ref={host} className={styles.scene} hidden={Boolean(error)} />
      {(error || modelStatus) && <p role="status">{error || modelStatus}</p>}
    </>
  );
}
