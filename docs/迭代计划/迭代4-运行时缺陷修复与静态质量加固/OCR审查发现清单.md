# 迭代4 OCR 审查发现清单

> 生成日期：2026-11-20
> 审查工具：OpenCodeReview CLI v1.13.12（provider: `ocr-gateway` / model: `deepseek-v4.1-flash`，与迭代3 同工具同模型）
> 基线：`dev` @ `166f0eead`（工作树 clean）
> 说明：本清单是工具输出与人工复核的合并记录，不直接等于已确认缺陷；所有 P0 已在当前代码逐行复核，其余标注“静态线索/待复核”。

---

## 1. 本轮 OCR 在线复扫：受网关硬性欠费限制

按“并发控制在 3 个以内”的要求，复扫经历两个阶段，最终确认是**账户余额问题而非并发/配置问题**：

| 阶段 | 范围/参数 | 结果 |
|---|---|---|
| 早期大并发 | 86 文件整批（concurrency 3/8）；12 文件小批（concurrency 3） | 大量 403，分别记录 71、19+ 次计费错误，未产出可用 JSON |
| **受控驱动（本轮）** | 27 个 P0/高风险文件切为**每批 ≤3 个、`--concurrency 1`、`--timeout 20`，失败自动降级单文件重试 3 次**（脚本 [evidence/ocr-rescan-driver.sh](evidence/ocr-rescan-driver.sh)） | 账户转入硬性欠费期，**单文件也 403**；驱动记录 31 次 `INSUFFICIENT_BALANCE`、0 有效结果 |
| 单文件健康探测 | `middleware/__init__.py` 等 | 仅在短暂额度窗口成功（0 评论），窗口关闭后稳定 403 |

- 典型错误：`403 Forbidden {"code":"INSUFFICIENT_BALANCE","message":"Insufficient account balance"}`（早期为 `billing_error/insufficient balance`）；另有少量 `LLM request timeout ... context deadline exceeded`。
- 关键判断：把并发降到 1、每批 1~3 个文件后仍被拒，证明瓶颈是**账户余额**，提高或降低并发都无法绕过；`ocr llm test` 轻量请求可通过，但多轮扫描触发欠费墙。
- 结论：充值前无法取得可靠的新批量 LLM 发现。受控驱动已归档，充值后 `bash evidence/ocr-rescan-driver.sh` 即可续跑（WP4-09 / AC4-23）；不得用静态子项替代 LLM 语义审查。

## 1B. 可用通道串行扫描结果（v1.2，本轮主证据）

切换到有额度的 `ark-plan` provider（火山 ark agent plan，Anthropic 兼容，model `deepseek-v4-flash`）后，按“**不要并发**”要求全程 `--concurrency 1` 逐文件串行扫描，取得完整成功结果：

| 项 | 内容 |
|---|---|
| 命令口径 | `ocr scan --path <单文件> --no-plan --no-summary --no-dedup --concurrency 1 --timeout 25`；溢出文件用 `--max-tools 6/10` 约束补扫 |
| 范围 | 27 个 P0/高风险文件（API/核心/服务 + 8 个迭代3 未覆盖高风险文件） |
| 成功 | **24 个**；去重 **80 条**（High 15 / Medium 42 / Low 23；bug 41 / security 15 / performance 9 / maintainability 9 / other 5 / documentation 1） |
| 未覆盖 | 3 个 >1300 行文件上下文超限：`run_ledger.py`(1336)、`process_executor.py`(1872)、`publication_store.py`(3411)；由 pylint E 级 0 问题 + mypy + 人工兜底，待 WP4-09 分段补扫 |
| 证据 | 逐文件 JSON + `ocr-findings-aggregated.json`（80 条聚合）+ `findings-detail.md`（全量明细）+ `SHA256SUMS.txt`，均在 `docs/evidence/iter4/ocr/`；驱动 `evidence/ocr-serial-driver.sh`、`evidence/ocr-constrained-retry.sh` |

15 条 HIGH 清单与全文见《实施计划.md》§3.6；其中 5 条独立再确认迭代3 P0（P0-01/04/05/06/08），10 条为本轮新增（Prometheus 格式错误、URL 凭据泄漏、调度先提交、WS 跨用户泄漏、py3.10 "Z" 时间戳、假取消、共享 AsyncSession、密钥 repr 泄漏、watermark 回放方向等）。

## 2. LLM 证据基础：迭代3 同工具同模型的 368 条发现

原始证据（含全文与 `suggestion_code`）：`docs/evidence/iter3/ocr/ocr_{A,B,C}.json.gz`（校验和见同目录 `SHA256SUMS.txt`）。

| 批次 | 范围 | 文件 | 评论 |
|---|---|---:|---:|
| A | api/core/services/models/utils/opendata_client | 84 | 234 |
| B | data 顶层 + providers/_engine | 49 | 100 |
| C | pipeline 关键 40 文件 | 40 | 34 |
| 合计 | — | 173（完整完成 123，50 文件 `scan_subtask_error`） | **368** |

严重级：Critical 4 / High 81 / Medium 186 / Low 97；类别：bug 240、maintainability 63、security 27、performance 25、documentation 7、other 5、test 1。

4 条 Critical 与迭代3/迭代4 P0 的映射（均经本轮复核**仍存在**）：

| 迭代3 Critical | 位置（基线） | 类别 | 迭代4 P0 | 当前状态 |
|---|---|---|---|---|
| 随机管理员密码只记录前 3 位、账号永久不可登录 | `core/database.py:168`（现 `:167-172`） | security | P0-02 | 未修复 |
| 生产环境默认 SECRET_KEY 被接受（无 `validate_default` + 读 `os.getenv`） | `core/config.py:435`（现 `:433-443`） | security | P0-01 | 未修复 |
| `INSERT IGNORE` 静默吞错导致仓库静默损坏 | `services/data_acquisition.py:545`（现 `:546`） | bug | P0-03 | 未修复 |
| 脚本失败被重试件记录为 COMPLETED | `services/retry_service.py:163` | bug | P0-04 | 未修复 |

> 完整 High/Medium/Low 原文以迭代3 压缩 JSON 为准；本计划《实施计划.md》§3.1 给出全部 11 个 P0 的当前复核结论，§3.3 给出仍开放的 High 抽查。

## 3. 本轮新鲜静态发现（ruff 0.14.11，第一方代码，排除 `_vendor`）

原始输出：[evidence/ruff-high-signal.txt](evidence/ruff-high-signal.txt)、[evidence/ruff-statistics.txt](evidence/ruff-statistics.txt)、[evidence/ruff-core-summary.txt](evidence/ruff-core-summary.txt)。

### 3.1 高信号（进入工作包）

| 规则 | 数量 | 代表位置 | 性质 | 处置 |
|---|---:|---|---|---|
| RUF006 asyncio 悬空任务 | 2 | `api/metrics.py:181,187` | 真实可靠性缺陷（任务可能被 GC） | WP4-05 / AC4-12 |
| F811 重定义遮蔽 | 2 | `pipeline/raw_evidence.py:101,158`（遮蔽 `:54` 导入） | 死导入 + 命名冲突 | WP4-06 / AC4-13 |
| RUF012 可变类属性 | 16 | `core/database.py:30`、`afi_port/services/interface_loader.py:24`、`models/interface.py:40`、`models/data_script.py:55`、fred/intrinio 模型等 | 应标 `ClassVar` | WP4-06 / AC4-14 |
| S301 pickle | 1 | `data_fetch/scripts/funds/weekly/fund_detail_info.py:75` | 不可信反序列化面 + CWD 相对路径 | WP4-07 / AC4-17 |
| S310 URL open | 2 | `data_fetch/providers/binance_vision.py:186,190` | 未限制 scheme | WP4-07 |
| S311 弱随机 | 1 | `data_fetch/scripts/common/_endata_yien.py:75` | 用途待甄别 | WP4-07 |
| S607 部分路径起进程 | 1 | `data_fetch/utils/akshare_network_proxy.py:255` | PATH 劫持面 | WP4-07 |
| S110 except-pass | 2 | `data_fetch/.../index_zh_a_hist.py:60`、`utils/logger.py:151` | 吞异常 | WP4-07 |
| S101 运行期 assert | 1 | `data_fetch/core/database.py:247` | `-O` 下失效 | WP4-07 |
| S608 硬编码 SQL | 63 | `data_fetch/core/mysql_base.py` 等 | 抽查为参数化+转义+`nosec`，需全量复核 | WP4-07 / AC4-18 |
| RUF100 unused-noqa | 523（全第一方；核心 107） | 多处 | 可机修 | WP4-06 / AC4-20 |
| I001 未排序导入 | 52 | 多处 | 可机修 | WP4-06 |
| PERF203 try-except-in-loop | 29 | 多在 data_fetch ETL 脚本 | 多为可接受模式，低优先 | 复核后豁免 |

### 3.2 总量与基线

- 第一方 ruff 总量约 **14,122**（迭代3 14,114，基本持平）；主体是 A1 文档/注解债务（D415 3072、ANN001 2681、ANN201 2233、D107 1057 等），继续走棘轮，不逐条整改。
- `ruff format --check` 待格式化 **0**（迭代3 为 26，已清零）。
- B008（247，函数调用作默认参数）为 FastAPI `Depends()` 框架惯用法，项目已全局忽略，不计债务。
- RUF001/002/003 模糊 Unicode 主要来自中文注释/文档字符串，按基线豁免，不作为缺陷。

## 4. 本轮 mypy 发现（本机 1.14.1，注意版本口径）

原始输出：[evidence/mypy-core-errors.txt](evidence/mypy-core-errors.txt)、[evidence/mypy-real-errors.txt](evidence/mypy-real-errors.txt)。

- 全 `opendata`：83 错误 / 47 文件；核心子集 28 错误 / 21 文件，其中剔除 `Library stubs not installed`（yaml/requests，环境缺 stub）后**非 stub 类 18 条**。
- **版本警告**：项目锁定 `mypy==2.3.1`，本机为 1.14.1，判定口径不同；须在锁定版本重建基线（WP4-06 / AC4-19）。
- 待甄别真实项举例：
  - `pipeline/runtime_roles.py:96,106`：`frozenset[Literal[...]] & frozenset[str]` 运算类型不兼容。
  - `services/data_acquisition.py:429`：`list[str]` 赋给 `Index[str]` 类型变量。
  - `pipeline/financial_observation_store.py:544-545`：缺类型注解导致 `Never` 推断。
  - `data/providers/fmp/models/iter2_financials.py:412`：向异质列表 append 错误类型。
- 已知误报：`data/providers/bls/models/series.py:117` 报 `ContractModel` 无 `series_id/year/period`，人工核为 lambda 行类型推断偏差，运行期 `row` 实为 `BlsObservation`，本就有这些属性。

## 5. pylint 交叉佐证与异常吞没普查（本轮新增，无需 LLM）

原始输出：[evidence/pylint-p0-files.txt](evidence/pylint-p0-files.txt)、[evidence/exception-census.txt](evidence/exception-census.txt)。

### 5.1 pylint E/W（8 个 P0 关键文件）

| pylint | 位置 | 含义/定性 |
|---|---|---|
| W0613 Unused argument `info` | `core/config.py:433` | 坐实 P0-01：validator 收 `ValidationInfo` 不用、改读 `os.getenv` |
| W0613 Unused `current_user`/`current_admin` | `api/data.py:45,56,90,183,237`、`settings.py:97,117,201,216`、`tables.py` 多处 | 坐实 P0-06：只认证、不鉴属主 |
| W1514 open 未指定 encoding | `api/settings.py:34,52` | 与 P0-10 同区，平台编码依赖 |
| W0622 redefined-builtin `format` | `api/tables.py:466` | 内建名遮蔽 |
| W0404/W0621 reimport/遮蔽 `select`/`func`/`refresh_token` | `core/database.py:147`、`script_service.py:171,207`、`auth.py:98,162` | 名称遮蔽隐患 |
| E1102 `func.count is not callable` | `tables.py:249`、`script_service.py:69,390,391,400,407` | **SQLAlchemy 代理误报**，不计缺陷 |

另对迭代3 未完整覆盖的 8 个高风险文件（`process_executor/run_ledger/publication_store/jobs/ods_writer/partitions.py`、`data/raw_response_cache.py`、`data/source_policy.py`）跑 `pylint --enable=E`：**0 error**，仅 protected-access/global 等 W，部分补齐静态覆盖（不替代 LLM 语义审查）。

### 5.2 异常吞没普查（第一方，排除 `_vendor`）

- 宽 `except Exception/BaseException` **2094 处**；except-pass 12；裸 except 0。
- 密度：`data_fetch` 1521、`data` 201、`pipeline` 168、`services` 101、`api` 57、其余 33。
- 风险：与 P0-03（`INSERT IGNORE` 吞错）、P0-04（失败误判成功）同源；处置为分类规范化 + 棘轮只降不升（实施计划 §3.5、WP4-06/07），不追求一次性清零。

## 6. 迭代3 P0 当前代码复核明细（dev@166f0eead）

| P0 | 复核命令/依据（要点） | 结论 |
|---|---|---|
| P0-01 | `config.py:159-162` Field 无 `validate_default`；`:436` 仍 `os.getenv("APP_ENV")` | 未修复 |
| P0-02 | `database.py:167-172` 仍 `token_urlsafe` + 日志 `default_pw[:3]` | 未修复 |
| P0-03 | `data_acquisition.py:546` 仍 `INSERT IGNORE INTO` | 未修复 |
| P0-04 | `retry_service.py:163-169` 未检 `result["success"]` 即 COMPLETED | 未修复 |
| P0-05 | `auth.py:219-260` refresh 路径无 `is_revoked/revoke` | 未修复 |
| P0-06 | `data.py:117` 建 execution 无 `operator_id`；`:183,:237` 仅按 id 查 | 未修复 |
| P0-07 | `published_access.py` 已有独立 `permitted_operations`；`api_key_service.py` `scopes` 仅 domain | **已修复** |
| P0-08 | `script_service.py:113-114` hasattr/setattr；`:205` 裸 `import_module` | 未修复 |
| P0-09 | `tables.py:52` `df.to_excel` 未接公式转义（CSV 路径已有） | 未修复 |
| P0-10 | `settings.py:52` 直 `write_text`，无原子写/0600/字符校验 | 未修复 |
| P0-11 | auth/keys/database 无 `IntegrityError` 捕获；`main.py:357` 全局兜底为 500 | 部分缓解 |

## 7. 覆盖缺口与复核边界

1. 迭代3 有 50 个文件未完整覆盖，高风险包括 `pipeline/publication_store.py`、`process_executor.py`、`run_ledger.py`、`jobs.py`、`ods_writer.py`、`partitions.py`，以及 `data/raw_response_cache.py`、`source_policy.py`；充值复扫（WP4-09）前标记“未覆盖/待复核”。
2. 本轮未运行数据库集成测试、未启动生产配置、未做真实来源对照；结论限于静态与代码路径复核。
3. `_vendor`（403 文件搬运代码）不在审查/整改口径；`data_fetch`（1128 文件）处 mypy-dark，安全项按“触碰即纳入门禁”推进。
4. 所有工具输出均可能误报；修复实施前须按本清单与《验收文档.md》逐条确认，并补 fail-closed 回归。

## 8. 复现命令

```bash
# 连接自检（轻量，可通过不代表有扫描额度）
ocr llm test

# 充值后复扫：优先用已归档的受控驱动（每批 ≤3 文件、concurrency 1、失败降级单文件）
bash docs/迭代计划/迭代4-运行时缺陷修复与静态质量加固/evidence/ocr-rescan-driver.sh

# 或手动单批（并发务必 ≤3，避免触发限流/浪费额度窗口）
ocr scan --path opendata/core/config.py,opendata/core/database.py,opendata/api/auth.py \
  --exclude '**/_vendor/**,**/__pycache__/**' \
  --format json --output docs/evidence/iter4/ocr/batch1.json \
  --concurrency 1 --timeout 20 --no-summary --no-dedup

# 本地静态证据（无需 LLM）
ruff check opendata scripts --exclude '**/_vendor/**' --statistics
ruff check opendata --exclude '**/_vendor/**' --select RUF006,F811,RUF012,S101,S110,S301,S310,S311,S607,S608
pylint opendata/core/config.py opendata/api/auth.py --disable=all --enable=E,W --disable=C0114,C0115,C0116,W0611,R09
mypy opendata            # 注意本机版本与锁定 2.3.1 的口径差异
grep -rE 'except (Exception|BaseException)' opendata --include='*.py' | grep -v _vendor | wc -l
```
