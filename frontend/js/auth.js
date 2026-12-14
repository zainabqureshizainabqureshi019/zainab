(function () {
  "use strict";

  const api = window.SmartInventoryApi;
  const loginPage = document.getElementById("loginForm");

  function showToast(message, type = "") {
    const region = document.getElementById("toastRegion");
    if (!region) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type}`.trim();
    toast.textContent = message;
    region.appendChild(toast);
    window.setTimeout(() => toast.remove(), 4000);
  }

  function redirectToLogin() {
    if (!window.location.pathname.endsWith("/login.html")) {
      window.location.replace("/frontend/login.html");
    }
  }

  async function requireAuth() {
    if (!api.getToken()) {
      redirectToLogin();
      return null;
    }

    try {
      return await api.request("/auth/me");
    } catch (error) {
      if (error.status === 401) {
        api.setToken(null);
        redirectToLogin();
      } else {
        showToast(error.message, "error");
      }
      return null;
    }
  }

  async function logout() {
    api.setToken(null);
    window.location.replace("/frontend/login.html");
  }

  function installPasswordChangeControl() {
    const sidebarFooter = document.querySelector(".sidebar-footer");
    const logoutButton = document.getElementById("logoutButton");
    if (!sidebarFooter || !logoutButton) return;

    const changePasswordButton = document.createElement("button");
    changePasswordButton.id = "changePasswordButton";
    changePasswordButton.className = "button button-secondary";
    changePasswordButton.type = "button";
    changePasswordButton.textContent = "Change password";
    logoutButton.before(changePasswordButton);

    const modal = document.createElement("div");
    modal.className = "modal-backdrop";
    modal.hidden = true;
    modal.innerHTML = `
      <section class="modal" role="dialog" aria-modal="true" aria-labelledby="changePasswordTitle">
        <div class="modal-header">
          <h2 id="changePasswordTitle">Change password</h2>
          <button class="button button-secondary button-small" type="button" data-close-password>Close</button>
        </div>
        <form id="changePasswordForm">
          <div class="modal-body">
            <div class="field">
              <label for="currentPassword">Current password</label>
              <input id="currentPassword" name="current_password" type="password" minlength="8" maxlength="72" required autocomplete="current-password">
            </div>
            <div class="field">
              <label for="newPassword">New password</label>
              <input id="newPassword" name="new_password" type="password" minlength="12" maxlength="72" required autocomplete="new-password">
            </div>
            <div class="field">
              <label for="confirmPassword">Confirm new password</label>
              <input id="confirmPassword" name="confirm_password" type="password" minlength="12" maxlength="72" required autocomplete="new-password">
            </div>
          </div>
          <div id="changePasswordError" class="form-error" style="margin:0 20px 16px" role="alert" hidden></div>
          <div class="modal-footer">
            <button class="button button-secondary" type="button" data-close-password>Cancel</button>
            <button class="button button-primary" id="savePasswordButton" type="submit">Save password</button>
          </div>
        </form>
      </section>
    `;
    document.body.appendChild(modal);

    const form = modal.querySelector("#changePasswordForm");
    const errorBox = modal.querySelector("#changePasswordError");
    const saveButton = modal.querySelector("#savePasswordButton");
    const closeModal = () => {
      modal.hidden = true;
      form.reset();
      errorBox.hidden = true;
    };

    changePasswordButton.addEventListener("click", () => {
      modal.hidden = false;
      modal.querySelector("#currentPassword").focus();
    });
    modal.querySelectorAll("[data-close-password]").forEach((button) => {
      button.addEventListener("click", closeModal);
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      errorBox.hidden = true;
      const formData = new FormData(form);
      const newPassword = String(formData.get("new_password") || "");
      if (newPassword !== String(formData.get("confirm_password") || "")) {
        errorBox.textContent = "New passwords do not match.";
        errorBox.hidden = false;
        return;
      }

      saveButton.disabled = true;
      try {
        await api.request("/users/change-password", {
          method: "POST",
          body: JSON.stringify({
            current_password: String(formData.get("current_password") || ""),
            new_password: newPassword,
          }),
        });
        showToast("Password changed successfully.", "success");
        closeModal();
      } catch (error) {
        errorBox.textContent = error.message;
        errorBox.hidden = false;
      } finally {
        saveButton.disabled = false;
      }
    });
  }

  installPasswordChangeControl();

  if (loginPage) {
    loginPage.addEventListener("submit", async (event) => {
      event.preventDefault();
      const usernameInput = document.getElementById("username");
      const passwordInput = document.getElementById("password");
      const errorBox = document.getElementById("loginError");
      const button = document.getElementById("loginButton");

      errorBox.hidden = true;
      button.disabled = true;
      button.textContent = "Signing in...";

      try {
        const result = await api.login(
          usernameInput.value.trim(),
          passwordInput.value
        );
        api.setToken(result.access_token);
        window.location.replace(
          result.role === "cashier" ? "/frontend/sales.html" : "/frontend/"
        );
      } catch (error) {
        errorBox.textContent = error.message;
        errorBox.hidden = false;
      } finally {
        button.disabled = false;
        button.textContent = "Sign in";
      }
    });

    if (api.getToken()) {
      api.request("/auth/me")
        .then((user) => {
          window.location.replace(
            user.role === "cashier" ? "/frontend/sales.html" : "/frontend/"
          );
        })
        .catch(() => {
          api.setToken(null);
        });
    }
  }

  window.SmartInventoryAuth = {
    requireAuth,
    logout,
    showToast,
  };
})();
