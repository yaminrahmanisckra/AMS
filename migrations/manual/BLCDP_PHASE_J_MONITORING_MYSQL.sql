-- Add the per-assignment clipboard setting for BLCDP tests.
-- Run once after Phase I has created blcdp_diagnostic_assignment.

ALTER TABLE `blcdp_diagnostic_assignment`
  ADD COLUMN `clipboard_allowed` TINYINT(1) NOT NULL DEFAULT 1;
