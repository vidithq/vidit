"use client";

import { useCallback, useEffect, useMemo, useRef } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type { MapMouseEvent, MapTouchEvent } from "maplibre-gl";
import type { Feature, FeatureCollection } from "geojson";

import { useBasemapBrightness } from "./basemapSettings";
import { SITE_MAP_COLORS, paletteMapColors, usePalette } from "@/lib/palette";
import {
  MIN_ZONE_VERTICES,
  circlePolygonRing,
  edgeMidpoints,
  insertVertex,
  moveVertex,
  type DrawState,
  type Position,
} from "@/lib/siteZone";
import type { CoordinatePair } from "@/lib/coordinates";
import type { Zone } from "@/lib/sites";
import type { MapBounds } from "@/lib/viewport";
import { EMPTY_GEOJSON, dashedZonePaint, presentLayers } from "./layers";
import Map from "./Map";
import { useLayerDrag } from "./useLayerDrag";

const SHAPE_FILL = "draw-fill";
const SHAPE_LINE = "draw-line";
const REFERENCE_LINE = "draw-reference-line";
const MIDPOINTS = "draw-midpoints";
const VERTICES = "draw-vertices";
const CLOSER = "draw-closer";
const CIRCLE_CENTER = "draw-circle-center";

export type DrawShapeMode = "polygon" | "circle";

export interface CircleDrawConfig {
  center: CoordinatePair | null;
  radiusM: number;
  onPickCenter: (pair: CoordinatePair) => void;
}

/** A click this close to the first corner closes the ring. */
const CLOSE_SNAP_PX = 12;
const DRAW_FIT_MAX_ZOOM = 15;

/** `transient` marks a drag step, which the editor's undo folds into the step that started it. */
export type DrawChange = (next: DrawState, transient?: boolean) => void;

// One list for both, so a press on a corner over an edge's dot grabs the corner alone.
const DRAG_LAYERS = [VERTICES, MIDPOINTS];

function positionOf(e: MapMouseEvent | MapTouchEvent): Position {
  const { lng, lat } = e.lngLat.wrap();
  return [lng, lat];
}

function DrawInteractions({ state, onChange }: { state: DrawState; onChange: DrawChange }) {
  const { current: map } = useMap();
  // The handlers read the latest state through a ref, so a drag keeps one set of listeners.
  const stateRef = useRef(state);
  const dragRef = useRef<number | null>(null);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  const commit = useCallback(
    (next: DrawState, transient?: boolean) => {
      // Keep `stateRef` synchronous across back-to-back grab and drag events before React commits.
      stateRef.current = next;
      onChange(next, transient);
    },
    [onChange],
  );

  // Only a closed ring's corners drag: an open ring's first corner closes it on click.
  useLayerDrag(DRAG_LAYERS, {
    grab: (e) => {
      const current = stateRef.current;
      const properties = e.features?.[0]?.properties;
      if (!current.closed) return false;
      if (typeof properties?.index === "number") {
        commit({ ...current, selected: properties.index });
        dragRef.current = properties.index;
        return true;
      }
      if (typeof properties?.edge === "number") {
        commit(insertVertex(current, properties.edge, positionOf(e)));
        dragRef.current = properties.edge + 1;
        return true;
      }
      return false;
    },
    drag: (e) => {
      const index = dragRef.current;
      if (index === null) return;
      commit(moveVertex(stateRef.current, index, positionOf(e)), true);
    },
    canGrab: () => stateRef.current.closed,
  });

  useEffect(() => {
    if (!map) return;
    const click = (e: MapMouseEvent) => {
      const current = stateRef.current;
      const { vertices, closed } = current;
      if (closed) {
        const layers = presentLayers(map, DRAG_LAYERS);
        const hit = layers.length > 0 ? map.queryRenderedFeatures(e.point, { layers }) : [];
        if (hit.length === 0 && current.selected !== null) commit({ ...current, selected: null });
        return;
      }
      if (vertices.length >= MIN_ZONE_VERTICES) {
        const first = map.project(vertices[0]);
        if (Math.hypot(first.x - e.point.x, first.y - e.point.y) <= CLOSE_SNAP_PX) {
          commit({ ...current, closed: true, selected: null });
          return;
        }
      }
      if (vertices.length > 0) {
        const last = map.project(vertices[vertices.length - 1]);
        if (Math.hypot(last.x - e.point.x, last.y - e.point.y) <= CLOSE_SNAP_PX) {
          if (vertices.length >= MIN_ZONE_VERTICES) {
            commit({ ...current, closed: true, selected: null });
          }
          return;
        }
      }
      commit({ ...current, vertices: [...vertices, positionOf(e)] });
    };
    const dblclick = (e: MapMouseEvent) => {
      const current = stateRef.current;
      if (!current.closed && current.vertices.length >= MIN_ZONE_VERTICES) {
        e.preventDefault();
        commit({ ...current, closed: true, selected: null });
      }
    };
    map.on("click", click);
    map.on("dblclick", dblclick);
    return () => {
      map.off("click", click);
      map.off("dblclick", dblclick);
    };
  }, [map, commit]);

  return null;
}

function CircleInteractions({ onPickCenter }: { onPickCenter: (pair: CoordinatePair) => void }) {
  const { current: map } = useMap();
  const pickRef = useRef(onPickCenter);
  useEffect(() => {
    pickRef.current = onPickCenter;
  }, [onPickCenter]);

  useLayerDrag([CIRCLE_CENTER], {
    grab: () => true,
    drag: (e) => {
      const [lng, lat] = positionOf(e);
      pickRef.current({ lat, lng });
    },
  });

  useEffect(() => {
    if (!map) return;
    const click = (e: MapMouseEvent) => {
      const layers = presentLayers(map, [CIRCLE_CENTER]);
      if (layers.length > 0 && map.queryRenderedFeatures(e.point, { layers }).length > 0) return;
      const [lng, lat] = positionOf(e);
      pickRef.current({ lat, lng });
    };
    map.on("click", click);
    return () => {
      map.off("click", click);
    };
  }, [map]);

  return null;
}

function DrawLayers({
  shapeMode,
  state,
  circle,
  reference,
}: {
  shapeMode: DrawShapeMode;
  state: DrawState;
  circle?: CircleDrawConfig;
  reference: Zone | null;
}) {
  const accent = paletteMapColors(usePalette()).base;
  const colors = SITE_MAP_COLORS[useBasemapBrightness()];
  const { vertices, closed, selected } = state;
  const circleCenter = circle?.center ?? null;
  const circleRadiusM = circle?.radiusM ?? 0;

  const shape = useMemo<FeatureCollection>(() => {
    const features: Feature[] = [];
    if (shapeMode === "circle") {
      if (circleCenter && circleRadiusM > 0) {
        features.push({
          type: "Feature",
          properties: {},
          geometry: {
            type: "Polygon",
            coordinates: [circlePolygonRing(circleCenter, circleRadiusM)],
          },
        });
      }
      return { type: "FeatureCollection", features };
    }
    if (closed && vertices.length >= MIN_ZONE_VERTICES) {
      features.push({
        type: "Feature",
        properties: {},
        geometry: { type: "Polygon", coordinates: [[...vertices, vertices[0]]] },
      });
    } else if (vertices.length >= 2) {
      features.push({
        type: "Feature",
        properties: {},
        geometry: { type: "LineString", coordinates: vertices },
      });
    }
    return { type: "FeatureCollection", features };
  }, [shapeMode, circleCenter, circleRadiusM, vertices, closed]);

  const corners = useMemo<FeatureCollection>(
    () => ({
      type: "FeatureCollection",
      features:
        shapeMode === "polygon"
          ? vertices.map((v, index) => ({
              type: "Feature",
              properties: {
                index,
                selected: index === selected ? 1 : 0,
                closer: !closed && index === 0 && vertices.length >= MIN_ZONE_VERTICES ? 1 : 0,
              },
              geometry: { type: "Point", coordinates: v },
            }))
          : [],
    }),
    [shapeMode, vertices, closed, selected],
  );

  const midpoints = useMemo<FeatureCollection>(
    () => ({
      type: "FeatureCollection",
      features:
        shapeMode === "polygon" && closed
          ? edgeMidpoints(vertices).map((v, edge) => ({
              type: "Feature",
              properties: { edge },
              geometry: { type: "Point", coordinates: v },
            }))
          : [],
    }),
    [shapeMode, vertices, closed],
  );

  const circleCenterData = useMemo<FeatureCollection>(
    () =>
      shapeMode === "circle" && circleCenter
        ? {
            type: "FeatureCollection",
            features: [
              {
                type: "Feature",
                properties: {},
                geometry: { type: "Point", coordinates: [circleCenter.lng, circleCenter.lat] },
              },
            ],
          }
        : EMPTY_GEOJSON,
    [shapeMode, circleCenter],
  );

  return (
    <>
      <Source
        id="draw-reference"
        type="geojson"
        data={
          reference
            ? { type: "Feature", properties: {}, geometry: reference }
            : EMPTY_GEOJSON
        }
      >
        <Layer
          id={REFERENCE_LINE}
          type="line"
          paint={dashedZonePaint(colors.zone)}
        />
      </Source>
      <Source id="draw-shape" type="geojson" data={shape}>
        <Layer
          id={SHAPE_FILL}
          type="fill"
          filter={["==", ["geometry-type"], "Polygon"]}
          paint={{ "fill-color": accent, "fill-opacity": 0.2 }}
        />
        <Layer id={SHAPE_LINE} type="line" paint={{ "line-color": accent, "line-width": 2 }} />
      </Source>
      <Source id="draw-midpoints" type="geojson" data={midpoints}>
        <Layer
          id={MIDPOINTS}
          type="circle"
          paint={{
            "circle-radius": 4,
            "circle-color": accent,
            "circle-opacity": 0.55,
            "circle-stroke-color": colors.halo,
            "circle-stroke-width": 1,
          }}
        />
      </Source>
      <Source id="draw-corners" type="geojson" data={corners}>
        <Layer
          id={CLOSER}
          type="circle"
          filter={["==", ["get", "closer"], 1]}
          paint={{ "circle-radius": 11, "circle-color": accent, "circle-opacity": 0.25 }}
        />
        <Layer
          id={VERTICES}
          type="circle"
          paint={{
            "circle-radius": ["case", ["==", ["get", "selected"], 1], 7, 5.5],
            "circle-color": ["case", ["==", ["get", "selected"], 1], accent, colors.halo],
            "circle-stroke-color": ["case", ["==", ["get", "selected"], 1], "#ffffff", accent],
            "circle-stroke-width": 2,
          }}
        />
      </Source>
      <Source id="draw-circle-center" type="geojson" data={circleCenterData}>
        <Layer
          id={CIRCLE_CENTER}
          type="circle"
          paint={{
            "circle-radius": 6.5,
            "circle-color": accent,
            "circle-stroke-color": "#ffffff",
            "circle-stroke-width": 2,
          }}
        />
      </Source>
    </>
  );
}

/**
 * The contour editor's canvas. Supports polygon drawing and an optional geodesic radius circle
 * on the same MapLibre instance so switching shapes keeps the camera in place.
 */
export default function ZoneDrawMap({
  shapeMode = "polygon",
  state,
  onChange,
  circle,
  reference = null,
  bounds,
  center,
  goTo,
}: {
  shapeMode?: DrawShapeMode;
  state: DrawState;
  onChange: DrawChange;
  circle?: CircleDrawConfig;
  reference?: Zone | null;
  /** Frames the map on a zone being edited; `center` is used otherwise. */
  bounds?: MapBounds;
  center?: { lat: number; lng: number; zoom: number };
  /** A coordinate typed beside the map. */
  goTo?: CoordinatePair | null;
}) {
  return (
    <Map
      fitBounds={bounds}
      fitMaxZoom={DRAW_FIT_MAX_ZOOM}
      center={center ? { lat: center.lat, lng: center.lng } : undefined}
      zoom={center?.zoom}
      goTo={goTo}
      embedded
    >
      <DrawLayers shapeMode={shapeMode} state={state} circle={circle} reference={reference} />
      {shapeMode === "circle" && circle ? (
        <CircleInteractions onPickCenter={circle.onPickCenter} />
      ) : (
        <DrawInteractions state={state} onChange={onChange} />
      )}
    </Map>
  );
}
