"use strict";

const form = document.querySelector("form");
const cards = document.querySelector(".cards");
const progress = document.getElementById("progress");
const dialog = document.querySelector("dialog");
const searchURL = value => "/?q=" + encodeURIComponent(value);
let navigation = 0;

async function openProduct(id) {
  const request = ++navigation;
  progress.textContent = "正在加载详情…";
  try {
    const response = await fetch("/api/product/" + encodeURIComponent(id));
    if (!response.ok) throw new Error();
    const item = await response.json();
    if (request !== navigation) return;
    dialog.querySelector("h2").textContent = item.model;
    dialog.querySelector(".panel").dispatchEvent(new CustomEvent("product", {detail: item}));
    history.replaceState(null, "", searchURL(item.model) + "#" + encodeURIComponent(item.id));
    dialog.showModal();
    progress.textContent = "";
  } catch {
    if (request === navigation) progress.textContent = "商品暂时无法打开，请重试。";
  }
}

function card(item) {
  const link = document.createElement("a");
  link.href = searchURL(item.model) + "#" + encodeURIComponent(item.id);
  link.setAttribute("aria-label", item.model);
  link.innerHTML = '<div class="art ice" aria-hidden="true"></div><div><strong></strong>' +
    '<p>128 GB / 256 GB</p></div><span>查现货 →</span>';
  link.querySelector("strong").textContent = item.model;
  link.onclick = event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    openProduct(item.id);
  };
  return link;
}

async function search(id) {
  const request = ++navigation;
  cards.textContent = "";
  progress.textContent = "正在搜索…";
  try {
    const response = await fetch("/api/search?q=" + encodeURIComponent(form.elements.q.value));
    if (!response.ok) throw new Error();
    const results = await response.json();
    if (request !== navigation) return;
    progress.textContent = results.length ? "" : "未找到商品，请尝试其他型号。";
    for (const item of results) cards.append(card(item));
    if (id && results.some(item => encodeURIComponent(item.id) === id)) {
      openProduct(decodeURIComponent(id));
    }
  } catch {
    if (request === navigation) progress.textContent = "搜索失败，请重试。";
  }
}

form.onsubmit = event => {
  event.preventDefault();
  history.replaceState(null, "", searchURL(form.elements.q.value));
  search();
};
dialog.querySelector(".close").onclick = () => dialog.close();
dialog.onclose = () => history.replaceState(null, "", searchURL(form.elements.q.value));
search(location.hash.slice(1));
