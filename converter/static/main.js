// Turns the pages and keeps them in step with the program.
import { $, act, call, complain, onAct, setSettings, settings } from "./common.js";
import * as convert from "./convert.js";
import * as compress from "./compress.js";
import * as download from "./download.js";
import * as past from "./history.js";
import * as pdf from "./pdf.js";
import * as options from "./settings.js";
import * as trim from "./trim.js";

const pages = { convert, compress, trim, pdf, download, history: past, settings: options };
let now = "", filesVersion = 0, jobsVersion = 0, linksVersion = 0, appVersion = 0, smallVersion = "", trimVersion = "", pdfVersion = "";

export function go(name) {
  if (name === now) return;
  pages[now]?.leave?.();
  now = name;
  for (const p of document.querySelectorAll(".page")) p.hidden = p.id !== `page-${name}`;
  for (const b of document.querySelectorAll("[data-go]")) {
    b.dataset.go === name ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
  pages[name].open?.();
  call("POST", "/api/page", { page: name }).catch(complain);   // dropped files go to the page that is showing
}

async function refresh() {
  const news = await call("GET", `/api/state?files=${filesVersion}&jobs=${jobsVersion}&links=${linksVersion}&app=${appVersion}&small=${smallVersion}&trim=${trimVersion}&pdf=${pdfVersion}`);
  filesVersion = news.filesVersion ?? filesVersion;
  jobsVersion = news.jobsVersion ?? jobsVersion;
  linksVersion = news.linksVersion ?? linksVersion;
  appVersion = news.appVersion ?? appVersion;
  smallVersion = news.smallVersion ?? smallVersion;
  if (news.small) compress.update(news.small);
  trimVersion = news.trimVersion ?? trimVersion;
  if (news.trim) trim.update(news.trim);
  pdfVersion = news.pdfVersion ?? pdfVersion;
  if (news.pdf) pdf.update(news.pdf);
  if (news.app) newVersion(news.app);
  if (convert.update(news)) go("convert");   // files came from Explorer, a drop, or a finished download
  if (news.links) download.update(news.links);
}

function newVersion({ state, version, share }) {
  $("app-update").hidden = !state;
  $("app-update").disabled = state !== "available";
  $("app-update-text").textContent = { available: `Update to ${version}`, downloading: `Updating, ${Math.floor(share * 100)}%`,
    installing: "Restarting…" }[state] || "";
}

async function follow() {
  try {
    await refresh();
    setTimeout(follow, 400);
  } catch (e) {
    complain(e);
    setTimeout(follow, 3000);
  }
}

for (const b of document.querySelectorAll("[data-go]")) b.onclick = () => go(b.dataset.go);
$("app-update").onclick = () => { complain(null); act("app-install"); };
$("problem-close").onclick = () => complain(null);

// A link pasted anywhere outside a text box goes straight to Download.
addEventListener("paste", (e) => {
  const text = e.clipboardData?.getData("text") || "";
  if (e.target.matches?.("input") || !/^\s*https?:\/\//i.test(text)) return;
  go("download");
  download.find(text);
});

onAct(refresh);
options.onChange(() => { document.documentElement.dataset.theme = settings.theme; convert.draw(); download.draw(true); });
call("GET", "/api/settings").then(setSettings).catch(complain).then(() => { go("convert"); follow(); });

// Files go to Convert unless another page that takes files is open. Links always go to Download.
addEventListener("dragenter", (e) => { if (e.dataTransfer?.types.includes("Files") && !["compress", "trim", "pdf"].includes(now)) go("convert"); });
addEventListener("drop", (e) => {
  const link = e.dataTransfer?.files.length ? "" : e.dataTransfer?.getData("text/uri-list");
  if (link) { go("download"); download.find(link); }
});
