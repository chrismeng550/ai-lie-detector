-- ai_lie_detector 数据库表结构（MySQL 8.0）
-- 设计目标：所有实时监控/录像分析数据入库，供其他项目模块共享调用。
-- 一次监控 = 一条 exam_session，下面挂事件、统计、风险样本、报告。

CREATE DATABASE IF NOT EXISTS ai_lie_detector
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE ai_lie_detector;

-- 1. 考试/监控会话（每次开始监控生成一条）
CREATE TABLE IF NOT EXISTS exam_session (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  session_no VARCHAR(64) NOT NULL COMMENT '业务会话号(时间戳_随机)',
  source VARCHAR(20) NOT NULL DEFAULT 'live_monitor' COMMENT 'live_monitor/offline_analysis/web',
  started_at DATETIME NOT NULL COMMENT '开始时间',
  ended_at DATETIME DEFAULT NULL COMMENT '结束时间',
  duration_sec DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT '监控总时长(秒)',
  face_enrolled TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否采集人脸基准',
  max_risk DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '最高风险指数',
  mean_risk DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '平均风险指数',
  violation_sec DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT '累计违规时长(秒)',
  event_count INT NOT NULL DEFAULT 0 COMMENT '事件总数',
  violation_types INT NOT NULL DEFAULT 0 COMMENT '违规类型数',
  report_html VARCHAR(512) DEFAULT NULL COMMENT '本地报告HTML路径',
  result_json VARCHAR(512) DEFAULT NULL COMMENT '本地原始JSON路径',

  -- 考生/用户（ID 与名称成对冗余存储，名称为考试时快照，免联表且不受人员变动影响）
  user_id VARCHAR(64) DEFAULT NULL COMMENT '用户ID',
  user_no VARCHAR(64) DEFAULT NULL COMMENT '工号',
  user_name VARCHAR(64) DEFAULT NULL COMMENT '用户姓名(冗余快照)',
  hospital_id VARCHAR(64) DEFAULT NULL COMMENT '医院ID',
  hospital_name VARCHAR(128) DEFAULT NULL COMMENT '医院名称(冗余快照)',
  dept_id VARCHAR(64) DEFAULT NULL COMMENT '科室ID',
  dept_name VARCHAR(128) DEFAULT NULL COMMENT '科室名称(冗余快照)',
  ward_id VARCHAR(64) DEFAULT NULL COMMENT '病区ID',
  ward_name VARCHAR(128) DEFAULT NULL COMMENT '病区名称(冗余快照)',
  job_title VARCHAR(64) DEFAULT NULL COMMENT '职称(护士/护师/主管护师等)',
  role VARCHAR(64) DEFAULT NULL COMMENT '岗位/角色',

  -- 考试/试卷
  paper_id VARCHAR(64) DEFAULT NULL COMMENT '考试试卷ID',
  paper_name VARCHAR(200) DEFAULT NULL COMMENT '试卷名称(冗余)',
  exam_name VARCHAR(200) DEFAULT NULL COMMENT '考试名称',
  exam_type VARCHAR(32) DEFAULT NULL COMMENT '考试类型(正式/补考/练习)',
  exam_batch VARCHAR(64) DEFAULT NULL COMMENT '考试批次',
  exam_start_at DATETIME DEFAULT NULL COMMENT '试卷考试开始时间',
  exam_end_at DATETIME DEFAULT NULL COMMENT '试卷考试结束时间',
  attempt_no INT NOT NULL DEFAULT 1 COMMENT '第几次参考',

  -- 监考/设备/合规
  invigilator_id VARCHAR(64) DEFAULT NULL COMMENT '监考人ID',
  invigilator_name VARCHAR(64) DEFAULT NULL COMMENT '监考人姓名(冗余)',
  device_no VARCHAR(64) DEFAULT NULL COMMENT '考试设备编号',
  device_ip VARCHAR(64) DEFAULT NULL COMMENT '考试设备IP',
  consent_confirmed TINYINT(1) NOT NULL DEFAULT 0 COMMENT '考生是否签名确认告知同意',

  -- 兼容旧字段 / 扩展
  exam_id VARCHAR(64) DEFAULT NULL COMMENT '外部考试ID(兼容旧接口)',
  candidate_id VARCHAR(64) DEFAULT NULL COMMENT '考生ID(兼容旧接口)',
  meta JSON DEFAULT NULL COMMENT '扩展字段',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_session_no (session_no),
  KEY idx_started_at (started_at),
  KEY idx_source (source),
  KEY idx_candidate (candidate_id),
  KEY idx_exam (exam_id),
  KEY idx_user (user_id),
  KEY idx_user_no (user_no),
  KEY idx_ward (ward_id),
  KEY idx_dept (dept_id),
  KEY idx_hospital (hospital_id),
  KEY idx_paper (paper_id),
  KEY idx_batch (exam_batch),
  KEY idx_name (user_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='监控会话主表';

-- 2. 违规事件明细（每次预警一条）
CREATE TABLE IF NOT EXISTS violation_event (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  session_id BIGINT UNSIGNED NOT NULL COMMENT '关联 exam_session.id',
  event_time DECIMAL(10,2) NOT NULL COMMENT '事件在监控中的相对时间(秒)',
  event_code VARCHAR(64) NOT NULL COMMENT '事件代码(head_turn/face_missing...)',
  label VARCHAR(128) NOT NULL COMMENT '中文名称',
  severity TINYINT NOT NULL DEFAULT 1 COMMENT '1提示/2预警/3严重',
  score DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '风险分值',
  detail VARCHAR(512) DEFAULT NULL COMMENT '判定依据',
  snapshot VARCHAR(512) DEFAULT NULL COMMENT '截图文件路径',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_session (session_id),
  KEY idx_code (event_code),
  KEY idx_severity (severity),
  KEY idx_time (event_time),
  CONSTRAINT fk_event_session FOREIGN KEY (session_id)
    REFERENCES exam_session(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='违规事件明细';

-- 3. 违规类型统计（每种违规的次数与累计时长）
CREATE TABLE IF NOT EXISTS violation_stat (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  session_id BIGINT UNSIGNED NOT NULL COMMENT '关联 exam_session.id',
  event_code VARCHAR(64) NOT NULL COMMENT '违规代码',
  label VARCHAR(128) NOT NULL COMMENT '中文名称',
  count INT NOT NULL DEFAULT 0 COMMENT '触发次数',
  duration_sec DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT '累计违规时长(秒)',
  max_severity TINYINT NOT NULL DEFAULT 1 COMMENT '最高级别',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_session (session_id),
  KEY idx_code (event_code),
  CONSTRAINT fk_stat_session FOREIGN KEY (session_id)
    REFERENCES exam_session(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='违规类型统计';

-- 4. 风险样本（降采样，用于回放风险曲线/其他模块二次分析）
CREATE TABLE IF NOT EXISTS risk_sample (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  session_id BIGINT UNSIGNED NOT NULL COMMENT '关联 exam_session.id',
  sample_index INT NOT NULL COMMENT '采样序号',
  time_sec DECIMAL(10,2) NOT NULL COMMENT '相对时间(秒)',
  risk DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '风险指数',
  conditions JSON DEFAULT NULL COMMENT '活跃违规线索code数组',
  face_count INT NOT NULL DEFAULT 0 COMMENT '人脸数量',
  KEY idx_session (session_id),
  KEY idx_time (time_sec),
  CONSTRAINT fk_sample_session FOREIGN KEY (session_id)
    REFERENCES exam_session(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='风险样本(降采样)';

-- 5. 报告/产物文件登记
CREATE TABLE IF NOT EXISTS report_file (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  session_id BIGINT UNSIGNED NOT NULL COMMENT '关联 exam_session.id',
  file_type VARCHAR(32) NOT NULL COMMENT 'html/json/snapshot/video',
  file_path VARCHAR(512) NOT NULL COMMENT '文件路径',
  file_size BIGINT DEFAULT NULL COMMENT '文件大小(字节)',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_session (session_id),
  KEY idx_type (file_type),
  CONSTRAINT fk_file_session FOREIGN KEY (session_id)
    REFERENCES exam_session(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='报告与产物文件登记';
