-- Admission: merit lists can be shown in merit order or roll order.
-- Run once on MySQL BEFORE uploading the new admission_exam/models.py.

ALTER TABLE `admission_waiting_list`
  ADD COLUMN `display_order` VARCHAR(10) NOT NULL DEFAULT 'merit';
