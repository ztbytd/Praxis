export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
  }
}

async function errorMessage(response: Response): Promise<string> {
  const body: unknown = await response.json().catch(() => null);
  return body && typeof body === "object" && "message" in body
    ? String(body.message)
    : `请求失败（HTTP ${response.status}）`;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  credential?: string,
  accessToken?: string,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body) headers.set("Content-Type", "application/json");
  if (credential) {
    if (credential.split(".").length === 3) headers.set("Authorization", `Bearer ${credential}`);
    else headers.set("X-Praxis-Admin-Key", credential);
  }
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  const response = await fetch(`/api${path}`, { ...options, headers });
  if (!response.ok) {
    throw new ApiError(await errorMessage(response), response.status);
  }
  return (await response.json()) as T;
}

export type ApiDownload = { blob: Blob; filename: string };

export async function apiDownload(path: string, credential: string): Promise<ApiDownload> {
  const headers = new Headers();
  if (credential.split(".").length === 3) headers.set("Authorization", `Bearer ${credential}`);
  else if (credential) headers.set("X-Praxis-Admin-Key", credential);
  const response = await fetch(`/api${path}`, { headers });
  if (!response.ok) {
    throw new ApiError(await errorMessage(response), response.status);
  }

  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  return {
    blob: await response.blob(),
    filename: match?.[1] ?? "praxis-audit-export.json",
  };
}
