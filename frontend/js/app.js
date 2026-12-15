(function () {
  "use strict";

  const auth = window.SmartInventoryAuth;
  const api = window.SmartInventoryApi;
  const loading = document.getElementById("loadingState");
  const content = document.getElementById("dashboardContent");
  const menuButton = document.getElementById("menuButton");
  const sidebar = document.getElementById("sidebar");

  function setText(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value;
  }

  function formatNumber(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toLocaleString() : "-";
  }

  function formatMoney(value) {
    return Number(value || 0).toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function loadDashboard() {
    if (loading) loading.hidden = false;
    if (content) content.hidden = true;

    try {
      const dashboard = await api.request("/dashboard/summary");
      const summary = dashboard.summary || {};

      setText("activeProducts", formatNumber(summary.active_products));
      setText("unitsInStock", formatNumber(summary.units_in_stock));
      setText("lowStockItems", formatNumber(summary.low_stock_items));
      setText(
        "todaysSales",
        Number(summary.todays_sales || 0).toLocaleString(undefined, {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })
      );
      setText("totalCategories", formatNumber(summary.total_categories));
      setText("inventoryValue", formatMoney(summary.inventory_value));
      setText("totalSales", formatMoney(summary.total_sales));
      setText("totalPurchases", formatMoney(summary.total_purchases));
      setText("profit", formatMoney(summary.profit));

      const statusList = document.getElementById("apiStatus");
      if (statusList) {
        const trendRows = (dashboard.sales_trend || []).slice(-7).map((row) =>
          `<div class="status-row"><span>${escapeHtml(row.date)}</span><span class="status-value">${Number(row.sales).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2})}</span></div>`
        ).join("");
        const lowStockRows = (dashboard.low_stock || []).map((row) =>
          `<div class="status-row"><span>${escapeHtml(row.name)}</span><span class="status-value">${formatNumber(row.quantity)} / reorder ${formatNumber(row.reorder_level)}</span></div>`
        ).join("");
        statusList.innerHTML =
          (trendRows ? `<div class="status-row"><strong>Recent sales trend</strong><strong>Amount</strong></div>${trendRows}` : '<div class="status-row"><span>Recent sales</span><span class="status-value">No sales data</span></div>') +
          (lowStockRows ? `<div class="status-row"><strong>Low-stock alert</strong><strong>Stock</strong></div>${lowStockRows}` : '<div class="status-row"><span>Low-stock items</span><span class="status-value">None</span></div>');
      }

      const recentContainer = document.getElementById("recentTransactions");
      if (recentContainer) {
        const salesRows = (dashboard.recent_sales || []).map((sale) =>
          `<div class="status-row"><span>Sale #${sale.sale_id} · ${escapeHtml(sale.customer_name || "Walk-in")}</span><span class="status-value">${formatMoney(sale.total_amount)}</span></div>`
        ).join("");
        const purchaseRows = (dashboard.recent_purchases || []).map((purchase) =>
          `<div class="status-row"><span>Purchase #${purchase.purchase_id} · ${escapeHtml(purchase.supplier_name || "Not assigned")}</span><span class="status-value">${formatMoney(purchase.total_amount)}</span></div>`
        ).join("");
        recentContainer.innerHTML =
          salesRows + purchaseRows ||
          '<div class="status-row"><span>Recent transactions</span><span class="status-value">No transactions found</span></div>';
      }

      if (loading) loading.hidden = true;
      if (content) content.hidden = false;
    } catch (error) {
      if (loading) {
        loading.textContent = error.message;
      }
      auth.showToast(error.message, "error");
    }
  }

  async function initialize() {
    const user = await auth.requireAuth();
    if (!user) return;
    if (user.role === "cashier") {
      window.location.replace("/frontend/sales.html");
      return;
    }

    setText("topbarUsername", user.username);
    setText("sidebarUserRole", user.role);
    document.querySelectorAll("[data-page]").forEach((link) => {
      if (link.dataset.page === "users") {
        link.style.display = user.role === "admin" ? "" : "none";
      } else if (link.dataset.page !== "dashboard") {
        link.style.display = (
          user.role === "admin" ||
          user.role === "manager" ||
          (user.role === "viewer" && ["products", "inventory", "purchases", "suppliers"].includes(link.dataset.page))
        ) ? "" : "none";
      }
    });

    await loadDashboard();
  }

  document.getElementById("logoutButton")?.addEventListener("click", auth.logout);
  document.getElementById("refreshDashboard")?.addEventListener("click", loadDashboard);

  menuButton?.addEventListener("click", () => {
    const open = sidebar.classList.toggle("open");
    menuButton.setAttribute("aria-expanded", String(open));
  });

  initialize();
})();
