(function () {
  "use strict";

  const configuredBase = document.body?.dataset?.apiBase || "";
  const API_BASE_URL = configuredBase.replace(/\/$/, "");

  class ApiError extends Error {
    constructor(message, status, payload) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.payload = payload;
    }
  }

  function getToken() {
    return sessionStorage.getItem("smartInventoryToken");
  }

  function setToken(token) {
    if (token) {
      sessionStorage.setItem("smartInventoryToken", token);
    } else {
      sessionStorage.removeItem("smartInventoryToken");
    }
  }

  function getErrorMessage(payload, status) {
    if (payload?.error?.message) return payload.error.message;
    if (payload?.detail) {
      return typeof payload.detail === "string"
        ? payload.detail
        : "The request contains invalid values.";
    }
    if (status === 401) return "Your session has expired. Please sign in again.";
    if (status === 403) return "You do not have permission to perform this action.";
    return "The server could not complete the request.";
  }

  async function request(path, options = {}) {
    const headers = new Headers(options.headers || {});
    const token = getToken();

    if (token) headers.set("Authorization", `Bearer ${token}`);

    if (
      options.body &&
      !(options.body instanceof FormData) &&
      !(options.body instanceof URLSearchParams)
    ) {
      headers.set("Content-Type", "application/json");
    }

    let response;
    try {
      response = await fetch(`${API_BASE_URL}${path}`, {
        ...options,
        headers,
        credentials: "same-origin",
      });
    } catch (_error) {
      throw new ApiError("Unable to reach the server.", 0, null);
    }

    const contentType = response.headers.get("content-type") || "";
    let payload = null;
    if (contentType.includes("application/json")) {
      payload = await response.json().catch(() => null);
    }

    if (!response.ok) {
      if (response.status === 401) {
        setToken(null);
        if (
          !window.location.pathname.endsWith("/login.html") &&
          window.location.pathname.startsWith("/frontend")
        ) {
          window.location.replace("/frontend/login.html");
        }
      }
      throw new ApiError(getErrorMessage(payload, response.status), response.status, payload);
    }

    return payload;
  }

  function login(username, password) {
    const body = new URLSearchParams();
    body.set("username", username);
    body.set("password", password);
    return request("/auth/login", { method: "POST", body });
  }

  window.SmartInventoryApi = {
    API_BASE_URL,
    ApiError,
    getToken,
    setToken,
    request,
    login,
  };
})();
