-- Admission: an examiner per question for marks by code.
-- Run once on MySQL before uploading the new admission_exam code.

CREATE TABLE IF NOT EXISTS `admission_question_examiner` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `cycle_id` INT NOT NULL,
  `question_id` VARCHAR(40) NOT NULL,
  `user_id` INT NOT NULL,
  `invited_by` INT NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'invited',
  `created_at` DATETIME NULL,
  `responded_at` DATETIME NULL,
  PRIMARY KEY (`id`),
  KEY `ix_admission_question_examiner_cycle_id` (`cycle_id`),
  KEY `ix_admission_question_examiner_user_id` (`user_id`),
  CONSTRAINT `fk_admission_question_examiner_cycle` FOREIGN KEY (`cycle_id`) REFERENCES `admission_cycle` (`id`),
  CONSTRAINT `fk_admission_question_examiner_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_admission_question_examiner_invited_by` FOREIGN KEY (`invited_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

