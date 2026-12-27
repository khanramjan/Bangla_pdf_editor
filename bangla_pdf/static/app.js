"use strict";

const token = location.hash.slice(1);
const find = (id) => document.getElementById(id);
const MATCH_TEXT = {
  exact: "Exact match", close: "Close: another version of this font",
  not_checked: "Same name, shapes not checked", missing: "Font missing",
};
const PREVIEW_DELAY = 300;

const state = {
  pages: [], page: 0, zoom: 1, lines: [], fonts: [], line: null, pieces: [], align: "left", fit: "keep",
  previewNumber: 0, pageNumber: 0, preview: null, timer: 0,
};

async function call(path, options = {}) {
  let response;
  try {
    response = await fetch(path, { ...options, headers: { "X-App-Token": token, ...options.headers } });
  } catch {
    throw new Error("The editor is not running. Start it again, then reopen this page.");
  }
  if (!response.ok) {
    const answer = await response.json().catch(() => ({}));
    throw new Error(answer.error || "Something went wrong.");
  }
  return response;
}
const callJson = async (path, options) => (await call(path, options)).json();
const post = (path, body) => callJson(path, { method: "POST", body: JSON.stringify(body) });

function say(element, text) {
  element.textContent = text || "";
  element.hidden = !text;
}
const notice = (text) => say(find("notice"), text);

function showPicture(image, blob) {
  const old = image.src;
  image.src = URL.createObjectURL(blob);
  if (old.startsWith("blob:")) URL.revokeObjectURL(old);
}
const pngBlob = (base64) => new Blob([Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0))], { type: "image/png" });

function showDocument(answer) {
  state.pages = answer.pages;
  find("file-name").textContent = answer.name;
  find("undo").disabled = !answer.canUndo;
  find("save").disabled = false;
}

async function openFile(file) {
  if (!file) return;
  notice("Opening…");
  try {
    const answer = await callJson("/api/open", {
      method: "POST", body: file, headers: { "X-File-Name": encodeURIComponent(file.name) },
    });
    closeEditor();
    state.page = 0;
    showDocument(answer);
    find("empty").hidden = true;
    find("page").hidden = false;
    find("page-tools").hidden = false;
    notice("");
    await loadPage();
  } catch (error) {
    notice(error.message);
  }
}

function sizePage() {
  const page = state.pages[state.page];
  find("page").style.width = `${Math.round(page.width * 1.25 * state.zoom)}px`;
}

async function loadPage() {
  const number = ++state.pageNumber;
  const page = state.pages[state.page];
  sizePage();
  find("page").classList.add("busy");
  find("page-number").textContent = `${state.page + 1} / ${state.pages.length}`;
  find("previous").disabled = state.page === 0;
  find("next").disabled = state.page === state.pages.length - 1;
  find("boxes").replaceChildren();
  try {
    const dpi = Math.round(90 * state.zoom * Math.min(window.devicePixelRatio || 1, 2));
    const image = await (await call(`/api/pages/${state.page}/image?dpi=${dpi}`)).blob();
    if (number !== state.pageNumber) return;
    showPicture(find("picture"), image);
    const { lines } = await callJson(`/api/pages/${state.page}/lines`);
    if (number !== state.pageNumber) return;
    state.lines = lines;
    showBoxes();
    const missing = new Set(lines.flatMap((line) => (line.locked ? [] : line.pieces))
      .filter((piece) => piece.match === "missing").map((piece) => piece.font));
    notice(missing.size ? `Fonts to install or add before editing: ${[...missing].join(", ")}` : "");
  } catch (error) {
    if (number === state.pageNumber) notice(error.message);
  } finally {
    if (number === state.pageNumber) find("page").classList.remove("busy");
  }
}

function showBoxes() {
  find("boxes").replaceChildren(...state.lines.map((line) => {
    const box = document.createElement("button");
    for (const side of ["left", "top", "width", "height"]) box.style[side] = `${line.box[side] * 100}%`;
    box.setAttribute("aria-label", `Edit: ${line.text}`);
    box.classList.toggle("locked", Boolean(line.locked));
    box.classList.toggle("selected", state.line?.id === line.id);
    box.addEventListener("click", () => selectLine(line));
    return box;
  }));
}

function selectLine(line) {
  state.line = line;
  state.align = line.justified ? "justify" : "left";
  state.fit = "keep";
  state.pieces = line.pieces.map((piece, oldIndex) => ({ ...piece, oldIndex, oldText: piece.text, oldFontId: piece.fontId, isAdded: false }));
  find("editor").hidden = false;
  find("editor-body").hidden = Boolean(line.locked);
  say(find("locked"), line.locked);
  showBoxes();
  showPieces();
  if (line.locked) {
    find("apply").disabled = true;
    return;
  }
  find("pieces").querySelector("textarea").focus();
  updatePreview();
}

function closeEditor() {
  clearTimeout(state.timer);
  state.previewNumber += 1;
  state.line = null;
  find("editor").hidden = true;
  showBoxes();
}

function fontMenu(piece) {
  const menu = document.createElement("select");
  menu.setAttribute("aria-label", "Font");
  const groups = [["Bangla (Unicode)", "unicode"], ["Bangla (Bijoy)", "bijoy"], ["English", "latin"]];
  if (!piece.fontId) menu.append(new Option("Choose a font", ""));
  for (const [label, kind] of groups) {
    const fonts = state.fonts.filter((font) => font.kind === kind);
    if (!fonts.length) continue;
    const group = document.createElement("optgroup");
    group.label = label;
    group.append(...fonts.map((font) => new Option(font.name, font.id)));
    menu.append(group);
  }
  menu.value = piece.fontId || "";
  menu.addEventListener("change", () => { piece.fontId = menu.value || null; showPieces(); schedulePreview(); });
  return menu;
}

function showPieces() {
  find("pieces").replaceChildren(...state.pieces.map((piece, index) => {
    const row = document.createElement("div");
    row.className = "piece";
    const text = document.createElement("textarea");
    text.rows = 1;
    text.value = piece.text;
    text.lang = "bn";
    text.spellcheck = false;
    text.setAttribute("aria-label", `Text of part ${index + 1}`);
    text.addEventListener("input", () => { piece.text = text.value; schedulePreview(); });
    const about = document.createElement("div");
    about.className = "about";
    const name = document.createElement("span");
    name.textContent = `${piece.font}, ${piece.size} pt`;
    const match = document.createElement("span");
    const changedFont = piece.fontId !== piece.oldFontId || piece.isAdded;
    match.className = `match ${changedFont ? "" : piece.match}`;
    match.textContent = changedFont ? "Font chosen by you" : MATCH_TEXT[piece.match];
    about.append(name, match);
    row.append(text, about, fontMenu(piece));
    if (piece.isAdded) {
      const remove = document.createElement("button");
      remove.textContent = "Remove this part";
      remove.addEventListener("click", () => { state.pieces.splice(index, 1); showPieces(); schedulePreview(); });
      row.append(remove);
    }
    return row;
  }));
}

function editBody() {
  return {
    page: state.page, lineId: state.line.id, oldText: state.line.text, align: state.align, fit: state.fit,
    pieces: state.pieces.map((piece) => {
      const same = !piece.isAdded && piece.text === piece.oldText && piece.fontId === piece.oldFontId;
      return { text: piece.text, oldIndex: piece.oldIndex, fontId: same ? null : piece.fontId, isAdded: piece.isAdded };
    }),
  };
}

const isChanged = () => state.align !== (state.line.justified ? "justify" : "left") || state.pieces.some(
  (piece) => piece.isAdded || piece.text !== piece.oldText || piece.fontId !== piece.oldFontId);

function showChoices() {
  for (const button of find("align").children) button.setAttribute("aria-pressed", button.dataset.align === state.align);
  for (const button of find("fit").children) button.setAttribute("aria-pressed", button.dataset.fit === state.fit);
}

function schedulePreview() {
  find("apply").disabled = true;
  find("confirm").hidden = true;
  state.previewNumber += 1; // an answer still on its way is for older text
  clearTimeout(state.timer);
  state.timer = setTimeout(updatePreview, PREVIEW_DELAY);
}

async function updatePreview() {
  const number = ++state.previewNumber;
  showChoices();
  find("apply").disabled = true;
  find("confirm").hidden = true;
  try {
    const answer = await post("/api/preview", editBody());
    if (number !== state.previewNumber) return;
    showPicture(find("before"), pngBlob(answer.before));
    showPicture(find("after"), pngBlob(answer.after));
    say(find("message"), answer.message);
    find("fit").hidden = answer.fits && state.fit === "keep";
    find("confirm").hidden = !answer.empty;
    find("apply").disabled = !answer.mayApply || answer.empty || !isChanged();
  } catch (error) {
    if (number === state.previewNumber) say(find("message"), error.message);
  }
}

async function applyEdit() {
  find("apply").disabled = true;
  find("confirm-remove").disabled = true;
  try {
    showDocument(await post("/api/apply", editBody()));
    closeEditor();
    await loadPage();
  } catch (error) {
    say(find("message"), error.message);
  } finally {
    find("confirm-remove").disabled = false;
  }
}

async function saveFile() {
  try {
    const response = await call("/api/save");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = decodeURIComponent(response.headers.get("X-File-Name"));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    notice(`Saved to your Downloads folder as ${link.download}`);
  } catch (error) {
    notice(error.message);
  }
}

async function loadFonts(refresh = false) {
  state.fonts = (await callJson(`/api/fonts${refresh ? "?refresh=1" : ""}`)).fonts;
  const bangla = state.fonts.filter((font) => font.kind !== "latin");
  find("font-list").replaceChildren(...bangla.map((font) => {
    const item = document.createElement("li");
    item.textContent = `${font.name}${font.kind === "bijoy" ? " (Bijoy)" : ""}${font.installed ? "" : ", added here"}`;
    return item;
  }));
}

async function fontsChanged() {
  if (!state.pages.length) return;
  closeEditor();
  await loadPage();
}

async function addFonts(files) {
  const results = [];
  for (const file of files) {
    try {
      results.push(`${(await callJson("/api/fonts", { method: "POST", body: file })).name} added.`);
    } catch (error) {
      results.push(`${file.name}: ${error.message}`);
    }
  }
  await loadFonts();
  say(find("font-message"), results.join(" "));
  await fontsChanged();
}

function goToPage(page) {
  if (page < 0 || page >= state.pages.length) return;
  state.page = page;
  closeEditor();
  loadPage();
}

function zoomBy(step) {
  state.zoom = Math.max(0.5, Math.min(2.5, state.zoom + step));
  loadPage();
}

find("open").addEventListener("click", () => find("pdf-input").click());
find("pdf-input").addEventListener("change", (event) => { openFile(event.target.files[0]); event.target.value = ""; });
find("fonts").addEventListener("click", () => { say(find("font-message"), ""); find("font-dialog").showModal(); });
find("close-fonts").addEventListener("click", () => find("font-dialog").close());
find("add-font").addEventListener("click", () => find("font-input").click());
find("font-input").addEventListener("change", async (event) => {
  await addFonts([...event.target.files]);
  event.target.value = "";
});
find("refresh-fonts").addEventListener("click", async () => {
  try {
    await loadFonts(true);
    say(find("font-message"), "The list is up to date.");
    await fontsChanged();
  } catch (error) {
    say(find("font-message"), error.message);
  }
});
find("undo").addEventListener("click", async () => {
  try {
    showDocument(await post("/api/undo", {}));
    closeEditor();
    await loadPage();
  } catch (error) {
    notice(error.message);
  }
});
find("save").addEventListener("click", saveFile);
find("previous").addEventListener("click", () => goToPage(state.page - 1));
find("next").addEventListener("click", () => goToPage(state.page + 1));
find("zoom-in").addEventListener("click", () => zoomBy(0.25));
find("zoom-out").addEventListener("click", () => zoomBy(-0.25));
find("cancel").addEventListener("click", closeEditor);
find("apply").addEventListener("click", applyEdit);
find("confirm-remove").addEventListener("click", applyEdit);
find("add-piece").addEventListener("click", () => {
  const last = state.pieces.at(-1);
  state.pieces.push({ ...last, text: "", fontId: null, isAdded: true });
  showPieces();
  find("pieces").lastElementChild.querySelector("textarea").focus();
});
find("align").addEventListener("click", (event) => {
  if (event.target.dataset.align) { state.align = event.target.dataset.align; updatePreview(); }
});
find("fit").addEventListener("click", (event) => {
  if (event.target.dataset.fit) { state.fit = event.target.dataset.fit; updatePreview(); }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.line && !find("font-dialog").open) closeEditor();
});
const viewer = find("viewer");
for (const name of ["dragenter", "dragover"]) {
  viewer.addEventListener(name, (event) => { event.preventDefault(); viewer.classList.add("drop"); });
}
viewer.addEventListener("dragleave", () => viewer.classList.remove("drop"));
viewer.addEventListener("drop", (event) => {
  event.preventDefault();
  viewer.classList.remove("drop");
  openFile(event.dataTransfer.files[0]);
});
loadFonts().catch((error) => notice(error.message));
