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

## Phase L: AI-led cycle with teacher sampling (LCDP v2)

Run `migrations/manual/BLCDP_PHASE_L_AI_TUTOR_MYSQL.sql` once, after Phase K (Alembic: `blcdp_phase_l_001`).

- **Diagnostic:** when AI scores the written answers with `high` or `medium` confidence, the scores are final, the profile is confirmed, and AI drafts and opens the plan on behalf of the teacher who assigned the test. With `low` confidence, or if AI fails, the round waits at "Confirm scores".
- **Task evaluation:** the AI decision takes effect at once (`status = ai_applied`). It is flagged for the teacher (`flag_reason`) when confidence is low, the score is within 0.08 of the 0.67 mastery line, the area needs a teacher step, or by random sample (`SAMPLE_RATE` = 10%, in `cycle.py`). Flagged items appear under **Flagged for you** / **Review sample**. The teacher can confirm with one click or change the decision; changing it undoes what AI opened if the student has not started it.
- **Mastery check:** a strong practice task does not close an area. AI adds a short mastery check (task code `check-…`); passing it closes the area.
- **AI tutor:** on each task the student can ask for up to 5 hints and 3 draft checks. Replies are stored in `blcdp_tutor_message` and shown to the teacher as counts on the evaluation page.
- The worker (`flask --app app blcdp evaluation-worker`) must be running: it now also drafts plans and writes practice and check tasks.

## Phase M: law framework and Answer Guideline (LCDP v3)

- New AI diagnostics use the law framework `0.2.0-law`. The app creates it the first time a teacher opens the assign page or the framework page (`seed_law_framework`).
  - Cycles that already exist keep `0.1.0-mvp`.
  - The shared fixed test stays on v0.1.
- Each level tests only its own skills, at its own Bloom range, in its own answer structures. The definitions live in `blueprints/blcdp/guideline.py` (`LEVEL_PROFILE`, `STRUCTURES`, `BLOOM`).
- The diagnostic has 2 items per skill:
  - a 1-mark quick check of the basics;
  - a 4-mark applied answer in a guideline structure (IRAC, CREAC, argumentative, statute/case, general).
  - Comparing the two gives `bloom_reached` in the profile, which the plan uses.
- Tasks store `answer_structure` and `bloom_level`. Each task is evaluated with that structure's rubric (`ensure_structure_rubric`, created on demand); for example, IRAC is issue 4, rule 4, application 8, conclusion 2, authority 4.
- The task page shows a "What a good answer contains" checklist. AI feedback, tutor hints and mastery checks follow the same structure.
- MySQL: run `migrations/manual/BLCDP_PHASE_M_GUIDELINE_MYSQL.sql` once, after Phase L. It adds 2 columns to `blcdp_task`.
- To change the guideline, edit `guideline.py`. New skills or level mappings for an already-seeded window need a new framework version, because the seed stops once the version is published.

## Band scores and PDF reports

Each scored diagnostic shows an IELTS-style band from 0 to 9, in 0.5 steps. There is one band per skill and an overall band. Bands are computed when a page or report is opened (`blueprints/blcdp/bands.py`). Nothing new is stored, so no SQL is needed.

- Skill band = 9 × (marks earned ÷ marks possible), rounded to the nearest 0.5. A score of 6.25 rounds up to 6.5.
- Caps:
  - Applied item below 50%: the band stops at 6.0 (the student knows the law but cannot yet apply it).
  - Quick check wrong: the band stops at 5.0.
  - Older v0.1 tests have no quick/applied items, so they are not capped.
- Overall band = weighted mean of the skill bands. Core skills for the level count double.
- A band always belongs to a level: foundation band 7 is not advanced band 7. Reports print the level beside every band.

PDF reports are built with ReportLab only (`report_data.py`, `report_pdf.py`):

| Report | Route | Who can open it |
|---|---|---|
| Test report (bands, start/submit time, charts) | `/blcdp/attempts/<id>/report.pdf` | the student, and teachers who can access the student |
| Improvement report (band per round, first vs latest, task scores, timeline) | `/blcdp/me/progress.pdf` | the student |
| Improvement report for one student | `/blcdp/teacher/students/<user_id>/progress.pdf` | teachers who can access the student |

Download buttons appear on the report page, the student journey and the teacher cycle queue. Times are shown in Bangladesh time.

Files to upload: `blueprints/blcdp/bands.py`, `report_data.py`, `report_pdf.py`, `routes.py`, and the templates `assessment_report.html`, `_student_journey.html` and `_cycle_queue.html`.
