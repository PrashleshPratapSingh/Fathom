"""A small demo that needs no API key: an agent books a hotel, sometimes the wrong one.

    python -m agents.trip_planner            # find the step that decided the failure
    python -m agents.trip_planner --serve    # then stay, so that rewinds in the UI work

The "model" here is a stand-in that makes a random mistake in 35% of its choices. Everything
else is real: recording, replays, search, proof. For a real model see `agents.refund_desk`.
"""

import argparse
import random
import time

from fathom_sdk import FathomClient, fathom_trace, find_cause, publish_cause, record, serve_replays

HOTELS = [
    {"name": "Lakeside", "price": 4200, "rooms_free": 3},
    {"name": "Central", "price": 2900, "rooms_free": 0},
    {"name": "Garden", "price": 5100, "rooms_free": 1},
]


class TripPlanner:
    def __init__(self, client: FathomClient, model_seconds: float = 0.0):
        self.bookings: list[str] = []

        def think():
            time.sleep(model_seconds)

        @fathom_trace(client=client, kind="llm_call")
        def read_request(request: str) -> dict:
            think()
            return {"city": "Pune", "nights": 2}

        @fathom_trace(client=client, kind="tool_call", side_effects="read")
        def search_hotels(city: str, nights: int) -> list[dict]:
            return HOTELS

        @fathom_trace(client=client, kind="llm_call")
        def choose_hotel(hotels: list[dict]) -> str:
            think()
            forgets_to_check_rooms = random.random() < 0.35
            choices = [h for h in hotels if h["rooms_free"] or forgets_to_check_rooms]
            return min(choices, key=lambda hotel: hotel["price"])["name"]

        @fathom_trace(client=client, kind="llm_call")
        def write_reply(hotel: str, nights: int) -> str:
            think()
            return f"I picked {hotel} for your {nights} nights."

        @fathom_trace(client=client, kind="tool_call", side_effects="write")
        def book_hotel(hotel: str) -> str:
            self.bookings.append(hotel)
            return booking_answer(hotel)

        @fathom_trace(client=client)
        def plan_trip(request: str) -> dict:
            trip = read_request(request)
            hotel = choose_hotel(search_hotels(trip["city"], trip["nights"]))
            reply = write_reply(hotel, trip["nights"])
            return {"booking": book_hotel(hotel), "reply": reply}

        self.plan_trip = plan_trip


def booking_answer(hotel: str) -> str:
    """What the booking system answers. Also used in place of a real booking during replays."""
    return "booked" if any(h["name"] == hotel and h["rooms_free"] for h in HOTELS) else "sold out"


def failed(run) -> bool:
    return run.error is not None or run.result["booking"] != "booked"


def investigate(client: FathomClient, seed: int | None = None, model_seconds: float = 0.0):
    """Record trips until one fails, then find and publish the cause. Returns all recordings; the last one failed."""
    random.seed(seed)
    planner = TripPlanner(client, model_seconds)
    recordings = []
    while not recordings or not failed(recordings[-1]):
        recordings.append(record(planner.plan_trip, "Two nights in Pune, not too expensive"))
    recording = recordings[-1]
    cause = find_cause(recording, failed, simulate={"book_hotel": booking_answer}, seed=seed)
    publish_cause(client, recording, cause)
    return recordings, cause


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--endpoint", default="http://localhost:8000/api/v1", help="Fathom backend")
    parser.add_argument("--serve", action="store_true", help="stay and run the rewinds that the UI asks for")
    args = parser.parse_args()

    client = FathomClient(endpoint=args.endpoint)
    recordings, cause = investigate(client, model_seconds=0.02)
    recording = recordings[-1]
    print(f"The trip failed: {recording.result['booking']}. {cause.explanation}")
    client.flush()
    print(f"See it at {args.endpoint.removesuffix('/api/v1')}/?run={recording.run_id}")
    if args.serve:
        print("Waiting for rewinds. Press Ctrl+C to stop.")
        try:
            serve_replays(client, recordings, simulate={"book_hotel": booking_answer})
        except KeyboardInterrupt:
            pass
    client.shutdown()


if __name__ == "__main__":
    main()
