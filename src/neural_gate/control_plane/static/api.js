// Calls to the control plane. The admin token lives only in this browser tab.

const STORAGE_KEY = "admin-token";

export const token = {
  get: () => sessionStorage.getItem(STORAGE_KEY),
  set: (value) => sessionStorage.setItem(STORAGE_KEY, value),
  clear: () => sessionStorage.removeItem(STORAGE_KEY),
};

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export async function api(path, { method = "GET", body, query } = {}) {
  const filled = Object.entries(query ?? {}).filter(([, value]) => value != null && value !== "");
  const suffix = filled.length ? `?${new URLSearchParams(filled)}` : "";
  const root = path.startsWith("/agent/") ? "" : "/api";
  const response = await fetch(`${root}${path}${suffix}`, {
    method,
    headers: { Authorization: `Bearer ${token.get()}`, ...(body && { "Content-Type": "application/json" }) },
    body: body && JSON.stringify(body),
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((item) => `${item.loc.slice(1).join(".")}: ${item.msg}`).join("; ")
      : data.detail;
    throw new ApiError(response.status, detail ?? `Request failed (${response.status})`);
  }
  return data;
}
