"""test_busy.py - the 'fewer attempts when the GPU is full' switch: reads vLLM's running count, off unless set."""

import asyncio

import httpx

from scene_practice.app import Busy, running_requests
from scene_practice.race import RaceSettings

METRICS = """# HELP vllm:num_requests_running Number of requests in model execution batches.
# TYPE vllm:num_requests_running gauge
vllm:num_requests_running{engine="0",model_name="partner"} 74.0
vllm:num_requests_waiting{engine="0",model_name="partner"} 0.0
"""


def test_the_running_count_is_read_from_vllms_metrics():
    assert running_requests(METRICS) == 74
    assert running_requests("") == 0


def test_a_busy_gpu_gets_fewer_attempts_and_a_quiet_one_the_usual():
    async def go(reading: str) -> int:
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=reading))
        busy = Busy("http://model/metrics", at=60, attempts=2, transport=transport)
        busy.settings_for(RaceSettings())          # starts the poller
        await asyncio.sleep(0.05)                  # its first reading
        return busy.settings_for(RaceSettings()).attempts

    assert asyncio.run(go(METRICS)) == 2                                     # 74 running >= 60
    assert asyncio.run(go(METRICS.replace("74.0", "12.0"))) == 3             # 12 running < 60


def test_switched_off_it_changes_nothing_and_reads_nothing():
    busy = Busy("http://model/metrics", at=0, attempts=1)
    assert busy.settings_for(RaceSettings()) == RaceSettings()
    assert busy._poller is None
