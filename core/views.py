# core/views.py
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny

from .models import Business
from .serializers import BusinessSerializer
from core.helpers import build_radius_sequence, haversine_miles, parse_locations


class BusinessViewSet(viewsets.ModelViewSet):
    queryset = Business.objects.all().order_by("name")
    serializer_class = BusinessSerializer
    permission_classes = [AllowAny]

    @action(detail=False, methods=["post", "get"], url_path="search")
    def search(self, request):
        text, radius_in, locations, err = self._parse_input(request)
        if err:
            return err

        states, centers = parse_locations(locations)

        # Base queryset (filter by text only if provided)
        qs = Business.objects.all()
        if text:
            qs = qs.filter(name__icontains=text)

        # If caller asked for state filtering, compute that subset once
        state_ids: set[int] = set()
        if states:
            state_ids = set(qs.filter(state__in=states).values_list("id", flat=True))

        # If no geo centers, we are done (state/text search only)
        if not centers:
            state_qs = Business.objects.filter(id__in=state_ids) if state_ids else Business.objects.none()
            data = BusinessSerializer(state_qs, many=True).data
            return Response(
                {
                    "results": data,
                    "meta": {
                        "expanded": False,
                        "attempted_radii_miles": [],
                        "matched_at_radius_miles": None,
                        "explanation": "State/text search only; no geo radius applied.",
                    },
                },
                status=status.HTTP_200_OK,
            )

        # Geo search with radius expansion (distance computed in Python)
        attempted: List[float] = []
        matched_at: Optional[float] = None
        geo_rows: List[Dict[str, Any]] = []

        candidates = list(qs)  # already text-filtered

        def hits_within(radius: float) -> List[Tuple[Business, float]]:
            out: List[Tuple[Business, float]] = []
            for b in candidates:
                if b.latitude is None or b.longitude is None:
                    continue
                blat, blng = float(b.latitude), float(b.longitude)
                dmin = min(haversine_miles(blat, blng, clat, clng) for (clat, clng) in centers)
                if dmin <= radius:
                    out.append((b, dmin))
            return out

        for r in build_radius_sequence(radius_in):
            attempted.append(r)
            hits = hits_within(r)
            if not hits:
                continue
            matched_at = r
            ser = BusinessSerializer([b for (b, _) in hits], many=True).data
            dist_map = {b.id: d for (b, d) in hits}
            for row in ser:
                row["distance_miles"] = round(dist_map[row["id"]], 3)
            geo_rows = ser
            break  # stop at first success

        # Combine: (state matches) ∪ (geo matches)
        geo_ids = {row["id"] for row in geo_rows}
        combined_ids = state_ids | geo_ids

        if combined_ids:
            final_qs = Business.objects.filter(id__in=combined_ids).order_by("name")
            final = BusinessSerializer(final_qs, many=True).data

            # Reattach distance for geo rows only
            dist_lookup = {row["id"]: row.get("distance_miles") for row in geo_rows}
            for row in final:
                if row["id"] in dist_lookup:
                    row["distance_miles"] = dist_lookup[row["id"]]

            return Response(
                {
                    "results": final,
                    "meta": {
                        "expanded": (matched_at is not None) and (radius_in is None or matched_at != radius_in),
                        "attempted_radii_miles": attempted,
                        "matched_at_radius_miles": matched_at,
                        "explanation": (
                            f"Found results at radius {matched_at} miles."
                            if matched_at is not None
                            else "Results from state filters only; no geo match at attempted radii."
                        ),
                    },
                },
                status=status.HTTP_200_OK,
            )

        # Nothing matched at any radius and no state hits
        return Response(
            {
                "results": [],
                "meta": {
                    "expanded": bool(attempted),
                    "attempted_radii_miles": attempted,
                    "matched_at_radius_miles": None,
                    "explanation": "No matches found even after radius expansion.",
                },
            },
            status=status.HTTP_200_OK,
        )

    # ---------------- internal ----------------

    def _parse_input(self, request) -> Tuple[Optional[str], Optional[float], list, Optional[Response]]:
        """
        Normalize input for POST and GET.
        Returns: (text, radius_in, locations, error_response)
        If there's a validation error, the last return value is a Response; otherwise None.
        """
        if request.method == "GET":
            qp = request.query_params

            text = (qp.get("text") or "").strip() or None

            radius_raw = qp.get("radius_miles", None)
            try:
                radius_in = float(radius_raw) if radius_raw is not None else None
            except Exception:
                return None, None, [], Response({"detail": "radius_miles must be numeric"}, status=400)

            locs_raw = qp.get("locations", "[]")
            try:
                locations = json.loads(locs_raw) if isinstance(locs_raw, str) else (locs_raw or [])
            except Exception:
                return None, None, [], Response({"detail": "locations must be a JSON array"}, status=400)

            return text, radius_in, locations, None

        # POST
        body = request.data or {}

        text = (body.get("text") or "").strip() or None

        radius_raw = body.get("radius_miles", None)
        try:
            radius_in = float(radius_raw) if radius_raw is not None else None
        except Exception:
            return None, None, [], Response({"detail": "radius_miles must be numeric"}, status=400)

        locations = body.get("locations", []) or []

        return text, radius_in, locations, None
