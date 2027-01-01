// Convert: groups of files, each read like an equation.
import { $, ACTIVE, act, bytes, complain, count, el, settings } from "./common.js";

let files = [];                // as the program last described them
const choices = new Map();     // source format -> chosen target
const overrides = new Map();   // file id -> target chosen for that file alone
const opened = new Set();      // groups whose file list is showing
const jobOf = new Map();       // file id -> its job
const failed = new Set();      // failures already pointed out
const drawn = new Map();       // group key -> { signature, element }
let redraw = null, known = 0;

// --- working out what each group can become ----------------------------------

function groups() {
  const map = new Map();
  for (const f of files) {
    const key = f.targets.length ? f.format : "-";
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(f);
  }
  return [...map].sort((a, b) => (a[0] === "-") - (b[0] === "-"));
}

/** Targets every file in the group shares. One inexact file makes it inexact. */
function shared(list) {
  return list[0].targets.flatMap((first) => {
    const all = list.map((f) => f.targets.find((t) => t.id === first.id));
    if (all.includes(undefined)) return [];
    const bad = all.filter((t) => !t.lossless);
    let note = (bad[0] || first).note;
    if (bad.length && bad.length < list.length) note = `Not exact for ${bad.length} of ${list.length} files: ${note}`;
    return [{ ...first, lossless: !bad.length, note }];
  });
}

function chosen(key, list) {
  const options = shared(list);
  const picked = options.find((t) => t.id === choices.get(key));
  // Only an exact format is ever picked for you.
  const exact = options.filter((t) => t.lossless);
  return { options, target: picked || exact.find((t) => t.id === settings.prefer?.[list[0].family]) || exact[0] };
}

function targetOf(f, groupTarget) {
  const id = overrides.get(f.id) || groupTarget?.id;
  return f.targets.find((t) => t.id === id);
}

function plan() {
  const todo = [], done = [];
  let active = 0;
  for (const [key, list] of groups()) {
    if (key === "-") continue;
    const { target } = chosen(key, list);
    for (const f of list) {
      const t = targetOf(f, target), job = jobOf.get(f.id);
      if (job && ACTIVE.has(job.status)) active++;
      else if (t && !(job && job.target === t.id)) todo.push({ file: f.id, target: t.id });
      if (job && job.status === "done") done.push(job.id);
    }
  }
  return { todo, done, active };
}

// --- drawing -----------------------------------------------------------------

function schedule(wait = 300) {
  if (redraw && wait) return;
  clearTimeout(redraw);
  redraw = setTimeout(() => { redraw = null; draw(); }, wait);
}

function draw() {
  $("drop").classList.toggle("small", files.length > 0);
  $("help").hidden = files.length > 0;
  $("title").textContent = files.length ? "Drop more files" : "Drop files to convert";
  const holder = $("groups"), keep = new Set(), focus = document.activeElement?.id;
  let previous = null;
  for (const [key, list] of groups()) {
    keep.add(key);
    const signature = JSON.stringify([list.map((f) => [f.id, overrides.get(f.id)]), choices.get(key), opened.has(key)]);
    let g = drawn.get(key);
    if (!g || g.signature !== signature) {
      const scroll = g?.element.querySelector(".files")?.scrollTop || 0;
      const element = key === "-" ? drawRefused(list) : drawGroup(key, list);
      g?.element.replaceWith(element);
      g = { signature, element };
      drawn.set(key, g);
      if (!element.isConnected) holder.append(element);
      const ul = element.querySelector(".files");
      if (ul) ul.scrollTop = scroll;
    }
    if (previous ? previous.nextSibling !== g.element : holder.firstChild !== g.element) {
      previous ? previous.after(g.element) : holder.prepend(g.element);
    }
    previous = g.element;
  }
  for (const [key, g] of drawn) if (!keep.has(key)) { g.element.remove(); drawn.delete(key); }
  if (focus && document.activeElement?.id !== focus) $(focus)?.focus();
  status();
}

function pick(key, id) {
  choices.set(key, id);
  for (const f of files) if (f.format === key) overrides.delete(f.id);
  draw();
}

function toggle(key) {
  opened.has(key) ? opened.delete(key) : opened.add(key);
  draw();
}

function removeButton(f) {
  return el("button", { type: "button", className: "drop-file", ariaLabel: `Remove ${f.name}`, title: "Remove",
    onclick: () => remove(f) }, "×");
}

function drawGroup(key, list) {
  const { options, target } = chosen(key, list);
  const exact = options.filter((t) => t.lossless), near = options.filter((t) => !t.lossless);
  const picks = exact.map((t) => el("button", {
    type: "button", className: "chip", id: `pick-${key}-${t.id}`, ariaPressed: String(t.id === target?.id),
    onclick: () => pick(key, t.id) }, t.label));
  if (near.length) {
    const inexact = target && !target.lossless;
    const more = el("select", { className: "more" + (inexact ? " chosen" : ""), id: `more-${key}`,
      ariaLabel: "More formats, not exact", onchange: (e) => pick(key, e.target.value) },
      el("option", { value: "" }, "More formats"),
      ...near.map((t) => el("option", { value: t.id }, inexact && t.id === target.id ? t.label : `${t.label}: ${t.note}`)));
    more.value = inexact ? target.id : "";
    picks.push(more);
  }
  const own = list.filter((f) => overrides.has(f.id)).length;
  const note = target ? target.note + (own ? `. ${count(own)} set separately.` : "")
    : near.length ? `No exact match exists for ${list[0].label}. “More formats” shows what comes close.`
      : "These files don’t share a format. Set each one below.";
  return el("section", { className: "group", ariaLabel: `${list[0].label} files` },
    el("div", { className: "equation" },
      el("div", { className: "source" }, el("h2", {}, list[0].label),
        el("p", {}, `${count(list.length)}, ${bytes(list.reduce((n, f) => n + f.size, 0))}`)),
      el("div", { className: "sign " + (target ? (target.lossless ? "exact" : "near") : ""), ariaHidden: "true" },
        target ? (target.lossless ? "=" : "≈") : "?"),
      el("div", { className: "choices" }, ...picks,
        el("p", { className: "note " + (target ? (target.lossless ? "exact" : "near") : "") }, note))),
    el("div", { className: "group-foot" },
      el("button", { type: "button", className: "toggle", id: `toggle-${key}`, ariaExpanded: String(opened.has(key)),
        onclick: () => toggle(key) }, opened.has(key) ? "Hide files" : "Show files"),
      el("span", { className: "progress" })),
    opened.has(key) ? el("ul", { className: "files" }, ...list.map((f) => drawFile(f, target))) : null);
}

function drawFile(f, groupTarget) {
  const current = targetOf(f, groupTarget);
  const options = (exact) => f.targets.filter((t) => t.lossless === exact)
    .map((t) => el("option", { value: t.id, title: t.note }, t.label));
  const select = el("select", { id: `file-${f.id}`, ariaLabel: `Format for ${f.name}`,
    onchange: (e) => { overrides.set(f.id, e.target.value); draw(); } },
    current ? null : el("option", { value: "" }, "Pick a format"));
  const exact = options(true), near = options(false);
  if (exact.length) select.append(el("optgroup", { label: "Exact" }, ...exact));
  if (near.length) select.append(el("optgroup", { label: "More formats (not exact)" }, ...near));
  select.value = current?.id || "";
  const li = el("li", {},
    el("span", { className: "name", title: f.name }, f.name, el("small", {}, bytes(f.size))),
    select, removeButton(f), el("span", { className: "state" }));
  li.dataset.file = f.id;
  return li;
}

function drawRefused(list) {
  return el("section", { className: "group", ariaLabel: "Files that can’t be converted" },
    el("div", { className: "source" }, el("h2", {}, "Can’t convert"),
      el("p", {}, `${count(list.length)}. The rest aren’t affected.`)),
    el("ul", { className: "files" }, ...list.map((f) => el("li", {},
      el("span", { className: "name", title: f.name }, f.name, el("small", {}, bytes(f.size))),
      el("span"), removeButton(f), el("span", { className: "state failed" }, f.error)))));
}

/** Progress only. Leaves the controls alone so an open menu isn't closed. */
function status() {
  const { todo, done, active } = plan();
  const bad = [...jobOf.values()].filter((j) => j.status === "failed").length;
  for (const [key, list] of groups()) {
    if (key === "-") continue;
    const g = drawn.get(key);
    if (!g) continue;
    const jobs = list.map((f) => jobOf.get(f.id)).filter(Boolean);
    const n = (s) => jobs.filter((j) => j.status === s).length;
    const changed = jobs.filter((j) => j.result === "changed").length;
    g.element.querySelector(".progress").textContent = !jobs.length ? "" : [
      `${n("done")} of ${count(list.length)} converted`,
      changed && `${changed} not exact`, n("failed") && `${n("failed")} failed`].filter(Boolean).join(", ");
    for (const li of g.element.querySelectorAll("li[data-file]")) fileState(li, jobOf.get(li.dataset.file));
  }
  $("bar").hidden = !files.length;
  $("count-convert").textContent = active || "";
  $("convert").disabled = !todo.length;
  $("convert").textContent = todo.length ? `Convert ${count(todo.length)}` : "Convert";
  $("open").hidden = !done.length || active > 0;
  $("summary").textContent = active ? `Converting, ${active.toLocaleString()} to go`
    : [done.length && `${count(done.length)} converted`, bad && `${bad} failed`].filter(Boolean).join(", ");
}

function fileState(li, job) {
  const node = li.querySelector(".state"), mark = job ? `${job.id}${job.status}` : "";
  if (node.dataset.mark === mark) return;
  node.dataset.mark = mark;
  node.className = "state";
  node.replaceChildren();
  if (!job) return;
  if (job.status === "waiting") node.append("Waiting");
  if (job.status === "working") node.append("Converting…");
  if (job.status === "failed") { node.classList.add("failed"); node.append(job.message); }
  if (job.status === "done") {
    const sign = { lossless: ["exact", "= Checked, exact match. "], changed: ["near", `≈ ${job.message} `],
      lossy: ["near", `≈ ${job.message}. `] }[job.result];
    node.append(el("span", { className: sign[0] }, sign[1]),
      el("button", { type: "button", className: "link", onclick: () => act("show", { job: job.id }) }, `Show ${job.name}`));
  }
}

// --- actions -----------------------------------------------------------------

function remove(f) {
  overrides.delete(f.id);
  act("remove", { ids: [f.id] });
}

function clear() {
  for (const m of [choices, overrides, opened, failed]) m.clear();
  complain(null);
  act("remove");
}

function convert() {
  const { todo } = plan();
  if (!todo.length) return;
  $("convert").disabled = true;
  complain(null);
  act("convert", { items: todo });
}

$("pick").onclick = () => act("pick");
$("pick-folder").onclick = () => act("pick", { folder: true });
$("convert").onclick = convert;
$("clear").onclick = clear;
$("open").onclick = () => act("show");

// The window reads the dropped files' locations itself; this only shows where to aim.
let depth = 0;
const over = (on) => { for (const d of document.querySelectorAll(".drop-here")) d.classList.toggle("over", on); };
// Pages being moved around on the PDF page are drags too, but not of files.
const inside = (e) => e.dataTransfer?.types.includes("text/x-pages");
addEventListener("dragenter", (e) => { if (inside(e)) return; e.preventDefault(); depth++; over(true); });
addEventListener("dragleave", (e) => { if (inside(e)) return; if (--depth <= 0) { depth = 0; over(false); } });
addEventListener("dragover", (e) => { if (!inside(e)) e.preventDefault(); });
addEventListener("drop", (e) => { e.preventDefault(); depth = 0; over(false); });


/** Take in what changed. True if files arrived, so the app can turn to this page. */
export function update(news) {
  const before = known;
  if (news.files) {
    known = news.files.length;
    files = news.files.filter((f) => f.ready);
    const reading = news.files.length - files.length;
    $("uploading").hidden = !reading;
    $("uploading").textContent = `Reading files: ${files.length.toLocaleString()} of ${news.files.length.toLocaleString()}`;
    schedule(reading ? 300 : 0);
  }
  if (news.jobs) {
    jobOf.clear();
    for (const job of news.jobs) jobOf.set(job.file, job);
    for (const f of files) {
      const job = jobOf.get(f.id);
      if (job?.status === "failed" && !failed.has(job.id)) { failed.add(job.id); opened.add(f.format); schedule(0); }
    }
    status();
  }
  return known > before;
}
export { draw };
