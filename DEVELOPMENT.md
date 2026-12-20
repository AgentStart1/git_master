# 开发

## 开发起步

在仓库根目录使用当前稳定版 Rust 工具链（edition 2024）和 Git。Ubuntu 可安装与 CI 一致的 GPUI 构建依赖。

```sh
sudo apt-get update
sudo apt-get install -y libxcb1-dev libxcb-xkb-dev libxkbcommon-dev \
  libxkbcommon-x11-dev libvulkan-dev libwayland-dev libfontconfig-dev
```

安装所需工具和依赖后，运行 `cargo run` 打开应用窗口，或用 `cargo run -- PATH` 扫描指定工作区。GPUI 0.3 的宏使用 Rust 1.100 的字符串 API。

## 常用验证

```sh
cargo fmt --check
cargo check
cargo test
```

驱动单元测试需要 Python 3.12+。运行时无需桌面会话。

```sh
python -m pip install -r tests/requirements.txt
python -m pytest tests/unit -q
```

- [桌面测试与覆盖](docs/testing.md)包含 Windows／Linux X11 的运行命令、产物、P0/P1 覆盖矩阵和专项回归。
- [持续集成与发布](docs/ci.md)包含 CI 平台矩阵、发布归档和缓存约定。
- [设计验收记录](design-qa.md)和[设计状态清单](design-state-checklist.md)保留各轮视觉验收及证据索引。

## 源码入口

应用使用 [GPUI](https://crates.io/crates/gpui) 渲染、[git2](https://crates.io/crates/git2) 访问 Git 仓库及 [chrono](https://crates.io/crates/chrono) 格式化提交时间戳。

| 范围 | 位置 |
| --- | --- |
| 应用入口和窗口创建 | [src/main.rs](src/main.rs) |
| 应用状态、后台任务与界面组合 | [src/app_state.rs](src/app_state.rs) |
| 仓库扫描、详情和历史读取 | [src/git_ops.rs](src/git_ops.rs) |
| Git 工作树操作与差异预览 | [src/worktree.rs](src/worktree.rs)、[src/diff_preview.rs](src/diff_preview.rs) |
| 界面及提交画布 | [src/ui](src/ui)、[src/ui/commit_canvas.rs](src/ui/commit_canvas.rs) |
| 系统无障碍与桌面驱动 | [UIA 和 AT-SPI](tests/e2e/accessibility.py)、[tests/e2e](tests/e2e) |
