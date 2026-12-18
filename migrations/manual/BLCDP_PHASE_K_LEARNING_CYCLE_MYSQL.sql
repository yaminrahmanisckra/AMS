-- LCDP learning cycle: one row per student per round, diagnostic scoring jobs,
-- and plan-entry mastery. Run once after Phase J.

CREATE TABLE `blcdp_learning_cycle` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `window_id` INT NULL,
  `student_user_id` INT NOT NULL,
  `stage_id` INT NULL,
  `round_number` INT NOT NULL DEFAULT 1,
  `diagnostic_assignment_id` INT NOT NULL,
  `attempt_id` INT NULL,
  `plan_id` INT NULL,
  `previous_cycle_id` INT NULL,
  `status` VARCHAR(30) NOT NULL DEFAULT 'test_preparing',
  `closure_note` TEXT NULL,
  `started_at` DATETIME NOT NULL,
  `completed_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL,
  `updated_at` DATETIME NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_blcdp_cycle_diagnostic_assignment` (`diagnostic_assignment_id`),
  KEY `ix_blcdp_learning_cycle_window_id` (`window_id`),
  KEY `ix_blcdp_learning_cycle_student_user_id` (`student_user_id`),
  KEY `ix_blcdp_learning_cycle_stage_id` (`stage_id`),
  KEY `ix_blcdp_learning_cycle_attempt_id` (`attempt_id`),
  KEY `ix_blcdp_learning_cycle_plan_id` (`plan_id`),
  KEY `ix_blcdp_learning_cycle_status` (`status`),
  CONSTRAINT `fk_blcdp_cycle_window` FOREIGN KEY (`window_id`) REFERENCES `operational_window` (`id`),
  CONSTRAINT `fk_blcdp_cycle_student` FOREIGN KEY (`student_user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_blcdp_cycle_stage` FOREIGN KEY (`stage_id`) REFERENCES `blcdp_stage` (`id`),
  CONSTRAINT `fk_blcdp_cycle_diagnostic` FOREIGN KEY (`diagnostic_assignment_id`) REFERENCES `blcdp_diagnostic_assignment` (`id`),
  CONSTRAINT `fk_blcdp_cycle_attempt` FOREIGN KEY (`attempt_id`) REFERENCES `blcdp_assessment_attempt` (`id`),
  CONSTRAINT `fk_blcdp_cycle_plan` FOREIGN KEY (`plan_id`) REFERENCES `blcdp_development_plan` (`id`),
  CONSTRAINT `fk_blcdp_cycle_previous` FOREIGN KEY (`previous_cycle_id`) REFERENCES `blcdp_learning_cycle` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE `blcdp_evaluation_job`
  ADD COLUMN `job_type` VARCHAR(20) NOT NULL DEFAULT 'submission',
  ADD COLUMN `attempt_id` INT NULL,
  MODIFY COLUMN `submission_version_id` INT NULL,
  ADD KEY `ix_blcdp_evaluation_job_job_type` (`job_type`),
  ADD KEY `ix_blcdp_evaluation_job_attempt_id` (`attempt_id`),
  ADD CONSTRAINT `fk_blcdp_evaluation_job_attempt` FOREIGN KEY (`attempt_id`) REFERENCES `blcdp_assessment_attempt` (`id`);

ALTER TABLE `blcdp_plan_entry`
  ADD COLUMN `mastery_status` VARCHAR(20) NULL;
