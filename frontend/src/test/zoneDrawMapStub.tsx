/** Stands in for `@/components/map/ZoneDrawMap`, whose canvas needs WebGL, absent in jsdom. Mock
 *  it with `vi.mock("@/components/map/ZoneDrawMap", () => import("@/test/zoneDrawMapStub"))`. */
export default function ZoneDrawMapStub() {
  return <div data-testid="draw-map" />;
}
