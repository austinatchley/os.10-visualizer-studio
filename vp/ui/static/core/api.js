// @ts-check
// The studio API client. Callers annotate results with the generated response
// types (vp/ui/types/studio.d.ts aliases them).

/**
 * Fetch a studio API route and parse its JSON.
 * @param {string} path
 * @param {Omit<RequestInit, "body"> & { body?: string | FormData }} [opts]
 * @returns {Promise<any>}
 */
export async function api(path, opts = {}) {
  /** @type {Record<string, string>} */
  const headers = {};
  if (opts.body !== undefined && !(opts.body instanceof FormData)) {
    headers["Content-Type"] = "application/json"; // FormData sets its own boundary
  }
  const res = await fetch(path, { ...opts, headers });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail || detail;
    } catch (_) { /* not json */ }
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

/** A studio API route answered with an error status. */
export class ApiError extends Error {
  /**
   * @param {string} message
   * @param {number} status
   */
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/**
 * `/api/tracks/<id>[/<part>...]`, each piece URL-encoded.
 * @param {string} id
 * @param {...string} parts
 */
export function trackUrl(id, ...parts) {
  return ["/api/tracks", id, ...parts].map((p, i) => (i ? encodeURIComponent(p) : p)).join("/");
}
