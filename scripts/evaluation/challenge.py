"""策略冻结后的追加同源验证。与首轮38条分别统计，不能据此调整规则。"""

import argparse
import ipaddress
import json
import socket
from dataclasses import replace
from pathlib import Path

from rag_service.embedding_client import EmbeddingConfig
from scripts.evaluation.cases import Case, load
from scripts.evaluation.compare import compare, report
from scripts.evaluation.validation import Trial

# 问题、主依据、补充依据、不足依据、明确干扰、控制范围。
SAMPLES = {
    "改写": [
        ("怎样给小缺陷留够横向像素，光看得见和要做判定一样吗？", "Q019", "Q034", "", "", ""),
        ("镜头像差造成边界压缩，畸变是负值时预留视场该取什么符号？", "Q026", "", "", "", ""),
        ("两个方向都有偏移时，位置度用半径还是直径报告？", "Q031", "", "", "Q032", ""),
        ("多个视野合成一幅图时，随机误差随相机数量怎样变化？", "Q032", "", "", "Q031", ""),
        ("用标定板标出来的像素当量偏离设计值很多，该查哪里？", "Q029", "Q023", "", "", ""),
        ("标称三维精度按距离外推的结果能写进验收结论吗？", "Q030", "", "", "", ""),
        ("成像芯片的英寸标法能直接按每英寸二十五点四毫米转换吗？", "Q035", "", "", "", ""),
        ("同一块板上同时找压痕和凸起，可以组合哪些照明方式？", "Q038", "", "", "Q004", ""),
        ("怎样估计传统算法裁剪到感兴趣区以后的耗时？", "Q033", "Q018", "", "", ""),
        ("挑数据传输接口时，要先看线长还是先算数据吞吐？", "Q036", "Q017", "", "", ""),
    ],
    "辨析": [
        ("调光后中央亮度合适，只有边角黑，应该看镜头覆盖还是灯？", "Q015", "", "", "Q004", ""),
        ("面阵设备提示掉线，换外接电源有帮助吗？", "Q002", "", "", "Q001", ""),
        ("相机没有断开但丢帧严重，排查时先算哪种带宽？", "Q003", "Q021", "", "Q002", ""),
        ("光源已经通电但没有亮起来，应该先量供电还是调曝光？", "Q009", "", "", "Q005", ""),
        ("镜面件扫描出现很多离群飞点，需要直接换精度更高的设备吗？", "Q012", "", "", "Q013", ""),
        ("快门时间拉长以后移动零件边界拖影，怎样处理？", "Q006", "Q024", "", "Q007", ""),
    ],
    "细节负例": [
        ("工业相机掉线后网口指示灯具体闪几下？", "", "", "Q002", "", ""),
        ("发生丢帧后使用哪个菜单导出诊断数据包？", "", "", "Q003", "", ""),
        ("频闪控制器的接线端子螺丝要拧到多大扭矩？", "", "", "Q010", "", ""),
        ("工厂这块标定板上次是谁负责校验的？", "", "", "Q029", "", ""),
        ("测量能力比不达标时客户要求的罚款比例是多少？", "", "", "Q027", "", ""),
        ("这台相机每次曝光后寄存器的地址是多少？", "", "", "Q024", "", ""),
    ],
    "撤除": [
        ("读码率反复波动应该先检查哪些项目？", "", "", "Q007", "", "Q011"),
        ("多台相机拼接之后独立随机误差是简单相加吗？", "", "", "Q031", "", "Q032"),
        ("固定上料的三维抓取相机装在哪一侧更合适？", "", "", "Q030", "", "Q039"),
    ],
    "公式": [
        ("请列出 F13 的计算表达式", "F13", "", "", "F12", ""),
        ("给出 F15 算式", "F15", "", "", "F14", ""),
        ("请列出 F16 的计算方法", "", "", "Q003", "", "only"),
    ],
    "型号": [
        ("a2A2440-98g5 的具体像元尺寸是多少？", "", "", "Q035", "", ""),
        ("MV-LE100-500W24-1ED 支持哪些远程控制指令？", "", "", "Q008", "", ""),
    ],
}


def groups(root: Path) -> list[list[Trial]]:
    faq, _ = load(root)
    formula, _ = load(root, True)
    grouped: dict[int, list[Trial]] = {}
    index = 0
    for label, items in SAMPLES.items():
        for question, target, extra, weak, wrong, control in items:
            index += 1
            data = formula if target.startswith("F") else faq
            if control:
                data = replace(data, originals=tuple(o for o in data.originals
                                                     if (o.fragment_id == weak if control == "only"
                                                         else o.fragment_id != control)))
            origin = next(f for f in data.fragments if f.fragment_id == (target or weak))
            c = Case(f"S{index:02}", question, label, origin.fragment_id + "/" + origin.anchor,
                     tuple(target.split()), tuple(wrong.split()), True, origin.section + " 范围 " + control)
            grouped.setdefault(id(data), []).append(Trial(c, data, tuple(extra.split()), tuple(weak.split())))
    return list(grouped.values())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--floor", type=float, required=True)
    args = parser.parse_args()
    host = ipaddress.IPv4Address(socket.gethostbyname("localhost"))
    if not host.is_loopback:
        parser.error("只允许本机回环")
    cfg = EmbeddingConfig(base_url=f"http://{host}:{args.port}", model="BAAI/bge-m3", dimension=1024,
                          deployment=args.revision, timeout=120.0)
    data = groups(Path("小百科资料（提供给第三方）") / "补充资料")
    observed = [obs for group in data for obs in compare(group, cfg, True, args.floor)]
    print(json.dumps(report(observed), ensure_ascii=False))


if __name__ == "__main__":
    main()
