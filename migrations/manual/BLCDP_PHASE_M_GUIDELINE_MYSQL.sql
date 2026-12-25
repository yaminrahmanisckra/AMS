-- LCDP v3: Answer Guideline structure and Bloom level on tasks.
-- Run once after Phase L. The law framework (levels, skills, rubrics) is
-- created by the app itself the first time a teacher opens the assign page.

ALTER TABLE `blcdp_task`
  ADD COLUMN `answer_structure` VARCHAR(30) NULL,
  ADD COLUMN `bloom_level` VARCHAR(20) NULL;

-- Check:
-- SHOW COLUMNS FROM `blcdp_task` LIKE '%_level';
-- SHOW COLUMNS FROM `blcdp_task` LIKE 'answer_structure';
