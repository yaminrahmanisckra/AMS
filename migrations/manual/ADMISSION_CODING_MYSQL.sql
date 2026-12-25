-- Admission: QR-coded answer scripts (codes, marks by code, roll reveal).
-- Run once on MySQL before uploading the new admission_exam code.

ALTER TABLE `admission_cycle`
  ADD COLUMN `coding_enabled` TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN `rolls_revealed_at` DATETIME NULL,
  ADD COLUMN `rolls_revealed_by` INT NULL,
  ADD CONSTRAINT `fk_admission_cycle_rolls_revealed_by` FOREIGN KEY (`rolls_revealed_by`) REFERENCES `users` (`id`);

ALTER TABLE `admission_committee_member`
  ADD COLUMN `coding_duty` VARCHAR(20) NULL;

CREATE TABLE IF NOT EXISTS `admission_script_code` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `cycle_id` INT NOT NULL,
  `code` VARCHAR(16) NOT NULL,
  `candidate_id` INT NULL,
  `linked_by` INT NULL,
  `linked_at` DATETIME NULL,
  `created_at` DATETIME NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_admission_script_code_code` (`code`),
  UNIQUE KEY `uq_admission_script_code_candidate` (`cycle_id`, `candidate_id`),
  KEY `ix_admission_script_code_cycle_id` (`cycle_id`),
  CONSTRAINT `fk_admission_script_code_cycle` FOREIGN KEY (`cycle_id`) REFERENCES `admission_cycle` (`id`),
  CONSTRAINT `fk_admission_script_code_candidate` FOREIGN KEY (`candidate_id`) REFERENCES `admission_candidate` (`id`),
  CONSTRAINT `fk_admission_script_code_linked_by` FOREIGN KEY (`linked_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `admission_written_sheet` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `cycle_id` INT NOT NULL,
  `marks_data` LONGTEXT NULL,
  `updated_by` INT NULL,
  `updated_at` DATETIME NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_admission_written_sheet_cycle` (`cycle_id`),
  CONSTRAINT `fk_admission_written_sheet_cycle` FOREIGN KEY (`cycle_id`) REFERENCES `admission_cycle` (`id`),
  CONSTRAINT `fk_admission_written_sheet_updated_by` FOREIGN KEY (`updated_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Check:
-- SHOW COLUMNS FROM `admission_cycle` LIKE '%revealed%';
-- SHOW COLUMNS FROM `admission_committee_member` LIKE 'coding_duty';
-- SHOW TABLES LIKE 'admission_script_code';
-- SHOW TABLES LIKE 'admission_written_sheet';
