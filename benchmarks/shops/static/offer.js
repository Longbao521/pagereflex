"use strict";

const panel = document.querySelector(".panel");
if (panel) {
  const output = panel.querySelector("output");
  const choose = panel.querySelector(".choose");
  const delivery = panel.querySelector(".delivery");
  if (delivery) delivery.onclick = () => {
    const opening = delivery.getAttribute("aria-expanded") === "false";
    delivery.setAttribute("aria-expanded", String(opening));
    panel.querySelector("#shipping").hidden = !opening;
  };
  const capacity = panel.querySelector(".capacity");
  const group = panel.querySelector('[role="group"]');
  const notice = panel.querySelector(".notice");
  let revision = 0;

  function render(offer) {
    output.querySelector(".spec").textContent = offer.spec;
    output.querySelector(".amount").textContent = offer.price;
    output.querySelector(".sku").textContent = offer.sku;
    output.querySelector(".version").textContent = offer.version;
    output.setAttribute("aria-busy", "false");
    output.hidden = false;
  }

  function expand() {
    group.hidden = false;
    if (capacity) capacity.hidden = true;
  }

  choose.onclick = () => {
    const opening = choose.getAttribute("aria-expanded") !== "true";
    choose.setAttribute("aria-expanded", String(opening));
    if (capacity) capacity.hidden = !opening;
    group.hidden = !opening || Boolean(capacity);
  };
  if (capacity) capacity.onclick = expand;

  group.onclick = async ({target}) => {
    if (!target.matches("button:enabled")) return;
    const spec = target.textContent;
    const emit = event => window.dispatchEvent(new CustomEvent("shop", {detail: {event, spec}}));
    const request = ++revision;
    for (const button of group.querySelectorAll("button:enabled")) {
      button.setAttribute("aria-pressed", String(button === target));
    }
    notice.textContent = "";
    output.setAttribute("aria-busy", "true");
    emit("selection_changed");
    try {
      const id = encodeURIComponent(panel.dataset.product);
      const response = await fetch("/api/quote/" + id + "?spec=" + encodeURIComponent(spec));
      if (!response.ok) throw new Error();
      const offer = await response.json();
      if (request !== revision) return; // A later choice superseded this reply.
      emit("quote_received");
      if (offer.spec !== spec) throw new Error();
      render(offer);
      emit("quote_rendered");
    } catch {
      if (request !== revision) return;
      output.hidden = true;
      output.setAttribute("aria-busy", "false");
      notice.textContent = "暂时无法获取报价，请重新选择规格。";
    }
  };

  // Shop B reuses a single dialog as customers move between listings.
  const dialog = panel.closest("dialog");
  if (dialog) dialog.addEventListener("close", () => { revision++; });
  panel.addEventListener("product", ({detail: product}) => {
    revision++;
    panel.dataset.product = product.id;
    notice.textContent = "";
    choose.setAttribute("aria-expanded", "false");
    if (capacity) capacity.hidden = true;
    group.hidden = true;
    group.textContent = "";
    for (const offer of product.offers) {
      const button = document.createElement("button");
      button.textContent = offer.spec;
      button.setAttribute("aria-pressed", String(offer === product.offers[0]));
      group.append(button);
    }
    for (const spec of product.unavailable) {
      const button = document.createElement("button");
      button.disabled = true;
      button.setAttribute("aria-label", spec);
      button.textContent = spec + " · 缺货";
      group.append(button);
    }
    render(product.offers[0]);
  });
}
