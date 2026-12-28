# Dynamic Difficulty Adjustment (DDA)

Dynamic Difficulty Adjustment (DDA) estimates how strongly the player dominates
a trainer battle and, in `active` mode, uses recent results to scale experience
and money rewards for the **next** battle. The estimate comes from a Mamdani
fuzzy inference system over normalized combat indicators. The loop follows
MAPE-K:

| MAPE-K phase | Component | Role |
| --- | --- | --- |
| Monitor | `telemetry.py`, `indicators.py` | Record battle events and compute health/availability |
| Analyze | `fuzzy.py`, `player_model.py` | Infer performance in `[0, 1]` |
| Plan | `policy.py` | Turn recent scores into reward multipliers |
| Knowledge | `knowledge.py`, `mods/tuxemon/dda.yaml` | Validated settings and bounded history |
| Execute | `combat/reward_system.py` | Apply multipliers at award time |
| Orchestration | `controller.py`, `states/combat_state.py` | One controller per eligible battle |

Scope: only single trainer battles are observed. DDA does not change combat
rules, damage formulas, capture rules, trainer AI, or the inventory.

## Status

| Area | Status |
| --- | --- |
| Telemetry (JSONL events, versioned contract) | Implemented |
| Combat indicators (health reserve, availability) | Implemented |
| Fuzzy inference, version 1 | Implemented; validation against outcomes pending |
| Observation mode (`dda_analysis` events) | Implemented; manual validation in a real battle pending |
| Reward adaptation (experience and money) | Implemented; active mode |
| Cross-battle reward history saved in the game (`dda_reward_state`) | Implemented |
| Minimum interval between adjustments (in battles) | Pending |
| Resistance (armour/dodge) modifiers | Planned; the block is commented out in `dda.yaml` |
| Item rewards | Planned |

## Features

- **Per-campaign switch.** `mods/<slug>/dda.yaml` enables DDA for a campaign.
  A missing or invalid file disables it. The choice is stored in the
  `dda_enabled` game variable when a new game starts, so saves keep it.
- **Three modes.** `disabled` does nothing. `observation` analyzes every
  eligible battle and emits `dda_analysis` events without changing rewards.
  `active` also applies reward multipliers.
- **Validated configuration.** Pydantic models reject unknown keys, inverted
  bounds, duplicate or missing fuzzy rule combinations, and bounds that do not
  include `1.0`. An invalid file falls back to disabled DDA with a warning.
- **Telemetry.** Battle start, actions, switches, monster snapshots, reward
  adjustments, and battle end are recorded in memory. The events follow the
  [event contract](./docs/events.md). Export to JSONL is off by default and
  is enabled with `gameplay.dda_telemetry_export: true`.
- **Robust indicators.** Monsters are identified by instance ID, not by
  species or list position. Invalid data, roster changes, ownership changes,
  and empty teams produce an explicit "unavailable" reason instead of a
  misleading value. Reward-induced HP and level changes are excluded because
  indicators are frozen at the first `before_rewards` snapshot.
- **Explainable inference.** Each analysis records the input memberships,
  activated rules, output activations, and the crisp performance.
- **Bounded rewards.** Multipliers stay within the configured minimum and
  maximum. The neutral value `1.0` always has no effect.
- **Save-safe state.** Multipliers and the score history are stored as JSON in
  `dda_reward_state`. Invalid or unsupported data loads as neutral
  multipliers with no history, and loaded values are clamped to the bounds.
- **Background export.** Finished battles are written off the game loop. A
  failed write is retried once. Failures are logged and do not block combat.

## Pipeline

```text
decision snapshot (turn N)
  -> combat indicators (vs. turn-1 baseline)
  -> fuzzy inference -> performance p in [0, 1]     (kept for the battle)
battle ends (win or loss only)
  -> score s = clamp(2p - 1, -1, 1)
  -> reward policy over the last `window` scores
  -> new experience and money multipliers           (used in the next battle)
```

The controller keeps the last available performance of the battle. Only
completed wins and losses update the history. Draws, escapes, aborted battles,
and battles without a valid final snapshot are ignored.

## Formulas

### 1. Combat indicators

Each team's baseline is taken at the first decision of turn 1. Only monsters
not fainted at that point are members. For a team, with observed HP `hp_i`,
maximum HP `max_i`, and fainted state `f_i` for each member `i`:

```text
health reserve = sum(hp_i) / sum(max_i)          in [0, 1]
availability   = count(not f_i) / count(members)  in [0, 1]
```

Members that faint stay in both denominators. Members already fainted at the
baseline are excluded even if revived. A team with no initially available
monsters yields no indicator.

### 2. Fuzzy inputs and team strength

Each side's strength combines its two indicators with equal weight:

$$
s_{\text{player}} = \frac{h_{\text{player}} + a_{\text{player}}}{2}, \qquad
s_{\text{opponent}} = \frac{h_{\text{opponent}} + a_{\text{opponent}}}{2}
$$

where $h$ is the health reserve and $a$ is the availability of each side.

This equal weighting is a provisional assumption. It has not been validated.

### 3. Membership functions

For an input `x` in `[0, 1]`, the input terms are:

$$
\mu_{\text{low}}(x) = \max(0,\; 1 - 2x)
$$

$$
\mu_{\text{moderate}}(x) = \max(0,\; 1 - |2x - 1|)
$$

$$
\mu_{\text{high}}(x) = \max(0,\; 2x - 1)
$$

The output terms are sharper, so the centroid can reach the ends of the scale:

$$
\mu^{\text{out}}_{\text{low}}(x) = \min\!\left(1,\; \max\!\left(0,\; \frac{0.4 - x}{0.2}\right)\right)
$$

$$
\mu^{\text{out}}_{\text{moderate}}(x) = \max\!\left(0,\; 1 - \frac{|x - 0.5|}{0.2}\right)
$$

$$
\mu^{\text{out}}_{\text{high}}(x) = \min\!\left(1,\; \max\!\left(0,\; \frac{x - 0.6}{0.2}\right)\right)
$$

### 4. Rule base (`mods/tuxemon/dda.yaml`)

The nine combinations of player and opponent strength terms each appear
exactly once. The output is inverted relative to the earlier "pressure"
formulation, so a strong player produces a high performance value.

| Player strength | Opponent strength | Performance |
| --- | --- | --- |
| low | low | moderate |
| low | moderate | low |
| low | high | low |
| moderate | low | high |
| moderate | moderate | moderate |
| moderate | high | low |
| high | low | high |
| high | moderate | high |
| high | high | moderate |

### 5. Mamdani inference and defuzzification

For each rule $r$ with player term $A_r$, opponent term $B_r$, and output term
$C_r$, the firing strength is the minimum of its antecedents (fuzzy AND):

$$
w_r = \min\big(\mu_{A_r}(s_{\text{player}}),\; \mu_{B_r}(s_{\text{opponent}})\big)
$$

The activation of each output term $C$ is the maximum over the rules that
produce it:

$$
\alpha_C = \max_{r \,:\, C_r = C} w_r
$$

Each output set is clipped at its activation (min implication), and the clipped
sets are combined with maximum (aggregation):

$$
\mu(x) = \max_{C \in \{\text{low},\,\text{moderate},\,\text{high}\}} \min\big(\alpha_C,\; \mu^{\text{out}}_C(x)\big)
$$

The crisp performance is the sampled centroid with $N = $ `centroid_steps`
(100 in the mod) and sample points $x_i = i / N$ for $i = 0, \dots, N$:

$$
p = \frac{\sum_{i=0}^{N} x_i \, \mu(x_i)}{\sum_{i=0}^{N} \mu(x_i)}
$$

If no rule fires, or $\sum_{i=0}^{N} \mu(x_i) = 0$, the result is unavailable
and no adjustment is made.

### 6. Performance to score

```text
s = clamp(2p - 1, -1, 1)
```

A score above zero means dominance. A score below zero means the player is
struggling. Zero is neutral.

### 7. Reward policy

The policy keeps the last `W = window` scores. For a reward with multiplier
`m` and bounds `[m_min, m_max]`:

```text
mean     = average(last W scores)
if count < min_battles:             no change
if |mean| <= deadband:              no change
excess   = mean - deadband          if mean > 0
         = mean + deadband          otherwise
desired  = clamp(1 - gain * excess, m_min, m_max)
step     = clamp(step_fraction * (desired - m), -max_step, +max_step)
m_new    = round(clamp(m + step, m_min, m_max), 4)
```

Experience and money are computed separately with their own bounds. A
dominant player (positive mean) pushes rewards down toward the minimum. A
struggling player (negative mean) pushes them up toward the maximum.

**Worked example** (mod values, `gain = 2.0`, `deadband = 0.05`,
`step_fraction = 0.2`, `max_step = 0.25`). Suppose the last five scores are
all `0.5` and the current multipliers are `1.0`:

```text
mean = 0.5, excess = 0.45
experience: desired = clamp(1 - 0.9, 0.3, 1.2) = 0.3
            step    = clamp(0.2 * (0.3 - 1.0), -0.25, 0.25) = -0.14
            new     = 0.86
money:      desired = clamp(0.1, 0.5, 1.2) = 0.5
            step    = clamp(0.2 * (0.5 - 1.0), -0.25, 0.25) = -0.10
            new     = 0.90
```

### 8. Applying the multipliers

Each reward is scaled separately (`scale_reward` in
`combat/reward_system.py`):

```text
final = value                              if value <= 0 or m == 1.0
final = max(1, round(value * m))           otherwise
```

- **Experience** is scaled per award: participant, non-participant, and holder
  shares.
- **Money** is scaled once, for the trainer prize (`purse`).

Each scaled value emits a `dda_applied` event with `base`, `multiplier`, and
`final`.

## Configuration

The current values in [`mods/tuxemon/dda.yaml`](../../mods/tuxemon/dda.yaml):

| Key | Value | Meaning |
| --- | --- | --- |
| `mode` | `active` | Apply reward multipliers |
| `rewards.experience` | `[0.3, 1.2]` | Experience multiplier bounds |
| `rewards.money` | `[0.5, 1.2]` | Money multiplier bounds |
| `rewards.window` | `5` | Battles kept in the score history |
| `rewards.min_battles` | `3` | Completed battles required before adjusting |
| `rewards.deadband` | `0.05` | Mean score ignored before adjusting |
| `rewards.gain` | `2.0` | Multiplier change per unit of error |
| `rewards.step_fraction` | `0.2` | Share of the distance to the target moved per battle |
| `rewards.max_step` | `0.25` | Largest change per battle |
| `fuzzy.centroid_steps` | `100` | Intervals used for defuzzification |

The schema validates these bounds: `window` is between 1 and 100,
`min_battles` cannot exceed `window`, `deadband` is in `[0, 1)`, `gain` is in
`(0, 2]`, `step_fraction` is in `(0, 1]`, `max_step` is in `(0, 0.5]`, and
each bound must include `1.0`.

## Limitations and open items

- The rule outputs, equal weighting, and membership breakpoints are initial
  parameters. They are not yet validated against observed outcomes.
- Early observation-mode runs show the right direction but small amplitude
  for losses.
- No comparison with an external fuzzy library has been performed.
- The minimum interval between adjustments (in battles) is not implemented.
- Feedback effects on runaway progression are not analyzed.
- Only trainer battles are eligible. Attribute modifiers and item rewards are
  not implemented.

See [`TODO.md`](./TODO.md) for the full roadmap and the
[fuzzy](./docs/fuzzy.md) and [indicator](./docs/indicators.md) contracts.

## Project Structure

```text
Tuxemon
├── mods
│   └── tuxemon
│       └── dda.yaml           # Campaign DDA settings: mode, rewards, fuzzy rules
└── tuxemon
    └── dda
        ├── controller.py      # Per-battle lifecycle: analysis, close, reward finish
        ├── fuzzy.py           # Mamdani inference: fuzzification, rules, centroid
        ├── indicators.py      # Health reserve and availability from snapshots
        ├── knowledge.py       # Pydantic models and loading of dda.yaml
        ├── player_model.py    # Per-battle state and bounded recent history
        ├── policy.py          # Score mapping, reward policy, save state
        ├── telemetry.py       # Event recorder and background JSONL exporter
        ├── types.py           # Enums, constants, and event data classes
        ├── TODO.md            # Implementation roadmap and open decisions
        ├── README.md          # This file
        └── docs
            ├── events.md      # Telemetry event contract
            ├── fuzzy.md       # Fuzzy inference contract
            └── indicators.md  # Indicator contract
```