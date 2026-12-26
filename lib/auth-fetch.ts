// Browser fetch wrapper for the session cookies: sends credentials, attaches the CSRF header on
// mutating requests, and on a 401 tries one silent refresh before sending the user to sign in.

const CSRF_COOKIE = "kai_csrf_token";
const GUEST_CSRF_COOKIE = "kai_guest_csrf_token";
const CSRF_HEADER = "X-KAI-CSRF-Token";
const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

// Staff endpoints that sit under the guest portal's address.
const STAFF_GUEST_PORTAL_PATHS = /\/guest-portal\/(generate-token|revoke-token|demo-token)$/;

// Staff and guest sessions can share a browser, so the token is chosen by the endpoint, not the page.
function readCsrfToken(target: string): string | null {
  if (typeof document === "undefined") return null;
  const path = new URL(target, window.location.origin).pathname;
  const isGuestCall =
    path.startsWith("/api/auth/guest/") || (path.includes("/guest-portal/") && !STAFF_GUEST_PORTAL_PATHS.test(path));
  const cookie = isGuestCall ? GUEST_CSRF_COOKIE : CSRF_COOKIE;
  const match = document.cookie.match(new RegExp(`(?:^|; )${cookie}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

function urlOf(input: RequestInfo | URL): string {
  return input instanceof Request ? input.url : String(input);
}

function withAuth(input: RequestInfo | URL, init: RequestInit): RequestInit {
  const headers = new Headers(init.headers);
  const method = (init.method ?? "GET").toUpperCase();
  const csrf = readCsrfToken(urlOf(input));
  if (MUTATING_METHODS.has(method) && csrf) headers.set(CSRF_HEADER, csrf);
  return { ...init, headers, credentials: "include" };
}

const REFRESHED_AT_KEY = "kai_session_refreshed_at";

function lastRefreshedAt(): number {
  try {
    return Number(window.localStorage.getItem(REFRESHED_AT_KEY)) || 0;
  } catch {
    return 0; // storage is blocked: every tab refreshes for itself, one at a time
  }
}

let refreshInFlight: Promise<boolean> | null = null;

// `sentAt` is when the rejected request went out. If another tab renewed the session after that, its new cookies
// are already in this browser and the request only needs repeating.
async function postRefresh(sentAt: number): Promise<boolean> {
  if (lastRefreshedAt() > sentAt) return true;
  try {
    const url = "/api/auth/operator/refresh";
    const res = await fetch(url, withAuth(url, { method: "POST" }));
    if (res.ok) {
      try {
        window.localStorage.setItem(REFRESHED_AT_KEY, String(Date.now()));
      } catch {
        // Storage is blocked; see lastRefreshedAt.
      }
    }
    return res.ok;
  } catch {
    return false;
  }
}

// One refresh at a time, across tabs where the browser supports it: a second concurrent refresh
// would present an already rotated token, which the server treats as theft and ends the session.
function refreshOnce(sentAt: number): Promise<boolean> {
  if (refreshInFlight) return refreshInFlight;
  const run = async (): Promise<boolean> =>
    typeof navigator !== "undefined" && navigator.locks
      ? await navigator.locks.request("kai-session-refresh", () => postRefresh(sentAt))
      : await postRefresh(sentAt);
  const inFlight = run().finally(() => {
    refreshInFlight = null;
  });
  refreshInFlight = inFlight;
  return inFlight;
}

function redirectToSignIn(loginPath: string): void {
  const next = `${window.location.pathname}${window.location.search}`;
  window.location.assign(`${loginPath}?next=${encodeURIComponent(next)}`);
}

export async function authFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  // Server-side calls have no browser session.
  if (typeof window === "undefined") return fetch(input, init);

  const sentAt = Date.now();
  const response = await fetch(input, withAuth(input, init));
  if (response.status !== 401) return response;

  const path = window.location.pathname;
  if (path === "/portal/login" || path === "/portal/reset-password" || path === "/my-retreat/login") return response;

  if (path === "/my-retreat" || path.startsWith("/my-retreat/")) {
    // A proposal link works without a session, so a 401 there is not a reason to leave the page.
    if (!new URLSearchParams(window.location.search).has("ref")) redirectToSignIn("/my-retreat/login");
    return response;
  }
  if (path !== "/portal" && !path.startsWith("/portal/")) return response;

  if (await refreshOnce(sentAt)) return fetch(input, withAuth(input, init));
  redirectToSignIn("/portal/login");
  return response;
}
