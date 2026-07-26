# WOS Bot Autonomous Operator Plan

## Purpose

Deliver a manually started Whiteout Survival assistant that handles discovery,
visual target capture, workflow authoring, verification, and reporting. The
operator must be safe to run again on the same day: it records what happened
and never repeats an action that was already verified.

## Hard operating rule

The operator must not open, focus, capture, inspect, or interact with the game
until the user explicitly starts a session.

Before a setup, verification, or daily-run session, it asks the user to confirm:

1. Whiteout Survival is open and ready.
2. The intended account, skin, and screen layout are active.
3. The user has finished other work and gives an explicit start command.

The game is never scheduled or started in the background.

## Ownership

Codex owns the setup work:

- Explore approved game surfaces.
- Capture, crop, name, test, and version visual targets.
- Create and revise workflows.
- Verify each workflow with controlled runs.
- Preserve an action ledger and diagnose failures.
- Return a concise run summary.

The user only prepares the game when asked, starts the completed daily run, and
reviews the result.

## Daily action ledger

Every attempted item is persisted with:

- reset-day key;
- surface and workflow;
- target identity and visual-match evidence;
- attempted action and timestamp;
- post-action verification;
- final state: claimed, skipped, unavailable, failed, or unresolved.

Before acting, a workflow checks the ledger. Entries already verified as
claimed for the current reset day are skipped. An unresolved entry may be
retried only after the UI confirms it remains available. A repeated run must
never blindly repeat a click.

## Implementation order

### 1. Session preflight gate

Create an explicit readiness state and start command. All capture and input
operations are disabled until the user completes preflight.

### 2. Persistent action ledger

Add durable storage and APIs for the daily action records. Include a visible
run history and a clear reset-day boundary.

### 3. Surface inventory

Map every approved entry point and classify it by action type:

- Home/City and building markers;
- World and Intel;
- Mail, VIP, Events, Deals, Daily Missions, and Alliance;
- event tabs and their milestone rewards.

For each surface, record navigation, possible claims, cooldown/reset behavior,
completion signal, and whether an action can start an activity, spend a
resource, or make a purchase.

### 4. Target capture library

Provide a Codex-operated capture flow that saves a screenshot, crops a target,
assigns a stable semantic name, tests the match, and records the source
surface. Manual file naming and template editing must not be required.

### 5. Daily Missions workflow

Implement the first complete workflow:

1. Open Daily Missions.
2. Record the surface state.
3. Claim eligible individual missions.
4. Use Claim All when available.
5. Detect and process each milestone chest independently.
6. Verify the changed state after each action.
7. Return home and record the final outcome.

### 6. Menu reward workflows

Add Mail, VIP, Deals, Events, and Alliance one surface at a time. Each has its
own bounded workflow, target set, ledger keys, and verification criteria.

### 7. City, World, and Intel workflows

Add these only after their available action types and outcomes are mapped.
They must distinguish collectible items from activities, upgrades, battles,
and purchases.

### 8. Daily orchestrator and report

Create one manual daily-run command that selects eligible workflows, runs them
in a controlled order, skips ledger-confirmed actions, and produces a summary
of claimed, skipped, unavailable, failed, and unresolved items.

### 9. Verification scenarios

Test every workflow against:

- no rewards available;
- one available reward;
- multiple available milestone chests;
- an interrupted run;
- a second run on the same reset day;
- a changed screen or missing target.

The second run must not duplicate a verified action.

## Definition of done

The project is ready to hand over when Codex can, after a user-approved
preflight, prepare and verify the complete workflow without manual screenshot
or target-file work from the user. The user can then start one daily run and
read a trustworthy result report.
