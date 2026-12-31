"""在已通过技术校验的整套方案间比较。数值只留在本次调用，公共字段采用白名单。"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from selection_budget import Budget, Quote
from selection_match import Kit

METRICS = {"fps": ("面阵额定帧率", "fps"), "line_rate_hz": ("额定行频", "Hz"), "width_px": ("横向像素", "px")}


@dataclass(repr=False)
class Option:
    kits: dict[int, Kit]
    quote: Quote
    metric: Decimal | None


@dataclass(repr=False)
class Comparison:
    selected: Option
    status: str
    verdict: str
    reason: str

    def public(self) -> dict[str, Any]:
        q = self.selected.quote
        return dict(
            quote_status=q.status,
            budget_status=self.verdict,
            checked_items=q.counted,
            missing_items=list(q.gaps),
            comparison=self.reason,
        )


def rating(budget: Budget, kits: dict[int, Kit]) -> Decimal | None:
    if budget.preference == "limit" or not budget.metric:
        return None
    cam = kits[(budget.view or 1) - 1].parts[0]
    try:
        value = Decimal(str(cam.specs[budget.metric]))
        if value.is_finite() and value > 0:
            return value
    except (KeyError, ArithmeticError):
        pass
    return None


def _label(budget: Budget, option: Option) -> str:
    index = (budget.view or 1) - 1
    cam = option.kits[index].parts[0]
    name, unit = METRICS[budget.metric]
    return f"视角{index + 1} {cam.item.model} 发布规格{name} {option.metric} {unit}"


def _prefer(budget: Budget, pool: list[Option], verdict: str) -> Comparison:
    if budget.preference == "limit":
        return Comparison(pool[0], "ok", verdict, "按原技术顺序选择首套核价完整且符合上限的组合。")
    if budget.preference == "cost" and not budget.metric:
        priced = [o for o in pool if o.quote.total is not None]
        if priced:
            return Comparison(
                min(priced, key=lambda o: o.quote.total), "ok", verdict, "按已核清整套成本优先，平局沿用技术排序。"
            )
        return Comparison(pool[0], "ok", verdict, "未核清成本，仅保留技术选型。")
    comparable = [o for o in pool if o.metric is not None]
    if not comparable:
        return Comparison(pool[0], "partial", verdict, "指定性能参数库未收录，待补充可比规格。")
    fastest = max(comparable, key=lambda o: o.metric)
    if budget.preference == "performance":
        return Comparison(
            fastest, "ok", verdict, _label(budget, fastest) + "，按指定指标从高到低，平局沿用技术排序。"
        )
    priced = [o for o in comparable if o.quote.total is not None]
    if not priced:
        return Comparison(comparable[0], "ok", verdict, "缺少整套有效报价，仅保留技术选型，性价比未经验证。")
    cheap = min(priced, key=lambda o: (o.quote.total, o.metric.copy_negate()))
    high = min(priced, key=lambda o: (o.metric.copy_negate(), o.quote.total))
    if budget.preference == "cost":
        return Comparison(cheap, "ok", verdict, _label(budget, cheap) + "，优先较低整套成本。")
    if high.metric > cheap.metric:
        question = (
            f"{_label(budget, cheap)}；{_label(budget, high)}，后者整套成本也更高。请确认优先较低成本还是较高性能。"
        )
        return Comparison(cheap, "clarify", verdict, question)
    why = "仅一套可核价，不能作性价比排名。"
    if len(priced) > 1:
        why = "指定性能与成本相同，沿用技术排序。"
        if any(o.quote.total > cheap.quote.total for o in priced):
            why = "在可比组合中，指定性能不低且整套成本较低或持平。"
        elif any(o.metric < cheap.metric for o in priced):
            why = "整套成本相同，选择指定性能较高的组合。"
    return Comparison(cheap, "ok", verdict, _label(budget, cheap) + "。" + why)


def compare(budget: Budget, options: list[Option], truncated: bool, light_gap: bool) -> Comparison:
    cap = budget.ceiling
    complete = [o for o in options if o.quote.total is not None]
    incomplete = len(complete) != len(options)
    notes = []
    if truncated:
        notes.append("搜索达到上限")
    if light_gap:
        notes.append("替换光源尺寸或亮度依据不足，未参与比选")
    if incomplete:
        notes.append("存在未核清组合，不能据此判断其成本，请按缺项复核或由业务补齐报价")
    if budget.metric and any(o.metric is None for o in options):
        notes.append("部分候选缺少可比性能")
    if cap is None:
        result = _prefer(budget, options, "not_limited")
    else:
        within = [o for o in complete if o.quote.total <= cap]
        if within:
            result = _prefer(budget, within, "within")
        elif incomplete or truncated or light_gap:
            result = Comparison(
                next((o for o in options if o.quote.total is None), options[0]),
                "partial",
                "unknown",
                "无法确认整套是否满足预算。",
            )
        else:
            result = Comparison(
                options[0], "no_match", "over", "全部技术可行组合均超预算，请调整上限或确认替代条件。"
            )
    if notes:
        result.reason += " 仅依据已核验范围：" + "；".join(notes) + "。"
    return result


def summary(report: dict[str, Any]) -> str:
    state = {"within": "预算内", "over": "超预算", "unknown": "预算待确认", "not_limited": "未设硬上限"}
    coverage = {"complete": "核价完整", "partial": "部分核价", "unpriced": "未核价"}
    q = report["quote_status"]
    missing = "、".join(report["missing_items"])
    return (
        f"仅核算清单内采集设备（相机、镜头、光源、控制器），不含处理平台等未选项，{state[report['budget_status']]}，{coverage[q]}，"
        f"已核 {report['checked_items']} 个规格。"
        + ("待核：" + missing + "。" if missing else "")
        + report["comparison"]
    )


def light_supported(first: dict[int, Kit], other: dict[int, Kit]) -> bool:
    # 不能把电功率当亮度。仅认可同一光路、同一测量条件下有输出依据的等效替换。
    for i, kit in other.items():
        original, lamp = first[i].parts[2], kit.parts[2]
        if original.key == lamp.key:
            continue
        a, b = original.specs, lamp.specs
        if any(
            not a.get(k) or a[k] != b.get(k)
            for k in ("active_length_mm", "active_width_mm", "color", "optical_path", "photometry_condition")
        ):
            return False
        lux = (a.get("illuminance_lux"), b.get("illuminance_lux"))
        if not all(isinstance(x, (int, float, Decimal)) and 0 < x < float("inf") for x in lux) or lux[0] > lux[1]:
            return False
    return True
