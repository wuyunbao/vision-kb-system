"""只维护预授权文档、规格对及原生技能。"""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from kb_service import DOC_TYPES
from material import normalize_switches, public_input

KEYS = {"resolution", "fps", "price", "compat"}
MARK = "\n\n## 业务补充说明（不改变原有安全和工具约束）\n"
BUILTINS = {"vision-detection-skill", "vision-recognition-skill", "vision-location-measurement-skill",
            "vision-solution-generator", "vision-fault-diagnosis", "vision-25d-diagram-skill"}


class Conflict(ValueError):
    """基线或授权范围不一致。"""


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    kind: str
    target: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    value: str = Field(default="", max_length=900)
    weights: dict[str, float] = Field(default_factory=dict)
    source: str = Field(default="", max_length=100)
    feedback: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def valid(self) -> "Change":
        if self.kind != "knowledge" and (self.feedback or self.source):
            raise ValueError
        if self.kind == "weights":
            if self.value or self.target != "selection_weights" or set(self.weights) != KEYS:
                raise ValueError
            for n in self.weights.values():
                if not 0 <= n <= 1 or Decimal(str(n)).normalize().as_tuple().exponent < -3:
                    raise ValueError
            return self
        if self.kind == "knowledge":
            self.value = normalize_switches(self.value)
            # 旧版页面会发送由两个中文分类拼出的展示标题，普通路径仍拒绝。
            label, _, kind = self.source.partition(" · ")
            if kind in DOC_TYPES and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]+/[\u4e00-\u9fff]+", label):
                self.source = self.source.replace("/", "、")
        if (self.weights or not self.value or not public_input(self.value) or not public_input(self.source)
                or re.search(r"[\x00-\x1f<>:/\\]", self.source) or re.search(r"[\x00-\x09\x0b-\x1f<>]", self.value)):
            raise ValueError
        if self.kind == "exclusive" and self.value in {"area", "line", "rotary", "reader", "3d"}:
            return self
        if self.kind in ("skill", "prompt") and self.target in BUILTINS:
            if len(self.value) <= 500 and not re.search(r"[\n#\x60]|---|\.\.[/\\]|://", self.value):
                return self
        if self.kind == "knowledge" and self.source:
            return self
        raise ValueError


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents: dict[str, str] = Field(default_factory=dict)
    pairs: dict[str, tuple[str, str]] = Field(default_factory=dict)
    skills: dict[str, str] = Field(default_factory=dict)


def scope() -> Scope:
    return Scope.model_validate_json(os.getenv("ADMIN_MANAGED_TARGETS", "{}"))


@dataclass(frozen=True)
class Snapshot:
    version: str
    current: str
    impact: str
    binding: str
    body: str = ""
    always_apply: bool = False
    source: str = ""


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def remote(key: str, auth: str, patch: dict[str, str | int] | None = None) -> dict:
    sid = scope().skills.get(key, "")
    root = Path(os.getenv("SKILLS_DIR", "/app/skills")).resolve()
    path = root / key / "SKILL.md"
    base = os.getenv("LIBRECHAT_INTERNAL_URL", "").rstrip("/")
    if (not re.fullmatch("[0-9a-f]{24}", sid) or not base or path.resolve() != path
            or not path.is_file() or f"name: {key}" not in path.read_text("utf-8-sig").splitlines()):
        raise Conflict
    with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
        response = client.request("PATCH" if patch else "GET", f"{base}/api/skills/{sid}",
                                  headers={"Authorization": auth}, json=patch)
        response.raise_for_status()
        obj = response.json()
    if (obj.get("_id") != sid or obj.get("name") != key or type(obj.get("version")) is not int
            or obj.get("source") == "github" or not isinstance(obj.get("body"), str)):
        raise Conflict
    return obj


def _document(conn: Connection, key: str) -> Snapshot:
    batch = scope().documents.get(key)
    if not batch or not conn.scalar(text("SELECT 1 FROM vision.import_batch WHERE batch_id=:b"), {"b": batch}):
        raise Conflict
    row = conn.execute(text("""SELECT version,batch_id,doc_type,source_path,is_current,redacted,status,title
        FROM vision.document WHERE document_id=:k FOR UPDATE"""), {"k": key}).mappings().first()
    impact = "正式检索 · 仅已授权当前文档的会话 · 批次 " + batch
    if not row:
        return Snapshot("0", "", impact, batch)
    if (row["batch_id"] != batch or row["doc_type"] != "knowledge" or row["source_path"] != "managed:" + key
            or not row["redacted"] or not row["is_current"] or row["status"] != "approved"):
        raise Conflict
    chunk = conn.execute(text("""SELECT body,anchor,chunk_id,status,redacted FROM vision.chunk
        WHERE document_id=:k FOR UPDATE"""), {"k": key}).mappings().one()
    if chunk["chunk_id"] != key + "_body" or chunk["status"] != "approved" or not chunk["redacted"]:
        raise Conflict
    return Snapshot(row["version"], chunk["body"], impact + " · " + row["title"] + " · " + chunk["anchor"],
                    batch, source=row["title"])


def _rule(conn: Connection, key: str) -> Snapshot:
    pair = scope().pairs.get(key)
    if not pair or pair[0] == pair[1]:
        raise Conflict
    rows = conn.execute(text("""SELECT c.variant_id,c.model_raw FROM vision.v_catalog c
        JOIN vision.v_specs s USING(variant_id,product_id) WHERE c.variant_id IN (:a,:b)"""),
        dict(a=pair[0], b=pair[1])).all()
    if len(rows) != 2:
        raise Conflict
    row = conn.execute(text("""SELECT * FROM vision.compatibility_rule WHERE rule_id=:k
                        AND status='approved' FOR UPDATE"""), {"k": key}).mappings().first()
    if row and (row["rule_type"] != "exclusive" or (row["lhs"], row["rhs"]) != pair
                or row["conditions"] or row["operator"] != "excludes" or row["evidence"] != "admin-reviewed"):
        raise Conflict
    impact = "互斥规格 " + " / ".join(f"{v} ({m})" for v, m in sorted(rows)) + " · line 包括旋转线扫"
    return Snapshot(row["version"] if row else "0", row["scenario"] if row else "", impact, json.dumps(pair))


def snapshot(conn: Connection, change: Change, auth: str) -> Snapshot:
    key = change.target
    if conn.dialect.name == "postgresql":
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "managed:" + key})
    if change.kind == "knowledge":
        return _document(conn, key)
    if change.kind == "exclusive":
        return _rule(conn, key)
    if change.kind == "weights":
        lock = " FOR UPDATE" if conn.dialect.name == "postgresql" else ""
        rows = conn.execute(text("SELECT weight_key,weight_value,updated_at FROM selection_weights "
                                 "ORDER BY weight_key" + lock)).all()
        values = {k: float(v) for k, v, _ in rows}
        if set(values) != KEYS:
            raise Conflict
        return Snapshot(digest(str(rows))[:16], json.dumps(values, sort_keys=True), "硬件候选评分，不改变硬约束", key)
    obj = remote(key, auth)
    if type(obj.get("alwaysApply")) is not bool:
        raise Conflict
    body, _, prompt = obj["body"].partition(MARK)
    current = obj["description"] if change.kind == "skill" else prompt
    return Snapshot(str(obj["version"]), current, "原生技能 " + key + " · 新会话启用并加载该技能后生效",
                    obj["_id"], body, obj["alwaysApply"])


def _publish_text(conn: Connection, change: Change, version: str) -> None:
    key = change.target
    data = dict(k=key, b=scope().documents[key], title=change.source, v=version, sha=digest(change.value),
                body=change.value, part=key + "_body", path="managed:" + key, anchor="审核正文 1")
    # 授权范围绑定文档 ID，修订保持 ID，版本和原文同步更新。
    if version == "1":
        conn.execute(text("""INSERT INTO vision.document
            (document_id,batch_id,title,doc_type,source_path,sha256,version,text_quality,image_status,is_current,redacted,status)
            VALUES (:k,:b,:title,'knowledge',:path,:sha,:v,'reviewed','none',true,true,'approved')"""), data)
        conn.execute(text("""INSERT INTO vision.chunk(chunk_id,document_id,seq,kind,body,anchor,evidence,redacted,status)
            VALUES(:part,:k,1,'text',:body,:anchor,:title,true,'approved')"""), data)
    else:
        conn.execute(text("""UPDATE vision.document SET title=:title,sha256=:sha,version=:v
            WHERE document_id=:k AND source_path=:path AND batch_id=:b"""), data)
        conn.execute(text("""UPDATE vision.chunk SET body=:body,evidence=:title,anchor=:anchor
            WHERE chunk_id=:part AND document_id=:k"""), data)
    if not conn.scalar(text("""SELECT 1 FROM vision.v_chunk_sources s JOIN vision.v_chunks c USING(chunk_id)
        WHERE s.document_id=:k AND s.version=:v AND s.anchor=:anchor AND c.body=:body"""), data):
        raise Conflict


def publish(conn: Connection, change: Change, old: Snapshot, auth: str, operator: str) -> str:
    version = "" if change.kind == "weights" else str(int(old.version) + 1)
    if change.kind == "knowledge":
        _publish_text(conn, change, version)
    elif change.kind == "exclusive":
        a, b = json.loads(old.binding)
        data = dict(k=change.target, v=version, a=a, b=b, mode=change.value, op=operator)
        conn.execute(text("UPDATE vision.compatibility_rule SET status='retired' "
                          "WHERE rule_id=:k AND status='approved'"), data)
        conn.execute(text("""INSERT INTO vision.compatibility_rule(rule_id,version,rule_type,subject_type,
            object_type,scenario,lhs,operator,rhs,missing_action,description,evidence,status,reviewed_by,reviewed_at)
            VALUES(:k,:v,'exclusive','variant','variant',:mode,:a,'excludes',:b,'block','规格互斥',
                   'admin-reviewed','approved',:op,CURRENT_TIMESTAMP)"""), data)
    elif change.kind == "weights":
        for k, val in change.weights.items():
            if conn.execute(text("UPDATE selection_weights SET weight_value=:v,updated_at=CURRENT_TIMESTAMP "
                                 "WHERE weight_key=:k"), dict(k=k, v=val)).rowcount != 1:
                raise Conflict
        version = snapshot(conn, change, auth).version
    else:
        patch = {"description": change.value} if change.kind == "skill" else {"body": old.body + MARK + change.value}
        # 原生 API 会从新正文重新推导自动加载开关，必须显式保留已审核版本的值。
        if change.kind == "prompt":
            patch["alwaysApply"] = old.always_apply
        obj = remote(change.target, auth, {**patch, "expectedVersion": int(old.version)})
        if str(obj["version"]) != version or not all(obj[k] == v for k, v in patch.items()):
            raise Conflict
    return version
