from __future__ import annotations

import httpx
import pytest

from app.data.listing_resolver import (
    ListingResolutionError,
    resolve_listing_by_name,
)


def test_resolves_unique_a_and_h_listings_from_name() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "CompanySurvey" in str(request.url):
            assert request.url.params["code"] == "SH600036"
            return httpx.Response(
                200,
                json={
                    "jbzl": [
                        {"EM2016": "金融-银行-股份制与城商行"}
                    ]
                },
            )
        assert request.url.params["input"] == "招商银行"
        return httpx.Response(
            200,
            json={
                "QuotationCodeTable": {
                    "Data": [
                        {
                            "Code": "600036",
                            "Name": "招商银行",
                            "Classify": "AStock",
                            "QuoteID": "1.600036",
                        },
                        {
                            "Code": "03968",
                            "Name": "招商银行",
                            "Classify": "HK",
                            "QuoteID": "116.03968",
                        },
                        {
                            "Code": "CIHKY",
                            "Name": "招商银行(ADR)",
                            "Classify": "OTCBB",
                        },
                    ]
                }
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = resolve_listing_by_name(
            "招商银行",
            "stock",
            client=client,
        )

    assert [(item.market, item.code) for item in result] == [
        ("A", "600036.SH"),
        ("H", "03968.HK"),
    ]
    assert all(item.industry == "金融-银行-股份制与城商行" for item in result)


def test_rejects_non_exact_or_unknown_names() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "QuotationCodeTable": {
                    "Data": [
                        {
                            "Code": "600036",
                            "Name": "招商银行",
                            "Classify": "AStock",
                        }
                    ]
                }
            },
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(ListingResolutionError, match="唯一"),
    ):
        resolve_listing_by_name("招商", "stock", client=client)
