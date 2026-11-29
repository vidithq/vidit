"use client";

import { useCallback, useEffect, useMemo, useRef } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type { MapMouseEvent, MapTouchEvent } from "maplibre-gl";
import type { Feature, FeatureCollection } from "geojson";

import { usePalette } from "@/hooks/usePalette";
import { useBasemapBrightness } from "./basemapSettings";
import { SITE_MAP_COLORS, paletteMapColors } from "@/lib/palette";
import {
  MIN_ZONE_VERTICES,
  edgeMidpoints,
  insertVertex,
  moveVertex,
  type DrawState,
  type Position,
} from "@/lib/siteZone";
import type { CoordinatePair } from "@/lib/coordinates";
import type { Zone } from "@/lib/sites";
import type { MapBounds } from "@/lib/viewport";
import { presentLayers } from "./layers";
import Map from "./Map";
import { useLayerDrag } from "./useLayerDrag";

const SHAPE_FILL = "draw-fill";
const SHAPE_LINE = "draw-line";
const REFERENCE_LINE = "draw-reference-line";
const MIDPOINTS = "draw-midpoints";
const VERTICES = "draw-vertices";
const CLOSER = "draw-closer";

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
      commit({ ...current, vertices: [...vertices, positionOf(e)] });
    };
    map.on("click", click);
    return () => {
      map.off("click", click);
    };
  }, [map, commit]);

  return null;
}

function DrawLayers({ state, reference }: { state: DrawState; reference: Zone | null }) {
  const accent = paletteMapColors(usePalette()).base;
  const colors = SITE_MAP_COLORS[useBasemapBrightness()];
  const { vertices, closed, selected } = state;

  const shape = useMemo<FeatureCollection>(() => {
    const features: Feature[] = [];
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
  }, [vertices, closed]);

  const corners = useMemo<FeatureCollection>(
    () => ({
      type: "FeatureCollection",
      features: vertices.map((v, index) => ({
        type: "Feature",
        properties: {
          index,
          selected: index === selected ? 1 : 0,
          closer: !closed && index === 0 && vertices.length >= MIN_ZONE_VERTICES ? 1 : 0,
        },
        geometry: { type: "Point", coordinates: v },
      })),
    }),
    [vertices, closed, selected],
  );

  const midpoints = useMemo<FeatureCollection>(
    () => ({
      type: "FeatureCollection",
      features: closed
        ? edgeMidpoints(vertices).map((v, edge) => ({
            type: "Feature",
            properties: { edge },
            geometry: { type: "Point", coordinates: v },
          }))
        : [],
    }),
    [vertices, closed],
  );

  return (
    <>
      <Source
        id="draw-reference"
        type="geojson"
        data={
          reference
            ? { type: "Feature", properties: {}, geometry: reference }
            : { type: "FeatureCollection", features: [] }
        }
      >
        <Layer
          id={REFERENCE_LINE}
          type="line"
          paint={{ "line-color": colors.zone, "line-width": 1.5, "line-dasharray": [3, 2] }}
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
    </>
  );
}

/**
 * The contour editor's canvas. An open ring takes a corner per click and closes on a click on
 * its first corner. A closed ring edits in place: a corner drags, a click picks it, and the
 * small dot in the middle of each edge drags out a new corner. `reference` draws a zone dashed
 * under the drawing (the contour being redrawn). No other site draws, so nothing on the map
 * shares the drawing's accent. The toolbar is the caller's.
 */
export default function ZoneDrawMap({
  state,
  onChange,
  reference = null,
  bounds,
  center,
  goTo,
}: {
  state: DrawState;
  onChange: DrawChange;
  reference?: Zone | null;
  /** Frames the map on a zone being edited; `center` is used otherwise. */
  bounds?: MapBounds;
  center?: { lat: number; lng: number; zoom: number };
  /** A coordinate typed beside the map. */
  goTo?: CoordinatePair | null;
}) {
  return (
    <Map
      points={[]}
      fitBounds={bounds}
      fitMaxZoom={DRAW_FIT_MAX_ZOOM}
      center={center ? { lat: center.lat, lng: center.lng } : undefined}
      zoom={center?.zoom}
      goTo={goTo}
      embedded
    >
      <DrawLayers state={state} reference={reference} />
      <DrawInteractions state={state} onChange={onChange} />
    </Map>
  );
}
