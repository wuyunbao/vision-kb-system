"""将仓库 skills/ 目录下的持久化视觉技能批量同步至 LibreChat 原生技能库并公开给全员。

用法：
    python3 scripts/sync_skills_to_librechat.py --email <ADMIN_EMAIL> --password <ADMIN_PASSWORD>
"""

from __future__ import annotations

import argparse
import io
import json
import os
import uuid
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SKILLS_DIR = ROOT_DIR / "skills"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"


def _json_request(
    url: str,
    method: str = "GET",
    token: str | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = {"User-Agent": BROWSER_UA}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"error": raw[:300]}
        return exc.code, parsed


def _multipart_upload(url: str, token: str, filename: str, content: bytes) -> tuple[int, dict[str, Any]]:
    boundary = f"----VisionKBSkill{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/zip\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    headers = {
        "User-Agent": BROWSER_UA,
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    }
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"error": raw[:300]}
        return exc.code, parsed


ASCII_REF_MAP: dict[str, str] = {
    "多工位扩展与实施路线.md": "multi-station-roadmap.md",
    "算法对比与质量门.md": "algorithm-quality-gates.md",
    "通信与同步协议选型.md": "comm-sync-protocols.md",
}


def _safe_rel_path(rel: Path) -> str:
    """LibreChat 技能附件路径校验仅允许 ASCII 安全字符，自动映射中文参考手册文件名。"""
    parts = []
    for idx, part in enumerate(rel.parts):
        if part in ASCII_REF_MAP:
            parts.append(ASCII_REF_MAP[part])
        elif all(ord(ch) < 128 for ch in part):
            parts.append(part)
        else:
            suffix = Path(part).suffix if idx == len(rel.parts) - 1 else ""
            parts.append(f"ref-{idx}{suffix}")
    return "/".join(parts)


def _build_skill_zip(skill_dir: Path) -> bytes:
    """将单个 skill 目录（SKILL.md + references/*.md）打包为 LibreChat 标准 .zip 导入包。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(skill_dir.rglob("*")):
            if file_path.is_file() and file_path.suffix.lower() == ".md":
                rel_posix = _safe_rel_path(file_path.relative_to(skill_dir))
                zf.write(file_path, arcname=f"{skill_dir.name}/{rel_posix}")
    return buf.getvalue()


def _extract_skill_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("skills", "data", "items"):
            val = payload.get(key)
            if isinstance(val, list):
                return val
    return []


def sync_skills(base_url: str, email: str, password: str, skills_dir: Path, overwrite: bool = False) -> int:
    base = base_url.rstrip("/")
    code, login = _json_request(f"{base}/api/auth/login", method="POST", body={"email": email, "password": password})
    token = str(login.get("token") or "")
    if code != 200 or not token:
        print(f"[ERROR] 登录 LibreChat 失败（HTTP {code}）：{login}")
        return 1

    _, existing_resp = _json_request(f"{base}/api/skills", token=token)
    existing_by_name = {
        str(s.get("name") or ""): str(s.get("_id") or s.get("id") or "")
        for s in _extract_skill_list(existing_resp)
    }

    skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    if not skill_dirs:
        print(f"[WARN] 未在 {skills_dir} 下找到任何 SKILL.md 目录")
        return 1

    synced = 0
    for sdir in skill_dirs:
        slug = sdir.name
        if slug in existing_by_name and not overwrite:
            skill_id = existing_by_name[slug]
            print(f"[SKIP] {slug} 已存在（id={skill_id}），仅校验公开权限")
        else:
            if slug in existing_by_name and overwrite:
                _json_request(f"{base}/api/skills/{existing_by_name[slug]}", method="DELETE", token=token)
            zip_bytes = _build_skill_zip(sdir)
            imp_code, imp_data = _multipart_upload(f"{base}/api/skills/import", token, f"{slug}.zip", zip_bytes)
            if imp_code not in (200, 201):
                print(f"[FAIL] 导入 {slug} 失败（HTTP {imp_code}）：{imp_data}")
                continue
            skill_obj = imp_data.get("skill") if isinstance(imp_data.get("skill"), dict) else imp_data
            skill_id = str(skill_obj.get("_id") or skill_obj.get("id") or "")
            print(f"[OK] 导入 {slug} 成功（id={skill_id}）")
            synced += 1

        if skill_id:
            p_code, p_data = _json_request(
                f"{base}/api/permissions/skill/{skill_id}",
                method="PUT",
                token=token,
                body={"updated": [], "removed": [], "public": True, "publicAccessRoleId": "skill_viewer"},
            )
            if p_code == 200:
                print(f"     已公开共享给全员（skill_viewer）")
            else:
                print(f"     [WARN] 公开共享失败（HTTP {p_code}）：{p_data}")

    print(f"同步完成：共处理 {len(skill_dirs)} 个技能（本次新导入 {synced} 个）。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="将仓库 skills/ 同步至 LibreChat 原生技能库")
    parser.add_argument("--base-url", default=os.getenv("LIBRECHAT_URL", "http://127.0.0.1:3080"))
    parser.add_argument("--email", default=os.getenv("LIBRECHAT_ADMIN_EMAIL", ""))
    parser.add_argument("--password", default=os.getenv("LIBRECHAT_ADMIN_PASSWORD", ""))
    parser.add_argument("--skills-dir", type=Path, default=DEFAULT_SKILLS_DIR)
    parser.add_argument("--overwrite", action="store_true", help="覆盖已存在的同名技能")
    args = parser.parse_args()
    if not args.email or not args.password:
        print("请通过 --email / --password 或环境变量 LIBRECHAT_ADMIN_EMAIL / LIBRECHAT_ADMIN_PASSWORD 提供管理员账号")
        return 1
    return sync_skills(args.base_url, args.email, args.password, args.skills_dir, args.overwrite)


if __name__ == "__main__":
    raise SystemExit(main())
