// PDF: every page of every file, in the order it will be saved.
import { $, ACTIVE, act, bytes, complain, count, el, paper, segments } from "./common.js";

const SHARP = {
  exact: ["Keep pictures exact", "= Every page stays exactly as it is."],
  smaller: ["Smaller", "≈ Pictures and scans lose some detail. Fine for screens and everyday printing."],
  smallest: ["Smallest", "≈ Pictures and scans get visibly softer. Fine for reading on a screen."],
};
const ICONS = {
  left: "M5 5v5h5M5.5 10a7.5 7.5 0 1 1-.8 5", right: "M19 5v5h-5M18.5 10a7.5 7.5 0 1 0 .8 5",
  earlier: "M19 12H5m6-6-6 6 6 6", later: "M5 12h14m-6-6 6 6-6 6", split: "M12 3v18M8 7H3v10h5M16 7h5v10h-5",
  look: "M15.5 15.5 21 21", remove: "M6 6l12 12M18 6 6 18", undo: "M8 5 4 9l4 4M4 9h10a5 5 0 0 1 0 10h-4",
};
let files = [], job = null, sharp = "exact", last = "", saved = "", drag = [];
let parts = [];                 // the PDFs to save; each is a list of { file, n, turn }
const past = [], taken = new Set(), chosen = new Set(), cards = new Map();

const key = (p) => `${p.file}-${p.n}`;
const all = () => parts.flat();
const copy = () => parts.map((part) => part.map((p) => ({ ...p })));
const arrangement = () => JSON.stringify([parts.map((part) => part.map((p) => [p.file, p.n, p.turn % 4])), sharp]);
const nameOf = (id) => files.find((f) => f.id === id)?.name || "";
const say = (text) => { $("pdf-said").textContent = text; };

/** Every change goes through here, so that every change can be undone. */
function change(work, said) {
  past.push(copy());
  if (past.length > 100) past.shift();
  work();
  parts = parts.filter((part) => part.length);
  draw();
  if (said) say(said);
}

function undo() {
  if (!past.length) return;
  const here = new Set(files.map((f) => f.id));
  parts = past.pop().map((part) => part.filter((p) => here.has(p.file))).filter((part) => part.length);
  draw();
  say("Undone.");
}

const picked = () => all().filter((p) => chosen.has(key(p)));

function turn(by) {
  const pages = picked();
  change(() => { for (const p of pages) p.turn += by; }, `${count(pages.length, "page")} turned.`);
}

/** Puts pages before or after another one. */
function put(pages, target, after) {
  const moving = new Set(pages.map(key));
  if (moving.has(key(target))) return;
  change(() => {
    parts = parts.map((part) => part.filter((p) => !moving.has(key(p))));
    const part = parts.find((x) => x.includes(target));
    part.splice(part.indexOf(target) + (after ? 1 : 0), 0, ...pages);
  }, `Moved to ${all().indexOf(target) + 1}.`);
}

function step(by) {
  const list = all(), pages = picked(), edge = list.indexOf(by < 0 ? pages[0] : pages.at(-1)) + by;
  if (list[edge]) put(pages, list[edge], by > 0);
  say(`Now page ${all().indexOf(pages[0]) + 1}.`);
}

function remove() {
  const gone = new Set(chosen), n = gone.size;
  change(() => { parts = parts.map((part) => part.filter((p) => !gone.has(key(p)))); chosen.clear(); }, `${count(n, "page")} removed.`);
}

function keep() {
  change(() => { parts = parts.map((part) => part.filter((p) => chosen.has(key(p)))); chosen.clear(); }, "The other pages were removed.");
}

function split() {
  change(() => {
    parts = parts.flatMap((part) => part.reduce((out, p, i) => {
      i && !chosen.has(key(p)) ? out.at(-1).push(p) : out.push([p]);
      return out;
    }, []));
  });
  say(`This will be saved as ${count(parts.length, "PDF")}.`);
}

const singles = () => change(() => { parts = all().map((p) => [p]); }, "Every page will be its own PDF.");
const joinAll = () => change(() => { parts = [all()]; }, "This will be saved as one PDF.");

function choose(p, e) {
  const k = key(p), list = all().map(key);
  if (e.shiftKey && list.includes(last)) {
    const [a, b] = [list.indexOf(last), list.indexOf(k)].sort((x, y) => x - y);
    for (const between of list.slice(a, b + 1)) chosen.add(between);
  } else chosen.has(k) ? chosen.delete(k) : chosen.add(k);
  last = k;
  draw();
}

function closeUp(p) {
  const box = $("pdf-close-up"), list = all(), i = list.indexOf(p);
  const go = (by, id) => el("button", { type: "button", className: "button second", id, disabled: !list[i + by],
    onclick: () => { closeUp(list[i + by]); const same = $(id); (same.disabled ? $("pdf-close-up-done") : same).focus(); } }, by < 0 ? "Previous" : "Next");
  const image = el("img", { src: paper(p.file, p.n, 1600), alt: `Page ${i + 1}` });
  image.style.transform = `rotate(${p.turn * 90}deg)`;
  box.replaceChildren(el("div", {}, el("h2", { id: "pdf-close-up-title" }, `Page ${i + 1}`), go(-1, "pdf-close-up-back"), go(1, "pdf-close-up-next"),
    el("button", { type: "button", className: "button solid", id: "pdf-close-up-done", onclick: () => box.close() }, "Close")), el("div", { className: "big" }, image));
  if (!box.open) box.showModal();
}

function mark(card, where) {
  for (const c of document.querySelectorAll(".paper.before, .paper.after")) c.classList.remove("before", "after");
  if (card) card.classList.add(where);
}

function makeCard(p) {
  const image = el("img", { src: paper(p.file, p.n, 360), alt: "", loading: "lazy", draggable: false, className: "blank",
    onload: () => image.classList.remove("blank"), onerror: () => { image.removeAttribute("src"); } });
  const number = el("b"), from = el("small");
  const card = el("button", { type: "button", className: "paper", id: `paper-${key(p)}`, draggable: true,
    onclick: (e) => choose(card.page, e), ondblclick: () => closeUp(card.page),
    ondragstart: (e) => {
      drag = chosen.has(key(card.page)) ? picked() : [card.page];
      e.dataTransfer.setData("text/x-pages", "1");
      e.dataTransfer.effectAllowed = "move";
      setTimeout(() => { for (const d of drag) cards.get(key(d))?.classList.add("moving"); });
    },
    ondragover: (e) => {
      if (!drag.length) return;
      e.preventDefault();
      const r = card.getBoundingClientRect();
      mark(card, e.clientX > r.left + r.width / 2 ? "after" : "before");
    },
    ondrop: (e) => {
      if (!drag.length) return;
      e.preventDefault();
      const after = card.classList.contains("after"), pages = drag;
      ended();
      put(pages, card.page, after);
    },
    ondragend: () => ended() }, el("span", { className: "sheet-of" }, image), el("span", {}, number, from));
  Object.assign(card, { image, number, from });
  return card;
}

function ended() {
  drag = [];
  mark(null);
  for (const c of document.querySelectorAll(".paper.moving")) c.classList.remove("moving");
}

const tool = (id, icon, text, onclick, enabled = true, extra = "") => {
  const svg = icon && document.createElementNS("http://www.w3.org/2000/svg", "svg");
  if (svg) {
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", (icon === "look" ? "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0z" : "") + ICONS[icon]);
    svg.append(path);
  }
  return el("button", { type: "button", id: `pdf-${id}`, className: extra, disabled: !enabled, onclick, title: text }, svg || null, el("span", {}, text));
};

function drawTools() {
  const n = picked().length, list = all(), some = n > 0;
  $("pdf-tools").hidden = !files.some((f) => f.pages);
  $("pdf-tools").replaceChildren(
    tool("left", "left", "Turn left", () => turn(-1), some), tool("right", "right", "Turn right", () => turn(1), some),
    tool("earlier", "earlier", "Earlier", () => step(-1), some && !chosen.has(key(list[0]))),
    tool("later", "later", "Later", () => step(1), some && !chosen.has(key(list.at(-1)))),
    tool("split", "split", "Split before", split, parts.some((part) => part.some((p, i) => i && chosen.has(key(p))))),
    tool("look", "look", "Look closer", () => closeUp(picked()[0]), n === 1),
    tool("remove", "remove", "Remove", remove, some),
    tool("keep", "", "Keep only these", keep, some && n < list.length),
    tool("undo", "undo", "Undo", undo, past.length > 0, "far"),
    n ? tool("none", "", `Deselect ${n.toLocaleString()}`, () => { chosen.clear(); draw(); })
      : tool("all", "", "Select all", () => { for (const p of list) chosen.add(key(p)); draw(); }, list.length > 0),
    parts.length > 1 ? tool("one", "", "Make one PDF", joinAll) : tool("singles", "", "One PDF per page", singles, list.length > 1));
}

function drawPages() {
  const list = all(), here = new Set(list.map(key)), several = files.filter((f) => f.pages).length > 1;
  for (const k of chosen) if (!here.has(k)) chosen.delete(k);
  for (const p of list) {
    const k = key(p);
    if (!cards.has(k)) cards.set(k, makeCard(p));
    const card = cards.get(k), number = list.indexOf(p) + 1;
    card.page = p;
    card.number.textContent = number.toLocaleString();
    card.from.textContent = several ? nameOf(p.file) : number !== p.n + 1 ? `was ${p.n + 1}` : "";
    card.setAttribute("aria-pressed", String(chosen.has(k)));
    card.setAttribute("aria-label", `Page ${number}${several ? `, page ${p.n + 1} of ${nameOf(p.file)}` : number !== p.n + 1 ? `, was ${p.n + 1}` : ""}${p.turn % 4 ? ", turned" : ""}`);
    card.title = "Drag to move, double-click to look closer";
    card.image.style.transform = p.turn ? `rotate(${p.turn * 90}deg)` : "";
  }
  const blocks = parts.flatMap((part, i) => [
    parts.length > 1 ? el("div", { className: "papers-head" }, el("h2", {}, `PDF ${i + 1}`), el("span", {}, count(part.length, "page")),
      i ? el("button", { type: "button", className: "link", id: `pdf-rejoin-${i}`, onclick: () => change(() => {
        const at = parts.indexOf(part);
        parts[at - 1].push(...parts[at]);
        parts.splice(at, 1);
      }, "Joined again.") }, "Join to the one above") : null) : null,
    el("div", { className: "papers", role: "group", ariaLabel: `Pages of PDF ${i + 1}` }, ...part.map((p) => cards.get(key(p)))),
  ]).filter(Boolean);
  $("pdf-pages").replaceChildren(...blocks);
  if (!list.length && files.some((f) => f.pages)) $("pdf-pages").replaceChildren(el("p", { className: "empty" }, "No pages left. Undo brings them back."));
}

function drawFiles() {
  const ready = files.filter((f) => f.ready);
  $("pdf-files").replaceChildren(...ready.length ? [el("section", { className: "group", ariaLabel: "Files" },
    el("ul", { className: "paper-files" }, ...ready.map((f) => el("li", {},
      el("span", { className: "name", title: f.name }, f.name, el("small", {}, f.pages ? `${count(f.pages, "page")}, ${bytes(f.size)}` : bytes(f.size))),
      el("button", { type: "button", className: "drop-file", id: `pdf-drop-${f.id}`, title: "Remove", ariaLabel: `Remove ${f.name}`,
        onclick: () => act("remove", { page: "pdf", ids: [f.id] }) }, "×"),
      f.error ? el("p", { className: "near" }, f.error)
        : f.signed ? el("p", { className: "near" }, "This PDF is signed. The signature only counts in your original, not in a new PDF.") : null))),
    ready.some((f) => f.pages) ? el("div", { className: "sharp" },
      segments("How sharp pictures stay", "pdf-sharp", Object.entries(SHARP).map(([v, [text]]) => [v, text]), sharp, (v) => { sharp = v; draw(); }),
      el("p", { className: sharp === "exact" ? "exact" : "near" }, SHARP[sharp][1])) : null)] : []);
}

function drawBar() {
  const busy = job && ACTIVE.has(job.status), list = all(), reading = files.filter((f) => !f.ready).length;
  const current = job && !busy && saved === arrangement(), done = current && job.status === "done";
  $("count-pdf").textContent = busy ? "1" : "";
  $("pdf-bar").hidden = !files.length;
  $("pdf-show").hidden = !done;
  $("pdf-save").disabled = busy || !list.length || done;
  $("pdf-save").textContent = parts.length > 1 ? `Save ${count(parts.length, "PDF")}` : "Save PDF";
  const sign = job?.result === "lossless" ? "=" : "≈";
  const says = busy ? [el("p", {}, job.share ? `Saving, ${Math.floor(job.share * 100)}%` : "Saving…"),
    el("progress", { max: 1, ...(job.share && { value: job.share }), ariaLabel: "Saving" })]
    : done ? [el("p", { className: sign === "=" ? "exact" : "near", title: job.name },
      `${sign} Saved ${job.count > 1 ? count(job.count, "PDF") : job.name}, ${job.size < job.before ? `${bytes(job.before)} is now ${bytes(job.size)}` : bytes(job.size)}. ${job.message}.`)]
      : current && job.status === "failed" ? [el("p", { className: "near" }, job.message)]
        : [el("p", {}, reading ? `Reading ${count(reading)}…` : list.length ? count(list.length, "page") : "")];
  $("pdf-summary").replaceChildren(...says);
}

function draw() {
  const focus = document.activeElement?.id;
  $("drop-pdf").classList.toggle("small", files.length > 0);
  $("title-pdf").textContent = files.length ? "Drop more PDFs to join them" : "Drop PDFs to join, split or shrink";
  $("pdf-help").hidden = files.length > 0;
  drawFiles();
  drawPages();
  drawTools();
  drawBar();
  if (focus && document.activeElement?.id !== focus) {
    const same = $(focus);
    (same && !same.disabled ? same : $("pdf-undo"))?.focus({ preventScroll: true });
  }
}

export function update(news) {
  const sign = (list) => JSON.stringify(list), changed = sign(news.files) !== sign(files);
  files = news.files;
  job = news.job;
  if (!changed) return drawBar();
  const here = new Set(files.map((f) => f.id));
  parts = parts.map((part) => part.filter((p) => here.has(p.file))).filter((part) => part.length);
  for (const k of cards.keys()) if (!here.has(k.split("-")[0])) cards.delete(k);
  for (const id of taken) if (!here.has(id)) taken.delete(id);
  for (const f of files) {
    if (!f.ready) break;   // so files join in the order they were dropped
    if (taken.has(f.id) || !f.pages) continue;
    taken.add(f.id);
    const pages = Array.from({ length: f.pages }, (_, n) => ({ file: f.id, n, turn: 0 }));
    parts.length ? parts.at(-1).push(...pages) : parts.push(pages);
    // Going back must not lose a file that came later.
    for (const old of past) old.length ? old.at(-1).push(...pages.map((p) => ({ ...p }))) : old.push(pages.map((p) => ({ ...p })));
  }
  if (!files.length) { past.length = 0; chosen.clear(); sharp = "exact"; }
  draw();
}

$("pick-pdf").onclick = () => act("pick");
$("pdf-clear").onclick = () => { complain(null); act("remove", { page: "pdf" }); };
$("pdf-show").onclick = () => act("show", { page: "pdf", job: job.id });
$("pdf-save").onclick = () => {
  complain(null);
  $("pdf-save").disabled = true;
  saved = arrangement();
  act("pdf-save", { parts: parts.map((part) => part.map((p) => [p.file, p.n, p.turn])), pictures: sharp });
};
addEventListener("keydown", (e) => {
  if ($("page-pdf").hidden || $("pdf-close-up").open || e.target.matches("input")) return;
  if (e.key === "Delete" && chosen.size) remove();
  else if (e.key === "z" && (e.ctrlKey || e.metaKey)) undo();
  else if (e.key === "a" && (e.ctrlKey || e.metaKey)) { for (const p of all()) chosen.add(key(p)); draw(); }
  else if (e.key === "Escape") { chosen.clear(); draw(); }
  else return;
  e.preventDefault();
});
