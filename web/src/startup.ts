import { ApiError } from "./api";

/** Retry only the initial read while an installed service is starting. */
export async function connectToServer<T>(
  read: (signal: AbortSignal) => Promise<T>,
  signal: AbortSignal,
  timeoutMs = 60_000,
): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  while (true) {
    signal.throwIfAborted();
    const attempt = new AbortController();
    const cancel = () => attempt.abort(signal.reason);
    signal.addEventListener("abort", cancel, { once: true });
    const timer = setTimeout(() => attempt.abort(), Math.min(5000, deadline - Date.now()));
    try {
      return await read(attempt.signal);
    } catch (error) {
      signal.throwIfAborted();
      if (error instanceof ApiError && ![502, 503, 504].includes(error.status)) throw error;
      if (!(error instanceof TypeError) && !(error instanceof ApiError)
        && !(error instanceof DOMException && error.name === "AbortError")) throw error;
      if (Date.now() >= deadline) throw error;
    } finally {
      clearTimeout(timer);
      signal.removeEventListener("abort", cancel);
    }
    await new Promise<void>((resolve, reject) => {
      const cancel = () => {
        clearTimeout(timer);
        reject(signal.reason);
      };
      const timer = setTimeout(() => {
        signal.removeEventListener("abort", cancel);
        resolve();
      }, Math.min(1500, Math.max(0, deadline - Date.now())));
      signal.addEventListener("abort", cancel, { once: true });
      if (signal.aborted) cancel();
    });
  }
}
