"""受控目录的确认边界；相机传感器缺项为合成示例。"""
from typing import Any

import pytest
from pydantic import ValidationError
from pydantic_core import to_json

from mcp_server.selection_catalog import Attribute, Catalog, Snapshot
from mcp_server.selection_contracts import Solution
from mcp_server.selection_facts import Evidence
from test_selection_catalog import CAT, CODE, DATA, INDEX, LIGHTS, product, ref, variant
from test_selection_contracts import SRC, configured, dependency

ASSUME = dict(source="assumption", original="当前仅为未经核验的方案假设")
FACT = dict(name="最小划痕长度", dimension="length", unit="mm", value=0.04, condition="正面",
            state="conflict", basis=dict(source="user", original="正面最小划痕尺寸存在两种说法"))
E = dict(evidence_id="E", document_id="docA", revision="V1", anchor="line 1")
Data = dict[str, Any]


def validate(data: Data, catalog: Catalog = CAT) -> Solution:
    result = Solution.model_validate(data, context=catalog)
    assert Solution.model_validate_json(to_json(data), context=catalog) == result
    return result


def reject(data: Data, catalog: Catalog = CAT) -> None:
    with pytest.raises(ValidationError):
        Solution.model_validate(data, context=catalog)
    with pytest.raises(ValidationError):
        Solution.model_validate_json(to_json(data), context=catalog)


def attach(data: Data, location: str, basis: Data) -> None:
    task = data["tasks"][0]
    if location == "dependency":
        task["dependencies"] = (dict(dependency("localization"), basis=basis),)
    elif location in ("pairings", "contributions"):
        data[location][0]["basis"] = basis
    elif location in ("task", "workpiece"):
        data[location + "s"][0]["sources"] = (basis,)
    elif location in ("plan_history", "slot_history"):
        owner = data if location == "plan_history" else data["slots"][0]
        owner["mentions"] = (dict(origin="history_query", model_raw="OPT-DEMO40", basis=basis),)
    else:
        owner = data if location == "plan_fact" else data[location.split("_")[0] + "s"][0]
        owner["requirements"] = (dict(FACT, state="confirmed", basis=basis),)


@pytest.mark.parametrize("location", ["task", "dependency", "pairings", "contributions", "plan_fact"])
def test_assumption(location: str) -> None:
    data = configured()
    attach(data, location, ASSUME)
    reject(data)
    data["phase"] = "draft"
    if location == "task":
        reject(data)
        data["tasks"][0]["verification"] = "pending"
    elif location in ("contributions", "plan_fact"):
        reject(data)
        return
    validate(data)


def test_mixed_sources() -> None:
    data = configured()
    data["tasks"][0]["sources"] = (ASSUME, SRC)
    assert validate(data).tasks[0].sources[0].source == "assumption"


@pytest.mark.parametrize("level", ["plan", "workpieces", "tasks"])
@pytest.mark.parametrize("state", ["conflict", "not_applicable", "confirmed", "missing", "pending"])
def test_scopes(level: str, state: str) -> None:
    data = configured()
    owner = data if level == "plan" else data[level][0]
    fact = dict(FACT, state=state, value=None)
    if state == "conflict":
        fact = FACT
    if state == "confirmed":
        fact.update(name="速度", condition="静止", value=0, dimension="speed", unit="mm/s", basis=SRC)
    owner["requirements"] = (fact,)
    if state == "conflict":
        reject(data)
        data["phase"] = "draft"
    result = validate(data)
    target = result if level == "plan" else getattr(result, level)[0]
    assert target.requirements[0].model_dump(exclude_unset=True) == fact


@pytest.mark.parametrize("marker", [None, "", "  ", "-", "[null]", "参数库未收录", " - ", " [null] ", " 参数库未收录 "])
@pytest.mark.parametrize("model", [True, False])
def test_absent(marker: str | None, model: bool) -> None:
    raw = DATA.model_dump()
    if model:
        raw["products"][0]["model_raw"] = marker
    else:
        raw["variants"][0]["attributes"][0]["raw"] = marker
    with pytest.raises(ValueError):
        Catalog(Snapshot.model_validate(raw), INDEX)
    with pytest.raises(ValueError):
        Catalog(Snapshot.model_validate_json(to_json(raw)), INDEX)


@pytest.mark.parametrize("key", [" power ", "power\t"])
def test_attribute_identity(key: str) -> None:
    raw = LIGHTS[1].model_dump()
    raw["attributes"] += (dict(name=key, raw="4.1W@24V", state="verified"),)
    with pytest.raises(ValidationError):
        type(LIGHTS[1]).model_validate(raw)
    with pytest.raises(ValidationError):
        type(LIGHTS[1]).model_validate_json(to_json(raw))
    item = LIGHTS[1].model_copy(update={"required_fields": ("color", key)})
    with pytest.raises(ValidationError):
        type(item).model_validate(item)


@pytest.mark.parametrize("value", ["0", "0.0", "-5", "OPT-DEMO40", "DEMO2048-48gm", "DEMO16MG-12M-X01"])
def test_real_value(value: str) -> None:
    assert Attribute(name="field", raw=value, state="verified").raw == value
    assert validate(configured()).phase == "confirmed"


def test_camera_416() -> None:
    camera = product("area", "DEMO138M/CG999", "dahua", "normalcamera", 316)
    missing = Attribute(name="sensormodel", state="not_recorded")
    spec = variant(camera, (316,)).model_copy(update={"attributes": (missing,), "required_fields": ("sensormodel",)})
    snapshot = Snapshot(batch="b1", products=DATA.products + (camera,), variants=DATA.variants + (spec,))
    catalog = Catalog(snapshot, INDEX)
    data = configured()
    data["slots"][0]["selection"] = ref(spec)
    reject(data, catalog)
    with pytest.raises(ValueError, match="参数库未收录"):
        catalog.verify(ref(spec))
    with pytest.raises(ValidationError):
        variant(camera, (316,), sensormodel="-")


@pytest.mark.parametrize("location", ["task", "workpiece", "dependency", "pairings", "contributions",
                                     "plan_fact", "workpiece_fact", "task_fact", "plan_history", "slot_history"])
@pytest.mark.parametrize("field", ["document_id", "revision", "anchor"])
def test_evidence(location: str, field: str) -> None:
    data = configured()
    data["tasks"][1]["sources"] = (dict(source="document", original="定位", evidence=E),)
    basis = dict(source="history" if location.endswith("history") else "document", original="其他说明", evidence=E)
    attach(data, location, basis)
    validate(data)
    basis["evidence"] = dict(E, **{field: "other"})
    reject(data)
    data["phase"] = "draft"
    reject(data)


@pytest.mark.parametrize("source", [DATA.products[2].sources[0], CODE.sources[1]])
@pytest.mark.parametrize("field", ["document_id", "revision", "anchor"])
def test_catalog_sources(source: Evidence, field: str) -> None:
    data = configured()
    changed = source.model_copy(update={field: "other"})
    attach(data, "task", dict(SRC, evidence=changed))
    validate(data)
    data["slots"][0]["selection"] = ref(CODE)
    reject(data)
    attach(data, "task", dict(SRC, evidence=source))
    validate(data)


@pytest.mark.parametrize("field", ["document_id", "revision", "anchor"])
def test_product_only_source(field: str) -> None:
    data = configured()
    source = DATA.products[0].sources[0]
    data["slots"][0]["selection"] = ref(DATA.variants[1])
    data["slots"][1]["selection"] = ref(DATA.variants[1])
    assert source not in DATA.variants[1].sources
    attach(data, "task", dict(SRC, evidence=source))
    validate(data)
    attach(data, "task", dict(SRC, evidence=source.model_copy(update={field: "other"})))
    reject(data)


def test_missing_camera_snapshot() -> None:
    camera = product("area", "DEMO138M/CG999", "dahua", "normalcamera", 316)
    spec = variant(camera, (316,))
    raw = Snapshot(batch="b1", products=(camera,), variants=(spec,)).model_dump()
    raw["variants"][0].update(attributes=(dict(name="sensormodel", raw="-", state="verified"),),
                              required_fields=("sensormodel",))
    with pytest.raises(ValidationError, match="参数库未收录"):
        Snapshot.model_validate(raw)
    with pytest.raises(ValidationError, match="参数库未收录"):
        Snapshot.model_validate_json(to_json(raw))
