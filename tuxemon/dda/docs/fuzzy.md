# Fuzzy inference

The first inference version estimates the player's relative performance
(dominance) in a single trainer battle. It does not estimate player skill or
change game decisions by itself; the reward policy consumes its output only
in active mode.
[event contract](./events.md#dda_analysis) for ordering and output.
Its schema and fuzzy semantics are version 1, selected by
`DDASettings.version`.

## Inputs and universes

The extractor supplies four normalized resource indicators in `[0, 1]`:
player and opponent health reserve, and player and opponent availability.
For this first model, each side's two indicators are combined with equal
weight:

`team strength = (health reserve + availability) / 2`

This keeps the rule base to two inputs while still accounting for both
resource signals. Equal weighting is a provisional modeling assumption, not
an empirically established fact. Level, battle duration, outcomes, and other
signals are excluded until their value and normalization can be justified.

Both team strength and output performance use the version-1 universe `[0, 1]`.
The overlapping membership functions are:

- `low`: `max(0, 1 - 2x)`
- `moderate`: `max(0, 1 - abs(2x - 1))`
- `high`: `max(0, 2x - 1)`

The middle term is triangular; low and high are shoulder functions. Adjacent
terms overlap on `[0.0, 0.5]` and `[0.5, 1.0]`, respectively, and their
degrees sum to 1 throughout the universe.

Output terms use sharper functions in the defuzzification step only, so the
centroid can reach the ends of the performance scale:

- `low`: `clamp((0.4 - x) / 0.2, 0, 1)`
- `moderate`: `max(0, 1 - abs(x - 0.5) / 0.2)`
- `high`: `clamp((x - 0.6) / 0.2, 0, 1)`

With the sharper output terms, replaying the recorded trainer battles gives
performance values spanning about 0.17–0.73 instead of 0.18–0.63.

## Inference and output

`MamdaniFuzzyMachine` applies the configured rules with minimum for
antecedent conjunction and implication, and maximum to aggregate output
terms. It defuzzifies the aggregated low/moderate/high performance memberships
using a sampled centroid, including both endpoints of the output universe.
The number of intervals is campaign-configurable as `fuzzy.centroid_steps`
(10–10,000); the game mod currently uses 100.

Low performance means the player is relatively weak; high performance means
the player dominates the opponent. When both sides have similar resource
strength, the configured rule base produces moderate performance. The active
campaign rule base must define each of the nine low/moderate/high team-strength
combinations exactly once. Configuration validation rejects missing or
duplicated combinations.

The reward policy maps performance `p` in `[0, 1]` to a score
`clamp(2p - 1, -1, 1)`; a score above zero (dominance) lowers future rewards.
Only the crisp output is used, so the mapping is linear around the neutral
value 0.5.

`FuzzyResult` includes input and team-strength membership degrees, output-term
activation degrees, activated rule names, and the crisp performance. Missing,
invalid, or out-of-range indicators, and an evaluation with no activated
rules, produce `performance=None` and an explicit `unavailable_reason`; callers
must not interpret that result as a difficulty adjustment.

## Dependency and calibration status

The project environment does not have `scikit-fuzzy` installed, and the
project does not declare it as a dependency. The current implementation keeps
the required min/max Mamdani operations and sampled centroid local, avoiding a
new runtime dependency. Unit tests cover the specified membership boundaries,
overlap, rule coverage, deterministic output, finite bounds, unavailable
inputs, and expected performance trends. A direct compatibility comparison
against an external fuzzy library has not been run.

The equal weighting, membership breakpoints, and rule outputs remain initial
parameters. The rule outputs were reframed from the earlier relative-pressure
semantics by inverting the low and high outputs; this is a modeling choice that
has not been validated against observed battles, so it must not be treated as
validated by the controlled unit scenarios alone.
