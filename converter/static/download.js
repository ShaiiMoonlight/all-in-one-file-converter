// Download: paste a link, pick what to keep.
import { $, ACTIVE, act, call, clock, complain, count, dropdown, el, keepingFocus, segments, settings } from "./common.js";

const VIDEO = [["mp4", "MP4"], ["mkv", "MKV"], ["webm", "WebM"], ["mov", "MOV"]];
const SOUND = [["original", "Original"], ["mp3", "MP3"], ["m4a", "M4A"], ["wav", "WAV"], ["flac", "FLAC"]];
const SIZES = { 4320: "8K", 2160: "4K", 1440: "1440p", 1080: "1080p", 720: "720p", 480: "480p", 360: "360p" };
const NOTES = {
  mp4: [true, "Copied as the site sends it. Plays almost everywhere."],
  mkv: [true, "Copied as the site sends it. Holds any quality, but some players can’t open it."],
  webm: [true, "Copied where the site offers WebM. Otherwise it’s compressed again, and says so."],
  mov: [true, "Copied where possible. Otherwise it’s compressed again, and says so."],
  original: [true, "The sound exactly as the site sends it, usually M4A or Opus."],
  mp3: [false, "Plays anywhere, but loses a little more detail."],
  m4a: [true, "Copied where the site offers it. Otherwise it’s compressed again, and says so."],
  wav: [false, "A much bigger file that sounds the same as “Original”. For editing programs."],
  flac: [false, "A bigger file that sounds the same as “Original”."],
};

let links = [];
const wishes = new Map();   // link id -> what the person chose for it
const pictures = new Map();
const drawn = new Map();

function wish(link) {
  if (!wishes.has(link.id)) {
    wishes.set(link.id, { kind: link.soundOnly ? "sound" : settings.kind, video: settings.video, sound: settings.sound,
      quality: settings.quality, skip: new Set() });
  }
  return wishes.get(link.id);
}

export function update(news) {
  links = news;
  const alive = new Set(links.map((l) => l.id));
  for (const m of [wishes, pictures]) for (const id of m.keys()) if (!alive.has(id)) m.delete(id);
  draw();
}

export async function find(text) {
  $("link").value = text.trim();
  complain(null);
  if (await act("look", { text })) $("link").value = "";
}

// --- drawing -----------------------------------------------------------------

export function draw(all = false) {
  const holder = $("links"), keep = new Set();
  keepingFocus(() => links.forEach((link, n) => {
    keep.add(link.id);
    const w = link.status === "ready" ? wish(link) : {};
    const signature = JSON.stringify([link.status, link.error, w.kind, w.video, w.sound, w.quality, [...(w.skip || [])],
      link.items.some((i) => ACTIVE.has(i.status)), link.items.map((i) => i.status)]);
    let card = drawn.get(link.id);
    if (all || card?.signature !== signature) {
      const scroll = card?.element.querySelector(".videos")?.scrollTop || 0;
      const element = link.status === "ready" ? ready(link) : pending(link);
      card?.element.replaceWith(element);
      card = { signature, element };
      drawn.set(link.id, card);
      if (scroll) queueMicrotask(() => { const v = element.querySelector(".videos"); if (v) v.scrollTop = scroll; });
    }
    if (holder.children[n] !== card.element) holder.insertBefore(card.element, holder.children[n] || null);
    progress(link, card.element);
  }));
  for (const [id, card] of drawn) if (!keep.has(id)) { card.element.remove(); drawn.delete(id); }
  $("paste").classList.toggle("small", links.length > 0);
  $("title-download").textContent = links.length ? "Paste another link" : "Paste a link to download";
  $("links-help").hidden = links.length > 0;
  $("links-foot").hidden = !links.some((l) => l.status === "failed" || (l.items.length && l.items.every((i) => i.status === "done")));
  $("count-download").textContent = links.flatMap((l) => l.items).filter((i) => ACTIVE.has(i.status)).length || "";
}

const close = (link) => el("button", { type: "button", className: "drop-file", title: "Remove",
  ariaLabel: `Remove ${link.title || link.url}`, onclick: () => act("drop-link", { ids: [link.id] }) }, "×");

function pending(link) {
  const failed = link.status === "failed";
  return el("article", { className: "group clip " + (failed ? "" : "looking") },
    el("div", { className: "picture", ariaHidden: "true" }),
    el("div", { className: "clip-text" },
      el("h2", {}, failed ? "Couldn’t get this one" : "Looking for the video…"),
      el("p", { className: "address" }, link.url),
      failed ? el("p", { className: "note near" }, link.error) : null,
      failed ? el("button", { type: "button", className: "link", onclick: () => act("look", { text: link.url }) }, "Try again") : null),
    close(link));
}

function picture(link) {
  const box = el("div", { className: "picture", ariaHidden: "true" });
  if (!link.picture) return box;
  const show = (src) => box.append(el("img", { src, alt: "" }));
  if (pictures.has(link.id)) show(pictures.get(link.id));
  else call("GET", `/api/picture?id=${link.id}`).then((r) => { pictures.set(link.id, r.picture); show(r.picture); }).catch(() => {});
  return box;
}

function qualities(link) {
  const high = link.heights.length ? link.heights : Object.keys(SIZES).map(Number).reverse();
  const names = [...new Set(high.filter((h) => h >= 100))].map((h) => [String(h), SIZES[h] || `${h}p`]);
  return [["0", link.heights.length ? `Best (${SIZES[high[0]] || `${high[0]}p`})` : "Best there is"], ...names];
}

function ready(link) {
  const w = wish(link), many = link.items.length > 1;
  const change = (key) => (v) => { w[key] = key === "quality" ? Number(v) : v; draw(); };
  const fmt = w[w.kind], [exact, note] = NOTES[fmt];
  const list = qualities(link);
  // The usual quality may not exist here: take the nearest one below it.
  const size = list.find(([v]) => Number(v) && Number(v) <= w.quality)?.[0];
  const quality = !w.quality ? "0" : list.some(([v]) => v === String(w.quality)) ? String(w.quality) : size || "0";
  const wanted = link.items.map((_, n) => n).filter((n) => !w.skip.has(n));
  const todo = wanted.filter((n) => !ACTIVE.has(link.items[n].status) && (!many || link.items[n].status !== "done"));
  const busy = link.items.some((i) => ACTIVE.has(i.status)), done = link.items.filter((i) => i.status === "done").length;
  const kinds = link.soundOnly ? [["sound", "Sound"]] : [["video", "Video"], ["sound", "Sound only"]];
  const about = [link.site, link.by !== link.site && link.by, many ? count(link.items.length, "video") : clock(link.items[0]?.seconds)].filter(Boolean);
  const start = () => { complain(null); act("download", { link: link.id, items: todo, kind: w.kind, format: fmt, quality: Number(quality) }); };
  return el("article", { className: "group clip", ariaLabel: link.title },
    picture(link),
    el("div", { className: "clip-text" },
      el("h2", { title: link.title }, link.title),
      el("p", { className: "address" }, about.join(", ")),
      el("div", { className: "wants" },
        kinds.length > 1 ? segments("What to save", `kind-${link.id}`, kinds, w.kind, change("kind")) : null,
        dropdown("Format", `format-${link.id}`, w.kind === "video" ? VIDEO : SOUND, fmt, change(w.kind)),
        w.kind === "video" ? dropdown("Quality", `quality-${link.id}`, list, quality, change("quality")) : null,
        el("button", { type: "button", className: "button solid", id: `get-${link.id}`, disabled: !todo.length, onclick: start },
          many ? `Download ${todo.length || ""}`.trim() : busy ? "Downloading" : done ? "Download again" : "Download")),
      el("p", { className: "note " + (exact ? "exact" : "near") }, el("b", { ariaHidden: "true" }, exact ? "= " : "≈ "),
        w.kind === "sound" && link.silent ? "This video has no sound." : note),
      many ? null : el("div", { className: "state-box" })),
    close(link),
    many ? playlist(link, w) : null);
}

function playlist(link, w) {
  const all = el("input", { type: "checkbox", id: `all-${link.id}`, checked: !w.skip.size,
    onchange: (e) => { w.skip = new Set(e.target.checked ? [] : link.items.keys()); draw(); } });
  all.indeterminate = w.skip.size > 0 && w.skip.size < link.items.length;
  return el("div", { className: "playlist" },
    el("div", { className: "playlist-head" }, el("label", {}, all, "Everything"),
      link.items.some((i) => ACTIVE.has(i.status))
        ? el("button", { type: "button", className: "link", onclick: () => act("stop", { link: link.id }) }, "Stop all") : null),
    el("ul", { className: "videos" }, ...link.items.map((item, n) => el("li", {},
      el("label", {}, el("input", { type: "checkbox", id: `item-${link.id}-${n}`, checked: !w.skip.has(n),
        onchange: (e) => { e.target.checked ? w.skip.delete(n) : w.skip.add(n); draw(); } }),
        el("span", { className: "name", title: item.title }, item.title), el("small", {}, clock(item.seconds))),
      el("div", { className: "state-box" })))));
}

/** The moving parts, changed in place so an open menu isn't closed. */
function progress(link, card) {
  if (link.status !== "ready") return;
  card.querySelectorAll(".state-box").forEach((box, n) => {
    const item = link.items[n], mark = item.status + item.step;
    if (box.dataset.mark !== mark) {
      box.dataset.mark = mark;
      box.replaceChildren(...state(link, item, n));
    }
    if (item.status === "working") {
      box.querySelector("progress").value = item.share;
      const speed = item.speed ? `${(item.speed / 1e6).toFixed(1)} MB/s` : "", left = item.left ? `${clock(item.left)} left` : "";
      box.querySelector(".says").textContent = item.step === "finishing" ? "Finishing…"
        : [`${Math.floor(item.share * 100)}%`, speed, left].filter(Boolean).join(", ");
    }
  });
}

function state(link, item, n) {
  const stop = el("button", { type: "button", className: "link", onclick: () => act("stop", { link: link.id, items: [n] }) }, "Stop");
  if (item.status === "waiting") return [el("span", { className: "says" }, "Waiting"), stop];
  if (item.status === "working") return [el("progress", { max: 1, ariaLabel: `Downloading ${item.title}` }), el("span", { className: "says" }), stop];
  if (item.status === "stopped") return [el("span", { className: "says" }, "Stopped")];
  if (item.status === "failed") return [el("span", { className: "says near" }, item.message)];
  if (item.status === "done") {
    const exact = item.result === "lossless";
    const out = [el("span", { className: "says " + (exact ? "exact" : "near") }, `${exact ? "=" : "≈"} Saved. ${item.message}.`),
      el("button", { type: "button", className: "link", onclick: () => act("show", { link: link.id, number: n }) }, "Show in folder")];
    if (link.items.length === 1) out.push(el("button", { type: "button", className: "link", onclick: () => act("convert-saved", { link: link.id }) }, "Convert it"));
    return out;
  }
  return [];
}

// --- actions -----------------------------------------------------------------

$("link-form").onsubmit = (e) => { e.preventDefault(); if ($("link").value.trim()) find($("link").value); };
$("link").addEventListener("paste", (e) => {   // no need to press the button after pasting
  const text = e.clipboardData.getData("text");
  if (/^\s*https?:\/\//i.test(text)) { e.preventDefault(); find(text); }
});
$("tidy").onclick = () => act("tidy");
export const open = () => $("link").focus();
