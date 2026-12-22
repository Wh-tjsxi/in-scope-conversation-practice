"""test_limits.py - the public site's crude cost control: per-minute and per-day limits, and the shared GPU-time pool."""

import asyncio
import time

from web.limits import IDLE_SECONDS, VOICE_IDLE_SECONDS, VOICE_WAKE_SECONDS, WAKE_SECONDS, Limits, MemoryStore

DAY = 86400
NOON = 20000 * DAY + 12 * 3600          # a UTC noon


class Clock:
    def __init__(self, now: float = NOON) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def limits(guest=(100, 100), signed_in=(100, 100), pool_minutes=1000.0, clock=None, store=None):
    return Limits(store or MemoryStore(), guest=guest, signed_in=signed_in, pool_minutes=pool_minutes,
                  clock=clock or Clock())


def refuse(limit, visitor="1.2.3.4", signed_in=False, turn=True, gpu="scene"):
    async def go():
        refused = await limit.refuse(visitor, signed_in, turn, gpu)
        await limit.flush()                     # the pool is saved in the background
        return refused
    return asyncio.run(go())


def test_the_per_minute_limit_counts_every_request_and_frees_up_after_a_minute():
    clock = Clock()
    limit = limits(guest=(2, 100), clock=clock)
    assert refuse(limit, turn=False) is None
    clock.now += 10
    assert refuse(limit) is None
    clock.now += 10
    assert refuse(limit) == ("minute", 41)            # the first request leaves the window 40 s from now
    assert refuse(limit, visitor="5.6.7.8") is None   # another visitor is not affected
    clock.now += 41
    assert refuse(limit) is None


def test_a_guest_gets_a_few_lines_a_day_and_other_requests_do_not_use_them():
    limit = limits(guest=(100, 3))
    for _ in range(3):
        assert refuse(limit) is None
    assert refuse(limit) == ("visitor_day", 12 * 3600 + 1)    # until the next UTC midnight
    assert refuse(limit, turn=False) is None                 # saving words still works


def test_signed_in_learners_have_their_own_larger_allowance():
    limit = limits(guest=(100, 1), signed_in=(100, 3))
    assert refuse(limit, "google:1", signed_in=True) is None
    assert refuse(limit, "google:1") is None                 # a guest with the same text is someone else
    assert refuse(limit, "google:1") == ("visitor_day", 12 * 3600 + 1)
    for _ in range(2):
        assert refuse(limit, "google:1", signed_in=True) is None
    assert refuse(limit, "google:1", signed_in=True)[0] == "visitor_day"


def test_the_pool_counts_a_wake_plus_the_idle_tail_and_extends_the_tail_while_awake():
    clock, store = Clock(), MemoryStore()
    limit = limits(clock=clock, store=store)
    key = "pool-" + time.strftime("%Y-%m-%d", time.gmtime(NOON))
    assert refuse(limit) is None                             # asleep: a cold start + the idle tail
    assert store.data[key]["awake"] == WAKE_SECONDS + IDLE_SECONDS
    clock.now += 100                                         # awake, the tail ends later than now + idle: no change
    assert refuse(limit) is None
    assert store.data[key]["awake"] == WAKE_SECONDS + IDLE_SECONDS
    clock.now += 100                                         # 200 s after the wake: the tail now ends at 200+120 s
    assert refuse(limit) is None
    assert store.data[key]["awake"] == 200 + IDLE_SECONDS
    clock.now += 1000                                        # asleep again: another full wake
    assert refuse(limit) is None
    assert store.data[key]["awake"] == 200 + IDLE_SECONDS + WAKE_SECONDS + IDLE_SECONDS


def test_an_exhausted_pool_refuses_everyone_until_midnight_utc():
    clock = Clock()
    limit = limits(pool_minutes=2 * (WAKE_SECONDS + IDLE_SECONDS) / 60, clock=clock)
    assert refuse(limit, "a") is None
    clock.now += 3600
    assert refuse(limit, "b", signed_in=True) is None
    clock.now += 3600
    assert refuse(limit, "c") == ("pool_day", 10 * 3600 + 1)
    assert refuse(limit, "d", signed_in=True, turn=False)[0] == "pool_day"


def test_everything_starts_again_at_midnight_utc():
    clock, store = Clock(), MemoryStore()
    limit = limits(guest=(100, 1), pool_minutes=(WAKE_SECONDS + IDLE_SECONDS) / 60, clock=clock, store=store)
    assert refuse(limit) is None
    assert refuse(limit)[0] == "visitor_day"
    clock.now = (NOON // DAY + 1) * DAY + 5                  # 5 s after the next midnight
    assert refuse(limit) is None
    assert len(limit._today) == 1                            # yesterday's per-visitor counts are dropped
    assert len(store.data) == 2                              # one pool per UTC day


def test_the_voice_gpu_has_its_own_wake_and_tail_but_shares_the_days_pool():
    clock, store = Clock(), MemoryStore()
    limit = limits(clock=clock, store=store)
    key = "pool-" + time.strftime("%Y-%m-%d", time.gmtime(NOON))
    assert refuse(limit) is None                                         # wakes the scene GPU
    assert refuse(limit, turn=False, gpu="voice") is None                # the voice GPU is still asleep: its own wake
    scene, voice = WAKE_SECONDS + IDLE_SECONDS, VOICE_WAKE_SECONDS + VOICE_IDLE_SECONDS
    assert store.data[key] == {"awake": scene + voice, "until": NOON + scene, "until_voice": NOON + voice}
    clock.now += 10                                                      # both awake: nothing added
    assert refuse(limit, turn=False, gpu="voice") is None
    assert store.data[key]["awake"] == scene + voice
    clock.now += 1000                                                    # both asleep: a voice line wakes only voice
    assert refuse(limit, turn=False, gpu="voice") is None
    assert store.data[key]["awake"] == scene + 2 * voice
    assert store.data[key]["until"] == NOON + scene


def test_voice_lines_never_use_the_days_partner_lines_but_count_per_minute():
    limit = limits(guest=(3, 1))
    assert refuse(limit) is None                                         # the one partner line of the day
    assert refuse(limit, turn=False, gpu="voice") is None
    assert refuse(limit, turn=False, gpu="voice") is None
    assert refuse(limit, turn=False, gpu="voice")[0] == "minute"


def test_an_exhausted_pool_refuses_the_voice_too():
    limit = limits(pool_minutes=(WAKE_SECONDS + IDLE_SECONDS) / 60)
    assert refuse(limit) is None
    assert refuse(limit, turn=False, gpu="voice")[0] == "pool_day"


def test_the_pool_is_kept_in_the_store_so_a_new_container_continues_it():
    store = MemoryStore()
    pool = (WAKE_SECONDS + IDLE_SECONDS) / 60
    assert refuse(limits(pool_minutes=pool, store=store)) is None
    assert refuse(limits(pool_minutes=pool, store=store))[0] == "pool_day"   # a fresh Limits, the same store


class CountingStore(MemoryStore):
    def __init__(self, fail_puts: int = 0) -> None:
        super().__init__()
        self.gets, self.fail_puts = 0, fail_puts

    async def get(self, key):
        self.gets += 1
        return await super().get(key)

    async def put(self, key, value):
        if self.fail_puts:
            self.fail_puts -= 1
            raise ConnectionError("store down")
        await super().put(key, value)


def test_the_store_is_read_once_a_day_per_container_not_on_every_request():
    clock, store = Clock(), CountingStore()
    limit = limits(clock=clock, store=store)
    for _ in range(3):
        assert refuse(limit) is None
    assert store.gets == 1
    clock.now += DAY
    assert refuse(limit) is None and store.gets == 2           # a new UTC day: its own pool


def test_a_pool_update_the_store_missed_is_saved_with_the_next_request():
    clock, store = Clock(), CountingStore(fail_puts=1)
    limit = limits(clock=clock, store=store)
    assert refuse(limit) is None and store.data == {}
    clock.now += 200
    assert refuse(limit) is None
    assert store.data[f"pool-{time.strftime('%Y-%m-%d', time.gmtime(NOON))}"]["awake"] == 200 + IDLE_SECONDS
