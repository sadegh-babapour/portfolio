"""ESP (electric submersible pump) sizing for /engineering/esp, in field units.

A teaching model, not a design tool. It follows the usual hand method:

1. Fluid: oil specific gravity from API, mixed with brine by water cut; gradient = 0.433 × SG psi/ft.
2. Total dynamic head (TDH, ft) = net lift (the producing fluid level, measured from surface)
   + tubing friction (Hazen-Williams, C = 120) + wellhead pressure as head.
3. A generic pump stage curve gives the head per stage at the target rate; stages = TDH ÷ that.
4. Hydraulic hp = rate × TDH × SG × 7.36e-6; brake hp = hydraulic ÷ stage efficiency; the motor is
   the next standard size with a 15% margin.
5. Rotation check, at start-up (fluid at its static level): a pump turning backwards still lifts, at
   roughly a third of its head. The run with the higher shut-in pressure (valve closed) and the higher
   flow is the right one; amps are close either way, so they settle nothing alone.

The pump series below are generic shapes, not any maker's catalogue.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

PSI_PER_FT_WATER = 0.433
BRINE_SG = 1.03
HAZEN_WILLIAMS_C = 120
GPM_PER_BPD = 42 / 1440
HYDRAULIC_HP_FACTOR = 7.36e-6  # hp per (bbl/d × ft × SG)
MOTOR_MARGIN = 1.15
MOTOR_SIZES_HP = (15, 20, 30, 40, 50, 60, 75, 100, 125, 150, 200, 250, 300, 400, 500)
REVERSE_HEAD_SHARE = 0.35  # head of a pump turning backwards, as a share of forward head
REVERSE_AMPS_SHARE = 0.9
MIN_INTAKE_PSI = 150  # below this, free gas and pump-off become likely
MAX_STAGES = 450

# Tubing: nominal OD (in) -> inside diameter (in).
TUBING = {"2.375": ("2 3/8 in", 1.995), "2.875": ("2 7/8 in", 2.441), "3.5": ("3 1/2 in", 2.992)}


@dataclass(frozen=True)
class PumpSeries:
    name: str
    bep: float        # best-efficiency rate, bbl/d
    low: float        # recommended range, bbl/d
    high: float
    shutoff_head: float  # ft per stage at zero flow
    best_efficiency: float

    @property
    def max_rate(self) -> float:
        return 1.7 * self.bep

    def head(self, rate: float) -> float:
        """Head per stage (ft) at a rate (bbl/d): a parabola from shut-off to zero at max rate."""
        return max(0.0, self.shutoff_head * (1 - (rate / self.max_rate) ** 2))

    def efficiency(self, rate: float) -> float:
        x = rate / self.bep
        return max(0.05, self.best_efficiency * x * (2 - x))


PUMPS = (
    PumpSeries("Generic small (400–1,000 bbl/d)", 650, 400, 1000, 32, 0.60),
    PumpSeries("Generic medium (900–2,200 bbl/d)", 1500, 900, 2200, 38, 0.66),
    PumpSeries("Generic large (2,000–4,500 bbl/d)", 3200, 2000, 4500, 48, 0.71),
)


@dataclass(frozen=True)
class Well:
    perf_depth: float = 7000      # ft, top of perforations
    pump_depth: float = 6500      # ft, pump setting depth
    fluid_level: float = 4500     # ft from surface, while producing
    static_level: float = 1500    # ft from surface, shut in (where it stands at start-up)
    rate: float = 1200            # bbl/d of total fluid
    water_cut: float = 70         # %
    api: float = 32
    tubing: str = "2.875"
    wellhead_psi: float = 150


@dataclass(frozen=True)
class Run:
    """One start-up test: what the gauges read with the motor turning one way."""
    rotation: str          # "forward" or "reverse"
    shut_in_psi: float     # surface pressure against a closed valve
    flow: float            # bbl/d with the valve open
    amps: float


@dataclass(frozen=True)
class Sizing:
    well: Well
    sg: float
    gradient: float
    intake_psi: float
    net_lift: float
    friction: float
    wellhead_head: float
    tdh: float
    pump: PumpSeries
    head_per_stage: float
    stages: int
    efficiency: float
    hydraulic_hp: float
    brake_hp: float
    motor_hp: int
    amps: float
    voltage: int
    forward: Run
    reverse: Run
    warnings: list[str] = field(default_factory=list)


def oil_sg(api: float) -> float:
    return 141.5 / (131.5 + api)


def friction_ft(rate: float, tubing_id: float, length: float) -> float:
    """Hazen-Williams friction loss (ft of fluid) over a length (ft) of tubing."""
    gpm = rate * GPM_PER_BPD
    per_1000 = 2.083 * (100 / HAZEN_WILLIAMS_C) ** 1.85 * gpm ** 1.85 / tubing_id ** 4.8655
    return per_1000 * length / 1000


def choose_pump(rate: float) -> PumpSeries:
    """The series whose range holds the rate, nearest its best-efficiency point; else the nearest."""
    inside = [p for p in PUMPS if p.low <= rate <= p.high]
    pool = inside or PUMPS
    return min(pool, key=lambda p: abs(math.log(rate / p.bep)))


def flow_at(stages: int, pump: PumpSeries, well: Well, gradient: float, share: float, level: float) -> float:
    """Rate (bbl/d) where the pump's head (× share, for reverse) meets the system's head, with the
    fluid standing `level` ft below surface."""
    tubing_id = TUBING[well.tubing][1]

    def surplus(q: float) -> float:
        system = level + friction_ft(q, tubing_id, well.pump_depth) + well.wellhead_psi / gradient
        return share * stages * pump.head(q) - system

    if surplus(0.0) <= 0:
        return 0.0
    low, high = 0.0, pump.max_rate
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if surplus(mid) > 0 else (low, mid)
    return low


# Wells the model can't size, as fixed sentences: the page shows these, never an exception's text.
PROBLEMS = {
    "tubing": "Unknown tubing size.",
    "dry": "The fluid level must be above the pump, or the pump runs dry. Set the pump deeper or the fluid level shallower.",
    "static": "The static level (shut in) must be at or above the producing level: a well draws down when it produces.",
    "rate": "The rate is beyond what the pump can move at any head.",
}


def problem(well: Well) -> str | None:
    """The PROBLEMS key for a well that can't be sized, or None."""
    if well.tubing not in TUBING:
        return "tubing"
    if well.fluid_level >= well.pump_depth:
        return "dry"
    if well.static_level > well.fluid_level:
        return "static"
    if choose_pump(well.rate).head(well.rate) <= 0:
        return "rate"
    return None


def size(well: Well) -> Sizing:
    """The sizing; raises ValueError (with a PROBLEMS sentence) for a well problem() refuses."""
    key = problem(well)
    if key:
        raise ValueError(PROBLEMS[key])
    wc = well.water_cut / 100
    sg = wc * BRINE_SG + (1 - wc) * oil_sg(well.api)
    gradient = PSI_PER_FT_WATER * sg
    tubing_id = TUBING[well.tubing][1]
    net_lift = well.fluid_level
    friction = friction_ft(well.rate, tubing_id, well.pump_depth)
    wellhead_head = well.wellhead_psi / gradient
    tdh = net_lift + friction + wellhead_head
    pump = choose_pump(well.rate)
    warnings = []
    if not pump.low <= well.rate <= pump.high:
        warnings.append(f"{well.rate:,.0f} bbl/d is outside every generic pump's range "
                        f"({PUMPS[0].low:,.0f}–{PUMPS[-1].high:,.0f}); the nearest is used and will wear fast "
                        "(downthrust below the range, upthrust above it).")
    head_per_stage = pump.head(well.rate)
    stages = math.ceil(tdh / head_per_stage)
    if stages > MAX_STAGES:
        warnings.append(f"{stages} stages is more than one string usually holds ({MAX_STAGES}); "
                        "in practice: a bigger pump series, or a lower rate.")
    efficiency = pump.efficiency(well.rate)
    hydraulic_hp = well.rate * tdh * sg * HYDRAULIC_HP_FACTOR
    brake_hp = hydraulic_hp / efficiency
    motor_hp = next((s for s in MOTOR_SIZES_HP if s >= brake_hp * MOTOR_MARGIN), MOTOR_SIZES_HP[-1])
    if brake_hp * MOTOR_MARGIN > MOTOR_SIZES_HP[-1]:
        warnings.append(f"{brake_hp:,.0f} hp is beyond the largest motor here ({MOTOR_SIZES_HP[-1]} hp): "
                        "tandem motors, or a lower rate.")
    voltage = 1000 if motor_hp <= 100 else 2300
    # Running current from brake hp: 3-phase, power factor 0.85, motor efficiency 0.88.
    amps = brake_hp * 745.7 / (math.sqrt(3) * voltage * 0.85 * 0.88)
    intake_psi = (well.pump_depth - well.fluid_level) * gradient
    if intake_psi < MIN_INTAKE_PSI:
        warnings.append(f"Pump intake pressure is {intake_psi:,.0f} psi, under {MIN_INTAKE_PSI}: free gas and "
                        "pump-off are likely. Set the pump deeper below the fluid level.")
    if well.pump_depth > well.perf_depth:
        warnings.append("The motor sits below the perforations, so no produced fluid flows past it to cool it. "
                        "In practice: a shroud, or set the pump above the perforations.")

    def test(rotation: str, share: float, amps_share: float) -> Run:
        level = well.static_level  # the start-up checks run before the well draws down
        shut_in = max(0.0, (share * stages * pump.shutoff_head - level) * gradient)
        return Run(rotation, shut_in, flow_at(stages, pump, well, gradient, share, level), amps * amps_share)

    forward = test("forward", 1.0, 1.0)
    reverse = test("reverse", REVERSE_HEAD_SHARE, REVERSE_AMPS_SHARE)
    return Sizing(well, sg, gradient, intake_psi, net_lift, friction, wellhead_head, tdh, pump,
                  head_per_stage, stages, efficiency, hydraulic_hp, brake_hp, motor_hp, amps, voltage,
                  forward, reverse, warnings)


# --- running at other speeds (the drive's frequency) ----------------------------------------------
# A variable-speed drive changes the motor's frequency. The pump laws (affinity laws) scale the
# stage curve: rate ∝ Hz, head ∝ Hz², power ∝ Hz³; efficiency moves with the curve. The well's
# inflow is a straight line through the two levels given: the static level at no flow and the
# producing level at the design rate (a constant productivity index). Where the scaled pump curve
# meets the system curve (inflow level + friction + wellhead head) is where the well settles.

DESIGN_HZ = 60
HZ_STEPS = (40, 45, 50, 55, 60, 65, 70)


@dataclass(frozen=True)
class Point:
    hz: int
    rate: float          # bbl/d
    level: float         # producing fluid level, ft from surface
    intake_psi: float
    tdh: float           # ft
    brake_hp: float
    motor_load: float    # share of the motor's rating at this frequency
    amps: float
    warnings: list[str] = field(default_factory=list)


def level_at(well: Well, rate: float) -> float:
    """Fluid level (ft from surface) at a rate, on the straight inflow line through both levels."""
    return well.static_level + (well.fluid_level - well.static_level) * rate / well.rate


def operating_point(s: Sizing, hz: int) -> Point:
    w, pump = s.well, s.pump
    ratio = hz / DESIGN_HZ
    tubing_id = TUBING[w.tubing][1]

    def pump_head(q: float) -> float:
        return s.stages * ratio ** 2 * pump.head(q / ratio)

    def system_head(q: float) -> float:
        return level_at(w, q) + friction_ft(q, tubing_id, w.pump_depth) + w.wellhead_psi / s.gradient

    # The fluid can't be drawn below the intake: that rate is the most the well can give.
    drawdown = w.fluid_level - w.static_level
    inflow_max = w.rate * (w.pump_depth - w.static_level) / drawdown if drawdown > 0 else math.inf
    high = min(pump.max_rate * ratio, inflow_max)
    warnings = []
    if pump_head(0) <= system_head(0):
        rate = 0.0
        warnings.append(f"At {hz} Hz the pump can't lift the fluid to surface: no flow.")
    elif pump_head(high) > system_head(high):
        rate = high  # the pump could move more than the well gives: it pumps off
        warnings.append(f"At {hz} Hz the pump draws the fluid down to the intake: it pumps off and gas-locks.")
    else:
        low = 0.0
        for _ in range(60):
            mid = (low + high) / 2
            low, high = (mid, high) if pump_head(mid) > system_head(mid) else (low, mid)
        rate = low
    level = level_at(w, rate)
    intake = max(0.0, (w.pump_depth - level) * s.gradient)
    tdh = system_head(rate)
    efficiency = pump.efficiency(rate / ratio) if rate > 0 else pump.best_efficiency
    brake = rate * tdh * s.sg * HYDRAULIC_HP_FACTOR / efficiency
    rated = s.motor_hp * ratio  # a motor's rating scales with its frequency (constant volts per hertz)
    volts = s.voltage * ratio
    amps = brake * 745.7 / (math.sqrt(3) * volts * 0.85 * 0.88)
    if 0 < intake < MIN_INTAKE_PSI and not any("pumps off" in x for x in warnings):
        warnings.append(f"Intake pressure {intake:,.0f} psi at {hz} Hz: free gas and pump-off are likely.")
    if brake > rated:
        warnings.append(f"The motor is overloaded at {hz} Hz ({brake / rated:.0%} of its rating).")
    if rate > 0 and not pump.low * ratio <= rate <= pump.high * ratio:
        warnings.append(f"{rate:,.0f} bbl/d is outside the pump's range at {hz} Hz: wear from thrust.")
    return Point(hz, rate, level, intake, tdh, brake, brake / rated, amps, warnings)


def speed_table(s: Sizing) -> list[Point]:
    return [operating_point(s, hz) for hz in HZ_STEPS]
