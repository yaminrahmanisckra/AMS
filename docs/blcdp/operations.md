# BLCDP operational controls

## Background AI evaluation worker

Evaluation requests are stored as database jobs. After a teacher confirms a request, the job is queued and the web request returns without calling the AI provider. Run one worker process for the application:

```sh
flask --app app blcdp evaluation-worker --poll-interval 5
```

The same worker scores the written answers of each submitted diagnostic test (`job_type = 'diagnostic'`) and evaluates each submitted task automatically. If the worker is not running, learning rounds wait at "AI scoring"; teachers can still score answers by hand from the cycle queue.

Run it under the host's process supervisor so it restarts after a crash. The worker claims jobs atomically, records provider failures, and marks stale jobs failed after 30 minutes. Teachers can retry failed jobs from the dashboard. Do not run multiple workers against a database that does not support atomic conditional updates.

## Pilot evidence retention

An academic administrator must set an evidence retention period from 1 to 3650 days and complete the readiness checklist before inviting students. Students can decline an invitation or withdraw after consenting. Withdrawn evidence becomes eligible for deletion after the configured period, provided the student has no other active or pending pilot participation.

Schedule the purge command daily under the same environment and database configuration as the web application:

```sh
flask --app app blcdp purge-expired-pilot-data
```

The command deletes BLCDP attempts, responses, profiles, task submissions, AI evaluations, assignments, generated student assessments and participant records for eligible accounts. It leaves shared framework content, published assessments, rubrics and non-student validation-study summaries intact. Confirm database backups and retention obligations with the institution before enabling the schedule.

## Validation and expansion

Validation studies can be marked complete only with a written methods/results summary. Expansion evidence requires a separate administrator reviewer. Approval is blocked until at least one validation study is complete, a ready pilot has a consenting participant, and no fairness/validation issues remain open. The reviewer must record a rationale. Gate approval is a governance record; deployments must explicitly connect a gate to any feature rollout.

## Evaluation and access review

Teachers score each rubric criterion independently before finalizing AI feedback. Material normalized score differences create an open fairness event. An academic administrator must resolve or dismiss every open event before approving an expansion gate. Inter-rater, language/accessibility, psychometric and learning-effectiveness studies should be recorded separately and reviewed by qualified staff.

## Learning cycle (Phase K)

Each diagnostic assignment starts one round in `blcdp_learning_cycle`. A round moves through: test, AI scoring of written answers, teacher score confirmation, AI-drafted plan, teacher plan approval, tasks, completion. Task counts follow the confirmed diagnosis (`blueprints/blcdp/cycle.py`: `SEVERITY_BANDS`, `MAX_PLAN_TASKS`, `MASTERY_THRESHOLD`, `MAX_FOLLOWUPS_PER_COMPETENCY`). Rounds for diagnostic assignments created before Phase K are created the first time a dashboard is opened.

Apply `migrations/versions/blcdp_phase_k_001.py` (or `migrations/manual/BLCDP_PHASE_K_LEARNING_CYCLE_MYSQL.sql` on MySQL) before deploying the code.
