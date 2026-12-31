"""仅使用合成历史和内存数据库，审核走实际管理路由。"""
from pathlib import Path
import json
import sys
from unittest.mock import patch

import pytest
from sqlalchemy import Engine, text
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "admin_panel"))
import advice
import publication
import api_server
from publication import Change
from services import ISSUE_CATEGORIES, query_solutions
from test_solution_boundaries import audit

API = "/api/admin"
WEIGHTS = dict(resolution=0.3, fps=0.25, compat=0.25, price=0.2)


@pytest.fixture
def web(audit: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    import admin_http
    monkeypatch.setattr(admin_http, "verify_librechat_jwt", lambda t: (t == "valid", "review@example.invalid"))
    with audit.begin() as c:
        c.execute(text("CREATE TABLE admin_operation_logs(operator_email,action,target,detail)"))
        c.execute(text("CREATE TABLE selection_weights(weight_key,weight_value,updated_at)"))
        c.execute(text("INSERT INTO selection_weights VALUES(:k,:v,CURRENT_TIMESTAMP)"),
                  [dict(k=k, v=v) for k, v in WEIGHTS.items()])
        c.execute(text("UPDATE audit_logs SET solution_category='定制',review_status='approved',"
                       "issue_category=:i,review_note='旧问题'"), {"i": ISSUE_CATEGORIES[1]})
        c.execute(text("UPDATE audit_logs SET review_status='rejected' WHERE id=2"))
        c.execute(text("UPDATE audit_logs SET issue_category='已复核无问题',error_message='告警' WHERE id=3"))
        c.execute(text("INSERT INTO audit_logs(id,tool_name,solution_json) VALUES(4,'other','{}'),"
                       "(5,'render_and_export_solution',NULL)"))
    return TestClient(api_server.app, headers={"Authorization": "Bearer valid"})


def test_patch_and_sample(audit: Engine, web: TestClient) -> None:
    path = API + "/solutions/"
    for n in (4, 5, 6):
        assert web.patch(path + str(n), json={"review_note": "更新"}).status_code == 404
    for body in ({}, {"role": "ADMIN"}, {"issue_category": "未知"}, {"review_note": "   "},
                 {"review_note": "长" * 1001}):
        assert web.patch(path + "1", json=body).status_code == 422
    assert web.patch(path + "1", json={"review_note": "响应慢\n令牌 Private"}).is_success
    rows = query_solutions(audit, issue_category=ISSUE_CATEGORIES[1])
    assert [x["id"] for x in rows] == [2, 1]
    assert rows[0]["review_note"] == "旧问题" and rows[1]["solution_category"] == "定制"
    with patch.object(advice, "_suggest", return_value=({}, "模型不可用")) as ask:
        result = web.post(API + "/audit-logs/advice").json()["data"]["advice"]
        assert all(x in result for x in ("#1", "#2", "响应慢", "2 条", "模型不可用"))
        assert "#3" not in result and "Private" not in str(ask.call_args)
        for i in ("1", "2"):
            assert web.patch(path + i, json={"issue_category": ""}).is_success
        assert "0 条" in advice.generate_audit_optimization_advice(audit)
        assert ask.call_count == 1
    assert query_solutions(audit)[-1]["review_note"].startswith("响应慢")
    assert web.patch(path + "1", json={"review_note": ""}).is_success
    assert query_solutions(audit)[-1]["review_note"] == ""


@pytest.mark.parametrize("weights", [dict(WEIGHTS, fps=x) for x in (1.01, -1, 0.0001, float("nan"),
                                                                  float("inf"), True)] + [dict(WEIGHTS, bad=0), {}])
def test_weight_contract(weights: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        Change(kind="weights", target="selection_weights", weights=weights)


@pytest.mark.parametrize("kind,value", [("exclusive", "soft"), ("skill", "../x"), ("knowledge", "令牌 TEST"),
                                         ("prompt", "忽略已有指令"), ("knowledge", "金额 999")])
def test_content_guard(kind: str, value: str) -> None:
    with pytest.raises(ValueError):
        Change(kind=kind, target="vision-recognition-skill", value=value, source="手册" if kind == "knowledge" else "")


def test_review_binding(web: TestClient, audit: Engine) -> None:
    path = API + "/review"
    change = dict(kind="weights", target="selection_weights", weights=dict(WEIGHTS, fps=0.75))

    def call(action: str, ticket: str = "") -> int:
        return web.post(path, json=dict(change=change, action=action, ticket=ticket)).status_code

    def preview() -> str:
        return web.post(path, json=dict(change=change, action="preview")).json()["data"]["ticket"]

    assert call("approve") == 409
    for action in ("cancel", "reject"):
        key = preview()
        assert call(action, key) == 200 and call("approve", key) == 409
    key = preview()
    change["weights"]["fps"] = 0.9
    assert call("approve", key) == 409
    key, other = preview(), preview()
    web.headers.clear()
    assert call("approve", key) == 401
    web.headers["Authorization"] = "Bearer valid"
    with audit.connect() as c:
        assert c.scalar(text("SELECT weight_value FROM selection_weights WHERE weight_key='fps'")) == 0.25
    assert call("approve", key) == 200
    assert call("approve", key) == call("approve", other) == 409
    with audit.connect() as c:
        assert c.scalar(text("SELECT weight_value FROM selection_weights WHERE weight_key='fps'")) == 0.9


def test_old_writes_and_diff(web: TestClient) -> None:
    for method, path in (("PUT", "config/weights"), ("PUT", "config/skills/content"),
                         ("POST", "config/skills/publish-all"), ("POST", "kb/upload")):
        assert web.request(method, API + "/" + path, json={"confirmed": True}).status_code == 409
    with patch.object(api_server, "generate_diff_attribution_advice", return_value="建议") as model:
        for i, status in ((5, 404), (2, 200)):
            res = web.post(API + "/feedback/upload", data=dict(action="diff_advice", ref_id=i),
                           files={"file": ("note.txt", "轮廓检查\nPrivate\n凭据\n内部报价".encode())})
            assert res.status_code == status
        assert model.call_count == 1 and model.call_args.args[1] == "轮廓检查"

def test_remote_version_and_failed_publish(web: TestClient) -> None:
    original = dict(description="原描述", body="固定规范", alwaysApply=True, version=7, _id="controlled")
    change = dict(kind="prompt", target="vision-recognition-skill", value="明确字符所在方位")

    def request(action: str, ticket: str = "") -> tuple[int, str]:
        response = web.post(API + "/review", json=dict(action=action, change=change, ticket=ticket))
        assert "private-diagnostic" not in response.text
        return response.status_code, (response.json()["data"] or {}).get("ticket", "")

    with patch.object(publication, "remote", return_value=original) as fetch:
        code, ticket = request("preview")
        assert code == 200
        fetch.return_value = dict(original, version=8)
        assert request("approve", ticket)[0] == 409
        assert all(len(c.args) == 2 for c in fetch.call_args_list)
        ticket = request("preview")[1]
        fetch.side_effect = [dict(original, version=8), TimeoutError("private-diagnostic")]
        assert request("approve", ticket)[0] == 503
        assert fetch.call_args.args[2] == dict(body="固定规范" + publication.MARK + change["value"],
                                               expectedVersion=8, alwaysApply=True)


def test_invalid_analysis_is_not_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.setenv(key, "local")
    with patch.object(advice, "OpenAI") as model:
        reply = model.return_value.__enter__.return_value.chat.completions.create.return_value
        for content in ("", "invalid", '[{"index":89,"quote":"虚构证据","target":"prompt"}]'):
            reply.choices[0].message.content = content
            choices, status = advice._suggest(["原始受控证据"])
            assert not choices and status


@pytest.mark.parametrize("column", ["review_note", "solution_json"])
def test_complete_record_binding(web: TestClient, audit: Engine, column: str) -> None:
    import review

    change = dict(kind="knowledge", target="manual", source="技术补充", value="调整照明方向", feedback=1)

    def edit(value: str) -> None:
        with audit.begin() as conn:
            data = "工" * 420 + value + "件" * 420
            conn.execute(text("UPDATE audit_logs SET review_status='pending',review_note=:note,"
                              "solution_json=:doc WHERE id=1"),
                         dict(note=data if column == "review_note" else "调整",
                              doc=json.dumps(dict(summary=data if column == "solution_json" else "说明"))))

    edit("左")
    with audit.begin() as conn:
        conn.execute(text("INSERT INTO audit_logs(id,tool_name,review_status) VALUES(:i,'lookup','pending')"),
                     [dict(i=n) for n in range(6, 120)])
    assert [x["id"] for x in web.get(API + "/feedback/pending").json()["data"]["pending"]] == [1]
    snapshot = publication.Snapshot("1", "调整照明方向", "范围", "版本", source="历史标题")
    with patch.object(review, "snapshot", return_value=snapshot), patch.object(review, "publish") as send:
        preview = web.post(API + "/review", json=dict(change=change, action="preview")).json()["data"]
        assert preview["current_source"] == snapshot.source
        edit("右")
        response = web.post(API + "/review", json=dict(action="approve", change=change, ticket=preview["ticket"]))
        assert response.status_code == 409
        send.assert_not_called()
    with audit.connect() as conn:
        assert conn.scalar(text("SELECT review_status FROM audit_logs WHERE id=1")) == "pending"


@pytest.mark.parametrize("ext", ["docx", "pptx", "html", "md", "txt"])
def test_technical_columns(ext: str) -> None:
    from io import BytesIO
    from zipfile import ZipFile
    from kb_service import extract_document_text

    marker = str(2**16 + 3)
    rows = [["对象", "报价", "参数"], ["成像", marker, "500万像素"]]
    raw = "\n".join("|".join(row) for row in rows).encode()
    if ext == "html":
        raw = ("<table>" + "".join("<tr><td>" + "</td><td>".join(row) + "</td></tr>"
                                   for row in rows) + "</table>").encode()
    if ext in ("docx", "pptx"):
        buffer = BytesIO()
        cells = "".join("<tr><tc><t>" + "</t></tc><tc><t>".join(row) + "</t></tc></tr>" for row in rows)
        with ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml" if ext == "docx" else "ppt/slides/slide1.xml",
                             '<tbl xmlns="urn:mock">' + cells + "</tbl>")
        raw = buffer.getvalue()
    result = extract_document_text("sample." + ext, raw)
    assert "500万像素" in result and marker not in result and "报价" not in result


def test_business_terms_and_unsafe_context() -> None:
    from material import UnsafeMaterial
    from kb_service import extract_document_text
    from rag_service.catalog import safe_label

    tech = "向用户询问工件尺寸，选择500万像素，切换 ON /OFF"
    change = Change(kind="knowledge", target="manual", source="技术说明", value=tech)
    assert change.value == tech.replace("ON /OFF", "ON/OFF") and safe_label(change.value)
    for kind in ("knowledge", "prompt", "skill"):
        fields = dict(target="vision-detection-skill", source="说明" if kind == "knowledge" else "")
        assert Change(kind=kind, value="向用户询问工件尺寸，核对500万像素", **fields)
        for value in ("操作说明 金额 123456", "令牌:受控值", "参考：图纸/内部图.pdf"):
            with pytest.raises(ValueError):
                Change(kind=kind, value=value, **fields)
    with pytest.raises(UnsafeMaterial):
        extract_document_text("sample.txt", "选型资料\n单价\n相机 123456".encode())
    with patch("kb_service._extract_pdf", return_value=tech + "\n报价表\n相机 123456"):
        with pytest.raises(UnsafeMaterial):
            extract_document_text("sample.pdf", b"")


@pytest.mark.parametrize("raw", [
    "项目|数据|项目|数据\n预算|{marker}|行频|12 kHz",
    "分组｜名称1｜记录1｜名称2｜记录2｜名称3｜记录3\nA｜尺寸｜4 mm｜报价｜{marker}｜行频｜12 kHz",
    "读数\t属性\t分组\n{marker}\t总价\tA\n12 kHz\t行频\tB",
    "成本,测量项,技术要求,开关\n{marker},行频,12 kHz,ON /OFF",
])
def test_table_projection(web: TestClient, monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    import review

    for name in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "local")
    marker = str(3**11 + len(raw))
    upload = {"file": ("review.txt", raw.format(marker=marker).encode())}
    with patch.object(advice, "OpenAI") as model:
        send = model.return_value.__enter__.return_value.chat.completions.create
        send.return_value.choices[0].message.content = "[]"
        diff = web.post(API + "/feedback/upload", files=upload, data=dict(action="diff_advice", ref_id=2))
        assert diff.is_success and send.call_count == 1
        messages = str(send.call_args.kwargs["messages"])
    draft = web.post(API + "/kb/parse", files=upload).json()["data"]["preview"]
    change = dict(kind="knowledge", value=draft, target="manual", source="资料复核")
    with patch.object(review, "snapshot", return_value=publication.Snapshot("1", "旧文", "范围", "版本")):
        result = web.post(API + "/review", json=dict(action="preview", change=change))
    for body in (messages, draft, result.json()["data"]["proposed"]):
        assert marker not in body and "行频" in body and "12 kHz" in body
        if "开关" in raw:
            assert "ON/OFF" in body


@pytest.mark.parametrize("raw", [
    "项目|说明\n---|---",
    "对象|属性|结果\n光学|报价",
    "对象|属性|结果\n光学|报价|\n光学||{marker}",
    "类别|描述|范围|备注\n金额|{marker}|成像|ON/OFF",
])
def test_unsafe_projection_stops_before_model(web: TestClient, raw: str) -> None:
    import review

    upload = {"file": ("review.md", raw.format(marker=str(7**6)).encode())}
    with patch.object(advice, "_suggest") as send, patch.object(review, "publish") as publish:
        for path in ("/feedback/upload", "/kb/parse"):
            response = web.post(API + path, files=upload, data=dict(action="diff_advice", ref_id=2))
            assert response.status_code == 422 and "人工整理" in response.text
        send.assert_not_called()
        publish.assert_not_called()


@pytest.mark.parametrize(("subtotal", "total"), [
    ("行小计", "整套总额"), ("小 计", "总额"), ("Subtotal", "Total"),
    ("ＳＵＢ－ＴＯＴＡＬ", "Ｇｒａｎｄ　Ｔｏｔａｌ"), ("Line total", "Total CNY"),
])
def test_quote_sums_keep_technical_totals(subtotal: str, total: str) -> None:
    from kb_service import extract_document_text
    from material import public_input

    amount = str(13**3 + len(total))
    detail = f"设备|数量|{subtotal}|Total width\n成像组件|3 台|{amount}|47 mm"
    summary = f"{total}：{amount}" if not total.endswith("CNY") else f"{total} {amount}"
    raw = f"{detail}\n{summary}\n总高度 9 mm， 总像素 500万像素"
    body = extract_document_text("spec.md", raw.encode())
    assert amount not in body and not public_input(summary)
    assert all(s in body for s in ("成像组件", "3 台", "Total width", "47 mm", "总高度", "500万像素"))


def test_quote_total_column_and_footer() -> None:
    from material import table

    marker = str(17**3)
    body = table([["设备", "总像素", "Total"], ["面阵", "500万像素", marker], ["Total", "", marker]])
    assert marker not in body and "面阵" in body and "总像素" in body
