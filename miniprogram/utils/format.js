// 轻量文本与格式化工具（无第三方依赖）

// 把 Markdown 回复转为小程序纯文本可读形式（去掉 #、**、` 等标记，保留换行与列表符号）
function plainText(markdown) {
  let text = String(markdown || '');
  text = text.replace(/```[\s\S]*?```/g, (block) => block.replace(/```[a-zA-Z]*\n?/g, '').replace(/```/g, ''));
  text = text.replace(/^#{1,6}\s*/gm, '');
  text = text.replace(/\*\*(.+?)\*\*/g, '$1');
  text = text.replace(/`([^`]+)`/g, '$1');
  text = text.replace(/^\s*[-*]\s+/gm, '· ');
  return text.trim();
}

function pad(num) {
  return num < 10 ? '0' + num : '' + num;
}

function formatTime(date) {
  const d = date instanceof Date ? date : new Date(date || Date.now());
  return pad(d.getHours()) + ':' + pad(d.getMinutes());
}

// 把结构化需求转成一条可读消息（仅拼接用户已填字段，不补默认值）
function buildRequirementSummary(req) {
  const labels = [
    ['scene_mode', '方案形态'],
    ['task_type', '检测任务'],
    ['fov_x_mm', 'FOV 宽(mm)'],
    ['fov_y_mm', 'FOV 高(mm)'],
    ['min_defect_mm', '最小缺陷(mm)'],
    ['tolerance_mm', '公差带(mm)'],
    ['wd_mm', '工作距离(mm)'],
    ['motion_speed_mm_s', '运动速度(mm/s)'],
    ['takt_s', '节拍(s/件)'],
    ['material', '材质'],
    ['price_tier', '价格档位']
  ];
  const parts = [];
  labels.forEach(([key, label]) => {
    const value = req[key];
    if (value !== null && value !== undefined && value !== '') {
      parts.push(label + '：' + value);
    }
  });
  if (req.raw_question) {
    parts.push('补充描述：' + req.raw_question);
  }
  return '请根据我提交的结构化需求进行参数核对、公式计算与 14 品牌硬件选型：\n' + parts.join('\n');
}

module.exports = { plainText, formatTime, buildRequirementSummary };
