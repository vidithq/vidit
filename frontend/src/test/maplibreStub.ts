import { createElement, Fragment, type ReactNode } from "react";
import { act } from "@testing-library/react";
import { vi } from "vitest";

type ListenerEntry = { type: string; layers: unknown; fn: (e: unknown) => void };

const layers: Record<string, unknown>[] = [];
const sources: Record<string, unknown>[] = [];
const sourceTypes = new Map<string, string>();
const sourceLoaded = new Map<string, boolean>();
let listeners: ListenerEntry[] = [];
const canvas = document.createElement("canvas");
const controls: HTMLElement[] = [];

const noop = () => undefined;

const mapMethods = {
  getCanvas: () => canvas,
  flyTo: vi.fn(),
  getZoom: vi.fn(() => 4),
  getCenter: vi.fn(() => ({ lat: 45, lng: 0, toArray: () => [0, 45] })),
  getBounds: vi.fn((): {
    getSouth: () => number;
    getWest: () => number;
    getNorth: () => number;
    getEast: () => number;
  } => ({
    getSouth: () => -85,
    getWest: () => -180,
    getNorth: () => 85,
    getEast: () => 180,
  })),
  project: vi.fn(([x, y]: [number, number]) => ({ x, y })),
  getLayer: vi.fn((): unknown => undefined),
  getLayersOrder: vi.fn((): string[] => []),
  moveLayer: vi.fn(),
  setStyle: vi.fn(),
  queryRenderedFeatures: vi.fn((): unknown[] => []),
  getSource: vi.fn((id: string) => {
    const type = sourceTypes.get(id);
    if (type) return { type };
    return sourceLoaded.has(id) ? {} : undefined;
  }),
  isSourceLoaded: vi.fn((id: string) => sourceLoaded.get(id) ?? false),
  on(type: string, layerOrFn: unknown, maybeFn?: (e: unknown) => void) {
    listeners.push(
      maybeFn
        ? { type, layers: layerOrFn, fn: maybeFn }
        : { type, layers: null, fn: layerOrFn as (e: unknown) => void },
    );
  },
  off(type: string, layerOrFn: unknown, maybeFn?: (e: unknown) => void) {
    const fn = maybeFn ?? layerOrFn;
    listeners = listeners.filter((l) => !(l.type === type && l.fn === fn));
  },
};

export const fakeMap: typeof mapMethods & { getMap: () => typeof fakeMap } = new Proxy(
  mapMethods as typeof mapMethods & { getMap: () => typeof fakeMap },
  {
    get(target, key) {
      if (key === "getMap") return () => fakeMap;
      if (typeof key === "symbol") return undefined;
      return key in target ? Reflect.get(target, key) : noop;
    },
  },
);

export interface FireMapEventOptions extends Record<string, unknown> {
  onLayer?: boolean;
  lat?: number;
  lng?: number;
  wrappedLat?: number;
  wrappedLng?: number;
  x?: number;
  y?: number;
  fingers?: number;
  features?: unknown[];
}

/** Dispatches a synthetic MapLibre map or layer event wrapped in `act`. */
export function fireMapEvent(type: string, options: FireMapEventOptions = {}) {
  const {
    onLayer = false,
    lat = 0,
    lng = 0,
    wrappedLat = lat,
    wrappedLng = lng,
    x = 1,
    y = 1,
    fingers = 1,
    features = [],
    ...extra
  } = options;
  const held = { map: false, page: false };
  const event = {
    type,
    point: { x, y },
    lngLat: { lng, lat, wrap: () => ({ lng: wrappedLng, lat: wrappedLat }) },
    features,
    ...(type.startsWith("touch") ? { points: Array.from({ length: fingers }, () => ({})) } : {}),
    originalEvent: {
      preventDefault: () => {
        held.page = true;
      },
    },
    preventDefault: () => {
      held.map = true;
    },
    ...extra,
  };
  act(() => {
    for (const listener of [...listeners]) {
      if (listener.type === type && (listener.layers !== null) === onLayer) {
        listener.fn(event);
      }
    }
  });
  return held;
}

export const mapStub = {
  layers,
  sources,
  sourceTypes,
  sourceLoaded,
  canvas,
  fire: fireMapEvent,
};

export function resetMaplibreStub(): void {
  layers.length = 0;
  sources.length = 0;
  sourceTypes.clear();
  sourceLoaded.clear();
  listeners = [];
  canvas.style.cursor = "";
  for (const el of controls) el.remove();
  controls.length = 0;
}

/** Stands in for `react-map-gl/maplibre`. Mock it with
 *  `vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"))`. */
export default function MapGLStub({ children }: { children?: ReactNode }) {
  return createElement("div", null, children);
}

/** @knipignore */
export function Source({
  children,
  ...props
}: Record<string, unknown> & { children?: ReactNode }) {
  sources.push(props);
  return createElement(Fragment, null, children);
}

/** @knipignore */
export function Layer(props: Record<string, unknown>) {
  layers.push(props);
  return null;
}

/** @knipignore */
export function NavigationControl() {
  return null;
}

/** @knipignore */
export function AttributionControl() {
  return null;
}

/** @knipignore */
export function useControl(create: () => { onAdd: (map?: unknown) => HTMLElement }) {
  const element = create().onAdd(fakeMap);
  if (!element.isConnected) {
    controls.push(element);
    document.body.appendChild(element);
  }
}

/** @knipignore */
export function useMap() {
  return { current: fakeMap };
}
