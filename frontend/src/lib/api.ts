import type { McpCallTrace, MonitoringReport, OperationDetails } from "./mcp-monitoring";
import { changesInventory, notifyInventoryChanged } from "./inventory-refresh";

const API_BASE = "/api/v1";

export type AuthMode = "local" | "sso";

let _token: string | null = null;
let _authMode: AuthMode | null = null;
let _authSessionGeneration = 0;
let _ssoCsrfToken: string | null = null;
const SAFE_AUTH_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const LOCAL_TOKEN_STORAGE_KEY = "akb_token";

const PRIVATE_ASSET_CACHE_MAX_ENTRIES = 32;
const PRIVATE_ASSET_CACHE_MAX_BYTES = 64 * 1024 * 1024;
const privateAssetCache = new Map<string, Blob>();
let privateAssetCacheBytes = 0;
type AssetFlight = {
  controller: AbortController;
  promise: Promise<Blob>;
  subscribers: number;
  settled: boolean;
};
const privateAssetFlights = new Map<string, AssetFlight>();
const privateAssetResetListeners = new Set<() => void>();

/** In-memory private media follows the same session/proof boundary as assets. */
export function subscribePrivateAssetReset(listener: () => void): () => void {
  privateAssetResetListeners.add(listener);
  return () => { privateAssetResetListeners.delete(listener); };
}

export function clearPrivateAssetCache() {
  privateAssetCache.clear();
  privateAssetCacheBytes = 0;
  for (const flight of privateAssetFlights.values()) flight.controller.abort();
  privateAssetFlights.clear();
  for (const listener of privateAssetResetListeners) listener();
}

type StoredTokenRead =
  | { available: true; value: string | null }
  | { available: false; value: null };

function readStoredToken(): StoredTokenRead {
  try {
    return { available: true, value: localStorage.getItem(LOCAL_TOKEN_STORAGE_KEY) };
  } catch {
    // Cookie-backed SSO must remain usable when storage is blocked by browser
    // policy. Local mode can still retain a token in memory for this tab.
    return { available: false, value: null };
  }
}

function writeStoredToken(token: string | null) {
  try {
    if (token) localStorage.setItem(LOCAL_TOKEN_STORAGE_KEY, token);
    else localStorage.removeItem(LOCAL_TOKEN_STORAGE_KEY);
  } catch {
    // Best effort only; `_token` remains the current tab's local carrier.
  }
}

export function setToken(t: string | null) {
  const stored = readStoredToken();
  if (_token !== t || (stored.available && stored.value !== t)) {
    _authSessionGeneration += 1;
    clearPrivateAssetCache();
    clearSharedVaultReads();
  }
  _token = t;
  writeStoredToken(t);
}

/**
 * Select the browser credential carrier from the server-owned auth policy.
 * A stale local JWT is destroyed as soon as an SSO policy is accepted, so an
 * explicit Authorization header can never shadow the HttpOnly SSO session.
 */
export function configureAuthTransport(mode: AuthMode | null) {
  if (_authMode !== mode) {
    _authMode = mode;
    _authSessionGeneration += 1;
    clearPrivateAssetCache();
  }
  const stored = readStoredToken();
  if (mode === "sso" && (_token !== null || (stored.available && stored.value !== null))) {
    setToken(null);
  }
}

function privateAssetCacheKey(
  sessionGeneration: number,
  fileId: string,
  vault: string,
  source?: { document: string; commit: string },
) {
  return [sessionGeneration, vault, source?.document ?? "live", source?.commit ?? "live", fileId].join("\u0000");
}

function readPrivateAssetCache(key: string): Blob | null {
  const blob = privateAssetCache.get(key);
  if (!blob) return null;
  // Map insertion order is the LRU order.
  privateAssetCache.delete(key);
  privateAssetCache.set(key, blob);
  return blob;
}

function writePrivateAssetCache(key: string, blob: Blob) {
  if (blob.size > PRIVATE_ASSET_CACHE_MAX_BYTES) return;
  const previous = privateAssetCache.get(key);
  if (previous) privateAssetCacheBytes -= previous.size;
  privateAssetCache.delete(key);
  privateAssetCache.set(key, blob);
  privateAssetCacheBytes += blob.size;
  while (
    privateAssetCache.size > PRIVATE_ASSET_CACHE_MAX_ENTRIES ||
    privateAssetCacheBytes > PRIVATE_ASSET_CACHE_MAX_BYTES
  ) {
    const oldest = privateAssetCache.entries().next().value as [string, Blob] | undefined;
    if (!oldest) break;
    privateAssetCache.delete(oldest[0]);
    privateAssetCacheBytes -= oldest[1].size;
  }
}

function waitForAssetFlight(flight: AssetFlight, signal?: AbortSignal): Promise<Blob> {
  if (!signal) return flight.promise;
  if (signal.aborted) return Promise.reject(new DOMException("Aborted", "AbortError"));
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Aborted", "AbortError"));
    signal.addEventListener("abort", abort, { once: true });
    flight.promise.then(resolve, reject).finally(() => {
      signal.removeEventListener("abort", abort);
    });
  });
}

export function getToken(): string | null {
  if (_authMode === "sso") return null;
  const stored = readStoredToken();
  if (stored.available && stored.value !== _token) {
    _token = stored.value;
    _authSessionGeneration += 1;
    clearPrivateAssetCache();
  }
  return _token;
}

export type AuthSessionSnapshot = Readonly<{ generation: number; token: string | null; mode: AuthMode | null; csrfToken: string | null }>;

export function authSessionSnapshot(): AuthSessionSnapshot {
  const token = getToken();
  // The readable CSRF cookie changes with every SSO browser session. It binds
  // a reviewed action to that session without exposing its HttpOnly credential.
  const csrfToken = _authMode === "sso" ? cookieValue(ssoCsrfCookieName()) : null;
  if (csrfToken !== _ssoCsrfToken) {
    _ssoCsrfToken = csrfToken;
    _authSessionGeneration += 1;
    clearPrivateAssetCache();
  }
  return { generation: _authSessionGeneration, token, mode: _authMode, csrfToken };
}

export function isCurrentAuthSession(snapshot: AuthSessionSnapshot): boolean {
  const current = authSessionSnapshot();
  return current.generation === snapshot.generation && current.token === snapshot.token && current.mode === snapshot.mode && current.csrfToken === snapshot.csrfToken;
}

let lifecycleAttempt: { snapshot: AuthSessionSnapshot } | null = null;
export function beginAccountLifecycle(snapshot: AuthSessionSnapshot): () => void {
  if (!isCurrentAuthSession(snapshot) || lifecycleAttempt) {
    throw new ApiError("Your session changed. Review this action again.", 409, { code: "account_identity_changed" });
  }
  const attempt = { snapshot };
  lifecycleAttempt = attempt;
  return () => { if (lifecycleAttempt === attempt) lifecycleAttempt = null; };
}

export function clearCompletedAccountSession(snapshot: AuthSessionSnapshot): boolean {
  if (!isCurrentAuthSession(snapshot)) return false;
  clearPrivateAssetCache();
  setToken(null);
  // SSO credentials are already revoked server-side. Leave the inert cookies
  // alone so a late response cannot erase a newer login, and invalidate old work.
  if (snapshot.mode === "sso") _authSessionGeneration += 1;
  return true;
}

function ssoCsrfCookieName(): string {
  return window.location.protocol === "https:"
    ? "__Host-akb_sso_csrf"
    : "akb_dev_sso_csrf";
}

/**
 * Error thrown by `api()` when the server returns a structured 4xx/5xx body
 * (FastAPI `HTTPException(detail=dict)`). Inherits from `Error` so existing
 * call sites that catch `Error` continue to work; new code can narrow with
 * `if (e instanceof ApiError) e.detail.foo`.
 */
export class ApiError<T = unknown> extends Error {
  status: number;
  detail: T;
  constructor(message: string, status: number, detail: T) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function withAuthCarrier(headers: HeadersInit | undefined, method: string): HeadersInit {
  const unsafeMethod = !SAFE_AUTH_METHODS.has(method.toUpperCase());
  if (headers instanceof Headers || Array.isArray(headers)) {
    const merged = new Headers(headers);
    if (_authMode === "local" && !merged.has("Authorization")) {
      const token = getToken();
      if (token) merged.set("Authorization", `Bearer ${token}`);
    }
    if (_authMode === "sso" && unsafeMethod && !merged.has("Authorization") && !merged.has("X-AKB-CSRF")) {
      const csrf = cookieValue(ssoCsrfCookieName());
      if (csrf) merged.set("X-AKB-CSRF", csrf);
    }
    return merged;
  }
  const merged = { ...(headers || {}) } as Record<string, string>;
  const hasHeader = (name: string) =>
    Object.keys(merged).some((candidate) => candidate.toLowerCase() === name.toLowerCase());
  if (_authMode === "local" && !hasHeader("Authorization")) {
    const token = getToken();
    if (token) merged.Authorization = `Bearer ${token}`;
  }
  if (_authMode === "sso" && unsafeMethod && !hasHeader("Authorization") && !hasHeader("X-AKB-CSRF")) {
    const csrf = cookieValue(ssoCsrfCookieName());
    if (csrf) merged["X-AKB-CSRF"] = csrf;
  }
  return merged;
}

function expireUnauthorizedSession(redirect: boolean) {
  if (_authMode === "local" || getToken() !== null) {
    setToken(null);
  } else {
    _authSessionGeneration += 1;
    clearPrivateAssetCache();
  }
  if (redirect && !location.pathname.startsWith("/auth")) {
    location.href =
      "/auth?next=" + encodeURIComponent(location.pathname + location.search);
  }
}

export async function authenticatedFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
  { unauthorized = "expire-and-redirect" }: {
    unauthorized?: "expire-and-redirect" | "expire" | "preserve-session";
  } = {},
): Promise<Response> {
  const rawUrl =
    typeof input === "string"
      ? input
      : input instanceof URL
        ? input.href
        : input.url;
  const resolvedUrl = new URL(rawUrl, window.location.href);
  if (resolvedUrl.origin !== window.location.origin) {
    throw new Error("Authenticated requests must remain same-origin");
  }
  const requestMethod = init?.method || (input instanceof Request ? input.method : "GET");
  const requestHeaders = init?.headers || (input instanceof Request ? input.headers : undefined);
  const requestSession = authSessionSnapshot();
  const res = await fetch(input, {
    ...init,
    credentials: "same-origin",
    headers: withAuthCarrier(requestHeaders, requestMethod),
  });
  if (res.status === 401) {
    const deferred = !isCurrentAuthSession(requestSession) ||
      (lifecycleAttempt !== null && lifecycleAttempt.snapshot.generation === requestSession.generation);
    if (unauthorized !== "preserve-session" && !deferred) {
      expireUnauthorizedSession(unauthorized === "expire-and-redirect");
    }
    const error = new ApiError("Unauthorized", 401, null);
    if (deferred) error.name = "DeferredSessionError";
    throw error;
  }
  return res;
}

export async function throwJsonApiError(res: Response): Promise<never> {
  const body = await res.json().catch(() => ({}));
  if (body && typeof body.detail === "object" && body.detail !== null) {
    const detail = body.detail as { message?: string };
    throw new ApiError(
      detail.message || `${res.status} ${res.statusText}`,
      res.status,
      body.detail,
    );
  }
  // The server can pair its top-level `code` with a legacy string `detail`.
  // Callers classify by code, so the coded envelope wins over the string.
  throw new ApiError(typeof body?.error === "string" ? body.error : typeof body?.detail === "string" ? body.detail : `${res.status} ${res.statusText}`, res.status, typeof body?.code === "string" ? body : body?.detail ?? null);
}

async function api<T>(
  path: string,
  opts?: RequestInit,
  unauthorized: "expire-and-redirect" | "expire" | "preserve-session" = "expire-and-redirect",
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((opts?.headers as Record<string, string>) || {}),
  };
  const res = await authenticatedFetch(
    `${API_BASE}${path}`,
    { ...opts, headers },
    { unauthorized },
  );
  if (!res.ok) {
    await throwJsonApiError(res);
  }
  const result = await res.json();
  if (changesInventory(path, opts?.method)) notifyInventoryChanged();
  return result;
}

async function apiText(path: string, opts?: RequestInit): Promise<string> {
  const res = await authenticatedFetch(`${API_BASE}${path}`, opts);
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `${res.status} ${res.statusText}`);
  }
  return res.text();
}

// ── Auth (no token) ──
/**
 * Safely parse an auth response. If the body isn't valid JSON (empty 401,
 * HTML error page from nginx, 502 from proxy, network blip), synthesize
 * `{ error }` so the form can show a readable message rather than the
 * browser-native "Failed to execute 'json' on 'Response'…" exception.
 */
async function parseAuthResponse(r: Response): Promise<any> {
  const text = await r.text().catch(() => "");
  if (!text) {
    return r.ok
      ? {}
      : { error: `${r.status} ${r.statusText || "Request failed"}` };
  }
  try {
    return JSON.parse(text);
  } catch {
    return {
      error: r.ok
        ? "Invalid server response"
        : `${r.status} ${r.statusText || "Request failed"}`,
    };
  }
}

export const authRegister = (
  username: string,
  email: string,
  password: string,
  display_name?: string,
) =>
  fetch(`${API_BASE}/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, email, password, display_name }),
  }).then(parseAuthResponse);

export const authLogin = (username: string, password: string) =>
  fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  }).then(parseAuthResponse);

export interface AuthProviderOption {
  provider_type: string;
  alias: string;
  display_name: string;
  login_url: string | null;
}

interface AuthConfigCapabilities {
  local_auth: { enabled: boolean };
  keycloak: {
    enabled: boolean;
    browser_session_ready: boolean;
  };
  providers: AuthProviderOption[];
  mcp_oauth: { enabled: boolean };
  personal_access_tokens: { enabled: boolean };
}

export type AuthConfig = AuthConfigCapabilities & (
  | { available: true; schema_version: 3; auth_mode: AuthMode; mcp_endpoint_url: string }
  | { available: false; schema_version: null; auth_mode: null; mcp_endpoint_url: null }
);

export const AUTH_CONFIG_UNAVAILABLE: AuthConfig = {
  available: false,
  schema_version: null,
  auth_mode: null,
  local_auth: { enabled: false },
  keycloak: {
    enabled: false,
    browser_session_ready: false,
  },
  providers: [],
  mcp_oauth: { enabled: false },
  personal_access_tokens: { enabled: false },
  mcp_endpoint_url: null,
};

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function hasExactKeys(
  value: Record<string, unknown> | null,
  expected: readonly string[],
): value is Record<string, unknown> {
  if (!value) return false;
  const actual = Object.keys(value).sort();
  const exact = [...expected].sort();
  return actual.length === exact.length && actual.every((key, index) => key === exact[index]);
}

function hasControlCharacters(value: string): boolean {
  return Array.from(value).some((character) => {
    const code = character.charCodeAt(0);
    return code < 0x20 || code === 0x7f;
  });
}

function isMcpEndpointUrl(value: unknown): value is string {
  if (typeof value !== "string" || !/^https?:\/\/[^/@]+\//.test(value) || /[\s\\?#]/.test(value) || hasControlCharacters(value)) {
    return false;
  }
  try {
    const url = new URL(value);
    return Boolean(url.hostname) && !url.username && !url.password && url.pathname.endsWith("/mcp/");
  } catch {
    return false;
  }
}

function parseV3AuthConfig(value: unknown): AuthConfig | null {
  const root = record(value);
  const localAuth = record(root?.local_auth);
  const keycloak = record(root?.keycloak);
  const mcpOauth = record(root?.mcp_oauth);
  const personalAccessTokens = record(root?.personal_access_tokens);
  const mcpEndpointUrl = root?.mcp_endpoint_url;
  const mode = root?.auth_mode;
  const providerValues = root?.providers;
  if (
    !hasExactKeys(root, [
      "schema_version", "auth_mode", "local_auth", "keycloak", "providers", "mcp_oauth",
      "personal_access_tokens", "mcp_endpoint_url",
    ]) ||
    !hasExactKeys(localAuth, ["enabled"]) ||
    !hasExactKeys(keycloak, ["enabled", "browser_session_ready"]) ||
    !hasExactKeys(mcpOauth, ["enabled"]) ||
    !hasExactKeys(personalAccessTokens, ["enabled"]) ||
    typeof personalAccessTokens.enabled !== "boolean" ||
    !isMcpEndpointUrl(mcpEndpointUrl) ||
    root?.schema_version !== 3 ||
    (mode !== "local" && mode !== "sso") ||
    typeof localAuth?.enabled !== "boolean" ||
    typeof keycloak?.enabled !== "boolean" ||
    typeof keycloak?.browser_session_ready !== "boolean" ||
    !Array.isArray(providerValues) ||
    providerValues.length > 100 ||
    typeof mcpOauth?.enabled !== "boolean" ||
    localAuth.enabled !== (mode === "local") ||
    keycloak.enabled !== (mode === "sso") ||
    (keycloak.browser_session_ready && !keycloak.enabled) ||
    (mode === "local" && providerValues.length !== 0)
  ) {
    return null;
  }
  const aliases = new Set<string>();
  const providers: AuthProviderOption[] = [];
  for (const value of providerValues) {
    const provider = record(value);
    if (!hasExactKeys(provider, ["provider_type", "alias", "display_name", "login_url"])) {
      return null;
    }
    const providerType = provider.provider_type;
    const alias = provider.alias;
    const displayName = provider.display_name;
    const loginUrl = provider.login_url;
    if (
      typeof providerType !== "string" ||
      !/^[a-z0-9][a-z0-9-]{0,79}$/.test(providerType) ||
      typeof alias !== "string" ||
      !/^[a-z0-9][a-z0-9._-]{0,62}$/.test(alias) ||
      aliases.has(alias) ||
      typeof displayName !== "string" ||
      !displayName.trim() ||
      displayName.length > 80 ||
      hasControlCharacters(displayName) ||
      (loginUrl !== null && typeof loginUrl !== "string") ||
      (!keycloak.browser_session_ready && loginUrl !== null) ||
      (keycloak.browser_session_ready && loginUrl !== `/api/v1/auth/sso/${alias}/login`)
    ) {
      return null;
    }
    aliases.add(alias);
    providers.push({
      provider_type: providerType,
      alias,
      display_name: displayName,
      login_url: loginUrl,
    });
  }
  return {
    available: true,
    schema_version: 3,
    auth_mode: mode,
    local_auth: { enabled: localAuth.enabled },
    keycloak: {
      enabled: keycloak.enabled,
      browser_session_ready: keycloak.browser_session_ready,
    },
    providers,
    mcp_oauth: { enabled: mcpOauth.enabled },
    personal_access_tokens: { enabled: personalAccessTokens.enabled },
    mcp_endpoint_url: mcpEndpointUrl,
  };
}

export function parseAuthConfig(value: unknown): AuthConfig {
  return parseV3AuthConfig(value) ?? AUTH_CONFIG_UNAVAILABLE;
}

/** Versioned public capabilities. Any transport/schema error is deny-all. */
export async function getAuthConfig(): Promise<AuthConfig> {
  try {
    const response = await fetch(`${API_BASE}/auth/config`, { cache: "no-store" });
    if (!response.ok) return AUTH_CONFIG_UNAVAILABLE;
    const config = parseAuthConfig(await response.json());
    if (config.available && config.auth_mode !== null) {
      configureAuthTransport(config.auth_mode);
    }
    return config;
  } catch {
    return AUTH_CONFIG_UNAVAILABLE;
  }
}

export interface AdminAuthConfig {
  available: boolean;
  schema_version: 1 | null;
  auth_mode: AuthMode | null;
  local: { enabled: boolean; login_url: string | null };
  keycloak: { enabled: boolean; login_url: string | null };
}

export const ADMIN_AUTH_CONFIG_UNAVAILABLE: AdminAuthConfig = {
  available: false,
  schema_version: null,
  auth_mode: null,
  local: { enabled: false, login_url: null },
  keycloak: { enabled: false, login_url: null },
};

export function parseAdminAuthConfig(value: unknown): AdminAuthConfig {
  const root = record(value);
  const local = record(root?.local);
  const keycloak = record(root?.keycloak);
  const mode = root?.auth_mode;
  const localUrl = local?.login_url;
  const keycloakUrl = keycloak?.login_url;
  if (
    !hasExactKeys(root, ["schema_version", "auth_mode", "local", "keycloak"]) ||
    !hasExactKeys(local, ["enabled", "login_url"]) ||
    !hasExactKeys(keycloak, ["enabled", "login_url"]) ||
    root?.schema_version !== 1 ||
    (mode !== "local" && mode !== "sso") ||
    typeof local?.enabled !== "boolean" ||
    typeof keycloak?.enabled !== "boolean" ||
    (localUrl !== null && typeof localUrl !== "string") ||
    (keycloakUrl !== null && typeof keycloakUrl !== "string") ||
    local.enabled !== (mode === "local") ||
    keycloak.enabled !== (mode === "sso") ||
    localUrl !== (mode === "local" ? "/api/v1/admin/auth/local/login" : null) ||
    keycloakUrl !== (mode === "sso" ? "/api/v1/admin/auth/keycloak/login" : null)
  ) {
    return ADMIN_AUTH_CONFIG_UNAVAILABLE;
  }
  return {
    available: true,
    schema_version: 1,
    auth_mode: mode,
    local: { enabled: local.enabled, login_url: localUrl },
    keycloak: { enabled: keycloak.enabled, login_url: keycloakUrl },
  };
}

export async function getAdminAuthConfig(): Promise<AdminAuthConfig> {
  try {
    const response = await fetch(`${API_BASE}/admin/auth/config`);
    if (!response.ok) return ADMIN_AUTH_CONFIG_UNAVAILABLE;
    const config = parseAdminAuthConfig(await response.json());
    if (config.available && config.auth_mode !== null) {
      configureAuthTransport(config.auth_mode);
    }
    return config;
  } catch {
    return ADMIN_AUTH_CONFIG_UNAVAILABLE;
  }
}

export interface AdminSession {
  schema_version: 1;
  auth_mode: AuthMode;
  user: {
    id: string;
    username: string;
    email: string;
    display_name: string | null;
    is_admin: true;
  };
}

function parseAdminSession(value: unknown): AdminSession {
  const root = record(value);
  const user = record(root?.user);
  const mode = root?.auth_mode;
  if (
    !hasExactKeys(root, ["schema_version", "auth_mode", "user"]) ||
    !hasExactKeys(user, ["id", "username", "email", "display_name", "is_admin"]) ||
    root?.schema_version !== 1 ||
    (mode !== "local" && mode !== "sso") ||
    typeof user?.id !== "string" ||
    typeof user?.username !== "string" ||
    typeof user?.email !== "string" ||
    (user?.display_name !== null && typeof user?.display_name !== "string") ||
    user?.is_admin !== true
  ) {
    throw new Error("Invalid product-admin session response");
  }
  return {
    schema_version: 1,
    auth_mode: mode,
    user: {
      id: user.id,
      username: user.username,
      email: user.email,
      display_name: user.display_name as string | null,
      is_admin: true,
    },
  };
}

function adminHeaders(headers?: HeadersInit): Headers {
  const result = new Headers(headers);
  const token = getToken();
  if (token) result.set("Authorization", `Bearer ${token}`);
  return result;
}

function cookieValue(name: string): string | null {
  const prefix = `${encodeURIComponent(name)}=`;
  for (const entry of document.cookie.split(";")) {
    const candidate = entry.trim();
    if (candidate.startsWith(prefix)) {
      try {
        return decodeURIComponent(candidate.slice(prefix.length));
      } catch {
        return null;
      }
    }
  }
  return null;
}

function adminCsrfCookieName(): string {
  return window.location.protocol === "https:"
    ? "__Host-akb_admin_csrf"
    : "akb_dev_admin_csrf";
}

export async function loginMcpMonitoring(username: string, password: string): Promise<void> {
  const response = await fetch(`${API_BASE}/admin/mcp-monitoring/auth/local/login`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!response.ok) await throwJsonApiError(response);
}

export async function logoutMcpMonitoring(): Promise<void> {
  const response = await fetch(`${API_BASE}/admin/mcp-monitoring/auth/logout`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-AKB-Monitoring-Logout": "1" },
  });
  if (!response.ok) await throwJsonApiError(response);
}

export async function getMcpMonitoring(query: URLSearchParams, signal?: AbortSignal): Promise<MonitoringReport> {
  const response = await fetch(`${API_BASE}/admin/mcp-monitoring?${query}`, {
    credentials: "same-origin",
    cache: "no-store",
    signal,
  });
  if (!response.ok) await throwJsonApiError(response);
  return response.json();
}

export async function getMcpOperationCalls(actor: string, operation: string, query: URLSearchParams, signal?: AbortSignal): Promise<OperationDetails> {
  const path = `${API_BASE}/admin/mcp-monitoring/operations/${encodeURIComponent(actor)}/${encodeURIComponent(operation)}/calls`;
  const response = await fetch(`${path}?${query}`, { credentials: "same-origin", cache: "no-store", signal });
  if (!response.ok) await throwJsonApiError(response);
  return response.json();
}

export async function getMcpCallTrace(id: string, signal?: AbortSignal): Promise<McpCallTrace> {
  const response = await fetch(`${API_BASE}/admin/mcp-monitoring/calls/${encodeURIComponent(id)}/trace`, {
    credentials: "same-origin", cache: "no-store", signal,
  });
  if (!response.ok) await throwJsonApiError(response);
  return response.json();
}

export async function getAdminSession(): Promise<AdminSession | null> {
  const response = await fetch(`${API_BASE}/admin/auth/session`, {
    credentials: "same-origin",
    headers: adminHeaders(),
  });
  if (response.status === 401 || response.status === 403) return null;
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminSession(await response.json());
}

export const adminLocalLogin = (username: string, password: string) =>
  fetch(`${API_BASE}/admin/auth/local/login`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  }).then(parseAuthResponse);

export async function adminLogout(): Promise<{ logout_url: string }> {
  const headers = adminHeaders();
  const csrf = cookieValue(adminCsrfCookieName());
  if (csrf) headers.set("X-AKB-Admin-CSRF", csrf);
  const response = await fetch(`${API_BASE}/admin/auth/logout`, {
    method: "POST",
    credentials: "same-origin",
    headers,
  });
  if (!response.ok) await throwJsonApiError(response);
  const payload = record(await response.json());
  if (
    !hasExactKeys(payload, ["logout_url"]) ||
    typeof payload.logout_url !== "string" ||
    !payload.logout_url ||
    payload.logout_url.length > 4096 ||
    hasControlCharacters(payload.logout_url)
  ) {
    throw new Error("Invalid product-admin logout response");
  }
  let navigation: URL;
  try {
    navigation = new URL(payload.logout_url, window.location.href);
  } catch {
    throw new Error("Invalid product-admin logout response");
  }
  if (
    !["http:", "https:"].includes(navigation.protocol) ||
    navigation.username !== "" ||
    navigation.password !== "" ||
    navigation.hash !== ""
  ) {
    throw new Error("Invalid product-admin logout response");
  }
  return {
    logout_url:
      navigation.origin === window.location.origin
        ? `${navigation.pathname}${navigation.search}`
        : navigation.href,
  };
}

export type AdminSsoProviderState =
  | "configured_disabled"
  | "enabled"
  | "configuration_error";

export interface AdminSsoProvider {
  provider_type: string;
  alias: string;
  display_name: string;
  state: AdminSsoProviderState;
  enabled: boolean;
  issuer: string | null;
  discovery_url: string | null;
  client_id: string | null;
  client_secret_configured: boolean;
  redirect_uri: string;
  post_logout_redirect_uri: string;
  capabilities: {
    supports_logout: boolean;
    supports_identity_migration: boolean;
  };
}

export interface AdminSsoCatalog {
  schema_version: 1;
  auth_mode: "sso";
  control_mode: "direct" | "delegated";
  supported_provider_types: string[];
  providers: AdminSsoProvider[];
}

function parseAdminSsoProvider(value: unknown): AdminSsoProvider {
  const provider = record(value);
  const capabilities = record(provider?.capabilities);
  const state = provider?.state;
  if (
    !hasExactKeys(provider, [
      "provider_type", "alias", "display_name", "state", "enabled", "issuer",
      "discovery_url", "client_id", "client_secret_configured",
      "redirect_uri", "post_logout_redirect_uri", "capabilities",
    ]) ||
    !hasExactKeys(capabilities, ["supports_logout", "supports_identity_migration"]) ||
    typeof provider.provider_type !== "string" ||
    !/^[a-z0-9][a-z0-9-]{0,79}$/.test(provider.provider_type) ||
    typeof provider.alias !== "string" ||
    !/^[a-z0-9][a-z0-9._-]{0,62}$/.test(provider.alias) ||
    typeof provider.display_name !== "string" ||
    !provider.display_name.trim() ||
    provider.display_name.length > 80 ||
    hasControlCharacters(provider.display_name) ||
    (state !== "configured_disabled" && state !== "enabled" && state !== "configuration_error") ||
    typeof provider.enabled !== "boolean" ||
    (state === "enabled" && provider.enabled !== true) ||
    (state === "configured_disabled" && provider.enabled !== false) ||
    (provider.issuer !== null && (
      typeof provider.issuer !== "string" ||
      provider.issuer.length > 2048 ||
      hasControlCharacters(provider.issuer)
    )) ||
    (provider.discovery_url !== null && (
      typeof provider.discovery_url !== "string" ||
      provider.discovery_url.length > 2048 ||
      hasControlCharacters(provider.discovery_url)
    )) ||
    (provider.client_id !== null && (
      typeof provider.client_id !== "string" ||
      provider.client_id.length > 255 ||
      hasControlCharacters(provider.client_id)
    )) ||
    typeof provider.client_secret_configured !== "boolean" || // pragma: allowlist secret
    typeof provider.redirect_uri !== "string" ||
    !provider.redirect_uri ||
    provider.redirect_uri.length > 2048 ||
    hasControlCharacters(provider.redirect_uri) ||
    typeof provider.post_logout_redirect_uri !== "string" ||
    !provider.post_logout_redirect_uri ||
    provider.post_logout_redirect_uri.length > 2048 ||
    hasControlCharacters(provider.post_logout_redirect_uri) ||
    ((state === "enabled" || state === "configured_disabled") && (
      provider.issuer === null ||
      provider.discovery_url === null ||
      provider.client_id === null ||
      provider.client_secret_configured !== true // pragma: allowlist secret
    )) ||
    typeof capabilities.supports_logout !== "boolean" ||
    typeof capabilities.supports_identity_migration !== "boolean"
  ) {
    throw new Error("Invalid SSO provider response");
  }
  return {
    provider_type: provider.provider_type,
    alias: provider.alias,
    display_name: provider.display_name,
    state,
    enabled: provider.enabled,
    issuer: provider.issuer as string | null,
    discovery_url: provider.discovery_url as string | null,
    client_id: provider.client_id as string | null,
    client_secret_configured: provider.client_secret_configured,
    redirect_uri: provider.redirect_uri,
    post_logout_redirect_uri: provider.post_logout_redirect_uri,
    capabilities: {
      supports_logout: capabilities.supports_logout,
      supports_identity_migration: capabilities.supports_identity_migration,
    },
  };
}

export function parseAdminSsoCatalog(value: unknown): AdminSsoCatalog {
  const root = record(value);
  const types = root?.supported_provider_types;
  const values = root?.providers;
  if (
    !hasExactKeys(root, [
      "schema_version", "auth_mode", "control_mode",
      "supported_provider_types", "providers",
    ]) ||
    root.schema_version !== 1 ||
    root.auth_mode !== "sso" ||
    (root.control_mode !== "direct" && root.control_mode !== "delegated") ||
    !Array.isArray(types) ||
    types.length > 32 ||
    types.some((type) => typeof type !== "string" || !/^[a-z0-9][a-z0-9-]{0,79}$/.test(type)) ||
    new Set(types).size !== types.length ||
    !Array.isArray(values) ||
    values.length > 100 ||
    (root.control_mode === "delegated" && values.length !== 0)
  ) {
    throw new Error("Invalid SSO provider catalog response");
  }
  const providers = values.map(parseAdminSsoProvider);
  if (
    new Set(providers.map((provider) => provider.alias)).size !== providers.length ||
    providers.some((provider) => !types.includes(provider.provider_type))
  ) {
    throw new Error("Invalid SSO provider catalog response");
  }
  return {
    schema_version: 1,
    auth_mode: "sso",
    control_mode: root.control_mode,
    supported_provider_types: types,
    providers,
  };
}

function adminSsoHeaders({ mutation = false }: { mutation?: boolean } = {}): Headers {
  const headers = adminHeaders();
  if (mutation) {
    headers.set("Content-Type", "application/json");
    const csrf = cookieValue(adminCsrfCookieName());
    if (csrf) headers.set("X-AKB-Admin-CSRF", csrf);
  }
  return headers;
}

export async function getAdminSsoCatalog(): Promise<AdminSsoCatalog> {
  const response = await fetch(`${API_BASE}/admin/sso/providers`, {
    credentials: "same-origin",
    headers: adminSsoHeaders(),
  });
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminSsoCatalog(await response.json());
}

export interface ConfigureAdminSsoProvider {
  provider_type: string;
  display_name: string;
  issuer: string;
  discovery_url: string;
  client_id: string;
  client_secret?: string;
}

async function parseAdminSsoMutation(response: Response): Promise<AdminSsoProvider> {
  if (!response.ok) await throwJsonApiError(response);
  const payload = record(await response.json());
  if (!hasExactKeys(payload, ["provider"])) {
    throw new Error("Invalid SSO provider mutation response");
  }
  return parseAdminSsoProvider(payload.provider);
}

export function configureAdminSsoProvider(
  alias: string,
  input: ConfigureAdminSsoProvider,
): Promise<AdminSsoProvider> {
  return fetch(`${API_BASE}/admin/sso/providers/${encodeURIComponent(alias)}`, {
    method: "PUT",
    credentials: "same-origin",
    headers: adminSsoHeaders({ mutation: true }),
    body: JSON.stringify(input),
  }).then(parseAdminSsoMutation);
}

export function setAdminSsoProviderEnabled(
  alias: string,
  enabled: boolean,
): Promise<AdminSsoProvider> {
  const verb = enabled ? "enable" : "disable";
  return fetch(
    `${API_BASE}/admin/sso/providers/${encodeURIComponent(alias)}/${verb}`,
    {
      method: "POST",
      credentials: "same-origin",
      headers: adminSsoHeaders({ mutation: true }),
    },
  ).then(parseAdminSsoMutation);
}

export interface AdminRealmResidueAccount {
  realm_user_id: string;
  username: string;
  created_at: string | null;
  /** Null for residue: nothing in AKB refers to this realm account. */
  arrival: { admission_id: string; last_seen_at: string } | null;
}

interface AdminRealmAccountResidueBase {
  schema_version: 1;
  scan_limit: number;
}

/**
 * Realm accounts minus (exact AKB bindings and recorded arrivals). An
 * unavailable read carries no counts at all, so it can never render as zero.
 */
export type AdminRealmAccountResidue =
  | (AdminRealmAccountResidueBase & {
      state: "available";
      unavailable_code: null;
      truncated: boolean;
      realm_account_count: number;
      bound_count: number;
      pending_arrival_count: number;
      residue_count: number;
      accounts: AdminRealmResidueAccount[];
    })
  | (AdminRealmAccountResidueBase & {
      state: "unavailable";
      unavailable_code: string;
      truncated: null;
      realm_account_count: null;
      bound_count: null;
      pending_arrival_count: null;
      residue_count: null;
      accounts: null;
    });

const REALM_RESIDUE_KEYS = [
  "schema_version", "state", "unavailable_code", "scan_limit", "truncated",
  "realm_account_count", "bound_count", "pending_arrival_count",
  "residue_count", "accounts",
] as const;
const REALM_RESIDUE_SCAN_LIMIT_MAX = 10_000;
const REALM_RESIDUE_LIST_MAX = 1_000;
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function isCount(value: unknown, max: number): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 && value <= max;
}

function isBoundedText(value: unknown, max: number): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= max && !hasControlCharacters(value);
}

function isTimestamp(value: unknown): value is string {
  return typeof value === "string" && value.length <= 64 && /^\d{4}-\d{2}-\d{2}T/.test(value) && !Number.isNaN(Date.parse(value));
}

function parseRealmResidueAccount(value: unknown): AdminRealmResidueAccount {
  const account = record(value);
  if (!hasExactKeys(account, ["realm_user_id", "username", "created_at", "arrival"])) {
    throw new Error("Invalid realm account residue response");
  }
  const arrival = account.arrival === null ? null : record(account.arrival);
  if (
    !isBoundedText(account.realm_user_id, 1024) ||
    !isBoundedText(account.username, 255) ||
    (account.created_at !== null && !isTimestamp(account.created_at)) ||
    (account.arrival !== null && (
      !hasExactKeys(arrival, ["admission_id", "last_seen_at"]) ||
      typeof arrival.admission_id !== "string" ||
      !UUID_PATTERN.test(arrival.admission_id) ||
      !isTimestamp(arrival.last_seen_at)
    ))
  ) {
    throw new Error("Invalid realm account residue response");
  }
  return {
    realm_user_id: account.realm_user_id,
    username: account.username,
    created_at: account.created_at as string | null,
    arrival: arrival === null
      ? null
      : { admission_id: arrival.admission_id as string, last_seen_at: arrival.last_seen_at as string },
  };
}

export function parseAdminRealmAccountResidue(value: unknown): AdminRealmAccountResidue {
  const root = record(value);
  if (
    !hasExactKeys(root, REALM_RESIDUE_KEYS) ||
    root.schema_version !== 1 ||
    !isCount(root.scan_limit, REALM_RESIDUE_SCAN_LIMIT_MAX) ||
    root.scan_limit < 1
  ) {
    throw new Error("Invalid realm account residue response");
  }
  const scanLimit = root.scan_limit;
  if (root.state === "unavailable") {
    if (
      typeof root.unavailable_code !== "string" ||
      !/^[a-z0-9_]{1,80}$/.test(root.unavailable_code) ||
      root.truncated !== null ||
      root.realm_account_count !== null ||
      root.bound_count !== null ||
      root.pending_arrival_count !== null ||
      root.residue_count !== null ||
      root.accounts !== null
    ) {
      throw new Error("Invalid realm account residue response");
    }
    return {
      schema_version: 1,
      state: "unavailable",
      unavailable_code: root.unavailable_code,
      scan_limit: scanLimit,
      truncated: null,
      realm_account_count: null,
      bound_count: null,
      pending_arrival_count: null,
      residue_count: null,
      accounts: null,
    };
  }
  const values = root.accounts;
  if (
    root.state !== "available" ||
    root.unavailable_code !== null ||
    typeof root.truncated !== "boolean" ||
    !isCount(root.realm_account_count, scanLimit) ||
    !isCount(root.bound_count, scanLimit) ||
    !isCount(root.pending_arrival_count, scanLimit) ||
    !isCount(root.residue_count, scanLimit) ||
    // Every account read lands in exactly one partition.
    root.realm_account_count !== root.bound_count + root.pending_arrival_count + root.residue_count ||
    !Array.isArray(values) ||
    values.length > REALM_RESIDUE_LIST_MAX ||
    values.length > root.pending_arrival_count + root.residue_count
  ) {
    throw new Error("Invalid realm account residue response");
  }
  const accounts = values.map(parseRealmResidueAccount);
  const listedResidue = accounts.filter((account) => account.arrival === null).length;
  if (
    new Set(accounts.map((account) => account.realm_user_id)).size !== accounts.length ||
    listedResidue > root.residue_count ||
    accounts.length - listedResidue > root.pending_arrival_count
  ) {
    throw new Error("Invalid realm account residue response");
  }
  return {
    schema_version: 1,
    state: "available",
    unavailable_code: null,
    scan_limit: scanLimit,
    truncated: root.truncated,
    realm_account_count: root.realm_account_count,
    bound_count: root.bound_count,
    pending_arrival_count: root.pending_arrival_count,
    residue_count: root.residue_count,
    accounts,
  };
}

export async function getAdminRealmAccountResidue(): Promise<AdminRealmAccountResidue> {
  const response = await fetch(`${API_BASE}/admin/sso/realm-account-residue`, {
    credentials: "same-origin",
    headers: adminSsoHeaders(),
  });
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminRealmAccountResidue(await response.json());
}

// ── Provider ownership and operation requests (product admin) ──

/** Who owns a provider alias, and what the screen must echo to change it. */
export interface AdminSsoOwnership {
  schema_version: 1;
  target_id: string;
  provider_alias: string;
  owner_id: string | null;
  revision: number;
  fingerprint: string;
  provider_secret_revision: string | null;
  drifted: boolean;
  emergency_disabled: boolean;
}

const OWNERSHIP_KEYS = [
  "schema_version", "target_id", "provider_alias", "owner_id", "revision", "fingerprint",
  "provider_secret_revision", "drifted", "emergency_disabled",
] as const;
const SHA256_PATTERN = /^[a-f0-9]{64}$/;
const PROVIDER_ALIAS_PATTERN = /^[a-z0-9][a-z0-9._-]{0,62}$/;

function isNullableText(value: unknown, max: number): value is string | null {
  return value === null || isBoundedText(value, max);
}

export function parseAdminSsoOwnership(value: unknown): AdminSsoOwnership {
  const root = record(value);
  if (
    !hasExactKeys(root, OWNERSHIP_KEYS) ||
    root.schema_version !== 1 ||
    typeof root.target_id !== "string" || !UUID_PATTERN.test(root.target_id) ||
    typeof root.provider_alias !== "string" || !PROVIDER_ALIAS_PATTERN.test(root.provider_alias) ||
    !isNullableText(root.owner_id, 255) ||
    !isCount(root.revision, Number.MAX_SAFE_INTEGER) ||
    typeof root.fingerprint !== "string" || !SHA256_PATTERN.test(root.fingerprint) ||
    !isNullableText(root.provider_secret_revision, 255) ||
    typeof root.drifted !== "boolean" ||
    typeof root.emergency_disabled !== "boolean"
  ) {
    throw new Error("Invalid SSO provider ownership response");
  }
  return {
    schema_version: 1,
    target_id: root.target_id,
    provider_alias: root.provider_alias,
    owner_id: root.owner_id,
    revision: root.revision,
    fingerprint: root.fingerprint,
    provider_secret_revision: root.provider_secret_revision,
    drifted: root.drifted,
    emergency_disabled: root.emergency_disabled,
  };
}

export async function getAdminSsoOwnership(alias: string): Promise<AdminSsoOwnership> {
  const response = await fetch(`${API_BASE}/admin/sso/providers/${encodeURIComponent(alias)}/ownership`, {
    credentials: "same-origin",
    headers: adminSsoHeaders(),
  });
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminSsoOwnership(await response.json());
}

/** A compare-and-set on exactly the revision and fingerprint the screen showed. */
export interface AdminSsoOwnershipChange {
  owner_id: string | null;
  expected_revision: number;
  expected_fingerprint: string;
  clear_emergency: boolean;
}

export async function setAdminSsoOwnership(
  alias: string,
  input: AdminSsoOwnershipChange,
): Promise<AdminSsoOwnership> {
  const response = await fetch(`${API_BASE}/admin/sso/providers/${encodeURIComponent(alias)}/ownership`, {
    method: "PUT",
    credentials: "same-origin",
    headers: adminSsoHeaders({ mutation: true }),
    body: JSON.stringify(input),
  });
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminSsoOwnership(await response.json());
}

export type AdminSsoOperationRequestStatus =
  | "pending" | "approved" | "denied" | "cancelled" | "expired" | "collected";
export type AdminSsoProviderVerb = "configure" | "enable" | "disable";

export interface AdminSsoConfigureSummary {
  provider_type: string;
  display_name: string;
  issuer: string;
  discovery_url: string;
  client_id: string;
  client_secret_supplied: boolean;
}

export interface AdminSsoOperationRequestDocument {
  schema_version: 1;
  request_id: string;
  kind: "ownership_claim" | "provider_grant";
  installation_id: string;
  target_id: string;
  provider_alias: string;
  owner_id: string;
  requested_by: string;
  requested_token_id: string;
  request_nonce?: string;
  expected_realm_id?: string;
  claim: { expected_revision: number; expected_fingerprint: string } | null;
  grant: {
    operation_id: string;
    source: {
      auth_mode: "local" | "sso";
      issuer: string | null;
      runtime_generation: number;
      sso_session_epoch: string | null;
      source_revision: string | null;
    };
    expected_provider_revision: number;
    verbs: AdminSsoProviderVerb[];
    provider_payload_sha256: Partial<Record<AdminSsoProviderVerb, string>>;
    configure_summary: AdminSsoConfigureSummary | null;
    ttl_seconds: number;
    provider_secret_revision: string | null;
    recipient_public_key: string;
  } | null;
}

/**
 * A secret-free operation request. The parser accepts exactly these keys, so a
 * response that ever carried a credential would be refused, not rendered.
 */
export interface AdminSsoOperationRequest {
  schema_version: 1;
  request_id: string;
  request_sha256: string;
  request: AdminSsoOperationRequestDocument;
  status: AdminSsoOperationRequestStatus;
  created_at: string;
  expires_at: string;
  requester_username: string | null;
  decided_by: string | null;
  decider_username: string | null;
  decided_at: string | null;
  operation_expires_at: string | null;
  closed_at: string | null;
}

const OPERATION_REQUEST_KEYS = [
  "schema_version", "request_id", "request_sha256", "request", "status", "created_at", "expires_at",
  "requester_username", "decided_by", "decider_username", "decided_at", "operation_expires_at", "closed_at",
] as const;
const OPERATION_REQUEST_DOCUMENT_KEYS = [
  "schema_version", "request_id", "kind", "installation_id", "target_id", "provider_alias", "owner_id",
  "requested_by", "requested_token_id", "claim", "grant",
] as const;
const OPERATION_REQUEST_DOCUMENT_OPTIONAL_KEYS = ["request_nonce", "expected_realm_id"] as const;
const OPERATION_GRANT_KEYS = [
  "operation_id", "source", "expected_provider_revision", "verbs", "provider_payload_sha256",
  "configure_summary", "ttl_seconds", "provider_secret_revision", "recipient_public_key",
] as const;
const CONFIGURE_SUMMARY_KEYS = [
  "provider_type", "display_name", "issuer", "discovery_url", "client_id", "client_secret_supplied",
] as const;
const OPERATION_REQUEST_STATUSES: readonly AdminSsoOperationRequestStatus[] = [
  "pending", "approved", "denied", "cancelled", "expired", "collected",
];
const PROVIDER_VERBS: readonly AdminSsoProviderVerb[] = ["configure", "enable", "disable"];
const OPERATION_REQUEST_LIST_MAX = 100;

function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID_PATTERN.test(value);
}

function isNullableTimestamp(value: unknown): value is string | null {
  return value === null || isTimestamp(value);
}

function parseConfigureSummary(value: unknown): AdminSsoConfigureSummary {
  const summary = record(value);
  if (
    !hasExactKeys(summary, CONFIGURE_SUMMARY_KEYS) ||
    !isBoundedText(summary.provider_type, 80) ||
    !isBoundedText(summary.display_name, 80) ||
    !isBoundedText(summary.issuer, 2048) ||
    !isBoundedText(summary.discovery_url, 2048) ||
    !isBoundedText(summary.client_id, 255) ||
    typeof summary.client_secret_supplied !== "boolean" // pragma: allowlist secret
  ) {
    throw new Error("Invalid SSO operation request response");
  }
  return {
    provider_type: summary.provider_type,
    display_name: summary.display_name,
    issuer: summary.issuer,
    discovery_url: summary.discovery_url,
    client_id: summary.client_id,
    client_secret_supplied: summary.client_secret_supplied,
  };
}

function parseOperationGrant(value: unknown): NonNullable<AdminSsoOperationRequestDocument["grant"]> {
  const grant = record(value);
  const source = record(grant?.source);
  const hashes = record(grant?.provider_payload_sha256);
  const verbs = grant?.verbs;
  if (
    !hasExactKeys(grant, OPERATION_GRANT_KEYS) ||
    !hasExactKeys(source, ["auth_mode", "issuer", "runtime_generation", "sso_session_epoch", "source_revision"]) ||
    (source.auth_mode !== "local" && source.auth_mode !== "sso") ||
    !isNullableText(source.issuer, 2048) ||
    !isCount(source.runtime_generation, Number.MAX_SAFE_INTEGER) ||
    (source.sso_session_epoch !== null && !isUuid(source.sso_session_epoch)) ||
    (source.source_revision !== null && (typeof source.source_revision !== "string" || !/^[a-f0-9]{40}$/.test(source.source_revision))) ||
    !isUuid(grant.operation_id) ||
    !isCount(grant.expected_provider_revision, Number.MAX_SAFE_INTEGER) ||
    !Array.isArray(verbs) ||
    verbs.length === 0 ||
    verbs.some((verb) => !PROVIDER_VERBS.includes(verb as AdminSsoProviderVerb)) ||
    new Set(verbs).size !== verbs.length ||
    !hashes ||
    Object.keys(hashes).sort().join() !== [...verbs].sort().join() ||
    Object.values(hashes).some((hash) => typeof hash !== "string" || !SHA256_PATTERN.test(hash)) ||
    !isCount(grant.ttl_seconds, 600) ||
    grant.ttl_seconds < 1 ||
    !isNullableText(grant.provider_secret_revision, 255) ||
    typeof grant.recipient_public_key !== "string" ||
    !/^[A-Za-z0-9_-]{43}$/.test(grant.recipient_public_key) ||
    (verbs.includes("configure") !== (grant.configure_summary !== null))
  ) {
    throw new Error("Invalid SSO operation request response");
  }
  return {
    operation_id: grant.operation_id,
    source: {
      auth_mode: source.auth_mode,
      issuer: source.issuer,
      runtime_generation: source.runtime_generation,
      sso_session_epoch: source.sso_session_epoch as string | null,
      source_revision: source.source_revision as string | null,
    },
    expected_provider_revision: grant.expected_provider_revision,
    verbs: verbs as AdminSsoProviderVerb[],
    provider_payload_sha256: hashes as Partial<Record<AdminSsoProviderVerb, string>>,
    configure_summary: grant.configure_summary === null ? null : parseConfigureSummary(grant.configure_summary),
    ttl_seconds: grant.ttl_seconds,
    provider_secret_revision: grant.provider_secret_revision,
    recipient_public_key: grant.recipient_public_key,
  };
}

function parseOperationRequestDocument(value: unknown): AdminSsoOperationRequestDocument {
  const document = record(value);
  const claim = document?.claim === null ? null : record(document?.claim);
  const optionalKeys = document
    ? OPERATION_REQUEST_DOCUMENT_OPTIONAL_KEYS.filter((key) => Object.prototype.hasOwnProperty.call(document, key))
    : [];
  if (
    !hasExactKeys(document, [...OPERATION_REQUEST_DOCUMENT_KEYS, ...optionalKeys]) ||
    document.schema_version !== 1 ||
    !isUuid(document.request_id) ||
    (document.kind !== "ownership_claim" && document.kind !== "provider_grant") ||
    !isUuid(document.installation_id) ||
    !isUuid(document.target_id) ||
    typeof document.provider_alias !== "string" || !PROVIDER_ALIAS_PATTERN.test(document.provider_alias) ||
    !isBoundedText(document.owner_id, 255) ||
    !isUuid(document.requested_by) ||
    !isUuid(document.requested_token_id) ||
    (optionalKeys.includes("request_nonce") && !isUuid(document.request_nonce)) ||
    (optionalKeys.includes("expected_realm_id") && !isUuid(document.expected_realm_id)) ||
    (document.kind === "ownership_claim") !== (claim !== null && document.grant === null) ||
    (claim !== null && (
      !hasExactKeys(claim, ["expected_revision", "expected_fingerprint"]) ||
      !isCount(claim.expected_revision, Number.MAX_SAFE_INTEGER) ||
      typeof claim.expected_fingerprint !== "string" || !SHA256_PATTERN.test(claim.expected_fingerprint)
    ))
  ) {
    throw new Error("Invalid SSO operation request response");
  }
  return {
    schema_version: 1,
    request_id: document.request_id,
    kind: document.kind,
    installation_id: document.installation_id,
    target_id: document.target_id,
    provider_alias: document.provider_alias,
    owner_id: document.owner_id,
    requested_by: document.requested_by,
    requested_token_id: document.requested_token_id,
    ...(optionalKeys.includes("request_nonce") ? { request_nonce: document.request_nonce as string } : {}),
    ...(optionalKeys.includes("expected_realm_id") ? { expected_realm_id: document.expected_realm_id as string } : {}),
    claim: claim === null ? null : {
      expected_revision: claim.expected_revision as number,
      expected_fingerprint: claim.expected_fingerprint as string,
    },
    grant: document.kind === "provider_grant" ? parseOperationGrant(document.grant) : null,
  };
}

export function parseAdminSsoOperationRequest(value: unknown): AdminSsoOperationRequest {
  const root = record(value);
  if (
    !hasExactKeys(root, OPERATION_REQUEST_KEYS) ||
    root.schema_version !== 1 ||
    !isUuid(root.request_id) ||
    typeof root.request_sha256 !== "string" || !SHA256_PATTERN.test(root.request_sha256) ||
    !OPERATION_REQUEST_STATUSES.includes(root.status as AdminSsoOperationRequestStatus) ||
    !isTimestamp(root.created_at) ||
    !isTimestamp(root.expires_at) ||
    !isNullableText(root.requester_username, 255) ||
    (root.decided_by !== null && !isUuid(root.decided_by)) ||
    !isNullableText(root.decider_username, 255) ||
    !isNullableTimestamp(root.decided_at) ||
    !isNullableTimestamp(root.operation_expires_at) ||
    !isNullableTimestamp(root.closed_at) ||
    ((root.status === "approved" || root.status === "denied" || root.status === "collected") &&
      (root.decided_by === null || root.decided_at === null))
  ) {
    throw new Error("Invalid SSO operation request response");
  }
  const request = parseOperationRequestDocument(root.request);
  if (request.request_id !== root.request_id) {
    throw new Error("Invalid SSO operation request response");
  }
  return {
    schema_version: 1,
    request_id: root.request_id,
    request_sha256: root.request_sha256,
    request,
    status: root.status as AdminSsoOperationRequestStatus,
    created_at: root.created_at,
    expires_at: root.expires_at,
    requester_username: root.requester_username,
    decided_by: root.decided_by as string | null,
    decider_username: root.decider_username,
    decided_at: root.decided_at,
    operation_expires_at: root.operation_expires_at,
    closed_at: root.closed_at,
  };
}

export function parseAdminSsoOperationRequests(value: unknown): AdminSsoOperationRequest[] {
  const root = record(value);
  const values = root?.requests;
  if (
    !hasExactKeys(root, ["schema_version", "requests"]) ||
    root.schema_version !== 1 ||
    !Array.isArray(values) ||
    values.length > OPERATION_REQUEST_LIST_MAX
  ) {
    throw new Error("Invalid SSO operation request list response");
  }
  const requests = values.map(parseAdminSsoOperationRequest);
  if (new Set(requests.map((request) => request.request_id)).size !== requests.length) {
    throw new Error("Invalid SSO operation request list response");
  }
  return requests;
}

export async function getAdminSsoOperationRequests(): Promise<AdminSsoOperationRequest[]> {
  const response = await fetch(`${API_BASE}/admin/sso/operation-requests`, {
    credentials: "same-origin",
    headers: adminSsoHeaders(),
  });
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminSsoOperationRequests(await response.json());
}

async function decideAdminSsoOperationRequest(
  requestId: string,
  decision: "approve" | "deny",
  requestSha256: string,
): Promise<AdminSsoOperationRequest> {
  const response = await fetch(
    `${API_BASE}/admin/sso/operation-requests/${encodeURIComponent(requestId)}/${decision}`,
    {
      method: "POST",
      credentials: "same-origin",
      headers: adminSsoHeaders({ mutation: true }),
      body: JSON.stringify({ expected_request_sha256: requestSha256 }),
    },
  );
  if (!response.ok) await throwJsonApiError(response);
  return parseAdminSsoOperationRequest(await response.json());
}

/** Approve exactly the request digest the screen showed. */
export const approveAdminSsoOperationRequest = (requestId: string, requestSha256: string) =>
  decideAdminSsoOperationRequest(requestId, "approve", requestSha256);

/** Deny exactly the request digest the screen showed. */
export const denyAdminSsoOperationRequest = (requestId: string, requestSha256: string) =>
  decideAdminSsoOperationRequest(requestId, "deny", requestSha256);

// ── Auth (ordinary browser session) ──
export interface AvatarState {
  revision: string | null;
  url: string | null;
  width?: number;
  height?: number;
}

export interface ProfileAvatarCapabilities {
  supported: boolean;
  can_upload: boolean;
  can_remove: boolean;
  reason: string | null;
  max_upload_bytes: number;
  allowed_content_types: string[];
}

export interface CurrentUser {
  user_id: string;
  username: string;
  email: string;
  display_name: string | null;
  is_admin: boolean;
  auth_method: string;
  account_kind?: "human" | "service";
  key_class: string | null;
  avatar?: AvatarState;
  profile_capabilities?: { avatar?: ProfileAvatarCapabilities };
}

export { getProfilePhotoBlob, uploadProfilePhoto, removeProfilePhoto } from "./api-profile-photo";

export const getMe = (
  { redirectOnUnauthorized = true }: { redirectOnUnauthorized?: boolean } = {},
) => api<CurrentUser>(
  "/auth/me",
  undefined,
  redirectOnUnauthorized ? "expire-and-redirect" : "expire",
);

export interface OrdinaryLogoutResult {
  mode: AuthMode;
  logout_url: string;
}

export async function logoutOrdinarySession(): Promise<OrdinaryLogoutResult> {
  const mode = _authMode === "sso" ? "sso" : "local";
  if (mode === "local") {
    setToken(null);
    return { mode, logout_url: "/auth" };
  }
  const response = await authenticatedFetch(
    `${API_BASE}/auth/logout`,
    { method: "POST" },
    { unauthorized: "preserve-session" },
  );
  if (!response.ok) await throwJsonApiError(response);
  const payload = record(await response.json());
  if (
    !hasExactKeys(payload, ["logout_url"]) ||
    typeof payload.logout_url !== "string" ||
    !payload.logout_url ||
    payload.logout_url.length > 4096 ||
    hasControlCharacters(payload.logout_url)
  ) {
    throw new Error("Invalid SSO logout response");
  }
  let navigation: URL;
  try {
    navigation = new URL(payload.logout_url);
  } catch {
    throw new Error("Invalid SSO logout response");
  }
  if (
    !["http:", "https:"].includes(navigation.protocol) ||
    navigation.username !== "" ||
    navigation.password !== "" ||
    navigation.hash !== ""
  ) {
    throw new Error("Invalid SSO logout response");
  }
  _authSessionGeneration += 1;
  clearPrivateAssetCache();
  return { mode, logout_url: navigation.href };
}

export const createPAT = (name: string, scopes?: string[], expires_days?: number) =>
  api<any>("/auth/tokens", { method: "POST", body: JSON.stringify({ name, scopes, expires_days }) });
export const listPATs = () => api<{ tokens: import("./api-pat-issuance").PatMetadata[] }>("/auth/tokens");
export const revokePAT = (id: string) => api<any>(`/auth/tokens/${id}`, { method: "DELETE" });

// ── Vaults ──
export interface VaultTemplateCollection {
  path: string;
  name: string;
}

export interface VaultTemplateSummary {
  name: string;
  display_name: string;
  description: string;
  collection_count: number;
  collections: VaultTemplateCollection[];
}

export const listVaultTemplates = () =>
  api<VaultTemplateSummary[]>("/vaults/templates");

// Several shell surfaces ask for these on the same navigation. Concurrent
// identical reads share one request; nothing is kept after it settles.
const inFlightReads = new Map<string, Promise<unknown>>();
/** A foreground identity/ACL proof starts a new owner for shell reads. */
export function clearSharedVaultReads() {
  inFlightReads.clear();
}
function sharedRead<T>(path: string): Promise<T> {
  const pending = inFlightReads.get(path);
  if (pending) return pending as Promise<T>;
  const request = api<T>(path).finally(() => {
    // A detached old request must not delete its replacement's ownership.
    if (inFlightReads.get(path) === request) inFlightReads.delete(path);
  });
  inFlightReads.set(path, request);
  return request;
}

export const listVaults = () => sharedRead<{ vaults: any[] }>("/my/vaults");
export const createVault = (
  name: string,
  description?: string,
  template?: string,
) => {
  const params = new URLSearchParams({ name });
  if (description) params.set("description", description);
  if (template) params.set("template", template);
  return api<any>(`/vaults?${params}`, { method: "POST" });
};
export const getVaultInfo = (vault: string) => sharedRead<any>(`/vaults/${vault}/info`);
export interface UserIdentityRef {
  id: string;
  username: string;
}

export interface DirectoryUser extends UserIdentityRef {
  display_name: string | null;
  email: string;
  account_kind: "human" | "service";
  account_status: string;
}

export interface VaultMember extends DirectoryUser {
  role: "reader" | "writer" | "admin" | "owner";
  since?: string | null;
}

const userReferenceBody = (user: UserIdentityRef | string) =>
  typeof user === "string"
    ? { user }
    : { user: user.username, user_id: user.id };

export const getVaultMembers = (vault: string) =>
  api<{ members: VaultMember[] }>(`/vaults/${vault}/members`);
export const grantAccess = (
  vault: string,
  user: UserIdentityRef | string,
  role: string,
) =>
  api<any>(`/vaults/${vault}/grant`, {
    method: "POST",
    body: JSON.stringify({ ...userReferenceBody(user), role }),
  });
export const revokeAccess = (vault: string, user: UserIdentityRef | string) =>
  api<any>(`/vaults/${vault}/revoke`, {
    method: "POST",
    body: JSON.stringify(userReferenceBody(user)),
  });
export const transferOwnership = (vault: string, user: UserIdentityRef | string) => {
  const reference = userReferenceBody(user);
  return api<any>(`/vaults/${vault}/transfer`, {
    method: "POST",
    body: JSON.stringify({
      new_owner: reference.user,
      new_owner_id: "user_id" in reference ? reference.user_id : undefined,
    }),
  });
};
export const archiveVault = (vault: string) =>
  api<any>(`/vaults/${vault}/archive`, { method: "POST" });
export const unarchiveVault = (vault: string) =>
  api<any>(`/vaults/${vault}/unarchive`, { method: "POST" });
export const updateVault = (
  vault: string,
  patch: { description?: string; public_access?: string },
) => api<any>(`/vaults/${vault}`, { method: "PATCH", body: JSON.stringify(patch) });
export const deleteVaultPermanent = (vault: string) =>
  api<any>(`/vaults/${vault}`, { method: "DELETE" });

// ── Collections ──
export interface CollectionRowSummary {
  path: string;
  name: string;
  summary: string | null;
  doc_count: number;
}

export interface CollectionCreateResult {
  ok: true;
  created: boolean;
  collection: CollectionRowSummary;
}

export interface CollectionDeleteResult {
  ok: true;
  collection: string;
  deleted_docs: number;
  deleted_files: number;
  deleted_sub_collections: number;
  deleted_tables?: number;
}

export interface CollectionNotEmptyDetail {
  message: string;
  doc_count: number;
  file_count: number;
  sub_collection_count: number;
  table_count?: number;
}

export const createCollection = (vault: string, path: string, summary?: string) =>
  api<CollectionCreateResult>(`/collections/${encodeURIComponent(vault)}`, {
    method: "POST",
    body: JSON.stringify({ path, summary }),
  });

/**
 * Update collection metadata on backends that implement the collection PATCH
 * contract. Older AKB servers only expose POST + DELETE and answer 404/405;
 * callers must keep their view usable and surface an upgrade hint instead of
 * treating that compatibility response as a generic failure.
 */
export const updateCollection = (vault: string, path: string, summary: string | null) => {
  const segs = path.split("/").map(encodeURIComponent).join("/");
  return api<CollectionCreateResult>(
    `/collections/${encodeURIComponent(vault)}/${segs}`,
    {
      method: "PATCH",
      body: JSON.stringify({ summary }),
    },
  );
};

export const deleteCollection = (vault: string, path: string, recursive: boolean) => {
  // Path may contain '/' — backend uses {path:path} catch-all. Encode segments
  // individually so '/' stays as a separator.
  const segs = path.split("/").map(encodeURIComponent).join("/");
  const qs = recursive ? "?recursive=true" : "";
  return api<CollectionDeleteResult>(
    `/collections/${encodeURIComponent(vault)}/${segs}${qs}`,
    { method: "DELETE" },
  );
};

// ── Documents ──
export const putDocument = (data: any) =>
  api<any>("/documents", { method: "POST", body: JSON.stringify(data) });
export const getDocument = (vault: string, id: string, version?: string) => {
  const path = `/documents/${vault}/${encodeURIComponent(id)}`;
  return api<any>(
    version ? `${path}?version=${encodeURIComponent(version)}` : path,
  );
};

export interface DocumentHistoryEntry {
  hash: string;
  message: string;
  author: string;
  author_name?: string | null;
  date: string;
}

export interface DocumentHistoryResult {
  kind: "document_history";
  uri?: string;
  history: DocumentHistoryEntry[];
  /**
   * `activity` is an explicit compatibility mode for a frontend deployed in
   * front of a server that predates the document-lineage endpoint. It keeps
   * version browsing available, but the UI labels the reduced guarantee.
   */
  source: "document" | "activity";
}

export interface DocumentDiff {
  kind: "document_diff";
  file: string;
  commit: string;
  type: "added" | "deleted" | "modified" | "unknown" | "unchanged";
  diff: string;
  error?: string | null;
  /** Additive fields understood by newer servers; the current UI does not require them. */
  base_commit?: string | null;
  additions?: number;
  deletions?: number;
  hunks?: number;
  truncated?: boolean;
}

/**
 * Status-preserving failure for the version-history surfaces.
 *
 * The generic API helper historically discarded status when FastAPI returned
 * a string `detail`. History/Diff need the status to distinguish an old
 * server's 404/405 from lost access or a retryable server failure.
 */
export class DocumentRevisionApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "DocumentRevisionApiError";
    this.status = status;
  }
}

async function documentRevisionJson<T>(path: string): Promise<T> {
  const response = await authenticatedFetch(`${API_BASE}${path}`);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = body?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : typeof detail?.message === "string"
          ? detail.message
          : typeof body?.error === "string"
            ? body.error
            : `${response.status} ${response.statusText || "Request failed"}`;
    throw new DocumentRevisionApiError(message, response.status);
  }
  return response.json() as Promise<T>;
}

export async function getDocumentHistory(
  vault: string,
  id: string,
  limit = 20,
): Promise<DocumentHistoryResult> {
  const query = new URLSearchParams({ limit: String(limit) });
  const result = await documentRevisionJson<{
    kind: "document_history";
    uri: string;
    history: DocumentHistoryEntry[];
  }>(
    `/history/${encodeURIComponent(vault)}/${encodeURIComponent(id)}?${query}`,
  );
  return { ...result, source: "document" };
}

function activityEntryToDocumentHistory(entry: ActivityEntry): DocumentHistoryEntry | null {
  if (!entry.hash) return null;
  return {
    hash: entry.hash,
    message: entry.subject || entry.summary || "Document update",
    author: entry.author || entry.agent || "Unknown author",
    author_name: entry.author_name ?? null,
    date: entry.date || entry.timestamp || "",
  };
}

export async function getDocumentHistoryWithFallback(
  vault: string,
  id: string,
  limit = 20,
): Promise<DocumentHistoryResult> {
  try {
    return await getDocumentHistory(vault, id, limit);
  } catch (error) {
    if (
      !(error instanceof DocumentRevisionApiError) ||
      (error.status !== 404 && error.status !== 405)
    ) {
      throw error;
    }
  }

  const legacy = await getVaultActivity(vault, { collection: id, limit });
  return {
    kind: "document_history",
    history: legacy.activity
      .map(activityEntryToDocumentHistory)
      .filter((entry): entry is DocumentHistoryEntry => entry !== null),
    source: "activity",
  };
}

export function getDocumentDiff(
  vault: string,
  id: string,
  commit: string,
): Promise<DocumentDiff> {
  const query = new URLSearchParams({ commit });
  return documentRevisionJson<DocumentDiff>(
    `/diff/${encodeURIComponent(vault)}/${encodeURIComponent(id)}?${query}`,
  );
}

export interface DocumentUpdateInput {
  content?: string;
  title?: string;
  type?: string;
  status?: "draft" | "active" | "archived";
  tags?: string[];
  domain?: string | null;
  summary?: string | null;
  depends_on?: string[];
  related_to?: string[];
  message?: string;
  expected_commit?: string;
  expected_content_hash?: string;
  title_conflict_policy?: "allow" | "reject";
}

export interface DocumentUpdateResult {
  path?: string;
  current_commit?: string | null;
  commit_hash?: string | null;
  [key: string]: unknown;
}

export const updateDocument = (vault: string, id: string, data: DocumentUpdateInput) =>
  api<DocumentUpdateResult>(
    `/documents/${vault}/${encodeURIComponent(id)}`,
    { method: "PATCH", body: JSON.stringify(data) },
  );

export interface DocumentMoveInput {
  collection?: string;
  slug?: string;
  message?: string;
  title_conflict_policy?: "allow" | "reject";
}

export interface DocumentMoveResult {
  kind: "document_write";
  uri: string;
  vault: string;
  path: string;
  commit_hash: string;
  current_commit?: string | null;
  previous_commit?: string | null;
  action?: string | null;
}

/** Move a document without changing its stable resource identity.
 *
 * The backend owns Git history, old-URI aliases, relationships, publications,
 * and destination collision checks. Callers must navigate to `result.path`
 * rather than predicting the server-normalized destination.
 */
export const moveDocument = (
  vault: string,
  id: string,
  data: DocumentMoveInput,
) =>
  api<DocumentMoveResult>(
    `/documents/${encodeURIComponent(vault)}/${encodeURIComponent(id)}/move`,
    { method: "POST", body: JSON.stringify(data) },
  );

export const deleteDocument = (vault: string, id: string) =>
  api<any>(`/documents/${vault}/${encodeURIComponent(id)}`, { method: "DELETE" });

// ── Editor image assets ──
export interface AssetUploadResponse {
  kind?: "attachment";
  id: string;
  /** Stable target persisted in document Markdown. */
  target: string;
  /** Same stable target for the existing editor wire shape; never a runtime URL. */
  url?: string;
  name: string;
  mime_type: string;
  size_bytes: number;
  unclaimed_expires_at?: string | null;
  source_file_uri?: string;
}

/**
 * Upload an editor image as a raw request body. This deliberately does not use
 * `api()`: that helper always injects `Content-Type: application/json`, while
 * the asset endpoint validates the image MIME from this header.
 */
export async function uploadAsset(
  vault: string,
  file: File,
  signal?: AbortSignal,
): Promise<AssetUploadResponse> {
  const params = new URLSearchParams({ filename: file.name });
  const headers: Record<string, string> = { "Content-Type": file.type };

  const res = await authenticatedFetch(
    `${API_BASE}/assets/${encodeURIComponent(vault)}?${params}`,
    { method: "POST", headers, body: file, signal },
  );
  if (!res.ok) {
    await throwJsonApiError(res);
  }
  return res.json();
}

export interface AttachmentRetentionPolicy {
  kind: "attachment_policy";
  vault: string;
  server_time: string;
  unclaimed_ttl_hours: number;
  revision_retention_days: number;
}

/** Read the active server policy used to bound recoverable attachment drafts. */
export const getAttachmentRetentionPolicy = (vault: string) =>
  api<AttachmentRetentionPolicy>(
    `/assets/${encodeURIComponent(vault)}/policy`,
  );

export interface AttachmentMetadata {
  kind: "attachment";
  target: string;
  status: "unclaimed" | "claimed" | "expired";
  unclaimed_expires_at?: string | null;
}

/** Resolve an attachment through the same document/user reachability boundary as its bytes. */
export async function getAttachmentMetadata(
  vault: string,
  fileId: string,
  source?: { document?: string; commit?: string },
): Promise<AttachmentMetadata> {
  const params = new URLSearchParams();
  if (source?.document) params.set("document", source.document);
  if (source?.commit) params.set("commit", source.commit);
  const query = params.toString();
  const response = await authenticatedFetch(
    `${API_BASE}/assets/${encodeURIComponent(vault)}/${encodeURIComponent(fileId)}/metadata${query ? `?${query}` : ""}`,
  );
  if (!response.ok) await throwJsonApiError(response);
  return response.json() as Promise<AttachmentMetadata>;
}

/** Copy a confirmed standalone image File into an independent Attachment. */
export const copyFileToAttachment = (vault: string, fileId: string) =>
  api<AssetUploadResponse>(
    `/assets/${encodeURIComponent(vault)}/from-file/${encodeURIComponent(fileId)}`,
    { method: "POST" },
  );

/** Fetch a private asset with the app's Bearer credential for blob rendering. */
export async function getAssetBlob(
  fileId: string,
  vault: string,
  signal?: AbortSignal,
  source?: { document: string; commit: string },
): Promise<Blob> {
  const fetchBlob = async (requestSignal?: AbortSignal) => {
    const params = new URLSearchParams({ vault });
    if (source) {
      params.set("document", source.document);
      params.set("commit", source.commit);
    }
    const res = await authenticatedFetch(
      `/api/assets/${encodeURIComponent(fileId)}?${params}`,
      { signal: requestSignal },
    );
    if (!res.ok) throw new Error(`Image unavailable (${res.status})`);
    return res.blob();
  };

  // An HttpOnly SSO cookie can be replaced by another tab without a storage
  // event. Do not serve a persistent private blob cache until the foreground
  // identity recheck in Layout has observed that change.
  if (_authMode === "sso") return fetchBlob(signal);

  // The cache is scoped to an in-memory auth generation, never raw credential
  // material. Login, logout, mode changes, and 401 expiry all rotate it.
  const cacheKey = privateAssetCacheKey(_authSessionGeneration, fileId, vault, source);
  const cached = readPrivateAssetCache(cacheKey);
  if (cached) return cached;

  let flight = privateAssetFlights.get(cacheKey);
  if (!flight) {
    const controller = new AbortController();
    const entry: AssetFlight = {
      controller,
      subscribers: 0,
      settled: false,
      promise: Promise.resolve(new Blob()),
    };
    entry.promise = (async () => {
      const blob = await fetchBlob(controller.signal);
      writePrivateAssetCache(cacheKey, blob);
      return blob;
    })().finally(() => {
      entry.settled = true;
      if (privateAssetFlights.get(cacheKey) === entry) {
        privateAssetFlights.delete(cacheKey);
      }
    });
    flight = entry;
    privateAssetFlights.set(cacheKey, flight);
  }
  flight.subscribers += 1;
  try {
    return await waitForAssetFlight(flight, signal);
  } finally {
    flight.subscribers -= 1;
    if (!flight.settled && flight.subscribers === 0) flight.controller.abort();
  }
}

/** Best-effort cleanup for an upload that never reached a document commit. */
export async function discardAsset(vault: string, fileId: string): Promise<void> {
  const res = await authenticatedFetch(
    `${API_BASE}/assets/${encodeURIComponent(vault)}/${encodeURIComponent(fileId)}`,
    { method: "DELETE", keepalive: true },
    // Cleanup is best effort and may race with logout.  Its 401 must not
    // invalidate an otherwise live session or abort unrelated image reads.
    { unauthorized: "preserve-session" },
  );
  if (res.ok) return;
  await throwJsonApiError(res);
}

// ── Vault files ──
import { notifyInventoryChanged as notifyConfirmedFileInventory } from "@/lib/inventory-refresh";

export type FileUploadStage = "preparing" | "uploading" | "confirming";

export interface VaultFileUploadOptions {
  collection?: string;
  description?: string;
  onStageChange?: (stage: FileUploadStage) => void;
}

export interface VaultFileUploadResult {
  kind: "file";
  uri: string;
  vault: string;
  name: string;
  collection?: string | null;
  mime_type: string;
  size_bytes: number;
  content_hash?: string;
  version?: string | null;
}

export interface VaultFileDeleteResult {
  kind: "file";
  uri?: string | null;
  vault: string;
  collection?: string | null;
  name: string;
  deleted: true;
}

export class VaultFileUploadUncertainError extends Error {
  readonly #session: AuthSessionSnapshot;

  constructor(public readonly vault: string, public readonly fileId: string, cause: unknown, session = authSessionSnapshot()) {
    super("The upload may already be saved, but its confirmation could not be verified. Check this upload before uploading the file again.", { cause });
    this.name = "VaultFileUploadUncertainError";
    this.#session = session;
  }

  checkUpload(): Promise<VaultFileUploadResult> {
    return confirmVaultFileUpload(this.vault, this.fileId, this.#session);
  }
}

function verifiedUploadResult(value: unknown, vault: string): VaultFileUploadResult {
  const data = value as Partial<VaultFileUploadResult> | null;
  if (!data || data.kind !== "file" || typeof data.uri !== "string" || !data.uri ||
      typeof data.name !== "string" || typeof data.mime_type !== "string" ||
      typeof data.size_bytes !== "number" || !Number.isFinite(data.size_bytes) || data.size_bytes < 0) {
    throw new Error("The server returned an incomplete upload confirmation.");
  }
  return { ...data, vault } as VaultFileUploadResult;
}

/** Retry the same reservation and reconcile a lost success through the
 * confirmed-only metadata read. Never reserve or delete a File here. */
function requireUploadSession(session: AuthSessionSnapshot) {
  if (!isCurrentAuthSession(session)) {
    throw new Error("The account changed during upload. Check the file in the original account before uploading again.");
  }
}

export async function confirmVaultFileUpload(
  vault: string, fileId: string, session = authSessionSnapshot(),
): Promise<VaultFileUploadResult> {
  const path = `/files/${encodeURIComponent(vault)}/${encodeURIComponent(fileId)}`;
  let failure: unknown;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    requireUploadSession(session);
    try {
      const data = await api<unknown>(`${path}/confirm`, { method: "POST" });
      requireUploadSession(session);
      return verifiedUploadResult(data, vault);
    } catch (caught: unknown) {
      failure = caught;
      requireUploadSession(session);
      try {
        const data = await api<unknown>(path);
        requireUploadSession(session);
        const confirmed = verifiedUploadResult(data, vault);
        notifyConfirmedFileInventory(vault);
        return confirmed;
      } catch {
        // Pending uploads are intentionally absent from the metadata read.
        // A failed observation is not authorization to roll back a File.
      }
      if (caught instanceof ApiError && caught.status >= 400 && caught.status < 500 &&
          caught.status !== 408 && caught.status !== 429) break;
    }
  }
  throw new VaultFileUploadUncertainError(vault, fileId, failure, session);
}

/**
 * Complete the backend's presigned file flow from the browser: reserve the
 * file record, PUT the bytes directly to object storage, then certify the
 * upload. The stage callback keeps the modal honest during the multi-request
 * operation without exposing storage implementation details in its copy.
 */
export async function uploadVaultFile(
  vault: string,
  file: File,
  options: VaultFileUploadOptions = {},
): Promise<VaultFileUploadResult> {
  const session = authSessionSnapshot();
  const mimeType = file.type || "application/octet-stream";
  const params = new URLSearchParams({
    filename: file.name,
    mime_type: mimeType,
  });
  const collection = options.collection?.trim();
  const description = options.description?.trim();
  if (collection) params.set("collection", collection);
  if (description) params.set("description", description);

  options.onStageChange?.("preparing");
  const prepare = await authenticatedFetch(
    `${API_BASE}/files/${encodeURIComponent(vault)}/upload?${params}`,
    { method: "POST" },
  );
  if (!prepare.ok) await throwJsonApiError(prepare);
  const reservation = (await prepare.json()) as {
    uri: string;
    upload_url: string;
    deduplicated?: boolean;
  };
  const fileIdMatch = reservation.uri?.match(/\/file\/([^/?#]+)$/);
  const fileId = fileIdMatch ? decodeURIComponent(fileIdMatch[1]) : "";
  if (!fileId || !reservation.upload_url) {
    throw new Error("The server returned an incomplete upload reservation.");
  }

  let confirmationStarted = false;
  try {
    requireUploadSession(session);
    if (!reservation.deduplicated) {
      options.onStageChange?.("uploading");
      const transfer = await fetch(reservation.upload_url, {
        method: "PUT",
        headers: { "Content-Type": mimeType },
        body: file,
      });
      if (!transfer.ok) {
        throw new Error(`File transfer failed (${transfer.status}).`);
      }
    }

    options.onStageChange?.("confirming");
    requireUploadSession(session);
    confirmationStarted = true;
    return await confirmVaultFileUpload(vault, fileId, session);
  } catch (error) {
    if (!confirmationStarted && !reservation.deduplicated && isCurrentAuthSession(session)) {
      try {
        const cleanup = await authenticatedFetch(
          `${API_BASE}/files/${encodeURIComponent(vault)}/${encodeURIComponent(fileId)}/cancel-upload`,
          { method: "POST" },
          { unauthorized: "preserve-session" },
        );
        requireUploadSession(session);
        if (!cleanup.ok) throw new Error("Pending upload cancellation could not be verified.", { cause: error });
        const cancellation = await cleanup.json() as { state?: string };
        if (cancellation.state === "confirmed") {
          return await confirmVaultFileUpload(vault, fileId, session);
        }
        if (!["cancelled", "absent"].includes(cancellation.state || "")) {
          throw new Error("Pending upload cancellation could not be verified.", { cause: error });
        }
      } catch (cleanupError) {
        // Older servers can lack pending-only cancellation. Let their pending
        // lifecycle expire; never fall back to an ordinary File DELETE.
        requireUploadSession(session);
        throw new VaultFileUploadUncertainError(vault, fileId, cleanupError, session);
      }
    }
    throw error;
  }
}

export interface VaultFileDownloadResult {
  kind: "file";
  name?: string;
  download_url: string;
  mime_type?: string;
  size_bytes?: number;
  content_hash?: string;
  version?: string | null;
  expires_in?: number;
}

/** Resolve a standalone File to a short-lived download URL for viewing. */
export async function getVaultFileDownloadUrl(
  vault: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<VaultFileDownloadResult> {
  const response = await authenticatedFetch(
    `${API_BASE}/files/${encodeURIComponent(vault)}/${encodeURIComponent(fileId)}/download`,
    { signal },
  );
  if (!response.ok) await throwJsonApiError(response);
  return response.json() as Promise<VaultFileDownloadResult>;
}

export const deleteVaultFile = (vault: string, fileId: string) =>
  api<VaultFileDeleteResult>(
    `/files/${encodeURIComponent(vault)}/${encodeURIComponent(fileId)}`,
    { method: "DELETE" },
  );

// ── Vault tables ──
export interface VaultTableColumnInput {
  name: string;
  type: string;
  required?: boolean;
  unique?: boolean;
  default?: unknown;
  enum?: unknown[];
  primary_key?: boolean;
}

export interface VaultTableCreateInput {
  name: string;
  description?: string;
  collection?: string;
  columns: VaultTableColumnInput[];
}

export interface VaultTableCreateResult {
  kind?: "table";
  uri?: string;
  vault?: string;
  name?: string;
  table?: string;
  created?: boolean;
}

export interface VaultTableDeleteResult {
  kind: "table";
  uri: string;
  vault: string;
  collection?: string | null;
  name: string;
  deleted: true;
}

export interface VaultTableInfo {
  kind?: "table";
  uri?: string;
  vault?: string;
  collection?: string | null;
  name: string;
  description?: string;
  columns: VaultTableColumnInput[];
  row_count?: number;
  created_at?: string;
}

export interface VaultTableQueryResult {
  kind: "table_query";
  vault?: string;
  table?: string;
  columns: string[];
  items: Record<string, unknown>[];
  total: number;
}

export interface VaultTableRowsQueryOptions {
  countExact?: boolean;
  limit?: number;
  offset?: number;
  order?: string;
  filters?: Array<{ column: string; expression: string }>;
  signal?: AbortSignal;
}

export class TableRowConflictError extends Error {
  rowId: string;

  constructor(rowId: string, action: "update" | "delete") {
    super(
      action === "update"
        ? "This row changed after you opened it. Review the current values or overwrite them explicitly."
        : "This row changed after you opened it. Its latest version must be reviewed before deletion.",
    );
    this.name = "TableRowConflictError";
    this.rowId = rowId;
  }
}

export const createVaultTable = (
  vault: string,
  input: VaultTableCreateInput,
) =>
  api<VaultTableCreateResult>(`/tables/${encodeURIComponent(vault)}`, {
    method: "POST",
    body: JSON.stringify({
      ...input,
      description: input.description?.trim() || "",
      collection: input.collection?.trim() || undefined,
    }),
  });

export const listVaultTables = (vault: string, { includeRowCounts = true } = {}) =>
  api<{ items: VaultTableInfo[] }>(`/tables/${encodeURIComponent(vault)}${includeRowCounts ? "" : "?include_row_counts=false"}`);

export const listVaultTableRows = (
  vault: string,
  table: string,
  {
    limit = 50,
    offset = 0,
    order = "created_at.desc,id.desc",
    filters = [],
    countExact = true,
    signal,
  }: VaultTableRowsQueryOptions = {},
) => {
  const query = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
    order,
  });
  for (const filter of filters) query.append(filter.column, filter.expression);
  return api<VaultTableQueryResult>(
    `/tables/${encodeURIComponent(vault)}/${encodeURIComponent(table)}/rows?${query}`,
    { headers: countExact ? { Prefer: "count=exact" } : undefined, signal },
  );
};

export async function getVaultTableRow(
  vault: string,
  table: string,
  rowId: string,
  signal?: AbortSignal,
): Promise<Record<string, unknown> | null> {
  const result = await listVaultTableRows(vault, table, {
    countExact: false,
    limit: 1,
    order: "id.asc",
    filters: [{ column: "id", expression: `eq.${rowId}` }],
    signal,
  });
  return result.items[0] || null;
}

export const insertVaultTableRow = (
  vault: string,
  table: string,
  row: Record<string, unknown>,
) =>
  api<VaultTableQueryResult>(
    `/tables/${encodeURIComponent(vault)}/${encodeURIComponent(table)}/rows?select=*`,
    {
      method: "POST",
      headers: { Prefer: "return=representation" },
      body: JSON.stringify(row),
    },
  );

export const updateVaultTableRow = (
  vault: string,
  table: string,
  rowId: string,
  changes: Record<string, unknown>,
  options: { expectedUpdatedAt?: string; force?: boolean } = {},
) => {
  const query = new URLSearchParams({ id: `eq.${rowId}`, select: "*" });
  if (options.expectedUpdatedAt && !options.force) {
    query.set("updated_at", `eq.${options.expectedUpdatedAt}`);
  }
  return api<VaultTableQueryResult>(
    `/tables/${encodeURIComponent(vault)}/${encodeURIComponent(table)}/rows?${query}`,
    {
      method: "PATCH",
      headers: { Prefer: "return=representation" },
      body: JSON.stringify(changes),
    },
  ).then((result) => {
    if (options.expectedUpdatedAt && !options.force && result.items.length === 0) {
      throw new TableRowConflictError(rowId, "update");
    }
    return result;
  });
};

export const deleteVaultTableRow = (
  vault: string,
  table: string,
  rowId: string,
  options: { expectedUpdatedAt?: string; force?: boolean } = {},
) => {
  const query = new URLSearchParams({ id: `eq.${rowId}`, select: "id" });
  if (options.expectedUpdatedAt && !options.force) {
    query.set("updated_at", `eq.${options.expectedUpdatedAt}`);
  }
  return api<VaultTableQueryResult>(
    `/tables/${encodeURIComponent(vault)}/${encodeURIComponent(table)}/rows?${query}`,
    {
      method: "DELETE",
      headers: { Prefer: "return=representation" },
    },
  ).then((result) => {
    if (options.expectedUpdatedAt && !options.force && result.items.length === 0) {
      throw new TableRowConflictError(rowId, "delete");
    }
    return result;
  });
};

export const deleteVaultTable = (vault: string, tableName: string) =>
  api<VaultTableDeleteResult>(
    `/tables/${encodeURIComponent(vault)}/${encodeURIComponent(tableName)}`,
    { method: "DELETE" },
  );

// ── Browse ──
export type ArchiveScope = "unarchived" | "archived" | "all";

export interface BrowseOptions {
  archive_scope?: ArchiveScope;
  page_size?: number;
  cursor?: string;
  content_type?: "all" | "collections" | "resources" | "documents" | "tables" | "files";
  name_query?: string;
  signal?: AbortSignal;
}

export const browseVault = (vault: string, collection?: string, depth = 1, options: BrowseOptions = {}) => {
  const p = new URLSearchParams({ depth: String(depth) });
  if (collection) p.set("collection", collection);
  if (options.archive_scope) p.set("archive_scope", options.archive_scope);
  if (options.page_size !== undefined) p.set("page_size", String(options.page_size));
  if (options.cursor) p.set("cursor", options.cursor);
  if (options.content_type) p.set("content_type", options.content_type);
  if (options.name_query) p.set("name_query", options.name_query);
  return api<{
    archive_scope?: ArchiveScope;
    vault: string;
    path: string;
    context?: {
      type: "vault" | "collection";
      uri: string;
      name: string;
      path: string;
      summary?: string | null;
      description?: string | null;
      ancestry?: { path: string; name: string }[] | null;
    } | null;
    items: any[];
    scanned?: number | null;
    complete?: boolean | null;
    next_cursor?: string | null;
    name_query?: string | null;
  }>(`/browse/${encodeURIComponent(vault)}?${p}`, { signal: options.signal });
};

export interface KnowledgeImportResult {
  format: string;
  vault: string;
  created: number;
  skipped: number;
  failed: number;
  uris: string[];
  skipped_paths: string[];
  reserved: string[];
  errors: Array<{ path: string; error: string }>;
}

/** Import an OKF-compatible ZIP without forcing the JSON content type used by
 *  `api()`. The browser owns the multipart boundary for this FormData body. */
export async function importKnowledgeBundle(
  vault: string,
  file: File,
): Promise<KnowledgeImportResult> {
  const body = new FormData();
  body.append("file", file);
  const res = await authenticatedFetch(
    `${API_BASE}/vaults/${encodeURIComponent(vault)}/import?format=okf&status=active`,
    { method: "POST", body },
  );
  if (!res.ok) await throwJsonApiError(res);
  return res.json();
}

// ── Search ──
// `total` is the legacy alias of `returned` (kept until the SPA / agent
// prompts stop reading it). New fields per backend PR #39:
//   - returned: items in `results` after limit + rerank
//   - total_matches: deduped prefetch-pool size, NOT a corpus-wide count
//     (vector ANN is top-K; see backend SearchResponse docstring)
//   - truncated / hint: set when the prefetch pool filled, meaning the
//     corpus may contain more hits than the response surfaces (#77 / 0.2.5).
export interface SearchResponse {
  archive_scope?: ArchiveScope;
  query: string;
  total: number;
  returned: number;
  total_matches: number;
  truncated?: boolean;
  hint?: string | null;
  // Set when the retrieval index hit a transient failure (vector-store outage
  // or a degraded leg): results may be incomplete/empty — NOT a genuine
  // zero-match (backend issue #189). `degradation_reason` names the cause.
  degraded?: boolean;
  degradation_reason?: string | null;
  results: any[];
}
// Scope a search to one or more vaults. The backend `vault` query param is
// repeatable (`?vault=a&vault=b`); omit it for all accessible vaults.
const vaultScopeParams = (vaults?: string[] | string): string[] =>
  (Array.isArray(vaults) ? vaults : vaults ? [vaults] : []).filter(Boolean);

export interface SearchOptions {
  archive_scope?: ArchiveScope;
  collection?: string;
  source_type?: "document" | "file" | "table";
  doc_types?: string[];
  tags?: string[];
  include_archived?: boolean;
  regex?: boolean;
  case_sensitive?: boolean;
  include_text_files?: boolean;
}

function appendSearchOptions(p: URLSearchParams, options: SearchOptions, literal: boolean) {
  if (options.archive_scope) p.set("archive_scope", options.archive_scope);
  if (options.collection) p.set("collection", options.collection);
  for (const type of options.doc_types || []) p.append("doc_types", type);
  for (const tag of options.tags || []) p.append("tags", tag);
  if (options.include_archived !== undefined) p.set("include_archived", String(options.include_archived));
  if (literal) {
    if (options.include_text_files) p.set("include_text_files", "true");
    if (options.regex !== undefined) p.set("regex", String(options.regex));
    if (options.case_sensitive !== undefined) p.set("case_sensitive", String(options.case_sensitive));
  } else if (options.source_type) p.set("source_type", options.source_type);
}

export const searchDocs = (
  query: string,
  vaults?: string[] | string,
  limit = 10,
  options: SearchOptions = {},
  requestOptions: Pick<RequestInit, "signal"> = {},
) => {
  const p = new URLSearchParams({ q: query, limit: String(limit) });
  for (const v of vaultScopeParams(vaults)) p.append("vault", v);
  appendSearchOptions(p, options, false);
  return api<SearchResponse>(`/search?${p}`, requestOptions);
};

export interface GrepMatch {
  line?: number | null;
  section: string | null;
  text: string;
}
export interface GrepDoc {
  resource_type?: string | null;
  revision?: string | null;
  content_hash?: string | null;
  status?: string | null;
  uri: string;
  vault: string;
  path: string;
  title: string;
  matches: GrepMatch[];
}
// Grep response (default mode). `total_*` reflect the full ILIKE scan
// across the corpus; `returned_*` reflect what fit under `limit` in
// `results`. `truncated=true` + `hint` are set when the corpus has more
// matches than the response surfaces — switch to count_only or
// files_with_matches at the agent / caller level (backend #76 / 0.2.4).
export interface GrepResponse {
  total_resources?: number;
  returned_resources?: number;
  archive_scope?: ArchiveScope;
  pattern: string;
  regex: boolean;
  returned_docs?: number;
  returned_matches?: number;
  total_docs: number;
  total_matches: number;
  truncated?: boolean;
  hint?: string | null;
  results: GrepDoc[];
}
export const grepDocs = (query: string, vaults?: string[] | string, limit = 20, options: SearchOptions = {}) => {
  const p = new URLSearchParams({ q: query, limit: String(limit) });
  for (const v of vaultScopeParams(vaults)) p.append("vault", v);
  appendSearchOptions(p, options, true);
  return api<GrepResponse>(`/grep?${p}`);
};

// ── Graph ──
// Connection strength, separate from the relation name and from `kind`: an
// implicit edge is always weak; an explicit (akb_link) edge is strong unless it
// was made weak. Optional on the wire types so an older server stays valid.
export type EdgeType = "strong" | "weak";
export interface GraphApiNode {
  uri: string;
  // The node's title; a document the vault does not hold is named by its path.
  name?: string;
  resource_type?: string;
  degree?: number | null;
  depth?: number | null;
  // What the server knows about the resource, set only when it resolves in the
  // vault and optional so an older server stays valid. `title` is a document's
  // title or a table's / file's name; `doc_type`, `tags` and `path` are
  // documents only.
  title?: string;
  doc_type?: string;
  tags?: string[];
  path?: string;
  // When the resource last changed: ISO 8601 in UTC to the second
  // (`2026-10-20T13:08:25Z`). Absent when the server has no time for it (or is
  // older than this field), so a time filter must decide what absent means.
  updated_at?: string;
}
export interface GraphApiEdge {
  source: string;
  target: string;
  relation?: string;
  // 'implicit' (parsed from doc body) vs 'explicit' (akb_link). Present on
  // overview + BFS responses; optional so legacy callers stay valid.
  kind?: "implicit" | "explicit";
  edge_type?: EdgeType;
}
// Build the canonical URI from (vault, path) before calling REST so
// every call site presents the unified shape to the backend.
// `docUri` lives in `lib/uri.ts` and handles the 0.3.0
// `/coll/<path>/doc/<basename>` form transparently.
import { docUri as _docUri } from "@/lib/uri";

// GET /graph. With `uri` it is the neighbourhood walk; the server then also says
// whether `limit` cut it short. Without it, the vault overview shape applies
// (see GraphOverviewResponse). Optional so an older server stays valid.
export interface GraphNeighborsResponse {
  nodes: GraphApiNode[];
  edges: GraphApiEdge[];
  truncated?: boolean;
}
export const getGraph = (vault: string, docPath?: string, hops = 2, limit = 50, edgeType?: "strong" | "weak", direction: "outward" | "both" = "outward") => {
  // Backend 0.3.0 renamed the graph traversal radius from `depth`
  // to `hops` to disambiguate it from `browse?depth` (collection-tree
  // depth). The frontend mirrors the rename so call sites stay
  // self-documenting.
  const p = new URLSearchParams({ hops: String(hops), limit: String(limit) });
  // Focused graph search can start from documents, tables, or files. Existing
  // document callers pass a vault-relative path; typed resources pass their
  // canonical URI so the same backend endpoint can center the BFS correctly.
  if (docPath) p.set("uri", docPath.startsWith("akb://") ? docPath : _docUri(vault, docPath));
  else p.set("vault", vault);
  // A neighbourhood walk of one strength (server 0.18+); an older server ignores it and returns every edge.
  // A strong walk goes outward (outgoing edges, plus what was derived from a resource), like the map's own walk,
  // unless the caller asks for both ways (the links that point at a resource as well).
  if (docPath && edgeType) { p.set("edge_type", edgeType); if (edgeType === "strong" && direction === "outward") p.set("direction", "outward"); }
  return api<GraphNeighborsResponse>(`/graph?${p}`);
};

// Whole-vault overview: the top-`topK` highest-degree nodes + induced edges,
// with honest totals so the UI can show "showing N of M" instead of a silent
// recency cap. Backed by GET /graph/overview (degree-ranked, deterministic).
export interface GraphOverviewResponse {
  nodes: GraphApiNode[];
  edges: GraphApiEdge[];
  // Missing metadata on older servers means unknown, not an empty or complete graph.
  nodes_total?: number;
  edges_total?: number;
  returned?: number;
  truncated?: boolean;
  // Count of unlinked resources appended as degree-0 isolated nodes (so a vault
  // with no relations still renders its resources, governed by the "Hide
  // orphans" toggle). nodes_total/returned/truncated describe the CONNECTED
  // graph only; `nodes` additionally holds the orphans (len(nodes) = returned +
  // orphans_returned). Only server degree=0 confirms an orphan; visible-edge
  // connectivity can be incomplete after overview truncation or local filtering.
  orphans_returned?: number;
  // True when the orphan set was capped (orphan_limit) — more unlinked
  // resources exist than were returned. Parallel to `truncated` for the
  // connected graph.
  orphans_truncated?: boolean;
}
export const getGraphOverview = (vault: string, topK = 200) => {
  const p = new URLSearchParams({ vault, top_k: String(topK) });
  return api<GraphOverviewResponse>(`/graph/overview?${p}`);
};

// KB-health audit: over-connected hubs + orphan documents (no relations).
// Backed by GET /graph/health.
export interface GraphHealthNode {
  uri: string;
  name: string;
  resource_type?: string;
  degree?: number;
}
export interface GraphHealthResponse {
  hubs: GraphHealthNode[];
  orphans: { count: number; sample: GraphHealthNode[] };
}
export const getGraphHealth = (vault: string, hubThreshold = 5, limit = 20) => {
  const p = new URLSearchParams({
    vault,
    hub_threshold: String(hubThreshold),
    limit: String(limit),
  });
  return api<GraphHealthResponse>(`/graph/health?${p}`);
};

// ── Drill Down ──
export const drillDown = (vault: string, docPath: string, section?: string) => {
  const p = new URLSearchParams({ uri: _docUri(vault, docPath) });
  if (section) p.set("section", section);
  return api<{ sections: any[] }>(`/drill-down?${p}`);
};

// ── Relations ──
export interface RelationRow {
  direction: "outgoing" | "incoming";
  relation: string;
  uri: string;          // the "other" side
  resource_type?: string;
  kind: "implicit" | "explicit";
  edge_type?: EdgeType;
  // The other side's title (its path when the vault does not hold it), plus the
  // same optional fields as GraphApiNode.
  name?: string;
  title?: string;
  doc_type?: string;
  tags?: string[];
  path?: string;
  updated_at?: string;
}
export const getRelations = (vault: string, docPath: string) => {
  // The relations endpoint accepts any typed resource URI. Document callers
  // still pass a vault-relative path; graph callers can pass a canonical
  // table/file URI without it being accidentally rewritten as a doc URI.
  const uri = docPath.startsWith("akb://") ? docPath : _docUri(vault, docPath);
  const p = new URLSearchParams({ uri });
  return api<{ uri: string; relations: RelationRow[] }>(`/relations?${p}`);
};

// User-settable link vocabulary (mirrors backend LinkRelationType). `links_to`
// is auto-extracted from markdown and is NOT settable here.
export const RELATION_TYPES = [
  "references",
  "related_to",
  "depends_on",
  "implements",
  "derived_from",
  "attached_to",
] as const;
export type RelationType = (typeof RELATION_TYPES)[number];

// Create a typed relation edge. `source`/`target` are full akb:// URIs and must
// live in the same vault (backend rejects cross-vault links). Needs writer role.
export const createRelation = (
  source: string,
  target: string,
  relation: RelationType,
  metadata?: Record<string, unknown>,
) =>
  api<{ linked: boolean; source: string; target: string; relation: string }>(`/relations`, {
    method: "POST",
    body: JSON.stringify({ source, target, relation, metadata }),
  });

// Remove a relation edge. `relation` is widened to `string` (vs createRelation's
// `RelationType`) on purpose: unlink must also be able to name the read-only
// `links_to` edge, and omitting it drops ALL edges between the two. Returns
// `{ unlinked: <count> }`; a 0 count (nothing matched) is still a 200 success,
// not an error — the UI only deletes edges it already shows, so count ≥ 1.
export const deleteRelation = (source: string, target: string, relation?: string) => {
  const p = new URLSearchParams({ source, target });
  if (relation) p.set("relation", relation);
  return api<{ unlinked: number; source: string; target: string }>(`/relations?${p}`, {
    method: "DELETE",
  });
};

// ── Recent ──
export const getRecent = async (vault?: string, limit = 20, options?: { scope?: "all" | "watching"; cursor?: string }) => {
  const p = new URLSearchParams({ limit: String(limit) });
  if (vault) p.set("vault", vault);
  if (options?.scope) p.set("scope", options.scope);
  if (options?.cursor) p.set("cursor", options.cursor);
  const response = await authenticatedFetch(`${API_BASE}/recent?${p}`);
  // Legacy routers often return string-detail errors. Keep the status so Home
  // can distinguish missing support from a transient connection failure.
  if ([404, 405, 501].includes(response.status)) {
    throw new ApiError("Recent updates are unavailable on this server.", response.status, null);
  }
  if (!response.ok) await throwJsonApiError(response);
  return response.json() as Promise<{ changes: any[]; scope?: "all" | "watching"; next_cursor?: string | null }>;
};

export interface ActivityEntry {
  hash?: string;
  agent?: string;
  author?: string;
  /** Resolved human author name (the raw agent/author is the actor's UUID). */
  author_name?: string;
  subject?: string;
  summary?: string;
  /** Native activity responses use `date`; legacy/imported responses may use `timestamp`. */
  date?: string;
  timestamp?: string;
  files?: Array<{ path: string; change?: string }>;
}
export const getVaultActivity = (
  vault: string,
  opts?: { author?: string; collection?: string; since?: string; limit?: number },
) => {
  const p = new URLSearchParams({ limit: String(opts?.limit ?? 50) });
  if (opts?.author) p.set("author", opts.author);
  if (opts?.collection) p.set("collection", opts.collection);
  if (opts?.since) p.set("since", opts.since);
  return api<{ vault: string; total: number; activity: ActivityEntry[] }>(
    `/activity/${vault}?${p}`,
  );
};

// ── Document publish helpers (wrap createPublication/listPublications/deletePublication) ──
//
// The user-facing `doc_id` in this module is the URL-shaped doc path
// (e.g. `specs/api.md`). We resolve it via getDocument() to recover the
// canonical `uri`, then match publications by `resource_uri`.
export const publishDoc = async (vault: string, doc_id: string) => {
  const doc = await getDocument(vault, doc_id);
  const { publications } = await listPublications(vault, "document");
  const existing = publications.find((p: any) => p.resource_uri === doc.uri);
  return existing ?? (await createPublication(vault, { resource_type: "document", uri: doc.uri }));
};

export const unpublishDoc = async (vault: string, doc_id: string) => {
  const doc = await getDocument(vault, doc_id);
  const { publications } = await listPublications(vault, "document");
  const matches = publications.filter((p: any) => p.resource_uri === doc.uri);
  for (const p of matches) await deletePublication(vault, p.slug);
  return { deleted: matches.length };
};

// ── Publications (unified public sharing) ──
export interface PublicationResponse {
  resource_type: "document" | "table_query" | "file";
  embed?: boolean;
  title?: string;
  // document fields
  type?: string;
  summary?: string;
  domain?: string;
  /** Human author name resolved from the doc's creator at read time. The raw
   *  created_by identifier and internal status/created_at are not exposed to
   *  anonymous viewers (F8). */
  created_by_name?: string;
  updated_at?: string;
  tags?: string[];
  content?: string;
  content_unavailable?: boolean;
  section_filter?: string | null;
  section_not_found?: boolean;
  // file fields — content is served from same-origin /raw and /download
  // (built from the slug); the resolver no longer returns a presigned
  // download_url / url_expires_in (F4).
  name?: string;
  mime_type?: string;
  size_bytes?: number;
  collection?: string;
  // table_query fields
  columns?: string[];
  rows?: Record<string, any>[];
  total?: number;
  query_params?: Record<string, { type?: string; default?: any; required?: boolean }>;
  applied_params?: Record<string, any>;
  mode?: "live" | "snapshot";
  snapshot_at?: string;
  // Short-lived grant minted by this page open; carried by /raw, /download and
  // CSV so they re-serve this same view without re-counting it.
  view_grant?: string;
  // Bounded proof for rotating a legacy fetch grant during a rolling upgrade.
  view_grant_session?: string;
}

export interface PublicationError {
  password_required?: boolean;
  expired?: boolean;
  view_limit_reached?: boolean;
  not_found?: boolean;
  message: string;
  status: number;
}

function publicationTokenKey(slug: string) {
  return `akb_publication_token_${slug}`;
}

export function getPublicationToken(slug: string): string | null {
  return sessionStorage.getItem(publicationTokenKey(slug));
}

export function setPublicationToken(slug: string, token: string) {
  sessionStorage.setItem(publicationTokenKey(slug), token);
}

export function clearPublicationToken(slug: string) {
  sessionStorage.removeItem(publicationTokenKey(slug));
}

// View-grant: the page-open response mints one; /raw, /download and CSV carry it
// so those re-serves of the SAME view aren't re-counted. Without it the backend
// counts each fetch as its own view (so max_views is a hard cap on every path).
function publicationGrantKey(slug: string) {
  return `akb_publication_grant_${slug}`;
}

function publicationSessionGrantKey(slug: string) {
  return `akb_publication_grant_session_${slug}`;
}

export function getViewGrant(slug: string): string | null {
  return sessionStorage.getItem(publicationGrantKey(slug));
}

export function setViewGrant(slug: string, grant: string) {
  sessionStorage.setItem(publicationGrantKey(slug), grant);
}

function getViewGrantSession(slug: string): string | null {
  return sessionStorage.getItem(publicationSessionGrantKey(slug));
}

function setViewGrantSession(slug: string, grant: string) {
  sessionStorage.setItem(publicationSessionGrantKey(slug), grant);
}

async function fetchPublic(
  slug: string,
  path: string = "",
  params?: Record<string, string>,
  init?: RequestInit,
): Promise<Response> {
  const token = getPublicationToken(slug);
  const grant = getViewGrant(slug);
  const search = new URLSearchParams(params || {});
  if (token) search.set("token", token);
  // Carry any grant from an earlier open so a reload / param-change within the
  // window re-serves this view instead of spending a new one.
  if (grant) search.set("grant", grant);
  const qs = search.toString();
  const suffix = qs ? `?${qs}` : "";
  return fetch(`${API_BASE}/public/${slug}${path}${suffix}`, init);
}

export async function getPublication(
  slug: string,
  params?: Record<string, string>,
): Promise<PublicationResponse> {
  const res = await fetchPublic(slug, "", params);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err: PublicationError = {
      message: body.detail || body.error || res.statusText,
      status: res.status,
      password_required: body.password_required,
      expired: res.status === 410 && /expired/i.test(body.detail || ""),
      view_limit_reached: res.status === 410 && /view limit/i.test(body.detail || ""),
      not_found: res.status === 404,
    };
    throw err;
  }
  // This page open spent one view and returned a grant; keep it so the paired
  // /raw + /download re-serves of this view aren't counted again.
  if (body.view_grant) setViewGrant(slug, body.view_grant);
  if (body.view_grant_session) {
    setViewGrantSession(slug, body.view_grant_session);
  }
  return body;
}

export async function getPublicationMeta(slug: string): Promise<any> {
  const res = await fetchPublic(slug, "/meta");
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw { message: body.detail || body.error || res.statusText, status: res.status, password_required: body.password_required } as PublicationError;
  }
  return res.json();
}

const publicationGrantRefreshes = new Map<string, Promise<string>>();

/** Acquire one newly counted subordinate-fetch window for a publication. */
export function refreshPublicationViewGrant(slug: string): Promise<string> {
  const existing = publicationGrantRefreshes.get(slug);
  if (existing) return existing;

  const refresh = (async () => {
    const search = new URLSearchParams();
    const token = getPublicationToken(slug);
    const renewalGrant = getViewGrantSession(slug) ?? getViewGrant(slug);
    if (token) search.set("token", token);
    if (renewalGrant) search.set("grant", renewalGrant);
    const qs = search.toString();
    const res = await fetch(
      `${API_BASE}/public/${encodeURIComponent(slug)}/grant${qs ? `?${qs}` : ""}`,
      { method: "POST" },
    );
    const body = await res.json().catch(() => ({}));
    if (!res.ok || !body.view_grant) {
      throw new Error(body.detail || body.error || "Publication grant expired");
    }
    setViewGrant(slug, body.view_grant);
    if (body.view_grant_session) {
      setViewGrantSession(slug, body.view_grant_session);
    } else if (body.view_grant.split(".").length === 3) {
      // Compatibility with a bounded-grant backend that predates the separate
      // session field.  Never promote a two-field fetch grant here.
      setViewGrantSession(slug, body.view_grant);
    }
    return body.view_grant;
  })();

  const tracked = refresh.finally(() => {
    if (publicationGrantRefreshes.get(slug) === tracked) {
      publicationGrantRefreshes.delete(slug);
    }
  });
  publicationGrantRefreshes.set(slug, tracked);
  return tracked;
}

export interface PublicationCapabilities {
  can_edit: boolean;
  vault?: string;
  resource_type?: "document" | "table_query" | "file";
}

// Owner capability probe for the public page. SSO's HttpOnly cookie cannot be
// detected in JavaScript, so the request is anonymous/cookie-first and degrades
// to {can_edit:false} on any error without redirecting the public view. (F6.)
export async function publicationCapabilities(slug: string): Promise<PublicationCapabilities> {
  try {
    if (_authMode === null) {
      const config = await getAuthConfig();
      if (!config.available) return { can_edit: false };
    }
    // An SSO session is HttpOnly and intentionally cannot be detected from
    // JavaScript. Probe anonymously/cookie-first and degrade to read-only.
    const res = await authenticatedFetch(
      `${API_BASE}/public/${slug}/capabilities`,
      undefined,
      { unauthorized: "preserve-session" },
    );
    if (!res.ok) return { can_edit: false };
    return await res.json();
  } catch {
    return { can_edit: false };
  }
}

export async function submitPublicationPassword(slug: string, password: string): Promise<{ token: string; expires_in: number }> {
  const res = await fetch(`${API_BASE}/public/${slug}/auth`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail || body.error || "Invalid password");
  }
  setPublicationToken(slug, body.token);
  return body;
}

export function publicationDownloadUrl(slug: string, params?: Record<string, string>): string {
  const token = getPublicationToken(slug);
  const grant = getViewGrant(slug);
  const search = new URLSearchParams(params || {});
  if (token) search.set("token", token);
  if (grant) search.set("grant", grant);
  const qs = search.toString();
  return `${API_BASE}/public/${slug}/download${qs ? `?${qs}` : ""}`;
}

export function publicationRawUrl(slug: string): string {
  const token = getPublicationToken(slug);
  const grant = getViewGrant(slug);
  const search = new URLSearchParams();
  if (token) search.set("token", token);
  if (grant) search.set("grant", grant);
  const qs = search.toString();
  return `${API_BASE}/public/${slug}/raw${qs ? `?${qs}` : ""}`;
}

/**
 * Asset-scoped URL for an image embedded by a counted document view.
 *
 * The grant suppresses N+1 view counting. Password-protected publications also
 * require their short-lived password token; a grant never unlocks content.
 */
export function publicationAssetUrl(slug: string, fileId: string): string {
  const token = getPublicationToken(slug);
  const grant = getViewGrant(slug);
  const search = new URLSearchParams();
  if (token) search.set("token", token);
  if (grant) search.set("grant", grant);
  const qs = search.toString();
  return `${API_BASE}/public/${encodeURIComponent(slug)}/assets/${encodeURIComponent(fileId)}${qs ? `?${qs}` : ""}`;
}

export function publicationCsvUrl(slug: string, params?: Record<string, string>): string {
  const search = new URLSearchParams(params || {});
  search.set("format", "csv");
  const token = getPublicationToken(slug);
  const grant = getViewGrant(slug);
  if (token) search.set("token", token);
  if (grant) search.set("grant", grant);
  return `${API_BASE}/public/${slug}?${search.toString()}`;
}

// ── Publications CRUD (authenticated) ──
export interface CreatePublicationRequest {
  resource_type: "document" | "table_query" | "file";
  // For document/file publications, pass the canonical akb:// URI.
  // table_query publications still scope by `vault` (route path) and
  // use `query_sql`.
  uri?: string;
  query_sql?: string;
  query_vault_names?: string[];
  query_params?: Record<string, { type?: string; default?: any; required?: boolean }>;
  password?: string;
  max_views?: number;
  expires_in?: string;
  title?: string;
  // Document publications only — render only this heading section.
  section_filter?: string;
  allow_embed?: boolean;
}

// Single canonical publication dict — same shape from every endpoint
// (create, list, snapshot). `slug` is the only identifier we hand
// around; `share_url` is always absolute.
export interface Publication {
  slug: string;
  share_url: string;
  resource_type: "document" | "table_query" | "file";
  resource_uri: string | null;
  vault: string;
  title: string | null;
  mode: "live" | "snapshot";
  expires_at: string | null;
  max_views: number | null;
  view_count: number;
  allow_embed: boolean;
  section_filter: string | null;
  password_protected: boolean;
  created_at: string;
  snapshot_at: string | null;
  // table_query-only:
  query_sql?: string | null;
  query_vault_names?: string[] | null;
  query_params?: Record<string, any> | null;
}

export const createPublication = (vault: string, req: CreatePublicationRequest) =>
  api<Publication>(`/publications/${vault}/create`, { method: "POST", body: JSON.stringify(req) });

export const listPublications = (vault: string, resource_type?: string) => {
  const qs = resource_type ? `?resource_type=${resource_type}` : "";
  return api<{ publications: Publication[] }>(`/publications/${vault}${qs}`);
};

export type PublicLinkStatus = "active" | "all" | "unavailable";
export type PublicLinkExpiry = "any" | "none" | "soon" | "long-running";
export interface DirectoryPublication extends Publication {
  resource_path: string;
  availability: "active" | "expired" | "view-limit-reached";
  can_unpublish: boolean;
  unpublish_disabled_reason: string | null;
}
export interface PublicationDirectoryPage {
  publications: DirectoryPublication[];
  total: number;
  complete: boolean;
  next_cursor: string | null;
  observed_at: string;
}
export const listPublicationDirectory = (options: {
  vault?: string; q?: string; status?: PublicLinkStatus; expiry?: PublicLinkExpiry;
  cursor?: string; page_size?: number; signal?: AbortSignal;
}) => {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(options)) {
    if (key !== "signal" && value !== undefined && value !== "") qs.set(key, String(value));
  }
  return api<PublicationDirectoryPage>(`/publications?${qs}`, { signal: options.signal });
};

export const deletePublication = (vault: string, slug: string) =>
  api<{ deleted: number }>(`/publications/${vault}/${slug}`, { method: "DELETE" });

export const createPublicationSnapshot = (vault: string, slug: string) =>
  api<Publication>(`/publications/${vault}/${slug}/snapshot`, { method: "POST" });

export interface TablePublicationPreview {
  kind?: "table_query";
  columns: string[];
  items: Record<string, unknown>[];
  total: number;
}

/** Execute the generated, read-only table publication query as the current user.
 *
 * The table publish dialog never accepts raw SQL. It builds a bounded SELECT
 * from server-provided identifiers, then uses this endpoint as the required
 * pre-publication preview and permission check.
 */
export const previewTablePublicationQuery = (vault: string, sql: string) =>
  api<TablePublicationPreview>(`/tables/${encodeURIComponent(vault)}/sql`, {
    method: "POST",
    body: JSON.stringify({ sql }),
  });

export const searchUsers = (query?: string) =>
  api<{ users: DirectoryUser[] }>(`/users/search${query ? `?q=${encodeURIComponent(query)}` : ""}`);

// Agent memory is just another vault (`agent-memory-{username}`)
// since v0.5.0 — read/write via the standard documents+browse API.

// ── Admin ──
export interface AdminUser {
  id: string;
  username: string;
  display_name: string | null;
  email: string;
  is_admin: boolean;
  created_at: string;
  owned_vaults: number;
}
export const adminListUsers = () => api<{ users: AdminUser[] }>("/admin/users");
export const adminDeleteUser = (user_id: string) =>
  api<any>(`/admin/users/${user_id}`, { method: "DELETE" });
export async function changePassword(current_password: string, new_password: string): Promise<{ ok: true }> {
  const snapshot = authSessionSnapshot();
  try {
    const receipt = await api<unknown>("/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password, new_password }),
    }, "preserve-session");
    if (!receipt || typeof receipt !== "object" || !("ok" in receipt) || receipt.ok !== true) {
      throw new ApiError("The password-change result could not be verified. Check your account before trying again.", 502, { code: "password_change_unverified" });
    }
    return { ok: true };
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
    // Older servers also use 401 for an incorrect current password. Prove the
    // same session through /auth/me before classifying that as a form error.
    // A real expired session still goes through the normal 401 expiry path.
    if (!isCurrentAuthSession(snapshot)) {
      error.name = "DeferredSessionError";
      throw error;
    }
    const account = await getMe();
    if (!account || typeof account.user_id !== "string" || !account.user_id || typeof account.username !== "string" || !account.username) {
      throw new ApiError("Your session could not be verified. Check your account before trying again.", 502, { code: "session_proof_unverified" });
    }
    if (!isCurrentAuthSession(snapshot)) {
      error.name = "DeferredSessionError";
      throw error;
    }
    throw new ApiError("Current password is incorrect", 400, { code: "current_password_incorrect" });
  }
}
export const updateProfile = (patch: { display_name?: string; email?: string }) =>
  api<{ updated: true; username: string; display_name: string | null; email: string }>(
    "/auth/me",
    { method: "PATCH", body: JSON.stringify(patch) },
  );
export const adminResetPassword = (userId: string) =>
  api<{ temporary_password: string; username: string }>(
    `/admin/users/${encodeURIComponent(userId)}/reset-password`,
    { method: "POST" },
  );

// ── Provenance / drill-down ──
// Callers pass the doc path under its vault; the helper builds the
// canonical URI before calling the URI-only REST endpoint.
export const getProvenance = (vault: string, docPath: string) => {
  const p = new URLSearchParams({ uri: _docUri(vault, docPath) });
  return api<{ provenance: any }>(`/provenance?${p}`);
};

// ── Help / Skill ──
// Skill seed template (text/markdown)
export const getSkillTemplate = (): Promise<string> =>
  apiText("/help/skill-template");

// Agent-view preview of a vault's skill (used by S6 AGENT segment)
export const getVaultSkillPreview = (vault: string): Promise<string> =>
  apiText(`/help/vault-skill-preview/${encodeURIComponent(vault)}`);
