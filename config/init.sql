-- 机器视觉智能问答与选型系统 - PostgreSQL 初始化脚本
-- 由 postgres:16-alpine 容器首次启动时自动执行

-- 审计日志：记录每次工具调用（含异常调用）与方案生成结果
CREATE TABLE IF NOT EXISTS audit_logs (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    question TEXT,
    tool_name TEXT NOT NULL,
    tool_args JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_fields JSONB NOT NULL DEFAULT '[]'::jsonb,
    result_summary TEXT,
    solution_json JSONB,
    solution_category TEXT NOT NULL DEFAULT '未分类',
    user_email TEXT NOT NULL DEFAULT '',
    issue_category TEXT NOT NULL DEFAULT '',
    review_note TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (review_status IN ('pending', 'approved', 'rejected')),
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_tool_created
    ON audit_logs (tool_name, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_review_status
    ON audit_logs (review_status);
CREATE INDEX IF NOT EXISTS idx_audit_logs_solution_category
    ON audit_logs (solution_category);
CREATE INDEX IF NOT EXISTS idx_audit_logs_user_email
    ON audit_logs (user_email);

-- 管理员后台维护操作日志（记录权限、权重、词表、分类、复核上传等变更留痕）
CREATE TABLE IF NOT EXISTS admin_operation_logs (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    operator_email TEXT NOT NULL DEFAULT 'admin',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_admin_op_logs_created
    ON admin_operation_logs (created_at DESC);

-- 最小示例硬件参数表（相机）；后续可扩展镜头、光源、工控机等表
-- 价格仅允许档位（经济/主流/高端），禁止存储具体金额单价
CREATE TABLE IF NOT EXISTS hardware_cameras (
    id SERIAL PRIMARY KEY,
    brand TEXT NOT NULL,
    model TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT '工业相机',
    sensor_format TEXT,
    pixel_size_um NUMERIC(6, 3),
    resolution_w INTEGER,
    resolution_h INTEGER,
    max_fps NUMERIC(7, 2),
    interface TEXT,
    lens_mount TEXT,
    price_tier TEXT NOT NULL CHECK (price_tier IN ('经济', '主流', '高端')),
    dimensions_mm TEXT,
    drawing_path TEXT,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_hardware_cameras_category
    ON hardware_cameras (category);

-- 硬件选型权重配置表（数据库可配置，避免硬编码在 Python 业务代码中）
CREATE TABLE IF NOT EXISTS selection_weights (
    weight_key TEXT PRIMARY KEY,
    weight_value NUMERIC(5, 3) NOT NULL CHECK (weight_value >= 0 AND weight_value <= 1),
    description TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO selection_weights (weight_key, weight_value, description) VALUES
    ('resolution', 0.400, '分辨率满足度权重'),
    ('fps',        0.200, '最大帧率权重'),
    ('price',      0.200, '价格档位偏好权重（经济/主流/高端）'),
    ('compat',     0.200, '接口与配件兼容性权重')
ON CONFLICT (weight_key) DO NOTHING;

INSERT INTO hardware_cameras (
    brand, model, category, sensor_format, pixel_size_um,
    resolution_w, resolution_h, max_fps, interface, lens_mount,
    price_tier, dimensions_mm, drawing_path, notes
) VALUES
    ('海康机器人/Hikrobot', 'MV-CA050-10GC', '工业相机', '1/2.5"', 3.450,
     2448, 2048, 23.50, 'GigE', 'C-Mount', '主流',
     '29 x 29 x 42', '/drawings/hikrobot_MV-CA050-10GC.svg',
     '常规面阵工业相机，适合电子与包装表面缺陷检测'),
    ('华睿科技/Huaray', 'A5501CG20', '工业相机', '2/3"', 3.450,
     2448, 2048, 20.00, 'GigE', 'C-Mount', '经济',
     '29 x 29 x 41', '/drawings/huaray_A5501CG20.svg',
     '经济型 GigE 面阵相机，适合中小视场定位与缺陷检测'),
    ('大恒图像/Daheng', 'MER2-503-36U3C', '工业相机', '2/3"', 3.450,
     2448, 2048, 36.00, 'USB3', 'C-Mount', '经济',
     '29 x 29 x 29', '/drawings/daheng_MER2-503-36U3C.svg',
     'USB3 接口高速面阵相机，适合桌面式检测工位'),
    ('巴斯勒/Basler', 'acA2500-14gm', '工业相机', '1/2.5"', 2.200,
     2592, 1944, 14.00, 'GigE', 'C-Mount', '高端',
     '42 x 29 x 29', '/drawings/basler_acA2500-14gm.svg',
     '高像元密度工业相机，适合高精度尺寸测量')
ON CONFLICT (model) DO NOTHING;
