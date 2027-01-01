// Glass that bends what is behind it at the rim, as real glass does.
// Each piece gets a small map of which way to push every dot, made to its exact size.
const SVG = "http://www.w3.org/2000/svg";
const still = matchMedia("(prefers-reduced-motion: reduce)");
const defs = document.body.appendChild(document.createElementNS(SVG, "svg"));
defs.classList.add("glass-maps");
defs.setAttribute("aria-hidden", "true");
let made = 0;

const on = () => document.documentElement.dataset.glass === "on";

function map(w, h, round) {
  const rim = Math.min(20, h * 0.34), canvas = Object.assign(document.createElement("canvas"), { width: w, height: h });
  const ctx = canvas.getContext("2d"), dots = ctx.createImageData(w, h), d = dots.data;
  for (let y = 0, o = 0; y < h; y++) {
    for (let x = 0; x < w; x++, o += 4) {
      const a = Math.abs(x + 0.5 - w / 2) - (w / 2 - round), b = Math.abs(y + 0.5 - h / 2) - (h / 2 - round);
      const ax = Math.max(a, 0), by = Math.max(b, 0), corner = Math.hypot(ax, by);
      const inside = round - corner - Math.min(Math.max(a, b), 0);
      const push = 127 * Math.max(0, 1 - inside / rim) ** 2;
      const nx = corner ? ax / corner : a > b ? 1 : 0, ny = corner ? by / corner : a > b ? 0 : 1;
      d[o] = 128 - push * nx * Math.sign(x + 0.5 - w / 2);
      d[o + 1] = 128 - push * ny * Math.sign(y + 0.5 - h / 2);
      d[o + 2] = 128;
      d[o + 3] = 255;
    }
  }
  ctx.putImageData(dots, 0, 0);
  return canvas.toDataURL();
}

function node(name, props, ...inside) {
  const n = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(props)) n.setAttribute(k, v);
  n.append(...inside);
  return n;
}

function shape(piece) {
  const w = piece.offsetWidth, h = piece.offsetHeight;
  if (!on() || !w || !h) { piece.style.backdropFilter = ""; return; }
  const size = `${w}x${h}`;
  if (piece.dataset.size !== size) {
    piece.dataset.size = size;
    const id = `glass-${++made}`, clear = piece.classList.contains("orb");
    const round = Math.min(h / 2, w / 2, parseFloat(getComputedStyle(piece).borderTopLeftRadius) || 0);
    const filter = node("filter", { id, x: 0, y: 0, width: 1, height: 1, "color-interpolation-filters": "sRGB" },
      node("feImage", { result: "map", x: 0, y: 0, width: w, height: h, preserveAspectRatio: "none", href: map(w, h, round) }),
      node("feGaussianBlur", { in: "SourceGraphic", stdDeviation: clear ? 0.4 : 6, result: "soft" }),
      node("feDisplacementMap", { in: "soft", in2: "map", scale: clear ? 84 : Math.min(70, h * 1.1), xChannelSelector: "R", yChannelSelector: "G" }));
    defs.append(filter);
    document.getElementById(piece.dataset.filter)?.remove();
    piece.dataset.filter = id;
  }
  piece.style.backdropFilter = `url(#${piece.dataset.filter}) saturate(1.5) ${piece.classList.contains("orb") ? "" : "brightness(var(--dim))"}`;
}

const pieces = new Set(), watch = new ResizeObserver((list) => { for (const e of list) shape(e.target); });

/** Call after adding a .lens to the page, or after glass is turned on or off. */
export function polish() {
  for (const p of pieces) if (!p.isConnected) { watch.unobserve(p); document.getElementById(p.dataset.filter)?.remove(); pieces.delete(p); }
  for (const p of document.querySelectorAll(".lens")) {
    if (!pieces.has(p)) { pieces.add(p); watch.observe(p); }
    shape(p);
  }
}

// On an empty page, a loose piece of glass follows the mouse over the big words.
const orb = document.getElementById("orb");
let aim = null, at = null, moving = false;
function glide() {
  if (!aim) { moving = false; return; }
  at ??= { ...aim };
  at.x += (aim.x - at.x) * 0.16;
  at.y += (aim.y - at.y) * 0.16;
  orb.style.transform = `translate(${at.x}px, ${at.y}px) translate(-50%, -50%)`;
  moving = Math.hypot(aim.x - at.x, aim.y - at.y) > 0.3;
  if (moving) requestAnimationFrame(glide);
}
addEventListener("pointermove", (e) => {
  const words = e.pointerType === "mouse" && on() && !still.matches && e.target.closest?.(".hero:not(.small)");
  const calm = e.target.closest?.("button, input, .help");   // never in the way of something to press or read
  orb.classList.toggle("shown", Boolean(words && !calm));
  if (!words) { aim = at = null; return; }
  aim = { x: e.clientX, y: e.clientY };
  if (!moving) { moving = true; requestAnimationFrame(glide); }
});
document.documentElement.addEventListener("pointerleave", () => orb.classList.remove("shown"));
