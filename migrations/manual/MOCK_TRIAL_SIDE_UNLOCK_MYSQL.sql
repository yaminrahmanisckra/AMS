-- Mock Trial: quiz unlock score per team for witnesses and exhibits,
-- and which side an exhibit belongs to.
-- Same change as migrations/versions/add_mock_trial_side_unlock.py.
-- Run once. If a column already exists, MySQL stops with "Duplicate column name":
-- that column is already in place, so skip that statement and run the rest.

-- NULL = use the old single unlock_min_score.
ALTER TABLE `mock_trial_witness`
  ADD COLUMN `prosecution_unlock_score` INT NULL,
  ADD COLUMN `defence_unlock_score` INT NULL;

ALTER TABLE `mock_trial_exhibit`
  ADD COLUMN `prosecution_unlock_score` INT NULL,
  ADD COLUMN `defence_unlock_score` INT NULL,
  ADD COLUMN `produced_by` VARCHAR(20) NOT NULL DEFAULT 'prosecution';

-- Check:
-- SHOW COLUMNS FROM `mock_trial_witness` LIKE '%unlock_score';
-- SHOW COLUMNS FROM `mock_trial_exhibit` WHERE Field IN ('prosecution_unlock_score', 'defence_unlock_score', 'produced_by');
