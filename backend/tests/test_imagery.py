"""The imagery provider check: each provider's permalink shape, short links, unlisted and
unreopenable providers, the capture date, and the kinds the check covers."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.core.constants import IMAGERY_KINDS
from app.models.source import CAPTURE_DEVICES
from app.services.imagery import (
    PROVIDERS,
    LinkCheck,
    can_reopen,
    image_provider,
    provider_of,
    source_warnings,
)

CAPTURED = datetime(2024, 7, 12, tzinfo=UTC)


def _codes(url: str, *, kind: str = "satellite", archived: bool = False) -> list[str]:
    return [w.code for w in source_warnings(kind, CAPTURED, [LinkCheck(url, archived)])]


# One permalink a reader reopens per accepted provider (the research's examples), and the same
# provider's link in a shape that does not reopen the image.
_PERMALINKS = [
    (
        "google_earth",
        "https://earth.google.com/web/@47.0951,37.5413,50a,2000d,35y,0h,0t,0r/data="
        "ChYqEAgBEgoyMDI0LTA3LTEyGAFCAggBQgIIAEoNCP___________wEQAA",
        "https://earth.google.com/web/@47.0951,37.5413,50a,2000d,35y,0h,0t,0r",
    ),
    (
        "copernicus_browser",
        "https://browser.dataspace.copernicus.eu/?zoom=14&lat=47.0951&lng=37.5413"
        "&themeId=DEFAULT-THEME&datasetId=S2_L2A_CDAS&fromTime=2022-04-20T00%3A00%3A00.000Z"
        "&toTime=2022-04-20T23%3A59%3A59.999Z&layerId=1_TRUE_COLOR&dateMode=SINGLE",
        "https://browser.dataspace.copernicus.eu/?zoom=14&lat=47.0951&lng=37.5413",
    ),
    (
        "esri_wayback",
        "https://livingatlas.arcgis.com/wayback/#mapCenter=37.54130%2C47.09510%2C16"
        "&mode=explore&active=63116",
        "https://livingatlas.arcgis.com/wayback/#mode=explore",
    ),
    (
        "usgs_earthexplorer",
        "https://earthexplorer.usgs.gov/scene/metadata/full/5e839ff7d71d4811/DZB00403600089H016001/",
        "https://earthexplorer.usgs.gov/",
    ),
    (
        "nasa_worldview",
        "https://worldview.earthdata.nasa.gov/?v=36.9,46.8,38.2,47.4"
        "&l=Coastlines_15m,MODIS_Terra_CorrectedReflectance_TrueColor&t=2022-04-20-T00%3A00%3A00Z",
        "https://worldview.earthdata.nasa.gov/?v=36.9,46.8,38.2,47.4&l=Coastlines_15m",
    ),
]


@pytest.mark.parametrize(
    ("provider", "valid", "wrong"), _PERMALINKS, ids=[p[0] for p in _PERMALINKS]
)
def test_an_accepted_permalink_is_clean_and_a_wrong_shape_warns(provider, valid, wrong):
    assert provider_of(valid).id == provider
    assert _codes(valid) == []
    assert provider_of(wrong).id == provider
    assert _codes(wrong) == ["permalink_shape"]


def test_every_accepted_provider_checks_its_permalink():
    assert {p.id for p in PROVIDERS if p.shape is not None} == {p[0] for p in _PERMALINKS}
    assert all(p.group == "accepted" for p in PROVIDERS if p.shape is not None)


def test_google_earth_without_a_date_in_its_data_warns():
    # Valid base64 of a protobuf with no ``YYYY-MM-DD`` in it.
    url = "https://earth.google.com/web/@47.09,37.54,50a,2000d,35y,0h,0t,0r/data=CgRIAQ"
    [warning] = source_warnings("satellite", CAPTURED, [LinkCheck(url)])
    assert warning.code == "permalink_shape"
    assert "no imagery date" in warning.message


def test_copernicus_refuses_a_dataset_it_does_not_reopen():
    url = (
        "https://browser.dataspace.copernicus.eu/?zoom=14&lat=47&lng=37&datasetId=S1_AWS_IW_VVVH"
        "&layerId=X&fromTime=2022-04-20T00:00:00Z&toTime=2022-04-20T23:59:59Z"
    )
    [warning] = source_warnings("satellite", CAPTURED, [LinkCheck(url)])
    assert warning.code == "permalink_shape"
    assert "S1_AWS_IW_VVVH" in warning.message


@pytest.mark.parametrize(
    "url",
    [
        "https://sentinelshare.page.link/osH4",
        "https://goo.gl/abc",
        "https://bit.ly/abc",
        "https://arcg.is/0abc",
    ],
)
def test_a_short_link_warns(url):
    assert _codes(url) == ["short_link"]


@pytest.mark.parametrize(
    ("url", "provider"),
    [
        ("https://www.google.com/maps/@47.09,37.54,500m/data=!3m1!1e3", "google_maps"),
        ("https://www.bing.com/maps?cp=47.09~37.54", "bing_maps"),
        ("https://www.planet.com/explorer/", "planet"),
        ("https://eos.com/landviewer/?lat=47&lng=37&z=11", "eosda_landviewer"),
        ("https://earthengine.google.com/timelapse/", "earth_engine_timelapse"),
        ("https://firms.modaps.eosdis.nasa.gov/map/", "nasa_firms"),
        ("https://apps.sentinel-hub.com/eo-browser/?zoom=10", "eo_browser"),
    ],
)
def test_a_provider_no_reader_can_reopen_warns_with_its_reason(url, provider):
    assert provider_of(url).id == provider
    [warning] = source_warnings("satellite", CAPTURED, [LinkCheck(url)])
    assert (warning.code, warning.url) == ("provider_not_reopenable", url)
    assert warning.message == provider_of(url).help


def test_an_unlisted_host_warns_once_for_the_source():
    links = [LinkCheck("https://imagery.example/a"), LinkCheck("https://imagery.example/b")]
    [warning] = source_warnings("satellite", CAPTURED, links)
    assert (warning.code, warning.url) == ("provider_unknown", None)
    assert "Google Earth web" in warning.message


def test_an_archived_publication_reopens_the_image():
    assert _codes("https://news.example/strike-imagery", archived=True) == []


def test_a_listed_link_beside_an_unlisted_one_is_enough():
    links = [
        LinkCheck("https://news.example/strike-imagery"),
        LinkCheck("https://earthexplorer.usgs.gov/scene/metadata/full/a/b/"),
    ]
    assert source_warnings("satellite", CAPTURED, links) == []


def test_can_reopen_needs_one_reopenable_link():
    assert not can_reopen([])
    assert not can_reopen([LinkCheck("https://goo.gl/abc"), LinkCheck("https://news.example/a")])
    assert not can_reopen([LinkCheck("https://www.google.com/maps/@47,37,500m")])
    assert can_reopen([LinkCheck("https://news.example/a", archived=True)])
    assert can_reopen([LinkCheck("https://earthexplorer.usgs.gov/scene/metadata/full/a/b/")])


def test_image_provider_prefers_a_reopenable_listed_link():
    maps = "https://www.google.com/maps/@47,37,500m"
    usgs = "https://earthexplorer.usgs.gov/scene/metadata/full/a/b/"
    assert image_provider(["https://news.example/a", maps, usgs]).id == "usgs_earthexplorer"
    assert image_provider([maps]).id == "google_maps"
    assert image_provider(["https://news.example/a"]) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://umbra.space/open-data/",
        "https://registry.opendata.aws/vantor-open-data/",
        "https://imagehunter.apollomapping.com/",
    ],
)
def test_an_other_provider_needs_no_shape(url):
    assert provider_of(url).group == "other"
    assert _codes(url) == []


def test_an_aircraft_source_reads_the_aerial_archives():
    assert provider_of("https://remonterletemps.ign.fr/comparer").group == "aircraft_archive"
    assert _codes("https://remonterletemps.ign.fr/comparer", kind="aircraft") == []
    [warning] = source_warnings("aircraft", CAPTURED, [LinkCheck("https://aerial.example/1")])
    assert "IGN Remonter le temps" in warning.message
    assert "Google Earth web" not in warning.message


def test_a_missing_capture_date_warns():
    url = _PERMALINKS[0][1]
    assert [w.code for w in source_warnings("satellite", None, [LinkCheck(url)])] == [
        "capture_date_missing"
    ]


@pytest.mark.parametrize("device", ["drone", "smartphone", None])
def test_other_devices_carry_no_warning(device):
    assert source_warnings(device, None, [LinkCheck("https://bit.ly/abc")]) == []


def test_the_imagery_kinds_are_capture_devices():
    assert set(IMAGERY_KINDS) <= set(CAPTURE_DEVICES)
    assert all(set(p.kinds) <= set(IMAGERY_KINDS) for p in PROVIDERS)


def test_every_reopenable_provider_names_its_credit():
    for provider in PROVIDERS:
        assert bool(provider.credit) == (provider.group != "not_reopenable"), provider.id
        assert provider.help, provider.id


def test_the_capture_device_list_matches_the_database_check(db):
    """``CAPTURE_DEVICES`` and ``ck_sources_capture_device_valid`` are two copies of one list."""
    definition = db.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = 'sources'::regclass AND conname = 'ck_sources_capture_device_valid'"
        )
    ).scalar_one()
    assert set(re.findall(r"'(\w+)'", definition)) == set(CAPTURE_DEVICES)
