# 持续集成与发布

## 检查与产物

[CI 工作流](../.github/workflows/ci.yml)在相关文件变更触发的 `main` 推送和以 `main` 为基准的 PR 中运行。两个触发范围均包含 `vendor/accesskit_atspi_common/**` 和 `vendor/gpui_platform_linux/**`，单独调整 AT-SPI 语义或 X11 坐标也会触发检查。Linux、macOS 和 Windows 检查默认构建。Linux E2E 作业从系统 Python 创建继承系统包的虚拟环境，先导入 GI 和 pyatspi 验证原生扩展，再执行无桌面的 Rust 业务与 GPUI 组件回归、驱动单测，构建普通桌面可执行文件和失败夹具，PR 还在独立 D-Bus 会话与 Xvfb 下通过 AT-SPI 串行运行桌面 pytest。即使测试失败，作业也会上传已有的 `test-results/` 诊断产物，保留 7 天。平台依赖和本地验证命令见[桌面测试与覆盖](testing.md)。

## 发布包

[发布工作流](../.github/workflows/release.yml)在发布标签以 `v` 开头的 GitHub Release 时运行，将三个平台的归档附加到该 Release。推送标签后还需要发布对应的 Release。

| 平台 | 目标 | 归档 |
| --- | --- | --- |
| Linux x86-64 | `x86_64-unknown-linux-gnu` | `git_master-x86_64-unknown-linux-gnu.tar.gz` |
| macOS Apple Silicon | `aarch64-apple-darwin` | `git_master-aarch64-apple-darwin.tar.gz` |
| Windows x86-64 | `x86_64-pc-windows-msvc` | `git_master-x86_64-pc-windows-msvc.zip` |

## CI 缓存基线

保持 push 和 pull-request 路径过滤一致。`main` 作业生产依赖缓存，PR 用完整桌面套件验证变更。`check` 与 `e2e` 作业 ID 属于默认 `Swatinem/rust-cache` 键的一部分，须保留，供 PR 恢复兼容的基准分支缓存。action 还隔离 runner 系统／架构、Rust 工具链和 Cargo 环境。check、E2E debug及 release 构建使用独立缓存。

缓存命中复用依赖产物，不复用应用 crate 或测试结果；所有验证命令仍执行。稳定工具链更新与依赖变化可能导致未命中。一个 PR 创建的缓存不是另一个 PR 的基线；成功的基准分支运行才是生产者。

评估取舍时，在相同源码修订和工具链下比较冷生产者、热生产者，以及以该生产者分支为目标的**新** PR。使用隔离 fork／分支，不删除有用的生产缓存。按 runner／作业分别记录恢复与保存耗时、每个 Cargo 步骤、作业总时长及缓存大小。GitHub 作业与缓存 API 提供这些信息：

```sh
gh api repos/OWNER/REPO/actions/runs/RUN_ID/jobs
gh api repos/OWNER/REPO/actions/caches --paginate
gh run view RUN_ID --repo OWNER/REPO --log
```

确认新 PR 日志恢复生产者的缓存键，而非仅命中先前 PR 的缓存。比较中纳入上传和下载开销。对每个作业，用新增热 `main` 作业时长除以冷 PR 与热 PR 的时长差，估算每次相关 `main` 推送需要多少次新 PR 验证才能抵消新增 runner 时间。按系统分别报告 runner 秒数，不将其作为费用估算。初始缓存填充、淘汰、依赖变化和 runner 波动还会增加成本。实测工作量不足以证明预热有价值的作业保留原行为。

### 缓存测量（2026-10-25）

在隔离 fork 中，以生产者分支作为 PR 基准测量，使用与 `main` 相同的[基准分支缓存访问规则](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache)。应用源码、lockfile 和 Rust 工具链不变；fork 起初没有缓存。冷验证也执行完整桌面套件，热生产者使用上述最终 main 行为。每种配置只测一次，不保证未来 runner 表现。

- [冷验证](https://github.com/AgentStart1/git_master/actions/runs/40173406657)
- [热生产者](https://github.com/AgentStart1/git_master/actions/runs/40173924876)
- [新 PR 验证](https://github.com/AgentStart1/git_master/actions/runs/40173937268)

| 作业 | 冷作业（秒） | 新热 PR 作业（秒） | 新增热 main 作业（秒） | Rust 缓存（MiB） |
|---|---:|---:|---:|---:|
| Linux check | 131 | 38 | 39 | 476.0 |
| macOS check | 244 | 26 | 35 | 357.3 |
| Windows check | 290 | 98 | 80 | 365.5 |
| Linux E2E／构建生产者 | 464 | 353 | 66 | 800.8 |
| runner 总秒数 | 1129 | 515 | 220 | 1999.6 |

作业时长包含环境准备、依赖和缓存传输／清理，不含排队。三个 check 作业每个新 PR 节省 503 runner 秒，对应新增热 main 检查 154 秒。各作业收支平衡比依次为每次相关 main 推送 0.42、0.16、0.42 次新 PR 验证。E2E 再节省 111 秒，对应新增 main 工作 66 秒，平衡比为 0.59。因此本样本中，每次相关热 main 推送对应一个新 PR，可节省 614 - 220 = 394 runner 秒。每个作业都达到该稳态阈值，保留全部四个生产者。这是累计 runner 秒数，不是实际等待时间或金额。PR 最长作业从 464 秒降至 353 秒。初始冷填充成本更高，需单独摊销：实测冷生产者消耗 1129 秒，其中桌面步骤 262 秒；排除它估算最终冷 main 行为为 867 秒，但这不是另一次独立实测。

新 PR 恢复 Rust 缓存步骤在 Linux／macOS／Windows 分别耗时 9／9／28 秒；生产 `cargo check` 为 2／8／44 秒，冷运行则为 82／180／200 秒。四份 Rust 缓存共 2.10 GB，另有 pip 11.2 MB。键保留独立 `check`／`e2e`、系统／架构与 Rust／Cargo 哈希。缓存 API 仅列出生产者分支引用，新 PR 日志报告精确键恢复成功，证明跨分支复用。热 PR E2E 构建耗时 6 秒，冷为 139 秒，缓存恢复 13 秒。桌面套件本身由 262 波动至 284 秒，不受此缓存加速。两次完整验证均通过 94 个 E2E 用例（保留已有两个 Windows 专用跳过项）、53 个 Rust 回归和六个驱动测试。这只验证 fork 中的机制；合并后上游 `main` 必须先成功运行，上游 PR 才能受益。
