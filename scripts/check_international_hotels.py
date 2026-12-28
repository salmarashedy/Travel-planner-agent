from decimal import Decimal
from dotenv import load_dotenv

from schemas.country import get_country_code
from services.hotel_recommendations import (
    find_hotels,
    HotelSearchError,
)

load_dotenv(".env")


destinations = [
    ("Egypt", "Cairo", "EGP", 50000),
    ("Japan", "Tokyo", "JPY", 200000),
    ("UAE", "Dubai", "AED", 5000),
    ("Italy", "Rome", "EUR", 1500),
    ("Taiwan", "Taipei", "TWD", 40000),
    ("Japan", "Tokyo", "EGP", 80000),
]


def test_destination(country, city, currency, budget):
    print("\n" + "=" * 60)
    print(f"Destination: {city}, {country}")
    print(f"Currency: {currency}")
    print(f"Budget: {budget:,} {currency}")
    print("=" * 60)

    request = {
        "countryCode": get_country_code(country),
        "cityName": city,
        "limit": 30,
        "occupancies": [
            {
                "adults": 2,
                "children": []
            }
        ],
        "currency": currency,
        "guestNationality": "EG",
        "checkin": "2027-03-10",
        "checkout": "2027-03-15",
        "roomMapping": True,
        "includeHotelData": True,
    }

    try:
        result = find_hotels(
            request,
            required_stars=4,
            min_guest_score=7,
            budget=Decimal(str(budget)),
        )

        print("Hotels found:", len(result.hotels))
        print("Verified:", result.verified)
        print("Unverified:", result.unverified)

        if not result.hotels:
            print("No matching hotels found.")
            return

        for hotel in result.hotels:
            assert hotel["stars"] == 4
            assert hotel["guest_score"] >= 7
            assert hotel["stay_total"] <= budget
            assert hotel["currency"] == currency

        print("\nAll returned hotels passed validation.")

        print("\nTop 3 recommendations:")

        for index, hotel in enumerate(result.hotels[:3], 1):
            print(f"\n{index}. {hotel['name']}")
            print(f"   Stars: {hotel['stars']}")
            print(f"   Review: {hotel['guest_score']}")
            print(
                f"   Price: {hotel['stay_total']:,.2f} "
                f"{hotel['currency']}"
            )

    except HotelSearchError as exc:
        print(f"Hotel search error: {exc.kind}")
        print(str(exc))

    except ValueError as exc:
        print(f"Validation error: {exc}")

    except AssertionError:
        print("FAILED: A hotel does not satisfy the filters.")


if __name__ == "__main__":
    for destination in destinations:
        test_destination(*destination)

    print("\n" + "=" * 60)
    print("International hotel checks finished.")
    print("=" * 60)