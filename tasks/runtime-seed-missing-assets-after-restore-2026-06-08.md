# Runtime Seed 缺失资产报告

- Package: `/tmp/runtime-seed-smoke-after-restore.tar.gz`
- Missing file rows: `33`
- By lifecycle: `{"active": 1, "deleted": 32}`
- By KB tier: `{"system": 33}`
- By binding: `{"unbound": 3, "bound": 30}`
- By rule reference: `{"no_rule_ref": 33}`

## 明细

| # | file_id | 文件 | KB 文档 | 状态 | 绑定/规则 | 建议 |
|---:|---|---|---|---|---|---|
| 1 | `d8ba4b15-dc7e-49c7-a012-a3c312f4f0cb` | A病历.pdf | A病历.pdf | active/missing/system/system | - | 补齐源文件；若确认废弃，再禁用绑定/规则引用后从 seed 范围排除 |
| 2 | `bd3050ef-4e9d-42c2-8189-33728d86415b` | 中华人民共和国个人信息保护法.md | 中华人民共和国个人信息保护法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 3 | `e4c67377-9fa4-4fd4-a6d4-5497a1fcfb04` | 中华人民共和国密码法.md | 中华人民共和国密码法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 4 | `3cb6fd51-0cfb-44de-b23f-9e0d19f72211` | 中华人民共和国数据安全法.md | 中华人民共和国数据安全法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 5 | `d1f0c6b6-f8c5-492e-838f-4c22ffb27a1a` | 中华人民共和国网络安全法.md | 中华人民共和国网络安全法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 6 | `f3897d23-a7ad-4e6e-b371-6ab33cf33444` | 信创政务云迁移应用系统测试规范.md | 信创政务云迁移应用系统测试规范 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 7 | `7e7b15ba-abcb-4c99-80f8-501080d8c6b8` | 信息安全技术 信息安全事件分类分级指南.md | 信息安全技术 信息安全事件分类分级指南 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 8 | `ff2a6e2c-96f2-46a9-a205-ac0c0091a141` | 信息安全技术 信息安全风险评估方法.md | 信息安全技术 信息安全风险评估方法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 9 | `8ecc6a2e-6c54-48fc-b711-36c4f92ebe7a` | 信息安全技术 信息安全风险评估规范.md | 信息安全技术 信息安全风险评估规范 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 10 | `65e7f49c-1020-4722-9ceb-7e5bb9327870` | 信息安全技术 信息系统密码应用基本要求.md | 信息安全技术 信息系统密码应用基本要求 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 11 | `29bbee6f-0158-46d9-889a-f770d9f5f9aa` | 信息安全技术 信息系统密码应用测评要求.md | 信息安全技术 信息系统密码应用测评要求 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 12 | `e86a0f22-5796-43b7-891a-a7cb9ed2eab6` | 信息安全技术 密码模块安全要求.md | 信息安全技术 密码模块安全要求 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 13 | `9bec31dd-4ca0-4db8-9a4f-431142a0b8b6` | 信息安全技术 网络安全事件应急演练指南.md | 信息安全技术 网络安全事件应急演练指南 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 14 | `cb4ca5fe-8f95-4c42-a751-dd04fad228f5` | 信息安全技术 网络安全等级保护基本要求.md | 信息安全技术 网络安全等级保护基本要求 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 15 | `ed3d28fa-4ce4-4b59-9c92-c7037a03d4ab` | 信息安全技术 网络安全等级保护安全设计技术要求.md | 信息安全技术 网络安全等级保护安全设计技术要求 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 16 | `a56a7d37-b66d-44a5-982d-1534bfd7ed5d` | 信息安全技术 网络安全等级保护定级指南.md | 信息安全技术 网络安全等级保护定级指南 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 17 | `846df3e2-b4ce-43cc-aae1-89547b42c840` | 信息安全技术 网络安全等级保护测评要求.md | 信息安全技术 网络安全等级保护测评要求 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 18 | `a4ac1c73-176d-4aaa-819e-856aa6f875a5` | 信息安全技术 网络安全等级保护测试评估技术指南.md | 信息安全技术 网络安全等级保护测试评估技术指南 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 19 | `bec86aa7-e606-45d6-9398-ba3b5419d79a` | 信息安全等级保护管理办法.md | 信息安全等级保护管理办法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 20 | `1245ae0d-3b26-4e5a-8d49-71f494e107a7` | 信息技术安全技术信息安全风险管理指南.md | 信息技术安全技术信息安全风险管理指南 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 21 | `f7543267-8d02-48d8-8307-873e65385aa7` | 信息技术应用创新应用系统迁移测试规范.md | 信息技术应用创新应用系统迁移测试规范 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 22 | `1a01c455-eef2-4eca-998f-c38743b7cddf` | 党委（党组）网络安全工作责任制实施办法.md | 党委（党组）网络安全工作责任制实施办法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 23 | `6822e9bb-2f90-4a6d-ace4-dd8ac61a8a5d` | 关于印发〈山东省卫生健康行业网络安全事件应急预案（修订版）〉的通知.md | 关于印发〈山东省卫生健康行业网络安全事件应急预案（修订版）〉的通知 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 24 | `acc55631-1ab0-4362-a4ee-727c92d2afda` | 关于印发〈网络和数据安全工作责任制实施办法〉的通知.md | 关于印发〈网络和数据安全工作责任制实施办法〉的通知 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 25 | `1944f3e9-a174-4236-b6de-2cc8aac9da3e` | 关于印发医疗卫生机构网络安全管理办法的通知.md | 关于印发医疗卫生机构网络安全管理办法的通知 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 26 | `11c42e37-81f2-42ba-86e0-a108b4aacca7` | 关于进一步落实山东省卫生健康行业网络安全工作责任制的通知.md | 关于进一步落实山东省卫生健康行业网络安全工作责任制的通知 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 27 | `136deee3-37a3-49ca-b3c4-cb55db15a5b6` | 关键信息基础设施安全保护条例.md | 关键信息基础设施安全保护条例 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 28 | `83ba0bff-e74c-4702-ac8c-dfe23e162ee9` | 商用密码应用安全性评估管理办法.md | 商用密码应用安全性评估管理办法 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 29 | `2d71078e-12ea-4497-83f3-07c3b3369752` | 商用密码管理条例.md | 商用密码管理条例 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 30 | `439a91d0-c123-464c-8f23-4776b7a65be2` | 数据安全技术 数据分类分级规则.md | 数据安全技术 数据分类分级规则 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 31 | `50fdcd89-075f-470d-90c2-a84104e13fa7` | 网络数据安全管理条例.md | 网络数据安全管理条例 | deleted/unknown/system/system | 绑定 1：网安法规问答 | 清理失效绑定/规则引用，或恢复源文件后改回 active |
| 32 | `72a231e0-8cac-4296-b4a8-3a951c05ace1` | 20250321网络和数据安全法律法规政策文件汇编.md | 20250321网络和数据安全法律法规政策文件汇编.md | deleted/unknown/system/system | - | 从 seed 范围排除或清理废弃 KB/file 记录 |
| 33 | `8ddc036e-2bdc-4f5f-bb8c-ab2525922cab` | 20250321网络和数据安全法律法规政策文件汇编.md | 20250321网络和数据安全法律法规政策文件汇编.md | deleted/unknown/system/system | - | 从 seed 范围排除或清理废弃 KB/file 记录 |
