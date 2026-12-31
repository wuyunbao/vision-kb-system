"""同源新表达、受控缺项与边界验证。开发标注，不参与策略决策或阈值选择。"""

from dataclasses import dataclass, replace
from pathlib import Path

from rag_service.knowledge_catalog import MemoryKnowledgeCatalog
from scripts.evaluation.cases import Case, load


@dataclass(frozen=True)
class Trial:
    case: Case
    catalog: MemoryKnowledgeCatalog
    supplement: tuple[str, ...] = ()
    insufficient: tuple[str, ...] = ()
    brands: tuple[str, ...] = ()


# 题目、主要来源、补充来源、不足依据、错误来源、受控撤除来源。空主要来源要求拒答。
LABELS = {
    "新表达": [
        ("驱动已装好可采集软件仍发现不了设备，如何检查网段？", "Q001", "", "Q017", "Q002", ""),
        ("外触发信号到实际曝光有延迟，应先查电路还是程序？", "Q008", "", "", "Q020", ""),
        ("同一张码有时扫不到，光照和焦点哪个先检查？", "Q011", "", "Q007", "Q009", ""),
        ("拉远设备以后网线越长越容易丢包，怎么选长度？", "Q017", "Q036", "", "Q018", ""),
        ("秒为单位的单件周期怎么反推每秒要拍几帧？", "Q020", "", "", "Q033", ""),
        ("视场除以像素得到的数值与实际测量能力有什么联系？", "Q023", "Q027", "", "Q031", ""),
        ("怎样从公差和像素当量判断能力比达标？", "Q027", "Q023", "", "Q026", ""),
        ("为避免脉冲烧灯，峰值功率如何从平均功率换算？", "Q028", "Q010", "", "Q016", ""),
        ("机械手在多个工位间抓取，三维相机放在哪里合适？", "Q039", "", "", "Q030", ""),
        ("规则能写得很清楚的检测有必要用深度学习吗？", "Q040", "", "Q018", "", ""),
    ],
    "故障辨析": [
        ("设备刚连上能拍照，过几分钟就掉线了", "Q002", "", "Q017", "Q001 Q003", ""),
        ("帧率上不去而且缺帧，先核对传输还是算法吞吐？", "Q003", "Q021", "Q018", "Q002", ""),
        ("传送带上零件有拖影，停下来拍就正常了", "Q006", "Q024", "Q037", "Q007", ""),
        ("调焦环拧到底还发虚，要先换镜头吗？", "Q007", "", "", "Q006", ""),
        ("图像过曝时先减光还是缩光圈？", "Q005", "", "", "Q004", ""),
        ("连续闪光速度加快后灯光强弱交替，先看哪些脉宽限制？", "Q010", "Q028", "", "Q009", ""),
        ("工件边界有一片点云空洞，是视场没覆盖吗？", "Q013", "", "", "Q012", ""),
    ],
    "困难负例": [
        ("相机掉线后客户端会自动重试多少次？", "", "", "Q002", "", ""),
        ("采集丢帧时固件内部队列的默认深度是多少？", "", "", "Q003", "", ""),
        ("频闪峰值功率超限时控制器报警代码是多少？", "", "", "Q010 Q028", "", ""),
        ("全局快门的像素电路有几个晶体管？", "", "", "Q037", "", ""),
        ("标定板最近一次检定证书编号是什么？", "", "", "Q029", "", ""),
    ],
    "目标缺失": [
        ("相机连上后隔一会儿就掉线，怎么排查？", "", "", "Q001 Q003", "", "Q002"),
        ("镜头和机身的卡口装不上怎么办？", "", "", "Q015", "", "Q014"),
        ("焦距落在相邻两档之间，标准镜头取大档还是小档？", "", "", "Q025", "", "Q022"),
        ("机器人抓取时三维相机安装在机械臂还是机架上？", "", "", "Q030", "", "Q039"),
    ],
    "公式交叉": [
        ("请给出Ｆ０６的表达式", "F06", "", "", "F03", ""),
        ("请问 F08 的计算式是什么？", "F08", "", "", "F07", ""),
        ("F03 怎么计算？", "Q003", "", "", "", ""),
        ("F16 怎么计算？", "", "", "Q003", "", ""),
        ("F06 怎么计算？", "Q006", "", "", "", ""),
        ("F11 怎么计算？", "", "", "Q006", "", ""),
    ],
    "品牌型号": [
        ("Turing F1024 实际帧率是多少？", "", "", "Q020", "", ""),
        ("F384 支持外触发吗？", "", "", "Q008", "", ""),
        ("MV-CL022-91GM 镜头卡口的尺寸图", "", "", "Q014", "", ""),
        ("工业相机的控制板电流是多少？", "", "", "Q009", "", ""),
    ],
}


def trials(root: Path) -> list[Trial]:
    faq, _ = load(root)
    formulas, _ = load(root, True)
    out = []
    for group, labels in LABELS.items():
        for q, target, extra, weak, wrong, remove in labels:
            data = formulas if target.startswith("F") else faq
            subset = (target or weak) if group == "公式交叉" and data is faq else ""
            if subset or remove:
                data = replace(data, originals=tuple(
                    o for o in data.originals if o.fragment_id != remove and (not subset or o.fragment_id == subset)))
            ids = (target or weak or wrong).split()
            locator = ",".join(f.fragment_id + "/" + f.anchor for f in data.fragments if f.fragment_id in ids)
            reason = f"核对{group}目标，撤除 {remove or '无'}，限定 {subset or '全组'}"
            c = Case(f"V{len(out)+1:02}", q, group, locator, tuple(target.split()), tuple(wrong.split()),
                     True, reason)
            out.append(Trial(c, data, tuple(extra.split()), tuple(weak.split())))
    return out + brand_trials(faq)


def brand_trials(faq: MemoryKnowledgeCatalog) -> list[Trial]:
    docs, rows, originals = [], [], []
    for key, brand in (("h", "hikvision"), ("b", "basler")):
        d = replace(faq.documents[0], document_id=key, applicability="specific", brand_ids=(brand,))
        # 受控权限标签，仅用于验证筛选，不表示厂商专属结论。
        f = replace(faq.fragments[1], document_id=key, fragment_id=key, evidence_id="ev_" + key)
        o = replace(faq.originals[1], document_id=key, fragment_id=key)
        docs.append(d)
        rows.append(f)
        originals.append(o)
    data = MemoryKnowledgeCatalog(tuple(docs), tuple(rows), tuple(originals))
    return [Trial(Case("brand-" + key, rows[0].section, "品牌型号", "FAQ/Q002", (key,), (other,),
                       True, "受控品牌范围"), data, brands=(brand,))
            for key, other, brand in (("h", "b", "hikvision"), ("b", "h", "basler"))]
