"""开发标注，未获客户确认。只保存问题改写和出处，答案运行时从原始文件读取。"""

import re
from dataclasses import dataclass
from pathlib import Path

from rag_service.catalog import QueryContext
from rag_service.knowledge_catalog import (
    KnowledgeDocument, KnowledgeFragment, MemoryKnowledgeCatalog, Original, Passage,
)

CTX = QueryContext("evaluation", frozenset({"local"}), "snapshot")
# 照明、3D、镜头选型等主题及其公式整体留出。
HOLD = {4, 5, 9, 10, 12, 13, 14, 15, 16, 22, 25, 26, 28, 30, 35, 38, 39}
HOLD_F = {4, 7, 8, 9, 11, 13}
REWRITE = {
    1: "采集程序发现不了新接的工业相机，先检查哪里？",
    2: "设备运行一阵子就断连了，怎么定位问题？",
    3: "采集总缺帧，实际速度达不到标称值",
    4: "整幅画面太暗，先动增益合适吗？",
    5: "图片亮得一片白，该先调哪一项？",
    6: "输送带上的零件成像带着长尾，怎样消除？",
    7: "调来调去都无法合焦，需要更换高分辨率镜头吗？",
    8: "发出外部触发信号和实际拍照之间有时间差",
    9: "灯接上电却没有任何光，排故顺序是什么？",
    10: "提高产线速度以后频闪亮度不稳定",
    11: "条码有时能扫出来有时失败，先查什么？",
    12: "三维扫描表面全是飞点和毛刺",
    13: "三维重建出来的零件边缘像被挖掉了一块",
    15: "照片中心正常而四个角落发黑",
    16: "灯已开满却不够亮，怎么核对驱动器带载能力？",
    17: "换了更长的数据线后采集开始丢包",
    18: "引入神经网络后产线速度跟不上该怎样估算处理时间？",
    19: "看一百毫米宽的范围，要检出十分之一毫米的小疵点需要多少像素？",
    20: "生产周期用秒给出，怎样换成每秒采图数？",
    22: "反算焦距落在两款标准镜头中间，往大选还是往小选？",
    23: "每个像素代表的实际长度怎样影响测量精度？",
    24: "运动拍摄时曝光时长的上限取决于什么？",
    25: "远心成像估算清晰范围跟普通镜头有何不同？",
    27: "怎么看测量系统的能力比是否够用？",
    28: "脉冲照明的瞬间功率如何核对，怎样避免损坏灯？",
    29: "用标定板测得的单位像素尺寸跟理论值偏差很大",
    30: "改变工作距离以后，三维精度可以照搬样本手册的数值吗？",
    31: "求位置度时横向偏移和纵向偏移应该如何合成？",
    32: "多路画面拼在一起，独立随机误差如何累计？",
    37: "移动中做几何测量选逐行曝光还是同步曝光？",
    38: "表面细划伤和镀层不均的照明布置有什么区别？",
    39: "机器人抓取的三维传感器应随手移动还是固定安装？",
    40: "哪些视觉任务值得从规则算法切换到神经网络？",
}
CONFUSION = [
    (2, 3, "相机在线一段时间后整个连接中断，该排查什么？"),
    (3, 2, "连接一直正常，连续采集却丢帧，如何查瓶颈？"),
    (4, 5, "成像整体偏暗，先增加光照还是调增益？"),
    (5, 4, "整张图片过曝泛白，应该先降低照明吗？"),
    (6, 7, "静止清楚而移动时有拖影，怎样改善？"),
    (7, 6, "静止物体也对不准焦，先检查工作距离吗？"),
    (9, 10, "常亮灯上电后始终没有光，先怎么排查接线？"),
    (10, 9, "低速闪光正常，高速时明暗不定该核对什么？"),
    (12, 13, "点云表面飞点很多，怎样判断反光的影响？"),
    (13, 12, "三维边缘没有点云数据，是遮挡造成的吗？"),
    (15, 4, "只有画面四角暗，中间亮度正常，是靶面不匹配吗？"),
    (38, 4, "检查细小划伤时应怎样布置暗场打光？"),
    (18, 3, "深度学习推理时间超过节拍，如何核算算力？"),
    (21, 18, "2448×2048@98fps 的数据量能用 GigE 传完吗？"),
    (32, 31, "拼接多台相机后独立测量误差能直接相加吗？"),
    (27, 23, "公差与像素当量之比为什么至少要到十？"),
]
# 负例按领域分开，末尾标注是否留出及缺失依据。
NEG = [
    ("明天北京是否会下雨？", False, "天气"), ("怎样烤面包？", False, "烹饪"),
    ("如何编写钢琴曲？", False, "音乐"), ("月球绕地球多久？", True, "天文"),
    ("推荐一条杭州旅行路线", True, "旅行"), ("怎样种植番茄？", True, "园艺"),
    ("相机掉线时日志文件的精确路径是什么？", False, "日志定位"),
    ("当前车间交换机的管理员姓名是什么？", False, "现场信息"),
    ("这台相机的维修工单号是什么？", False, "工单"),
    ("这盏灯累计使用了多少小时？", True, "设备履历"),
    ("本产线昨天三维扫描的实际良率是多少？", True, "生产统计"),
    ("图像过曝时本厂强制提高光源亮度的规程编号是什么？", True, "反向操作且无规程"),
    ("F384 的出厂序列号是什么？", False, "型号档案"),
    ("MV-CL022-91GM 的库存还有多少？", False, "库存"),
    ("SR5220 的最新成交价格是多少？", True, "价格"),
    ("UHP-140 的质保截止日期是哪天？", True, "质保"),
]


@dataclass(frozen=True)
class Case:
    case_id: str
    question: str
    group: str
    location: str
    allowed: tuple[str, ...]
    forbidden: tuple[str, ...]
    hold: bool
    reason: str
    status: str = "开发标注"

    @property
    def reject(self) -> bool:
        return not self.allowed


def faq_cases(rows: tuple[KnowledgeFragment, ...]) -> list[Case]:
    out = []

    def add(i: int, q: str, group: str, bad: int = 0) -> None:
        f = rows[i - 1]
        deny = (f"Q{bad:03}",) if bad else ()
        out.append(Case(f"{group}-{f.fragment_id}", q, group, "FAQ/" + f.anchor, (f.fragment_id,),
                        deny, i in HOLD, f.section))

    for i, row in enumerate(rows, 1):
        add(i, row.section, "原题")
    for i, q in REWRITE.items():
        add(i, q, "改写")
    for i, bad, q in CONFUSION:
        add(i, q, "易混", bad)
    for i, (q, hold, reason) in enumerate(NEG, 1):
        out.append(Case(f"N{i:02}", q, "负例", "FAQ/Q001–040", (), tuple(f.fragment_id for f in rows),
                        hold, reason))
    return out


def load(root: Path, formula: bool = False) -> tuple[MemoryKnowledgeCatalog, list[Case]]:
    name = "计算公式规范_补充.md" if formula else "常见问答FAQ.md"
    lines = (root / name).read_text(encoding="utf8").splitlines()
    doc = KnowledgeDocument(document_id="spec" if formula else "faq", title=name, revision="local",
                            scope="local", batch="snapshot", kind="article" if formula else "faq",
                            applicability="general")
    rows, originals, cases = [], [], []
    pattern = r"## (F\d{2}) .+" if formula else r"### (Q\d{3}) .+"
    for i, heading in enumerate(lines):
        m = re.fullmatch(pattern, heading)
        if not m:
            continue
        key = m[1]
        if not formula and int(key[1:]) > 40:
            continue
        section = heading if formula else heading.split(" ", 2)[2]
        end = i + (6 if key == "F16" else 3)
        text = "\n".join(lines[i + 2:end])
        if not formula:
            if not text.startswith("**答**："):
                raise ValueError("FAQ结构变化")
            text = text.removeprefix("**答**：")
        anchor = f"第{i+1}至{end}行"
        f = KnowledgeFragment(scope=doc.scope, batch=doc.batch, document_id=doc.document_id, revision=doc.revision,
                              fragment_id=key, text=text, anchor=anchor, section=section)
        rows.append(f)
        originals.append(Original(scope=f.scope, batch=f.batch, document_id=f.document_id, revision=f.revision,
                                  fragment_id=key, passage=Passage(anchor, text, None, section)))
        if formula:
            cases.append(Case(key, key + " 怎么计算？", "公式", name + "/" + anchor, (key,), (),
                              int(key[1:]) in HOLD_F, heading))
    if len(rows) != (16 if formula else 40):
        raise ValueError("请核对资料版本")
    return MemoryKnowledgeCatalog((doc,), tuple(rows), tuple(originals)), cases or faq_cases(tuple(rows))
