# 迭代4：运行时缺陷修复与静态质量加固

> 状态：计划编制完成，待评审（v1.2）
> 日期：2026-11-20 初稿；2026-11-21 增补受控驱动/pylint/异常普查（v1.1），切换可用 provider 完成新鲜 OCR 串行扫描（v1.2）
> 基线：`dev` @ `166f0eead`（分支整理后仅保留 `dev`/`master`，工作树 clean）
> 上游：迭代3（经复核**仅完成规划，11 个 P0 中 10 个仍开放**）

## 文档入口

| 文件 | 用途 |
|---|---|
| [实施计划.md](实施计划.md) | 背景、审查方法与可信度、P0 承接状态、**新鲜 OCR 80 条实证（§3.6）**、pylint 佐证、异常吞没普查、10 个工作包、里程碑、风险 |
| [验收文档.md](验收文档.md) | AC4-01~AC4-34 的判据、验证命令、证据与状态定义 |
| [OCR审查发现清单.md](OCR审查发现清单.md) | OCR 通道/串行扫描记录、迭代3 OCR 368 条索引、ruff/mypy/pylint 静态发现与 P0 复核明细 |
| [evidence/](evidence/) | ruff/mypy/pylint 原始输出、异常普查、OCR 串行/约束补扫驱动脚本 |
| [docs/evidence/iter4/ocr/](../../../evidence/iter4/ocr/) | **本轮 24 文件 80 条新鲜 OCR 逐文件 JSON + 聚合 + SHA256 + 明细 `findings-detail.md`** |

## 本轮定位

迭代3 已暴露一批运行时正确性、安全边界与并发问题，但复核显示修复基本未落地。迭代4 优先**清零遗留 P0 与本轮新发现的真实缺陷**，再做静态质量收口，并在 OCR 账户充值后用“每批 ≤3 文件、并发 1”的受控方式补齐 LLM 审查覆盖。本轮**不新增 provider、不扩大模型分母、不做发布验收**。

## 审查口径

- OCR：OpenCodeReview CLI v1.13.12。原 `ocr-gateway`(cccray) 欠费停用；**本轮改用 `ark-plan` provider（火山 ark agent plan，Anthropic 兼容）/ `deepseek-v4-flash`，全程 `--concurrency 1` 无并发串行扫描**。
- **本轮 OCR 成果**：27 个 P0/高风险文件**成功 24 个**，去重 **80 条（H 15 / M 42 / L 23；bug 41 / security 15 / performance 9）**，归档于 [docs/evidence/iter4/ocr/](../../../evidence/iter4/ocr/)。3 个 >1300 行超大文件（run_ledger/process_executor/publication_store）因上下文超限待分段补扫（WP4-09）。
- 历史 LLM 证据：迭代3 `docs/evidence/iter3/ocr/ocr_{A,B,C}.json.gz`，368 条（Critical 4 / High 81 / Medium 186 / Low 97），用于更广文件面背景。
- 新鲜静态证据：ruff 0.14.11（第一方约 14,122 条，A1 文档/注解债务为主；格式化已清零）、mypy 1.14.1（全量 83 错误，含版本噪声，须在锁定 2.3.1 下重建基线）、**pylint 3.3.5（E/W 交叉佐证 P0；8 个高风险文件 0 error）**、**异常普查（2094 处宽 except）**。
- 人工复核：迭代3 全部 11 个 P0 + 本轮 15 条 OCR HIGH 在当前 `dev` 逐行确认，多源交叉印证。

## P0 承接结论（详见实施计划 §3.1）

| 状态 | 数量 | 条目 |
|---|---:|---|
| 已修复（保留回归） | 1 | P0-07 API Key 操作授权与 domain 分离 |
| 未修复，迭代4 承接 | 10 | P0-01/02/03/04/05/06/08/09/10/11 |
| 部分缓解 | （P0-11 计入未修复） | 全局异常兜底为 500，但未按契约返回 409/400 |

## 本轮新增高信号缺陷（静态 + 人工复核）

- `opendata/api/metrics.py:181,187`：两个 asyncio 悬空任务（RUF006），可能被 GC 中途回收。
- `opendata/pipeline/raw_evidence.py:54,101,158`：`request_summary_sha256` 死导入 + 命名遮蔽（F811）。
- 16 处可变类属性未标 `ClassVar`（RUF012）；`data_fetch` 层 pickle/URL scheme/弱随机/子进程/裸 assert（S301/S310/S311/S607/S110/S101）。
- mypy 非 stub 类真实类型错误 18 条（待锁定版本甄别）。
- **异常吞没**：第一方 2094 处宽 `except Exception`（data_fetch 1521 占大头）、12 处 except-pass，与 P0-03/04 吞错同源；pylint W0613 独立佐证 P0-01（validator 不用 `info`）与 P0-06（`current_user` 注入却不用）。

## 使用方式

1. 先评审 [实施计划.md](实施计划.md) 第 6 节“风险与未决问题”，确认 refresh token 失效策略、`INSERT IGNORE` 兼容、mypy 版本口径。
2. 按 M4.1 → M4.2 → M4.3/M4.4 → M4.5 推进，每个工作包独立 PR 到 `dev`。
3. 每条 AC 的证据归档到 `docs/evidence/iter4/`；静态原始输出与受控驱动已在 [evidence/](evidence/)。
4. OCR 账户充值后先做单文件健康检查，再 `bash evidence/ocr-rescan-driver.sh`（每批 ≤3、并发 1）执行 WP4-09；未完成前覆盖缺口结论一律标记“未覆盖/待复核”。

## 边界声明

- 本目录只含计划与审查/静态证据，不含代码修复。
- 工具输出可能误报；P0 已人工复核，其余条目实施前须逐条确认。
- 本轮通过不代表迭代2 的 `SOURCE_VERIFIED`/`DEPLOYMENT_VERIFIED`，也不代表 350 模型或发布验收完成。
