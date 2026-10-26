#!/usr/bin/env python3
"""Bounded, resumable PPI acceptance via official APIs. Never accesses a DB/SSH.

No execution on import. All actions require --execute; model starts additionally
require --allow-model. Evidence contains sanitized samples and is private.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

TARGET = 'https://myclaw-test.chocwell.com/api/v1'
CAPABILITY = 'content_release_general_skills_v1'


def digest(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def target_url(value):
    if value.rstrip('/') != TARGET:
        raise ValueError('目标只能是验证机 https://myclaw-test.chocwell.com/api/v1')
    return TARGET


def source_url(value):
    p = urllib.parse.urlsplit(value)
    if (p.query or p.fragment or p.username or p.password or p.path.rstrip('/') != '/api/v1'
            or not (p.scheme == 'https' or p.scheme == 'http' and p.hostname in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('源 API 须为本机 loopback 或中间机 HTTPS /api/v1，不能带凭据')
    if value.rstrip('/') == TARGET:
        raise ValueError('源与目标不能相同')
    return value.rstrip('/')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('API 重定向被拒绝，不能将认证转发到其它环境')


class API:
    def __init__(self, url, token):
        self.url, self.token = url, token
        self.opener = urllib.request.build_opener(NoRedirect())

    def open(self, path, *, method='GET', data=None, headers=None):
        if not path.startswith('/') or '://' in path:
            raise ValueError('invalid API path')
        request = urllib.request.Request(self.url + path, data=data, method=method,
            headers={'Authorization': 'Bearer ' + self.token, **(headers or {})})
        return self.opener.open(request, timeout=60)

    def json(self, path, *, method='GET', payload=None, key=None):
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        with self.open(path, method=method, data=data, headers={'Content-Type': 'application/json',
                **({'Idempotency-Key': key} if key else {})}) as response:
            result = json.load(response)
        if 'success' in result:
            if result['success'] is not True:
                raise ValueError('API rejected action: ' + str(result.get('error')))
            return result['data']
        return result

    def download(self, path):
        with self.open(path) as response:
            return response.read()

    def upload(self, path, file, field, key=None):
        boundary = 'content-proof-' + uuid.uuid4().hex
        # Keep patient/local path names out of server logs and release evidence.
        name = 'acceptance-sample' + file.suffix.lower()
        data = (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode() + file.read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
        with self.open(path, method='POST', data=data, headers={
                'Content-Type': 'multipart/form-data; boundary=' + boundary,
                **({'Idempotency-Key': key} if key else {})}) as response:
            result = json.load(response)
        if result.get('success') is not True:
            raise ValueError('upload rejected')
        return result['data']


def check_archive(data):
    """Local deterministic checks only; the target performs the formal codec gate."""
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        names = package.namelist()
        if len(names) != len(set(names)) or len(names) > 2000 or sum(i.file_size for i in package.infolist()) > 500 * 1024 * 1024:
            raise ValueError('archive bounds/duplicate paths')
        if any(n.startswith('/') or '\\' in n or '..' in n.split('/') for n in names):
            raise ValueError('archive unsafe path')
        manifest = json.loads(package.read('manifest.json'))
        unhashed = {k: v for k, v in manifest.items() if k != 'manifest_hash'}
        if digest(json.dumps(unhashed, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()) != manifest.get('manifest_hash'):
            raise ValueError('manifest hash drift')
        checksums = json.loads(package.read('CHECKSUMS.json'))
        if checksums.get('files') != [{k: f[k] for k in ('path', 'sha256', 'size_bytes')} for f in manifest['files']]:
            raise ValueError('checksum inventory drift')
        expected = {'manifest.json', 'CHECKSUMS.json'} | {f['path'] for f in manifest['files']}
        if expected != set(names):
            raise ValueError('archive file inventory drift')
        for entry in manifest['files']:
            raw = package.read(entry['path'])
            if len(raw) != entry['size_bytes'] or digest(raw) != entry['sha256']:
                raise ValueError('archive bytes drift: ' + entry['path'])
        singles = [a for a in manifest['assets'] if a['family'] == 'general_skill']
        batches = [a for a in manifest['assets'] if a['family'] == 'general_workflow_v2']
        docs = [a for a in manifest['assets'] if a['family'] == 'uploaded_knowledge']
        if len(singles) != 1 or len(batches) != 1 or len(docs) != 8 or len(manifest['assets']) != 10:
            raise ValueError('PPI acceptance requires one single, its batch and exactly eight documents')
        single = json.loads(package.read(singles[0]['payload_prefix'] + '/asset.json'))
        contract = single['version']['output_schema'].get('result_contract') or {}
        checks = contract.get('checks') or []
        if {c['check_id'] for c in checks} != {f'check_{i}' for i in range(1, 9)}:
            raise ValueError('PPI original eight-check declaration missing')
        return manifest, contract


def check_report(report, contract, doc_ids):
    if report.get('schema_version') != 'check_items/v1':
        raise ValueError('missing persisted check_items/v1 report')
    c = report['completion']
    if any(c[k] != v for k, v in dict(expected_pairs=8, addressed_pairs=8, model_submitted_pairs=8, host_missing_pairs=0).items()):
        raise ValueError('single requires eight model items and zero host-filled items')
    checks = {x['check_id']: x for x in contract['checks']}
    if len(report['items']) != 8 or {i['check_id'] for i in report['items']} != set(checks):
        raise ValueError('check identity/count drift')
    for item in report['items']:
        if item['conclusion_code'] in ('manual_required', 'not_checked'):
            continue  # Original manual downgrade is allowed, not clinical accuracy.
        check = checks[item['check_id']]
        code = item['conclusion_code']
        roles = check.get('no_concern_basis_roles', check.get('assessed_basis_roles')) if code == 'no_concern' else check.get('scope_basis_roles') if code in ('not_applicable', 'out_of_scope') else check.get('assessed_basis_roles')
        if not roles:
            raise ValueError('original evidence-role declaration unavailable')
        if any(item['basis_status'].get(role) != 'verified' for role in roles):
            raise ValueError('basis not verified')
        for basis in item['basis']:
            if basis['role'] == 'reference_original' and basis.get('document_id') not in doc_ids:
                raise ValueError('source document used instead of target document')
            if not basis.get('quote') or basis.get('start') is None or basis.get('end') is None:
                raise ValueError('missing delivered original quote/offsets')
    return dict(model_items=8, host_missing=0, manual=sum(i['conclusion_code'] == 'manual_required' for i in report['items']))


class Runner:
    def __init__(self, root, source, target):
        self.root, self.source, self.target = root, source, target
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state_path = root / 'state.json'
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        if self.state and (self.state['source_api'] != source.url or self.state['target_api'] != target.url):
            raise ValueError('不能将已有续跑状态用于另一个环境')
        self.state.update(source_api=source.url, target_api=target.url)

    def save(self, name=None, value=None):
        if name:
            self.write(name + '.json', json.dumps(value, ensure_ascii=False, indent=2).encode())
        self.write('state.json', json.dumps(self.state, ensure_ascii=False, indent=2).encode())

    def write(self, name, data):
        path = self.root / name
        temp = path.with_suffix(path.suffix + '.tmp')
        temp.write_bytes(data); temp.chmod(0o600); temp.replace(path)

    def deployment(self):
        result = self.target.json('/skill-assets/content-deployments/' + self.state['deployment_id'])
        self.save('deployment', result)
        return result

    def item(self, family):
        items = [i for i in self.deployment()['items'] if i['family'] == family]
        if len(items) != 1:
            raise ValueError('验收包只能包含一个 ' + family)
        return items[0]

    def action(self, action, args):
        if action == 'discover':
            for name, api in [('source', self.source), ('target', self.target)]:
                me = api.json('/auth/me')
                if me['role'] != 'admin':
                    raise ValueError(name + ' requires admin')
                candidates = api.json('/skill-assets/content-release-candidates')
                self.save(name + '-candidates', candidates)
                if CAPABILITY not in candidates.get('schema_capabilities', []):
                    raise ValueError(name + ' requires deployed PR5 candidate API and PR4 lifecycle')
                self.state[name + '_environment'] = candidates['source_environment_key']
                self.state[name + '_sha'] = candidates['suggested_target_git_commit']
            self.save(); return
        if action == 'export':
            if not args.skill_id or not args.version_id:
                raise ValueError('--skill-id 与 --version-id 必填，不能自动追随 latest')
            candidates = self.source.json('/skill-assets/content-release-candidates')
            candidate = next((i for g in candidates['groups'] for i in g['items']
                if i['family'] == 'general_skill' and i['selection']['skill_id'] == args.skill_id
                and i['selection']['skill_version_id'] == args.version_id), None)
            if not candidate or candidate.get('unavailable_reason'):
                raise ValueError('精确源版本不可导出')
            if self.state.get('source_selection') and self.state['source_selection'] != candidate['selection']:
                raise ValueError('源版本变更须使用新 evidence 目录')
            self.state['source_selection'] = candidate['selection']
            if not self.state.get('release_id'):
                self.state.setdefault('export_key', str(uuid.uuid4())); self.save()
                release = self.source.json('/skill-assets/content-releases', method='POST', key=self.state['export_key'], payload={
                    'source_environment_key': self.state['source_environment'], 'target_environment_key': self.state['target_environment'],
                    'target_git_commit_sha': self.state['target_sha'], 'target_schema_capabilities': ['content_release_v1', CAPABILITY],
                    'selections': [candidate['selection']]})
                self.state['release_id'] = release['release_id']; self.save()
            path = '/skill-assets/content-releases/' + self.state['release_id']
            release = self.source.json(path + '/preflight', method='POST')
            self.save('source-preflight', release)
            if release['blockers']:
                raise ValueError('源检查阻断，请查 source-preflight.json')
            release = self.source.json(path + '/export', method='POST'); self.save('release', release)
            data = self.source.download(path + '/download'); manifest, _ = check_archive(data)
            self.check_bundle(data, self.source.download('/skills/' + args.skill_id + '/versions/' + args.version_id + '/bundle-download'))
            if manifest['target_requirements']['git_commit_sha'] != self.state['target_sha']:
                raise ValueError('target build drift')
            self.write('release.zip', data); self.state['archive_hash'] = digest(data); self.save('manifest', manifest); return
        if action == 'upload':
            file = self.root / 'release.zip'; check_archive(file.read_bytes())
            if digest(file.read_bytes()) != self.state['archive_hash']:
                raise ValueError('release.zip drift')
            result = self.target.upload('/skill-assets/content-deployments/upload', file, 'archive', self.state['release_id'])
            self.state['deployment_id'] = result['deployment_id']; self.save('deployment', result); return
        dep = self.deployment(); path = '/skill-assets/content-deployments/' + dep['deployment_id']
        if action in ('status', 'preflight', 'install', 'prepare-batch', 'activate', 'smoke-retry', 'restore-handoff'):
            if action == 'status': return
            allowed = {'prepare-batch': 'prepare_batch', 'smoke-retry': 'smoke_retry', 'restore-handoff': 'restore_handoff'}.get(action, action)
            if allowed not in dep['allowed_actions']:
                raise ValueError('当前状态不允许 ' + action)
            suffix = {'smoke-retry': 'smoke/retry'}.get(action, action)
            result = self.target.json(path + '/' + suffix, method='POST', payload={} if action == 'preflight' else None)
            self.save(action, result)
            if result.get('blockers') or result.get('error_code') or result.get('status') in ('publish_failed', 'batch_prepare_failed', 'activated_degraded', 'restore_required'):
                raise ValueError('阶段未完成；检查 ' + action + '.json，勿重复试跑')
            return
        if action == 'knowledge':
            for item in dep['items']:
                if item['family'] == 'uploaded_knowledge' and item['status'] != 'validated':
                    result = self.target.json(path + '/validations/' + urllib.parse.quote(item['asset_key'], safe=''), method='POST', payload={})
                    self.save('knowledge', result)
                    current = next(i for i in result['items'] if i['asset_key'] == item['asset_key'])
                    if current['status'] != 'validated':
                        raise ValueError('资料原文/索引检索证明未通过')
            return
        if action in ('table-inspect', 'table-prepare'):
            item = self.item('general_workflow_v2'); refs = item['target_refs']
            if action == 'table-inspect':
                if not args.file: raise ValueError('--file 表格必填')
                file = Path(args.file)
                if file.suffix.lower() not in ('.csv', '.xlsx'):
                    raise ValueError('表格只能 CSV/XLSX')
                ids = self.target.upload('/files', file, 'files')['file_ids']
                self.state['table_file_ids'] = ids; self.save()
                identity = dict(skill_id=refs['skill_id'], skill_version_id=refs['skill_version_id'], file_id=ids[0])
                inspection = self.target.json('/skill-runs/table-review/inspect', method='POST', payload=identity)
                self.save('table-inspection', inspection)
                self.write('mapping-suggested.json', json.dumps(inspection['mapping'], ensure_ascii=False, indent=2).encode()); return
            if not args.mapping or not self.state.get('table_file_ids'):
                raise ValueError('先 table-inspect，再提供 --mapping 人工核对的 JSON')
            ids = self.state['table_file_ids']
            identity = dict(skill_id=refs['skill_id'], skill_version_id=refs['skill_version_id'], file_id=ids[0])
            mapping = json.loads(Path(args.mapping).read_text())
            preview = self.target.json('/skill-runs/table-review/preview', method='POST', payload={**identity, 'mapping': mapping})
            self.save('table-preview', preview)
            if not preview['ready'] or preview['counts']['objects'] != 3:
                raise ValueError('必须人工核对三个对象；检查 table-inspection/table-preview')
            self.state['batch_inputs'] = {'inputs': {'file': ids[0], 'mapping': json.dumps(mapping, ensure_ascii=False)}, 'input_files': ids}
            self.state['batch_material_hash'] = preview['material_hash']; self.save(); return
        if action in ('single', 'batch'):
            self.proof(action, args); return
        if action == 'cancel':
            if args.kind not in ('single', 'batch'):
                raise ValueError('--kind single/batch 必填')
            run_id = self.state[args.kind + '_run_id']
            self.save('cancel', self.target.json('/skill-editor/previews/' + run_id + '/cancel', method='POST')); return
        if action == 'receipt':
            if dep['status'] != 'activated':
                raise ValueError('只有 activated 才算迁移完成')
            self.save('receipt', self.target.json(path + '/receipt'))
            self.save('state-receipt', self.target.json('/skill-assets/content-environments/' + urllib.parse.quote(dep['target_environment_key'], safe='') + '/state-receipt'))
            self.check_activation(dep); return
        if action == 'restore-reconcile':
            payload = {key: json.loads(Path(getattr(args, key)).read_text()) for key in ('handoff', 'backup_receipt', 'restore_result')}
            self.save('restore-reconcile', self.target.json('/skill-assets/content-environments/' + urllib.parse.quote(dep['target_environment_key'], safe='') + '/restore-evidence', method='POST', payload=payload)); return
        raise ValueError('unknown action')

    def proof(self, kind, args):
        item = self.item('general_skill' if kind == 'single' else 'general_workflow_v2'); refs = item['target_refs']
        deadline = time.monotonic() + args.wait_seconds
        key = kind + '_run_id'
        if args.resume_run_id:
            detail = self.target.json('/skill-editor/previews/' + args.resume_run_id)
            if (detail['skill_id'], detail['skill_version_id']) != (refs['skill_id'], refs['skill_version_id']):
                raise ValueError('续跑 ID 的目标版本不一致')
            self.state[key] = args.resume_run_id; self.save()
        if not self.state.get(key):
            if self.state.get(kind + '_start_pending'):
                raise ValueError('上次启动结果不明；先查正式运行记录，用 --resume-run-id 续查，禁止重发')
            if not args.allow_model:
                raise ValueError('启动模型试跑还须 --allow-model（仅用户确认后）')
            payload = json.loads(Path(args.input).read_text()) if kind == 'single' and args.input else self.state.get('batch_inputs') if kind == 'batch' else None
            if not payload or set(payload) - {'inputs', 'input_files'} or not payload.get('inputs'):
                raise ValueError('须提供真实脱敏输入，不允许空值或模型/预算覆盖')
            if kind == 'batch':
                preview = self.target.json('/skill-runs/table-review/preview', method='POST', payload=dict(skill_id=refs['skill_id'],
                    skill_version_id=refs['skill_version_id'], file_id=payload['inputs']['file'], mapping=json.loads(payload['inputs']['mapping'])))
                if not preview['ready'] or preview['counts']['objects'] != 3 or preview['material_hash'] != self.state['batch_material_hash']:
                    raise ValueError('表格材料变化，须重新确认')
            self.state[kind + '_start_pending'] = True; self.save()
            data = json.dumps({**payload, 'runtime_options': {}}, ensure_ascii=False).encode()
            # Save header ID before consuming the stream. Network failure leaves
            # pending or the exact run ID; subsequent calls never blindly POST.
            with self.target.open('/skill-editor/' + refs['skill_id'] + '/versions/' + refs['skill_version_id'] + '/preview-stream',
                    method='POST', data=data, headers={'Content-Type': 'application/json'}) as response:
                run_id = response.headers.get('X-Run-Id')
                if not run_id: raise ValueError('X-Run-Id missing; reconcile start_pending')
                self.state[key] = run_id; self.state[kind + '_start_pending'] = False; self.save()
                try:
                    while time.monotonic() < deadline and response.read(4096): pass
                except (OSError, TimeoutError): pass
        run_id = self.state[key]
        while True:
            detail = self.target.json('/skill-editor/previews/' + run_id); self.save(kind + '-run', detail)
            if (detail['skill_id'], detail['skill_version_id'], detail['run_purpose']) != (refs['skill_id'], refs['skill_version_id'], 'studio_eval'):
                raise ValueError('wrong proof identity')
            if detail['status'] == 'success': break
            if detail['status'] in ('failed', 'blocked', 'cancelled'):
                raise ValueError('真实运行失败；保留证据，禁止自动重跑')
            if time.monotonic() >= deadline:
                raise ValueError('等待结束；原 run_id 已保存，再执行本命令只续查')
            time.sleep(5)
        manifest, contract = check_archive((self.root / 'release.zip').read_bytes())
        dep = self.deployment(); doc_ids = {i['target_refs']['kb_doc_id'] for i in dep['items'] if i['family'] == 'uploaded_knowledge'}
        if kind == 'single':
            self.save('single-checks', check_report(detail.get('output_object') or {}, contract, doc_ids))
        else:
            summary = self.target.json('/skill-runs/' + run_id + '/table-review/summary')
            summary['items'] = [self.target.json('/skill-runs/' + run_id + '/table-review/items/' + str(i['item_index'])) for i in summary['items']]
            self.save('batch-summary', summary)
            if summary['status'] != 'success' or len(summary['items']) != 3 or summary.get('unfinished'):
                raise ValueError('batch incomplete')
            for obj in summary['items']:
                child = obj['child_run']
                if (child['skill_id'], child['skill_version_id']) != (refs['judge_refs']['skill_id'], refs['judge_refs']['skill_version_id']):
                    raise ValueError('child version drift')
                check_report(obj['result'].get('check_items_report') or {}, contract, doc_ids)
            excel = self.target.download('/skill-runs/' + run_id + '/table-review/export')
            self.check_excel(excel, summary); self.write('batch.xlsx', excel); self.save('batch-excel', {'sha256': digest(excel), 'model_items': 24, 'host_missing': 0})
        result = self.target.json('/skill-assets/content-deployments/' + dep['deployment_id'] + '/validations/' + urllib.parse.quote(item['asset_key'], safe=''), method='POST', payload={'proof_run_id': run_id})
        self.save(kind + '-validation', result)
        current = next(i for i in result['items'] if i['asset_key'] == item['asset_key'])
        if current['status'] != 'validated' or current['proof_refs'].get('run_id') != run_id:
            raise ValueError('正式内容发布 owner 拒绝证明')

    @staticmethod
    def check_bundle(release, original):
        with zipfile.ZipFile(io.BytesIO(release)) as package, zipfile.ZipFile(io.BytesIO(original)) as bundle:
            manifest = json.loads(package.read('manifest.json'))
            single = next(a for a in manifest['assets'] if a['family'] == 'general_skill')
            prefix = single['payload_prefix'] + '/bundle/'
            names = {n[len(prefix):] for n in package.namelist() if n.startswith(prefix)}
            originals = {n[len('bundle/'):] for n in bundle.namelist() if n.startswith('bundle/')}
            if names != originals or any(package.read(prefix + n) != bundle.read('bundle/' + n) for n in names):
                raise ValueError('published source bundle bytes/path inventory differs from release')

    @staticmethod
    def check_excel(data, summary):
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            for obj in summary['items']:
                sheet = book[str(obj['item_index'] + 1) + '-逐项明细']
                rows = list(sheet.values)[1:]
                report = obj['result']['check_items_report']
                expected = [(i['check_label'], i['reason'], i['recommendation']) for i in report['items']]
                if [(r[3], r[7], r[8]) for r in rows] != expected:
                    raise ValueError('平台 Excel 与持久化结果不一致')
                c = list(book[str(obj['item_index'] + 1) + '-检查状态'].values)[1]
                if c[5:7] != (8, 0): raise ValueError('Excel model/host count drift')
        finally: book.close()

    def check_activation(self, dep):
        singles = [i for i in dep['items'] if i['family'] == 'general_skill']
        single = singles[0]['target_refs']
        for item in dep['items']:
            if item['family'] not in ('general_skill', 'general_workflow_v2'): continue
            refs = item['target_refs']
            versions = self.target.json('/skills/' + refs['skill_id'] + '/versions')
            version = next(v for v in versions if v['skill_version_id'] == refs['skill_version_id'])
            if not version['is_published'] or version.get('runtime_status') != 'ready':
                raise ValueError('正式发布/ready 回读失败')
            if item['family'] == 'general_workflow_v2':
                frozen = version['compiled_dsl']['frozen_dependencies']['skills']['judge']
                if (frozen['skill_id'], frozen['skill_version_id']) != (single['skill_id'], single['skill_version_id']):
                    raise ValueError('target frozen judge drift')
            if item['family'] == 'general_skill':
                self.check_bundle((self.root / 'release.zip').read_bytes(), self.target.download('/skills/' + refs['skill_id'] + '/versions/' + refs['skill_version_id'] + '/bundle-download'))
            self.save(item['family'] + '-published', version)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['discover', 'export', 'upload', 'status', 'preflight', 'install', 'knowledge',
        'single', 'prepare-batch', 'table-inspect', 'table-prepare', 'batch', 'cancel', 'activate', 'smoke-retry', 'receipt', 'restore-handoff', 'restore-reconcile'])
    parser.add_argument('--source', required=True, type=source_url)
    parser.add_argument('--target', default=TARGET, type=target_url)
    parser.add_argument('--evidence-dir', required=True, type=Path)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--allow-model', action='store_true')
    for name in ('skill-id', 'version-id', 'input', 'file', 'mapping', 'kind', 'resume-run-id', 'handoff', 'backup-receipt', 'restore-result'):
        parser.add_argument('--' + name)
    parser.add_argument('--wait-seconds', type=int, default=120)
    args = parser.parse_args(argv)
    if not args.execute: parser.error('本脚本会访问正式 API；须在用户确认后加 --execute')
    if not 1 <= args.wait_seconds <= 3600: parser.error('wait-seconds must be 1..3600; does not change model budget')
    source, target = API(args.source, os.environ.get('SOURCE_TOKEN', '')), API(args.target, os.environ.get('TARGET_TOKEN', ''))
    if not source.token or not target.token: parser.error('SOURCE_TOKEN / TARGET_TOKEN 必须来自已登录 admin；不能用 debug 身份')
    Runner(args.evidence_dir, source, target).action(args.action, args)
    print(args.action + ' 完成；核对私有 evidence 目录，真实模型/医学正确率不能由离线测试证明。')


if __name__ == '__main__':
    try: main()
    except (ValueError, OSError, KeyError, StopIteration, urllib.error.HTTPError) as exc:
        raise SystemExit('BLOCKED: ' + str(exc))
