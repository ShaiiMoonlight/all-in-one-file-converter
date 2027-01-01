// Convert: every file as a picture or a row, with what it will become.
import { $, ACTIVE, act, bytes, call, complain, count, cross, el, face, icon, setSettings, settings, thumb } from "./common.js";

let files = [];                // as the program last described them
const choices = new Map();     // source format -> chosen target
const overrides = new Map();   // file id -> target chosen for that file alone
const jobOf = new Map();       // file id -> its job
const drawn = new Map();       // file id -> { signature, element }
const MANY = 24;               // more than this and a list is easier to read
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

const asList = () => settings.view === "list" || (settings.view !== "pictures" && files.length > MANY);

function draw() {
  const list = asList(), holder = $("files"), focus = document.activeElement?.closest("[id]")?.id, keep = new Set(files.map((f) => f.id)), alone = files.length === 1;
  $("drop").hidden = known > 0;
  holder.hidden = !files.length;
  holder.className = `files ${list ? "as-list" : `as-pictures n${Math.min(files.length, 4)}`}`;
  $("view").replaceChildren(icon(list ? "grid" : "rows"));
  $("view").ariaLabel = $("view").title = list ? "Show as pictures" : "Show as a list";
  for (const [id, d] of drawn) if (!keep.has(id)) { d.element.remove(); drawn.delete(id); }
  const targets = new Map();
  for (const [key, members] of groups()) if (key !== "-") targets.set(key, chosen(key, members).target);
  let previous = null;
  for (const f of files) {
    const target = targetOf(f, targets.get(f.format)), signature = `${target?.id} ${alone && !list}`;
    let d = drawn.get(f.id);
    if (!d || d.signature !== signature) {
      const element = tile(f, target, alone && !list);
      d?.element.replaceWith(element);
      d = { signature, element };
      drawn.set(f.id, d);
    }
    if (previous ? previous.nextSibling !== d.element : holder.firstChild !== d.element) {
      previous ? previous.after(d.element) : holder.prepend(d.element);
    }
    previous = d.element;
  }
  drawTypes();
  if (focus && document.activeElement?.id !== focus) $(focus)?.focus({ preventScroll: true });
  status();
}

/** A menu of formats, with what is exact kept apart from what isn't. */
function menu(id, label, options, current, onpick, hint = "Format") {
  const list = (exact) => options.filter((t) => t.lossless === exact).map((t) => el("option", { value: t.id, title: t.note }, t.label));
  const select = el("select", { id, ariaLabel: label, className: `format ${current ? "" : "unset"}`, title: current?.note || "", onchange: (e) => onpick(e.target.value) },
    current ? null : el("option", { value: "", hidden: true }, hint));
  const exact = list(true), near = list(false);
  if (exact.length) select.append(el("optgroup", { label: "= Nothing lost" }, ...exact));
  if (near.length) select.append(el("optgroup", { label: "≈ Not exact" }, ...near));
  select.value = current?.id || "";
  return select;
}

/** One choice for every file of a type, when there are several. */
function drawTypes() {
  const several = groups().filter(([key, list]) => key !== "-" && list.length > 1);
  const signature = JSON.stringify(several.map(([key, list]) => [key, list.length, choices.get(key), list.filter((f) => overrides.has(f.id)).length, settings.prefer, shared(list).length]));
  $("types").hidden = !several.length;
  if ($("types").dataset.signature === signature) return;
  $("types").dataset.signature = signature;
  $("types").replaceChildren(...several.map(([key, list]) => {
    const { options, target } = chosen(key, list), own = list.filter((f) => overrides.has(f.id)).length;
    return el("div", { className: "type", title: target?.note || "" }, el("span", {}, `${list.length.toLocaleString()} ${list[0].label}`),
      options.length ? menu(`type-${key}`, `Format for all ${list[0].label} files`, options, target, (id) => pick(key, id), "Pick a format") : el("small", {}, "Set one by one"),
      own ? el("small", {}, `${own.toLocaleString()} set separately`) : null);
  }));
}

function pick(key, id) {
  choices.set(key, id);
  for (const f of files) if (f.format === key) overrides.delete(f.id);
  draw();
}

function tile(f, target, alone) {
  const pictured = Boolean(f.picture), picture = face("convert", f.id, f.label || "?", pictured, alone ? 1600 : 640);
  const element = el("article", { className: `tile ${pictured && f.family !== "audio" ? "photo" : "plain"}${f.family === "document" ? " page-top" : ""}`, ariaLabel: f.name }, picture,
    el("div", { className: "about" }, el("h2", { title: f.name }, f.name), el("p", { className: "state" })),
    el("span", { className: "size" }, bytes(f.size)), el("span", { className: "from" }, f.label),
    el("div", { className: "does" }, f.targets.length ? menu(`file-${f.id}`, `Format for ${f.name}`, f.targets, target,
      (id) => { overrides.set(f.id, id); draw(); }) : null),
    cross({ id: `drop-${f.id}`, ariaLabel: `Remove ${f.name}`, onclick: () => remove(f) }));
  picture.querySelector("img")?.addEventListener("error", () => element.classList.replace("photo", "plain"));
  if (alone && element.classList.contains("photo")) picture.prepend(el("img", { src: thumb("convert", f.id), alt: "", className: "behind" }));
  return element;
}

/** What has happened to each file. Leaves the menus alone so an open one isn't closed. */
function status() {
  const { todo, done, active } = plan();
  const bad = [...jobOf.values()].filter((j) => j.status === "failed").length, reading = known - files.length;
  const targets = new Map(groups().map(([key, list]) => [key, key === "-" ? null : chosen(key, list).target]));
  for (const f of files) {
    const d = drawn.get(f.id);
    if (d) fileState(d.element, f, jobOf.get(f.id), targetOf(f, targets.get(f.format)));
  }
  $("bar").hidden = !known;
  $("count-convert").textContent = active || "";
  $("convert").disabled = !todo.length;
  $("convert").textContent = todo.length ? `Convert ${count(todo.length)}` : "Convert";
  $("open").hidden = !done.length || active > 0;
  const refused = files.filter((f) => !f.targets.length).length;
  $("summary").textContent = reading ? `Reading ${files.length.toLocaleString()} of ${known.toLocaleString()}` : active ? `Converting, ${active.toLocaleString()} to go`
    : [done.length && `${done.length.toLocaleString()} converted`, bad && `${bad} failed`, refused && `${refused} can’t be converted`].filter(Boolean).join(", ") || count(files.length);
}

function fileState(node, f, job, target) {
  const busy = job && ACTIVE.has(job.status), fits = job && !(job.status === "done" && target && job.target !== target.id);
  const mark = [job?.id, job?.status, job?.share, fits, target?.id].join();
  if (node.dataset.mark === mark) return;
  node.dataset.mark = mark;
  const line = node.querySelector(".state"), does = node.querySelector(".does"), say = (kind, text) => { line.className = `state ${kind}`; line.textContent = line.title = text; };
  does.querySelector(".made, .share")?.remove();
  node.classList.toggle("busy", Boolean(busy));
  frost(node, f, job, busy);
  if (f.error) return say("near", f.error);
  if (!job || !fits) {
    return !target ? say("near", f.targets.some((t) => t.lossless) ? "Pick a format" : "≈ No exact format")
      : target.lossless ? say("exact", "= Nothing lost") : say("near", `≈ ${target.note}`);
  }
  const label = f.targets.find((t) => t.id === job.target)?.label || "";
  if (job.status === "waiting") say("", "Waiting");
  if (job.status === "working") {
    say("", job.share >= 1 ? "Checking the result" : `Converting to ${label}`);
    if (job.share > 0 && job.share < 1) does.append(el("span", { className: "share" }, `${Math.floor(job.share * 100)}%`));
  }
  if (job.status === "failed") say("near", job.message);
  if (job.status === "done") {
    job.result === "lossless" ? say("exact", "= Saved, exact match") : say("near", `≈ Saved. ${job.message}`);
    does.append(el("button", { type: "button", className: "made", id: `show-${f.id}`, title: `Show ${job.name} in its folder`, ariaLabel: `Show ${job.name} in its folder`,
      onclick: () => act("show", { job: job.id }) }, icon("done"), "Show"));
  }
}

/** A file is frosted over until it's converted, and clears from the left as it goes. */
function frost(node, f, job, busy) {
  let sheet = node.querySelector(".frost");
  if (busy && !sheet) {
    const picture = node.querySelector(".face > img:last-child");
    sheet = picture && node.classList.contains("photo") ? el("img", { src: picture.src, alt: "", className: "frost" }) : el("div", { className: "frost" });
    node.querySelector(".face").after(sheet);
  }
  if (!sheet) return;
  sheet.style.setProperty("--cleared", `${busy ? (job.share || 0) * 100 : 100}%`);
  if (!busy) setTimeout(() => { if (!node.classList.contains("busy")) sheet.remove(); }, 450);
}

// --- actions -----------------------------------------------------------------

function remove(f) {
  overrides.delete(f.id);
  act("remove", { ids: [f.id] });
}

function clear() {
  for (const m of [choices, overrides]) m.clear();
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
$("view").onclick = async () => {
  if (!await act("settings", { view: asList() ? "pictures" : "list" })) return;
  setSettings(await call("GET", "/api/settings"));
  draw();
};

// The window reads the dropped files' locations itself; this only shows where to aim.
let depth = 0;
const over = (on) => document.body.classList.toggle("dropping", on);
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
    schedule(known - files.length ? 300 : 0);
  }
  if (news.jobs) {
    jobOf.clear();
    for (const job of news.jobs) jobOf.set(job.file, job);
    status();
  }
  return known > before;
}
export { draw };
