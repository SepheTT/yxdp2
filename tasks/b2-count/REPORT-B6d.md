# B6d：批准的平台 tokenizer 接线

**结论：代码与零模型验证已就绪。MC03844 保存材料在新计数下，38 项全部可进入容量；原记录保持不变。管理员尚未在业务环境登记或批准资产。**

- 基线：`feat/b2-tokenizer-count`，HEAD `32b7dd242b0c5d2e6b4cd13b185c7c06b9f661d3`。未 commit、未 stage。
- 目标：复用现有存储与模型注册表，让新 v2 版本使用路由明确批准的真实 tokenizer；保留旧版本计数含义。
- 验收线：批准引用不可由作者注入；资产、SHA、模板或政策不符即拒绝；整理与判断同一身份；原始复现改为容量可准入。
- 未调用模型、未写业务库、未重启应用服务；未访问另一实现者的工作区。测试只写 `pharmacy_review_test` 的隔离 schema，使用专用临时 Redis。

## 设计落点

现有 `packet_v2_input.input_upper()` 已支持本地 tokenizer；根因是桥接没有合法打包路径，且 tokenizer 文件超出普通技能包限额。新增平台存储来源，不改消息、证据、分页规则或容量公式。

| 部件 | 本轮行为 |
| --- | --- |
| 平台文件 | 复用 `app.core.storage.get_storage()`；内容放在 `platform/tokenizers/blobs/{sha256}.json`，登记回执放在 `platform/tokenizers/registrations/{asset_id}.json`。没有新资产服务、DB 表或迁移 |
| 不可变身份 | `asset_id = pta_ + digest({source, sha256, count_policy, chat_template_identity})`；原子发布、禁止覆盖、文件只读；同一 tokenizer 在多个批准模板下共享一份内容 |
| 登记与批准 | 管理员上传字节并核 SHA/格式，登记返回引用；**登记本身不批准路由**。模型 PATCH 才将引用批准到 `model_capacity.packet_v2` 并生成配置快照 |
| 路由 | `platform_tokenizer` 锁完整引用；`tokenizer_sha256`、`chat_template_identity` 必须匹配；`authoring_defaults.tokenizer` 明确保存同一引用 |
| 版本与运行 | `RuntimeConfig.tokenizer` 增加 `platform_asset/v1` 分支；`freeze_capacity()` 核路由批准和文件，`freeze_tokenizer()` 解析批准文件；冻结容量额外携带完整 `tokenizer_reference` |
| 整理、判断、补问、运输 | 继续复用 `count_request()`；每次新来源计数都重核登记、文件哈希和冻结身份。`extract_profile` 继承同一引用；现有准备计划哈希包含完整容量合同，模板/引用改变不会借用旧整理缓存 |
| 准入凭据 | 仍绑定最终 `messages_hash`、`capacity_hash`；后者覆盖完整资产引用。只应用一次原有 margin |
| 作者边界 | `BridgeConfirmation` 不接受 tokenizer/runtime/path 字段；桥接只读平台批准默认值。新引用只含资产 ID，无作者可选文件路径 |
| 目录 | 把新解析模块纳入现有能力目录的依赖指纹，不修改能力批准记录或成员可见性门禁 |

新引用形状：

```json
{
  "source": "platform_asset/v1",
  "asset_id": "pta_<64位描述身份哈希>",
  "sha256": "<64位文件SHA-256>",
  "count_policy": "packet-final-messages/v1",
  "chat_template_identity": "<管理员核定的模板身份>"
}
```

计数仍为 `L = Σ tokenizer.encode(message.content).ids.length + 64`，`U = ceil(1.02 × L) + 2048`。这沿用既有 `packet-final-messages/v1` 政策，不新增比例估算，也不把消息包装 allowance 当作已验证任意网关模板的通用保证。

兼容与退场：旧 `tokenizer=null`/缺省值仍用 UTF-8 字节上界；旧 `{bundle_path, sha256}` 仍按技能包分支解释并核哈希。桥接对包内 tokenizer 的未具备打包路径拒绝仍保留，仅已批准平台引用走新分支。普通作者单文件/总包限额没有变化。未删除旧分支，原因是本任务明确要求保留历史版本解释。

缺登记/缺文件报 `packet_tokenizer_asset_unavailable_unapproved`；错误身份/哈希/登记内容分别明确拒绝；路由或模板不匹配报 `packet_route_tokenizer_not_approved`。桥接继续对普通作者显示管理员尚未批准的提示，不借用实验文件。

## 改动文件

| 文件 | 用途 |
| --- | --- |
| `backend/app/services/packet_tokenizer_assets.py` | 最小登记、不可变存储、引用 schema 与解析，不接入通用作者上传 |
| `backend/app/api/v1/llm_registry.py` | 管理员 `POST /admin/llm/tokenizer-assets`；容量写入要求 `If-Match`，含删除字段/传 null 的回退 |
| `backend/app/services/llm_registry_service.py` | 模型 create/PATCH 在写 DB 前核已登记资产 |
| `backend/app/services/packet_v2_contract.py` | 新引用分支、桥接、freeze_tokenizer |
| `backend/app/services/packet_v2_capacity.py` | 路由批准、冻结完整身份、逐次 count 校验 |
| `backend/app/services/runtime_capability_catalog_service.py` | 新解析 owner 纳入指纹 |
| `backend/tests/unit/test_packet_tokenizer_assets.py` | 权限、身份/哈希、模板、兼容、缓存、计数与真实测试库配置快照回归 |
| `tasks/b2-count/recount_saved_run.py` | 强制业务连接只读、回滚、禁网络的离线重算；资产仅写临时目录 |

未修改 `packet_v2_input.py`、`packet_v2_codec.py`、容量上下限、输出预留、业务规则或前端。

## 管理员批准与回退（由 Claude 后续操作，本轮没有执行）

使用现有已认证管理员 HTTP client，地址前缀 `/api/v1`；不输出认证头或密钥。接口沿用 TLS/phase0/admin 门禁。资产上传限额为独立的管理员 32 MiB 上限，不改变普通作者限额。登记与批准都不调用生成/健康测试接口。

1. **先核定模板身份。** 当前保存运行的 `chat_template_identity` 为 `packet-final-messages/v1;utf8-byte-upper/v1;local-envelope-plus64;relay-template-unverified;2026-11-10`。这不是本轮已完成的模板核准。管理员须将实际网关模板/版本及本计数政策绑定到明确身份；不能直接把 `unverified` 标签或离线候选身份当作批准依据。astra 已保存的 7 页 local/provider 恰差 47，是本机候选批准的证据，不自动批准另一医院路由。
2. `GET /api/v1/admin/llm/registry`，取 `global_config_version`，沿 `task_routing.task_name == patient_record_skill_run` 找目标模型；备份该模型完整 `model_capacity`。不要改模型、路由目标或其他容量/生成参数。
3. 管理员 multipart `POST /api/v1/admin/llm/tokenizer-assets`，带 `If-Match: <刚读取版本>`，字段如下。文件由管理员明确提供；接口不接收本机任意路径。

   - `file`: tokenizer JSON；本轮候选为 `/Users/ryan/.yxdp2/ppi-small-model-exp/batch0/frozen/tokenizer.json`，12,807,982 字节。
   - `sha256`: `5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。
   - `count_policy`: `packet-final-messages/v1`。
   - `chat_template_identity`: 第 1 步核定值。

   返回 `data.tokenizer` 即引用。登记不会递增路由 `config_version`；相同文件重复登记不复制内容，保留首次管理员登记回执。缺 `If-Match` 返回 422，版本过期返回 412。

4. 重新 GET registry，确认目标路由未变，基于最新完整容量修改以下字段，再以最新 `If-Match` PATCH 模型。以下 `client` 是现成的已认证客户端，`reference` 是本次登记返回值：

```python
from copy import deepcopy

registry = client.get('/api/v1/admin/llm/registry').json()['data']
route = next(r for r in registry['task_routing'] if r['task_name'] == 'patient_record_skill_run')
model = next(m for m in registry['models'] if m['model_id'] == route['model_id'])
capacity = deepcopy(model['model_capacity'])
policy = capacity['packet_v2']
policy['platform_tokenizer'] = reference
policy['tokenizer_sha256'] = reference['sha256']
policy['chat_template_identity'] = reference['chat_template_identity']
policy['authoring_defaults']['tokenizer'] = reference
response = client.patch(
    '/api/v1/admin/llm/models/' + model['model_id'],
    headers={'If-Match': str(registry['global_config_version'])},
    json={'model_capacity': capacity},
)
response.raise_for_status()
```

模型容量是完整替换 JSON，不是子字段 merge。缺 `If-Match` 为 428、过期为 412；缺文件、哈希或模板不一致为 422。成功后版本递增、保存历史配置快照，复用现有 resolver 失效机制，无需靠重启使之生效。

5. GET registry 核对引用与递增后的版本。新桥接生成会显式取得该引用。**旧桥接版本须保留检查要求、生成新的运行版本后再试跑**；本轮没有绕过 `validate_bridge_approval()`，没有重写已保存的 MC03844 运行。

回退：重新读取最新 registry 与目标完整容量，用当前 `If-Match` PATCH，将 `packet_v2.platform_tokenizer=null`、`packet_v2.tokenizer_sha256=null`、`packet_v2.authoring_defaults.tokenizer=null`；其他字段保留。新默认恢复字节上界，桥接版本按同一配置变化门重新生成。保留不可变资产，供原冻结运行/历史身份使用；不原地换计数器、不删除资产。测试库已验证批准、412 拒绝、回 null、三个配置快照各自保持原值。

跨环境必须向该环境的现有存储登记相同字节与核定模板身份，再批准当地路由。只带模型 JSON 而缺资产会拒绝，不会寻找本机实验路径。

## 验证

测试解释：合成 tokenizer 的单测证明接线与计数机制；候选真实 tokenizer 的合成文本及 MC03844 重算证明本机文件可解析且计数一致；隔离 PG 测试证明配置版本和历史快照。没有真实模型行为或业务环境启用验收。

最终测试命令（仓库根目录）：

```bash
TEST_ISOLATION_REPORT_DIR=tasks/b2-count/final-isolation \
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b6d-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_packet_tokenizer_assets \
  tests.unit.test_packet_v2_capacity tests.unit.test_packet_v2 \
  tests.unit.test_packet_v2_fixes tests.unit.test_packet_v2_gate_contract \
  tests.unit.test_packet_v2_pg tests.unit.test_packet_v2_transport_pg \
  tests.unit.test_packet_narrative tests.unit.test_packet_narrative_policy \
  tests.unit.test_b2_junction1 tests.unit.test_authoring_runtime_bridge \
  tests.unit.test_authoring_runtime_bridge_pg tests.unit.test_authoring_bridge_f5 \
  tests.unit.test_runtime_capability_catalog_packet_v2 \
  tests.unit.test_record_document_directory tests.unit.test_llm_registry_runtime
```

**最终结果：211 tests / 102.022 秒 / OK，无跳过。** 见 `final-tests.log` 与 `final-isolation/`；数据库连接日志只有 `pharmacy_review_test`，非本地网络访问记录为 0。覆盖：资产身份/哈希/模板/登记损坏拒绝、未批准拒绝、新旧版本解释、整理/判断同身份、同字节换模板不命中准备缓存、合成文本精确计数、作者注入拒绝、管理员权限/If-Match、测试库版本快照及回退、目录/桥接/运输相关回归。`git diff --check` 通过。

## MC03844：业务库只读反事实重算

命令：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/b6d-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/b2-count/recount_saved_run.py \
  --run-id 645c70f0-1bcf-487c-9a77-83eaa746cb8c \
  --tokenizer /Users/ryan/.yxdp2/ppi-small-model-exp/batch0/frozen/tokenizer.json \
  --sha256 5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42 \
  --chat-template-identity offline-candidate/content-encode-plus64/saved-relay-delta47/2026-11-10 \
  --output tasks/b2-count/mc03844-recount.json
```

连接强制 `default_transaction_read_only=on` 并执行 `SHOW transaction_read_only` 核验；只 SELECT 保存运行，结束 rollback。随后阻断 socket，临时目录登记候选，复用正式 `freeze_tokenizer/freeze_capacity/count_request/pages`。核保存准备哈希和覆盖哈希，逐对象确认新旧消息相等，材料哈希不变。离线模板标签明确标为 candidate，**不是管理员批准记录**。

| 指标 | 结果 |
| --- | --- |
| 保存运行 | `645c70f0-1bcf-487c-9a77-83eaa746cb8c` |
| 对象 / 检查 / 分母 | 19 / 2 / 38 |
| 窗口 / 输出预留 / 输入上限 | 262,144 / **32,768** / 180,000 |
| 原字节上界复现 | 0 页，38 项全部 `packet_single_object_capacity_blocked`，与保存结果一致 |
| 单对象 U：原 / 新 | 276,664 / 107,780–107,804 |
| 新计数分页 | 4 页，38 项准入，0 项容量阻断 |
| 4 页 U | 109,728；109,755；109,706；109,248 |
| 候选真实 tokenizer，合成文本 | 直接本地计数与平台计数 U 都为 **2,146** |
| 材料与消息 | 材料未变；逐对象新旧消息完全相同；页消息哈希保存在 `mc03844-recount.json` |

这证明现有 256K 路由按候选真实计数可容纳保存的判断材料；不把它写成旧运行已完成、新模型回答已通过，或另一窗口/医院路由已获批准。

## 范围收口

- **Now 已完成**：平台资产、管理员 API、版本/冻结接线、离线与隔离测试、MC03844 容量复算。
- **Later 由管理员执行**：核定真实模板身份、登记与模型 PATCH、生成新运行版本。真实模型验收不在本轮授权内。
- **Not needed**：字节除以 2/3、新资产服务、普通作者上传扩容、每技能复制 tokenizer、输入/codec 改造、业务数据迁移、重启、提交。

verdict：B6D_READY
