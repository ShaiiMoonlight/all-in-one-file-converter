// Settings: saved the moment they change.
import { $, act, call, complain, dropdown, el, keepingFocus, segments, setSettings, settings } from "./common.js";

const FIRST = [["", "Best fit"]];
let about = {}, helpers = [], changed = () => {}, checking = "", looking = "";
export const onChange = (f) => { changed = f; };

async function save(changes) {
  if (!await act("settings", changes)) return;
  setSettings(await call("GET", "/api/settings"));
  changed();
  draw();
}

const row = (name, what, ...controls) => el("div", { className: "option" },
  el("div", {}, el("h3", {}, name), what ? el("p", {}, what) : null), el("div", { className: "controls" }, ...controls));
const part = (name, ...rows) => el("section", { className: "part" }, el("h2", {}, name), ...rows);

function toggle(key, name, what) {
  return el("label", { className: "option" }, el("div", {}, el("h3", {}, name), el("p", {}, what)),
    el("input", { type: "checkbox", role: "switch", id: `set-${key}`, checked: settings[key], onchange: (e) => save({ [key]: e.target.checked }) }));
}

function folder(key, name, usual) {
  const change = async () => { await act("folder", { setting: key }); setSettings(await call("GET", "/api/settings")); draw(); };
  return row(name, settings[key] || usual,
    settings[key] ? el("button", { type: "button", className: "button quiet", onclick: () => save({ [key]: "" }) }, "Reset") : null,
    el("button", { type: "button", className: "button second", id: `set-${key}`, ariaLabel: `Choose where ${name.toLowerCase()} go`, onclick: change }, "Choose folder"));
}

const prefer = (family, name, formats) => row(name, "", dropdown(`Preferred ${name.toLowerCase()} format`, `set-prefer-${family}`,
  [...FIRST, ...formats], settings.prefer[family] || "", (v) => save({ prefer: { ...settings.prefer, [family]: v } })));

async function check() {
  checking = "Checking…";
  draw();
  const r = await act("update");
  if (r?.downloader) about.downloader = r.downloader;
  checking = r ? (r.changed ? "Updated just now." : "You have the newest version.") : "";
  draw();
}

async function look() {
  looking = "Checking…";
  draw();
  const r = await act("app-check");
  looking = r ? (r.found ? "A new version is ready. Use the green button at the top to install it." : "You have the newest version.") : "";
  draw();
}

function draw() {
  keepingFocus(() => $("options").replaceChildren(
    part("Appearance", row("Theme", "", segments("Theme", "theme", [["system", "Same as Windows"], ["light", "Light"], ["dark", "Dark"]],
      settings.theme, (theme) => save({ theme }))),
      row("Show files as", "Automatic uses a list once there are more than 24.", segments("Show files as", "view", [["auto", "Automatic"], ["pictures", "Pictures"], ["list", "List"]],
        settings.view, (view) => save({ view }))),
      toggle("glass", "Glass effects", "Turn this off if the window feels slow.")),
    part("Where files go",
      folder("convert_to", "Files you make", "In a “Converted” folder next to each original"),
      folder("download_to", "Downloads", settings.downloads_folder)),
    part("Converting",
      el("p", { className: "lead" }, "The format picked first, whenever it’s an exact match. You can still change it each time."),
      prefer("image", "Pictures", [["png", "PNG"], ["webp", "WebP"], ["tiff", "TIFF"], ["jxl", "JPEG XL"], ["bmp", "BMP"]]),
      prefer("audio", "Sound", [["flac", "FLAC"], ["wav", "WAV"], ["m4a", "M4A"], ["aiff", "AIFF"]]),
      prefer("video", "Video", [["mp4", "MP4"], ["mkv", "MKV"], ["mov", "MOV"], ["webm", "WebM"]])),
    part("Downloading",
      row("Usually save", "", segments("Usually save", "set-kind", [["video", "Video"], ["sound", "Sound only"]], settings.kind, (kind) => save({ kind }))),
      row("Video format", "", dropdown("Video format", "set-video", [["mp4", "MP4"], ["mkv", "MKV"], ["webm", "WebM"], ["mov", "MOV"]], settings.video, (video) => save({ video }))),
      row("Quality", "", dropdown("Quality", "set-quality", [["0", "Best there is"], ["2160", "Up to 4K"], ["1440", "Up to 1440p"], ["1080", "Up to 1080p"], ["720", "Up to 720p"], ["480", "Up to 480p"], ["360", "Up to 360p"]],
        String(settings.quality), (q) => save({ quality: Number(q) }))),
      row("Sound format", "", dropdown("Sound format", "set-sound", [["original", "Original"], ["mp3", "MP3 (not exact)"], ["m4a", "M4A"], ["wav", "WAV"], ["flac", "FLAC"]], settings.sound, (sound) => save({ sound }))),
      toggle("firefox", "Use my Firefox sign-ins", "For private posts and sites that ask you to sign in. They’re only sent to the site you’re downloading from. Chrome and Edge keep theirs locked.")),
    part("Privacy", toggle("history", "Keep a history", "A list of everything you made and downloaded, kept only on this computer.")),
    part("About",
      row("File Converter", [about.version && `Version ${about.version}.`, looking].filter(Boolean).join(" "),
        el("button", { type: "button", className: "button second", id: "set-look", ariaLabel: "Check for a new version of File Converter",
          disabled: looking === "Checking…", onclick: look }, "Check now")),
      toggle("updates", "Tell me about new versions", "Looks once a day, on GitHub. Nothing is installed until you say so."),
      row("Downloader", [about.downloader && `Version ${about.downloader}.`, checking || "Updates itself when you use it."].filter(Boolean).join(" "),
        el("button", { type: "button", className: "button second", id: "set-check", ariaLabel: "Check for a new version of the downloader", disabled: checking === "Checking…", onclick: check }, "Check now")),
      ...helpers.map((h) => row(h.name, `Free, and needed for ${h.what}.`,
        el("button", { type: "button", className: "button second", onclick: () => act("get", { id: h.id }) }, `Get ${h.name}`))))));
}

export function open() {
  checking = looking = "";
  draw();
  Promise.all([call("GET", "/api/about"), call("GET", "/api/helpers")]).then(([a, h]) => { about = a; helpers = h; draw(); }).catch(complain);
}
