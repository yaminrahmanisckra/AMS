-- Admission: optional roll bubbles (OMR) on coded answer-script covers.
-- Run once on the live MySQL database BEFORE uploading the new code.
-- Needs ADMISSION_CODING_MYSQL.sql to have been run first.

ALTER TABLE `admission_cycle`
  ADD COLUMN `coding_omr_enabled` TINYINT(1) NOT NULL DEFAULT 0;

-- Check:
SELECT id, name, coding_enabled, coding_omr_enabled FROM admission_cycle;
