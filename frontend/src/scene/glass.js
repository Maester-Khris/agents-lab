// The one-way wall: a slab of fluted glass with the hidden check standing behind it.
// Two passes. The room is drawn to a texture, then the glass bends that texture rib by rib.
import {
  BufferAttribute, BufferGeometry, AdditiveBlending, BackSide, BoxGeometry, Color, DirectionalLight, PointLight, ExtrudeGeometry,
  Group, HalfFloatType, LinearFilter, Mesh, MeshPhysicalMaterial, PerspectiveCamera, PlaneGeometry, PMREMGenerator,
  Points, Scene, ShaderMaterial, Shape, SphereGeometry, SRGBColorSpace, Vector2, Vector3, WebGLRenderer,
  WebGLRenderTarget, ACESFilmicToneMapping,
} from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const GLASS = { w: 9.4, h: 6.2, d: 0.2 };
const FLOOR = -2.05;
const CHECK_Z = -1.9;

const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const ease = (t) => t * t * (3 - 2 * t);

function checkGeometry() {
  // A mitred check mark, drawn as one closed outline.
  const s = new Shape();
  s.moveTo(-1.62, 0.12);
  s.lineTo(-1.05, 0.69);
  s.lineTo(-0.42, 0.06);
  s.lineTo(1.12, 1.6);
  s.lineTo(1.69, 1.03);
  s.lineTo(-0.42, -1.08);
  s.closePath();
  const g = new ExtrudeGeometry(s, { depth: 0.46, bevelEnabled: true, bevelSize: 0.07, bevelThickness: 0.07, bevelSegments: 6 });
  g.translate(0, 0, -0.23);
  return g;
}

const ROOM_VERT = `varying vec3 vP; void main(){ vP = (modelMatrix*vec4(position,1.)).xyz; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`;

// Dark on the agents' side, lit on the verifier's side.
const ROOM_FRAG = `
varying vec3 vP; uniform float uTime; uniform float uLift; uniform vec3 uCam;
void main(){
  vec3 d = normalize(vP - uCam);
  vec3 deep = vec3(.0035,.020,.023), petrol = vec3(.008,.062,.068), sodium = vec3(1.,.30,.035), pale = vec3(1.,.70,.40);
  float back = smoothstep(.25,-.95,d.z);
  vec3 col = mix(deep, petrol, smoothstep(-.6,.8,d.y+.25*d.x));
  vec3 g = normalize(vec3(.20+.05*sin(uTime*.13), .06, -1.) - vec3(uCam.x,uCam.y,uCam.z)*.045);
  float a = max(dot(d,g),0.);
  col += vec3(1.,.13,.012)*pow(a,15.)*.62*back;
  col += vec3(1.,.27,.03)*pow(a,46.)*.62*back;
  col += pale*pow(a,260.)*.4*back;
  vec3 g2 = normalize(vec3(-.95,.30,-.75)); col += vec3(.01,.26,.29)*pow(max(dot(d,g2),0.),4.)*.8;
  vec3 g3 = normalize(vec3(1.1,-.05,-.75)); col += vec3(.62,.05,.05)*pow(max(dot(d,g3),0.),5.)*.6;
  // Looking back at the agents' side: petrol, with a low teal horizon.
  col += vec3(.01,.20,.21)*smoothstep(.0,.9,d.z)*exp(-abs(d.y+.05)*3.2)*(.35+.65*uLift);
  gl_FragColor = vec4(col,1.);
}`;

const FLOOR_FRAG = `
varying vec3 vP; uniform vec3 uCam; uniform float uLift;
void main(){
  float r = length(vP.xz-vec2(0.,${CHECK_Z.toFixed(2)}));
  float lit = exp(-r*.34)*smoothstep(.6,-.7,vP.z);
  vec3 col = vec3(.004,.024,.027) + vec3(1.,.27,.035)*lit*.75 + vec3(1.,.55,.22)*exp(-r*1.1)*smoothstep(.2,-.6,vP.z)*.35;
  float graze = pow(1.-abs(normalize(uCam-vP).y),3.);
  gl_FragColor = vec4(col, mix(.90,.50,graze)*smoothstep(13.,2.5,r));
}`;

const GLASS_VERT = `
varying vec3 vL; varying vec3 vN; varying vec3 vW;
void main(){ vL = position; vN = normal; vec4 w = modelMatrix*vec4(position,1.); vW = w.xyz; gl_Position = projectionMatrix*viewMatrix*w; }`;

const GLASS_FRAG = `
varying vec3 vL; varying vec3 vN; varying vec3 vW;
uniform sampler2D uRoom; uniform mat4 uVP; uniform vec3 uCam; uniform float uPitch; uniform float uTime; uniform float uDim;
vec2 uvOf(vec3 p){ vec4 c = uVP*vec4(p,1.); return c.xy/c.w*.5+.5; }
float hash(vec2 p){ return fract(sin(dot(p,vec2(12.9898,78.233)))*43758.5453); }
void main(){
  vec3 v = normalize(uCam-vW);
  if (abs(vN.z) < .5) { // the polished edge
    float e = pow(abs(vL.z)/${(GLASS.d / 2).toFixed(2)},2.);
    vec3 c = mix(vec3(.20,.62,.58), vec3(.75,1.,.96), e);
    c *= .45+.55*smoothstep(-3.,3.,vL.y);
    gl_FragColor = vec4(c*.62*uDim,1.);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
    return;
  }
  float cell = vL.x/uPitch; float id = floor(cell); float u = fract(cell)-.5;
  float centre = (id+.5)*uPitch;
  float n = hash(gl_FragCoord.xy);
  vec3 col = vec3(0.);
  // each rib is a small cylinder lens: it squeezes and flips a wide slice of the room
  float throwX = 1.55;
  for (int i=0;i<6;i++){
    float j = (float(i)+n)/6.-.5;
    float du = u + j*.09;
    for (int c=0;c<3;c++){
      float k = throwX*(1.+(float(c)-1.)*.045);
      float bend = -du*k - du*du*du*2.6;
      vec3 p = vec3(centre+bend, vL.y + j*.11, vL.z);
      vec2 uv = clamp(uvOf(p), .002, .998);
      col[c] += texture2D(uRoom, uv)[c]/6.;
    }
  }
  float edge = pow(abs(u)*2.,5.);
  col *= mix(1.02,.42,edge);
  float spec = smoothstep(.07,.0,abs(u+.27))*.5 + smoothstep(.03,.0,abs(u-.36))*.25;
  float top = smoothstep(-2.6,3.2,vL.y);
  col += vec3(.30,.75,.74)*spec*top*.085;
  float fres = pow(1.-abs(dot(v,vec3(0.,0.,1.))),3.);
  col = mix(col, vec3(.05,.22,.23), fres*.55);
  col += (n-.5)*.006;
  gl_FragColor = vec4(col*uDim,1.);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}`;

const SPARK_VERT = `
attribute vec4 aSeed; uniform float uTime; uniform float uScale; varying float vA;
void main(){
  float t = uTime*(.16+aSeed.y*.16)+aSeed.x*40.;
  float lane = aSeed.w;
  vec3 p = vec3(lane*1.75, 0., .75);
  p.x += sin(t*1.3+aSeed.x*9.)*(.55+aSeed.z*.9);
  p.y += sin(t*.9+aSeed.z*17.)*1.25 + cos(t*2.1+aSeed.y*11.)*.35;
  p.z += .15+abs(cos(t*1.7+aSeed.y*5.))*.85;
  vA = .45+.55*sin(t*3.+aSeed.x*30.);
  vec4 m = modelViewMatrix*vec4(p,1.);
  gl_Position = projectionMatrix*m; gl_PointSize = uScale*(.5+aSeed.z*.6)/-m.z;
}`;
const SPARK_FRAG = `varying float vA; void main(){ float d = length(gl_PointCoord-.5)*2.; float g = exp(-d*d*5.)*.55+smoothstep(.22,.08,d)*1.4; gl_FragColor = vec4(vec3(.55,1.,.93)*g*(.35+.65*vA)*smoothstep(1.,.7,d),1.); }`;

export function createGlassScene(canvas, { sparks = 20, lanes = 2 } = {}) {
  const renderer = new WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.98;

  const scene = new Scene();
  const camera = new PerspectiveCamera(34, 1, 0.1, 120);
  const pmrem = new PMREMGenerator(renderer);
  const env = pmrem.fromScene(new RoomEnvironment(), 0.03).texture;
  scene.environment = env;
  scene.environmentIntensity = 0.5;

  const roomU = { uTime: { value: 0 }, uLift: { value: 0 }, uCam: { value: camera.position } };
  const room = new Mesh(new SphereGeometry(50, 48, 32), new ShaderMaterial({ vertexShader: ROOM_VERT, fragmentShader: ROOM_FRAG, uniforms: roomU, side: BackSide, depthWrite: false }));
  scene.add(room);

  const paint = new MeshPhysicalMaterial({ color: new Color('#ff6a12'), roughness: 0.34, metalness: 0.0, clearcoat: 1, clearcoatRoughness: 0.08, emissive: new Color('#ff3c00'), emissiveIntensity: 0.16 });
  const geo = checkGeometry();
  const check = new Group();
  check.add(new Mesh(geo, paint));
  check.position.set(0, FLOOR + 1.32, CHECK_Z);
  const mirror = new Group();
  const mirrored = new Mesh(geo, paint.clone());
  mirrored.scale.y = -1;
  mirrored.material.side = 2;
  mirror.add(mirrored);
  mirror.position.set(0, FLOOR - 1.32, CHECK_Z);
  scene.add(mirror, check);

  const floor = new Mesh(new PlaneGeometry(60, 60), new ShaderMaterial({ vertexShader: ROOM_VERT, fragmentShader: FLOOR_FRAG, uniforms: roomU, transparent: true, depthWrite: false }));
  floor.rotation.x = -Math.PI / 2;
  floor.position.y = FLOOR;
  scene.add(floor);

  const key = new DirectionalLight('#ffe2c4', 1.1);
  key.position.set(3.5, 5, 2.5);
  const rim = new DirectionalLight('#6ff0e2', 1.5);
  rim.position.set(-5, 2.5, -4);
  // A lamp hung close to the check, so its faces fall off instead of reading flat.
  const lamp = new PointLight('#ffd2a0', 26, 9, 2);
  scene.add(key, rim, lamp);

  // One spark per model call, held on the agents' side of the wall.
  const seeds = new Float32Array(sparks * 4);
  for (let i = 0; i < sparks; i += 1) {
    const r = (k) => { const x = Math.sin((i + 1) * k) * 43758.5453; return x - Math.floor(x); };
    seeds.set([r(12.98), r(78.23), r(37.71), lanes > 1 ? ((i % lanes) / (lanes - 1)) * 2 - 1 : 0], i * 4);
  }
  const sg = new BufferGeometry();
  sg.setAttribute('position', new BufferAttribute(new Float32Array(sparks * 3), 3));
  sg.setAttribute('aSeed', new BufferAttribute(seeds, 4));
  const sparkU = { uTime: roomU.uTime, uScale: { value: 100 } };
  const swarm = new Points(sg, new ShaderMaterial({ vertexShader: SPARK_VERT, fragmentShader: SPARK_FRAG, uniforms: sparkU, blending: AdditiveBlending, transparent: true, depthWrite: false }));
  swarm.frustumCulled = false;
  scene.add(swarm);

  const rt = new WebGLRenderTarget(4, 4, { type: HalfFloatType, minFilter: LinearFilter, magFilter: LinearFilter, samples: 0 });
  const glassU = { uRoom: { value: rt.texture }, uVP: { value: camera.projectionMatrix.clone() }, uCam: { value: camera.position }, uPitch: { value: 0.235 }, uTime: roomU.uTime, uDim: { value: 1 } };
  const glass = new Mesh(new BoxGeometry(GLASS.w, GLASS.h, GLASS.d), new ShaderMaterial({ vertexShader: GLASS_VERT, fragmentShader: GLASS_FRAG, uniforms: glassU }));
  glass.position.y = FLOOR + GLASS.h / 2;
  scene.add(glass);
  // The wall's own reflection, under the floor.
  const mirrorU = { ...glassU, uVP: { value: glassU.uVP.value.clone() }, uDim: { value: 0.42 } };
  const glassMirror = new Mesh(glass.geometry, new ShaderMaterial({ vertexShader: GLASS_VERT, fragmentShader: GLASS_FRAG, uniforms: mirrorU }));
  glassMirror.position.y = FLOOR - GLASS.h / 2;
  scene.add(glassMirror);

  const size = new Vector2(1, 1);
  let progress = 0;
  let shown = 0;
  const pointer = new Vector2();
  const drift = new Vector2();
  const look = new Vector3();

  function place() {
    const portrait = size.x / size.y < 0.85;
    const p = shown;
    // Round the right-hand end of the wall, then settle behind it.
    const a = ease(clamp(p)) * Math.PI * 0.86;
    const radius = lerp(portrait ? 11.4 : 8.4, portrait ? 11.2 : 8.2, ease(p)) + Math.sin(a) * 1.5;
    camera.position.set(Math.sin(a) * radius + drift.x * 0.35, 0.35 + Math.sin(a) * 0.5 - drift.y * 0.18, Math.cos(a) * radius + lerp(0, CHECK_Z, ease(p)));
    look.set(0, portrait ? -0.95 : lerp(-0.35, -0.72, p), lerp(0, CHECK_Z, ease(p)));
    camera.lookAt(look);
    // Leave room for the words: on wide screens the subject sits right, then centre, then right again.
    const side = portrait ? -0.13 * Math.sin(Math.PI * p) : lerp(lerp(0.2, 0, ease(clamp(p / 0.5))), 0.2, ease(clamp((p - 0.5) / 0.5)));
    const lift = portrait ? 0.13 : 0;
    camera.setViewOffset(size.x, size.y, -side * size.x, lift * size.y, size.x, size.y);
    camera.updateMatrixWorld();
    check.rotation.y = a + (portrait ? 0 : lerp(-0.12, -0.28, p)) + drift.x * 0.12;
    mirror.rotation.y = check.rotation.y;
    lamp.position.set(Math.sin(a + 0.55) * 2.6, 1.9, CHECK_Z + Math.cos(a + 0.55) * 2.6);
    roomU.uLift.value = ease(clamp((p - 0.35) / 0.6));
  }

  function render(time) {
    roomU.uTime.value = time;
    place();
    glassU.uVP.value.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse).multiply(glass.matrixWorld);
    mirrorU.uVP.value.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse).multiply(glassMirror.matrixWorld);
    glass.visible = glassMirror.visible = false;
    // seen from behind, sparks belong to the room beyond the glass; from the front they stay in front of it
    swarm.visible = camera.position.z < 0;
    const tm = renderer.toneMapping;
    renderer.toneMapping = 0;
    renderer.setRenderTarget(rt);
    renderer.render(scene, camera);
    renderer.setRenderTarget(null);
    renderer.toneMapping = tm;
    glass.visible = glassMirror.visible = true;
    swarm.visible = true;
    renderer.render(scene, camera);
  }

  let raf = 0;
  let last = 0;
  let clock = 6;
  function frame(now) {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(0.05, (now - last) / 1000 || 0.016);
    last = now;
    clock += dt;
    shown += (progress - shown) * (1 - Math.exp(-dt * 7));
    drift.lerp(pointer, 1 - Math.exp(-dt * 3));
    render(clock);
  }

  return {
    setProgress(p) { progress = clamp(p); },
    setPointer(x, y) { pointer.set(x, y); },
    resize(w, h, dpr) {
      size.set(w, h);
      renderer.setPixelRatio(dpr);
      renderer.setSize(w, h, false);
      rt.setSize(Math.round(w * Math.min(1, dpr)), Math.round(h * Math.min(1, dpr)));
      camera.aspect = w / h;
      camera.fov = w / h < 0.85 ? 40 : 34;
      camera.updateProjectionMatrix();
      sparkU.uScale.value = h * dpr * 0.42;
    },
    still(p = 0) { progress = clamp(p); shown = progress; render(clock); },
    start() { if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } },
    stop() { cancelAnimationFrame(raf); raf = 0; },
    dispose() {
      cancelAnimationFrame(raf);
      scene.traverse((o) => { o.geometry?.dispose(); o.material?.dispose?.(); });
      rt.dispose(); env.dispose(); pmrem.dispose(); renderer.dispose();
    },
  };
}
