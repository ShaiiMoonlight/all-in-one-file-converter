// Trim: one file open at a time, with a player and a timeline to cut by.
import { polish } from "./glass.js";
import { $, ACTIVE, act, bytes, call, complain, count, cross, el, face, icon, playing, segments, thumb } from "./common.js";

let files = [], open = "", editor = null;
const marks = new Map();   // file id -> { start, end, exact }, kept while you look at another file

/** 1:02:03.4, always with tenths. */
function clock(s) {
  const t = Math.round(s * 10), h = Math.floor(t / 36000), m = Math.floor(t / 600) % 60, rest = (t % 600) / 10;
  return `${h ? `${h}:${String(m).padStart(2, "0")}` : m}:${rest.toFixed(1).padStart(4, "0")}`;
}

function parse(text) {
  const parts = text.trim().replace(",", ".").split(":");
  if (!parts.length || parts.length > 3 || parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return NaN;
  return parts.reduce((total, p) => total * 60 + Number(p), 0);
}

const spoken = (s) => `${Math.floor(s / 60)} minutes ${(s % 60).toFixed(1)} seconds`;

class Editor {
  constructor(f) {
    this.f = f;
    this.gone = false;
    this.at = 0;
    this.early = 0;
    this.m = marks.get(f.id) || { start: 0, end: f.seconds, exact: true };
    marks.set(f.id, this.m);
    const slider = (which, label) => el("input", { type: "range", id: `trim-${which}`, min: 0, max: f.seconds, step: 0.1, value: this.m[which],
      ariaLabel: label, oninput: (e) => this.set(which, Number(e.target.value), true) });
    const typed = (which, label) => el("label", { className: "when" }, label, el("span", {},
      el("input", { type: "text", id: `trim-${which}-typed`, autocomplete: "off", onchange: (e) => this.typed(which, e.target) }),
      el("button", { type: "button", className: "button second slim", id: `trim-${which}-here`, onclick: () => this.set(which, this.at) }, which === "start" ? "Start here" : "End here")));
    this.player = el(f.video ? "video" : "audio", { src: playing(f.id), preload: "auto", playsInline: true,
      onerror: () => this.still(), onloadedmetadata: () => { if (f.video && !this.player.videoWidth) this.still(); },
      ontimeupdate: () => this.follow(), onplay: () => this.label(), onpause: () => this.label() });
    this.screen = f.video ? el("div", { className: "screen" }, this.player) : el("div", { className: "screen sound" }, face("trim", f.id, "", true, 1600), this.player);
    this.screen.prepend(f.video ? el("img", { src: thumb("trim", f.id), alt: "", className: "behind", onerror: (e) => e.target.remove() }) : "");
    this.pieces = el("div", { className: f.video ? "pieces" : "pieces sound", onclick: (e) => {
      const box = this.pieces.getBoundingClientRect();
      this.seek(Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)) * f.seconds);
    } });
    this.before = el("div", { className: "away" });
    this.after = el("div", { className: "away after" });
    this.kept = el("div", { className: "kept" });
    this.line = el("div", { className: "now" });
    this.low = slider("start", "Start");
    this.high = slider("end", "End");
    this.play = el("button", { type: "button", className: "play", id: "trim-play", ariaLabel: "Play", title: "Play", onclick: () => this.toggle() }, icon("play"));
    this.time = el("span", { className: "clock" });
    this.note = el("p", { className: "note", role: "status" });
    this.how = el("div");
    this.go = el("button", { type: "button", className: "button solid", id: "trim-go", onclick: () => this.trim() }, "Save this part");
    this.length = el("span", { className: "length" });
    this.result = el("div", { className: "state-box trim-result" });
    this.element = el("div", { className: "stage", role: "group", ariaLabel: f.name }, this.screen,
      el("div", { className: "lens panel" },
        el("div", { className: "panel-row" }, this.play,
          el("div", { className: "timeline" }, this.pieces, this.before, this.after, this.kept, this.line, this.low, this.high), this.go),
        el("div", { className: "panel-row wraps" }, typed("start", "Start"), typed("end", "End"), f.video ? this.how : null,
          el("div", { className: "facts" }, el("p", {}, this.time, ". ", this.length, "."), this.note, this.result))));
    call("GET", `/api/strip?id=${f.id}`).then(({ pictures }) => {
      this.pieces.replaceChildren(...pictures.filter(Boolean).map((src) => el("img", { src, alt: "" })));
    }).catch(() => {});
    this.drawHow();
    queueMicrotask(() => { this.show(); this.aim(0); this.state(f.job); });
  }

  part(id) { return this.element.querySelector(`#${id}`); }

  /** The window can't play every format. Show a picture of each moment instead. */
  still() {
    if (this.picture || this.gone) return;
    this.play.hidden = true;
    this.player.removeAttribute("src");
    if (!this.f.video) return;
    this.picture = el("img", { alt: "" });
    this.screen.replaceChildren(...this.screen.querySelectorAll(".behind"), this.picture, el("p", {}, "This video can’t be played here, so you’ll see still pictures. Trimming works as usual."));
    this.look();
  }

  look() {
    clearTimeout(this.looking);
    this.looking = setTimeout(async () => {
      const at = Math.min(this.at, this.f.seconds - 0.1);
      const r = await call("GET", `/api/frame?id=${this.f.id}&at=${at.toFixed(2)}`).catch(() => null);
      if (r?.pictures[0] && !this.gone) this.picture.src = r.pictures[0];
    }, 120);
  }

  seek(t) {
    this.at = Math.max(0, Math.min(this.f.seconds, t));
    if (this.picture) this.look();
    else if (this.player.src) this.player.currentTime = this.at;
    this.show();
  }

  follow() {
    if (this.picture || !this.player.src) return;
    this.at = this.player.currentTime;
    if (!this.player.paused && this.at >= this.m.end) { this.player.pause(); this.at = this.m.end; }
    this.show();
  }

  toggle() {
    if (!this.player.paused) return this.player.pause();
    if (this.at < this.m.start || this.at >= this.m.end - 0.15) this.seek(this.m.start);
    this.player.play().catch(() => {});
    const step = () => { if (this.gone || this.player.paused) return; this.follow(); requestAnimationFrame(step); };
    requestAnimationFrame(step);
  }

  label() {
    this.play.ariaLabel = this.play.title = this.player.paused ? "Play" : "Pause";
    this.play.replaceChildren(icon(this.player.paused ? "play" : "pause"));
  }

  typed(which, input) {
    const t = parse(input.value);
    if (Number.isNaN(t)) { complain(new Error("Type a time such as 1:25 or 1:25.5.")); this.show(); return; }
    complain(null);
    this.set(which, t, true);
    input.value = clock(this.m[which]);
  }

  set(which, t, look = false) {
    const gap = 0.1, { start, end } = this.m;
    this.m[which] = which === "start" ? Math.max(0, Math.min(t, end - gap)) : Math.min(this.f.seconds, Math.max(t, start + gap));
    if (look) { this.player.pause(); this.seek(this.m[which]); } else this.show();
    if (which === "start") this.aim();
    this.state(this.f.job);
  }

  /** Ask where an exact copy would really begin. */
  aim(wait = 250) {
    if (!this.f.video) return this.explain();
    clearTimeout(this.aiming);
    const start = this.m.start;
    this.early = start > 0 ? null : 0;
    this.explain();
    if (!start) return;
    this.aiming = setTimeout(async () => {
      const r = await call("POST", "/api/cut-point", { file: this.f.id, start }).catch(() => null);
      if (this.gone || this.m.start !== start) return;
      this.early = r ? start - r.at : null;
      this.explain();
    }, wait);
  }

  explain() {
    const { exact, start } = this.m, good = !this.f.video || exact;
    this.note.className = `note ${good ? "exact" : "near"}`;
    this.note.textContent = !this.f.video ? "= Cut without losing anything."
      : !exact ? "≈ Starts exactly there. Compressed again at high quality."
        : this.early === null ? "= Nothing is lost. Finding the nearest starting point…"
          : this.early < 0.1 ? "= Nothing is lost, and it starts right there."
            : `= Nothing is lost. Starts at ${clock(start - this.early)}, ${this.early.toFixed(1)} seconds early.`;
  }

  drawHow() {
    this.how.replaceChildren(segments("How to cut", "trim-how", [["exact", "Exact copy"], ["sharp", "To the split second"]], this.m.exact ? "exact" : "sharp",
      (v) => { this.m.exact = v === "exact"; this.drawHow(); this.explain(); this.state(this.f.job); this.part(`trim-how-${v}`).focus(); }));
  }

  show() {
    const { start, end } = this.m, total = this.f.seconds, share = (t) => `${(t / total) * 100}%`;
    this.before.style.width = share(start);
    this.after.style.width = share(total - end);
    this.kept.style.left = share(start);
    this.kept.style.right = share(total - end);
    this.line.style.left = share(Math.min(this.at, total));
    this.low.value = start;
    this.high.value = end;
    this.low.style.zIndex = start > total / 2 ? 1 : 0;   // so neither handle can trap the other
    this.low.setAttribute("aria-valuetext", spoken(start));
    this.high.setAttribute("aria-valuetext", spoken(end));
    for (const which of ["start", "end"]) {
      const input = this.part(`trim-${which}-typed`);
      if (document.activeElement !== input) input.value = clock(this.m[which]);   // not while someone is typing
    }
    this.time.textContent = `${clock(this.at)} of ${clock(total)}`;
    const job = this.f.job;
    this.length.textContent = `Keeps ${clock(end - start)}`;
    this.go.disabled = Boolean(job && ACTIVE.has(job.status)) || (start === 0 && end >= total);
  }

  state(job) {
    this.f.job = job;
    const same = job && Math.abs(job.cut[0] - this.m.start) < 0.01 && Math.abs(job.cut[1] - this.m.end) < 0.01 && (!this.f.video || job.cut[2] === this.m.exact);
    this.result.replaceChildren(...(job && (same || ACTIVE.has(job.status)) ? outcome(this.f, "open") : []));
    this.note.hidden = this.result.childElementCount > 0;
    this.show();
  }

  trim() {
    complain(null);
    this.player.pause();
    this.go.disabled = true;
    act("trim", { file: this.f.id, ...this.m });
  }

  close() {
    this.gone = true;
    clearTimeout(this.aiming);
    clearTimeout(this.looking);
    this.player.pause();
    this.player.removeAttribute("src");   // lets go of the file
    this.player.load();
  }
}

function outcome(f, where) {
  const job = f.job;
  if (!job || job.status === "stopped") return [];
  if (job.status === "waiting") return [el("p", {}, "Waiting")];
  if (job.status === "working") return [el("progress", { max: 1, ...(job.share && { value: job.share }), ariaLabel: `Trimming ${f.name}` }),
    el("p", { className: "says" }, job.share ? `Trimming, ${Math.floor(job.share * 100)}%` : "Trimming…")];
  if (job.status === "failed") return [el("p", { className: "near" }, job.message)];
  const exact = job.result === "lossless";
  return [el("p", { className: exact ? "exact" : "near" }, `${exact ? "=" : "≈"} Saved. ${job.message}.`),
    el("button", { type: "button", className: "link", id: `trim-show-${where}-${f.id}`, onclick: () => act("show", { page: "trim", job: job.id }) }, "Show in folder")];
}

function turnTo(id) {
  editor?.close();
  editor = null;
  open = id;
  draw();
}

/** Every file in a strip along the top, so it's one press to work on another. */
function draw() {
  const ready = files.filter((f) => f.ready), good = ready.filter((f) => !f.error), reading = files.length - ready.length;
  $("drop-trim").hidden = files.length > 0;
  $("trim-files").hidden = !files.length;
  $("trim-reading").textContent = reading ? `Reading ${count(reading)}…` : "";
  if (!good.some((f) => f.id === open)) { editor?.close(); editor = null; open = good[0]?.id || ""; }
  const current = good.find((f) => f.id === open), stage = $("trim-stage");
  if (!current) stage.replaceChildren();
  else if (!editor) { editor = new Editor(current); stage.replaceChildren(editor.element); polish(); }
  else { editor.state(current.job); }
  const focus = document.activeElement?.closest("[id]")?.id, holder = $("trim-files"), had = new Map([...holder.children].map((c) => [c.dataset.file, c]));
  for (const f of files) {
    const isOpen = f.id === open, sign = JSON.stringify([f, isOpen]), old = had.get(f.id);
    had.delete(f.id);
    if (old?.dataset.sign === sign) continue;
    const says = !f.ready ? ["", "Reading…"] : f.error ? ["near", f.error] : brief(f);
    const words = el("span", { className: "words" }, el("span", { className: "name" }, f.name), el("small", { className: says[0] }, says[1]));
    const card = el("div", { className: `glass reel-file${isOpen ? " on" : ""}`, title: f.name },
      f.ready && !f.error ? el("button", { type: "button", className: "reel-open", id: `trim-open-${f.id}`, ariaLabel: `Trim ${f.name}`, ariaPressed: String(isOpen), onclick: () => turnTo(f.id) },
        face("trim", f.id, ""), words) : el("div", { className: "reel-open" }, words),
      cross({ id: `trim-drop-${f.id}`, ariaLabel: `Remove ${f.name}`,
        onclick: () => { if (isOpen) { editor?.close(); } marks.delete(f.id); act("remove", { page: "trim", ids: [f.id] }); } }));
    if (old) card.querySelector(".face")?.replaceWith(old.querySelector(".face") || card.querySelector(".face"));
    card.dataset.file = f.id;
    card.dataset.sign = sign;
    old ? old.replaceWith(card) : holder.append(card);
  }
  for (const c of had.values()) c.remove();
  if (focus && document.activeElement?.id !== focus) $(focus)?.focus({ preventScroll: true });
  $("count-trim").textContent = files.filter((f) => f.job && ACTIVE.has(f.job.status)).length || "";
}

function brief(f) {
  const job = f.job;
  if (job?.status === "waiting") return ["", "Waiting"];
  if (job?.status === "working") return ["", `Trimming${job.share ? `, ${Math.floor(job.share * 100)}%` : "…"}`];
  if (job?.status === "failed") return ["near", "Didn’t work"];
  if (job?.status === "done") return job.result === "lossless" ? ["exact", "= Saved"] : ["near", "≈ Saved"];
  return ["", `${clock(f.seconds)}, ${bytes(f.size)}`];
}

export function update(news) {
  const before = new Set(files.map((f) => f.id));
  files = news;
  // A file that just arrived is the one to work on.
  const fresh = files.find((f) => f.ready && !f.error && !seen.has(f.id));
  for (const f of files) if (f.ready) seen.add(f.id);
  if (fresh && !before.has(open)) { editor?.close(); editor = null; open = fresh.id; }
  draw();
}
const seen = new Set();

export function leave() { editor?.player.pause(); }

$("pick-trim").onclick = () => act("pick");
