"""Coordinate bounds, footprint conversion, and optional PostGIS shapes."""

from __future__ import annotations

from geoalchemy2.elements import WKBElement
from geoalchemy2.shape import from_shape
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.validation import explain_validity

from app.models.event import LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN
from app.schemas.osa import (
    FootprintMultiPolygon,
    FootprintPolygon,
    LocationFootprint,
)

from .errors import InvalidCoordinatesError, InvalidFootprintError


def validate_coordinates(lat: float, lng: float) -> None:
    """Reject out-of-range coordinates."""
    if not LAT_MIN <= lat <= LAT_MAX:
        raise InvalidCoordinatesError(f"Latitude must be between {LAT_MIN:g} and {LAT_MAX:g}")
    if not LNG_MIN <= lng <= LNG_MAX:
        raise InvalidCoordinatesError(f"Longitude must be between {LNG_MIN:g} and {LNG_MAX:g}")


def _optional_point(lat: float | None, lng: float | None, *, field: str):
    """Build an optional point from a both-or-neither pair; a lone half is rejected."""
    if lat is None and lng is None:
        return None
    if lat is None or lng is None:
        raise InvalidCoordinatesError(f"{field} requires both a latitude and a longitude")
    validate_coordinates(lat, lng)
    return from_shape(Point(lng, lat), srid=4326)


def footprint_shape(footprint: LocationFootprint | None) -> WKBElement | None:
    """Validate and convert an OSA GeoJSON Polygon or MultiPolygon into a PostGIS geometry."""
    if footprint is None:
        return None
    if isinstance(footprint, FootprintPolygon):
        geom: Polygon | MultiPolygon = Polygon(footprint.coordinates[0], footprint.coordinates[1:])
    elif isinstance(footprint, FootprintMultiPolygon):
        geom = MultiPolygon([Polygon(polygon[0], polygon[1:]) for polygon in footprint.coordinates])
    else:
        raise InvalidFootprintError("location_footprint must be a GeoJSON Polygon or MultiPolygon")
    if not geom.is_valid:
        raise InvalidFootprintError(
            f"location_footprint is not a valid geometry: {explain_validity(geom)}"
        )
    if geom.area == 0:
        raise InvalidFootprintError("location_footprint has no area")
    return from_shape(geom, srid=4326)
