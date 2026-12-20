# 桌面用例与分层验证

以下以分层迁移前的 97 个测试函数和当时收集的 159 个参数项为索引。上游四个日志文件共 19 个函数，另增迟读拒绝和有界尾部。原 `closed_window_snapshot_arrives_after_reopened_window_is_ready` 拆为投递取消回归和系统阻塞重开，原 `missing_new_day_file_then_automatic_writer_uses_new_date` 对应下表分平台缺日测试。用例名省略文件和函数的 `test_` 前缀。参数按 pytest 的 ID 顺序列出，同一行的每个参数都适用该行的覆盖说明。表中“仅进程内”表示原用例已移除，其他行保留系统验证。首次迁移后收集 101 项，增加长短父目录交叉检查和独立窄窗检查后收集 103 项，具体可执行数量受平台限制。

- 以 `cargo test --locked` 运行。组件入口在 `src/ui/component_tests/`，日志入口在 `src/ui/log_viewer/lifecycle.rs`。名称可传给 cargo test 过滤。驱动自身的采样边界与坐标换算由 `python -m pytest tests/unit` 验证。
- 系统层使用 Windows UIA 或 Linux X11 AT-SPI。Windows 独有原生目录对话框、标题栏拖动、工作区菜单按住用例，Linux 独有 X11 移窗。轮转参数 Windows 使用 atomic-replace 和 archive，Linux 对应 new-year。窗口缩放、滚轮、文件锁、目录链接、剪贴板以及系统动作分别走平台实现。
- `test_snapshot_across_refresh` 的强制跨轮和三次同轮断言由驱动单测与 GPUI 帧测试分担，系统端为 `test_native_bounded_tail`，保留适配器的全文和截断状态。原工作树进度 6×2 组合在进程内逐项验证，实鼠触发后阻塞文件租约的进度绘制保留为 `test_worktree_progress_is_painted_while_index_action_waits`。空仓测试保留为 `test_empty_workspace_rejects_native_batch_clicks`。
- 真实桌面仍需检查动作后的可见业务结果。例如仅核对鼠标坐标无法证明点中了正确的提交。表中未列出进程入口的行仅验证系统行为。

| 原文件与函数 | 参数 | 关键断言 | 进程内回归或驱动单测 | 系统保留理由 |
| --- | --- | --- | --- | --- |
| `accessibility / system_focus_menu_and_log_reopen` | — | 系统菜单、搜索和两次日志窗开关 | `logs_accesskit_tree`、`follow_input` | 系统展开、聚焦、调用和撤窗 |
| `accessibility / system_activation_opens_the_focused_canvas_commit` | — | 按提交 OID 聚焦、打开和回焦 | `branch_filter_keeps_list_canvas_and_oid_in_sync` | 系统 Focus、Invoke、原节点回焦及无远端按钮的禁用位和动作缺失 |
| `appearance / theme_switch_keeps_history_filter_and_commit_details` | — | 主题与历史状态 | `branch_filter_keeps_list_canvas_and_oid_in_sync` | 明暗切换后真实重绘及详情保留 |
| `appearance / theme_preference_survives_restart` | — | 主题持久化 | `preference_round_trips_and_replaces_previous_mode` | 跨进程读取已保存偏好 |
| `appearance / repository_search_and_filter_preserve_selection` | — | 过滤和保留选择 | `modified_filter_includes_dirty_submodules` | 系统剪贴板粘贴、快捷键和搜索输入 |
| `async_races / other_repository_can_load_changes_while_push_is_pending` | change、stash | 切仓并发读取 | `navigation_invalidates_read_ownership_even_after_returning_to_same_repo` | 真实 pre-push 阻塞期间跨窗口输入及进度可见性 |
| `async_races / old_branch_deletion_does_not_rewrite_new_repository_filter` | — | 删除完成不污染切仓后的历史 | `old_mutation_does_not_reinstate_filter_after_navigation` | 仅进程内 |
| `async_races / returning_to_original_repo_does_not_restore_old_filter_snapshot` | — | 返回原仓的历史归属 | `old_mutation_does_not_reinstate_filter_after_navigation` | 仅进程内 |
| `async_races / submodule_init_completion_does_not_open_other_parents_same_relative_path` | — | 同名子模块隔离 | `pending_detail_survives_submodule_reordering` | 真实 post-checkout 挂起、目录初始化及切仓 |
| `canvas_references / remote_reference_cards_have_connections_that_follow_dragging` | — | 引用与连接线 | `reference_cards_preserve_local_and_remote_tips_and_connect_to_their_commit` | 拖动后连接线像素 |
| `canvas_references / head_is_centered_and_stays_fixed_when_commit_is_dragged` | — | 固定 HEAD | `dragging_commit_keeps_head_fixed_and_updates_cached_reference_route` | 拖动后屏幕位置 |
| `commit_message / markdown_body_switches_to_source_and_copies_original` | dark、light | Markdown 原文 | `markdown` | 明暗主题、实际滚动和系统复制 |
| `commit_message / legacy_commit_body_is_decoded_before_display_and_copy` | — | 旧编码提交 | `declared_legacy_encoding_is_consistent_in_presentation_markdown_and_copy` | 系统剪贴板编码 |
| `confirmations / confirmation_defaults_to_cancel_and_preserves_branch` | esc、enter、space | 默认取消 | `confirmation_keys_protect_branch` | 系统键盘默认焦点、释放和取消 |
| `confirmations / keyboard_confirmation_deletes_only_the_selected_merged_branch` | enter、space | 键盘确认 | `confirmation_keys_protect_branch` | 实际 Tab 和确认键分发 |
| `design_flows / overview_links_and_branch_keyboard_filter` | — | 概览导航 | `branch_filter_keeps_list_canvas_and_oid_in_sync` | 跨控件键盘分发及焦点 |
| `design_flows / batch_retry_only_runs_failed_remote` | — | 批量仅重试失败源 | `batch_fetch_retries_only_failed_remote` | 仅进程内 |
| `design_flows / batch_switch_cancel_leaves_all_heads_unchanged` | — | 批量取消 | `batch_cancel_then_switch` | 仅进程内 |
| `design_flows / conflict_preview_and_cancel_preserve_unmerged_index` | — | 冲突只读预览 | `conflict_preview_reads_current_file_without_resolving_index` | 真实冲突标记绘制和取消输入 |
| `failure_recovery / failed_branch_delete_retains_visible_history_then_retry_succeeds` | — | 未合并分支拒绝、合并后重试 | `branch_delete_blocked_then_merged` | 仅进程内 |
| `failure_recovery / failed_checkout_restores_filter_then_retry_succeeds` | — | 切换失败、保留筛选并重试 | `checkout_failure_preserves_filter_then_retry_loads_history` | 仅进程内 |
| `failure_recovery / stash_delete_cancel_has_new_result_and_retry_works` | — | 删除取消和重试 | `stash_drop_cancel_then_confirm` | 仅进程内 |
| `failure_recovery / repeated_stash_apply_failures_then_success_do_not_leave_busy_or_stale_error` | — | 重复同错和恢复 | `repeated_restore_errors_preserve_work_and_retry` | 仅进程内 |
| `focus_visibility / pointer_hides_ring_and_keyboard_navigation_restores_it` | main-dark-accent0、main-light-accent1、logs-dark-accent0、logs-light-accent1 | 焦点环 | `navigation_enables_focus_rings_but_typing_or_modifiers_do_not` | 明暗主题、双窗焦点环像素 |
| `history_loading / branch_history_expands_past_200_without_moving_canvas` | — | 历史展开 | `each_tip_survives_and_expansion_reaches_history_past_200`、`expanding_history_preserves_existing_nodes_pan_zoom_and_dragged_positions` | 真实拖拽缩放后的屏幕位置 |
| `history_loading / canvas_automatically_expands_when_panned_near_history_end` | — | 平移自动加载 | `cancellation_and_duplicate_requests_cannot_publish_over_a_new_load` | 实际平移、触边和绘制 |
| `log_geometry / small_downward_scroll_after_pausing_initial_read_does_not_follow` | — | 初始暂停 | `paused_frames_survive_polling_reflow_and_reversed_scroll` | 真实滚轮和顶部几何 |
| `log_geometry / paused_wrapped_row_keeps_reading_fraction_across_width_changes` | — | 换行锚点 | `paused_frames_survive_polling_reflow_and_reversed_scroll` | 跨宽度重排、行高与位置 |
| `log_geometry / following_resizes_keep_the_actual_tail_visible_without_new_reads` | — | 尾部跟随 | `paused_frames_survive_polling_reflow_and_reversed_scroll`、`list_projection_preserves_device_edges_and_fractional_positions`、`list_projection_from_prepaint_at_fractional_scale`（含 175% 同底与越界） | 原生窗身份、根矩形、DPI 及行与视口同次夹读，真实窗口大小和末行裁剪 |
| `log_geometry / rapid_wheel_reversals_keep_last_upward_intent_and_buffered_position` | — | 滚轮反转 | `paused_frames_survive_polling_reflow_and_reversed_scroll` | 连续滚轮输入、缓冲与屏幕位置 |
| `log_geometry / tail_in_padding_is_not_reported_as_visible` | — | 内边距 | `test_physical_tail_rounding_and_minimum_visible_height` | 裁剪区域和尾行像素边界 |
| `log_rotation / rotation_replaces_the_tail_and_preserves_follow_mode` | following / paused × rename、copy-truncate、Linux new-year 或 Windows atomic-replace | 轮转与暂停 | `rotation_first_frame_and_resume` | 实际文件替换、滚轮锚点、末行、Linux 进程时钟 |
| `log_rotation / missing_daily_file_then_automatic_writer_recovers` | Linux new-year / Windows archive | 缺失文件与写入 | `daily_path_switches_at_local_midnight_across_year_and_leap_day`、`missing_is_empty_but_invalid_path_is_an_error` | 系统禁用态、实际日志写入和日期环境 |
| `log_rotation / oversized_final_entry_remains_readable_and_followed` | unicode、ascii | 大尾行 | `interrupted_log_frames` 覆盖 Unicode 超长行及多行上限 | ASCII 和 Unicode 均验系统全文、真实按钮、尾部布局 |
| `log_rotation / late_observer_cannot_accept_recovery_as_first_read` | — | 迟读不能替代错误 | `real_reads_coalesce_and_preserve_the_first_rotation_result` | 系统首读错误和迟读拒绝 |
| `log_rotation / native_bounded_tail` | unicode、rows | 跨轮中断 | `interrupted_log_frames`、`test_interrupted_enumeration_cannot_mix_old_notice_with_new_text` | 系统正文、截断和同窗稳定视图 |
| `logs / application_logs_entry_refresh_copy_and_return` | — | 日志双窗 | `logs_accesskit_tree` | 独立窗口、实鼠手动 N+1 全文、系统复制和返回 |
| `logs / large_logs_are_bounded_and_really_scroll` | — | 大日志滚动 | `interrupted_log_frames` | 手动 N+1 截断与全文、真实滚动、虚拟化和末行 |
| `logs / missing_logs_and_read_error_can_refresh_and_recover` | — | 缺失及恢复 | `missing_is_empty_but_invalid_path_is_an_error` | 缺失、读错、恢复各锁定实鼠手动 N+1，核对路径、正文、禁用及恢复 |
| `logs / closing_loading_logs_does_not_reopen_on_completion` | — | 加载时关闭 | `close_cancels_read_and_polling_even_if_a_frame_retains_the_view` | 系统窗口生命周期 |
| `logs / logs_auto_refresh_follow_pause_and_resume` | — | 跟随及恢复 | `follow_input` | 滚轮与实际尾部位置 |
| `logs / paused_logs_keep_position_when_bounded_tail_rolls` | — | 有界尾部滚动 | `rotation_first_frame_and_resume` | 真实锚点和恢复 |
| `logs / auto_refresh_failure_retains_content_and_recovers` | — | 自动读错 | `automatic_failure_keeps_last_good_content_and_recovers` | 错误行布局 |
| `logs / paused_read_errors_preserve_content_and_viewport` | automatic、manual、late-status、late-tree | 暂停错误、手动和迟读 | `busy_timer_merges_three_requests_and_preserves_both_results`、`paused_manual_error_cannot_be_replaced_by_auto`、`paused_queued_errors_preserve_anchor_until_resume`（先暂停再排队，连续两错到恢复） | 系统实鼠和事件、错误行、锚点及继续跟随 |
| `logs / closing_during_blocked_open_keeps_reopened_window_stable` | — | 重开隔离 | `close_discards_captured_result_after_reopen`、`closing_before_handoff_cannot_replace_a_reopened_gpui_window` | 真实窗口身份与文件租约 |
| `logs / queued_manual_refresh_is_serial_and_inflight_result_obeys_pause` | — | 手动排队 | `busy_timer_merges_three_requests_and_preserves_both_results`、`real_reads_coalesce_and_preserve_the_first_rotation_result` | 系统租约、实鼠排队、可访问缓冲和真实锚点 |
| `logs_titlebar / logs_titlebar_blank_area_moves_window_and_preserves_controls` | 8、24 | 标题栏拖动 | — | Windows 非客户区拖动及实鼠刷新 N+1 |
| `modal_access / modal_isolation` | False、True | 模态遮罩 | `confirmation_keys_protect_branch` | 旧系统句柄和真实焦点隔离 |
| `modal_access / menu_keys_and_disabled_actions` | — | 菜单禁用 | — | 系统禁用位、动作和键盘 |
| `modal_access / menu_release_executes_one_fetch` | enter、space | 释放单次执行 | — | 实际按键分发与 Git Trace |
| `modal_access / disabled_worktree_and_remote_actions` | — | 禁用操作 | — | 系统禁用位及动作缺失 |
| `modal_access / modal_pointer_shield` | False、True | 模态实鼠 | — | 双仓背景命中和屏蔽 |
| `modal_access / workspace_origin` | top、unopened、empty、failure | 来源回焦 | — | 不同入口真实焦点及清理 |
| `navigation_gaps / empty_workspace_and_clean_repo_refresh_external_changes` | — | 空目录和外部变动 | `external_refresh_and_untracked_stash` | 同一菜单两项就绪、原生禁用、实鼠拒绝、Esc 回焦。另由 `empty_heading_reserves_count_and_exposes_full_path` 与 `test_narrow_empty_workspace_keeps_count_and_full_path` 核验长路径和仓库数 |
| `navigation_gaps / special_file_preview_stage_unstage` | renamed、binary、unicode | 特殊文件预览、暂存与撤销 | `special_file_preview_and_unstage` | 仅进程内 |
| `navigation_gaps / branch_filter_changes_list_and_graph_without_checkout` | — | 筛选列表和画布 | `branch_filter_keeps_list_canvas_and_oid_in_sync` | 仅进程内 |
| `navigation_gaps / canvas_click_drag_pan_zoom_and_per_repo_view_state` | — | 画布视图 | `dragging_a_node_updates_only_its_saved_world_position`、`line_and_pixel_scroll_zoom_the_canvas_without_panning` | 真实拖拽和跨仓像素位置 |
| `navigation_gaps / context_menu_right_click_preserves_selection_and_outside_click_recovers` | — | 右键菜单 | — | 右键、外点和命中 |
| `navigation_gaps / fetch_failure_reports_error_then_recovers` | — | 抓取失败重试 | `failed_fetch_and_missing_reset_leave_head_intact` | 仅进程内 |
| `navigation_gaps / batch_main_resolves_non_main_default_branches` | master、remote-default | 默认分支选择 | `batch_switch_resolves_defaults_and_continues_after_failure` | 仅进程内 |
| `repository / scan_selection_history_list_canvas_and_commit_details` | — | 扫描、选仓、列表、详情和画布 | `scan_selection_and_history_details` | 仅进程内 |
| `repository / submodule_placeholders_own_history_and_initialization` | — | 子模块历史 | `layout_connects_parents_and_creates_missing_submodule_placeholders`、`submodule_stash_uses_selected_path` | 真实子模块初始化、通道绘制及实际选仓 |
| `repository / branch_checkout_and_unmerged_deletion_preserve_data` | — | 切换失败与删除保护 | `checkout_failure_preserves_filter_then_retry_loads_history`、`branch_delete_blocked_then_merged` | 仅进程内 |
| `repository / branch_switch_and_delete_merged_branch` | — | 切换与已合并删除 | `checkout_both_branches_then_delete` | 仅进程内 |
| `safety_gaps / rejected_push_preserves_both_divergent_histories` | — | 分歧推送 | `divergent_sync_preserves_both_histories` | 仅进程内 |
| `safety_gaps / pull_conflict_retains_commits_and_recoverable_local_work` | — | 变基冲突 | `divergent_sync_preserves_both_histories` | 仅进程内 |
| `safety_gaps / stash_operation_targets_selected_oid_after_index_shift` | apply、pop、drop | 索引变化后按 OID 操作 | `stash_actions_resolve_the_displayed_oid` | 仅进程内 |
| `safety_gaps / removed_stash_cannot_act_on_replacement` | — | 旧记录不能命中新记录 | `stash_actions_resolve_the_displayed_oid` | 仅进程内 |
| `safety_gaps / failed_stash_save_without_identity_preserves_index_and_files` | — | 无身份时保留两份内容 | `failed_save_preserves_both_versions` | 仅进程内 |
| `safety_gaps / batch_switch_continues_after_dirty_checkout_failure` | — | 脏仓失败不阻断其他仓 | `batch_switch_resolves_defaults_and_continues_after_failure` | 仅进程内 |
| `safety_gaps / failed_stage_index_lock_is_reported_and_retry_succeeds` | — | 索引锁冲突及恢复 | `worktree_progress_replaces_previous_result` | 仅进程内 |
| `safety_gaps / selected_submodule_stash_does_not_touch_parent_work` | — | 子模块暂存隔离 | `submodule_stash_uses_selected_path` | 仅进程内 |
| `safety_gaps / reset_missing_remote_branch_does_not_discard_local_commit` | — | 缺失远端分支 | `reset_preview_cancel_then_confirm`、`failed_fetch_and_missing_reset_leave_head_intact` | 仅进程内 |
| `status_layout / task_details_expand_upward_without_moving_status_summary` | text、batch | 详情向上展开 | `worktree_progress_replaces_previous_result` | 真实状态栏和内容边界 |
| `structure_regressions / remote_menu_action_survives_held_mouse_press` | copy、refresh、reset | 按住远端菜单 | — | 按住时重绘和系统剪贴板 |
| `structure_regressions / new_preview_target_hides_old_content_while_read_is_held` | file、stash | 预览切换 | `changed_target_hides_previous_content_and_rejects_old_completion`、`stash_switch_never_retains_another_stash_preview` | 真实文件租约期间加载占位绘制 |
| `structure_regressions / same_workspace_rescan_keeps_pending_read_owned_after_reindex` | detail、worktree | 重排不丢在途请求 | `pending_reads_follow_reindexed_paths` | 仅进程内 |
| `structure_regressions / failed_push_after_navigation_recovers_original_repository` | False、True | 切仓失败恢复 | `blocked_result_keeps_original_repository_and_branch_after_navigation` | 真实阻塞弹框和回焦 |
| `structure_regressions / popup_escape_restores_trigger_keyboard_focus` | workspace、remote、picker、reference | 弹层 Esc | — | 四种来源系统回焦 |
| `sync / fetch_pull_autostash_and_push_with_local_remote` | — | 抓取、自动暂存变基和推送 | `fetch_pull_push_through_selected_repository` | 仅进程内 |
| `sync / reset_confirmation_and_dirty_tree_protection` | False、True | 重置保护 | `reset_preview_cancel_then_confirm` | 仅进程内 |
| `sync / fetch_all_continues_after_remote_failure` | — | 部分远端失败 | `batch_fetch_retries_only_failed_remote` | 仅进程内 |
| `sync / switch_all_to_main_updates_each_repository` | — | 批量切换 | `batch_switch_resolves_defaults_and_continues_after_failure` | 仅进程内 |
| `task_status / pending_task_and_verbose_failure_keep_content_visible` | — | 长错误 | — | 实际区域裁剪、滚动及系统复制 |
| `task_status / worktree_task_replaces_old_result_and_details` | stage-success、stage-failure、unstage-success、unstage-failure、save-success、save-failure、apply-success、apply-failure、pop-success、pop-failure、drop-success、drop-failure | 进度替换 | `worktree_progress_replaces_previous_result` | 仅保留实鼠触发后挂起时的原生进度绘制 |
| `workspace_dialog / native_workspace_picker_cancel_and_switch_clear_previous_selection` | — | 系统目录选择 | `removing_selected_repository_cancels_pending_detail_and_worktree` | Windows 目录对话框 |
| `workspace_dialog / cancelling_workspace_picker_does_not_cancel_inflight_scan` | — | 扫描时取消 | `workspace_poll_waits_for_mutations_reads_and_user_interactions` | Windows 对话框与扫描并发 |
| `workspace_menu / reopen_current_workspace_refreshes_selected_repository` | — | 重开刷新 | `pending_reads_follow_reindexed_paths` | 最近目录入口及真实偏好写入 |
| `workspace_menu / workspace_menu_action_survives_mouse_press` | change-dir-btn、open-logs-btn | 按住工作区菜单 | — | Windows 真实目录对话框和按下反馈 |
| `workspace_menu / workspace_menu_dismisses_on_trigger_or_outside_click` | workspace-menu、repo-0 | 菜单收起 | — | 实鼠再次命中与外点 |
| `worktree / stage_unstage_preserves_working_files` | modified、new、deleted、literal、unborn | 暂存撤销矩阵 | `stage_and_unstage_inputs` | 仅进程内 |
| `worktree / diff_separates_staged_and_worktree_and_has_word_ranges` | — | 差异分区和词级标记 | `diff_inputs_keep_partitions_separate` | 仅进程内 |
| `worktree / save_stash_preview_and_restore` | apply、pop | 保存、分区预览与恢复 | `stash_sections_and_restore` | 仅进程内 |
| `worktree / stash_delete_requires_confirmation_and_preserves_files` | — | 删除确认与文件保护 | `stash_drop_cancel_then_confirm` | 仅进程内 |
| `worktree / conflicting_stash_restore_keeps_stash_and_local_edits` | apply、pop | 冲突两次再恢复 | `repeated_restore_errors_preserve_work_and_retry` | 仅进程内 |
| `worktree / rename_preview_keeps_old_content_and_worktree_edits` | False-False、False-True、True-False、True-True | 改名预览 | `rename_preview_keeps_both_paths_edits_and_literal_selection`、`unstage_rename_restores_both_index_paths_and_preserves_new_work` | 外部 difft 可执行夹具、系统行号及实际渲染 |
| `x11_bounds / x11_bounds_follow_both_windows` | — | 双窗 X11 | `test_live_desktop_bounds_move_once_with_window` | Linux X11 移窗、真实屏幕坐标与截图 |
