"""Record outgoing requests without contacting the public services."""

import json

import pytest
import requests

PARCELS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"NAME": "Béta"},
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]},
        }
    ],
}


@pytest.fixture
def requests_sent(monkeypatch):
    calls = []

    def get(session, url, *, params, timeout):
        calls.append(params)
        response = requests.Response()
        response.status_code = 200
        response.encoding = "utf-8"
        if params.get("REQUEST") == "GetMap":
            response._content = b"\x89PNG\r\n\x1a\n"
        elif params.get("request") == "DescribeFeatureType":
            response._content = (
                b'<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:gml="http://www.opengis.net/gml">'
                b'<xsd:element name="NAME" type="xsd:string"/>'
                b'<xsd:element name="ALAKZAT" type="gml:GeometryPropertyType"/></xsd:schema>'
            )
        elif params.get("outputFormat") in ("GML2", "GML3"):
            response._content = b"<FeatureCollection/>"
        else:
            response._content = json.dumps(PARCELS).encode()
        return response

    monkeypatch.setattr(requests.Session, "get", get)
    return calls
