"use strict";

(() => {
  const form = document.getElementById("checkout-form");
  if (!form) return;
  const addressPanel = document.getElementById("delivery-address-panel");
  const address = document.getElementById("fulfillment-address");
  //format the server-provided cent amounts without recalculating tax in the browser
  const formatCents = (value) => {
    const cents = Number(value);
    return "$" + Math.floor(cents / 100).toLocaleString("en-US") + "." + String(cents % 100).padStart(2, "0");
  };
  //show delivery fields and use the totals already calculated by the server
  function updateFulfillment() {
    const selected = form.querySelector('input[name="fulfillment_type"]:checked');
    if (!selected) return;
    const delivery = selected.value === "delivery";
    addressPanel.hidden = !delivery;
    address.required = delivery;
    document.getElementById("delivery-zip").required = delivery;
    const prefix = delivery ? "delivery" : "pickup";
    document.getElementById("checkout-total").textContent = formatCents(form.dataset[prefix + "Total"]);
    document.getElementById("checkout-tax").textContent = formatCents(form.dataset[prefix + "Tax"]);
    document.getElementById("checkout-shipping").textContent = formatCents(form.dataset[prefix + "Shipping"]);
  }
  form.querySelectorAll('input[name="fulfillment_type"]').forEach((choice) => choice.addEventListener("change", updateFulfillment));
  updateFulfillment();
  //disable the button while the request is in progress to discourage duplicate submissions
  form.addEventListener("submit", () => {
    const button = document.getElementById("place-order-button");
    button.disabled = true;
    button.textContent = "Placing your order…";
    button.setAttribute("aria-busy", "true");
  });
  //restore the button state when the browser returns to a cached checkout page
  window.addEventListener("pageshow", () => {
    const button = document.getElementById("place-order-button");
    button.disabled = form.dataset.checkoutReady !== "true";
    button.textContent = "Place order →";
    button.removeAttribute("aria-busy");
    updateFulfillment();
  });
})();
