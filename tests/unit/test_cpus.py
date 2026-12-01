"""CPU slot allocation and parallelism clamping (arena/sandbox/cpus.py). Pure logic, no Docker."""
from __future__ import annotations

import threading

import pytest

from arena.sandbox.cpus import CpuSlots, clamp_parallel


# --- CpuSlots -----------------------------------------------------------------------------

def test_slots_hand_out_cpus_from_reserve_upwards():
    slots = CpuSlots(4)                       # reserve defaults to 1: CPU 0 stays for the host
    assert [slots.acquire() for _ in range(4)] == [1, 2, 3, 4]


def test_slots_respect_a_custom_reserve():
    slots = CpuSlots(2, reserve=3)
    assert [slots.acquire(), slots.acquire()] == [3, 4]


def test_acquire_gives_the_lowest_free_cpu_after_a_release():
    slots = CpuSlots(3)
    a, b, c = slots.acquire(), slots.acquire(), slots.acquire()
    assert (a, b, c) == (1, 2, 3)
    slots.release(2)
    assert slots.acquire() == 2
    slots.release(1)
    slots.release(3)
    assert slots.acquire() == 1
    assert slots.acquire() == 3


def test_acquire_when_every_slot_is_busy_raises():
    slots = CpuSlots(1)
    assert slots.acquire() == 1
    with pytest.raises(RuntimeError, match="no free CPU"):
        slots.acquire()


def test_a_cpu_is_not_reused_until_it_is_released():
    """The scheduler calls release() only after close() confirmed the container is gone."""
    slots = CpuSlots(2)
    first = slots.acquire()
    second = slots.acquire()
    assert first != second
    with pytest.raises(RuntimeError):
        slots.acquire()                       # `first` is still held (its container may exist)
    slots.release(first)
    assert slots.acquire() == first


def test_release_of_a_cpu_that_is_not_held_raises():
    slots = CpuSlots(2)
    with pytest.raises(ValueError):
        slots.release(1)                      # never acquired
    cpu = slots.acquire()
    slots.release(cpu)
    with pytest.raises(ValueError):
        slots.release(cpu)                    # double release


def test_release_of_a_cpu_outside_the_pool_raises():
    slots = CpuSlots(2)                       # CPUs 1 and 2
    slots.acquire()
    with pytest.raises(ValueError):
        slots.release(0)
    with pytest.raises(ValueError):
        slots.release(3)


def test_free_and_busy_views():
    slots = CpuSlots(3)
    slots.acquire()
    slots.acquire()
    slots.release(1)
    assert slots.free() == [1, 3]
    assert slots.busy() == [2]


@pytest.mark.parametrize("n, reserve", [(0, 1), (-1, 1), (2, -1)])
def test_slots_reject_bad_sizes(n, reserve):
    with pytest.raises(ValueError):
        CpuSlots(n, reserve=reserve)


def test_slots_are_safe_under_concurrent_acquire():
    slots = CpuSlots(8)
    got: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        cpu = slots.acquire()
        with lock:
            got.append(cpu)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == [1, 2, 3, 4, 5, 6, 7, 8]


# --- clamp_parallel -----------------------------------------------------------------------

def test_clamp_keeps_a_request_that_fits():
    assert clamp_parallel(4, 14) == (4, None)


def test_clamp_to_ncpu_minus_one_warns():
    n, warning = clamp_parallel(8, 5)
    assert n == 4
    assert warning is not None and "4" in warning


def test_clamp_to_the_hard_cap_of_eight_warns():
    n, warning = clamp_parallel(12, 14)
    assert n == 8
    assert warning is not None and "8" in warning


def test_clamp_exact_fit_does_not_warn():
    assert clamp_parallel(8, 9) == (8, None)
    assert clamp_parallel(1, 2) == (1, None)


@pytest.mark.parametrize("requested, ncpu", [(0, 14), (-3, 14), (4, 1), (4, 0)])
def test_clamp_rejects_impossible_values(requested, ncpu):
    with pytest.raises(ValueError):
        clamp_parallel(requested, ncpu)


# --- memory-aware clamp (orchestrator ruling: 2 x 512 MiB per game, 1.5 GiB reserved) ------

GIB = 1 << 30


def test_clamp_by_memory_on_this_laptop():
    n, warning = clamp_parallel(8, 14, mem_total_bytes=8064278528)   # 7.51 GiB Docker VM
    assert n == 6
    assert warning is not None and "memory" in warning and "6" in warning


def test_clamp_memory_that_fits_does_not_warn():
    assert clamp_parallel(4, 14, mem_total_bytes=16 * GIB) == (4, None)
    # exactly 1.5 GiB + 4 x 1 GiB: still 4
    assert clamp_parallel(4, 14, mem_total_bytes=int(5.5 * GIB)) == (4, None)


def test_clamp_memory_one_byte_short_drops_a_game():
    n, warning = clamp_parallel(4, 14, mem_total_bytes=int(5.5 * GIB) - 1)
    assert n == 3 and "memory" in warning


def test_clamp_cpu_still_binds_when_memory_is_plentiful():
    n, warning = clamp_parallel(8, 5, mem_total_bytes=64 * GIB)
    assert n == 4 and "CPU" in warning


@pytest.mark.parametrize("mem", [0, int(2.4 * GIB)])
def test_clamp_rejects_memory_that_fits_no_game(mem):
    with pytest.raises(ValueError):
        clamp_parallel(4, 14, mem_total_bytes=mem)
