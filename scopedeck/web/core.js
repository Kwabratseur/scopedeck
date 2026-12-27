/* SPDX-License-Identifier: GPL-3.0-or-later */
"use strict";
/* What every other script needs: the state, building elements, messages and calls to ScopeDeck. */

const $ = id => document.getElementById(id);
const S = { hello: null, conn: null, state: {}, frame: null, status: "", memory: [], missing: [], view: "scope", sel: "ch1", pending: 0,
  extra: {}, work: null, rec: null, reader: null, cursors: null, gated: false, band: [null, null], demo: null, test: null, forms: {}, run: null, result: null, graphs: [] };
const CH = [1, 2, 3, 4];
const colour = id => `var(--${id[0] === "c" ? "c" + id[2] : id})`;

/* el("div.note.pass", {onclick}, "text", node, ...) */
function el(tag, props, ...kids) {
  const [name, ...classes] = tag.split(".");
  const node = document.createElement(name);
  if (classes.length) node.className = classes.join(" ");
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined) continue;
    if (k.startsWith("on")) node[k] = v;
    else if (k === "style") node.style.cssText = v;
    else if (k in node && !k.startsWith("aria") && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false));
  return node;
}

let toastTimer;
function toast(text) {
  const box = $("toast"), open = document.querySelector("dialog[open]");
  (open || document.body).append(box);
  box.textContent = text; box.classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => box.classList.remove("on"), 6000);
}

async function api(path, body) {
  let res;
  try {
    res = await fetch("/api/" + path, body === undefined ? {} :
      { method: "POST", headers: { "X-ScopeDeck": "1" }, body: body instanceof Blob ? body : JSON.stringify(body) });
  } catch { throw Object.assign(new Error("ScopeDeck itself has stopped. Start it again."), { gone: true }); }
  const data = await res.json().catch(() => ({ error: "Unexpected answer from ScopeDeck." }));
  if (!res.ok) throw Object.assign(new Error(data.error || "Something went wrong."), { link: data.link });
  return data;
}
const attempt = f => async (...a) => { try { return await f(...a); } catch (e) { toast(e.message); } };
