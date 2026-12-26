"""The first thing a newcomer runs must work, find the right step and report it."""

from functools import partial

from agents import trip_planner
from agents.trip_planner import TripPlanner, failed, investigate
from fathom_sdk import record


def test_demo_finds_the_step_that_decided_the_failure(client, backend):
    (*_, recording), cause = investigate(client, seed=1)
    client.flush()
    assert failed(recording)
    assert (cause.step.name, cause.proven) == ("choose_hotel", True)
    assert backend.posts_to(f"/runs/{recording.run_id}/cause")[0]["proven"] is True


def test_demo_never_books_during_the_investigation(client):
    planner = TripPlanner(client)
    recording = record(planner.plan_trip, "Two nights in Pune")
    booked = len(planner.bookings)
    replay = recording.replay(2)
    assert replay.stopped_at is None or replay.stopped_at.name == "book_hotel"
    assert len(planner.bookings) == booked == 1


def test_every_run_the_demo_shows_can_be_rewound(client, backend, monkeypatch):
    served = []
    monkeypatch.setattr(trip_planner, "serve_replays", lambda client, recordings, **options: served.extend(recordings))
    monkeypatch.setattr("sys.argv", ["trip_planner", "--serve", "--endpoint", backend.url])
    monkeypatch.setattr(trip_planner, "investigate", partial(investigate, seed=0))  # three trips succeed before one fails
    trip_planner.main()
    shown = {run["id"] for run in backend.posts_to("/traces/runs")}
    assert len(shown) == 4
    assert {str(recording.run_id) for recording in served} == shown
