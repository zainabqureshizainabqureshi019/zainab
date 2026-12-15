(function () {
  "use strict";

  const api = window.SmartInventoryApi;
  const auth = window.SmartInventoryAuth;
  const moduleName = window.location.hash.slice(1) || "products";

  const configs = {
    products: {
      title: "Products",
      eyebrow: "Catalogue",
      endpoint: "/products",
      searchParam: "search",
      columns: [
        ["name", "Name"],
        ["sku", "SKU"],
        ["cost_price", "Cost price"],
        ["sale_price", "Sale price"],
        ["reorder_level", "Reorder level"],
        ["active", "Status", (value) => value === false ? '<span class="badge danger">Inactive</span>' : '<span class="badge success">Active</span>'],
      ],
      id: "product_id",
      fields: [
        ["name", "Name", "text", true],
        ["sku", "SKU", "text", false],
        ["category_id", "Category", "select", false, "/categories"],
        ["supplier_id", "Supplier", "select", false, "/suppliers"],
        ["cost_price", "Cost price", "number", true],
        ["sale_price", "Sale price", "number", true],
        ["reorder_level", "Reorder level", "number", true],
      ],
      delete: true,
      allowedRoles: ["admin", "manager", "viewer"],
    },
    categories: {
      title: "Categories",
      eyebrow: "Catalogue",
      endpoint: "/categories",
      searchParam: "search",
      columns: [["name", "Name"], ["created_at", "Created", formatDate]],
      id: "category_id",
      fields: [["name", "Name", "text", true]],
      delete: true,
      allowedRoles: ["admin", "manager"],
    },
    inventory: {
      title: "Inventory",
      eyebrow: "Stock control",
      endpoint: "/inventory",
      columns: [
        ["product_name", "Product"],
        ["quantity", "Quantity"],
        ["updated_at", "Updated", formatDate],
      ],
      id: "inventory_id",
      fields: [
        ["product_id", "Product", "select", true, "/products"],
        ["quantity", "Quantity", "number", true],
      ],
      updateOnly: true,
      allowedRoles: ["admin", "manager", "viewer"],
    },
    customers: {
      title: "Customers",
      eyebrow: "Relationships",
      endpoint: "/customers",
      columns: [["name", "Name"], ["phone", "Phone"], ["created_at", "Created", formatDate]],
      id: "customer_id",
      fields: [["name", "Name", "text", true], ["phone", "Phone", "text", false]],
      allowedRoles: ["admin", "manager", "cashier"],
    },
    suppliers: {
      title: "Suppliers",
      eyebrow: "Procurement",
      endpoint: "/suppliers",
      columns: [["name", "Name"], ["phone", "Phone"], ["address", "Address"]],
      id: "supplier_id",
      fields: [
        ["name", "Name", "text", true],
        ["phone", "Phone", "text", false],
        ["address", "Address", "textarea", false],
      ],
      allowedRoles: ["admin", "manager", "viewer"],
    },
    users: {
      title: "Users",
      eyebrow: "Access control",
      endpoint: "/users",
      columns: [["username", "Username"], ["role", "Role"], ["created_at", "Created", formatDate]],
      id: "user_id",
      fields: [
        ["username", "Username", "text", true],
        ["password", "Password", "password", true],
        ["role", "Role", "select", true, null, ["admin", "manager", "cashier", "viewer"]],
      ],
      allowedRoles: ["admin"],
    },
  };

  const config = configs[moduleName];
  if (!config) {
    window.location.replace("/frontend/");
  }

  const loading = document.getElementById("loadingState");
  const tableWrap = document.getElementById("tableWrap");
  const searchInput = document.getElementById("searchInput");
  const addButton = document.getElementById("addButton");
  const formModal = document.getElementById("formModal");
  const recordForm = document.getElementById("recordForm");
  const formFields = document.getElementById("formFields");
  const formError = document.getElementById("formError");
  let editingRecord = null;
  let records = [];
  let optionCache = {};
  let currentPage = 1;
  let userRole = "";

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function formatDate(value) {
    if (!value) return "-";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? escapeHtml(value) : date.toLocaleString();
  }

  function showToast(message, type = "") {
    auth.showToast(message, type);
  }

  async function loadRecords() {
    loading.hidden = false;
    tableWrap.hidden = true;
    const params = new URLSearchParams({
      page: String(currentPage),
      page_size: "100",
    });
    if (config.searchParam && searchInput.value.trim()) {
      params.set(config.searchParam, searchInput.value.trim());
    }

    try {
      const fetchedRecords = await api.request(`${config.endpoint}/?${params}`);
      records = fetchedRecords;
      const hasMore = fetchedRecords.length === 100;
      renderTable();
      document.getElementById("pageStatus").textContent = `Page ${currentPage}`;
      document.getElementById("previousPage").disabled = currentPage === 1;
      document.getElementById("nextPage").disabled = !hasMore;
      loading.hidden = true;
      tableWrap.hidden = false;
    } catch (error) {
      loading.textContent = error.message;
      showToast(error.message, "error");
    }
  }

  function renderTable() {
    if (!records.length) {
      tableWrap.innerHTML = '<div class="empty-state">No records found.</div>';
      return;
    }

    const headers = config.columns.map((column) => `<th>${escapeHtml(column[1])}</th>`).join("");
    const canEdit = userRole !== "viewer";
    const rows = records.map((record) => {
      const cells = config.columns.map((column) => {
        let value = record[column[0]];
        if (column[2]) value = column[2](value, record);
        else if (typeof value === "number") value = value.toLocaleString();
        else value = escapeHtml(value);
        return `<td>${value}</td>`;
      }).join("");
      const editButton = canEdit ? `<button class="button button-secondary button-small" type="button" data-edit="${record[config.id]}">Edit</button>` : "";
      let deleteButton = "";
      if (config.delete && canEdit) {
        deleteButton = `<button class="button button-danger button-small" type="button" data-delete="${record[config.id]}">${moduleName === "categories" ? "Delete" : "Deactivate"}</button>`;
      }
      return `<tr>${cells}${canEdit ? `<td><div class="table-actions">${editButton}${deleteButton}</div></td>` : ""}</tr>`;
    }).join("");

    tableWrap.innerHTML = `
      <table class="data-table">
        <thead><tr>${headers}${canEdit ? "<th>Actions</th>" : ""}</tr></thead>
        <tbody>${rows}</tbody>
      </table>
    `;
  }

  async function loadFieldOptions(field) {
    if (field[5]) return field[5];
    const endpoint = field[4];
    if (!endpoint) return [];
    if (optionCache[endpoint]) return optionCache[endpoint];

    const data = await api.request(`${endpoint}/?page=1&page_size=100`);
    const options = data.map((item) => {
      if (endpoint === "/categories") return [item.category_id, item.name];
      if (endpoint === "/suppliers") return [item.supplier_id, item.name];
      if (endpoint === "/products") return [item.product_id, item.name];
      return [item.id, item.name];
    });
    optionCache[endpoint] = options;
    return options;
  }

  async function openModal(record = null) {
    editingRecord = record;
    formError.hidden = true;
    document.getElementById("modalTitle").textContent = record ? `Edit ${config.title}` : `Add ${config.title}`;
    formFields.innerHTML = "";

    for (const field of config.fields) {
      if (record && field[0] === "password") continue;
      const wrapper = document.createElement("div");
      wrapper.className = "field";

      const label = document.createElement("label");
      label.htmlFor = `field-${field[0]}`;
      label.textContent = field[1];
      wrapper.appendChild(label);

      let input;
      if (field[2] === "select") {
        input = document.createElement("select");
        const options = await loadFieldOptions(field);
        if (!field[5]) {
          const blank = document.createElement("option");
          blank.value = "";
          blank.textContent = "None";
          input.appendChild(blank);
        }
        options.forEach((option) => {
          const [value, labelText] = Array.isArray(option) ? option : [option, option];
          const optionElement = document.createElement("option");
          optionElement.value = value;
          optionElement.textContent = labelText;
          input.appendChild(optionElement);
        });
      } else if (field[2] === "textarea") {
        input = document.createElement("textarea");
      } else {
        input = document.createElement("input");
        input.type = field[2];
        if (field[2] === "number") {
          input.step = (
            field[0] === "cost_price" || field[0] === "sale_price"
          ) ? "0.01" : "1";
          input.min = "0";
        }
      }

      input.id = `field-${field[0]}`;
      input.name = field[0];
      input.required = field[3];
      if (record) input.value = record[field[0]] ?? "";
      wrapper.appendChild(input);
      formFields.appendChild(wrapper);
    }

    formModal.hidden = false;
  }

  function closeModal() {
    formModal.hidden = true;
    editingRecord = null;
  }

  recordForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    formError.hidden = true;
    const saveButton = document.getElementById("saveButton");
    if (saveButton.disabled) return;
    saveButton.disabled = true;

    const formData = new FormData(recordForm);
    let payload = {};
    for (const field of config.fields) {
      if (editingRecord && field[0] === "password") continue;
      const raw = formData.get(field[0]);
      if (raw === null || raw === "") {
        payload[field[0]] = field[2] === "select" ? null : (
          field[2] === "number" ? 0 : ""
        );
        continue;
      }
      if (
        field[0] === "cost_price" ||
        field[0] === "sale_price"
      ) {
        payload[field[0]] = String(raw);
      } else {
        payload[field[0]] = field[2] === "number" ? Number(raw) : String(raw);
      }
    }

    if (moduleName === "inventory") {
      payload.quantity = Number(payload.quantity);
    }

    try {
      let path = `${config.endpoint}/`;
      if (editingRecord) {
        if (moduleName === "inventory") {
          path = `${config.endpoint}/${editingRecord[config.id]}`;
          payload = { quantity: payload.quantity };
        } else if (moduleName === "users") {
          path = `${config.endpoint}/${editingRecord[config.id]}`;
          payload = { username: payload.username, role: payload.role };
        } else {
          path = `${config.endpoint}/${editingRecord[config.id]}`;
        }
        await api.request(path, { method: "PUT", body: JSON.stringify(payload) });
        showToast("Record updated successfully.", "success");
      } else {
        await api.request(path, { method: "POST", body: JSON.stringify(payload) });
        showToast("Record added successfully.", "success");
      }
      closeModal();
      await loadRecords();
    } catch (error) {
      formError.textContent = error.message;
      formError.hidden = false;
    } finally {
      saveButton.disabled = false;
    }
  });

  tableWrap.addEventListener("click", async (event) => {
    const editButton = event.target.closest("[data-edit]");
    const deleteButton = event.target.closest("[data-delete]");
    if (editButton) {
      const record = records.find((item) => String(item[config.id]) === editButton.dataset.edit);
      await openModal(record);
    }
    if (deleteButton) {
      const id = deleteButton.dataset.delete;
      const verb = moduleName === "categories" ? "delete" : "deactivate";
      if (!window.confirm(`Are you sure you want to ${verb} this record?`)) return;
      try {
        await api.request(`${config.endpoint}/${id}`, { method: "DELETE" });
        showToast("Record removed successfully.", "success");
        await loadRecords();
      } catch (error) {
        showToast(error.message, "error");
      }
    }
  });

  document.getElementById("refreshButton").addEventListener("click", loadRecords);
  searchInput.addEventListener("input", debounce(() => {
    currentPage = 1;
    loadRecords();
  }, 350));
  document.getElementById("previousPage").addEventListener("click", () => {
    if (currentPage > 1) {
      currentPage -= 1;
      loadRecords();
    }
  });
  document.getElementById("nextPage").addEventListener("click", () => {
    if (!document.getElementById("nextPage").disabled) {
      currentPage += 1;
      loadRecords();
    }
  });
  addButton.addEventListener("click", () => openModal());
  document.getElementById("closeModalButton").addEventListener("click", closeModal);
  document.getElementById("cancelModalButton").addEventListener("click", closeModal);
  document.getElementById("logoutButton").addEventListener("click", auth.logout);

  document.getElementById("menuButton").addEventListener("click", () => {
    const sidebar = document.getElementById("sidebar");
    const menuButton = document.getElementById("menuButton");
    const open = sidebar.classList.toggle("open");
    menuButton.setAttribute("aria-expanded", String(open));
  });

  function debounce(callback, delay) {
    let timer;
    return (...args) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => callback(...args), delay);
    };
  }

  async function initialize() {
    const user = await auth.requireAuth();
    if (!user) return;
    if (!config.allowedRoles.includes(user.role)) {
      window.location.replace("/frontend/");
      return;
    }
    userRole = user.role;
    document.getElementById("topbarUsername").textContent = user.username;
    document.getElementById("sidebarUserRole").textContent = user.role;
    document.getElementById("moduleTitle").textContent = config.title;
    document.getElementById("moduleEyebrow").textContent = config.eyebrow;
    document.title = `${config.title} - Smart Inventory`;
    document.querySelector(`[data-nav="${moduleName}"]`)?.classList.add("active");
    if (user.role === "viewer") {
      addButton.hidden = true;
      document.querySelectorAll("[data-nav]").forEach((link) => {
        if (!["products", "inventory", "purchases", "suppliers"].includes(link.dataset.nav)) link.style.display = "none";
      });
    }
    if (config.updateOnly) document.getElementById("addButton").textContent = "Add inventory";
    if (moduleName === "users") document.getElementById("addButton").textContent = "Add user";
    await loadRecords();
  }

  initialize();
})();
