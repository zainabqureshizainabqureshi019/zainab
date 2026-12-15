(function () {
  "use strict";
  const api = window.SmartInventoryApi;
  const auth = window.SmartInventoryAuth;
  const cart = new Map();
  let products = [];
  let saleDraftKey = null;
  let saleDraftSignature = null;

  function createIdempotencyKey(prefix) {
    if (globalThis.crypto?.randomUUID) {
      return globalThis.crypto.randomUUID();
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }

  function getSaleDraftKey(payload) {
    const signature = JSON.stringify(payload);
    if (saleDraftSignature !== signature) {
      saleDraftSignature = signature;
      saleDraftKey = createIdempotencyKey("sale");
    }
    return saleDraftKey;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;").replaceAll('"', "&quot;");
  }

  function formatMoney(value) {
    return Number(value || 0).toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function renderCart() {
    const container = document.getElementById("cartList");
    if (!cart.size) {
      container.innerHTML = '<div class="empty-state">No products in the cart.</div>';
      document.getElementById("cartTotal").textContent = "0.00";
      return;
    }

    let total = 0;
    container.innerHTML = Array.from(cart.values()).map((item) => {
      const line = Number(item.sale_price) * item.quantity;
      total += line;
      return `
        <div class="cart-row">
          <strong>${escapeHtml(item.name)}</strong>
          <input type="number" min="1" max="${item.stock}" value="${item.quantity}" data-cart-qty="${item.product_id}" aria-label="Quantity">
          <span class="cart-price">${formatMoney(line)}</span>
          <button class="button button-danger button-small cart-remove" type="button" data-cart-remove="${item.product_id}" aria-label="Remove">×</button>
        </div>`;
    }).join("");
    document.getElementById("cartTotal").textContent = formatMoney(total);
  }

  async function loadCatalog() {
    const [catalog, customers, history] = await Promise.all([
      api.request("/sales/catalog"),
      api.request("/customers/?page=1&page_size=100"),
      api.request("/sales/?page=1&page_size=100"),
    ]);
    products = catalog;
    const productSelect = document.getElementById("productSelect");
    productSelect.innerHTML = catalog.map((product) =>
      `<option value="${product.product_id}" data-stock="${product.stock}">${escapeHtml(product.name)} - stock ${product.stock}</option>`
    ).join("");

    const customerSelect = document.getElementById("customerSelect");
    customerSelect.innerHTML = '<option value="">Walk-in customer</option>' +
      customers.map((customer) =>
        `<option value="${customer.customer_id}">${escapeHtml(customer.name)}</option>`
      ).join("");

    renderHistory(history);
  }

  function renderHistory(history) {
    const container = document.getElementById("salesHistory");
    if (!history.length) {
      container.innerHTML = '<div class="empty-state">No sales found.</div>';
      return;
    }
    container.innerHTML = history.map((sale) => `
      <div class="status-row">
        <div><strong>#${sale.sale_id}</strong><br><span class="status-value">${escapeHtml(sale.customer_name || "Walk-in")}</span></div>
        <strong>${formatMoney(sale.total_amount)}</strong>
      </div>
    `).join("");
  }

  async function refreshHistory() {
    try {
      renderHistory(await api.request("/sales/?page=1&page_size=100"));
    } catch (error) {
      document.getElementById("salesHistory").innerHTML =
        '<div class="empty-state">Unable to load sales. Use Refresh to retry.</div>';
      auth.showToast(error.message, "error");
    }
  }

  document.getElementById("addCartButton").addEventListener("click", () => {
    const select = document.getElementById("productSelect");
    const quantity = Number(document.getElementById("quantityInput").value);
    const product = products.find((item) => item.product_id === Number(select.value));
    if (!product || !Number.isInteger(quantity) || quantity < 1) {
      auth.showToast("Select a product and enter a valid quantity.", "error");
      return;
    }
    if (quantity > product.stock) {
      auth.showToast(`Only ${product.stock} units are available.`, "error");
      return;
    }
    const existing = cart.get(product.product_id);
    const combined = (existing?.quantity || 0) + quantity;
    if (combined > product.stock) {
      auth.showToast(`The cart would exceed available stock (${product.stock}).`, "error");
      return;
    }
    cart.set(product.product_id, { ...product, quantity: combined });
    renderCart();
  });

  document.getElementById("cartList").addEventListener("input", (event) => {
    const input = event.target.closest("[data-cart-qty]");
    if (!input) return;
    const productId = Number(input.dataset.cartQty);
    const item = cart.get(productId);
    const quantity = Number(input.value);
    if (!item || !Number.isInteger(quantity) || quantity < 1) return;
    if (quantity > item.stock) {
      auth.showToast(`Only ${item.stock} units are available.`, "error");
      input.value = item.quantity;
      return;
    }
    item.quantity = quantity;
    cart.set(productId, item);
    renderCart();
  });

  document.getElementById("cartList").addEventListener("click", (event) => {
    const button = event.target.closest("[data-cart-remove]");
    if (!button) return;
    cart.delete(Number(button.dataset.cartRemove));
    renderCart();
  });

  document.getElementById("checkoutForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!cart.size) {
      auth.showToast("Add at least one product before checkout.", "error");
      return;
    }
    const button = document.getElementById("checkoutButton");
    if (button.disabled) return;
    button.disabled = true;
    const customerValue = document.getElementById("customerSelect").value;
    const payload = {
      customer_id: customerValue ? Number(customerValue) : null,
      payment_method: document.getElementById("paymentSelect").value,
      items: Array.from(cart.values()).map((item) => ({
        product_id: item.product_id,
        quantity: item.quantity,
      })),
    };
    const idempotencyKey = getSaleDraftKey(payload);

    try {
      const receipt = await api.request("/sales/checkout", {
        method: "POST",
        headers: {
          "Idempotency-Key": idempotencyKey,
        },
        body: JSON.stringify(payload),
      });
      cart.clear();
      renderCart();
      saleDraftKey = null;
      saleDraftSignature = null;
      auth.showToast(`Sale #${receipt.sale_id} completed: ${formatMoney(receipt.total_amount)}.`, "success");
      await loadCatalog();
    } catch (error) {
      auth.showToast(error.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  document.getElementById("refreshSales").addEventListener("click", refreshHistory);
  document.getElementById("logoutButton").addEventListener("click", auth.logout);
  document.getElementById("menuButton").addEventListener("click", () => {
    const open = document.getElementById("sidebar").classList.toggle("open");
    document.getElementById("menuButton").setAttribute("aria-expanded", String(open));
  });

  async function initialize() {
    const user = await auth.requireAuth();
    if (!user) return;
    if (user.role === "viewer") {
      window.location.replace("/frontend/");
      return;
    }
    document.getElementById("topbarUsername").textContent = user.username;
    document.getElementById("sidebarUserRole").textContent = user.role;
    ["products","inventory","purchases","categories","suppliers","reports","users"].forEach((name) => {
      const link = document.querySelector(`[data-nav="${name}"]`);
      if (link && user.role === "cashier") link.style.display = "none";
    });
    try {
      await loadCatalog();
    } catch (error) {
      document.getElementById("salesHistory").innerHTML =
        '<div class="empty-state">Unable to load sales data. Use the page refresh action to retry.</div>';
      auth.showToast(error.message, "error");
    }
  }

  initialize();
})();
