type ErrorDetail = { field: string; reason: string };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: ErrorDetail[] = [],
  ) {
    super(message);
  }
}

const SAFE_METHODS = ["GET", "HEAD"];

function send(path: string, init: RequestInit) {
  const headers = new Headers(init.headers);
  if (!SAFE_METHODS.includes(init.method ?? "GET")) {
    const csrf = document.cookie.match(/(?:^|; )csrf_token=([^;]*)/)?.[1];
    if (csrf) headers.set("X-CSRF-Token", decodeURIComponent(csrf));
  }
  return fetch(`/api/v1${path}`, { ...init, headers, cache: "no-store" });
}

async function toError(res: Response) {
  const body = (await res.json().catch(() => null)) as {
    error?: { code: string; message: string; details?: ErrorDetail[] };
  } | null;
  return new ApiError(
    res.status,
    body?.error?.code ?? "internal_error",
    body?.error?.message ?? "문제가 생겼어요. 잠시 뒤 다시 시도해 주세요.",
    body?.error?.details,
  );
}

/**
 * 로그인 연장 (API-003). 이미 바꾼 토큰을 다시 보내면 서버가 세션을 끊으므로
 * 여러 요청과 탭이 동시에 연장하지 않게 한 번에 하나씩 보낸다.
 */
function refresh() {
  return navigator.locks.request("crumbie-auth-refresh", async () => {
    const res = await send("/auth/refresh", { method: "POST" });
    if (!res.ok) throw await toError(res);
  });
}

/**
 * 백엔드 호출. 로그인이 만료됐으면 한 번 연장하고 다시 보낸다.
 * 로그인하지 않았거나 연장하지 못하면 로그인 화면으로 보낸다 (FR-002, API 설계서 5.2).
 */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await request(path, init);
  return (res.status === 204 || res.headers.get("content-length") === "0" ? undefined : await res.json()) as T;
}

async function request(path: string, init: RequestInit) {
  try {
    let res = await send(path, init);
    if (!res.ok) {
      const error = await toError(res);
      if (error.code !== "token_expired") throw error;
      await refresh();
      res = await send(path, init);
      if (!res.ok) throw await toError(res);
    }
    return res;
  } catch (error) {
    if (error instanceof ApiError && ["unauthorized", "token_expired"].includes(error.code)) goToLogin();
    throw error;
  }
}

/** JSON 본문을 담은 요청 */
export function sendJson<T>(method: "POST" | "PUT" | "PATCH", path: string, body: unknown, idempotencyKey?: string) {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  return api<T>(path, { method, headers, body: JSON.stringify(body) });
}

/** 파일을 담은 요청 */
export function sendForm<T>(path: string, body: FormData, idempotencyKey?: string) {
  return api<T>(path, { method: "POST", body, headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined });
}

export const remove = (path: string) => api<void>(path, { method: "DELETE" });

/** PDF를 끝까지 받은 뒤 파일로 저장한다. 도중에 끊기면 저장하지 않는다. */
export async function download(path: string, fallbackName: string) {
  const res = await request(path, {});
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1] ?? disposition.match(/filename="([^"]+)"/)?.[1];
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = encoded ? decodeURIComponent(encoded) : fallbackName;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

/** 화면에 남은 개인 기록까지 비우도록 페이지를 새로 연다 */
export function goToLogin() {
  window.location.replace("/login");
}
