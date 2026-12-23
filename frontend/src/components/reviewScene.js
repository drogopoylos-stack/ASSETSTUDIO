import * as T from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

// A single camera and scissor boundary keep both sides of the comparison aligned.
export function mountReview(host, src, previous, report, thumbnail) {
  const renderer = new T.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(2, devicePixelRatio));
  renderer.toneMapping = T.ACESFilmicToneMapping;
  host.appendChild(renderer.domElement);
  const scene = new T.Scene(),
    camera = new T.PerspectiveCamera(36, 1, 0.01, 100);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.minDistance = 0.5;
  controls.maxDistance = 15;
  const sun = new T.DirectionalLight(0xffeed9, 3);
  sun.position.set(3, 5, 4);
  const rim = new T.DirectionalLight(0xc0dbff, 3);
  rim.position.set(-4, 3, -3);
  scene.add(sun, rim, new T.HemisphereLight(0xf6faff, 0x9396ae, 2));
  const wire = new T.MeshBasicMaterial({
    wireframe: true,
    color: 0xa3adbc,
    transparent: true,
    opacity: 0.48,
  });
  const clay = new T.MeshStandardMaterial({
    color: 0x434956,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  });
  const grid = new T.GridHelper(16, 40, 0x596171, 0x353942);
  grid.position.y = -1.05;
  scene.add(grid);
  let live = true,
    cut = 0,
    model,
    old,
    mixer,
    frame;
  const reset = () => {
    camera.position
      .set(2, 1.1, 3.8)
      .multiplyScalar(Math.max(1, 1 / camera.aspect));
    controls.target.set(0, 0, 0);
    controls.update();
  };
  function draw() {
    if (!live || !model) return;
    const w = host.clientWidth,
      h = host.clientHeight;
    renderer.setScissorTest(false);
    model.visible = true;
    if (old) old.visible = false;
    scene.overrideMaterial = null;
    renderer.render(scene, camera);
    if (cut) {
      renderer.setScissorTest(true);
      renderer.setScissor(0, 0, (w * cut) / 100, h);
      if (old) {
        model.visible = false;
        old.visible = true;
      } else {
        scene.overrideMaterial = clay;
        grid.visible = false;
        renderer.render(scene, camera);
        renderer.autoClear = false;
        scene.overrideMaterial = wire;
      }
      renderer.render(scene, camera);
      renderer.autoClear = true;
      grid.visible = true;
    }
  }
  function resize() {
    const w = host.clientWidth,
      h = host.clientHeight;
    if (!w || !h) return;
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h);
    draw();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(host);
  resize();
  reset();
  controls.addEventListener("change", draw);
  function dispose(obj) {
    obj?.traverse((o) => {
      o.geometry?.dispose();
      for (const m of [].concat(o.material || [])) {
        Object.values(m).forEach((t) => {
          if (t?.isTexture) t.dispose();
        });
        m.dispose();
      }
    });
  }
  async function load(url, prior) {
    const manager = new T.LoadingManager();
    manager.setURLModifier((u) => {
      if (u === url || u.startsWith("blob:") || u.startsWith("data:")) return u;
      throw Error("External resource");
    });
    const gltf = await new GLTFLoader(manager).loadAsync(url);
    const group = gltf.scene;
    if (!live) {
      dispose(group);
      return;
    }
    const box = new T.Box3().setFromObject(group);
    const size = box.getSize(new T.Vector3());
    if (!size.length()) {
      dispose(group);
      throw Error("Empty model");
    }
    const scale = 2 / Math.max(...size.toArray());
    group.position.sub(box.getCenter(new T.Vector3())).multiplyScalar(scale);
    group.scale.multiplyScalar(scale);
    scene.add(group);
    if (prior) {
      old = group;
      draw();
      return;
    }
    model = group;
    let tris = 0,
      meshes = 0;
    group.traverse((o) => {
      if (o.isMesh) {
        meshes++;
        tris += (o.geometry.index || o.geometry.attributes.position).count / 3;
      }
    });
    report(Math.round(tris).toLocaleString() + " tris · " + meshes + " meshes");
    const saved = cut;
    cut = 0;
    draw();
    cut = saved;
    const c = document.createElement("canvas");
    c.width = 240;
    c.height = 144;
    c.getContext("2d").drawImage(renderer.domElement, 0, 0, 240, 144);
    thumbnail(c.toDataURL("image/webp", 0.8));
    if (gltf.animations.length) {
      mixer = new T.AnimationMixer(model);
      mixer.clipAction(gltf.animations[0]).play();
      const clock = new T.Clock();
      function tick() {
        mixer.update(clock.getDelta());
        draw();
        frame = requestAnimationFrame(tick);
      }
      tick();
    }
    draw();
  }
  Promise.all([load(src, false), previous && load(previous, true)]).catch(
    () => {
      if (live) report("Preview unavailable");
    },
  );
  function locate(x, y) {
    if (!model) return "";
    const ray = new T.Raycaster();
    ray.setFromCamera({ x: 2 * x - 1, y: 1 - 2 * y }, camera);
    const hit = ray.intersectObject(model, true)[0];
    if (!hit) return "";
    const xyz = hit.object
      .worldToLocal(hit.point.clone())
      .toArray()
      .map((n) => n.toFixed(3));
    return (
      (hit.object.name || "mesh") + " at local XYZ (" + xyz.join(", ") + ")"
    );
  }
  return {
    reset,
    locate,
    split(v) {
      cut = v;
      draw();
    },
    destroy() {
      live = false;
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      mixer?.stopAllAction();
      dispose(scene);
      wire.dispose();
      clay.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
