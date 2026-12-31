"""试用库只读核验。使用与 import_data.py 相同的 libpq 环境，不打印原始记录或凭证。"""
import argparse
import hashlib
from pathlib import Path
import sys

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server"))
from brand_catalog import canonical_brand

COUNTS = """
SELECT
 (SELECT count(*) FROM vision.variant) AS "规格数",
 (SELECT count(*) FROM vision.accessory_relation) AS "配件关系数",
 (SELECT count(*) FROM vision.v_catalog) AS "可订购规格",
 (SELECT count(*) FROM vision.v_verified_accessories) AS "已验证配件",
 (SELECT count(*) FROM vision.v_chunks) AS "已发布切片",
 (SELECT count(*) FROM vision.v_cases) AS "已发布案例",
 (SELECT count(*) FROM vision.v_image_links) AS "已发布图文关联",
 (SELECT count(*) FROM vision.v_quote_prices) AS "已审报价记录",
 (SELECT count(*) FROM vision.v_price_conflicts) AS "重叠报价",
 (SELECT count(*) FROM vision.v_specs s JOIN vision.v_interfaces i USING(variant_id)
   WHERE s.family='camera' AND (s.spec->>'width_px')::int>=2400
   AND i.kind IN ('data','communication') AND lower(i.interface_code)='gige') AS "冒烟测试相机",
 (SELECT count(*) FROM pg_trigger WHERE tgrelid='public.audit_logs'::regclass
   AND tgname='vision_export_snapshot' AND tgenabled IN ('O','A')) AS "留痕触发器"
"""


def inspect_data(db: psycopg.Connection, directory: Path) -> list[str]:
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    with db.cursor(row_factory=psycopg.rows.dict_row) as cur:
        counts = cur.execute(COUNTS).fetchone()
    assert counts
    for key, count in counts.items():
        print(f"{key}  {count}")
    aliases = db.execute("SELECT alias_text,canonical_text FROM vision.alias WHERE kind='brand'")
    print("与应用词表不一致的品牌别名数 ", sum(canonical_brand(x) != y for x, y in aliases))
    broken = 0
    for digest, in db.execute("SELECT DISTINCT sha256 FROM vision.v_image_links"):
        file = directory / digest
        if not file.is_file() or file.is_symlink() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            broken += 1
    print("已发布图片缺失或校验失败 ", broken)
    blockers = [k for k in ("可订购规格", "已验证配件", "已发布切片", "已发布案例",
                             "已发布图文关联", "冒烟测试相机", "留痕触发器") if not counts[k]]
    if broken:
        blockers.append("图片文件")
    if counts["重叠报价"]:
        blockers.append("重叠报价")
    if not counts["已审报价记录"]:
        print("缺价时仅验证未收录分支，真实预算比选待联调。")
    return blockers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path, default=ROOT / "data/approved-images")
    args = parser.parse_args()
    try:
        with psycopg.connect("") as db:
            blockers = inspect_data(db, args.images)
    except (psycopg.Error, OSError) as exc:
        print("核验未完成，请检查连接、迁移、权限和文件", type(exc).__name__)
        return 2
    if blockers:
        print("全项试用待补齐  " + "、".join(blockers))
        return 1
    print("数据预检通过，仍需运行服务冒烟测试和人工验收。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
