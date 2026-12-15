const CARD = "hanwha-dewarp-card";
const MODES = [
  ["single", "Single"],
  ["quad", "Quad"],
  ["panorama", "Panorama"],
  ["double", "Double panorama"],
];
const MOUNTS = [
  ["ceiling", "Ceiling"],
  ["wall", "Wall"],
  ["ground", "Ground"],
];

const VERT = `
attribute vec2 aPos;
varying vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}`;

const FRAG = `
precision mediump float;
varying vec2 vUv;
uniform sampler2D uTex;
uniform vec2 uCenter;
uniform float uRadius;
uniform float uZoom;
uniform float uYaw;
uniform float uPitch;
uniform float uMount;
uniform float uMode;
vec3 rotate(vec3 v) {
  float yaw = uYaw;
  float pitch = uPitch + (uMount < 0.5 ? -1.15 : (uMount > 1.5 ? 1.15 : 0.0));
  float cy = cos(yaw); float sy = sin(yaw);
  float cp = cos(pitch); float sp = sin(pitch);
  v = vec3(cy * v.x + sy * v.z, v.y, -sy * v.x + cy * v.z);
  v = vec3(v.x, cp * v.y - sp * v.z, sp * v.y + cp * v.z);
  return normalize(v);
}
vec2 project(vec2 uv, float yawExtra) {
  vec2 p = uv * 2.0 - 1.0;
  float fov = mix(2.6, 0.85, clamp(uZoom, 0.0, 1.0));
  vec3 ray = rotate(normalize(vec3(p * tan(fov * 0.5), 1.0)));
  ray.z = ray.z;
  float theta = atan(length(ray.xy), max(ray.z, 0.001));
  float ang = atan(ray.y, ray.x) + yawExtra;
  float rr = theta / 3.14159;
  vec2 dewarp = uCenter + vec2(cos(ang), sin(ang)) * rr * uRadius * 2.0;
  vec2 raw = uCenter + (uv - 0.5) * (uRadius * 2.0);
  return mix(raw, dewarp, smoothstep(0.0, 0.85, uZoom));
}
void main() {
  vec2 uv = vUv;
  float extra = 0.0;
  if (uMode > 0.5 && uMode < 1.5) {
    vec2 cell = floor(vUv * 2.0);
    uv = fract(vUv * 2.0);
    extra = (cell.x + cell.y * 2.0 - 1.5) * 1.4;
  } else if (uMode > 1.5 && uMode < 2.5) {
    uv = vec2(vUv.x, 0.5 + (vUv.y - 0.5) * 0.45);
    extra = (vUv.x - 0.5) * 2.4;
  } else if (uMode > 2.5) {
    float band = vUv.y < 0.5 ? 0.0 : 1.0;
    uv = vec2(vUv.x, fract(vUv.y * 2.0));
    uv.y = 0.5 + (uv.y - 0.5) * 0.45;
    extra = (vUv.x - 0.5) * 2.2 + band * 3.14159;
  }
  vec2 sampleAt = project(uv, extra);
  if (distance(sampleAt, uCenter) > uRadius) {
    gl_FragColor = vec4(0.05, 0.06, 0.07, 1.0);
    return;
  }
  gl_FragColor = texture2D(uTex, sampleAt);
}`;

class HanwhaDewarpCard extends HTMLElement {
  static getConfigElement() {
    return document.createElement(`${CARD}-editor`);
  }

  static getStubConfig() {
    return { mount: "ceiling", mode: "single" };
  }

  setConfig(config) {
    if (!config.camera) {
      throw new Error("Choose a camera entity.");
    }
    this._config = {
      mount: "ceiling",
      mode: "single",
      center_x: 0.5,
      center_y: 0.5,
      radius: 0.48,
      ...config,
    };
    if (!this._root) {
      this._root = this.attachShadow({ mode: "open" });
      this._root.innerHTML = `
        <ha-card>
          <style>
            :host { display: block; }
            .stage { position: relative; width: 100%; aspect-ratio: 16 / 10; background: #101618; touch-action: none; }
            canvas, ha-camera-stream { width: 100%; height: 100%; display: block; }
            ha-camera-stream { position: absolute; inset: 0; opacity: 0; pointer-events: none; }
            .bar { display: flex; gap: 6px; flex-wrap: wrap; padding: 8px; }
            button { border: 0; border-radius: 8px; padding: 6px 10px; background: var(--primary-color, #3f6f8a); color: var(--text-primary-color, #fff); }
            .note { padding: 12px; color: var(--secondary-text-color); }
          </style>
          <div class="stage">
            <canvas></canvas>
            <ha-camera-stream muted></ha-camera-stream>
          </div>
          <div class="bar"></div>
          <div class="note" hidden></div>
        </ha-card>`;
      this._canvas = this._root.querySelector("canvas");
      this._stream = this._root.querySelector("ha-camera-stream");
      this._note = this._root.querySelector(".note");
      this._bar = this._root.querySelector(".bar");
      this._zoom = 0;
      this._yaw = 0;
      this._pitch = 0;
      this._vx = 0;
      this._vy = 0;
      this._pointers = new Map();
      this._bind();
      this._modes();
    }
    this._paintBar();
  }

  set hass(hass) {
    this._hass = hass;
    const state = hass.states[this._config.camera];
    if (!state) {
      this._note.hidden = false;
      this._note.textContent = "That camera is not available.";
      return;
    }
    const fisheye = state.attributes.fisheye === true;
    this._note.hidden = fisheye;
    this._note.textContent = fisheye
      ? ""
      : "This card is for a fisheye camera (XNF, PNF, QNF, SNF, TNF).";
    const mount = this._config.mount || state.attributes.mount || "ceiling";
    this._mount = mount;
    if (this._stream) {
      this._stream.hass = hass;
      this._stream.stateObj = state;
    }
    this._ensureGl();
    if (!this._timer) {
      this._timer = setInterval(() => this._refreshStill(), 250);
      this._frame = requestAnimationFrame(() => this._loop());
    }
  }

  _modes() {
    this._bar.replaceChildren();
  }

  _paintBar() {
    this._bar.replaceChildren();
    for (const [id, label] of MODES) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.addEventListener("click", () => {
        this._config = { ...this._config, mode: id };
        this._paintBar();
      });
      this._bar.append(button);
    }
  }

  _bind() {
    const stage = this._root.querySelector(".stage");
    stage.addEventListener("wheel", (event) => {
      event.preventDefault();
      this._zoom = clamp(this._zoom + (event.deltaY < 0 ? 0.06 : -0.06), 0, 1);
    }, { passive: false });
    stage.addEventListener("pointerdown", (event) => {
      this._pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
      this._lastTap = this._lastTap || 0;
      const now = performance.now();
      if (now - this._lastTap < 280) {
        this._zoom = 0;
        this._yaw = 0;
        this._pitch = 0;
        this._vx = 0;
        this._vy = 0;
      }
      this._lastTap = now;
    });
    stage.addEventListener("pointermove", (event) => {
      const previous = this._pointers.get(event.pointerId);
      if (!previous) return;
      this._pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
      if (this._pointers.size === 1 && this._zoom > 0.05) {
        const dx = event.clientX - previous.x;
        const dy = event.clientY - previous.y;
        this._yaw -= dx * 0.005;
        this._pitch -= dy * 0.005;
        this._vx = -dx * 0.002;
        this._vy = -dy * 0.002;
      }
      if (this._pointers.size === 2) {
        const pts = [...this._pointers.values()];
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        if (this._pinch) {
          this._zoom = clamp(this._zoom + (dist - this._pinch) * 0.004, 0, 1);
        }
        this._pinch = dist;
      }
    });
    const end = (event) => {
      this._pointers.delete(event.pointerId);
      if (this._pointers.size < 2) this._pinch = 0;
    };
    stage.addEventListener("pointerup", end);
    stage.addEventListener("pointercancel", end);
  }

  _ensureGl() {
    if (this._gl) return;
    const gl = this._canvas.getContext("webgl", { premultipliedAlpha: false });
    if (!gl) {
      this._note.hidden = false;
      this._note.textContent = "WebGL is not available, so this card cannot dewarp.";
      return;
    }
    this._gl = gl;
    const program = link(gl, VERT, FRAG);
    gl.useProgram(program);
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(program, "aPos");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    this._program = program;
    this._tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, this._tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    this._image = new Image();
    this._image.crossOrigin = "anonymous";
  }

  async _refreshStill() {
    if (!this._hass || !this._config) return;
    const video = this._stream && this._stream.shadowRoot
      ? this._stream.shadowRoot.querySelector("video")
      : null;
    if (video && video.readyState >= 2) {
      this._source = video;
      return;
    }
    try {
      const response = await this._hass.fetchWithAuth(
        `/api/camera_proxy/${this._config.camera}`
      );
      if (!response.ok) return;
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      this._image.onload = () => {
        this._source = this._image;
        URL.revokeObjectURL(url);
      };
      this._image.src = url;
    } catch (_err) {
      /* The next tick tries again. */
    }
  }

  _loop() {
    this._frame = requestAnimationFrame(() => this._loop());
    this._yaw += this._vx;
    this._pitch += this._vy;
    this._vx *= 0.92;
    this._vy *= 0.92;
    const gl = this._gl;
    if (!gl || !this._source) return;
    const width = this._canvas.clientWidth || 640;
    const height = this._canvas.clientHeight || 360;
    if (this._canvas.width !== width || this._canvas.height !== height) {
      this._canvas.width = width;
      this._canvas.height = height;
    }
    gl.viewport(0, 0, width, height);
    gl.bindTexture(gl.TEXTURE_2D, this._tex);
    try {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this._source);
    } catch (_err) {
      return;
    }
    const mode = { single: 0, quad: 1, panorama: 2, double: 3 }[this._config.mode] || 0;
    const mount = { ceiling: 0, wall: 1, ground: 2 }[this._mount || this._config.mount] || 0;
    uniform(gl, this._program, "uCenter", "2f", this._config.center_x, this._config.center_y);
    uniform(gl, this._program, "uRadius", "1f", this._config.radius);
    uniform(gl, this._program, "uZoom", "1f", this._zoom);
    uniform(gl, this._program, "uYaw", "1f", this._yaw);
    uniform(gl, this._program, "uPitch", "1f", this._pitch);
    uniform(gl, this._program, "uMount", "1f", mount);
    uniform(gl, this._program, "uMode", "1f", mode);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  disconnectedCallback() {
    if (this._timer) clearInterval(this._timer);
    if (this._frame) cancelAnimationFrame(this._frame);
    this._timer = null;
  }
}

class HanwhaDewarpEditor extends HTMLElement {
  setConfig(config) {
    this._config = { ...config };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _render() {
    if (!this._hass || !this._config) return;
    const cameras = Object.values(this._hass.states).filter(
      (state) => state.entity_id.startsWith("camera.") && state.attributes.fisheye === true
    );
    const options = cameras
      .map((state) => `<option value="${state.entity_id}">${state.attributes.friendly_name || state.entity_id}</option>`)
      .join("");
    this.innerHTML = `
      <div style="display:grid;gap:12px;padding:8px">
        <label>Camera
          <select data-key="camera">${options}</select>
        </label>
        <label>Mount
          <select data-key="mount">
            ${MOUNTS.map(([id, label]) => `<option value="${id}">${label}</option>`).join("")}
          </select>
        </label>
        <label>Circle centre X <input data-key="center_x" type="number" min="0" max="1" step="0.01"></label>
        <label>Circle centre Y <input data-key="center_y" type="number" min="0" max="1" step="0.01"></label>
        <label>Circle radius <input data-key="radius" type="number" min="0.1" max="0.7" step="0.01"></label>
      </div>`;
    for (const input of this.querySelectorAll("[data-key]")) {
      const key = input.dataset.key;
      input.value = this._config[key] ?? "";
      input.addEventListener("change", () => {
        const value = input.type === "number" ? Number(input.value) : input.value;
        this._config = { ...this._config, [key]: value };
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
      });
    }
  }
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function link(gl, vert, frag) {
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vert], [gl.FRAGMENT_SHADER, frag]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  return program;
}

function uniform(gl, program, name, kind, a, b) {
  const loc = gl.getUniformLocation(program, name);
  if (kind === "2f") gl.uniform2f(loc, a, b);
  else gl.uniform1f(loc, a);
}

if (!customElements.get(CARD)) {
  customElements.define(CARD, HanwhaDewarpCard);
  customElements.define(`${CARD}-editor`, HanwhaDewarpEditor);
}
window.customCards = window.customCards || [];
window.customCards.push({
  type: CARD,
  name: "Hanwha fisheye",
  description: "Zoom a fisheye circle into a dewarped view",
  preview: true,
});
