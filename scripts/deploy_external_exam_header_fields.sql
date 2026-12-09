-- External exam header fields.
-- Run in phpMyAdmin after selecting the application database.
-- Safe to re-run; adds each column only if it is missing.

SET @col_exists = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'exam_paper_evaluation'
      AND COLUMN_NAME = 'university_name'
);
SET @sql = IF(
    @col_exists = 0,
    'ALTER TABLE exam_paper_evaluation ADD COLUMN university_name VARCHAR(200) NULL',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @col_exists = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'exam_paper_evaluation'
      AND COLUMN_NAME = 'discipline_label'
);
SET @sql = IF(
    @col_exists = 0,
    'ALTER TABLE exam_paper_evaluation ADD COLUMN discipline_label VARCHAR(100) NULL',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @col_exists = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'exam_paper_evaluation'
      AND COLUMN_NAME = 'school_label'
);
SET @sql = IF(
    @col_exists = 0,
    'ALTER TABLE exam_paper_evaluation ADD COLUMN school_label VARCHAR(100) NULL',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
