// Shared by every page of the app.
export const $ = (id) => document.getElementById(id);
export const ACTIVE = new Set(["waiting", "working"]);
const KEY = location.hash.slice(1);
export let settings = {};
export const setSettings = (s) => { settings = s; };

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter((c) => c != null));
  return node;
}

export async function call(method, url, body) {
  let r;
  try {
    r = await fetch(url, { method, headers: { "X-Key": KEY }, body: body && JSON.stringify(body) });
  } catch {
    throw new Error("File Converter has stopped. Close this window and open it again.");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok || data.error) throw new Error(data.error || "That didn’t work. Try again.");
  return data;
}

/** Where the page's own player finds a file. */
export const playing = (id) => `/play/${KEY}/${id}`;

/** A picture of one page of a PDF, counting from 0. */
export const paper = (id, n, side) => `/paper/${KEY}/${id}/${n}/${side}`;

/** A small picture of a file on one of the pages. */
export const thumb = (page, id, side = 640) => `/thumb/${KEY}/${page}/${id}/${side}`;

/** A file's picture, or its type in letters when it has none to show. */
export function face(page, id, label, pictured = true, side = 640) {
  const box = el("div", { className: "face", ariaHidden: "true" });
  const letters = () => box.replaceChildren(el("span", { className: `letters${label?.length > 6 ? " long" : ""}` }, label || "?"));
  if (!pictured) { letters(); return box; }
  box.append(el("img", { src: thumb(page, id, side), alt: "", loading: "lazy", decoding: "async", draggable: false, onerror: letters }));
  return box;
}

const PATHS = { down: "m7 10 5 5 5-5", close: "M7 7l10 10M17 7 7 17", done: "M6 12.5l4 4 8-9", grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  rows: "M4 6h16M4 12h16M4 18h16", play: "M8 5.5v13l11-6.5z", pause: "M8 5.5v13M16 5.5v13" };
export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", PATHS[name]);
  svg.append(path);
  return svg;
}

export const cross = (props) => el("button", { type: "button", className: "drop-file", title: "Remove", ...props }, icon("close"));

let again = async () => {};
export const onAct = (f) => { again = f; };
export const act = (name, body = {}) => call("POST", `/api/${name}`, body).then(async (r) => { await again(); return r; }).catch((e) => { complain(e); return null; });

export function complain(error) {
  $("problem-text").textContent = error ? error.message : "";
  $("problem").hidden = !error;
}

export function bytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < 4) { n /= 1000; i++; }
  return `${n < 10 && i ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

export const count = (n, one = "file") => `${n.toLocaleString()} ${one}${n === 1 ? "" : "s"}`;


export function clock(seconds) {
  if (!seconds) return "";
  const s = Math.round(seconds), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return `${h ? `${h}:${String(m).padStart(2, "0")}` : m}:${String(s % 60).padStart(2, "0")}`;
}

/** A row of buttons where one is always on. */
export function segments(label, id, options, value, onpick) {
  return el("div", { className: "segments", role: "group", ariaLabel: label }, ...options.map(([v, text]) =>
    el("button", { type: "button", id: `${id}-${v}`, ariaPressed: String(v === value), onclick: () => onpick(v) }, text)));
}

export function dropdown(label, id, options, value, onpick) {
  const s = el("select", { id, ariaLabel: label, className: "pick", onchange: (e) => onpick(e.target.value) },
    ...options.map(([v, text]) => el("option", { value: v }, text)));
  s.value = value;
  return s;
}

/** Rebuilding a page loses the keyboard's place, so put it back. */
export function keepingFocus(work) {
  const id = document.activeElement?.closest("[id]")?.id;
  work();
  if (id && document.activeElement?.id !== id) $(id)?.focus({ preventScroll: true });
}
