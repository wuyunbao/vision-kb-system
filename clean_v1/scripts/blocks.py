"""Source-local extraction of manuals, SDKs and case evidence."""
from common import norm
import re
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import html as lhtml


URL = re.compile(r'https?://[^\s<>"\]\)]+', re.I)
PII = (
    (URL, '[链接已隐去]'),
    (re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'), '[邮箱已隐去]'),
    (re.compile(r'(?i)(?:[a-z0-9-]+\.)*[a-z0-9-]+\.(?:com|net|org|cn)\b(?::\d+)?(?:/[^\s<>"\]\)]+)?'), '[内部地址已隐去]'),
    (re.compile(r'(?i)\b(?:[a-z0-9-]+\.)+(?:local|lan|internal|corp)(?::\d+)?\b'), '[内部地址已隐去]'),
    (re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b'), '[IP已隐去]'),
    (re.compile(r'\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.(?:[xX*]|\d{1,3})\.(?:[xX*]|\d{1,3})\b'), '[IP已隐去]'),
    (re.compile(r'(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)'), '[手机号已隐去]'),
    (re.compile(r'(?<!\d)0\d{2,3}[-－ ]\d{7,8}(?!\d)'), '[联系电话已隐去]'),
    (re.compile(r'(?i)\bwww\.[a-z0-9.-]+\.[a-z]{2,}(?::\d+)?'), '[网址已隐去]'),
    (re.compile(r'(?im)^(?:[>\s*#-]*)(会话\s*(?:ID|编号)|用户\s*(?:ID|姓名)|Session\s*ID|生成时间|对话时间|用户名|联系人|作者)\s*[:：]\s*[^\n]+'), '[个人或会话信息已隐去]'),
    (re.compile(r'(?i)(?:session[_ -]?id|conversation[_ -]?id|会话ID)\s*[=:：]\s*[\w-]+'), '[会话标识已隐去]'),
    (re.compile(r'(?<!\w)\d{4}[-/]\d{2}[-/]\d{2}[ T]\d{2}:\d{2}(?::\d{2})?'), '[时间戳已隐去]'),
    (re.compile(r'(?:提问时间|生成时间|对话时间)\s*[：:]\s*\d{4}[-/]\d{2}[-/]\d{2}'), '[日期已隐去]'),
    (re.compile(r'(?m)^[^\n]{2,45}(?:省|市)[^\n]{2,45}(?:街|路|大道)\s*\d+\s*号[^\n]{0,25}$'), '[地址已隐去]'),
    (re.compile(r'(?i)\b(?:[a-z]:\\Users\\|/Users/|/home/)[^\s"<>]+'), '[本地地址已隐去]'),
)
MD_IMAGE = re.compile(r'!\[([^\]\n]*)\]\(\s*<?([^\s>\n)]+)>?(?:\s+"[^"]*")?\s*\)')
CAPTION = re.compile(r'^\s*(?:图\s*[\d一二三四五六七八九十]+|Fig(?:ure)?\.?\s*\d+)\s*[-.\d]*\s*[:：.、]?\s*(\S.{1,100})$', re.I)
PURPOSES = [('光路', 'optical'), ('结构|接线|架构|接口|安装', 'structure'),
            ('流程|步骤|软件界面', 'workflow'), ('工件|样品|实拍', 'workpiece'),
            ('缺陷|划痕|裂纹|瑕疵', 'defect')]


def redact(value):
    value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', value)
    for pattern, substitute in PII:
        value = pattern.sub(substitute, value)
    return value.strip()


def image_purpose(caption, default='illustration'):
    for pattern, key in PURPOSES:
        if re.search(pattern, caption):
            return key
    return default


def docx_blocks(path):
    doc = Document(path)
    for number, node in enumerate(doc.element.body, 1):
        anchor = f'正文块 {number}'
        if node.tag == qn('w:p'):
            paragraph = Paragraph(node, doc)
            style = paragraph.style.name or ''
            if style.lower().startswith('toc'):
                continue
            images = []
            for blip in node.xpath('.//a:blip'):
                link = blip.get(qn('r:embed')) or blip.get(qn('r:link'))
                if link and link in doc.part.rels:
                    rel = doc.part.rels[link]
                    images.append((link, rel.target_ref, None if rel.is_external else rel.target_part.blob))
            level = re.fullmatch(r'Heading (\d+)', style)
            yield dict(anchor=anchor, body=paragraph.text, level=int(level[1]) if level else None, images=images)
        elif node.tag == qn('w:tbl'):
            table = Table(node, doc)
            rows = [[cell.text.strip() for cell in r.cells] for r in table.rows]
            if rows:
                yield dict(anchor=anchor, body='\n'.join(' | '.join(r) for r in rows),
                           rows=rows, header=rows[0])


def md_blocks(text):
    lines = text.splitlines()
    start = 1
    section = []
    group = []
    for no, line in enumerate(lines + ['#'], 1):
        heading = re.match(r'^(#{1,6})\s*(\S.*)$', line)
        if heading or no == len(lines)+1:
            if group:
                yield dict(anchor=f'正文行 {start}–{no-1}', start=start, section=' / '.join(section),
                           body='\n'.join(group))
            if heading:
                depth = len(heading[1])
                section = section[:depth-1] + [heading[2]]
                start, group = no, [line]
        else:
            group.append(line)


def html_blocks(path):
    tree = lhtml.parse(str(path), parser=lhtml.HTMLParser(encoding='utf-8'))
    for el in tree.xpath('//script|//style|//noscript'):
        el.drop_tree()
    title = ' '.join(tree.xpath('//h1[1]//text()')).strip() or path.stem
    order = tree.xpath('//body//*[self::h1 or self::h2 or self::h3 or self::h4 or self::p or self::li or self::table or self::img]')
    section = []
    blocks = []
    current = None
    for i, el in enumerate(order, 1):
        anchor = f'HTML正文元素 {i} ({el.tag})'
        if el.tag in ('h1', 'h2', 'h3', 'h4'):
            section = section[:int(el.tag[1])-1] + [norm(el.text_content())]
            current = None
        if current is None:
            current = dict(anchor=anchor, section=' / '.join(section), body='', images=[])
            blocks.append(current)
        if el.tag == 'img':
            sibling = el.getnext()
            caption = sibling.text_content() if sibling is not None and sibling.tag in {'p','figcaption'} else el.get('alt','')
            current['images'].append((anchor, el.get('src') or '', caption))
        elif not any(p.tag == 'table' for p in el.iterancestors()):
            current['body'] += norm(el.text_content()) + '\n'
    return title, blocks


def task_types(text):
    labels = []
    if re.search(r'检测|检出|测量|尺寸|瑕疵|测高|缺陷', text):
        labels.append('detection')
    if re.search(r'定位|对位|引导|纠偏|拆垛|贴合|抓取', text):
        labels.append('positioning')
    if re.search(r'读码|条码|二维码|OCR|识别', text, re.I):
        labels.append('recognition')
    return labels or ['unknown']


def requirements_from(rows):
    return {r[0]: r[1] for r in rows if len(r) >= 2 and r[0] and r[1]
            and r[0] not in {'字段', '需求字段'} and not re.fullmatch(r'[:\-]+', r[0])}


def number_for(value, unit, labels=''):
    pattern = rf'(?<![\d.])([\d]+(?:\.\d+)?)\s*{unit}(?![A-Za-z²³])'
    values = re.findall(pattern, value, re.I)
    if len(values) == 1:
        return values[0]
    if labels:
        match = re.search(labels + r'[：:\s]*' + pattern, value, re.I)
        if match:
            return match[1]
    return None
