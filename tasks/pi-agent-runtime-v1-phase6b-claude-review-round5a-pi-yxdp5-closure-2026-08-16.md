## Scope A 收口复核（只读，20 次读取）

### 1. failureMode 默认与两钩子语义 — 关闭
- `hooks.ts:44` `failureMode: options.failureMode ?? "report"`，默认仍是 report；`propagate` 只能由调用方在 `on()` 的可选参数里显式传入（`hooks.ts:32`，公开签名 `agent-harness.ts:611`，`options?` 整体可选）。
- `before_request`：`hooks.ts:250-254` catch → 归一化 Error → `await this.reportError(..., "before_request", lane)` → 仅当 `failureMode === "propagate"` 才 `throw normalized`。
- `after_response`：`hooks.ts:282-286` 同一模式。
- 对照未改钩子（`before_payload` `hooks.ts:266-271`、`after_tool` `hooks.ts:315`）只上报不抛，说明本次只在这两个点开了 opt-in 口子，没有把 propagate 扩散成通用行为。抛出的是被上报的同一个 Error 实例，不是包装体。

### 2. 聚焦测试 — 关闭
`execution-primitives.test.ts:257-321` 一个用例同时覆盖两个钩子：`before_request` 显式 `{ failureMode: "propagate" }` → `rejects.toBe(requestFailure)`（身份相等，非仅类型）；`after_response` 同样 → `rejects.toBe(responseFailure)`。关键在 `:320` `expect(errors).toEqual([requestFailure, responseFailure])` —— reporter 收到两条且顺序正确，证明 propagate **没有**取代上报，是"先报后抛"。默认 report 路径由同文件既有用例（如 `:229` patch 聚合、`:343` reporter 收集）继续压住。

### 3. yxdp.5 制品一致性 — 关闭（见下方口径说明）
四份证据在 0.84.1-yxdp.5 与源提交 `a45490c8c` 上互相对齐：

- **源提交**：`manifest.json:6` `fork_commit=a45490c8c…` == `offline-dependencies.json:70` `source_commit`；`verify_pi_artifacts.py:155` 把这条等式设为硬断言。
- **消费路径**：`agent-runtime/package.json:17-19` 与 `package-lock.json:11-13`（root）、`:490-540`（node_modules 条目）三处 file: 路径完全一致，均指向 `third_party/pi/0.84.1-yxdp.5/*.tgz`，与 `offline-dependencies.json:103/110/117` 的 `relative_path` 逐字相同；脚本 `:174` 另行禁止绝对 `file:/`。
- **哈希链**：manifest 的 sha512 十六进制与 lock 的 base64 integrity 是同一摘要的两种编码（三个包我逐个手工解码前若干字节核对：`c4343dfb98d2…`↔`xDQ9+5jS…`、`6b50cb651f5e…`↔`a1DLZR9e…`、`a8ec670f47c8…`↔`qOxnD0fI…`，全部吻合）。
- **dry-run**：`pi-package-dry-run-files.json:6/1131/4766` 的 id/name/version/filename 与契约一致，`:12/1137/4772` 的 integrity 与 lock `:493/510/535` 逐字相同，fileCount `:1128/4763/4908` = 222/724/26，正是报告的三个数。
- **SBOM**：`pi-packages.cdx.json:1021/1054/1087` 的 SHA-512 与 manifest 三条 sha512 逐字相同；distribution urn `:1015/1048/1081` 与 filename 对应，`verify_pi_artifacts.py:272-275` 强制"同名同版本组件恰好一个 + SHA-512 唯一且相等"。
- **脚本覆盖度**：`:214-275` 是真正重算 sha256/sha512/sha1 后再逐项比对 manifest、package.json、lock（version/resolved/integrity）、dry-run（identity/files/fileCount/size/shasum/integrity）、tar 实际文件列表、SBOM；`:262` 的 `expected_files != tarball_files(path)` 是最硬的一条——文件清单与 tar 内容逐条对齐，不只是计数。

口径说明：本次会话无 shell，我无法自行重算 tgz 字节摘要。上面确认的是**跨文件内部一致性**，以及脚本断言确实覆盖了"字节 ↔ 证据"这层绑定；字节层结论仍依赖报告中的 `verify_pi_artifacts.py` 通过记录。这不构成 Scope A 内的阻断项，但属于我未独立复现的部分。

### 4. 禁公开发布 / 内部版本精确 — 关闭
- 禁发布三处声明且可机检：`manifest.json:7` `public_publish_allowed=false`、`offline-dependencies.json:72`、`verify_pi_artifacts.py:156-157` 对 `public_publish_allowed is not False` 与 `registry_service_required is not False` 直接断言失败。
- 内部版本全部精确、无范围符：Pi 侧 `packages/agent/package.json:38-39`、`packages/ai/package.json:65`、`packages/server/package.json:50`、`packages/coding-agent/package.json:46-47`、`packages/evals/package.json:12` 均为 `"0.84.1-yxdp.5"`；产品侧 lock `:496-497/515` 同样精确。

### 非阻断观察（不要求本轮处理）
1. `pi-packages.cdx.json:22-27` 的 metadata.component 仍写 `@yxdp2/agent-runtime@0.0.0-phase2`，而 `agent-runtime/package.json:3` 已是 `0.0.0-phase6`。这是 SBOM 根组件的自述标签，不影响三个 Pi 组件的 yxdp.5 身份与哈希（均已核对为当期值），脚本也不校验该字段；只是溯源标签滞后。
2. 三个对外包的 package.json 无 `private` 也无 `publishConfig`（grep 全 `packages/*/package.json` 仅 `evals` 命中 `private: true`）。"禁公开发布"目前靠契约 + 校验脚本 + 流程，而非包级硬闸；与上游同构，是既有设计而非本次回归。

**Scope A 内无 P0/P1 阻断项，四条具名 finding 全部关闭。**

APPROVE
