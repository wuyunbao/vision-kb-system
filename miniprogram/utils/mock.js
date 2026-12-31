// Mock 数据层：无后端时完整跑通「表单录入 → 对话 → 方案查看」主流程
// 与真实 /api/v1/vision/* 返回结构保持一致（{ code, message, data }）

const DELAY = 220;

function respond(data, code, message) {
  return new Promise((resolve) => {
    setTimeout(() => resolve({ code: code || 0, message: message || 'ok', data: data }), DELAY);
  });
}

const SCHEMA = {
  scene_modes: [
    { value: '2d_area', label: '2D 面阵检测/测量' },
    { value: 'linescan', label: '线阵/旋转线扫' },
    { value: '3d_profile', label: '3D 轮廓与定位' },
    { value: 'multi_station', label: '多工位复合方案' }
  ],
  task_categories: ['表面缺陷检测', '尺寸测量', '定位引导', '有无判断', '读码识别'],
  geometries: [
    { value: 'flat', label: '平面/板材/PCB' },
    { value: 'cylinder_shaft', label: '轴棒/圆柱类（旋转线扫）' },
    { value: 'disc_ring_hybrid', label: '盘环/刹车盘类（端面面阵+圆周线阵）' },
    { value: 'multi_face_box', label: '多面箱体/壳体（多相机正交）' },
    { value: 'continuous_web', label: '大幅面连续卷材/薄膜' },
    { value: 'deep_bin_3d', label: '深筐散乱/3D 高度工件' }
  ],
  materials: [
    { value: 'diffuse_metal', label: '漫反射金属/铸件' },
    { value: 'specular_metal', label: '高反光/镜面金属' },
    { value: 'glass_transparent', label: '玻璃/透明件' },
    { value: 'plastic_rubber', label: '塑料/橡胶件' },
    { value: 'carton_film', label: '纸箱/麻袋/薄膜织物' }
  ],
  price_tiers: ['经济', '主流', '高端'],
  solution_categories: ['表面缺陷检测', '尺寸测量', '定位引导', '读码识别', '3D轮廓/拆垛', '多工位复合方案', '未分类'],
  brands: [
    '海康威视/hikvision', '大华/dahua', '奥普特/OPT', '梅卡曼德/MechMind', '巴斯勒/Basler',
    '深视/SSZN', '大恒/Daheng', '艾睿/Raythink', '长步道/CHIOPT', '奥陶纪/ordovision',
    '视清/coolens', '灿锐/canrill', '纬朗/VLight', '嘉励/jiali'
  ]
};

const SOLUTIONS = [
  {
    id: 101,
    created_at: '2026-12-29 10:20:00',
    category: '表面缺陷检测',
    title: '金属电源外壳表面划痕检测方案',
    summary: '单工位龙门顶置成像，环形明场突出表面划痕与压伤；FOV 120×90 mm、最小缺陷 0.15 mm，过采样系数 3。',
    review_status: 'approved',
    html_url: 'http://localhost:8000/exports/mock-single-station.html',
    docx_url: 'http://localhost:8000/exports/mock-single-station.docx',
    xlsx_url: 'http://localhost:8000/exports/mock-single-station.xlsx',
    pptx_url: 'http://localhost:8000/exports/mock-single-station.pptx'
  },
  {
    id: 102,
    created_at: '2026-12-28 16:05:00',
    category: '多工位复合方案',
    title: '刹车盘端面与圆周双工位复合视觉检测方案',
    summary: '端面工位采用平行背光+双远心测量孔位，圆周工位采用旋转轴+线阵线扫完成 360° 展开检测。',
    review_status: 'approved',
    html_url: 'http://localhost:8000/exports/mock-dual-station.html',
    docx_url: null,
    xlsx_url: null,
    pptx_url: 'http://localhost:8000/exports/mock-dual-station.pptx'
  },
  {
    id: 103,
    created_at: '2026-12-27 09:40:00',
    category: '表面缺陷检测',
    title: '轴棒外圆表面旋转线扫检测方案',
    summary: '旋转轴带动轴棒匀速转动，编码器同步线阵相机行触发，线光源掠射照明突出划痕与磕碰。',
    review_status: 'pending',
    html_url: 'http://localhost:8000/exports/mock-shaft.html',
    docx_url: null,
    xlsx_url: null,
    pptx_url: null
  }
];

const SOLUTION_DETAILS = {
  101: {
    title: SOLUTIONS[0].title,
    customer: '示例客户',
    summary: SOLUTIONS[0].summary,
    requirements: ['检测金属外壳表面划痕、压伤、脏污', '最小缺陷 0.15 mm，视野 120×90 mm', '节拍 ≥ 30 件/分钟'],
    formula_results: [
      { formula_id: 'F01', name: '所需像素（单边）', formatted: '2400 px', result: 2400, unit: 'px', message: 'FOV 120 × k 3 ÷ 0.15 = 2400 px' },
      { formula_id: 'F04', name: '焦距', formatted: '25.00 mm', result: 25, unit: 'mm', message: 'WD 300 × 靶面 11.1 ÷ FOV 120 ≈ 27.75 mm，向下取档 25 mm 并回代复核 FOV' },
      { formula_id: 'F05', name: '像素当量', formatted: '0.050000 mm/px', result: 0.05, unit: 'mm/px', message: 'FOV 120 ÷ 2400 = 0.050000 mm/px' }
    ],
    selected_hardware: [
      { category: '工业相机', brand: '海康威视/hikvision', model: 'MV-CA050-12GM', reason: '500 万像素满足 F01 ≥ 2400 px，GigE 接口通用', price_tier: '主流' },
      { category: '工业镜头', brand: '长步道/CHIOPT', model: 'FA 25mm 示例镜头', reason: '焦距取档 25 mm，工作距离 300 mm 可合焦', price_tier: '主流' },
      { category: '光源', brand: '奥普特/OPT', model: '环形明场光源 示例', reason: '环形明场突出表面划痕与压伤对比度', price_tier: '经济' }
    ],
    bom: [
      { category: '工业相机', brand: '海康威视/hikvision', model: 'MV-CA050-12GM', quantity: 1, key_params: '500 万像素 / GigE / 全局快门', price_tier: '主流' },
      { category: '工业镜头', brand: '长步道/CHIOPT', model: 'FA 25mm 示例镜头', quantity: 1, key_params: 'C 口 / 焦距 25 mm / 像面 ≥ 11 mm', price_tier: '主流' },
      { category: '光源', brand: '奥普特/OPT', model: '环形明场光源 示例', quantity: 1, key_params: '白光 / 环形明场', price_tier: '经济' },
      { category: '光源控制器', brand: '奥普特/OPT', model: '2 通道控制器 示例', quantity: 1, key_params: '支持频闪触发', price_tier: '经济' },
      { category: '工控机', brand: '', model: '参数库未收录', quantity: 1, key_params: '参数库未收录', price_tier: '参数库未收录' }
    ],
    layout: { fov_mm: 120, working_distance_mm: 300, lighting_method: '环形明场', notes: '龙门顶置安装，工件到位触发拍照' },
    compatibility: {
      verdict: 'pass', allow_selection: true, conflicts: [], missing_attrs: [], skipped_rules: [],
      rules_checked: 0, source: 'mock', summary: 'Mock 示例：兼容校验通过'
    },
    workflow_steps: ['上料到位', '环形光频闪采图', '畸变校正与 ROI 分割', '划痕/压伤检测', '公差良率判定', 'PLC 剔除与追溯'],
    notes: ['工控机品类参数库未收录，需人工补录后再核价', '价格仅展示档位，不展示具体金额'],
    html_url: SOLUTIONS[0].html_url,
    docx_url: SOLUTIONS[0].docx_url,
    xlsx_url: SOLUTIONS[0].xlsx_url,
    pptx_url: SOLUTIONS[0].pptx_url
  },
  102: {
    title: SOLUTIONS[1].title,
    customer: '示例客户',
    summary: SOLUTIONS[1].summary,
    requirements: ['端面孔位与轮廓尺寸测量', '圆周外圆 360° 划痕检测', '双工位同步节拍触发'],
    formula_results: [
      { formula_id: 'F01', name: '所需像素（单边）', formatted: '1758 px', result: 1758, unit: 'px', message: 'FOV 29.3 × 3 ÷ 0.05 = 1758 px' },
      { formula_id: 'F04', name: '焦距', formatted: '65.00 mm', result: 65, unit: 'mm', message: '远心镜头按倍率与靶面复核' },
      { formula_id: 'B04', name: '线扫行频', formatted: '2.40 kHz', result: 2.4, unit: 'kHz', message: '旋转线速度 ÷ 像元当量' }
    ],
    selected_hardware: [
      { category: '工业相机', brand: '巴斯勒/Basler', model: 'a2A2440-98g5m', reason: '端面高分辨率测量', price_tier: '高端' },
      { category: '工业镜头', brand: '长步道/CHIOPT', model: '双远心镜头 示例', reason: '低畸变、恒定倍率', price_tier: '高端' },
      { category: '工业相机', brand: '海康威视/hikvision', model: 'MV-CL041 线阵示例', reason: '圆周展开线扫', price_tier: '主流' }
    ],
    bom: [
      { category: '工业相机', brand: '巴斯勒/Basler', model: 'a2A2440-98g5m', quantity: 1, key_params: '5GigE / 高分辨率', price_tier: '高端' },
      { category: '工业镜头', brand: '长步道/CHIOPT', model: '双远心镜头 示例', quantity: 1, key_params: '双远心 / 低畸变', price_tier: '高端' },
      { category: '光源', brand: '奥普特/OPT', model: '平行背光 示例', quantity: 1, key_params: '平行背光', price_tier: '主流' },
      { category: '工业相机', brand: '海康威视/hikvision', model: 'MV-CL041 线阵示例', quantity: 1, key_params: '10GigE / 线阵', price_tier: '主流' },
      { category: '光源', brand: '纬朗/VLight', model: '高亮线光源 示例', quantity: 1, key_params: '高亮线光', price_tier: '主流' }
    ],
    layout: { fov_mm: 29.3, working_distance_mm: 65, lighting_method: '平行背光 + 线光源', notes: '双工位由同一 PLC 节拍触发，旋转轴编码器同步行触发' },
    compatibility: {
      verdict: 'warning', allow_selection: true,
      conflicts: [{
        rule_id: 'L-202', code: 'W-304', severity: 'warning', title: '背光不适用于表面缺陷检测',
        message: '任务类型为缺陷检测时使用背光，仅能观察轮廓/透射特征，表面划痕与脏污对比度不足。',
        suggestion: '表面缺陷改用暗场/同轴等反射照明；背光源仅保留给端面孔位轮廓测量工位。',
        involved: ['平行背光 示例']
      }],
      missing_attrs: [], skipped_rules: [], rules_checked: 0, source: 'mock',
      summary: '阻断 0 项 / 告警 1 项 / 跳过 0 条规则'
    },
    workflow_steps: ['上料到位', '双工位同步采图', '畸变与 ROI 预处理', '亚像素测量+划痕检测', '公差良率判定', 'PLC 剔除与存档'],
    notes: ['价格仅展示档位，不展示具体金额', '示例数据，实际型号以参数库为准'],
    html_url: SOLUTIONS[1].html_url,
    docx_url: null,
    xlsx_url: null,
    pptx_url: SOLUTIONS[1].pptx_url
  },
  103: {
    title: SOLUTIONS[2].title,
    customer: '示例客户',
    summary: SOLUTIONS[2].summary,
    requirements: ['轴棒外圆 360° 表面划痕/磕碰检测', '最小缺陷 0.05 mm', '轴长 300 mm'],
    formula_results: [
      { formula_id: 'F01', name: '所需像素（单边）', formatted: '4800 px', result: 4800, unit: 'px', message: 'FOV 80 × 3 ÷ 0.05 = 4800 px' },
      { formula_id: 'B04', name: '线扫行频', formatted: '3.60 kHz', result: 3.6, unit: 'kHz', message: '旋转线速度 ÷ 像元当量' }
    ],
    selected_hardware: [
      { category: '工业相机', brand: '海康威视/hikvision', model: 'MV-CL041 线阵示例', reason: '线扫成像', price_tier: '主流' },
      { category: '工业镜头', brand: '长步道/CHIOPT', model: '线扫镜头 示例', reason: '线扫专用', price_tier: '主流' },
      { category: '光源', brand: '纬朗/VLight', model: '高亮线光源 示例', reason: '掠射照明突出划痕', price_tier: '主流' }
    ],
    bom: [
      { category: '工业相机', brand: '海康威视/hikvision', model: 'MV-CL041 线阵示例', quantity: 1, key_params: '10GigE / 线阵', price_tier: '主流' },
      { category: '工业镜头', brand: '长步道/CHIOPT', model: '线扫镜头 示例', quantity: 1, key_params: '线扫镜头', price_tier: '主流' },
      { category: '光源', brand: '纬朗/VLight', model: '高亮线光源 示例', quantity: 1, key_params: '高亮线光', price_tier: '主流' },
      { category: '旋转机构', brand: '', model: '参数库未收录', quantity: 1, key_params: '参数库未收录', price_tier: '参数库未收录' }
    ],
    layout: { fov_mm: 80, working_distance_mm: 180, lighting_method: '高亮线光源', notes: '旋转线速度与行频严格同步' },
    compatibility: {
      verdict: 'pass', allow_selection: true, conflicts: [], missing_attrs: ['硬件参数库未接入，部分规则跳过'],
      skipped_rules: [], rules_checked: 0, source: 'mock', summary: 'Mock 示例：兼容预检通过'
    },
    workflow_steps: ['轴棒上料夹紧', '旋转轴启动并同步编码器', '线阵相机+线光源线扫', '圆柱展开与拼接', '划痕/尺寸检测', '下料分选'],
    notes: ['旋转机构参数库未收录，需人工确认', '价格仅展示档位，不展示具体金额'],
    html_url: SOLUTIONS[2].html_url,
    docx_url: null,
    xlsx_url: null,
    pptx_url: null
  }
};

function parseQuery(path) {
  const query = {};
  const idx = path.indexOf('?');
  if (idx < 0) return query;
  path.slice(idx + 1).split('&').forEach((pair) => {
    if (!pair) return;
    const parts = pair.split('=');
    query[decodeURIComponent(parts[0])] = decodeURIComponent(parts[1] || '');
  });
  return query;
}

function chatReply(data) {
  const text = String((data && data.message) || '');
  const params = (data && (data.requirement || data.structured_params)) || null;
  const conversationId = (data && data.conversation_id) || 'mock-conv-001';
  const base = { conversation_id: conversationId, model: 'mock-deepseek', verdict: 'feasible' };

  if (/诗|天气|股票|翻译|小说|菜谱/.test(text)) {
    return Object.assign(base, {
      verdict: 'out_of_scope',
      model: 'deterministic-guardrail',
      reply_markdown: '该问题不属于工业机器视觉选型范围。请描述您的检测/测量需求，例如：工件材质、视野 FOV、最小缺陷、工作距离、运动速度与节拍。'
    });
  }

  if (params) {
    const missing = [];
    if (!params.fov_x_mm) missing.push('视野宽度 FOV_X (mm)');
    if (!params.min_defect_mm && !params.tolerance_mm) missing.push('最小缺陷 / 公差 (mm)');
    if (missing.length) {
      return Object.assign(base, {
        verdict: 'missing_params',
        reply_markdown: '已收到结构化需求，但还缺少以下关键参数，无法进入选型计算（不会用默认值猜测）：\n' +
          missing.map((m) => '· ' + m).join('\n') +
          '\n请补充后重新提交，或直接在下方继续对话。'
      });
    }
    const fov = Number(params.fov_x_mm);
    const defect = Number(params.min_defect_mm || params.tolerance_mm);
    const k = 3;
    const pixels = Math.ceil((fov * k) / defect);
    return Object.assign(base, {
      solution_id: 101,
      reply_markdown: '## 选型结论\n' +
        '· F01 所需像素：' + fov + ' × ' + k + ' ÷ ' + defect + ' = **' + pixels + ' px**（单边）\n' +
        '· 推荐相机：海康威视/hikvision MV-CA050-12GM（500 万像素，满足 ≥ ' + pixels + ' px）\n' +
        '· 推荐镜头：长步道/CHIOPT FA 25mm（焦距向下取档并回代复核 FOV）\n' +
        '· 推荐光源：奥普特/OPT 环形明场（突出表面划痕）\n' +
        '· 价格档位：主流 / 主流 / 经济（不展示具体金额）\n' +
        '已生成 01~06 方案，可点击下方「查看方案」或到「方案库」查看完整内容。'
    });
  }

  if (/光源|打光|照明/.test(text)) {
    return Object.assign(base, {
      reply_markdown: '打光建议（需结合工件材质与缺陷类型确认）：\n' +
        '· 高反光/镜面金属：优先同轴光或穹顶光，避免环形明场镜面眩光\n' +
        '· 表面划痕/凹凸：低角度暗场条形光，掠射照明提高对比度\n' +
        '· 轮廓/尺寸测量：平行背光（远心镜头需配平行光）\n' +
        '· 线扫/卷材：高亮线光源，需与行频同步\n请补充工件材质、最小缺陷与工作距离，我可进一步给出具体配置。'
    });
  }

  if (/像素|F01|公式|焦距|FOV/i.test(text)) {
    return Object.assign(base, {
      reply_markdown: '参数核算口径（确定性公式，不做估算）：\n' +
        '· F01 所需像素：N = FOV × k ÷ d_min，k 仅允许 3 / 5 / 10，向上取整\n' +
        '· F04 焦距：f = WD × 靶面尺寸 ÷ FOV，按标准焦段向下取档并回代复核实际 FOV\n' +
        '· F05 像素当量：E = FOV ÷ 像素数（6 位小数）\n' +
        '请告诉我 FOV、最小缺陷/公差、工作距离，我可直接代入计算。'
    });
  }

  return Object.assign(base, {
    verdict: 'missing_params',
    reply_markdown: '为了给出可落地的方案，请补充：\n' +
      '1. 方案形态（2D 面阵 / 线扫 / 3D / 多工位）\n' +
      '2. 视野 FOV (mm) 与最小缺陷或公差 (mm)\n' +
      '3. 工作距离 WD (mm)、工件材质、运动速度与节拍\n' +
      '也可以先到「需求录入」页填写结构化表单后提交。'
  });
}

function handle(path, method, data) {
  const cleanPath = path.split('?')[0];
  const query = parseQuery(path);
  if (cleanPath === '/api/v1/vision/schema' && method === 'GET') {
    return respond(SCHEMA);
  }
  if (cleanPath === '/api/v1/vision/chat' && method === 'POST') {
    return respond(chatReply(data || {}));
  }
  if (cleanPath === '/api/v1/vision/conversations' && method === 'GET') {
    return respond({ total: 1, items: [{ id: 'mock-conv-001', title: 'Mock 对话示例', updated_at: '2026-12-29 10:20:00' }] });
  }
  if (/^\/api\/v1\/vision\/conversations\/[^/]+$/.test(cleanPath) && method === 'GET') {
    return respond({ id: cleanPath.split('/').pop(), messages: [] });
  }
  if (cleanPath === '/api/v1/vision/solutions' && method === 'GET') {
    const keyword = (query.keyword || '').toLowerCase();
    const category = query.category || '';
    const items = SOLUTIONS.filter((item) => {
      const hitCategory = !category || item.category === category;
      const hitKeyword = !keyword || item.title.toLowerCase().indexOf(keyword) >= 0 || item.summary.toLowerCase().indexOf(keyword) >= 0;
      return hitCategory && hitKeyword;
    });
    return respond({ total: items.length, items: items });
  }
  const detailMatch = cleanPath.match(/^\/api\/v1\/vision\/solutions\/(\d+)$/);
  if (detailMatch && method === 'GET') {
    const id = Number(detailMatch[1]);
    if (!SOLUTION_DETAILS[id]) return respond(null, 4041, '方案不存在');
    return respond({ id: id, created_at: '2026-12-29 10:20:00', category: SOLUTIONS.filter((s) => s.id === id)[0].category, review_status: 'approved', solution: SOLUTION_DETAILS[id] });
  }
  if (cleanPath === '/api/v1/vision/compatibility/check' && method === 'POST') {
    // 预留接口 Mock：真实后端落地后返回结构不变（verdict / conflicts / missing_attrs / summary）
    return respond({
      verdict: 'pass',
      allow_selection: true,
      conflicts: [],
      missing_attrs: ['Mock 模式未接入参数库，仅返回占位结果'],
      skipped_rules: [],
      rules_checked: 0,
      source: 'mock-miniprogram',
      summary: 'Mock 兼容预检通过（未执行真实规则）'
    });
  }
  return respond(null, 4041, 'Mock 未实现该接口：' + method + ' ' + cleanPath);
}

module.exports = { handle, SCHEMA, SOLUTIONS };
