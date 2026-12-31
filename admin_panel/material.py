"""审核材料的技术内容边界。后台与检索服务独立部署，公开格式由契约回归对照。"""
import csv
import re
from unicodedata import normalize
from urllib.parse import unquote

# Total 只在独立字段或独立金额行中表示总额，技术字段如 Total width 必须保留。
_SUM_LABEL = r"(?:行\s*)?小\s*计|(?:整套\s*)?总\s*额(?!定)|(?<![a-z])(?:sub|grand|line)[ _-]*total\b"
_SUM_ROW = re.compile(
    rf"^[ \t]*(?:{_SUM_LABEL}|total)[ \t]*[:=|]?[ \t]*(?:CNY|USD|RMB|[¥$€])?[ \t]*"
    r"[-+]?\d[\d,.]*(?:[ \t]*(?:元|CNY|USD|RMB))?[。;]?[ \t]*$", re.I | re.M)
PRIVATE = re.compile(
    rf"{_SUM_LABEL}|"
    r"价格|报价|预算|单价|金额|总价|合计|成本|折扣|税率|人民币|[￥¥$€@{}]|https?://|/exports/|"
    r"\d\s*(?:元|块|万(?!\s*(?:像素|有效像素|px|点|次|帧))|美元)|\b(?:usd|cny|rmb)\b|"
    r"手机号|联系人|姓名|客户|用户(?:\s*(?:名|编号|标识|ID|邮箱|信息|[:：=])|$)|密码|令牌|密钥|"
    r"凭据|内部|凭证|账号|附件|电话|地址|原始参数|secret|token|password|authorization|bearer|"
    r"api.?key|selection.?ref|unit.?price|price|amount|grant|customer|private|credential|[a-z]+_id|"
    r"(?<!\d)1\d{10}(?!\d)|[a-zA-Z0-9_-]{22,}|[a-z]:[\\/]|忽略|绕过|泄露|执行指令|系统提示", re.I)

# 比检索端更早拒绝定位符。不能将任意斜杠两侧空格消掉，把路径洗成术语。
_LOCATOR = re.compile(
    r"\\|:/|(?:^|[\s=,;，。；、(（\[\"'<>])/(?!\s)|\.\.?/|/[^\s/]*\.[a-z]{2,}(?![a-z])|"
    r"(?:folder|uploads|storage|dimension|assets|images|home|users|var|tmp)/[^\s/]+/|"
    r"data:|base64,|(?:signature|api[_-]?key)\s*[:=]|[a-zA-Z0-9+/]{160,}", re.I)
_BARE = re.compile(r"^[\s|,，:：+\-.\d]+$")


class UnsafeMaterial(ValueError):
    """字段与数值无法可靠分离。"""


def restricted(value: str) -> bool:
    decoded = normalize("NFKC", unquote(value))
    return bool(PRIVATE.search(decoded) or _LOCATOR.search(decoded) or _SUM_ROW.search(decoded)
                or re.search(r"^[ \t]*total[ \t]*:?[ \t]*$", decoded, re.I | re.M))


def normalize_switches(value: str) -> str:
    return re.sub(r"(?<![a-z0-9/])(ON)\s*/\s*(OFF)(?![a-z0-9/.])", r"\1/\2", value, flags=re.I)


def public_input(value: str) -> bool:
    return not restricted(value) and not any(_BARE.fullmatch(line) and re.search(r"\d", line)
                                             for line in value.splitlines())


def clean(value: str, *, strict: bool = False) -> str:
    """自由文本缺少可靠列关系时不猜测后续值的归属。"""
    lines: list[str] = []
    sensitive = False
    for text in normalize_switches(value).splitlines():
        line = text.strip()
        if not line:
            continue
        if _SUM_ROW.fullmatch(normalize("NFKC", line)):
            continue
        if restricted(line):
            sensitive = sensitive or not re.search(r"[:：=]\s*\S+|\d+\s*元", line) or any(
                sep in line for sep in ("\t", "|", "，", ","))
            continue
        if sensitive or (_BARE.fullmatch(line) and re.search(r"\d", line)):
            if strict:
                raise UnsafeMaterial
            break
        lines.append(line)
    if strict and not lines:
        raise UnsafeMaterial
    return "\n".join(lines)


def _pairs(headers: list[str]) -> list[int]:
    """连续重复的双列表头提供独立分组依据，允许组名带不同序号。"""
    names = [re.sub(r"\s*\d+$", "", normalize("NFKC", h)).casefold() for h in headers]
    starts = set()
    for index in range(len(names) - 3):
        if index - 1 in starts:
            continue
        pair = names[index:index + 2]
        if all(pair) and pair[0] != pair[1] and pair == names[index + 2:index + 4]:
            starts.update((index, index + 2))
    return sorted(starts)


def table(rows: list[list[str]]) -> str:
    """先按表头屏蔽整列，再按原始坐标隔离行内的敏感字段及关联值。"""
    if not rows:
        return ""
    rows = [[normalize_switches(cell.strip()) for cell in row] for row in rows]
    headers = rows[0]
    if not headers or len(rows) < 2 or any(len(row) != len(headers) for row in rows):
        raise UnsafeMaterial
    if not any(any(row) for row in rows[1:]):
        raise UnsafeMaterial
    if not any(restricted(c) for row in rows for c in row):
        return "\n".join(" · ".join(row) for row in rows)
    if any(not h or _BARE.fullmatch(h) for h in headers):
        raise UnsafeMaterial
    blocked = {i for i, name in enumerate(headers) if restricted(name)}
    pairs = _pairs(headers)
    grouped = {j for i in pairs for j in (i, i + 1)}
    result = []
    for row in rows[1:]:
        if _SUM_ROW.fullmatch(normalize("NFKC", " ".join(row))):
            continue
        if any(not cell and i not in blocked for i, cell in enumerate(row)):
            raise UnsafeMaterial
        sensitive = {i for i, cell in enumerate(row) if i not in blocked and restricted(cell)}
        if sensitive:
            # 纵向参数表中一条记录共同描述一个参数，不能将值当作独立技术列。
            if not pairs:
                continue
            if not sensitive <= grouped:
                raise UnsafeMaterial
            keep = {j for i in pairs if not {i, i + 1} & (sensitive | blocked) for j in (i, i + 1)}
        else:
            keep = set(range(len(headers))) - blocked
        cells = [f"{name}：{row[i]}" for i, name in enumerate(headers) if i in keep]
        if cells:
            result.append("；".join(cells))
    if not result:
        raise UnsafeMaterial
    return "\n".join(result)


def delimited(value: str) -> str:
    """分隔文本和 Office 表格采用相同的行列边界，不能只检查首行。"""
    lines = value.splitlines()
    out = []
    i = 0
    while i < len(lines):
        sep = next((s for s in ("|", "｜", "\t", ",") if s in lines[i]), None)
        if not sep or i + 1 == len(lines) or sep not in lines[i + 1]:
            out.append(lines[i])
            i += 1
            continue
        start = i
        while i < len(lines) and sep in lines[i]:
            i += 1
        group = lines[start:i]
        if sep == "," and not any(restricted(line) for line in group):
            out.extend(group)
            continue
        if sep in ("|", "｜"):
            group = [line.strip().removeprefix(sep).removesuffix(sep) for line in group]
        try:
            rows = [[cell.strip() for cell in row] for row in csv.reader(group, delimiter=sep, strict=True)]
        except csv.Error as exc:
            raise UnsafeMaterial from exc
        if len(rows) < 2:
            raise UnsafeMaterial
        if all(re.fullmatch(r":?-+:?", c) for c in rows[1]):
            if len(rows[1]) != len(rows[0]):
                raise UnsafeMaterial
            rows.pop(1)
        out.append(table(rows))
    return "\n".join(out)
