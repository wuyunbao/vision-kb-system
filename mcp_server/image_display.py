"""普通工具文本可被模型读取，仅传递已核验展示索引的最小投影。"""
import re
from typing import Literal

from pydantic import BaseModel

if __package__:
    from .image_retrieval_contracts import ImageResult, ImagePart, ResourceKey, Status, Task
else:
    from image_retrieval_contracts import ImageResult, ImagePart, ResourceKey, Status, Task


class Part(BaseModel):
    intent: Task
    status: Status


class Reference(ResourceKey):
    kind: Literal["dimension", "manual", "installation", "wiring", "optical", "case", "other"]
    quality: Literal["normal", "unknown", "low"]
    parts: list[int]
    shared: bool
    multiple_specs: bool
    illustrative: bool


class Manifest(BaseModel):
    version: Literal[1] = 1
    status: Status
    parts: list[Part]
    images: list[Reference]


def manifest(result: ImageResult) -> Manifest:
    view = Manifest(status=result.status, parts=[Part(intent=p.intent, status=p.status) for p in result.parts],
                    images=[])
    if result.status not in {"ok", "partial"}:
        return view
    # display 决定资格，按完整资源键回取元数据。分项编号从 1 开始。
    for item in result.display:
        key = item.asset_id, item.revision
        parts = [result.parts[n - 1] for n in item.parts]
        rows = [i for p in parts for i in p.images]
        resources = [r for i in rows for r in i.resources if (r.asset_id, r.revision) == key]
        links = [a for i in rows for a in i.associations if (a.asset_id, a.revision) == key]
        if not resources or not links or any(r.availability != "ready" for r in resources):
            continue
        if any(a.verification != "verified" or a.link_id not in item.verified_links for a in links):
            continue
        if any(p.status not in {"ok", "partial"} for p in parts):
            continue
        # 宽泛关联只能覆盖本分项实际返回的规格，不能借用别的分项的产品目录。
        variants: dict[str, set[str]] = {}
        for part in parts:
            scope = {p.product_id: p.variant_ids for p in part.products}
            for link in (a for i in part.images for a in i.associations
                         if (a.asset_id, a.revision) == key and a.target_kind == "product"):
                visible = scope.get(link.target_id, [])
                covered = [v for v in visible if link.variant_id is None or v == link.variant_id]
                variants.setdefault(link.target_id, set()).update(covered)
        shared = any(r.shared for r in resources) or len({a.target_id for a in links}) > 1
        generic = any(a.extent in {"series", "category", "case"} for a in links)
        view.images.append(Reference(
            asset_id=item.asset_id, revision=item.revision, kind=resources[0].kind,
            quality=resources[0].quality, parts=item.parts,
            shared=shared, multiple_specs=any(len(ids) > 1 for ids in variants.values()),
            illustrative=generic or (shared and resources[0].kind == "dimension"),
        ))
    return view


_QUESTIONS = {
    "category_ids": "请确认产品类别。", "brand_filter": "请确认产品品牌。",
    "model": "请补充完整产品型号。", "variant_id": "请确认产品规格。",
    "question": "请补充具体问题。", "intent": "请说明希望查询哪类图片。",
    "formula_target": "请说明需要计算的目标。",
}
_STATES = {"ok": "检索成功", "partial": "部分结果可用或资料受限", "clarify": "需要补充条件",
           "no_match": "未找到可信匹配", "error": "未能完成检索"}
_TASKS = {"manual": "手册", "case": "案例", "drawing": "尺寸图", "knowledge": "知识"}
_REASONS = {"access_denied": "当前无权访问或身份未确认。", "timeout": "检索超时，请稍后重试。",
            "invalid_request": "请检查查询条件。", "invalid_response": "返回资料未通过核验。"}


def _clarify(fields: list[str], note: str) -> str:
    # 只提取上游标准澄清句中的候选名，不转发任意说明或内部规格键。
    if fields == ["category_ids"] and note.startswith("该型号有多个产品类别，请确认是") and note.endswith("？"):
        labels = note.removeprefix("该型号有多个产品类别，请确认是")[:-1].split("还是")
        if 2 <= len(labels) <= 6 and all(re.fullmatch(
                r"[一-鿿A-Za-z0-9]{0,12}(?:镜头|相机|光源|控制器|读码器|传感器|滤光片)", s) for s in labels):
            return "请确认产品类别，是" + "还是".join(labels) + "？"
    if fields == ["variant_id"] and note.startswith("各规格可用的尺寸图不同，请确认规格：") and note.endswith("？"):
        choices = note.split("：", 1)[1][:-1].split(" 或 ")
        for label, pattern in (("镜头接口", "[A-Za-z0-9-]{1,12}"), ("颜色", "[白红蓝绿黄橙紫青黑粉琥珀暖冷自然]{1,3}色?")):
            matches = [re.fullmatch(label + " (" + pattern + ")（[A-Za-z0-9_-]{1,128}）", c) for c in choices]
            values = [m[1] for m in matches if m]
            if 2 <= len(choices) <= 8 and len(set(values)) == len(choices):
                return f"请确认{label}，是 " + "、".join(values[:-1]) + " 还是 " + values[-1] + "？"
    return "".join(_QUESTIONS[f] for f in fields) or "请补充型号或查询条件。"


_DRAWING_REASONS = {
    "尺寸图清晰度不足": "尺寸图清晰度不足", "尺寸图质量待核": "尺寸图质量待核验",
    "尺寸图映射待核验": "尺寸图映射待核验", "尺寸图映射存在冲突": "尺寸图映射存在冲突",
    "当前范围内无可核对的尺寸图映射": "当前范围内无可核对的尺寸图映射",
}


def _reasons(p: ImagePart) -> list[str]:
    if p.intent == "drawing":
        return [_DRAWING_REASONS[w] for w in p.warnings if w in _DRAWING_REASONS]
    missing = []
    for warning in p.warnings:
        if p.intent != "manual" or not warning.startswith("未核验到指定配图："):
            continue
        figures = warning.removeprefix("未核验到指定配图：").split("、")
        if 1 <= len(figures) <= 16 and all(re.fullmatch(r"图[0-9]{1,4}(?:[.-][0-9]{1,4}){0,5}", f)
                                           for f in figures):
            missing.append("未核验到指定配图：" + "、".join(figures))
    return missing


def _part(p: ImagePart, note: str, refs: list[Reference]) -> str:
    if p.status == "clarify":
        return _clarify(list(p.missing_fields), note)
    if p.status == "error":
        return _REASONS.get(p.error_code or "", "检索服务暂不可用。")
    if p.status == "no_match":
        return _STATES[p.status]
    rows = [r for i in p.images for r in i.resources]
    labels = {"missing": "图片缺失", "unreadable": "图片不可读取", "remote_only": "图片尚未本地化"}
    tips = [labels[r.availability] for r in rows if r.availability in labels]
    tips.extend(_reasons(p))
    if not refs:
        tips.append("未取得可展示图片" if p.intent != "knowledge" else "文字命中，无配图")
    if any(r.quality == "low" for r in rows):
        tips.append("图片清晰度较低，仅供参考，具体参数请以原始规格资料为准")
    if any(r.quality == "unknown" for r in rows):
        tips.append("图片质量待核验")
    if any(r.multiple_specs for r in refs):
        tips.append("多个规格共图，请勿据此确定规格")
    if any(r.shared for r in refs):
        tips.append("图片共享，不能据此确定唯一型号")
    if p.intent == "case" and refs:
        tips.append("案例插图不证明设备型号或实际采用情况")
    elif any(r.illustrative for r in refs):
        tips.append("含通用示意，尺寸以参数表为准")
    return "，".join(dict.fromkeys([_STATES[p.status], *tips]))


def summary(result: ImageResult) -> str:
    view = manifest(result)
    lines = [f"图片检索 {result.status}，{_STATES[result.status]}。共 {len(view.images)} 项图片引用，未读取图片。"]
    if result.status == "error":
        lines.append(_REASONS.get(result.error_code or "", "检索服务暂不可用。"))
    if not result.parts and result.status == "clarify":
        lines.append(_clarify(list(result.missing_fields), ""))
    for n, part in enumerate(result.parts, 1):
        prefix = f"第{n}项（clarify）"
        note = next((w[len(prefix):] for w in result.warnings if w.startswith(prefix)), "")
        text = _part(part, note, [ref for ref in view.images if n in ref.parts])
        lines.append(f"{n}. {_TASKS[part.intent]}：{text}")
    return "\n".join([*lines, "VISION_IMAGES:" + view.model_dump_json()])
