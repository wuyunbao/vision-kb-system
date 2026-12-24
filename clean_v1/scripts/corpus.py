"""Source-local extraction of manuals, SDKs and case evidence."""
import hashlib
import io
import re
from collections import Counter, defaultdict

import pypdfium2 as pdf
from PIL import Image
from openpyxl import load_workbook

from common import ident, norm
from blocks import (URL, MD_IMAGE, CAPTION, redact, image_purpose, docx_blocks, md_blocks, html_blocks)
from cases import Cases


class Corpus(Cases):
    def __init__(self, batch):
        self.b = batch
        self.seq = Counter()
        self.doc_assets = defaultdict(list)
        self.doc_text = defaultdict(dict)
        self.exact_hash = {}
        self.asset_cache = {}
        self.variant_pool = defaultdict(list)
        self.doc_category = {
            '红外热像': 'infraredtemperaturecamera', '近红外相机': 'nircamera',
            '工业面阵相机': 'normalcamera', '面阵工业相机': 'normalcamera',
            '工业线阵相机': 'linescancamera', '线阵工业相机': 'linescancamera',
            '3D结构光': 'threestructuredcamera', '3D线激光': 'threelinescancamera',
            '线激光硬件': 'threelinescancamera', '3D激光轮廓': 'threelinescancamera',
            '智能相机': 'smartcamera', '读码器': 'codereader',
        }
        for vid, (pid, row, path, locator) in batch.variants.items():
            self.variant_pool[pid].append((vid, row, path, locator))

    def document(self, src, title, kind):
        did = ident('doc', src)
        version = re.search(r'(?i)(?:v(?:er)?|rev)\s*(\d+(?:\.\d+)+)', title)
        brand = None
        if src.startswith('手册/'):
            brand = self.b.brands.get(src.split('/')[1].casefold())
        hints = [bid for alias, bid in self.b.brands.items() if len(alias) >= 2 and
                 ((alias.isascii() and re.search(r'(?<![\w])'+re.escape(alias)+r'(?![A-Za-z])', title, re.I))
                  or (not alias.isascii() and alias in title))]
        if brand is None and len(set(hints)) == 1:
            brand = hints[0]
        category = next((c for needle, c in self.doc_category.items() if needle.lower() in title.lower()), None)
        series = re.search(r'(?<![A-Za-z0-9])((?:[A-Z]+-)?[A-Z]{1,7}\d+[A-Z0-9-]*)\s*系列', title)
        intents = [kind]
        if re.search(r'故障|常见问题|问题手册', title):
            intents.append('troubleshooting')
        if '原理' in title:
            intents.append('principles')
        row = self.b.add('document', document_id=did, batch_id=self.b.batch, title=redact(title), doc_type=kind,
                         source_path=src, sha256=self.b.files[src], version=version[1] if version else None,
                         language='zh' if re.search('[\u4e00-\u9fff]', title) else None,
                         brand_id=brand, category_id=category, series=series[1] if series else None,
                         intents=intents, text_quality='pending', image_status='unreviewed',
                         redacted=False, status='pending')
        if category:
            self.b.add('document_product', link_id=ident('dp', did, category), document_id=did,
                       category_id=category, evidence=f'文档标题 {redact(title)}', status='pending', confidence='0.9')
        if series:
            self.b.add('document_product', link_id=ident('dp', did, series[1]), document_id=did,
                       series=series[1], evidence=f'文档标题明确标注 {series[0]}', status='pending', confidence='0.9')
        return row

    def chunk(self, doc, anchor, body, *, section=None, page=None, kind='text', metadata=None,
              header=None, question=None, answer=None, evidence=None):
        did = doc['document_id']
        body = redact(body)
        if not body:
            return None
        self.seq[did] += 1
        seq = self.seq[did]
        cid = ident('chunk', did, anchor, seq)
        self.b.add('chunk', chunk_id=cid, document_id=did, seq=seq, kind=kind,
                   section_path=redact(section) if section else None, page_from=page, page_to=page,
                   anchor=anchor, body=body, question=redact(question) if question else None,
                   answer=redact(answer) if answer else None, table_header=[redact(v) for v in header] if header else None,
                   metadata=metadata, evidence=redact(evidence) if evidence else f'{doc["source_path"]} / {anchor}',
                   redacted=True, status='pending')
        self.doc_text[did][cid] = body
        return cid

    def external(self, doc, cid, locator, url, caption, default):
        if not url:
            return None
        src = doc['source_path']
        aid = ident('external', src, url)
        self.b.external.append(dict(source_path=src, locator=locator, original_url=url, asset_id=aid))
        if aid not in self.asset_cache:
            self.asset_cache[aid] = self.b.add(
                'asset', asset_id=aid, batch_id=self.b.batch, original_path=f'{src} / {locator} [受限原始引用]',
                purpose=image_purpose(caption, default), quality='external' if url.startswith(('https:', 'http:', '//')) else 'missing',
                decoded=False, displayable=False, status='pending')
        if cid:
            self.link(aid, cid, caption, locator)
        self.doc_assets[doc['document_id']].append(aid)
        return aid

    def link(self, aid, cid, caption, locator):
        key = aid, cid
        if key in self.linked_images:
            return
        self.linked_images.add(key)
        self.b.add('asset_chunk', asset_id=aid, chunk_id=cid, caption=redact(caption) or None, locator=locator,
                   context_text=self.chunk_context.get(cid), status='pending')

    def local_image(self, doc, cid, locator, relation, content, caption):
        src = doc['source_path']
        digest = hashlib.sha256(content).hexdigest()
        aid = ident('image', src, digest)
        if aid not in self.asset_cache:
            form = storage = width = height = None
            decoded = False
            purpose = image_purpose(caption)
            try:
                with Image.open(io.BytesIO(content)) as image:
                    image.load()
                    width, height = image.size
                    form = image.format
                    decoded = True
                if min(width, height) < 65 or width*height < 22000:
                    return None
                target = self.b.output / 'assets' / (digest + '.' + {'JPEG':'jpg','PNG':'png','TIFF':'tif',
                                          'GIF':'gif','BMP':'bmp','WEBP':'webp'}.get(form, 'img'))
                target.parent.mkdir(exist_ok=True)
                if not target.exists():
                    target.write_bytes(content)
                storage = target.relative_to(self.b.output.parent).as_posix()
            except (OSError, ValueError, Image.DecompressionBombError):
                self.b.issue(src, locator, '提取的文档图像无法解码', kind='document_image_decode')
            self.asset_cache[aid] = self.b.add('asset', asset_id=aid, batch_id=self.b.batch,
                original_path=f'{src} / {locator} / {relation}', storage_key=storage, sha256=digest, format=form,
                width_px=width, height_px=height, purpose=purpose, quality='review' if decoded else 'undecodable',
                decoded=decoded, displayable=False, status='pending')
        self.b.media_refs.append(dict(source_path=src, locator=locator, asset_id=aid, relationship=relation))
        self.doc_assets[doc['document_id']].append(aid)
        if cid:
            self.link(aid, cid, caption, locator)
        return aid

    def contextualize(self, cid, body):
        if cid:
            self.chunk_context[cid] = redact(body)[:500]

    def media_in_markdown(self, doc, block, cid):
        for i, match in enumerate(MD_IMAGE.finditer(block['body']), 1):
            line = block.get('start',1) + block['body'][:match.start()].count('\n')
            self.external(doc, cid, f'正文行 {line} / 图 {i}', match[2], match[1], 'illustration')

    def plain_blocks(self, doc, blocks):
        trail = []
        for index, block in enumerate(blocks):
            text = block['body']
            depth = block.get('level')
            if depth:
                trail = trail[:depth-1] + [text]
            section = block.get('section') or ' / '.join(trail)
            body = MD_IMAGE.sub(lambda m: '[图]' + m[1], text)
            images = block.get('images', [])
            caption = next((m[0] for t in blocks[index:index+3] if (m := CAPTION.match(t['body']))), '')
            if images and not caption and depth is None:
                caption = section.split(' / ')[-1]
            header = block.get('header')
            if header is None and text.startswith('|'):
                header = [x.strip() for x in text.splitlines()[0].strip('|').split('|')]
            if section and re.search('操作|步骤|安装', section) and not header:
                kind = 'step'
            else:
                kind = 'table' if header else 'text'
            cid = self.chunk(doc, block['anchor'], body or (caption or '[图像位置]' if images else ''),
                             section=section, kind=kind, header=header)
            self.contextualize(cid, body)
            if images:
                for rel, target, content in images:
                    if content is not None:
                        self.local_image(doc, cid, block['anchor']+' / '+rel, target, content, caption)
                    else:
                        self.external(doc, cid, block['anchor']+' / '+rel, target, caption, 'illustration')
            if MD_IMAGE.search(text):
                self.media_in_markdown(doc, block, cid)

    def parse_pdf(self, doc, path):
        src = doc['source_path']
        review_count = 0
        reading = 0
        with pdf.PdfDocument(path) as source:
            doc['page_count'] = len(source)
            for index in range(len(source)):
                page = source[index]
                text_page = page.get_textpage()
                body = text_page.get_text_bounded().replace('\r\n','\n').strip()
                count = len(re.findall(r'\w', body))
                text_page.close()
                bad = count < 35 or body.count('\ufffd') > max(3, count // 20) or bool(re.search(r'[\ue000-\uf8ff]{4,}', body))
                self.b.page_review.append(dict(source_path=src, page=index+1, text_chars=count,
                                               status='需OCR或人工检查' if bad else '有可抽取文字层'))
                review_count += bad
                reading += bool(body)
                locator = f'第 {index+1} 页'
                captions = [line.strip() for line in body.splitlines() if CAPTION.match(line)]
                header = next((re.split(r'\s{2,}', line.strip()) for line in body.splitlines()
                               if re.search(r'参数|型号|规格', line) and re.search(r'\S\s{2,}\S', line)), None)
                cid = self.chunk(doc, locator, body, page=index+1, header=header,
                                 kind='table' if header else 'text',
                                 metadata={'ocr_review_required': True} if bad else None)
                self.contextualize(cid, body)
                # Extract only identifiable figures. The remaining pages stay traceable to the PDF.
                if captions:
                    for obj_no, obj in enumerate(page.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE]), 1):
                        width, height = obj.get_px_size()
                        if min(width, height) < 85 or width*height < 40000 or max(width,height)/min(width,height)>8:
                            continue
                        content = io.BytesIO()
                        try:
                            obj.extract(content)
                            self.local_image(doc, cid, f'{locator} / 图像对象 {obj_no}', '嵌入图像',
                                             content.getvalue(), captions[0] if len(captions) == 1 else '')
                        except (ValueError, OSError, RuntimeError) as exc:
                            self.b.issue(src, f'{locator} / 图像对象 {obj_no}', str(exc), kind='document_image_extract')
                page.close()
        doc['text_quality'] = 'ocr_review' if review_count else 'text_extracted'
        if review_count:
            self.b.issue(src, '逐页复核清单', f'{review_count}/{doc["page_count"]} 页文字层稀少或疑似异常',
                         kind='pdf_ocr', impact='这些页的内容需要OCR或人工定位', action='按页核对原件并补充文字')
        return reading

    def faq(self, doc, text):
        headings = list(re.finditer(r'(?m)^###\s+(Q\d+)\s+(.+)$', text))
        for i, match in enumerate(headings):
            body = text[match.end():headings[i+1].start() if i+1 < len(headings) else len(text)]
            answer = re.search(r'\*\*答\*\*[：:]\s*(.*?)(?=\n\*\*依据|\Z)', body, re.S)
            evidence = re.search(r'\*\*依据\*\*[：:]\s*([^\n]+)', body)
            tags = {label: redact(v.strip()) for label, v in re.findall(r'\*\*(分类|品类|品牌)\*\*[：:]\s*([^|\n]+)', body)}
            line = text[:match.start()].count('\n')+1
            if answer:
                self.chunk(doc, f'正文行 {line} / {match[1]}', match[2]+'\n'+answer[1], kind='faq',
                           section=match[1], question=match[2], answer=answer[1], metadata=tags,
                           evidence=evidence[1] if evidence else None)
            else:
                self.b.issue(doc['source_path'], f'正文行 {line}', 'FAQ 无可定位答案', kind='faq_format')

    def model_links(self, doc):
        if doc['doc_type'] not in {'manual', 'sdk'}:
            return
        brand = doc.get('brand_id')
        if not brand:
            return
        groups = [candidate for candidate in self.b.products.values()
                  if candidate['brand_id'] == brand and candidate['model_kind'] == 'exact'
                  and len(candidate['model_search']) >= 5 and re.search(r'\d', candidate['model_search'])]
        if not groups:
            return
        by_model = defaultdict(list)
        for product in groups:
            by_model[product['model_search']].append(product)
        alternatives = '|'.join(re.escape(model) for model in sorted(by_model, key=lambda v: (-len(v), v)))
        pattern = re.compile(r'(?<![a-z0-9_/-])(?:'+alternatives+r')(?![a-z0-9_/-])', re.I)
        texts = self.doc_text[doc['document_id']]
        seen = set()
        for cid, body in texts.items():
            body = norm(body)
            for match in pattern.finditer(body):
                for product in by_model[match[0].casefold()]:
                    if product['product_id'] in seen:
                        continue
                    seen.add(product['product_id'])
                    self.b.add('document_product', link_id=ident('dp', doc['document_id'], product['product_id']),
                        document_id=doc['document_id'], product_id=product['product_id'], confidence='0.8',
                        evidence=f'{cid} / '+body[max(0,match.start()-35):match.end()+35].replace('\n',' '),
                        status='pending')

    def run(self):
        self.linked_images = set()
        self.chunk_context = {}
        files = self.b.files
        for src in sorted(files, key=lambda p: (not p.startswith('手册/'), not p.startswith('SDK/'),
                                                 not p.startswith('案例/'), p)):
            path = self.b.source / src
            ext = path.suffix.lower()
            if ext not in {'.md','.docx','.pdf','.html'} or path.name.startswith('README'):
                continue
            if src.startswith('手册/'):
                kind = 'manual'
            elif src.startswith('SDK/'):
                kind = 'sdk'
            elif src.startswith('案例/'):
                kind = 'industry_case'
            elif '已落地选型案例' in src:
                kind = 'implemented_cases'
            elif '方案生成范例' in src:
                kind = 'ai_examples'
            elif '问答范例' in src:
                kind = 'qa_examples'
            elif '常见问答FAQ' in src:
                kind = 'faq'
            elif '选型规则' in src:
                kind = 'selection_rules'
            elif '待业务处理' in src:
                kind = 'internal_backlog'
            else:
                kind = 'knowledge'
            print(f'资料 {src}', flush=True)
            self._parse_source(src, path, ext, kind)
        # Sources explicitly excluded from retrieval remain available for their separate workflows.
        evaluation = self.b.source / '补充资料/评测基准集.xlsx'
        workbook = load_workbook(evaluation,read_only=True,data_only=True)
        ids = {str(x).strip() for sheet in workbook for row in sheet.values for x in row
               if re.fullmatch(r'S\d{3}',str(x).strip())}
        workbook.close()
        missing = sorted({f'S{i:03d}' for i in range(1,97)} - ids)
        self.b.issue(evaluation.relative_to(self.b.source).as_posix(),'评测样本ID',
                     f'实测 {len(ids)} 个样本ID，说明口径为 96 个',kind='evaluation_coverage',
                     raw='、'.join(missing),impact='评测资料隔离',action='由评测负责人补齐或调整基线')

    def _parse_source(self, src, path, ext, kind):
        title = re.sub(r'_(?:20\d{12})_\d{15,}', '', path.stem)
        blocks = None
        if ext == '.html':
            title, blocks = html_blocks(path)
        doc = self.document(src,title,kind)
        old = self.exact_hash.get(doc['sha256'])
        if old:
            doc.update(text_quality='duplicate',image_status='duplicate',is_current=False,status='retired')
            self.b.issue(src,'全文','文件哈希与其他文档完全相同',kind='document_duplicate',raw=old)
            return
        self.exact_hash[doc['sha256']] = src
        if ext == '.pdf':
            self.parse_pdf(doc,path)
        elif ext == '.docx':
            blocks = list(docx_blocks(path))
            if kind in {'ai_examples','qa_examples'}:
                self.example_cases(doc,blocks,'ai_example' if kind == 'ai_examples' else 'qa_example')
            else:
                self.plain_blocks(doc,blocks)
        elif ext == '.html':
            self.industry_case(doc,blocks,path.parent.name)
        else:
            content = path.read_text(encoding='utf-8-sig')
            if kind == 'faq':
                self.faq(doc, content)
            elif kind == 'implemented_cases':
                self.implemented(doc,content)
            else:
                self.plain_blocks(doc, list(md_blocks(content)))
        if doc['text_quality'] == 'pending':
            doc['text_quality'] = 'text_extracted' if self.seq[doc['document_id']] else 'empty'
        ids = self.doc_assets.pop(doc['document_id'], [])
        qualities = {self.asset_cache[aid]['quality'] for aid in ids}
        doc['image_status'] = ('local_and_unresolved' if 'review' in qualities and qualities & {'external','missing'}
                               else 'local_pending' if 'review' in qualities
                               else 'unresolved_reference' if ids else 'none_indexed')
        doc['redacted'] = True
        self.model_links(doc)
        self.doc_text.pop(doc['document_id'],None)
