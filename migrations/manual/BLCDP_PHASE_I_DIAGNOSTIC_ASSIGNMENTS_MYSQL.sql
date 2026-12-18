-- Add teacher-assigned BLCDP diagnostic tests to an existing BLCDP database.
-- Prerequisites: Phase A-H BLCDP tables, `users`, and `operational_window`.

ALTER TABLE `blcdp_assessment`
  ADD COLUMN `generated_for_user_id` INT NULL,
  ADD COLUMN `ai_provider` VARCHAR(30) NULL,
  ADD COLUMN `ai_model_name` VARCHAR(100) NULL,
  ADD KEY `ix_blcdp_assessment_generated_for_user_id` (`generated_for_user_id`),
  ADD CONSTRAINT `fk_blcdp_assessment_generated_for_user`
    FOREIGN KEY (`generated_for_user_id`) REFERENCES `users` (`id`);

ALTER TABLE `blcdp_task`
  ADD COLUMN `student_user_id` INT NULL,
  ADD COLUMN `ai_provider` VARCHAR(30) NULL,
  ADD COLUMN `ai_model_name` VARCHAR(100) NULL,
  ADD KEY `ix_blcdp_task_student_user_id` (`student_user_id`),
  ADD CONSTRAINT `fk_blcdp_task_student_user`
    FOREIGN KEY (`student_user_id`) REFERENCES `users` (`id`);

CREATE TABLE IF NOT EXISTS `blcdp_diagnostic_assignment` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `window_id` INT NULL,
  `assessment_id` INT NOT NULL,
  `student_user_id` INT NOT NULL,
  `assigned_by_user_id` INT NULL,
  `attempt_id` INT NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'assigned',
  `generation_error` TEXT NULL,
  `due_at` DATETIME NULL,
  `assigned_at` DATETIME NOT NULL,
  `started_at` DATETIME NULL,
  `completed_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL,
  `updated_at` DATETIME NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_blcdp_diagnostic_assignment_attempt` (`attempt_id`),
  KEY `ix_blcdp_diagnostic_assignment_window_id` (`window_id`),
  KEY `ix_blcdp_diagnostic_assignment_assessment_id` (`assessment_id`),
  KEY `ix_blcdp_diagnostic_assignment_student_user_id` (`student_user_id`),
  KEY `ix_blcdp_diagnostic_assignment_status` (`status`),
  CONSTRAINT `fk_blcdp_diag_assignment_window` FOREIGN KEY (`window_id`) REFERENCES `operational_window` (`id`),
  CONSTRAINT `fk_blcdp_diag_assignment_assessment` FOREIGN KEY (`assessment_id`) REFERENCES `blcdp_assessment` (`id`),
  CONSTRAINT `fk_blcdp_diag_assignment_student` FOREIGN KEY (`student_user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_blcdp_diag_assignment_assigner` FOREIGN KEY (`assigned_by_user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_blcdp_diag_assignment_attempt` FOREIGN KEY (`attempt_id`) REFERENCES `blcdp_assessment_attempt` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
