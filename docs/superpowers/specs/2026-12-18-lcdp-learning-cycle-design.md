# LCDP learning cycle redesign

Date: 2026-12-18
Status: approved in conversation (approach and design); implemented 2026-12-18. Details marked "builder's call" were not discussed.

## Intent

LCDP (blueprint `blcdp`) should work as one continuous learning cycle that a student and teacher can follow from one page each:

1. The student takes a diagnostic test at their level (stage).
2. AI scores the test; the teacher confirms or amends the scores.
3. AI drafts an improvement plan and tasks from the confirmed diagnosis; the teacher edits and approves.
4. The student completes and submits the tasks in plan order.
5. AI evaluates each submission; the teacher confirms. Where the student has not yet mastered the skill, more practice is assigned. When the plan is done, the teacher can start the next round.

AI acts like a guiding teacher: the amount and kind of work follows the diagnosis. A weaker area gets more and easier-to-harder tasks; a strong area gets none. A competency closes only on evidence of mastery, so the student's development is real, not a box ticked.

## What exists today (and what changes)

- Stages, AI test generation, and teacher test approval exist and stay (`generate_diagnostic_draft`, `review_diagnostic_draft`).
- **Gap: written diagnostic answers are not scored.** `submit_assessment` marks them `needs_review`, and `_build_competency_profile` builds the profile from multiple-choice items only. New: AI scores them, the teacher confirms.
- **Gap: plan size is fixed.** `_create_ai_development_plan_from_attempt` takes at most 5 priorities and `_validate_ai_tasks` enforces exactly one task per priority. New: task count per competency follows severity.
- The task loop mostly exists: submission, AI evaluation job, teacher review, and `_generate_followup_practice` on `revision_required`. New: AI evaluation starts automatically on submission, and AI recommends "mastered" or "more practice" to the teacher.
- Pilot, consent, validation, fairness, and expansion gates do not block the student flow today. They move out of the main dashboards into an admin "Research and governance" section. Nothing is removed.
- Work is spread over about 20 pages. New: one student "My journey" page and one teacher "Cycle queue" page. Existing detail pages (take test, report, plan, task, review evaluation) stay and are linked from them.

## Goals

- One page per role that shows which step of the cycle each student is in and what to do next.
- AI scoring of written diagnostic answers, confirmed per item by the teacher before the profile is final.
- Adaptive plans: task count, difficulty, and order per competency are driven by the confirmed diagnosis.
- Mastery-based closure of each planned competency, with automatic follow-up practice when it is not yet met.
- Repeatable rounds: a new diagnostic (same or next stage) after a plan completes.

## Non-goals

- A live AI chat tutor inside LCDP.
- Changes to the competency framework content, stages, or seed data.
- Removing pilot/validation/fairness features or their data.
- Changes to other blueprints (mock trial, dashboards beyond the LCDP card link).

## Anti-goals (failure even if it works)

- AI decisions reaching the student without teacher confirmation: scores, plans, and new tasks all pass the teacher, except follow-up practice after a teacher-chosen "more practice", which already exists.
- A plan that gives every student the same number of tasks regardless of diagnosis.
- Losing or rewriting existing student attempts, plans, submissions, or evaluations.

## Approaches considered

1. **Reorganize around a cycle on the existing tables (chosen).** Add a cycle/round record and a few columns, fill the two gaps, add the two hub pages, and reuse the existing routes as detail steps. Keeps data and tested code. Trade-off: some old naming ("phase") remains.
2. **Rewrite LCDP as a new blueprint.** A clean model, but it throws away working, tested code (AI generation, worker, review, audit) and needs a data migration for existing records.
3. **Only add hub pages over the current flow.** Cheapest, but leaves both gaps open, so steps 2 and 3 of the user's workflow would still not happen.

The user approved approach 1 and chose to keep pilot/governance as admin-side settings that do not gate the cycle.

## Design

### Cycle (round) record

New table `blcdp_learning_cycle`: one row per student per round.

- Fields: `id`, `window_id`, `student_user_id`, `stage_id`, `round_number`, `diagnostic_assignment_id`, `attempt_id`, `plan_id`, `status`, `started_at`, `completed_at`, `previous_cycle_id`, timestamps.
- Statuses, in order:
  `test_preparing` (AI draft / teacher review of the test) →
  `test_ready` → `test_in_progress` →
  `scoring` (AI scoring written answers) →
  `score_review` (teacher confirms scores) →
  `plan_drafting` → `plan_review` →
  `tasks_in_progress` →
  `completed`.
- The status is derived from the linked records where possible, and the stored value is updated at each transition. The hub pages read the stored status. Builder's call: a single `_advance_cycle(cycle)` helper that recomputes the status from the linked records, called after each transition.
- Existing in-flight diagnostic assignments and plans get a cycle row via a backfill in the migration (round 1, status derived).

### Step 2: diagnostic scoring

- On test submission, when there are written items, queue an AI scoring job for the attempt. Use the existing job/worker pattern. Builder's call: extend `blcdp_evaluation_job` with `job_type` (`submission` | `diagnostic`) and nullable `attempt_id`, and make `submission_version_id` nullable. Alternatively use a separate table, if a nullable change is awkward in SQLite migrations.
- AI scores each written response against the item's `rubric_json` and `max_score`. It returns a score, the evidence, and a short note. These go into the response's `evidence_json` (`ai_score`, `ai_note`). `score_status` becomes `ai_scored`.
- Teacher score review page: each written item shows the student answer, the AI score and note, and an editable score. On confirm, `score` is set, `score_status` becomes `scored`, the evidence rows are updated, the profile is rebuilt, and the profile `status` becomes `confirmed`. The AI–teacher difference rule (≥0.25 normalized) creates a fairness event, as task review already does.
- If the AI fails, the cycle stays in `scoring` with an error and a retry button. The teacher can also score manually without AI.

### Step 3: adaptive plan

- Severity per subcompetency from the confirmed profile (completion ratio):
  - `< 0.34`: **severe**: 3–4 tasks, starting at `foundation`.
  - `0.34–0.66`: **developing**: 2 tasks (or 1 if the ratio is ≥0.55), starting at `developing`.
  - `≥ 0.67`: **demonstrated**: no tasks.
  - `not_yet_measured`: 1 diagnostic-style task.
- These bands are defaults stored as constants. AI may choose within the band and must order the tasks from easier to harder within a competency. Remove the 5-priority cap. Cap the total at 12 tasks per plan; when over the cap, keep the most severe competencies first.
- Replace "exactly one task per priority" validation with: every priority covered, count within its band, valid difficulty progression, and total ≤ 12.
- AI also writes a short plan overview for the student: which areas, why, and in what order. It is stored in `rationale_json` (`overview`), and the teacher can edit it.
- The plan entries' `sequence` defines task order. The first task of each competency is assigned at approval. Each later task in the same competency unlocks when the previous one closes. Builder's call: unlock per competency or strictly by global sequence; per competency is preferred so a student is never blocked by one hard area.
- The teacher edits the plan as today (`edit_development_plan`): add, remove, or reorder tasks, and edit text. Approval assigns the tasks and moves the cycle to `tasks_in_progress`.

### Step 5: task evaluation and mastery

- When a student submits a task, the AI evaluation job is queued automatically. The teacher no longer clicks request and confirm. The existing manual request stays as a retry.
- The AI evaluation also returns `recommendation`: `mastered` or `more_practice`. The rule is mastered when the rubric ratio is ≥ 0.67 and no criterion is 0. The teacher review page shows this recommendation.
- The teacher's decision is final. `approved`/`amended` closes the task. If the confirmed ratio is still below the mastery threshold, the teacher is offered "close task, add practice" (default checked). `revision_required` keeps the current behavior: AI follow-up practice.
- A competency in the plan is **met** when its latest closed task reaches mastery. A follow-up task never increases the planned count beyond 3 extra tasks per competency. After that, the teacher is prompted to intervene directly. Builder's call: store the counter on the plan entry or derive it from the plan entries.
- The cycle becomes `completed` when every planned competency is met, or when the teacher closes the round manually with a note.

### Next round

- On a completed cycle, the teacher sees "Start next round". It offers the same stage (verify gains) or the next stage, then runs the existing diagnostic assignment flow, linked by `previous_cycle_id`. The student's journey page shows the earlier rounds with a before/after profile per competency.

### Pages

Student, "My journey" (replaces the content of `student_dashboard`):

```
Round 2 · Foundation Legal Competency
[✓ Test] [✓ Scored] [✓ Plan] [● Tasks 4/7] [ Feedback ]

Your next step
  Task: Identify the counterargument in a case extract   (Due 24 Dec)  [Open]
Plan overview (from AI, approved by your teacher)
  Reading – Inference: 3 tasks · 1 done
  Writing – Rebuttal:  2 tasks · 2 done ✓ met
Recent feedback ...
Past rounds ▸
```

Teacher, "Cycle queue" (replaces the content of `teacher_dashboard`): one row per student in scope.

```
Student        Stage         Step            Waiting on     Action
Rahim A.       Foundation    Score review    You            [Review scores]
Nadia K.       Pre-Law       Tasks 2/5       Student        [View]
Tanvir H.      Intermediate  Task review     You            [Review task]
```

Filters: "Waiting on me" (default), all, by stage. Links to "Assign diagnostic" (existing), the task queue, and, for admins only, "Research and governance" (pilot, validation, export).

### Permissions, windows, audit

Unchanged: `_blcdp_teacher_allowed`, `_blcdp_teacher_can_access_student`, session window scoping, and `write_audit` on every transition. New transitions write audit events named `blcdp_cycle_*`.

## Constraints

- Flask + SQLAlchemy + Alembic, migrations in `migrations/versions/`, following the existing `blcdp_phase_*_001.py` naming (`blcdp_phase_k_001.py`).
- AI calls go through `utils.ai.client.generate_outline_json_with_meta`. The background worker is `flask --app app blcdp evaluation-worker`.
- Tenant feature flag `blcdp` and the dashboard card settings keep working.
- Existing tests in `tests/test_blcdp_phase_a.py` must keep passing or be updated only where the behavior intentionally changed (plan size validation, auto-queued evaluation).

## Left to the builder

- The exact layout and styling (reuse `_theme.html`).
- The prompt wording for diagnostic scoring and the plan overview.
- The items marked "builder's call" above.
- Bangla/English labels following the existing templates' convention.

## Implementation notes (builder's calls)

- Cycle status is recomputed by `refresh_cycle` in `blueprints/blcdp/cycle.py` from the linked records. Older diagnostic assignments get their cycle lazily, when a dashboard is first opened, not in the migration.
- Diagnostic scoring reuses `blcdp_evaluation_job` (`job_type`, nullable `submission_version_id`, new `attempt_id`).
- Task unlock is per competency. If a student shows mastery early, the remaining locked tasks in that area are marked `skipped`.
- The AI-follow-up limit is derived from plan entries whose task code starts with `followup-`.
- A confirmed diagnosis with no weak areas completes the round without a plan.
- The student-side "Create proposed development plan" button was removed from the report; plans now come only from the teacher + AI path. The old route remains.
- `BLCDPTask.subcompetency` relationship added. The existing follow-up generator already relied on it.
