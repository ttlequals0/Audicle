import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEncryptionKey } from "./encryptionKey";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("./api", () => ({ api: apiMock, ApiError: class ApiError extends Error {} }));

const SECRET = "k3y-ZW5jcnlwdGlvbi1rZXktaG9vay10ZXN0LTAxMjM0NTY3ODk";

function setup() {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const hook = renderHook(() => useEncryptionKey(), { wrapper });
  return { client, ...hook };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("useEncryptionKey", () => {
  it("loads the key and clears it on hide", async () => {
    apiMock.mockResolvedValue({ key: SECRET });
    const { result } = setup();
    act(() => result.current.load());
    await waitFor(() => expect(result.current.key).toBe(SECRET));
    act(() => result.current.hide());
    await waitFor(() => expect(result.current.key).toBeNull());
  });

  it("drops a success that arrives after hide", async () => {
    const d = deferred<{ key: string }>();
    apiMock.mockReturnValue(d.promise);
    const { result } = setup();
    act(() => result.current.load());
    await waitFor(() => expect(result.current.loading).toBe(true));
    act(() => result.current.hide());
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => d.resolve({ key: SECRET }));
    expect(result.current.key).toBeNull();
  });

  it("drops a failure that arrives after hide", async () => {
    const d = deferred<{ key: string }>();
    apiMock.mockReturnValue(d.promise);
    const { result } = setup();
    act(() => result.current.load());
    await waitFor(() => expect(result.current.loading).toBe(true));
    act(() => result.current.hide());
    await act(async () => d.reject(new Error("boom")));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.error).toBeNull();
  });

  it("keeps the key out of the query and mutation caches once hidden or unmounted", async () => {
    apiMock.mockResolvedValue({ key: SECRET });
    const { result, client, unmount } = setup();
    act(() => result.current.load());
    await waitFor(() => expect(result.current.key).toBe(SECRET));
    expect(client.getQueryCache().getAll()).toHaveLength(0);
    act(() => result.current.hide());
    await waitFor(() => expect(client.getMutationCache().getAll()).toHaveLength(0));
    act(() => result.current.load());
    await waitFor(() => expect(result.current.key).toBe(SECRET));
    unmount();
    await waitFor(() => expect(client.getMutationCache().getAll()).toHaveLength(0));
  });
});
