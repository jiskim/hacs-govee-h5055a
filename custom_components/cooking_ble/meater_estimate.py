"""Cook-time estimates from the MEATER's five in-meat sensors.

Pure Python (no Home Assistant imports), so it can be tested on its own.

Model: Newton heating. A point in the meat warms in proportion to its gap to
the air around it: dT/dt = k (air - T). Integrated over a window that gives

    k = (T_end - T_start) / integral of (air - T) dt

which needs no derivative (the sensors' 1/32 degC steps make derivatives
noisy) and copes with the air swinging during the window (door opened, fire
turned up): the meat really did get less or more heat then. Projected forward
with the air held at its recent mean, the time to reach a target G is

    hours = ln((air - T) / (air - G)) / k

What the five sensors add over one probe tip:

- core: the coldest sensor is the meat's thermal centre, wherever the tip
  ended up.
- air: the handle sensor is the air right at the meat, not where a chamber
  probe hangs.
- rest peak: after the meat leaves the heat its layers even out, so the core
  climbs towards their average. Predicted peak = core + gain * (mean of the
  in-meat sensors - core). gain 1.0 = the plain line average; tune it after
  real cooks (option "rest gain"). Every rest is measured: the rise the line
  average predicted at the pull against the rise the core really made, and the
  gain that would have been right (Estimate.last_rest).
- stall: Newton's k does not change with the air temperature, only with the
  meat. In a stall evaporation eats the heat and the core's k collapses while
  the air gap is still large. Stall = core in the stall range and its k below
  STALL_FRACTION of the best k seen this cook.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

SAMPLE_EVERY = 10.0  # s between kept samples (the base notifies about once a second)
FIT_WINDOW = 30 * 60.0  # s of history the heating rate is fitted over
MIN_SPAN = 10 * 60.0  # s of history needed before any estimate
AIR_WINDOW = 10 * 60.0  # s the projected air temperature is averaged over
MAX_HOURS = 36.0
MIN_AIR_MARGIN = 3.0  # degC the air must be above the target to project
OUTSIDE_MARGIN = 8.0  # degC: a shaft sensor this close to the air is out of the meat
STALL_LOW, STALL_HIGH = 60.0, 82.0  # degC (140-180 F): where stalls happen
STALL_FRACTION = 0.5
K_PEAK_FROM = 40.0  # degC: below this the core's k is still ramping up
RESET_DROP = 10.0  # degC: the core fell this much at once = probe moved to new meat
COOKING_AIR = 50.0  # degC: below this the probe is not in an oven or smoker
REST_GAP = 3.0  # degC: air this close to the core = out of the heat
RESTING_CORE = 45.0  # degC: a core at least this warm out of the heat is resting

PHASE_IDLE = "idle"
PHASE_WARMING_UP = "warming_up"  # cooking, not enough history yet
PHASE_HEATING = "heating"
PHASE_STALL = "stall"
PHASE_PULL = "ready_to_pull"  # rest peak reaches the target: pull now
PHASE_DONE = "done"  # the core itself is at the target, still in the heat
PHASE_RESTING = "resting"
PHASES = [
    PHASE_IDLE,
    PHASE_WARMING_UP,
    PHASE_HEATING,
    PHASE_STALL,
    PHASE_PULL,
    PHASE_DONE,
    PHASE_RESTING,
]


@dataclass(frozen=True)
class Sample:
    t: float  # monotonic seconds
    sensors: tuple[float, ...]  # sensor 1 (tip) .. 5, degC
    air: float  # handle sensor, degC

    @property
    def core(self) -> float:
        return min(self.sensors)


@dataclass(frozen=True)
class Estimate:
    phase: str
    rest_peak: float | None = None  # degC
    finish_hours: float | None = None  # until the core reaches the target
    pull_hours: float | None = None  # until the rest peak reaches the target
    k_core: float | None = None  # 1/h
    k_peak: float | None = None  # 1/h, best this cook
    air: float | None = None  # degC, projected
    in_meat: int | None = None  # how many sensors count as in the meat
    last_rest: dict[str, float] | None = None  # the latest rest, measured


@dataclass
class _Rest:
    core: float  # at the pull
    mean: float  # of the in-meat sensors at the pull
    peak: float  # highest core since

    def summary(self) -> dict[str, float] | None:
        predicted = self.mean - self.core
        actual = self.peak - self.core
        result = {
            "pulled_core": round(self.core, 1),
            "peak_core": round(self.peak, 1),
            "predicted_rise": round(predicted, 2),
            "actual_rise": round(actual, 2),
        }
        if predicted >= 0.5:
            result["measured_gain"] = round(actual / predicted, 2)
        return result


def _k(samples: list[Sample], value) -> float | None:
    """Newton k (1/h) of value(sample) over the samples, by the integral form."""
    heat = 0.0
    for a, b in zip(samples, samples[1:]):
        gap_a, gap_b = a.air - value(a), b.air - value(b)
        heat += (gap_a + gap_b) / 2 * (b.t - a.t) / 3600
    if heat <= 0:
        return None
    k = (value(samples[-1]) - value(samples[0])) / heat
    return k if k > 0 else None


def _hours_to(start: float, air: float, k: float, target: float) -> float | None:
    """Hours for a point at start, heating towards air with k, to reach target."""
    if start >= target:
        return 0.0
    if air <= target:
        return None
    return math.log((air - start) / (air - target)) / k


class CookEstimator:
    """Keeps a short history of readings and turns it into estimates."""

    def __init__(self) -> None:
        self._samples: deque[Sample] = deque()
        self._k_peak = 0.0
        # (t, core, mean of the in-meat sensors) at each cooking estimate, last AIR_WINDOW
        self._cooking: deque[tuple[float, float, float]] = deque()
        self._rest: _Rest | None = None
        self._resting = False

    def reset(self) -> None:
        """Forget the cook; the last measured rest stays."""
        self._samples.clear()
        self._k_peak = 0.0
        self._cooking.clear()
        self._resting = False

    def add(self, t: float, sensors: tuple[float, ...], air: float) -> bool:
        """Record a reading; False if it came too soon after the last kept one."""
        sample = Sample(t, tuple(sensors), air)
        if self._samples:
            last = self._samples[-1]
            if t - last.t < SAMPLE_EVERY:
                return False
            if last.core - sample.core > RESET_DROP:
                self.reset()  # moved into new (colder) meat
        self._samples.append(sample)
        while self._samples and t - self._samples[0].t > FIT_WINDOW:
            self._samples.popleft()
        return True

    def estimate(self, target: float | None, rest_gain: float = 1.0) -> Estimate | None:
        """Estimates for a target core temperature (degC); None without readings."""
        if not self._samples:
            return None
        now = self._samples[-1]
        core = now.core
        recent = [s for s in self._samples if now.t - s.t <= AIR_WINDOW]
        air = sum(s.air for s in recent) / len(recent)

        last_rest = self._rest.summary() if self._rest else None
        # Out of the heat is judged on the latest handle reading, not the
        # average: the pull must be caught before the meat starts evening out.
        if now.air < COOKING_AIR and core < RESTING_CORE:
            self._cooking.clear()
            self._resting = False
            return Estimate(PHASE_IDLE, air=air, last_rest=last_rest)
        if now.air - core < REST_GAP or now.air < COOKING_AIR:
            if not self._resting and self._cooking:
                # The pull: the widest spread just before the handle cooled.
                _, pulled_core, pulled_mean = max(
                    self._cooking, key=lambda c: c[2] - c[1]
                )
                self._rest = _Rest(pulled_core, pulled_mean, peak=pulled_core)
            self._resting = True
            if self._rest is not None:
                self._rest.peak = max(self._rest.peak, core)
                last_rest = self._rest.summary()
            return Estimate(PHASE_RESTING, air=air, last_rest=last_rest)
        self._resting = False

        # Which sensors are in the meat: judged on the latest reading, then
        # applied to the whole window so the mean does not jump.
        inside = [
            i for i, v in enumerate(now.sensors) if v <= now.air - OUTSIDE_MARGIN
        ] or [now.sensors.index(core)]

        def mean(s: Sample) -> float:
            return sum(s.sensors[i] for i in inside) / len(inside)

        rest_peak = core + rest_gain * (mean(now) - core)
        self._cooking.append((now.t, core, mean(now)))
        while now.t - self._cooking[0][0] > AIR_WINDOW:
            self._cooking.popleft()
        samples = list(self._samples)
        span = now.t - samples[0].t
        k_core = _k(samples, lambda s: s.core) if span >= MIN_SPAN else None
        k_mean = _k(samples, mean) if span >= MIN_SPAN else None
        if k_core is not None and core >= K_PEAK_FROM:
            self._k_peak = max(self._k_peak, k_core)
        k_peak = self._k_peak or None
        base = {
            "rest_peak": rest_peak,
            "k_core": k_core,
            "k_peak": k_peak,
            "air": air,
            "in_meat": len(inside),
            "last_rest": last_rest,
        }

        if target is not None and core >= target:
            return Estimate(PHASE_DONE, **base)
        if target is not None and rest_peak >= target:
            return Estimate(PHASE_PULL, pull_hours=0.0, **base)
        if span < MIN_SPAN:
            return Estimate(PHASE_WARMING_UP, **base)
        if (
            STALL_LOW <= core <= STALL_HIGH
            and k_peak is not None
            and (k_core is None or k_core < STALL_FRACTION * k_peak)
        ):
            # When a stall ends can't be foreseen: no times rather than wild ones.
            return Estimate(PHASE_STALL, **base)
        if target is None or k_core is None or air < target + MIN_AIR_MARGIN:
            return Estimate(PHASE_HEATING, **base)

        finish = _hours_to(core, air, k_core, target)
        pull = self._pull_hours(core, mean(now), air, k_core, k_mean or k_core, target, rest_gain)
        return Estimate(
            PHASE_HEATING,
            finish_hours=finish if finish is not None and finish <= MAX_HOURS else None,
            pull_hours=pull,
            **base,
        )

    @staticmethod
    def _pull_hours(
        core: float,
        mean: float,
        air: float,
        k_core: float,
        k_mean: float,
        target: float,
        gain: float,
    ) -> float | None:
        """Hours until core + gain * (mean - core) reaches the target, by bisection."""

        def peak(h: float) -> float:
            c = air - (air - core) * math.exp(-k_core * h)
            m = air - (air - mean) * math.exp(-k_mean * h)
            return c + gain * (m - c)

        if peak(MAX_HOURS) < target:
            return None
        lo, hi = 0.0, MAX_HOURS
        for _ in range(40):
            mid = (lo + hi) / 2
            if peak(mid) >= target:
                hi = mid
            else:
                lo = mid
        return hi
