"""原生注册响应不区分新建与重复，后台必须核实写入归属。"""
from pathlib import Path
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest
from pymongo.errors import PyMongoError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "admin_panel"))
import users


@pytest.mark.parametrize("scenario", ["existing", "race", "closed", "write_error", "changed", "ok"])
@pytest.mark.parametrize("role", ["USER", "ADMIN"])
def test_creation_proof(monkeypatch: pytest.MonkeyPatch, scenario: str, role: str) -> None:
    mongo, http = MagicMock(), MagicMock()
    db = mongo.return_value.__enter__.return_value.get_default_database.return_value
    post = http.return_value.__enter__.return_value.post
    monkeypatch.setattr(users, "MongoClient", mongo)
    monkeypatch.setattr(users.httpx, "Client", http)
    post.return_value.status_code = 403 if scenario == "closed" else 200
    record = {"_id": "local"}
    db.users.find_one.side_effect = [record if scenario == "existing" else None,
                                     None if scenario == "race" else record]
    db.skills.find.return_value = [{"_id": "skill"}]
    update = db.users.update_one
    update.return_value.modified_count = int(scenario != "changed")
    if scenario == "write_error":
        update.side_effect = PyMongoError("private diagnostic")
    ok, message = users.create_user_via_librechat(
        "local", "controlled", "New@example.invalid", "Pilot", "pilot", "synthetic-only", role)
    assert ok == (scenario == "ok") and "private diagnostic" not in message
    if scenario in ("existing", "race", "closed"):
        update.assert_not_called()
        assert post.call_count == int(scenario != "existing")
        return
    sent: dict[str, Any] = post.call_args.kwargs["json"]
    condition, data = update.call_args.args
    assert sent["name"] != "Pilot" and condition["name"] == sent["name"]
    assert condition["email"] == "new@example.invalid" and condition["_id"] == record["_id"]
    assert condition["role"] == "USER" and condition["provider"] == "local"
    assert data["$set"] == {"name": "Pilot", "role": role, "skillStates.skill": True}
