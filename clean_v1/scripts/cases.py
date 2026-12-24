"""Parse candidate tasks and shared BOM lines. Case overrides stay outside Git."""
import re
from collections import defaultdict
from common import ident, norm
from blocks import URL, redact, task_types, number_for, requirements_from, md_blocks


class Cases:
    def solution(self, doc, locator, title, kind, req, sections, industry=None):
        title = redact(title)
        case = ident('case', doc['document_id'], locator)
        fields = {k: redact(v) for k, v in req.items()}
        def find(*needles):
            return next((v for k, v in fields.items() if any(word in k for word in needles)), '')
        description = find('检测对象', '产品名称', '工件', '待检物')
        workpiece = description.split('，')[0] if description else None
        combined = fields.get('检测对象/材质/表面状态', '')
        material = find('材质') if not combined else ''
        surface = find('表面状态') if not combined else ''
        if combined.count('，') >= 2 and not material and not surface:
            workpiece, material, surface = combined.split('，', 2)
        environment = find('环境')
        workflow = [redact(v) for k, v in sections.items() if re.search(r'流程|算法|步骤', k)]
        workflow = [v for v in workflow if v]
        outcome = '\n'.join(redact(v) for k, v in sections.items() if re.search('评估结果|效果|验收|优势', k))
        limitations = '\n'.join(redact(v) for k, v in sections.items() if re.search('风险|限制|注意', k))
        arch = '\n'.join(redact(v) for k, v in sections.items() if re.search('架构|方案结构|系统组成', k))
        self.b.add('solution_case', case_id=case, document_id=doc['document_id'], locator=locator,
                   source_kind=kind, title=title, industry=industry, workpiece=workpiece,
                   material=material or None, surface=surface or None,
                   environment=environment or None, requirements={'source_fields': fields,
                       'source_sections': {redact(k):redact(v) for k,v in sections.items()
                                           if re.search('背景|需求|指标|技术要点|工位|需求输入|用户提问',k)}},
                   architecture=arch or None, workflow=workflow or None, outcome=outcome or None,
                   limitations=limitations or None, redacted=True, status='pending')
        tasks = []
        if kind == 'qa_example' and not re.search('方案|配置|选型|检测|定位', title):
            return case, tasks
        profiles = [(typ, title, {}) for typ in task_types(title)]
        if kind == 'implemented':
            profiles = self.b.case_rules.get(title, {}).get('tasks', profiles)
        self._add_tasks(profiles, case, title, doc, locator, fields, workflow, find, tasks)
        return case, tasks

    def _add_tasks(self, profiles, case, title, doc, locator, fields, workflow, find, tasks):
        fov = re.match(r'\s*([\d.]+)\s*(?:mm)?\s*[×x*]\s*([\d.]+)\s*mm(?!\s*[×x*])', find('视场 FOV','视场','视野'), re.I)
        if fov and not all(float(x) > 0 for x in fov.groups()):
            fov = None
        wd = number_for(find('工作距离'), 'mm')
        feature = number_for(find('最小特征'), 'mm')
        accuracy = number_for(find('精度'), 'mm', '定位精度') if '公差' not in ''.join(fields.keys()) else None
        tolerance = number_for(find('公差'), 'mm')
        cycle = number_for(find('节拍'), r's|秒')
        if cycle and float(cycle) <= 0:
            cycle = None
        elif not cycle and (ms := number_for(find('节拍'), 'ms')):
            from decimal import Decimal
            cycle = str(Decimal(ms)/1000)
        speed = number_for(find('线速','运动速度'), 'mm/s')
        if not speed and re.match(r'^0(?:\s|[（(]|$)', find('线速')):
            speed = '0'
        installation = find('安装方式')
        for typ, task_name, overrides in profiles:
            tid = ident('task', case, typ, task_name)
            tasks.append(tid)
            values = dict(
                accuracy_mm=accuracy, tolerance_mm=tolerance, fov_width_mm=fov[1] if fov else None,
                fov_height_mm=fov[2] if fov else None, wd_mm=wd,
                imaging_mode=next((d for d in ['3D结构光','3D线激光','线扫','2D','3D'] if d in title), None),
                conditions={})
            if task_name != title:
                values = dict.fromkeys(values)
            if overrides.keys() - values.keys():
                raise ValueError('案例规则含未支持的参数名')
            values.update(overrides)
            values['conditions'] = {'source_fields': fields, **(values['conditions'] or {})}
            self.b.add('case_task', task_id=tid, case_id=case, task_type=typ, original_name=task_name,
                       station=find('工位') or None, view_direction=next((d for d in ['垂直下视','侧视','俯视','仰视'] if d in installation), None),
                       inspection_area=find('待检面','检测面') or None, feature=find('最小特征','缺陷') or None,
                       feature_mm=feature if feature and float(feature)>0 and task_name == title else None,
                       speed_mm_s=speed, cycle_s=cycle, algorithm_steps=workflow or None,
                       evidence=f'{doc["source_path"]} / {locator}', **values)

    def match_bom(self, model, brand, category, specs, detail):
        candidates = self.b.models.get(norm(model).casefold(), [])
        if brand and brand not in {'—','-','/'}:
            bid = self.b.brands.get(norm(brand).casefold()) or self.b.brands.get(norm(brand).split('/')[0].casefold())
            if bid:
                candidates = [p for p in candidates if p['brand_id'] == bid]
            else:
                return None
        if category:
            candidates = [p for p in candidates if p['category_id'] == category]
        hits = [variant for product in candidates for variant in self.variant_pool[product['product_id']]]
        if len(hits) > 1:
            for pattern in [r'白色|红色|绿色|蓝色|黑白|彩色', r'(?<![A-Z0-9])(?:M\d+(?:\.\d+)?|[CF])\s*(?:接口|口)']:
                values = re.findall(pattern, specs)
                if len(set(values)) == 1:
                    selected = [hit for hit in hits if values[0] in hit[1].get('color','') or
                                values[0].replace('口','').replace('接口','').strip() in {
                                    hit[1].get('interface',''), hit[1].get('lensinterface','')}]
                    if selected:
                        hits = selected
        if len(hits) > 1:
            positions = [(p,n) for p,n in re.findall(r'产品csv/([a-z]+\.csv)\s*第\s*(\d+)\s*行', detail)]
            located = [hit for hit in hits if any(hit[2].endswith('/'+p) and hit[3].endswith(f'物理行 {n}')
                                                   for p,n in positions)]
            if len(located) == 1:
                hits = located
        return hits[0] if len(hits) == 1 else None

    def bom(self, case, tasks, doc, line_no, locator, fields, detail, kind, task_indices=None):
        model = fields.get('型号','').strip('* ')
        component = fields.get('部件') or fields.get('名称')
        if not component:
            return
        brand = fields.get('品牌') or fields.get('厂家')
        category_label = fields.get('品类') or fields.get('类别') or component
        known_categories = {r['name_zh']:r['category_id'] for r in self.b.rows['category']}
        known_categories.update({'背光源':'backlight','远心镜头':'telecentriclens','3D结构光相机':'threestructuredcamera',
                                 '3D线激光相机':'threelinescancamera','线扫相机':'linescancamera','环形光源':'ringlight',
                                 '条形光源':'striplight','同轴光源':'coaxiallight','普通工业镜头':'normallens'})
        category = known_categories.get(category_label)
        specs = fields.get('关键参数','')
        match = self.match_bom(model, brand, category, specs, detail)
        status = 'unneeded' if model.startswith('无需') else ('missing' if re.search(r'未收录|待补录|未给出|通用|待选|暂无',model) or
                  model in {'','—','-','/'} else ('matched' if match else 'unresolved'))
        qty = re.fullmatch(r'([1-9]\d*(?:\.\d+)?)(?:\s*([台套件个只根条块张路]))?', fields.get('数量','').strip())
        bid = ident('bom', case, line_no)
        check = fields.get('校核结论','')
        evidence = f'{doc["source_path"]} / {locator}'
        if fields.get('来源字段'):
            evidence += f' / 来源字段 {redact(fields["来源字段"])}'
        if match and status == 'matched':
            evidence += f' / 回查 {match[2]} {match[3]}'
        if task_indices is not None and any(type(i) is not int or not 0 <= i < len(tasks) for i in task_indices):
            raise ValueError('BOM 规则关联了不存在的任务')
        targets = [tasks[i] for i in task_indices] if task_indices is not None else tasks if len(tasks) == 1 else []
        self.b.add('case_bom', bom_id=bid, case_id=case, line_no=line_no, component=redact(component),
                   category_id=category, brand_raw=redact(brand) if brand else None,
                   model_raw=redact(model) or None, variant_id=match[0] if status == 'matched' else None,
                   match_status=status, qty=qty[1] if qty and status != 'unneeded' else None,
                   share_key=ident('shared', case, line_no) if len(targets) > 1 else None,
                   unit=redact(fields.get('单位','')) or (qty[2] if qty else None),
                   key_specs={'historical_text':redact(specs)}, evidence=evidence,
                   check_result=redact(check) or None,
                   risk='历史资料中的配置及校核需复核' if kind != 'implemented' or status != 'matched' else None)
        for task in targets:
            self.b.add('case_bom_task', case_id=case, bom_id=bid, task_id=task)
        if status in {'missing','unresolved'}:
            self.b.issue(doc['source_path'],locator,'历史BOM缺型号或无法唯一回查规格',
                         field=component,raw=redact(model),kind='bom_review',
                         impact='无法按该历史行进行规格查询或报价',action='补录或核对规格、数量和适用任务')

    def industry_case(self, doc, blocks, industry):
        sections = defaultdict(str)
        for block in blocks:
            sections[block['section']] += block['body']
        req = {}
        raw = '\n'.join(v for k,v in sections.items() if re.search('需求|指标|技术要点', k))
        for label, val in re.findall(r'(?m)([\u4e00-\u9fffA-Z]{2,12})[：:]\s*([^\n]+)', raw):
            if label in {'精度','定位精度','检测精度','节拍','工作距离','视场','工件','检测对象','材质','表面状态','环境','生产节拍','运动速度','线速'}:
                req[label] = val
        case, _ = self.solution(doc,'HTML 正文',doc['title'],'industry',req,sections,industry)
        for block in blocks:
            cid = self.chunk(doc, block['anchor'], block['body'] or '[案例图引用]',
                             section=block['section'])
            self.contextualize(cid, block['body'])
            for locator, uri, caption in block['images']:
                aid = self.external(doc,cid,locator,uri,caption,'case_image')
                if aid:
                    self.b.add('case_asset',link_id=ident('ca',case,locator),case_id=case,asset_id=aid,
                               caption=redact(caption) or None,locator=locator,status='pending')

    def implemented(self, doc, text):
        matches = list(re.finditer(r'(?m)^## (案例 \d+[：:].+)$', text))
        for i, match in enumerate(matches):
            begin = text[:match.start()].count('\n')+1
            body = text[match.start():matches[i+1].start() if i+1<len(matches) else len(text)]
            sections = {}
            current, section_pattern = '案例', re.compile(r'^###\s+(.+)$')
            bom_rows, req_rows = [], []
            header = None
            for offset, line in enumerate(body.splitlines()):
                heading = section_pattern.match(line)
                if heading:
                    current = heading[1]
                sections[current] = sections.get(current,'')+line+'\n'
                if not line.startswith('|'):
                    continue
                cells = [v.strip() for v in line.strip('|').split('|')]
                if cells[0] == '部件' and '型号' in cells:
                    header = cells
                elif 'BOM' in current and header and len(cells) == len(header) and not cells[0].startswith('---'):
                    bom_rows.append((begin+offset,dict(zip(header,cells))))
                elif '需求输入' in current and len(cells) == 2:
                    req_rows.append(cells)
            locator = f'正文行 {begin} / 案例 {i+1}'
            case,tasks = self.solution(doc,locator,match[1],'implemented',requirements_from(req_rows),sections)
            match_rules = self.b.case_rules.get(redact(match[1]), {})
            assignments = match_rules.get('components', {})
            for line_no,(lineno,fields) in enumerate(bom_rows,1):
                self.bom(case,tasks,doc,line_no,f'正文行 {lineno}',fields,body,'implemented',
                         assignments.get(fields['部件']))
            if match_rules.get('review'):
                self.b.issue(doc['source_path'], locator, match_rules['review'], kind='historical_check')
        self.plain_blocks(doc,list(md_blocks(text)))

    def example_cases(self, doc, blocks, kind):
        starts = [i for i, b in enumerate(blocks) if b.get('level') == 2 and re.match(r'范例\s*\d+[：:]',b['body'])]
        for i, begin in enumerate(starts):
            subset = blocks[begin:starts[i+1] if i+1<len(starts) else len(blocks)]
            locator = subset[0]['anchor']
            req = {}
            configs = []
            sections = defaultdict(str)
            section = '范例'
            for block in subset:
                txt = block['body']
                if block.get('level'):
                    section = txt
                if re.match(r'0[1-6]\s+\S+',txt):
                    section = txt
                sections[section] += txt+'\n'
                rows = block.get('rows')
                if not rows:
                    continue
                header = rows[0]
                if header[:2] == ['需求字段','取值']:
                    req.update(requirements_from(rows[1:]))
                if '型号' in header and ('部件' in header or '名称' in header):
                    configs.append((block['anchor'],header,rows[1:]))
                if '逻辑流程' in txt or '评估结果' in txt:
                    sections['算法流程' if '逻辑流程' in txt else '评估结果'] += txt+'\n'
            case,tasks = self.solution(doc,locator,subset[0]['body'],kind,req,sections)
            # The report may repeat the same BOM. Prefer the final BOM with units when present.
            selected = [g for g in configs if '单位' in g[1]] or configs
            seen = set()
            line = 0
            for anchor, header, rows in selected:
                for row_i, row in enumerate(rows,2):
                    fields = dict(zip(header,row))
                    key = (fields.get('型号'),fields.get('名称') or fields.get('部件'),fields.get('数量'))
                    if key in seen:
                        continue
                    seen.add(key)
                    line += 1
                    self.bom(case,tasks,doc,line,f'{anchor} / 表格行 {row_i}',fields,'',kind)
            for block in subset:
                body = block['body']
                if not body.startswith(('图示','图：','图:')):
                    continue
                for n, link in enumerate(URL.findall(body),1):
                    location = f'{block["anchor"]} / 引用 {n}'
                    aid = self.external(doc, None, location, link.rstrip('）］，。'), re.split('[（(]',body)[0], 'case_image')
                    if aid:
                        self.b.add('case_asset',link_id=ident('ca',case,location),case_id=case,asset_id=aid,
                                   caption=redact(re.split('[（(]',body)[0]),locator=location,status='pending')
        self.plain_blocks(doc,blocks)
