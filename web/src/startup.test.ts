import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { connectToServer } from "./startup";

afterEach(() => vi.useRealTimers());

describe("installed server startup", () => {
  it("recovers automatically after transient service startup failures", async () => {
    vi.useFakeTimers();
    const read = vi.fn().mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new ApiError(503, "Starting"))
      .mockResolvedValue({ configured: true });
    const result = connectToServer(read, new AbortController().signal);
    await vi.runAllTimersAsync();
    await expect(result).resolves.toEqual({ configured: true });
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("does not retry authentication or validation failures", async () => {
    const read = vi.fn().mockRejectedValue(new ApiError(401, "Sign in"));
    await expect(connectToServer(read, new AbortController().signal)).rejects.toMatchObject({ status: 401 });
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("aborts an in-flight connection when the component unmounts", async () => {
    const controller = new AbortController();
    const read = vi.fn((signal: AbortSignal) => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    }));
    const result = connectToServer(read, controller.signal);
    controller.abort();
    await expect(result).rejects.toMatchObject({ name: "AbortError" });
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("stops retrying an unavailable service after the deadline", async () => {
    vi.useFakeTimers();
    const read = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    const result = connectToServer(read, new AbortController().signal, 3000);
    const assertion = expect(result).rejects.toThrow("Failed to fetch");
    await vi.runAllTimersAsync();
    await assertion;
    expect(read).toHaveBeenCalledTimes(3);
  });
});
