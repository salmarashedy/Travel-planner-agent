import asyncio
import os
import uuid
import warnings

from dotenv import load_dotenv

warnings.filterwarnings(
    "ignore",
    message=".*allowed_objects.*"
)

load_dotenv(".env")

from core.config import get_settings
from schemas.chat import ChatRequest
from services.chat_service import build_chat_service


def display_hotels(hotels):
    print("\n" + "=" * 65)
    print("HOTEL RECOMMENDATIONS")
    print("=" * 65)

    print(f"Total matching hotels: {len(hotels)}")

    for index, hotel in enumerate(hotels[:10], 1):

        if hasattr(hotel, "model_dump"):
            hotel = hotel.model_dump()

        print(f"\n{index}. {hotel['name']}")
        print(f"   Stars: {hotel['stars']}")
        print(f"   Review score: {hotel['guest_score']}")

        print(
            f"   Total stay price: "
            f"{float(hotel['stay_total']):,.2f} "
            f"{hotel['currency']}"
        )

    print("\n" + "=" * 65)


async def main():
    settings = get_settings()

    print("=" * 65)
    print("GLOBAL TRAVEL PLANNING AGENT")
    print("=" * 65)

    print(f"Ollama model: {settings.ollama_model}")
    print(f"Ollama timeout: {settings.ollama_timeout}")

    if not os.getenv("LITEAPI_KEY"):
        print("ERROR: LITEAPI_KEY is missing from .env")
        return

    print("LiteAPI key loaded successfully.")

    service = build_chat_service(settings)

    session_id = f"terminal_{uuid.uuid4().hex[:12]}"

    print("\nType 'exit' to stop.")
    print("Type 'reset' to start a new trip.")
    print("=" * 65)

    while True:
        message = input("\nYou: ").strip()

        if message.lower() in ("exit", "quit"):
            print("Goodbye!")
            break

        if message.lower() == "reset":
            session_id = f"terminal_{uuid.uuid4().hex[:12]}"
            print("\nNew trip session started.")
            continue

        if not message:
            continue

        try:
            print("\nProcessing...")

            request = ChatRequest(
                session_id=session_id,
                message=message,
            )

            response = await service.handle(request)

            print(f"\nAgent: {response.reply}")

            print(f"\nStatus: {response.status}")

            if response.trip_spec is not None:
                print("\nCurrent trip information:")

                trip_data = response.trip_spec.model_dump(
                    exclude_none=True
                )

                for key, value in trip_data.items():
                    if value != []:
                        print(f"  {key}: {value}")

            if response.hotels:
                display_hotels(response.hotels)

        except Exception as exc:
            print(
                f"\nError: {type(exc).__name__}: {exc}"
            )


if __name__ == "__main__":
    asyncio.run(main())