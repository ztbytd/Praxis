import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiDownload } from "./api";

describe("apiDownload", () => {
  afterEach(() => vi.restoreAllMocks());

  it("returns the signed export and server filename", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ signature: { value: "signed" } }), {
        status: 200,
        headers: {
          "Content-Disposition": 'attachment; filename="praxis-audit-test.json"',
          "Content-Type": "application/json",
        },
      }),
    );

    const result = await apiDownload("/v1/admin/audit-events/export?workspace_id=w", "admin");

    expect(result.filename).toBe("praxis-audit-test.json");
    expect(result.blob.size).toBeGreaterThan(0);
    expect(result.blob.type).toBe("application/json");
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/admin/audit-events/export?workspace_id=w",
      expect.objectContaining({ headers: expect.any(Headers) }),
    );
  });

  it("surfaces API errors", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ message: "Signing key is unavailable" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await expect(apiDownload("/export", "admin")).rejects.toEqual(
      new ApiError("Signing key is unavailable", 503),
    );
  });
});
