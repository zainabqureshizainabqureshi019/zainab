(function () {
  "use strict";
  const api = window.SmartInventoryApi;
  const auth = window.SmartInventoryAuth;
  let salesRows = [];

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

  function renderTable(containerId, headers, rows) {
    const container = document.getElementById(containerId);
    if (!rows.length) {
      container.innerHTML = '<div class="empty-state">No report data found.</div>';
      return;
    }
    container.innerHTML = `
      <table class="data-table">
        <thead><tr>${headers.map((header) => `<th>${escapeHtml(header)}</th>`).join("")}</tr></thead>
        <tbody>${rows.map((row) =>
          `<tr>${row.map((cell) => `<td>${typeof cell === "string" ? escapeHtml(cell) : cell}</td>`).join("")}</tr>`
        ).join("")}</tbody>
      </table>
    `;
  }

  function toCsv(rows) {
    return rows.map((row) =>
      row.map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(",")
    ).join("\n");
  }

  async function loadReports() {
    const fromDate = document.getElementById("fromDate").value;
    const toDate = document.getElementById("toDate").value;
    if (fromDate && toDate && fromDate > toDate) {
      auth.showToast("From date must be on or before to date.", "error");
      return;
    }
    const params = new URLSearchParams();
    if (fromDate) params.set("from_date", fromDate);
    if (toDate) params.set("to_date", toDate);
    const suffix = params.size ? `?${params}` : "";

    try {
      const [sales, purchases, inventory] = await Promise.all([
        api.request(`/reports/sales${suffix}`),
        api.request(`/reports/purchases${suffix}`),
        api.request("/reports/inventory"),
      ]);
      salesRows = sales;

      const revenue = sales.reduce((sum, row) => sum + Number(row.revenue || 0), 0);
      const bills = sales.reduce((sum, row) => sum + Number(row.bills || 0), 0);
      const purchaseAmount = purchases.reduce((sum, row) => sum + Number(row.amount || 0), 0);
      const profit = sales.reduce((sum, row) => sum + Number(row.profit || 0), 0);

      document.getElementById("salesRevenue").textContent = formatMoney(revenue);
      document.getElementById("salesBills").textContent = bills.toLocaleString();
      document.getElementById("purchaseAmount").textContent = formatMoney(purchaseAmount);
      document.getElementById("salesProfit").textContent = formatMoney(profit);

      renderTable(
        "salesReport",
        ["Date", "Bills", "Revenue", "Estimated profit (current cost)"],
        sales.map((row) => [
          row.date,
          String(row.bills),
          formatMoney(row.revenue),
          formatMoney(row.profit),
        ])
      );
      renderTable(
        "inventoryReport",
        ["Product", "SKU", "Quantity", "Reorder level", "Status"],
        inventory.map((row) => [
          row.name,
          row.sku || "-",
          String(row.quantity),
          String(row.reorder_level),
          row.low_stock ? '<span class="badge danger">Low stock</span>' : '<span class="badge success">OK</span>',
        ])
      );
    } catch (error) {
      document.getElementById("salesReport").innerHTML =
        '<div class="empty-state">Unable to load sales report. Use Apply to retry.</div>';
      document.getElementById("inventoryReport").innerHTML =
        '<div class="empty-state">Unable to load inventory report. Use Apply to retry.</div>';
      auth.showToast(error.message, "error");
    }
  }

  document.getElementById("applyFilters").addEventListener("click", loadReports);
  document.getElementById("exportButton").addEventListener("click", () => {
    if (!salesRows.length) {
      auth.showToast("No sales data to export.", "error");
      return;
    }
    const csv = toCsv([
      ["Date", "Bills", "Revenue", "Estimated profit (current cost)"],
      ...salesRows.map((row) => [
        row.date,
        row.bills,
        row.revenue,
        row.profit,
      ]),
    ]);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "sales_report.csv";
    link.click();
    URL.revokeObjectURL(url);
  });

  document.getElementById("logoutButton").addEventListener("click", auth.logout);
  document.getElementById("menuButton").addEventListener("click", () => {
    const open = document.getElementById("sidebar").classList.toggle("open");
    document.getElementById("menuButton").setAttribute("aria-expanded", String(open));
  });

  async function initialize() {
    const user = await auth.requireAuth();
    if (!user) return;
    if (!["admin", "manager"].includes(user.role)) {
      window.location.replace("/frontend/");
      return;
    }
    document.getElementById("topbarUsername").textContent = user.username;
    document.getElementById("sidebarUserRole").textContent = user.role;
    await loadReports();
  }
  initialize();
})();
