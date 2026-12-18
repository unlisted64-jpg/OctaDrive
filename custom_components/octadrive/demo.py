"""Synthetic readings for dashboard and automation tests. No client or user session."""

from datetime import UTC, datetime

from .vehicle import MODELS


def demo_cars(now=None):
    now = now or datetime.now(UTC)
    minute = now.minute
    cars = []
    for model, battery, miles, charging in (
        (MODELS[0], 62 + minute // 3, 155 + minute, True),
        (MODELS[1], 72, 216, False),
    ):
        values = {"battery": battery, "range": miles, "charging": charging, "locked": True}
        cars.append(
            {
                "demo": True,
                "model": f"DEMO · {model}",
                "readings": {
                    key: {"value": value, "updated": now.isoformat()}
                    for key, value in values.items()
                },
            }
        )
    return cars
