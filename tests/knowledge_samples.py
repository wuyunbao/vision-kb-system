"""合成问答及手册片段。编号、锚点、版本和权限仅用于验证检索归属。"""


from dataclasses import replace

from rag_service.brands import load_brands
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.knowledge_catalog import (
    KnowledgeDocument, KnowledgeFragment, MemoryKnowledgeCatalog, Original, Passage,
)
from rag_service.knowledge_retrieval import lookup_knowledge

BRANDS = load_brands()
CTX = QueryContext("request", frozenset({"demo"}), "batch")
FAQ = KnowledgeDocument(document_id="faq", title="常见问答FAQ.md", revision="sample",
                        scope="demo", batch="batch", kind="faq", applicability="general")
MANUAL = replace(FAQ, document_id="manual", title="机器视觉原理手册.md", kind="manual")
ROWS = (
    ("Q002", "第16–19行", "相机连接后反复掉线怎么排查？",
     "检查供电与链路。将供电方式和 normalcamera.power 对照，再测试 PoE 和独立供电。"),
    ("Q003", "第21–24行", "持续采集丢帧时帧率为什么上不去？",
     "比较带宽和算力。F03 示例：B = W×H×fps×bit÷8×1.15，检查是否超过实测带宽的 85%。"),
    ("Q004", "第26–29行", "图像整体偏暗怎样排查？", "先加光并观察变化，记录增益。"),
    ("Q005", "第31–34行", "图像过曝发白如何调整光圈和曝光？", "先降光源亮度，再逐项检查脉宽、曝光和光圈。"),
    ("Q006", "第36–39行", "工件运动时出现拖影怎么处理？", "参考 F06，比较短曝光、频闪和全局快门的效果。"),
    ("shutter", "1.2 第83–87行", "全局快门与卷帘快门",
     "全局快门（Global Shutter）同步曝光。卷帘快门（Rolling Shutter）各行的曝光起点不同。\n\n"
     "运动时即便单帧拖影达标，逐行采样也会引起几何失真，例如倾斜或果冻效应。"
     "可用高速运动和静态样件对比定位与尺寸测量效果。"),
    ("dark", "3.1 第314行", "暗场（低角度）",
     "| 暗场 | 低角度照明使平面反射避开镜头，划痕处散射形成亮线 | 表面划痕、裂纹、毛刺 |"),
)


def fragment(d: KnowledgeDocument, fid: str, anchor: str, section: str, text: str) -> KnowledgeFragment:
    return KnowledgeFragment(scope="demo", batch="batch", document_id=d.document_id, revision=d.revision,
                             fragment_id=fid, anchor=anchor, section=section, text=text)


def memory(docs: tuple[KnowledgeDocument, ...], fragments: tuple[KnowledgeFragment, ...]) -> MemoryKnowledgeCatalog:
    originals = tuple(Original(scope=f.scope, batch=f.batch, document_id=f.document_id, revision=f.revision,
                               fragment_id=f.fragment_id, passage=Passage(f.anchor, f.text, f.page, f.section))
                      for f in fragments)
    return MemoryKnowledgeCatalog(docs, fragments, originals)


def sample() -> MemoryKnowledgeCatalog:
    return memory((FAQ, MANUAL), tuple(fragment(FAQ if k.startswith("Q") else MANUAL, k,
                                              k + " " + a if k.startswith("Q") else a, s, t)
                                      for k, a, s, t in ROWS))


def search(question: str, data: MemoryKnowledgeCatalog | None = None, **kw: object) -> RetrievalResult:
    return lookup_knowledge(RetrievalRequest(question=question, **kw), BRANDS, data or sample(), CTX)
