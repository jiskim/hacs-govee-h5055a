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

Out of the heat, rest done, and the MEATER app's own numbers, from reading its
estimator (CookEstimate in the Android app 5.1.0; no code copied):

- pulled: once the cook was ready to pull, the handle air falling by a quarter
  of its gap to the core for PULL_CONFIRM means it left the heat (the app's
  rule; a door opening is shorter). The plain fallbacks still apply: air
  within REST_GAP of the core, or under COOKING_AIR. Back in the heat when the
  air climbs BACK_TO_HEAT over its lowest during the rest.
- rest done: the core has fallen REST_DONE_DROP below its rest peak for
  REST_DONE_CONFIRM.
- the app's carryover uses the core alone: the meat's lag is how long the core
  took to rise MEATER_LAG_RISE after the cook started, and the carryover is
  half of what the core rose over the last lag (MEATER_DEFAULT_CARRYOVER until
  the core has risen MEATER_MIN_RISE). Its rest lasts MEATER_REST_FACTOR times
  the time the core took to climb its last carryover. Both are reported next
  to ours, and every rest is measured against both.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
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
PULL_AIR_DROP = 0.25  # share of the air-to-core gap the handle air must lose
PULL_CONFIRM = 120.0  # s the drop must last
BACK_TO_HEAT = 20.0  # degC the air must climb over its rest low to count as back in the heat
REST_DONE_DROP = 0.5  # degC the core must fall below its rest peak
REST_DONE_CONFIRM = 120.0  # s
CORE_EVERY = 60.0  # s between entries of the long core history
CORE_HISTORY = 8 * 3600.0  # s of it kept (the lag of a big cut can be an hour)
MEATER_LAG_RISE = 3.0  # degC
MEATER_MIN_RISE = 11.0  # degC
MEATER_DEFAULT_CARRYOVER = 3.0  # degC
MEATER_REST_FACTOR = 1.9

PHASE_IDLE = "idle"
PHASE_WARMING_UP = "warming_up"  # cooking, not enough history yet
PHASE_HEATING = "heating"
PHASE_STALL = "stall"
PHASE_PULL = "ready_to_pull"  # rest peak reaches the target: pull now
PHASE_DONE = "done"  # the core itself is at the target, still in the heat
PHASE_RESTING = "resting"
PHASE_REST_DONE = "rest_done"  # the core is past its rest peak: slice
PHASES = [
    PHASE_IDLE,
    PHASE_WARMING_UP,
    PHASE_HEATING,
    PHASE_STALL,
    PHASE_PULL,
    PHASE_DONE,
    PHASE_RESTING,
    PHASE_REST_DONE,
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
    meater_rest_peak: float | None = None  # degC, the MEATER app's rule
    meater_rest_minutes: float | None = None  # the MEATER app's rest length
    last_rest: dict[str, float] | None = None  # the latest rest, measured


@dataclass(frozen=True)
class _Snapshot:
    """What both methods predicted at one cooking estimate."""

    t: float
    core: float
    core_index: int  # which sensor was the core; followed through the rest
    air: float  # handle reading
    mean: float  # of the in-meat sensors
    meater_carryover: float
    meater_rest_s: float | None


@dataclass
class _Rest:
    pulled: _Snapshot
    peak: float  # highest core since
    peak_t: float

    def summary(self) -> dict[str, float]:
        p = self.pulled
        predicted = p.mean - p.core
        actual = self.peak - p.core
        result = {
            "pulled_core": round(p.core, 1),
            "peak_core": round(self.peak, 1),
            "predicted_rise": round(predicted, 2),
            "meater_predicted_rise": round(p.meater_carryover, 2),
            "actual_rise": round(actual, 2),
            "actual_rest_minutes": round((self.peak_t - p.t) / 60, 1),
        }
        if p.meater_rest_s is not None:
            result["meater_predicted_rest_minutes"] = round(p.meater_rest_s / 60, 1)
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
    """Keeps a history of readings and turns it into estimates."""

    def __init__(self) -> None:
        self._samples: deque[Sample] = deque()
        self._core_history: deque[tuple[float, float]] = deque()
        self._rest: _Rest | None = None
        self._reset_cook()

    def _reset_cook(self) -> None:
        self._k_peak = 0.0
        self._start: tuple[float, float] | None = None  # (t, core) when the cook started
        self._lag: float | None = None  # s the core took to rise MEATER_LAG_RISE
        self._cooking: deque[_Snapshot] = deque()  # last AIR_WINDOW of cooking estimates
        self._air_ref: float | None = None  # air at the last cooking estimate
        self._was_ready = False  # last cooking phase was ready to pull or done
        self._drop_since: float | None = None
        self._resting = False
        self._rest_air_low = 0.0
        self._fall_since: float | None = None
        self._rest_done = False

    def reset(self) -> None:
        """Forget the cook; the last measured rest stays."""
        self._samples.clear()
        self._core_history.clear()
        self._reset_cook()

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

        core = sample.core
        if not self._core_history or t - self._core_history[-1][0] >= CORE_EVERY:
            self._core_history.append((t, core))
            while t - self._core_history[0][0] > CORE_HISTORY:
                self._core_history.popleft()
        if self._start is None and air >= COOKING_AIR and not self._resting:
            self._start = (t, core)
        elif (
            self._start is not None
            and self._lag is None
            and core >= self._start[1] + MEATER_LAG_RISE
        ):
            self._lag = t - self._start[0]
        return True

    def _meater_carryover(self, now: Sample) -> float:
        """The MEATER app's carryover: half the core's rise over the meat's lag."""
        core = now.core
        if self._start is None or self._lag is None or core - self._start[1] < MEATER_MIN_RISE:
            return MEATER_DEFAULT_CARRYOVER
        then = next((c for t, c in self._core_history if t >= now.t - self._lag), None)
        if then is None:
            return MEATER_DEFAULT_CARRYOVER
        return max(0.0, (core - then) / 2)

    def _meater_rest_seconds(self, now: Sample, carryover: float) -> float | None:
        """The MEATER app's rest: 1.9 x the time the core took to climb its last carryover."""
        for t, c in reversed(self._core_history):
            if c <= now.core - carryover:
                return (now.t - t) * MEATER_REST_FACTOR
        return None

    def _out_of_heat(self, now: Sample, air: float) -> bool:
        if now.air - now.core < REST_GAP or now.air < COOKING_AIR:
            return True
        if not self._was_ready or self._air_ref is None:
            self._drop_since = None
            return False
        if now.air >= now.core + (1 - PULL_AIR_DROP) * (self._air_ref - now.core):
            self._drop_since = None
            return False
        if self._drop_since is None:
            self._drop_since = now.t
        return now.t - self._drop_since >= PULL_CONFIRM

    def _resting_estimate(self, now: Sample, air: float) -> Estimate:
        rest = self._rest
        if rest is not None:
            # The sensor that was the core at the pull: as the outside cools
            # during the rest, the coldest sensor stops being the centre.
            centre = now.sensors[rest.pulled.core_index]
            if centre > rest.peak:
                rest.peak, rest.peak_t = centre, now.t
            if centre <= rest.peak - REST_DONE_DROP:
                if self._fall_since is None:
                    self._fall_since = now.t
                if now.t - self._fall_since >= REST_DONE_CONFIRM:
                    self._rest_done = True
            else:
                self._fall_since = None
        return Estimate(
            PHASE_REST_DONE if self._rest_done else PHASE_RESTING,
            air=air,
            last_rest=rest.summary() if rest else None,
        )

    def estimate(self, target: float | None, rest_gain: float = 1.0) -> Estimate | None:
        """Estimates for a target core temperature (degC); None without readings."""
        if not self._samples:
            return None
        now = self._samples[-1]
        core = now.core
        recent = [s for s in self._samples if now.t - s.t <= AIR_WINDOW]
        air = sum(s.air for s in recent) / len(recent)

        if now.air < COOKING_AIR and core < RESTING_CORE:
            last_rest = self._rest.summary() if self._rest else None
            self._reset_cook()
            self._core_history.clear()
            return Estimate(PHASE_IDLE, air=air, last_rest=last_rest)

        if self._resting:
            self._rest_air_low = min(self._rest_air_low, now.air)
            if now.air <= self._rest_air_low + BACK_TO_HEAT:
                return self._resting_estimate(now, air)
            # Back in the heat.
            self._resting = self._rest_done = False
            self._drop_since = self._fall_since = None
        elif self._out_of_heat(now, air):
            if self._cooking:
                self._rest = _Rest(
                    pulled := self._pull_snapshot(), peak=pulled.core, peak_t=pulled.t
                )
            self._resting, self._rest_air_low = True, now.air
            self._rest_done, self._fall_since = False, None
            return self._resting_estimate(now, air)

        # Which sensors are in the meat: judged on the latest reading, then
        # applied to the whole window so the mean does not jump.
        inside = [
            i for i, v in enumerate(now.sensors) if v <= now.air - OUTSIDE_MARGIN
        ] or [now.sensors.index(core)]

        def mean(s: Sample) -> float:
            return sum(s.sensors[i] for i in inside) / len(inside)

        rest_peak = core + rest_gain * (mean(now) - core)
        carryover = self._meater_carryover(now)
        meater_rest_s = self._meater_rest_seconds(now, carryover)
        self._cooking.append(
            _Snapshot(
                now.t,
                core,
                now.sensors.index(core),
                now.air,
                mean(now),
                carryover,
                meater_rest_s,
            )
        )
        while now.t - self._cooking[0].t > AIR_WINDOW:
            self._cooking.popleft()
        if self._drop_since is None:
            self._air_ref = air

        samples = list(self._samples)
        span = now.t - samples[0].t
        k_core = _k(samples, lambda s: s.core) if span >= MIN_SPAN else None
        k_mean = _k(samples, mean) if span >= MIN_SPAN else None
        if k_core is not None and core >= K_PEAK_FROM:
            self._k_peak = max(self._k_peak, k_core)
        base = {
            "rest_peak": rest_peak,
            "k_core": k_core,
            "k_peak": self._k_peak or None,
            "air": air,
            "in_meat": len(inside),
            "meater_rest_peak": core + carryover,
            "meater_rest_minutes": None if meater_rest_s is None else meater_rest_s / 60,
            "last_rest": self._rest.summary() if self._rest else None,
        }
        result = self._cooking_estimate(
            core, mean(now), air, span, k_core, k_mean, target, rest_gain, base
        )
        if self._drop_since is None:
            self._was_ready = result.phase in (PHASE_PULL, PHASE_DONE)
        elif self._was_ready and result.phase not in (PHASE_PULL, PHASE_DONE):
            # While a drop is being confirmed the cooling handle skews the
            # estimate: keep showing the readiness it was judged on.
            result = replace(result, phase=PHASE_PULL, finish_hours=None, pull_hours=0.0)
        return result

    def _pull_snapshot(self) -> _Snapshot:
        """The last cooking estimate taken before the handle air started to drop."""
        ref = self._air_ref
        if ref is not None:
            for snap in reversed(self._cooking):
                if snap.air >= snap.core + 0.9 * (ref - snap.core):
                    return snap
        return self._cooking[0]

    def _cooking_estimate(
        self,
        core: float,
        mean_now: float,
        air: float,
        span: float,
        k_core: float | None,
        k_mean: float | None,
        target: float | None,
        rest_gain: float,
        base: dict,
    ) -> Estimate:
        rest_peak = base["rest_peak"]
        k_peak = base["k_peak"]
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
        pull = self._pull_hours(core, mean_now, air, k_core, k_mean or k_core, target, rest_gain)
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
