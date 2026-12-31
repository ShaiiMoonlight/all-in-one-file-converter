// Compress: one size for everything on the list.
import { $, ACTIVE, act, bytes, complain, count, el, keepingFocus } from "./common.js";

const SIZES = [5, 10, 20, 50, 100];
let files = [], limit = 0, own = false;
const drawn = new Map();   // file id -> { signature, element }

// Never rounded up, so that 4.99 MB doesn’t look like it missed 5.
const exactly = (n) => n < 1e6 ? bytes(n) : `${(Math.floor(n / 1e4) / 100).toLocaleString()} MB`;
const setLimit = (megabytes) => act("limit", { megabytes });

function typed(e) {
  const n = Number(e.target.value.replace(",", "."));
  if (n >= 0.1 && n <= 100000) { complain(null); setLimit(n); }
  else complain(new Error("Type a size in MB, such as 25."));
}

function drawLimit() {
  const custom = own || !SIZES.includes(limit);
  keepingFocus(() => $("limit").replaceChildren(el("section", { className: "group", ariaLabelledby: "limit-title" },
    el("h2", { id: "limit-title", className: "small-title" }, "Keep each file under"),
    el("div", { className: "choices sizes" },
      ...SIZES.map((n) => el("button", { type: "button", className: "chip size", id: `limit-${n}`, ariaPressed: String(!custom && n === limit),
        onclick: () => { own = false; drawLimit(); setLimit(n); } }, `${n} MB`)),
      el("button", { type: "button", className: "chip size", id: "limit-own", ariaPressed: String(custom),
        onclick: () => { own = true; drawLimit(); $("limit-typed").select(); } }, "Other size"),
      custom ? el("label", { className: "typed" }, el("input", { type: "text", inputMode: "decimal", id: "limit-typed", value: String(limit),
        ariaLabel: "Size in megabytes", onchange: typed }), "MB") : null,
      el("p", { className: "note" }, "Under 10 MB is safe for almost any email.")))));
}

function row(f) {
  const job = f.job, busy = job && ACTIVE.has(job.status), parts = [];
  if (f.error) parts.push(el("p", { className: "near" }, f.error));
  else if (busy) {
    if (job.status === "waiting") parts.push(el("p", {}, "Waiting"));
    else parts.push(el("progress", { max: 1, ...(job.share && { value: job.share }), ariaLabel: `Compressing ${f.name}` }),
      el("p", { className: "says" }, job.share ? `Compressing, ${Math.floor(job.share * 100)}%` : "Compressing…"));
  } else if (job?.current && job.status === "done") {
    const exact = job.result === "lossless";
    parts.push(el("p", { className: exact ? "exact" : "near" }, `${exact ? "=" : "≈"} Now ${exactly(job.size)}. ${job.message}.`),
      el("button", { type: "button", className: "link", id: `small-show-${f.id}`, onclick: () => act("show", { page: "compress", job: job.id }) }, "Show in folder"));
  } else if (job?.current && job.status === "failed") parts.push(el("p", { className: "near" }, job.message));
  else parts.push(el("p", { className: f.state === "tight" ? "near" : "" }, f.text));
  return el("li", {},
    el("span", { className: "name", title: f.name }, f.name, el("small", {}, bytes(f.size))),
    el("button", { type: "button", className: "drop-file", id: `small-drop-${f.id}`, title: busy ? "Stop and remove" : "Remove",
      ariaLabel: `${busy ? "Stop and remove" : "Remove"} ${f.name}`, onclick: () => act("remove", { page: "compress", ids: [f.id] }) }, "×"),
    el("div", { className: "state-box" }, ...parts));
}

function draw() {
  const ready = files.filter((f) => f.ready);
  $("drop-compress").classList.toggle("small", files.length > 0);
  $("title-compress").textContent = files.length ? "Drop more files" : "Drop files to make smaller";
  $("small-help").hidden = files.length > 0;
  keepingFocus(() => {
    let list = $("small-files").querySelector("ul");
    if (!ready.length) { $("small-files").replaceChildren(); drawn.clear(); return; }
    if (!list) $("small-files").replaceChildren(el("section", { className: "group", ariaLabel: "Files to compress" }, list = el("ul", { className: "small-list" })));
    const keep = new Set(ready.map((f) => f.id));
    for (const [id, d] of drawn) if (!keep.has(id)) { d.element.remove(); drawn.delete(id); }
    for (const f of ready) {
      const signature = JSON.stringify(f), d = drawn.get(f.id);
      if (d?.signature === signature) continue;
      const element = row(f);
      d ? d.element.replaceWith(element) : list.append(element);
      drawn.set(f.id, { signature, element });
    }
  });
  const jobs = ready.map((f) => f.job).filter(Boolean), n = (s) => jobs.filter((j) => j.status === s).length;
  const active = n("waiting") + n("working"), todo = ready.filter((f) => f.todo).length, reading = files.length - ready.length;
  $("count-compress").textContent = active || "";
  $("small-bar").hidden = !files.length;
  $("small-start").disabled = !todo;
  $("small-start").textContent = todo ? `Compress ${count(todo)}` : "Compress";
  $("small-open").hidden = !n("done") || active > 0;
  $("small-summary").textContent = reading ? `Reading ${count(reading)}…` : active ? `Compressing, ${active.toLocaleString()} to go`
    : [n("done") && `${count(n("done"))} compressed`, n("failed") && `${n("failed")} failed`].filter(Boolean).join(", ");
}

export function update(news) {
  files = news.files;
  if (news.limit !== limit) { limit = news.limit; drawLimit(); }
  draw();
}

$("pick-compress").onclick = () => act("pick");
$("pick-compress-folder").onclick = () => act("pick", { folder: true });
$("small-start").onclick = () => { $("small-start").disabled = true; complain(null); act("compress"); };
$("small-clear").onclick = () => { complain(null); act("remove", { page: "compress" }); };
$("small-open").onclick = () => act("show", { page: "compress" });
