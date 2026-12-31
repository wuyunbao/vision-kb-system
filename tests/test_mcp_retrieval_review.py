"""四级技术标题只在回答和引用锚点按位置核验。所有样本均为合成数据。"""
from unittest.mock import Mock

import httpx
import pytest

from mcp_server import retrieval_client as client
from test_mcp_retrieval_client import NEW, OLD, REF, port as port

HEADING = "#### 3.5.7.11. 触发输入时序"
ANCHOR = "4.6.2.1 Trigger Timing"
BODY = f"【适用范围未确认】{HEADING} [1]"


@pytest.mark.parametrize("body", [
    BODY, "# 1.5.3.6 电平转换 [1]", "###### 7.8.1.12 Optical Isolation [1]",
    "【通用知识】 ## 4.1.3.9. Trigger Input [1]", BODY + "\n# 5.1.1.1 输出时序 [1]",
    BODY + "\n寄存器 A[10]，曝光 200 μs，D:18.9°, H:15.1°。",
    "第1项（ok）【专属资料】" + HEADING + " [1]\n第2项（ok）采集时序 [1]",
])
@pytest.mark.parametrize("anchor", [ANCHOR, HEADING, "7.2.4.1. 输入电平", "第30行"])
def test_sections(port: Mock, body: str, anchor: str) -> None:
    refs = [dict(REF, anchor=anchor, page=2)]
    port.return_value = httpx.Response(200, json=dict(NEW, response=body, references=refs))
    out = client.search("输入时序", "hybrid", 8)
    assert out["answer"] == body and out["references"] == refs and out["message"] == ""


def test_legacy(port: Mock) -> None:
    port.return_value = httpx.Response(200, json=dict(OLD, response=HEADING))
    out = client.search("输入时序", "hybrid", 8)
    assert out["answer"] == HEADING and out["references"] == []


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("bad", [
    "internal.invalid:8021", "192.0.2.1:8031", "https://internal.invalid/p", "D:/synthetic/file.csv",
    "/tmp/internal.png", "api_key=synthetic", "Bearer fake-value", "iVBORw0KGgo",
    "Traceback (most recent call last)", "异常 4.3.2.1", "1.2.3.4", "## 3.6.7.8",
    "地址为8.8.8.8", "## 10.1.2.3 输入时序", "# 127.1.2.3 本地服务", "## 8.8.8.8 DNS",
    "# 6.2.2.1 输入时序 8.8.4.4", "%31%30.0.0.1", "3.4.5.6 输入时序",
])
def test_mixed(port: Mock, legacy: bool, bad: str) -> None:
    data = dict(OLD if legacy else NEW, response=BODY + "\n" + bad)
    port.return_value = httpx.Response(200, json=data)
    assert client.search("输入时序", "hybrid", 8) == client.failure("invalid_response")


@pytest.mark.parametrize("field", ["anchor", "title", "revision"])
def test_second_reference(port: Mock, field: str) -> None:
    other = dict(REF, number=2, evidence_id="other")
    other[field] = "10.1.2.3" if field == "revision" else ANCHOR + " 10.1.2.3"
    data = dict(NEW, response=BODY+"[2]", references=[dict(REF, anchor=ANCHOR), other])
    port.return_value = httpx.Response(200, json=data)
    assert client.search("输入时序", "hybrid", 8) == client.failure("invalid_response")


@pytest.mark.parametrize("change", [
    dict(message=HEADING), dict(warnings=[HEADING]), dict(references=[dict(REF, title=HEADING)]),
    dict(references=[dict(REF, anchor="8.8.8.8")]), dict(references=[dict(REF, anchor="4.2.3.1 服务器地址")]),
    dict(references=[dict(REF, anchor=ANCHOR)], warnings=["内部地址 10.0.0.1"]),
])
def test_scope(port: Mock, change: dict[str, object]) -> None:
    port.return_value = httpx.Response(200, json={**NEW, "response": BODY, **change})
    assert client.search("输入时序", "hybrid", 8) == client.failure("invalid_response")


def test_partial(port: Mock) -> None:
    data = dict(NEW, retrieval_status="partial", response=BODY, warnings=["尺寸图缺失"], missing_fields=["variant_id"])
    port.return_value = httpx.Response(200, json=data)
    out = client.search("输入时序", "hybrid", 8)
    assert out.pop("answer") == data.pop("response")
    assert out == data
