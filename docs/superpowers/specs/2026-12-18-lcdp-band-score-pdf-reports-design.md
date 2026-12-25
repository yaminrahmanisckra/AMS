# LCDP band score and PDF reports: design

## Intent
Teachers, students and parents should see at a glance where a student stands
and how far they have moved. The diagnostic gets a familiar IELTS-style band.
Two downloadable PDFs carry graphs: one per test, one for improvement over time.

## Goals
- A 0–9 band in half steps for every skill and an overall band, for each scored diagnostic.
- Each band has a one-line English descriptor tied to Bloom level and the Answer Guideline.
- Test report PDF: test start and submit date/time (Asia/Dhaka), duration, overall band,
  per-skill band bar chart, domain table, plan summary.
- Improvement report PDF: overall band per round (line), first vs latest band per skill
  (grouped bars), task scores over time (line), mastered skills, dated list of tests and tasks.
- Student downloads only their own reports; a teacher downloads reports for students
  they can access (`_blcdp_teacher_can_access_student`).

## Non-goals
- No new DB tables or columns: bands are computed from stored evidence and evaluations.
- No new server packages: ReportLab 4.0.7 (already installed) draws the charts.
- Report language is English. No Bangla text in the PDFs.
- Bands are not comparable across levels. The report always shows the level beside a band,
  and improvement charts mark each round's level.

## Anti-goals
- A band that looks high when the student cannot apply the law.
- Reports that a student can download for another student.

## Approaches
1. Compute bands at read time in a pure module, render PDF with ReportLab platypus +
   `reportlab.graphics.charts`. No schema change, works on cPanel as is. **Chosen.**
2. Store bands in a new column at scoring time. Faster reads but needs phpMyAdmin SQL
   and does not cover old attempts.
3. HTML report printed by WeasyPrint with SVG charts. WeasyPrint 52.5 on the server is old
   and fragile with SVG; ReportLab is already used across the app.

Scale chosen by the user: A, IELTS-style 0–9 in half bands.

## Band rules (builder may tune numbers; keep the cap)
- Skill ratio r = earned / maximum across the skill's items (quick 1 + applied 4 marks).
- band = round_half(9 × r).
- Cap: if the applied item ratio < 0.5, band ≤ 6.0 ("knows but cannot apply").
  If the quick item is wrong, band ≤ 5.0.
- Overall band = weighted mean of skill bands, core weight 2, supporting weight 1,
  rounded to the nearest half (IELTS style: .25 rounds up to .5, .75 up to next whole).
- Old v0.1 attempts (no quick/applied roles) get bands from ratio only, no cap.
- Descriptor names per whole band: 9 Expert, 8 Very good, 7 Good, 6 Competent,
  5 Modest, 4 Limited, 3 Very limited, 2 Emerging, 1 Minimal, 0 Not yet shown.
  Each has one English line in legal-skill terms (Bloom level + guideline wording).

## Where it shows
- Existing report page `/blcdp/attempts/<id>/report`: overall band and per-skill band,
  plus "Download PDF" button.
- Student journey: "Download progress report (PDF)".
- Teacher cycle queue row: test PDF and progress PDF links.

## Left to the builder
- Exact chart colours and layout; file names; chart sizes.
- Task score series: use each AI-applied or teacher-reviewed evaluation's total / max.
