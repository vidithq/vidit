import { vi } from "vitest";

/** Installs a controllable `IntersectionObserver` global stub and returns spy/trigger helpers. */
export function stubIntersectionObserver() {
  const watchers = new Map<Element, IntersectionObserverCallback>();
  const observe = vi.fn((node: Element) => node);
  const unobserve = vi.fn();
  const disconnect = vi.fn();

  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(node: Element) {
        watchers.set(node, this.callback);
        observe(node);
      }
      unobserve(node: Element) {
        watchers.delete(node);
        unobserve(node);
      }
      disconnect() {
        watchers.clear();
        disconnect();
      }
      takeRecords() {
        return [];
      }
    },
  );

  function trigger(node: Element, isIntersecting = true) {
    const callback = watchers.get(node);
    if (!callback) throw new Error("IntersectionObserver is not watching the target element");
    callback(
      [{ isIntersecting, target: node } as IntersectionObserverEntry],
      {} as IntersectionObserver,
    );
  }

  return { watchers, observe, unobserve, disconnect, trigger };
}
