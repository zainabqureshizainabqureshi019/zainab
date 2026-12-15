(function () {
  "use strict";
  const api = window.SmartInventoryApi;
  const auth = window.SmartInventoryAuth;
  let products = [];
  let purchaseDraftKey = null;
  let purchaseDraftSignature = null;

  function createIdempotencyKey(prefix) {
    if (globalThis.crypto?.randomUUID) {
      return globalThis.crypto.randomUUID();
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }

  function getPurchaseDraftKey(payload) {
    const signature = JSON.stringify(payload);
    if (purchaseDraftSignature !== signature) {
      purchaseDraftSignature = signature;
      purchaseDraftKey = createIdempotencyKey("purchase");
    }
    return purchaseDraftKey;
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

  function addItemRow() {
    const container = document.getElementById("purchaseItems");
    const row = document.createElement("div");
    row.className = "cart-row";
    row.innerHTML = `
      <select class="purchase-product" required>
        ${products.map((product) => `<option value="${product.product_id}">${escapeHtml(product.name)}</option>`).join("")}
      </select>
      <input class="purchase-quantity" type="number" min="1" value="1" required aria-label="Quantity">
      <input class="purchase-cost" type="number" min="0" step="0.01" value="0" required aria-label="Unit cost">
      <button class="button button-danger button-small purchase-remove" type="button" aria-label="Remove">×</button>
    `;
    container.appendChild(row);
  }

  async function loadOptions() {
    const [suppliers, productList, history] = await Promise.all([
      api.request("/suppliers/?page=1&page_size=100"),
      api.request("/products/?page=1&page_size=100"),
      api.request("/purchases/?page=1&page_size=100"),
    ]);
    products = productList;
    const supplierSelect = document.getElementById("supplierSelect");
    supplierSelect.innerHTML = '<option value="">Not assigned</option>' +
      suppliers.map((supplier) =>
        `<option value="${supplier.supplier_id}">${escapeHtml(supplier.name)}</option>`
      ).join("");

    document.getElementById("purchaseItems").innerHTML = "";
    addItemRow();
    renderHistory(history);
  }

  function renderHistory(history) {
    const container = document.getElementById("purchaseHistory");
    if (!history.length) {
      container.innerHTML = '<div class="empty-state">No purchases found.</div>';
      return;
    }
    container.innerHTML = history.map((purchase) => `
      <div class="status-row">
        <div><strong>#${purchase.purchase_id}</strong><br><span class="status-value">${escapeHtml(purchase.supplier_name || "Not assigned")}</span></div>
        <strong>${formatMoney(purchase.total_amount)}</strong>
      </div>
    `).join("");
  }

  document.getElementById("addPurchaseItem").addEventListener("click", addItemRow);
  document.getElementById("purchaseItems").addEventListener("click", (event) => {
    const button = event.target.closest(".purchase-remove");
    if (!button) return;
    const rows = document.querySelectorAll("#purchaseItems .cart-row");
    if (rows.length === 1) {
      auth.showToast("A purchase needs at least one item.", "error");
      return;
    }
    button.closest(".cart-row").remove();
  });

  document.getElementById("purchaseForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const supplierValue = document.getElementById("supplierSelect").value;
    const items = Array.from(document.querySelectorAll("#purchaseItems .cart-row")).map((row) => ({
      product_id: Number(row.querySelector(".purchase-product").value),
      quantity: Number(row.querySelector(".purchase-quantity").value),
      unit_cost: Number(row.querySelector(".purchase-cost").value),
    }));
    if (!items.length || items.some((item) =>
      !Number.isInteger(item.product_id) ||
      !Number.isInteger(item.quantity) ||
      item.quantity < 1 ||
      item.unit_cost < 0
    )) {
      auth.showToast("Complete all purchase item fields.", "error");
      return;
    }

    const button = document.getElementById("savePurchase");
    if (button.disabled) return;
    button.disabled = true;
    const payload = {
      supplier_id: supplierValue ? Number(supplierValue) : null,
      notes: document.getElementById("purchaseNotes").value.trim() || null,
      items,
    };
    const idempotencyKey = getPurchaseDraftKey(payload);
    try {
      const result = await api.request("/purchases/checkout", {
        method: "POST",
        headers: {
          "Idempotency-Key": idempotencyKey,
        },
        body: JSON.stringify(payload),
      });
      auth.showToast(`Purchase #${result.purchase.purchase_id} completed: ${formatMoney(result.total_amount)}.`, "success");
      document.getElementById("purchaseNotes").value = "";
      document.getElementById("purchaseItems").innerHTML = "";
      addItemRow();
      purchaseDraftKey = null;
      purchaseDraftSignature = null;
      await refreshHistory();
    } catch (error) {
      auth.showToast(error.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  async function refreshHistory() {
    try {
      renderHistory(await api.request("/purchases/?page=1&page_size=100"));
    } catch (error) {
      document.getElementById("purchaseHistory").innerHTML =
        '<div class="empty-state">Unable to load purchases. Use Refresh to retry.</div>';
      auth.showToast(error.message, "error");
    }
  }

  document.getElementById("refreshPurchases").addEventListener("click", refreshHistory);
  document.getElementById("logoutButton").addEventListener("click", auth.logout);
  document.getElementById("menuButton").addEventListener("click", () => {
    const open = document.getElementById("sidebar").classList.toggle("open");
    document.getElementById("menuButton").setAttribute("aria-expanded", String(open));
  });

  async function initialize() {
    const user = await auth.requireAuth();
    if (!user) return;
    if (!["admin", "manager", "viewer"].includes(user.role)) {
      window.location.replace("/frontend/");
      return;
    }
    document.getElementById("topbarUsername").textContent = user.username;
    document.getElementById("sidebarUserRole").textContent = user.role;
    if (user.role === "viewer") {
      document.getElementById("purchaseForm").hidden = true;
      document.querySelectorAll(".nav-item").forEach((link) => {
        const href = link.getAttribute("href");
        if (!["/frontend/", "/frontend/products.html", "/frontend/inventory.html", "/frontend/purchases.html", "/frontend/suppliers.html"].includes(href)) link.style.display = "none";
      });
    }
    try {
      await loadOptions();
    } catch (error) {
      document.getElementById("purchaseHistory").innerHTML =
        '<div class="empty-state">Unable to load purchase data. Use Refresh to retry.</div>';
      auth.showToast(error.message, "error");
    }
  }
  initialize();
})();
