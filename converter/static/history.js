// History: what was made, newest first.
import { $, act, call, complain, el, settings } from "./common.js";

function day(seconds) {
  const d = new Date(seconds * 1000), today = new Date();
  const ago = Math.round((new Date(today).setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long",
    ...(d.getFullYear() !== today.getFullYear() && { year: "numeric" }) });
}

function row(i) {
  const sign = i.result === "lossless" ? ["exact", "=", "Exact"] : ["near", "≈", "Not exact"];
  const time = new Date(i.when * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return el("li", {}, el("b", { className: sign[0], title: sign[2], ariaLabel: sign[2], role: "img" }, sign[1]),
    el("div", {}, el("p", { className: "name", title: i.path }, i.name),
      el("p", { className: "address", title: i.folder }, `${{ downloaded: "Downloaded", compressed: "Compressed", trimmed: "Trimmed",
        joined: "Joined", split: "Split", edited: "Edited", shrunk: "Made smaller" }[i.what] || "Converted"} from ${i.source}, ${time}`)),
    el("button", { type: "button", className: "link", ariaLabel: `Show ${i.name} in its folder`, onclick: () => act("show", { history: i.id }) }, "Show"));
}

export async function open() {
  let items;
  try { items = await call("GET", "/api/history"); } catch (e) { return complain(e); }
  const days = new Map();
  for (const i of items) {
    const d = day(i.when);
    days.has(d) ? days.get(d).push(i) : days.set(d, [i]);
  }
  $("forget").hidden = !items.length;
  $("past").replaceChildren(...items.length ? [...days].map(([name, list]) =>
    el("section", { className: "group" }, el("h2", {}, name), el("ul", { className: "past" }, ...list.map(row))))
    : [el("p", { className: "empty" }, settings.history ? "Everything you make or download will be listed here."
      : "History is turned off in Settings.")]);
}

$("forget").onclick = async () => { await act("forget"); open(); };
