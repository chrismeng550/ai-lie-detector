-- 迁移：exam_session 增加考生/医院/科室/病区/考试/监考/合规字段
-- 可重复执行（用 information_schema 判断列是否已存在）
USE ai_lie_detector;

SET @db := 'ai_lie_detector';

DROP PROCEDURE IF EXISTS add_col;
DELIMITER $$
CREATE PROCEDURE add_col(IN tbl VARCHAR(64), IN col VARCHAR(64), IN ddl TEXT)
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=@db AND TABLE_NAME=tbl AND COLUMN_NAME=col) THEN
    SET @s = CONCAT('ALTER TABLE `', tbl, '` ADD COLUMN `', col, '` ', ddl);
    PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;
  END IF;
END$$
DELIMITER ;

CALL add_col('exam_session','user_id',           "VARCHAR(64) DEFAULT NULL COMMENT '用户ID' AFTER result_json");
CALL add_col('exam_session','user_no',           "VARCHAR(64) DEFAULT NULL COMMENT '工号' AFTER user_id");
CALL add_col('exam_session','user_name',         "VARCHAR(64) DEFAULT NULL COMMENT '用户姓名(冗余快照)' AFTER user_no");
CALL add_col('exam_session','hospital_id',       "VARCHAR(64) DEFAULT NULL COMMENT '医院ID' AFTER user_name");
CALL add_col('exam_session','hospital_name',     "VARCHAR(128) DEFAULT NULL COMMENT '医院名称(冗余快照)' AFTER hospital_id");
CALL add_col('exam_session','dept_id',           "VARCHAR(64) DEFAULT NULL COMMENT '科室ID' AFTER hospital_name");
CALL add_col('exam_session','dept_name',         "VARCHAR(128) DEFAULT NULL COMMENT '科室名称(冗余快照)' AFTER dept_id");
CALL add_col('exam_session','ward_id',           "VARCHAR(64) DEFAULT NULL COMMENT '病区ID' AFTER dept_name");
CALL add_col('exam_session','ward_name',         "VARCHAR(128) DEFAULT NULL COMMENT '病区名称(冗余快照)' AFTER ward_id");
CALL add_col('exam_session','job_title',         "VARCHAR(64) DEFAULT NULL COMMENT '职称' AFTER ward_name");
CALL add_col('exam_session','role',              "VARCHAR(64) DEFAULT NULL COMMENT '岗位/角色' AFTER job_title");
CALL add_col('exam_session','paper_id',          "VARCHAR(64) DEFAULT NULL COMMENT '考试试卷ID' AFTER role");
CALL add_col('exam_session','paper_name',        "VARCHAR(200) DEFAULT NULL COMMENT '试卷名称(冗余)' AFTER paper_id");
CALL add_col('exam_session','exam_name',         "VARCHAR(200) DEFAULT NULL COMMENT '考试名称' AFTER paper_name");
CALL add_col('exam_session','exam_type',         "VARCHAR(32) DEFAULT NULL COMMENT '考试类型(正式/补考/练习)' AFTER exam_name");
CALL add_col('exam_session','exam_batch',        "VARCHAR(64) DEFAULT NULL COMMENT '考试批次' AFTER exam_type");
CALL add_col('exam_session','exam_start_at',     "DATETIME DEFAULT NULL COMMENT '试卷考试开始时间' AFTER exam_batch");
CALL add_col('exam_session','exam_end_at',       "DATETIME DEFAULT NULL COMMENT '试卷考试结束时间' AFTER exam_start_at");
CALL add_col('exam_session','attempt_no',        "INT NOT NULL DEFAULT 1 COMMENT '第几次参考' AFTER exam_end_at");
CALL add_col('exam_session','invigilator_id',    "VARCHAR(64) DEFAULT NULL COMMENT '监考人ID' AFTER attempt_no");
CALL add_col('exam_session','invigilator_name',  "VARCHAR(64) DEFAULT NULL COMMENT '监考人姓名(冗余)' AFTER invigilator_id");
CALL add_col('exam_session','device_no',         "VARCHAR(64) DEFAULT NULL COMMENT '考试设备编号' AFTER invigilator_name");
CALL add_col('exam_session','device_ip',         "VARCHAR(64) DEFAULT NULL COMMENT '考试设备IP' AFTER device_no");
CALL add_col('exam_session','consent_confirmed', "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '考生签名确认告知同意' AFTER device_ip");

DROP PROCEDURE IF EXISTS add_col;

-- 索引（逐个加，忽略已存在）
DROP PROCEDURE IF EXISTS add_idx;
DELIMITER $$
CREATE PROCEDURE add_idx(IN tbl VARCHAR(64), IN idx VARCHAR(64), IN col VARCHAR(64))
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                 WHERE TABLE_SCHEMA=@db AND TABLE_NAME=tbl AND INDEX_NAME=idx) THEN
    SET @s = CONCAT('ALTER TABLE `', tbl, '` ADD INDEX `', idx, '` (`', col, '`)');
    PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;
  END IF;
END$$
DELIMITER ;

CALL add_idx('exam_session','idx_user','user_id');
CALL add_idx('exam_session','idx_user_no','user_no');
CALL add_idx('exam_session','idx_ward','ward_id');
CALL add_idx('exam_session','idx_dept','dept_id');
CALL add_idx('exam_session','idx_hospital','hospital_id');
CALL add_idx('exam_session','idx_paper','paper_id');
CALL add_idx('exam_session','idx_batch','exam_batch');
CALL add_idx('exam_session','idx_name','user_name');

DROP PROCEDURE IF EXISTS add_idx;
