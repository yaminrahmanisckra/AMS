-- LCDP v2: AI tutor messages and auto-applied, flagged AI evaluations.
-- Run once after Phase K.

CREATE TABLE `blcdp_tutor_message` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `window_id` INT NULL,
  `assignment_id` INT NOT NULL,
  `kind` VARCHAR(10) NOT NULL,
  `role` VARCHAR(10) NOT NULL,
  `content` TEXT NOT NULL,
  `created_at` DATETIME NOT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_blcdp_tutor_message_window_id` (`window_id`),
  KEY `ix_blcdp_tutor_message_assignment_id` (`assignment_id`),
  CONSTRAINT `fk_blcdp_tutor_window` FOREIGN KEY (`window_id`) REFERENCES `operational_window` (`id`),
  CONSTRAINT `fk_blcdp_tutor_assignment` FOREIGN KEY (`assignment_id`) REFERENCES `blcdp_task_assignment` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE `blcdp_evaluation`
  ADD COLUMN `auto_applied` TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN `flag_reason` VARCHAR(30) NULL,
  ADD KEY `ix_blcdp_evaluation_flag_reason` (`flag_reason`);
