import json
import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from core.models import Business


@pytest.fixture
def api():
    return APIClient()


def mkbiz(name, city, state, lat, lng):
    return Business.objects.create(
        name=name, city=city, state=state, latitude=lat, longitude=lng
    )


@pytest.mark.django_db
def test_state_only_returns_state_matches_and_no_geo_meta(api):
    # Three "coffee" businesses: two CA, one NY
    mkbiz("Acme Coffee & Co", "Los Angeles", "CA", 34.052235, -118.243683)
    mkbiz("Prime Coffee & Co", "San Francisco", "CA", 37.764257, -122.40705)
    mkbiz("Prime Coffee & Co", "Rochester", "NY", 43.048791, -77.709002)

    url = reverse("business-search")
    payload = {"locations": [{"state": "CA"}], "text": "coffee"}  # state-only
    resp = api.post(url, data=json.dumps(payload), content_type="application/json")
    assert resp.status_code == 200

    body = resp.json()
    # Only CA businesses should be returned
    assert all(row["state"] == "CA" for row in body["results"])
    # No geo metadata when there was no geo search
    assert body["meta"]["expanded"] is False
    assert body["meta"]["attempted_radii_miles"] == []
    assert body["meta"]["matched_at_radius_miles"] is None
    # State-only rows should not include distance
    assert all("distance_miles" not in row for row in body["results"])


@pytest.mark.django_db
def test_geo_only_within_radius(api):
    # One business at the LA center point, one far away (San Diego-ish)
    la = mkbiz("Acme Coffee & Co", "Los Angeles", "CA", 34.052235, -118.243683)
    mkbiz("Urban Coffee & Co", "San Diego", "CA", 32.718262, -117.195358)

    url = reverse("business-search")
    payload = {
        "locations": [{"lat": 34.052235, "lng": -118.243683}],  # LA center
        "radius_miles": 50,
        "text": "coffee",
    }
    resp = api.post(url, data=json.dumps(payload), content_type="application/json")
    assert resp.status_code == 200

    body = resp.json()
    ids = [r["id"] for r in body["results"]]
    assert la.id in ids

    la_row = next(r for r in body["results"] if r["id"] == la.id)
    assert abs(la_row["distance_miles"] - 0.0) < 1e-6

    # Geo-only request → every result must be a geo hit within 50 miles
    for row in body["results"]:
        assert "distance_miles" in row
        assert row["distance_miles"] <= 50.0

    assert body["meta"]["attempted_radii_miles"] == [50.0]
    assert body["meta"]["matched_at_radius_miles"] == 50.0
    assert body["meta"]["expanded"] is False


@pytest.mark.django_db
def test_radius_expansion_hits_first_success(api):
    """
    Start at (0, 0) with radius=5 and a business ~34.5 miles away.
    We should expand through the ladder and succeed at 50.
    """
    target = mkbiz("Edge Coffee", "Nowhere", "CA", 0.5, 0.0)  # ~34.5 mi from (0,0)

    url = reverse("business-search")
    payload = {"locations": [{"lat": 0.0, "lng": 0.0}], "radius_miles": 5, "text": "coffee"}
    resp = api.post(url, data=json.dumps(payload), content_type="application/json")
    assert resp.status_code == 200

    body = resp.json()
    assert body["meta"]["attempted_radii_miles"][:4] == [5.0, 10, 25, 50]
    assert body["meta"]["matched_at_radius_miles"] == 50
    assert body["meta"]["expanded"] is True

    ids = [r["id"] for r in body["results"]]
    assert target.id in ids
    row = next(r for r in body["results"] if r["id"] == target.id)
    assert "distance_miles" in row
    assert 30.0 <= row["distance_miles"] <= 40.0  # sanity check


@pytest.mark.django_db
def test_union_of_state_and_geo_results(api):
    """
    With states + a geo center, response includes:
    - geo hits (with distance_miles)
    - state-only hits (without distance_miles)
    """
    la = mkbiz("Acme Coffee & Co", "Los Angeles", "CA", 34.052235, -118.243683)  # geo hit
    sf = mkbiz("Prime Coffee & Co", "San Francisco", "CA", 37.764257, -122.40705)  # state-only
    ny = mkbiz("Prime Coffee & Co", "Rochester", "NY", 43.048791, -77.709002)      # state-only

    url = reverse("business-search")
    payload = {
        "locations": [{"state": "CA"}, {"state": "NY"}, {"lat": 34.052235, "lng": -118.243683}],
        "radius_miles": 50,
        "text": "coffee",
    }
    resp = api.post(url, data=json.dumps(payload), content_type="application/json")
    assert resp.status_code == 200

    body = resp.json()
    ids = [r["id"] for r in body["results"]]
    assert set([la.id, sf.id, ny.id]).issubset(ids)

    la_row = next(r for r in body["results"] if r["id"] == la.id)
    assert "distance_miles" in la_row

    sf_row = next(r for r in body["results"] if r["id"] == sf.id)
    ny_row = next(r for r in body["results"] if r["id"] == ny.id)
    assert "distance_miles" not in sf_row
    assert "distance_miles" not in ny_row

    assert body["meta"]["attempted_radii_miles"] == [50.0]
    assert body["meta"]["matched_at_radius_miles"] == 50.0
    assert body["meta"]["expanded"] is False


@pytest.mark.django_db
def test_geo_only_does_not_include_state_only_rows(api):
    mkbiz("Coffee Far", "Chattanooga", "TN", 35.072227, -85.172018)  # far from LA
    la = mkbiz("Coffee Near", "Los Angeles", "CA", 34.052235, -118.243683)

    url = reverse("business-search")
    payload = {"locations": [{"lat": 34.052235, "lng": -118.243683}], "radius_miles": 50, "text": "coffee"}
    resp = api.post(url, data=json.dumps(payload), content_type="application/json")
    assert resp.status_code == 200

    body = resp.json()
    ids = [r["id"] for r in body["results"]]
    assert la.id in ids

    # The far TN business must not leak into geo-only results
    assert not any(r["city"] == "Chattanooga" for r in body["results"])

    # All results must be geo hits with a distance and within radius
    assert all("distance_miles" in r and r["distance_miles"] <= 50 for r in body["results"])
