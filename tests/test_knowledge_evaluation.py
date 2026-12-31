"""离线测试无需甲方目录和模型。"""

from dataclasses import replace

import pytest

from knowledge_samples import FAQ, fragment, memory
from scripts.evaluate_knowledge_retrieval import Case, Result, calibrate, evaluate, metrics
from scripts.evaluation.cases import CONFUSION, HOLD, NEG, REWRITE, CTX

POS = Case("p", "接口维护", "改写", "第一段", ("a", "b"), ("z",), False, "接口")
NEGATIVE = replace(POS, case_id="n", allowed=(), group="负例")


def test_denominators() -> None:
    rows = [Result(POS, ("z", "a")), Result(POS, ()), Result(NEGATIVE, ("z",)), Result(NEGATIVE, ())]
    m = metrics(rows)
    assert m["positive"] == m["negative"] == 2 and m["top1"] == 0 and m["top3"] == 1
    assert m["mrr"] == m["recall3"] == 0.25
    assert m["false_accept"] == m["false_reject"] == 1
    assert m["forbidden"] == 2


def test_calibration_no_leakage() -> None:
    positive = Result(POS, ("a",), (0.8,))
    negative = Result(NEGATIVE, ("z",), (0.7,))
    assert calibrate([positive, negative])[0] == 0.8
    with pytest.raises(ValueError):
        calibrate([positive, negative, Result(replace(POS, hold=True), ())])


def test_split() -> None:
    assert len(REWRITE) >= 30 and len(CONFUSION) >= 15 and len(NEG) >= 15
    assert all((a in HOLD) == (b in HOLD) and a != b for a, b, _ in CONFUSION)
    assert len(set(REWRITE.values())) == len(REWRITE)


def test_offline_and_no_fallback() -> None:
    d = replace(FAQ, batch=CTX.batch, scope="local")
    f = replace(fragment(d, "a", "第一段", "接口维护", "接口维护说明"), batch=CTX.batch, scope="local")
    catalog = memory((d,), (f,))
    result = evaluate(catalog, POS, "A", None)
    assert result.rank == 1 and not result.invalid and not result.violations
    for mode in "BCD":
        with pytest.raises(ValueError):
            evaluate(catalog, POS, mode, None)
