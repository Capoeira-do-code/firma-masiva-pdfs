"use strict";

const get = id => document.getElementById(id);
const canvas = document.querySelector("canvas");
const context = canvas.getContext("2d");
const strokes = [], undone = [];
const fountain = canvas.dataset.fountain === "1";
const thickness = Number(canvas.dataset.width);
let pointer = null, points = 0, pending = false;
let view, key;

try {
  const fragment = location.hash.slice(1).replace(/-/g, "+").replace(/_/g, "/");
  key = Uint8Array.from(atob(fragment), c => c.charCodeAt(0));
  if (key.length !== nacl.secretbox.keyLength) throw Error();
  history.replaceState(null, "", location.pathname);
} catch {
  get("error").hidden = false;
  key = null;
}

function controls() {
  const busy = pending || pointer !== null;
  get("guide").hidden = strokes.length > 0;
  get("submit").disabled = busy || !key || !strokes.length;
  get("undo").disabled = get("clear").disabled = busy || !strokes.length;
  get("redo").disabled = busy || !undone.length;
}

function paint() {
  context.clearRect(0, 0, view.w, view.h);
  context.save();
  context.translate(view.dx, view.dy);
  context.scale(view.scale, view.scale);
  context.strokeStyle = canvas.dataset.colour;
  context.lineCap = context.lineJoin = "round";
  const width = Math.max(1 / view.scale, thickness);
  for (const stroke of strokes) {
    const [x, y] = stroke[0];
    let angle = fountain ? .62 : 1;
    context.lineWidth = width * angle;
    context.beginPath();
    context.moveTo(x, y);
    if (stroke.length === 1) context.lineTo(x + .01, y);
    for (let i = 1; i < stroke.length; i++) {
      const [a, b] = stroke[i - 1], [c, d] = stroke[i];
      // Usar el mismo plumín inclinado y las mismas curvas que en la libreta.
      if (fountain) {
        const dx = c - a, dy = d - b;
        const spread = Math.abs(.47 * dx + .88 * dy) / (Math.hypot(dx, dy) || 1);
        angle += (.32 + .81 * spread - angle) * .55;
        if (Math.abs(width * angle - context.lineWidth) > width * .06) {
          context.stroke();
          context.beginPath();
          const [u, v] = stroke[Math.max(0, i - 2)];
          context.moveTo((u + a) / 2, (v + b) / 2);
          context.lineWidth = width * angle;
        }
      }
      context.quadraticCurveTo(a, b, (a + c) / 2, (b + d) / 2);
    }
    context.lineTo(...stroke[stroke.length - 1]);
    context.stroke();
  }
  context.restore();
}

function resize() {
  const { width: w, height: h } = canvas.getBoundingClientRect();
  if (!w || !h) return;
  const ratio = Math.min(3, devicePixelRatio || 1);
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  // Ajustar el papel al girar sin estirar la rúbrica ni redondear los puntos.
  view = {w, h, scale: 1, dx: 0, dy: 0};
  if (strokes.length || undone.length) {
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    for (const stroke of [...strokes, ...undone]) {
      for (const [x, y] of stroke) {
        left = Math.min(left, x);
        top = Math.min(top, y);
        right = Math.max(right, x);
        bottom = Math.max(bottom, y);
      }
    }
    const scale = Math.min(1, (w - 8) / (right - left || 1), (h - 8) / (bottom - top || 1));
    view = {w, h, scale, dx: (w - (right + left) * scale) / 2, dy: (h - (bottom + top) * scale) / 2};
  }
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  paint();
}

const clamp = (n, limit) => Math.min(limit, Math.max(0, n));
function add(event) {
  if (points >= 8192) return;
  const rect = canvas.getBoundingClientRect();
  const x = (clamp(event.clientX - rect.left, view.w) - view.dx) / view.scale;
  const y = (clamp(event.clientY - rect.top, view.h) - view.dy) / view.scale;
  const stroke = strokes[strokes.length - 1], last = stroke[stroke.length - 1];
  if (last && Math.hypot(last[0] - x, last[1] - y) < .75) return;
  stroke.push([x, y]);
  points++;
}

canvas.addEventListener("pointerdown", event => {
  if (pending || !view || pointer !== null || event.button !== 0 ||
      strokes.length >= 128 || points >= 8192) return;
  pointer = event.pointerId;
  canvas.setPointerCapture(pointer);
  undone.length = 0;
  strokes.push([]);
  add(event);
  paint();
  controls();
});
let frame;
canvas.addEventListener("pointermove", event => {
  if (event.pointerId !== pointer) return;
  for (const p of event.getCoalescedEvents?.() || []) add(p);
  add(event);
  if (!frame) frame = requestAnimationFrame(() => { frame = null; paint(); });
});
function end(event) {
  if (event.pointerId !== pointer) return;
  if (event.type === "pointerup") add(event);
  pointer = null;
  paint();
  controls();
}
for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
  canvas.addEventListener(name, end);
}
get("undo").onclick = () => {
  const stroke = strokes.pop();
  points -= stroke.length;
  undone.push(stroke);
  paint();
  controls();
};
get("redo").onclick = () => {
  const stroke = undone.pop();
  points += stroke.length;
  strokes.push(stroke);
  paint();
  controls();
};
get("clear").onclick = () => {
  while (strokes.length) undone.push(strokes.pop());
  points = 0;
  paint();
  controls();
};

get("submit").onclick = async () => {
  if (pending || pointer !== null || !key || !strokes.length) return;
  pending = true;
  controls();
  get("error").hidden = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 9000);
  try {
    const unit = n => +clamp(n, 1).toFixed(5);
    const data = {
      aspect: view.w / view.h,
      strokes: strokes.map(line => line.map(([x, y]) => [unit((x * view.scale + view.dx) / view.w), unit((y * view.scale + view.dy) / view.h)]))
    };
    const nonce = nacl.randomBytes(nacl.secretbox.nonceLength);
    const sealed = nacl.secretbox(new TextEncoder().encode(JSON.stringify(data)), nonce, key);
    const body = new Uint8Array(nonce.length + sealed.length);
    body.set(nonce);
    body.set(sealed, nonce.length);
    const response = await fetch("ink", {
      method: "POST", headers: {"Content-Type": "application/octet-stream"},
      body, signal: controller.signal, credentials: "omit", cache: "no-store", redirect: "error"
    });
    if (response.status !== 204) throw Error();
    key.fill(0);
    key = null;
    strokes.length = undone.length = points = 0;
    paint();
    for (const el of document.querySelectorAll("#paper,nav,footer")) el.hidden = true;
    get("result").hidden = false;
  } catch {
    get("error").hidden = false;
    pending = false;
    controls();
  } finally {
    clearTimeout(timeout);
  }
};

new ResizeObserver(resize).observe(canvas);
resize();
controls();
