#!/usr/bin/env python3
"""Optional real-platform acceptance. Explicit config + inherited secrets; never reads .env.
Creates configured runs via API; PostgreSQL connection is read-only. No asset/model writes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit, quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]


class CheckFailed(RuntimeError):
    pass


def require(condition, reason):
    if not condition:
        raise CheckFailed(reason)


def error_reason(exc):
    if isinstance(exc, CheckFailed):
        return str(exc)
    name = type(exc).__name__
    if name == 'ForbiddenModelError':
        return '检测到被禁模型或提供商，已拒绝执行'
    if name == 'HTTPError':
        return f'接口请求失败，HTTP 状态 {exc.code}'
    if isinstance(exc, KeyError):
        return f'缺少配置或环境变量：{exc.args[0]}'
    return f'执行异常（{name}），请核对本机服务、连接配置和依赖'


class API:
    def __init__(self, base, token):
        parsed = urlsplit(base)
        require(parsed.scheme in ('http', 'https') and parsed.hostname in ('127.0.0.1', 'localhost', '::1'),
                '只接受本机服务地址')
        self.base, self.token = base.rstrip('/'), token

    def request(self, method, path, payload=None, *, binary=False):
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        request = Request(self.base + '/api/v1' + path, data=data, method=method,
                          headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        with urlopen(request, timeout=60) as response:
            raw = response.read()
        if binary:
            return raw
        value = json.loads(raw)
        require(value.get('code', 0) in (0, 200) and value.get('success', True) is not False, '接口返回失败')
        return value.get('data', value)

    def wait(self, run_id, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            detail = self.request('GET', '/skill-runs/' + run_id)
            status = detail.get('status')
            if status in ('success', 'failed', 'cancelled', 'blocked', 'completed'):
                require(status in ('success', 'completed'), f'运行 {run_id} 终止状态：{status}')
                return detail
            time.sleep(2)
        raise CheckFailed(f'运行 {run_id} 等待超时；脚本未取消该运行')


def floor_from(detail):
    analysis = detail.get('analysis_result') or {}
    trace = detail.get('trace') or {}
    agent = trace.get('agent_trace') or trace
    floor = analysis.get('evidence_floor') or agent.get('evidence_floor')
    require(isinstance(floor, dict) and floor.get('schema_version') == 'evidence_floor/v1'
            and floor.get('findings'), '缺少有效依据 floor 审计或结论')
    for finding in floor['findings']:
        require(finding.get('verdict') in ('已核对依据', '需人工'), '依据 floor 状态非法')
        # Rejecting a citation is the floor working; it must turn the finding into 需人工.
        rejected = finding.get('rejected_citations') or 'citation_rejected' in finding.get('gap_reasons', [])
        require(not rejected or finding.get('verdict') == '需人工', '被拒引用的结论没有降为需人工')
    return floor, agent


def check_single(detail):
    floor, agent = floor_from(detail)
    analysis = detail.get('analysis_result') or {}
    output = analysis.get('output') or floor.get('original_output')
    require(isinstance(output, str) and output.strip() and '[mock]' not in output, '收尾输出为空或来自 mock')
    require(agent.get('tool_calls'), '缺少实际工具调用审计')
    require(not any('finalize_failed' in str(w) for w in detail.get('warnings', [])), '工具收尾失败')


def check_table(summary, children, expected_groups):
    require(summary.get('kind') == 'user_table_review/v1', '表格未走通用逐对象 skill 路径')
    items = summary.get('items') or []
    require(items and not summary.get('unfinished'), '表格未全部收尾或对象为空')
    actual = Counter(tuple(sorted(i.get('row_indices') or [])) for i in items)
    require(actual == Counter(tuple(sorted(g)) for g in expected_groups), '对象分组/数量与配置不一致')
    failed = [i for i in items if i.get('execution_status') != 'success']
    # Object failures are isolated by design: they must be recorded, not abort the table.
    require(all(i.get('error_code') or i.get('safe_reason') for i in failed), '失败对象缺少失败原因')
    require(len(failed) <= max(1, len(items) // 10), f'技术失败对象过多：{len(failed)}/{len(items)}')
    for item in items:
        if item.get('execution_status') != 'success':
            continue
        result = item.get('result') or {}
        child = item.get('child_run') or {}
        run_id = child.get('run_id')
        require(run_id in children, '成功对象缺少子运行')
        require(result.get('extracted_conclusion') and result.get('findings'), '对象结论不可提取')
        require(result.get('child_run_id') == run_id and result.get('evidence_authority') == 'child_evidence_floor',
                '对象依据权威不是对应子运行 floor')
        floor, _ = floor_from(children[run_id])
        require(child.get('evidence_floor') == floor, '父运行保存的 floor 与子运行不一致')
        require(len(result['findings']) == len(floor['findings']), '对象结论条数与子 floor 不一致')
        for projected, original in zip(result['findings'], floor['findings']):
            for key in ('require', 'review_reasons', 'rejected_citations'):
                require(projected.get(key) == original.get(key), f'对象依据字段 {key} 与子运行不一致')
            require(projected.get('floor_verdict') == original.get('verdict'), '对象依据状态与子运行不一致')
            source_basis = lambda finding: [b for b in finding.get('basis', []) if b.get('kind') != 'record']
            require(source_basis(projected) == source_basis(original), '对象资料依据与子运行不一致')
            require(all(b in projected.get('basis', []) for b in original.get('basis', [])), '对象丢失子运行原始依据')


def check_export(raw):
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(raw), read_only=True, data_only=False)
    try:
        require(book.sheetnames, '导出工作簿为空')
        for sheet in book:
            require(sheet.max_row > 0, '导出包含空表')
            headers = next(sheet.iter_rows(values_only=True))
            require(all(not re.search(r'[A-Za-z]', str(h or '')) for h in headers), f'工作表 {sheet.title} 存在英文表头')
            if sheet.title == '技术明细':
                require(book.sheetnames[-1] == '技术明细', '技术明细应在末尾')
                require(headers == ('对象', '类别', '运行编号', '明细'), '技术明细表头不符合合同')
                continue
            for row in sheet.iter_rows(values_only=True):
                for value in row:
                    if isinstance(value, str):
                        text = value.lstrip().removeprefix("'")
                        # Soft-truncated serialized objects are still raw JSON display.
                        require(not re.match(r'^(?:\{\s*"|\[\s*(?:\{|"))', text), '导出包含 JSON 原文（含截断内容）')
                        if text.startswith(('{', '[')):
                            try:
                                parsed = json.loads(text)
                            except ValueError:
                                continue
                            require(not isinstance(parsed, (dict, list)), '导出包含 JSON 原文')
    finally:
        book.close()


def check_document_table(detail, document_ids):
    require(detail.get('status') == 'success', '文档整理运行未成功')
    analysis = detail.get('analysis_result') or {}
    table = analysis.get('output_object') or {}
    floor, agent = floor_from(detail)
    require(table.get('columns') and table.get('rows'), '宿主整理表格为空')
    completion = table.get('completion') or {}
    require({'status', 'reason', 'row_count', 'last_basis_page_no', 'notice'} <= set(completion), 'completion 字段不齐全')
    require(completion['row_count'] == len(table['rows']), 'completion 行数不一致')
    require(completion['status'] in ('complete', 'partial') and
            (completion['status'] == 'complete' or completion['reason'] and completion['notice']), '整理未完成且没有真实原因')
    progress = table.get('reading_progress') or []
    require(progress and set(document_ids) <= {p.get('document_id') for p in progress}, '指定文档缺少 reading_progress')
    for entry in progress:
        require({'document_id','document_name','start_page_no','last_delivered_page_no',
                 'next_page_no','next_offset','complete','notice','scope'} <= set(entry), 'reading_progress 字段不齐全')
        require(type(entry['complete']) is bool and (entry['complete'] or entry['next_page_no'] is not None), '阅读范围没有完整状态或续读位置')
    require(completion['status'] != 'complete' or all(p['complete'] for p in progress), '尚有未读范围却声称完成整理')
    sources = (agent.get('knowledge_grounding_audit') or {}).get('served_sources') or []
    sources += (detail.get('knowledge_grounding') or {}).get('sources') or []
    by_ref = {r.get('source_ref'): r for r in sources}
    require(len(floor['findings']) == len(table['rows']), '逐行依据审计数量不一致')
    compact = lambda v: re.sub(r'\s+', '', str(v or ''))
    for row, finding in zip(table['rows'], floor['findings']):
        require(row.get('status') == finding.get('verdict') and row.get('basis') == finding.get('basis')
                and row.get('review_reasons') == finding.get('review_reasons'), '表格行与宿主依据审计不一致')
        require(row['status'] != '需人工' or row.get('review_reasons'), '需人工行缺少真实原因')
        require(row['status'] != '已核对依据' or row.get('basis'), '已核对行没有依据')
        for basis in row.get('basis') or []:
            source = by_ref.get(basis.get('source_ref')) or {}
            require(source.get('origin_run_id') == detail.get('run_id') and
                    source.get('document_id') in document_ids and source.get('page_no') == basis.get('page_no') and
                    compact(basis.get('quote')) and compact(basis['quote']) in compact(source.get('excerpt')), '行依据不属于本运行已交付文档原文')
    artifacts = [a for a in analysis.get('artifacts', []) if str(a.get('path', '')).endswith('.xlsx')]
    require(len(artifacts) == 1, '缺少唯一宿主 Excel 导出')
    return table, artifacts[0]


def check_document_export(raw, table):
    check_export(raw)
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(raw), read_only=True)
    try:
        require({'整理结果','整理状态','阅读范围'} <= set(book.sheetnames), '导出缺少整理状态或阅读范围')
        rows = list(book['整理结果'].values)
        require(rows[0] == tuple(table['columns'] + ['依据','依据核对','需人工原因']) and
                len(rows) == len(table['rows']) + 1, '导出表头或行数与宿主结果不一致')
        for exported, row in zip(rows[1:], table['rows']):
            require(exported[-2] == row['status'], '导出行依据状态不一致')
    finally:
        book.close()


def check_encounter(detail, expected):
    require(detail.get('status') == 'success', '病历检查运行未成功')
    analysis = detail.get('analysis_result') or {}
    report = analysis.get('output_object') or {}
    require(report.get('encounter_ref') == expected and isinstance(report.get('facts'), list)
            and isinstance(report.get('issues'), list) and isinstance(report.get('gaps'), list), '病历报告身份或正式报告结构不一致')
    require(analysis.get('patient_record_report'), '病历报告缺少宿主验证审计')
    for fact in report['facts']:
        for ref in fact.get('record_refs') or []:
            require(all(ref.get(k) == expected[k] for k in ('encounter_id','version_id')), '病历原文串入其他就诊或版本')
    facts = {f.get('fact_id'): f for f in report['facts']}
    for issue in report['issues']:
        require(issue.get('fact_ids') and set(issue['fact_ids']) <= facts.keys(), '正式问题没有对应病历事实')
        require(all(facts[f].get('record_refs') for f in issue['fact_ids']), '正式问题事实没有病历原文')
        if issue.get('basis_status') == 'source_verified':
            require(issue.get('basis_refs'), '正式问题声称 source_verified 却没有依据')
        else:
            reasons = issue.get('basis_rejections') or []
            reasons += [g for g in report['gaps'] if isinstance(g, dict) and g.get('detail') and
                        set(g.get('fact_ids') or []) & set(issue['fact_ids'])]
            require(reasons and (issue.get('evidence_floor_verdict') == '需人工' or '需人工' in str(reasons)), '正式问题依据未核实且缺少需人工的真实原因')


def run_optional_checks(api, cfg, check, results, run_ids, output):
    for key, label in (('document_table', '文档整理到宿主 Excel'), ('encounter_check', '病历检查与身份依据')):
        scenario = cfg.get(key) or {}
        request = scenario.get('run') or {}
        required = ('document_ids',) if key == 'document_table' else ('encounter_ref',)
        if not request.get('skill_id') or not request.get('skill_version_id') or any(not scenario.get(k) for k in required):
            results.append({'检查': label, '状态': '跳过', '原因': '未配置此可选场景的运行与预期材料'})
            print(f'跳过：{label}（缺少可选配置）', flush=True)
            continue
        def execute():
            if key == 'encounter_check':
                require((request.get('general_input') or {}).get('record') == scenario['encounter_ref'], '配置运行与预期病历身份不一致')
            created = api.request('POST', '/skill-runs', request)
            run_ids[label] = created['run_id']
            detail = api.wait(created['run_id'], cfg.get('timeout_seconds', 1800))
            if key == 'document_table':
                table, artifact = check_document_table(detail, scenario['document_ids'])
                path = quote(artifact['path'], safe='/')
                raw = api.request('GET', f"/chat/artifacts/{created['run_id']}/{path}?download=1", binary=True)
                check_document_export(raw, table)
                output.parent.mkdir(parents=True, exist_ok=True)
                output.with_suffix('.document-table.xlsx').write_bytes(raw)
            else:
                check_encounter(detail, scenario['encounter_ref'])
        check(label, execute)


def main():
    parser = argparse.ArgumentParser(description='通用平台真实验收（会创建运行，需本机 API、真实模型与 embedding）')
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('/tmp/platform-live-result.json'))
    parser.add_argument('--skip-direct-retrieval', action='store_true',
                        help='环境中没有可直接使用的 embedding 密钥时跳过直接检索检查（单次与表格运行仍走平台正式检索）')
    args = parser.parse_args()
    results, run_ids = [], {}

    def check(name, callback):
        try:
            value = callback()
            results.append({'检查': name, '状态': '通过', '原因': '验收条件满足'})
            print(f'通过：{name}', flush=True)
            return value
        except Exception as exc:
            # Do not echo secrets in DSNs, URLs or transport errors.
            reason = error_reason(exc)
            results.append({'检查': name, '状态': '失败', '原因': reason})
            print(f'失败：{name}；{reason}', flush=True)
            return None

    try:
        cfg = json.loads(args.config.read_text())
        # Config loading is skipped, not inherited from the running app's .env.
        os.environ['YXDP2_TEST_MODE'] = '1'
        os.environ.setdefault('JWT_SECRET', 'platform-live-local-embedding-only')
        for key, value in cfg.get('retrieval_env', {}).items():
            require(key in {'EMBEDDING_API_BASE', 'EMBEDDING_MODEL_NAME', 'EMBEDDING_DIM',
                            'QDRANT_URL', 'QDRANT_COLLECTION', 'PG_SCHEMA'},
                    'retrieval_env 含不支持的键')
            os.environ[key] = str(value)
        dsn = os.environ[cfg.get('pg_dsn_env', 'PLATFORM_LIVE_PG_DSN')]
        os.environ['PG_DSN'] = dsn
        sys.path.insert(0, str(ROOT / 'backend'))
        from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
        import psycopg
        from psycopg.rows import dict_row
        from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, search
        from app.llm.embedding import embed_texts_with_status
        from app.core.config import get_settings
        settings = get_settings()
        if not args.skip_direct_retrieval:
            require(settings.embedding_api_base and settings.embedding_api_key and settings.qdrant_url, '未配置真实 embedding、密钥与 Qdrant')
            assert_model_allowed(settings.embedding_model_name, where='platform live embedding')
            assert_api_base_allowed(settings.embedding_api_base, where='platform live embedding')
        api = API(cfg.get('api_base', 'http://127.0.0.1:8000'), os.environ[cfg.get('token_env', 'PLATFORM_LIVE_TOKEN')])
        from psycopg.conninfo import conninfo_to_dict
        require(conninfo_to_dict(dsn).get('host') in ('127.0.0.1', 'localhost', '::1'), '真实验收数据库必须在本机')
        with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
            conn.execute('SET default_transaction_read_only = on')
            # Refuse forbidden registry identities before any generation is requested.
            for model in conn.execute('SELECT model_name FROM llm_model_registry').fetchall():
                assert_model_allowed(model['model_name'], where='platform live registry preflight')
            for provider in conn.execute('SELECT api_base FROM llm_provider').fetchall():
                assert_api_base_allowed(provider['api_base'], where='platform live provider preflight')
            single = cfg['single_run']
            documents = cfg['document_ids']
            require(documents and cfg['queries'] and cfg['table']['expected_groups'], '配置的文档、查询与预期分组必须非空')
            bound = api.request('GET', f"/skills/{single['skill_id']}/kb-bindings")
            active = {r['doc_id'] for r in bound if r.get('enabled') and r.get('binding_role') in (None, 'reference')}
            require(set(documents) <= active, '指定文档没有全部绑定到通用 skill')
            created = api.request('POST', '/skill-runs', single)
            run_ids['单次运行'] = created['run_id']
            detail = check('通用 skill 单次运行与依据审计', lambda: api.wait(created['run_id'], cfg.get('timeout_seconds', 1800)))
            if detail:
                check('工具调用、非空收尾与无伪引用', lambda: check_single(detail))

            def retrieval():
                hits_count = 0
                for query in cfg['queries']:
                    vectors, embedding_status = embed_texts_with_status([query['query']])
                    require(embedding_status == 'remote_ok', '真实 embedding 未成功')
                    bundle = search(conn, query=query['query'],
                        authorization_context=AuthorizationContext(kind='skill_run', actor_user_id=cfg['user_id'], persisted_run_id=created['run_id']),
                        requested_scope=RequestedScope(requested_doc_ids=tuple(documents)),
                        candidate_budget=10, context_token_budget=0, allow_linearrag=False,
                        query_vector=vectors[0], query_embedding_status=embedding_status)
                    require(bundle.receipt.get('retrieval_status') == 'complete', '检索失败或通道退化')
                    hits = list(bundle.candidates)
                    hit = any(h.get('doc_id') == query['document_id'] and h.get('page_no') in query['pages'] for h in hits[:10])
                    hits_count += int(hit)
                    print(f"{'通过' if hit else '失败'}：查询 {query['query']}，top10 预期文档页", flush=True)
                results.append({'检查': '检索命中率', '状态': '通过' if hits_count == len(cfg['queries']) else '失败',
                                '原因': f"{hits_count}/{len(cfg['queries'])}", '命中率': hits_count / len(cfg['queries'])})
                require(hits_count == len(cfg['queries']), '存在 top10 文档页未命中')
            if args.skip_direct_retrieval:
                results.append({'检查': '绑定文档实体属性检索', '状态': '跳过', '原因': '环境无直接 embedding 密钥；单次与表格运行仍经平台正式检索'})
                print('跳过：绑定文档实体属性检索（环境无直接 embedding 密钥）', flush=True)
            else:
                check('绑定文档实体属性检索', retrieval)

            table = cfg['table']
            body = {k: table[k] for k in ('skill_id', 'skill_version_id', 'file_id', 'mapping')}
            preview = api.request('POST', '/skill-runs/table-review/preview', body)
            require(preview.get('ready'), '表格预览尚未就绪')
            created_table = api.request('POST', '/skill-runs/table-review/start', dict(body, material_hash=preview['material_hash']))
            run_ids['逐对象运行'] = created_table['run_id']
            terminal = check('表格逐对象收尾', lambda: api.wait(created_table['run_id'], cfg.get('timeout_seconds', 1800)))
            if terminal:
                summary = api.request('GET', f"/skill-runs/{created_table['run_id']}/table-review/summary")
                # The list carries headers only; each object's saved result is read by its own endpoint.
                summary['items'] = [api.request('GET', f"/skill-runs/{created_table['run_id']}/table-review/items/{i['item_index']}")
                                    for i in summary.get('items', [])]
                children = {i['child_run']['run_id']: api.request('GET', '/skill-runs/' + i['child_run']['run_id'])
                            for i in summary.get('items', []) if (i.get('child_run') or {}).get('run_id')}
                check('逐对象结论、分组与子运行依据一致', lambda: check_table(summary, children, table['expected_groups']))
                raw = api.request('GET', f"/skill-runs/{created_table['run_id']}/table-review/export", binary=True)
                check('导出可打开、中文表头与无 JSON 原文', lambda: check_export(raw))
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.with_suffix('.xlsx').write_bytes(raw)

            run_optional_checks(api, cfg, check, results, run_ids, args.output)

            def real_models():
                all_ids = [v for k, v in run_ids.items() if k != '逐对象运行'] + list(children if terminal else {})
                # Child runs record audits under source_id with run_id empty.
                rows = conn.execute('SELECT COALESCE(run_id::text, source_id::text) AS run_id,model_name,api_base_raw,status_code,error_kind '
                                    'FROM llm_call_audit WHERE run_id::text=ANY(%s) OR source_id::text=ANY(%s)',
                                    ([str(i) for i in all_ids], [str(i) for i in all_ids])).fetchall()
                successful_ids = {r['run_id'] for r in rows if r['status_code'] == 200 and not r['error_kind']}
                require(set(all_ids) <= successful_ids, '单次运行或子运行缺少成功真实模型调用审计')
                for row in rows:
                    assert_model_allowed(row['model_name'], where='platform live audit')
                    assert_api_base_allowed(row['api_base_raw'], where='platform live audit')
                require(not any('mock' in r['model_name'].lower() for r in rows), '调用审计含 mock 模型')
            check('真实生成模型调用审计', real_models)
    except Exception as exc:
        reason = error_reason(exc)
        results.append({'检查': '执行前提或接口', '状态': '失败', '原因': reason})
        print(f'失败：执行前提或接口；{reason}', flush=True)
    passed = bool(results) and all(r['状态'] in ('通过', '跳过') for r in results) and any(r['状态'] == '通过' for r in results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'总结果': '通过' if passed else '失败', '运行': run_ids, '检查': results}, ensure_ascii=False, indent=2))
    print(f"平台真实验收：{'通过' if passed else '失败'}；汇总：{args.output}", flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
