# LCDP Band Score and PDF Reports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every scored LCDP diagnostic an IELTS-style 0–9 band (per skill and overall) and add two downloadable, chart-rich PDFs: a test report and an improvement report.

**Architecture:** A pure module `blueprints/blcdp/bands.py` turns stored evidence into bands. A data module `blueprints/blcdp/report_data.py` gathers dated rows for one attempt or one student. `blueprints/blcdp/report_pdf.py` renders them with ReportLab platypus and `reportlab.graphics.charts`. Three routes in `routes.py` serve the PDFs; buttons go on the existing report page, the student journey and the teacher cycle queue.

**Tech Stack:** Flask, SQLAlchemy, ReportLab 4.0.7 (already installed), pytest.

**Spec:** `docs/superpowers/specs/2026-12-18-lcdp-band-score-pdf-reports-design.md`

## Global Constraints

- No new DB tables or columns; no phpMyAdmin SQL.
- No new pip packages. ReportLab 4.0.7 only; no matplotlib, no WeasyPrint.
- Report text is English. Dates and times shown in Asia/Dhaka via `utils.timezone.to_bd`.
- Band scale 0–9 in 0.5 steps. Always print the level name beside a band.
- Commit only when the user asks (project rule). Skip the commit steps unless told.

## Review Focus

- An attempt that is submitted but not yet scored: report must say "Not scored yet" and not crash (Task 4 test).
- A student with one round only: improvement PDF must still render (single point, no "first vs latest" pair) (Task 3 test).
- An old v0.1 attempt with no quick/applied roles: bands from ratio only, no cap (Task 1 test).
- A skill with maximum 0 (no scored items): skip, never divide by zero (Task 1 test).
- A student guessing another attempt id or user id: 404/redirect, no PDF (Task 4 test).

---

### Task 1: Band calculator

**Files:**
- Create: `blueprints/blcdp/bands.py`
- Test: `tests/test_lcdp_bands.py`

**Interfaces:**
- Produces:
  - `round_half(value: float) -> float`: nearest 0.5, ties up (6.25 becomes 6.5; 6.75 becomes 7.0); clamp 0–9.
  - `skill_band(earned: float, maximum: float, quick_ratio: float | None, applied_ratio: float | None) -> float | None`: `None` when maximum <= 0. band = round_half(9 × earned / maximum). If applied_ratio is not None and < 0.5, cap at 6.0. If quick_ratio is not None and < 1, cap at 5.0. Both caps apply when both hold (min).
  - `overall_band(skills: list[tuple[float, bool]]) -> float | None`: (band, is_core); weight 2 for core, 1 otherwise; round_half of weighted mean; `None` for empty.
  - `BAND_DESCRIPTORS: dict[int, tuple[str, str]]`: 9 Expert, 8 Very good, 7 Good, 6 Competent, 5 Modest, 4 Limited, 3 Very limited, 2 Emerging, 1 Minimal, 0 Not yet shown. Second element is one English line in legal-skill terms (Bloom + Answer Guideline wording, e.g. 6: "Explains the law correctly but applies it to facts only in part; IRAC application is thin.").
  - `describe(band: float) -> tuple[str, str]`: uses floor(band).
  - `attempt_bands(attempt, stage_code: str | None) -> dict`: returns `{'overall': float|None, 'skills': [{'code','name','domain','band','label','descriptor','bloom_reached','is_core'}]}`. Reads `BLCDPCompetencyEvidence` for the attempt; quick/applied ratios come from the item's `rubric_json['role']` (same lookup as `routes._bloom_reached_by_skill`; move that lookup into a helper here, `role_ratios(evidences) -> dict[int, dict[str, float]]`, and make `routes._bloom_reached_by_skill` call it). `is_core` from `guideline.LEVEL_PROFILE[stage_code]['skills'][code][0] == 'core'`; False when stage unknown.

- [ ] **Step 1: Write failing tests** in `tests/test_lcdp_bands.py`:
  - `test_round_half_ties_up`: `round_half(6.25)==6.5`, `round_half(6.74)==6.5`, `round_half(6.75)==7.0`, `round_half(9.4)==9.0`, `round_half(-1)==0`.
  - `test_skill_band_full_marks`: `skill_band(5,5,1.0,1.0)==9.0`.
  - `test_skill_band_caps_when_cannot_apply`: `skill_band(4.5,5,1.0,0.25)` gives 6.0 (uncapped would be 8.0).
  - `test_skill_band_caps_when_basics_wrong`: `skill_band(4,5,0.0,1.0)==5.0`.
  - `test_skill_band_v01_no_roles`: `skill_band(3,4,None,None)==7.0`.
  - `test_skill_band_zero_maximum_is_none`: `skill_band(0,0,None,None) is None`.
  - `test_overall_weights_core_double`: `overall_band([(8.0,True),(5.0,False)])==7.0`; `overall_band([]) is None`.
  - `test_descriptor_for_half_band`: `describe(6.5)[0]=='Competent'`.
  - `test_attempt_bands_from_scored_law_attempt`: reuse the e2e foundation fixture from `tests/test_lcdp_guideline.py` (LawFakeAI round); assert every skill has a band, core skills flagged, overall not None.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_lcdp_bands.py -q`. Expected: fail, module missing.
- [ ] **Step 3: Implement `bands.py`** per Interfaces. Refactor `routes._bloom_reached_by_skill` to use `bands.role_ratios`.
- [ ] **Step 4: Run** the new file plus `tests/test_lcdp_guideline.py tests/test_lcdp_cycle.py`. Expected: all pass.
- [ ] **Step 5: Commit** (only if asked).

### Task 2: Bands on the web report

**Files:**
- Modify: `blueprints/blcdp/routes.py` (`assessment_report`, about line 1018)
- Modify: the template it renders (find with `grep -n "render_template" ` inside `assessment_report`)
- Test: `tests/test_lcdp_bands.py`

**Interfaces:**
- Consumes: `bands.attempt_bands(attempt, stage_code)`.
- Produces: template variable `bands` (the dict above); a "Download PDF" link to `url_for('blcdp.attempt_report_pdf', attempt_id=attempt.id)` (route from Task 4; add the link in Task 4 if you build in order).

- [ ] **Step 1: Failing test** `test_report_page_shows_overall_band`: student GETs `/blcdp/attempts/<id>/report` after the scored round; body contains `Overall band` and the formatted band (e.g. `6.5`) and the level name.
- [ ] **Step 2: Run, expect fail.**
- [ ] **Step 3:** Compute `bands` when a profile exists; stage code from `attempt.stage_id`. Show overall band card (big number, label, descriptor, level) and a per-skill band column. No bands block when not scored.
- [ ] **Step 4: Run, expect pass.**

### Task 3: Report data gatherers

**Files:**
- Create: `blueprints/blcdp/report_data.py`
- Test: `tests/test_lcdp_reports.py`

**Interfaces:**
- Consumes: `bands.attempt_bands`, `utils.timezone.to_bd`.
- Produces:
  - `test_report_data(attempt) -> dict`: keys `student_name`, `student_id` (Student roll/ID if linked, else username), `level_name`, `assessment_title`, `started_at_bd`, `submitted_at_bd`, `duration_minutes` (int or None), `scored` (bool), `bands` (from Task 1), `domains` (list of `{'name', 'skills': [...]}` grouped from bands), `plan_summary` (cycle plan summary text or None), `generated_at_bd`.
  - `improvement_report_data(student_user_id: int, window_id: int | None) -> dict`: keys `student_name`, `student_id`, `rounds` (list ordered by round: `{'round','level_name','submitted_at_bd','overall'}` for scored diagnostic attempts via `BLCDPLearningCycle.attempt_id`), `skill_compare` (list `{'name','first','latest'}` over skills present in both the first and latest scored attempt of the latest level; empty if under 2 rounds at that level), `task_points` (list `{'date_bd','title','percent'}` from `BLCDPEvaluation` with status in (`ai_applied`, `teacher_reviewed`, `approved`) — percent = sum of score_json scores / sum of that rubric's criteria `max_score` × 100), `mastered` (list of skill names whose latest evaluation outcome mastery == 'mastered'), `timeline` (dated list of tests and task submissions), `generated_at_bd`.
- Check the actual evaluation status values used for reviewed evaluations in `routes.py` before filtering; use the real set.

- [ ] **Step 1: Failing tests** in `tests/test_lcdp_reports.py` (reuse the e2e round):
  - `test_test_report_data_has_dates_and_duration`: `started_at_bd` and `submitted_at_bd` are not None; `duration_minutes >= 0`; `scored is True`.
  - `test_test_report_data_unscored_attempt`: an attempt with `submitted_at` set but no profile gives `scored is False` and `bands['skills'] == []`.
  - `test_improvement_data_single_round`: one round gives `len(rounds)==1`, `skill_compare == []`.
  - `test_improvement_data_task_points`: after one evaluated task, `task_points[0]['percent']` is between 0 and 100.
- [ ] **Step 2: Run, expect fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect pass.**

### Task 4: PDF rendering and routes

**Files:**
- Create: `blueprints/blcdp/report_pdf.py`
- Modify: `blueprints/blcdp/routes.py` (3 routes)
- Modify: `blueprints/blcdp/templates/blcdp/_student_journey.html` (button near "Recent feedback", line ~79), `blueprints/blcdp/templates/blcdp/_cycle_queue.html` (links next to "Diagnosis", line ~62), report template from Task 2.
- Test: `tests/test_lcdp_reports.py`

**Interfaces:**
- Consumes: `report_data.test_report_data`, `report_data.improvement_report_data`.
- Produces:
  - `render_test_report(data: dict) -> bytes` and `render_improvement_report(data: dict) -> bytes` in `report_pdf.py`. A4, Helvetica, institution header "Academic Management System (AMS), Law Discipline, Khulna University", footer with generated time and page number.
    - Test report: header block (name, ID, level, assessment, Started, Submitted, Duration), big overall band with label and descriptor, `HorizontalBarChart` of skill bands (axis 0–9, step 1), domain table (Skill, Band, Label, Bloom reached), plan summary, a short band-scale key (9…0 labels). Unscored: header block plus "Not scored yet".
    - Improvement report: `LinePlot`/`HorizontalLineChart` of overall band per round (x labels "R1 Foundation" etc.), grouped `VerticalBarChart` first vs latest per skill (omit with a one-line note when empty), line chart of task percent over time (omit with note when empty), mastered skills list, timeline table (Date, Event, Result).
  - Routes:
    - `GET /blcdp/attempts/<int:attempt_id>/report.pdf`, endpoint `attempt_report_pdf`: same access rules as `assessment_report` (copy its checks into a shared helper `_attempt_for_report(attempt_id)` returning attempt or None, and use it in both).
    - `GET /blcdp/me/progress.pdf`, endpoint `my_progress_pdf`: current user.
    - `GET /blcdp/teacher/students/<int:student_user_id>/progress.pdf`, endpoint `student_progress_pdf`: teacher roles and `_blcdp_teacher_can_access_student(student_user_id)`, else 403.
    - Response: `send_file(BytesIO(pdf), mimetype='application/pdf', as_attachment=True, download_name=...)`; names `lcdp-test-<attempt_id>-<YYYYMMDD>.pdf`, `lcdp-progress-<username>-<YYYYMMDD>.pdf`.

- [ ] **Step 1: Failing tests:**
  - `test_student_downloads_own_test_pdf`: 200, `content_type == 'application/pdf'`, body starts with `b'%PDF'`.
  - `test_student_cannot_download_other_students_pdf`: second student gets non-200 or redirect, body does not start with `b'%PDF'`.
  - `test_unscored_attempt_pdf_renders`: 200 PDF.
  - `test_my_progress_pdf_single_round`: 200 PDF.
  - `test_teacher_progress_pdf_requires_access`: teacher without access gets 403; teacher with access gets PDF.
  - `test_pdf_contains_dates`: extract text with `pypdf` if available in venv, else assert on `report_data` (skip text check gracefully with `pytest.importorskip('pypdf')`); the submitted date string in `DD Mon YYYY, HH:MM` form appears.
- [ ] **Step 2: Run, expect fail.**
- [ ] **Step 3: Implement** renderer, helper, routes and buttons ("Download test report (PDF)", "Download progress report (PDF)").
- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/test_lcdp_bands.py tests/test_lcdp_reports.py tests/test_lcdp_guideline.py tests/test_lcdp_cycle.py tests/test_blcdp_phase_a.py -q`. Expected: all pass except the two known dashboard-card failures.
- [ ] **Step 5: Visual check:** render both PDFs from the local scratch run (`/private/tmp/claude-501/s/662004833095/scratchpad/lcdp_run/`), convert first pages to PNG (`sips -s format png` or Chrome screenshot) and look at them. Charts visible, no overlapping text.

### Task 5: Docs

**Files:**
- Modify: `docs/blcdp/operations.md`: section "Band scores and PDF reports": band rules, caps, routes, no SQL needed, files to upload (`bands.py`, `report_data.py`, `report_pdf.py`, `routes.py`, the 3 templates).

- [ ] **Step 1:** Write the section.
- [ ] **Step 2:** Full suite `venv/bin/python -m pytest -q`; no new failures beyond the known 11 failed / 6 errors.
