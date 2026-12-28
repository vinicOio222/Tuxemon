# DDA: Implementation Roadmap

## Objective and Scope

Implement adaptive difficulty using MAPE-K and fuzzy logic in Tuxemon.
The adaptation targets rewards (experience and money, later items) and bounded
monster attribute modifiers, based on the player's recent performance. Enemy
and trainer AI are out of scope.

Start with single battles against trainers; expand only after validating the
prototype. Inference estimates the player's performance (dominance over the
opponent) from combat outcomes, not player skill directly. Its validity must be
shown against observed outcomes before any adjustment is applied.

Planned modes: disabled (no adaptation), observation (analysis without
adaptation), and active (bounded adjustments of rewards and, in a later phase,
monster attributes). Do not change combat rules, damage formulas, capture rules,
or trainer AI. Do not add or remove items from the inventory in the first
prototype.

Open decisions, to be resolved before the matching phase starts:

- Monster attribute changes: temporary (battle-local, restored at the end) or
  persistent (saved in the game). Temporary changes come first.
- Cross-battle persistence: whether performance history and adjustment state
  are stored in saves (section 4).
- Which attributes and item rewards are eligible (sections 7 and 8).

## Planned Structure

```text
tuxemon/dda/
		__init__.py
		telemetry.py
		indicators.py
		fuzzy.py
		player_model.py
		policy.py
		controller.py
		knowledge.py
		TODO.md

mods/
		dda.yaml

tests/tuxemon/
		test_telemetry.py
		test_dda_indicators.py
		test_dda_fuzzy.py
		test_dda_player_model.py
		test_dda_policy.py
		test_dda_controller.py
```

Create files as needed, reusing existing helpers and tests. This tree is the
planned structure, not a list of files already implemented.

| Module | Responsibility | MAPE-K |
| --- | --- | --- |
| telemetry.py | Observations and JSONL export | Monitor |
| indicators.py | Initial baseline and normalized signals | Monitor/Analyze |
| fuzzy.py | Membership degrees, rules, inference, and defuzzification of player performance | Analyze |
| player_model.py | Representation of the player's state and performance | Analyze |
| policy.py | Reward and attribute adjustment selection, bounds, cooldown, and stability | Plan |
| combat/reward_system.py | Applying reward multipliers at award time (Phase A); attribute modifiers later | Execute |
| controller.py | Coordination and per-battle lifecycle | Orchestration |
| knowledge.py | Validated configuration and bounded history | Knowledge |
| mods/dda.yaml | Versioned rules, bounds, and parameters | Knowledge |

Flow: observation -> indicators -> fuzzy inference -> policy -> reward application.
The controller coordinates the flow; knowledge provides configuration and
history. Indicators, fuzzy inference, and policy must not depend on graphical
interfaces.

## 1. Monitor: Consolidate Telemetry

- [x] Record battle start, actions, snapshots, and outcome with a battle ID.
- [x] Identify monsters and owners by ID, distinguishing player and opponent.
- [x] Distinguish techniques, items, and statuses in actions.
- [x] Separate decision, before_rewards, after_rewards, and final snapshots.
- [x] Test JSONL, real health properties, decisions, single finalization,
	and preservation of the state before rewards.
- [x] Inspect a real victory log with the corrected phases.
- [x] Validate real item-use log (potion, outcome `win`, no ordering or ID errors).
- [x] Validate real defeat, escape, and switching logs (forced switch in `a29b2add`).
- [x] Define a [versioned event contract](./docs/events.md) and document nullable fields.
- [x] Define actions as execution attempts; do not confuse them with hits,
	damage dealt, effective healing, or confirmed item consumption.
- [x] Record the acting trainer ID and team for item actions, independently of
	the target's owner.
- [x] Deliver observations in memory to the player model during battle,
	without waiting for JSONL export. Controller integration belongs to section 5.
- [x] Isolate stored events from mutations to the input payload and to events
	delivered to the consumer or returned to the caller.
- [x] Harden writing: preserve previous exports on failure, append without
	duplicating pending events, reject unsafe IDs, and report export errors.
- [x] Bound buffered events and recent battle history; handle interrupted
	battles and graceful shutdown without disk writes on the combat loop
	or duplicate final events. Mark incomplete JSONL exports explicitly.

Completion: a stable contract, coverage of in-scope scenarios, and telemetry
failures that do not change combat logic or prevent the battle from continuing.

## 2. Indicators: Next Step

- [x] Create CombatIndicators and an extractor with typed inputs and outputs.
- [x] Fix the initial baseline per battle and separate teams by identity,
	never by list order or species slug alone.
- [x] Define baseline membership; monsters already fainted at the start
	do not count as new defeats or available resources.
- [x] Calculate each team's health reserve: total current HP / total maximum
	HP of baseline members, retaining newly fainted members in the denominator.
- [x] Calculate availability: initially fit members still fit /
	initially fit members.
- [ ] (Deferred, not in v1) Consider level advantage later; level does not represent overall strength,
	and a normalization must be justified before including it.
- [x] Handle empty teams, zero maximum HP, missing data, unknown owners,
	duplicate IDs, and inconsistent values without NaN or misleading inference.
- [x] Distinguish decision, reward, and final phases: the combat indicators are
	frozen at the first before_rewards snapshot; after_rewards and final only
	update the phase and turn.
- [x] Separate reward-induced HP/level changes from combat changes.
	Net HP change is not equivalent to damage per action.
- [x] Define how to handle added/removed members and maximum HP changes
	during battle while preserving an interpretable baseline.
- [x] Reuse the extractor for live processing and offline JSONL replay; the
	replay test feeds JSONL through the same player model and compares results.
- [x] Test known calculations, asymmetric teams, captures, ownership changes,
	initially fainted members, rewards, and incomplete inputs.

- [ ] Add player-performance indicators (share of damage dealt by the player's
	team, HP lost by the player's team, outcome, and turns to win), each with a
	documented unit and denominator.
- [ ] Add cross-battle indicators (recent win/loss window, streaks) only after the
	persistence decision in section 4.

Completion: identical events produce identical live/offline indicators,
with documented units, denominators, and bounds. See the [indicator
contract](./docs/indicators.md). Combat indicators are frozen at the first
before_rewards snapshot, so reward effects are excluded. A standalone offline
replay tool remains future work.

## 3. Analyze: Fuzzy Inference

- [x] Choose initial signals: health reserves and availability are combined
	with equal weight into one team-strength input per side. This is a
	provisional assumption; justify and validate it before adding inputs.
- [x] Select and document Mamdani inference: minimum conjunction/implication,
	maximum aggregation, and sampled-centroid defuzzification.
- [x] Define version-1 input/output universes and overlapping low, moderate,
	and high membership functions; see the [fuzzy inference contract](./docs/fuzzy.md).
- [x] Define numeric performance in `[0, 1]` with low, moderate, and high terms.
- [x] Configure all nine team-strength term combinations. Test balanced
	healthy/weakened teams and relative player/opponent advantage.
- [x] Return an unavailable result with a reason for missing/invalid inputs
	or when no rule activates; never convert it into an adjustment.
- [x] Return membership degrees, activated rule names, output-term
	activations, and the crisp performance for explainability.
- [x] Calibrate parameters across multiple battles, not a single victory.
- [x] Test boundaries, overlaps, complete rule coverage, finite values,
	determinism, and expected trends in controlled scenarios.
- [x] Reframe the output from relative combat pressure to player performance
	(dominance): the rule outputs are inverted and the reward policy maps the
	output with `2p - 1` (see [performance mapping](./docs/fuzzy.md)).
- [ ] Re-justify the equal weighting of health and availability for performance,
	since it was adopted for the earlier pressure formulation and remains
	provisional for performance.
- [ ] Validate that the performance estimate agrees with observed outcomes
	(win/loss, damage share, turns to win) before any adjustment depends on it.
	Early observation-mode battles (after the freeze and team-size fixes) show
	the right direction but small amplitude in losses; validation is not complete.

Implementation and controlled tests for the performance version are complete
without changing the game in observation mode. The inverted rule base is an
unvalidated modeling choice, so active reward adjustment depends on the
validation items above.
The section is not empirically complete until the external-library comparison
and multi-battle calibration are performed. See the [fuzzy inference
contract](./docs/fuzzy.md) for assumptions and limitations.

## 4. Knowledge: Configuration and History

- [x] Per-campaign switch in `mods/<slug>/dda.yaml` (`version`, `enabled`;
	missing or invalid means disabled), stored in the `dda_enabled` variable.
- [x] Extend dda.yaml with modes, inputs, rules, adjustment bounds (reward
	multipliers and attribute modifier limits), intervals, and eligible trainer
	battles.
- [x] Separate immutable configuration from battle state and recent history.
- [x] Bound the history window and define resets between battles/sessions.
- [x] Record the configuration version used in each experiment.
- [x] Reject invalid rules/references and use disabled or observation mode
	on failure, with clear diagnostics.
- [x] Test incomplete YAML, inverted bounds, unknown versions, and isolation
	between two battles.
- [x] Decide whether performance history and adjustment state must persist in
	saves. Rewards are persisted (`dda_reward_state`). Attribute-profile
	persistence remains open and must be decided before cross-battle attribute
	adjustment is enabled. Do not change the save format without a requirement
	and compatibility tests for old saves.

## 5. Controller: Observation Mode

- [x] Create one controller per eligible battle, owned by the combat state.
- [x] Run at the selected decision point, once per turn, before trainer
	decisions; document execution order relative to effects and menus.
- [x] Emit dda_analysis with indicators, membership degrees, rules, output,
	mode, and configuration version, without applying adjustments.
- [x] Close battle-local state at the end and prevent duplicate analyses.
- [x] Define local failure behavior: log the error and retain the original AI,
	without hiding combat errors unrelated to DDA.
- [x] Test observation without mutations, repeated turns, closure, missing
	data, and indicator equivalence during replay.
- [ ] Manually validate observation in a real single trainer battle, including
	loading a save, and inspect its exported `dda_analysis` events.

## 6. Plan: Stable Reward and Attribute Policy

- [ ] Define AdjustmentProfile: reward multipliers (experience and money; items
	in a later phase) and bounded monster attribute modifiers. The neutral profile
	must reproduce the original game exactly.
- [ ] Define a target performance range. Make rewards harder when the player
	dominates over sustained battles, and easier when the player struggles. Do not
	treat every victory as a reason to reduce rewards.
- [x] Use the recent-battle history window (section 4) and require a minimum
	number of completed battles before any adjustment.
- [ ] Apply hysteresis, a minimum interval measured in battles (not turns),
	per-step limits, and absolute bounds. Implemented: deadband, per-step limit,
	and bounds. Pending: the minimum interval in battles.
- [ ] Smooth signals/history only when necessary and justified.
- [x] Compute plans only from completed battles. Apply them to the next battle,
	never mid-battle and never retroactively to rewards already awarded.
- [x] Do not adapt with insufficient evidence, for excluded trainers, or when the
	save has no valid history.
- [ ] Account for the feedback loop: higher rewards or stronger monsters change
	the player's future performance. Check for runaway progression.
- [ ] Emit dda_plan with justification and previous/proposed profiles.
- [ ] Test oscillation, saturation, cooldown, no-adjustment cases, and rejection of
	values outside the configured bounds.

## 7. Execute: Reward and Attribute Adapters

Phase A, rewards (first active phase):

- [x] Apply the experience and money multipliers at award time in the existing
	reward path (RewardSystem and RewardCalculator), using the battle-local
	multipliers. Keep the original values in disabled and observation modes.
- [x] Emit dda_applied with the base value, multiplier, and final value of each
	award. Each award emits one event with kind, recipient, base, multiplier,
	and final.
- [x] Do not modify the reward data loaded from mod YAML; compute values per battle.
- [x] Persist cross-battle reward history in the save (game variable
	`dda_reward_state`) and update it only at battle end.
- [ ] Decide on item rewards (extra drops or bonus items) only after the
	experience and money phase. They change the inventory and need their own tests.

Phase B, monster resistance attributes (after the attribute-state persistence
decision in section 4):

- [ ] Gate implementation on Phase A reward behavior being tested, and decide
	whether the attribute adjustment profile/history is saved across sessions.
	Keep battle-local application temporary either way; do not persist modified
	Monster stats.
- [ ] Define the eligible defenses and their mapping before configuring them:
	`armour` protects `melee` and `reach` techniques; `dodge` protects `touch`
	and `ranged` techniques (`mods/range_map.yaml`). Leave `reliable`/`resist`
	out of scope unless separately justified.
- [ ] Define an attribute adjustment profile separate from reward multipliers.
	Specify bounds, neutral value (`1.0`), per-battle step and minimum adjustment
	interval; neutral settings must preserve the exact unmodified values.
- [ ] Reuse completed-battle performance history and the policy's evidence
	requirements. Increase player-team resistance only after sustained heavy
	struggle, and trainer-team resistance only after sustained player dominance;
	neutral or insufficient evidence must leave both teams unchanged.
- [ ] Define whether armour and dodge adjust independently or together, and
	justify their starting bounds/step using controlled combat outcomes rather
	than arbitrary values. Do not expand to other Monster attributes in this phase.
- [ ] Apply modifiers only to eligible monsters at battle start, through a
	battle-local layer over computed properties (`armour` and `dodge`), not by
	writing base stats, species data, saves, or shared cached objects. Keep the
	values fixed for the rest of that battle and discard the layer at its end.
- [ ] Bound each effective value and its per-battle change; validate malformed
	or inverted configuration and fall back to no attribute adjustment with a
	clear diagnostic.
- [ ] Emit `dda_applied` details sufficient to explain each change: battle and
	monster identity, team, attribute, base/effective value, adjustment, and
	policy reason/configuration version.
- [ ] Test disabled/observation equivalence, both adjustment directions,
	neutral and insufficient-evidence behavior, bounds/step/interval, exact
	restoration after battle, save compatibility for the chosen profile-state
	design, and no leakage across monsters or battles.
- [ ] Validate the first active resistance configuration in controlled trainer
	battles against the unchanged baseline; measure damage and battle outcomes
	before considering additional attributes.

## 8. Integration, Fixes, and Evaluation

- [ ] Validate the complete cycle in disabled, observation, and active modes.
- [ ] Cover victory, defeat, escape, items, switches, statuses, pending actions,
	intermediate rewards, and loading a save followed by a battle.
- [ ] Check for battle-environment regressions when loading saves; map events
	must define the correct environment without an arbitrary generic fallback.
- [ ] Keep reproductions and tests for each discovered bug; distinguish unit
	tests from manual validation of the complete workflow.
- [ ] Measure per-turn overhead, log sizes, and controller stability.
- [ ] Create offline replay/reporting tools, reusing existing scripts where
	possible, without mixing research tools with combat runtime code.
- [ ] Define an evaluation protocol: fixed difficulty as the baseline and DDA
	with frozen parameters during evaluation data collection.
- [ ] Separate calibration battles from those used to evaluate results.
- [ ] Control teams, encounters, progression, starting money, randomness, and test order;
	consider a simple threshold baseline to justify fuzzy logic.
- [ ] Compare outcomes, duration in turns, money and experience totals over time,
	attribute values, and adjustments;
	collect perceived challenge and fairness when participants are involved.
- [ ] Do not use timestamps containing animations/menus as pure decision time,
	or win rate alone as evidence of an improved experience.
- [ ] Check economic and progression side effects against the baseline: money and
	experience inflation, level pace, and item availability.
- [ ] Define consent, privacy, and institutional ethics requirements before
	collecting participant data; do not commit personal gameplay data.
- [ ] Document architecture, formulas, rules, adopted dependencies, protocol,
	results, limitations, and reproduction instructions in the thesis.

## Delivery Order and Completion

1. Consolidate Monitor and implement tested indicators.
2. Implement fuzzy inference reframed as player performance; validate it against
   recorded outcomes through offline replay.
3. Integrate the controller in observation mode without changing rewards or attributes.
4. Implement the policy and the reward multiplier adapter; validate controlled active mode.
5. Test Phase A rewards, decide how attribute policy state persists, then
   implement temporary resistance modifiers and validate them against a
   baseline; add persistent Monster changes only if justified and compatible
   with old saves.
6. Fix regressions, calibrate, and freeze the experimental configuration.
7. Evaluate against the baseline and complete documentation and reproduction.

The project is complete when the full cycle works within the agreed scope,
known failures have handling/tests, adjustments are explainable and bounded,
and evaluation answers the research question. Improving the experience is a
hypothesis to test, not a guaranteed outcome of using fuzzy logic/MAPE-K.

## Local Validation

With the project environment and test dependencies installed:

```powershell
& .\venv\Scripts\python.exe -m pytest -o addopts='' -q tests/tuxemon/test_telemetry.py
```

Also run focused tests for each new module and the checks required by the
repository. Restart the game after changes and inspect a new JSONL file;
old files do not change retroactively.
