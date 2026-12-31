"""生成 docxtpl 使用的标准 01～06 Word 方案书母版（无外部模板文件依赖）。

可在镜像构建时或本地运行时执行：
    python templates/init_word_template.py
"""

from __future__ import annotations

from pathlib import Path

from docx import Document


def create_word_template(output_path: Path | None = None) -> Path:
    """创建包含 01～06 完整结构占位符的标准 Word 母版并返回路径。"""
    base_dir = Path(__file__).resolve().parent
    target = output_path or (base_dir / "solution_template.docx")

    document = Document()
    document.add_heading("{{ title }}", level=0)
    document.add_paragraph("客户/产线：{{ customer }}    生成时间：{{ generated_at }}")
    document.add_paragraph("方案概述：{{ summary }}")

    document.add_heading("01 需求描述", level=1)
    document.add_paragraph("{{ requirements_text }}")

    document.add_heading("02 视觉系统整体布局", level=1)
    document.add_paragraph("工位与光路拓扑：{{ topology_text }}")
    document.add_paragraph("光学/几何公式核算：{{ formula_text }}")

    document.add_heading("03 硬件选型配置", level=1)
    document.add_paragraph("{{ hardware_text }}")

    document.add_heading("04 视觉系统工作流程", level=1)
    document.add_paragraph("{{ workflow_text }}")

    document.add_heading("05 视觉算法推荐及基本逻辑", level=1)
    document.add_paragraph("{{ algorithm_text }}")
    document.add_heading("附注 · 配套依据、风险与验收要点", level=2)
    document.add_paragraph("{{ notes_text }}")

    document.add_paragraph("价格与口径声明：本方案硬件参数以参数库为准，未收录品类已如实标注；价格仅提供档位（经济/主流/高端），具体单价与交期以正式商务报价单为准。")
    document.save(str(target))
    return target


if __name__ == "__main__":
    path = create_word_template()
    print(f"Word template generated: {path}")
