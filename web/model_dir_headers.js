// Model Directory Headers
// Shows the directories a combo (file-selection) dropdown is listing, as a
// non-selectable header at the top of the dropdown.
//
// The directory data comes from the backend route /model_dir_headers/map.
// Dropdowns are only decorated when the clicked widget is a combo whose input
// was resolved by the backend; every other menu is left untouched.

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const EXT_NAME = "ModelDirHeaders";
const SETTING_ENABLED = "ModelDirHeaders.Enabled";
const SETTING_REAL = "ModelDirHeaders.ShowSymlinkTargets";
const HEADER_CLASS = "mdh-dir-header";

let dirMap = null;      // { folders: {key: [{path, real, exists}]}, nodes: {class: {input: [keys]}} }
let loading = null;
let wrapped = false;

async function loadMap() {
  if (loading) return loading;
  loading = (async () => {
    try {
      const res = await api.fetchApi("/model_dir_headers/map", { cache: "no-store" });
      if (res.ok) dirMap = await res.json();
      else console.warn(`[${EXT_NAME}] map request failed: ${res.status}`);
    } catch (err) {
      console.warn(`[${EXT_NAME}] could not load directory map`, err);
    } finally {
      loading = null;
    }
  })();
  return loading;
}

function getSetting(id, fallback) {
  try {
    const value = app.extensionManager?.setting?.get(id);
    return value ?? fallback;
  } catch {
    return fallback;
  }
}

// ---------------------------------------------------------------------------
// Which node input opened this menu?

function nodeClassOf(node) {
  return node?.comfyClass ?? node?.constructor?.comfyClass ?? node?.type;
}

/** Follow a widget promoted onto a subgraph node back to its source node. */
function resolveSource(node, widget) {
  const srcId = widget?.sourceNodeId;
  const srcName = widget?.sourceWidgetName;
  if (srcId != null && srcName && node?.subgraph?.getNodeById) {
    const inner = node.subgraph.getNodeById(srcId);
    if (inner) return resolveSource(inner, inner.widgets?.find((w) => w.name === srcName) ?? { name: srcName });
  }
  return { node, name: widget?.name };
}

function sameValues(a, b) {
  if (a === b) return true;
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

/** True if the menu being built is this combo widget's value list. */
function isMenuForWidget(widget, menuValues) {
  if (!widget || widget.type !== "combo") return false;
  let values = widget.options?.values;
  if (typeof values === "function") return false; // deprecated dynamic lists: can't verify
  if (values && !Array.isArray(values) && typeof values === "object") values = Object.values(values);
  if (Array.isArray(values)) {
    if (sameValues(values, menuValues)) return true;
    // getOptionLabel combos build the menu from [] and add items afterwards.
    return Array.isArray(menuValues) && menuValues.length === 0 && !!widget.options?.getOptionLabel;
  }
  return false;
}

function keysForMenu(menuValues, options) {
  if (!dirMap?.nodes || !options || options.className !== "dark" || options.parentMenu) return null;
  const nodeWidget = app.canvas?.node_widget;
  if (!Array.isArray(nodeWidget)) return null;
  const [node, widget] = nodeWidget;
  if (!isMenuForWidget(widget, menuValues)) return null;
  const src = resolveSource(node, widget);
  const keys = dirMap.nodes[nodeClassOf(src.node)]?.[src.name];
  return Array.isArray(keys) && keys.length ? keys : null;
}

// ---------------------------------------------------------------------------
// Rendering

function el(tag, className, text) {
  const e = document.createElement(tag);
  if (className) e.className = className;
  if (text != null) e.textContent = text;
  return e;
}

function buildHeader(keys) {
  const showReal = getSetting(SETTING_REAL, true);
  const header = el("div", HEADER_CLASS);
  header.setAttribute("role", "note");
  header.setAttribute("aria-label", "Source directories");
  const seen = new Set();
  let groups = 0;

  for (const key of keys) {
    const dirs = (dirMap.folders?.[key] ?? []).filter((d) => !seen.has(d.path));
    if (!dirs.length) continue;
    const group = el("div", "mdh-group");
    group.append(el("div", "mdh-key", key));
    for (const d of dirs) {
      seen.add(d.path);
      const row = el("div", "mdh-path" + (d.exists ? "" : " mdh-missing"));
      row.append(el("span", "mdh-icon", "\u{1F4C1}"), el("span", "mdh-text", d.path));
      if (!d.exists) row.append(el("span", "mdh-note", " (not found)"));
      row.title = d.real && d.real !== d.path ? `${d.path}\n\u2192 ${d.real}` : d.path;
      group.append(row);
      if (showReal && d.exists && d.real && d.real !== d.path) {
        group.append(el("div", "mdh-real", `\u2192 ${d.real}`));
      }
    }
    header.append(group);
    groups++;
  }
  if (!groups) return null;

  // Keep the header inert: no focus change, no selection, no menu actions.
  const swallow = (e) => {
    if (e.button === 2) return; // let right-click close the menu as usual
    e.preventDefault();
    e.stopPropagation();
  };
  header.addEventListener("pointerdown", swallow);
  header.addEventListener("mousedown", swallow);
  header.addEventListener("click", swallow);
  return header;
}

function keepOnScreen(root) {
  const rect = root.getBoundingClientRect();
  const limit = (document.body.getBoundingClientRect().height || window.innerHeight) - 10;
  if (rect.bottom > limit) {
    const top = parseFloat(root.style.top) || rect.top;
    root.style.top = `${Math.max(0, top - (rect.bottom - limit))}px`;
  }
}

function decorate(menu, args) {
  try {
    if (!getSetting(SETTING_ENABLED, true)) return;
    const [values, options] = args;
    const root = menu?.root;
    if (!root || root.querySelector(`:scope > .${HEADER_CLASS}`)) return;
    const keys = keysForMenu(values, options);
    if (!keys) return;
    const header = buildHeader(keys);
    if (!header) return;
    const filter = root.querySelector(":scope > .comfy-context-menu-filter");
    if (filter) filter.after(header);
    else root.prepend(header);
    keepOnScreen(root);
  } catch (err) {
    console.warn(`[${EXT_NAME}] failed to add directory header`, err);
  }
}

function injectStyles() {
  if (document.getElementById("mdh-styles")) return;
  const style = el("style");
  style.id = "mdh-styles";
  style.textContent = `
.litecontextmenu > .${HEADER_CLASS} {
  display: block;
  max-width: 40em;
  padding: 4px 8px 5px;
  margin: 0 0 2px;
  border-bottom: 1px solid #555;
  background: rgba(255, 255, 255, 0.04);
  color: #9ca3af;
  font: 11px/1.35 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  cursor: default;
  user-select: none;
  -webkit-user-select: none;
  white-space: normal;
  overflow-wrap: anywhere;
}
.${HEADER_CLASS} .mdh-group + .mdh-group { margin-top: 4px; }
.${HEADER_CLASS} .mdh-key {
  color: #d1d5db;
  font-weight: 600;
  text-transform: none;
  letter-spacing: 0.02em;
}
.${HEADER_CLASS} .mdh-path { padding-left: 2px; }
.${HEADER_CLASS} .mdh-icon { margin-right: 4px; font-size: 10px; }
.${HEADER_CLASS} .mdh-real { padding-left: 18px; color: #7c8591; }
.${HEADER_CLASS} .mdh-missing .mdh-text { text-decoration: line-through; opacity: 0.7; }
.${HEADER_CLASS} .mdh-note { color: #d97706; }
`;
  document.head.append(style);
}

// ---------------------------------------------------------------------------

function wrapContextMenu() {
  const LG = globalThis.LiteGraph;
  if (!LG?.ContextMenu) {
    console.warn(`[${EXT_NAME}] LiteGraph.ContextMenu not found; dropdowns left unchanged`);
    return;
  }
  if (wrapped) return;
  wrapped = true;
  const proxy = new Proxy(LG.ContextMenu, {
    construct(target, args, newTarget) {
      const menu = Reflect.construct(target, args, newTarget === proxy ? target : newTarget);
      decorate(menu, args);
      return menu;
    },
    apply(target, _thisArg, args) {
      const menu = new target(...args);
      decorate(menu, args);
      return menu;
    },
  });
  LG.ContextMenu = proxy;
}

app.registerExtension({
  name: "Comfy.ModelDirHeaders",
  settings: [
    {
      id: SETTING_ENABLED,
      category: ["Model Dir Headers", "General", "Enabled"],
      name: "Show source directories at the top of file-selection dropdowns",
      type: "boolean",
      defaultValue: true,
    },
    {
      id: SETTING_REAL,
      category: ["Model Dir Headers", "General", "Symlinks"],
      name: "Also show where symlinked directories point",
      type: "boolean",
      defaultValue: true,
    },
  ],
  init() {
    injectStyles();
    wrapContextMenu();
  },
  async setup() {
    await loadMap();
  },
  async refreshComboInNodes() {
    await loadMap();
  },
});
