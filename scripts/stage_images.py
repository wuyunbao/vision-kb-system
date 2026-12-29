"""按文件摘要打包已核验的图片。上线时仍须通过数据库的逐条关联审核。"""
import argparse
import csv
import hashlib
import re
from pathlib import Path
from tempfile import NamedTemporaryFile


def stage(manifest: Path, root: Path, target: Path) -> int:
    root = root.resolve(strict=True)
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    with manifest.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["displayable"] != "true" or row["status"] != "approved":
                continue
            digest = row["sha256"]
            source = (root / row["storage_key"]).resolve(strict=True)
            if not source.is_relative_to(root) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("图片路径或摘要无效")
            if row["format"].upper() not in {"PNG", "JPEG", "JPG", "WEBP"}:
                raise ValueError("不支持的图片格式")
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("图片内容与清单不符 " + row["asset_id"])
            with NamedTemporaryFile(dir=target, delete=False) as pending:
                pending.write(data)
            Path(pending.name).replace(target / digest)
            count += 1
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/approved-images"))
    args = parser.parse_args()
    print("已核验图片记录", stage(args.manifest, args.root, args.output))
