use super::LogsWindow;
use crate::app_state::GitMasterApp;
use crate::log_viewer::Viewer;
use gpui::*;

#[derive(Default)]
pub(crate) struct LogsWindowState {
    generation: u64,
    phase: Phase,
}

#[derive(Default)]
enum Phase {
    #[default]
    Closed,
    Opening,
    Open(WindowHandle<LogsWindow>),
}

impl LogsWindowState {
    /// Only the caller that receives a generation may request a new native window.
    fn request(&mut self, activate: impl FnOnce(WindowHandle<LogsWindow>) -> bool) -> Option<u64> {
        match self.phase {
            Phase::Opening => return None,
            Phase::Open(handle) if activate(handle) => return None,
            Phase::Open(_) | Phase::Closed => {}
        }
        self.generation += 1;
        self.phase = Phase::Opening;
        Some(self.generation)
    }

    fn complete(
        &mut self,
        generation: u64,
        result: &anyhow::Result<WindowHandle<LogsWindow>>,
    ) -> bool {
        if generation != self.generation || !matches!(self.phase, Phase::Opening) {
            return false;
        }
        self.phase = match result {
            Ok(handle) => Phase::Open(*handle),
            Err(_) => Phase::Closed,
        };
        true
    }

    pub(super) fn owns(&self, generation: u64) -> bool {
        generation == self.generation && !matches!(self.phase, Phase::Closed)
    }

    fn close(&mut self, generation: u64) -> bool {
        if !self.owns(generation) {
            return false;
        }
        self.phase = Phase::Closed;
        true
    }
}

impl GitMasterApp {
    pub(crate) fn open_logs(&mut self, cx: &mut Context<Self>) {
        let Some(generation) = self.log_window.request(|handle| {
            handle
                .update(cx, |_, window, _| window.activate_window())
                .is_ok()
        }) else {
            return;
        };
        let parent = cx.weak_entity();
        let options =
            crate::ui::window_options("Git Master · 操作日志", size(px(1440.0), px(1024.0)), cx);
        let opening = cx.open_window(options, move |window, cx| {
            cx.new(|cx| LogsWindow::new(window.window_handle().window_id(), parent, generation, cx))
        });
        // Once GPUI has created the window, dropping the task no longer closes it.
        // Finish the handoff even if the parent was released in the meantime.
        cx.spawn(async move |parent, cx| {
            let result = opening.await;
            let accepted = parent
                .update(cx, |app, cx| {
                    if !app.log_window.complete(generation, &result) {
                        return false;
                    }
                    if let Err(error) = &result {
                        app.set_failure(format!("Cannot open logs: {error}"));
                    }
                    cx.notify();
                    true
                })
                .unwrap_or(false);
            if let Ok(handle) = result {
                let _ = handle.update(cx, |view, window, cx| {
                    if accepted {
                        view.start_polling(cx);
                    } else {
                        window.remove_window();
                    }
                });
            }
        })
        .detach();
    }
}

impl LogsWindow {
    fn new(
        id: WindowId,
        parent: WeakEntity<GitMasterApp>,
        generation: u64,
        cx: &mut Context<Self>,
    ) -> Self {
        let view = cx.weak_entity();
        let close_subscription = cx.on_window_closed(move |cx, closed| {
            if closed != id {
                return;
            }
            // A deferred paint can still hold the entity after the native window closes.
            let _ = view.update(cx, |view, _| {
                view.close_subscription = None;
                view.poll_task = None;
                view.task = None;
                view.file_prompt_task = None;
            });
            let _ = parent.update(cx, |app, cx| {
                if app.log_window.close(generation) {
                    cx.notify();
                }
            });
        });
        Self {
            viewer: Viewer::new(),
            selected_row: None,
            file_notice: None,
            buffer_banner_dismissed: false,
            selected_file: None,
            scroll: ListState::new(1, ListAlignment::Top, px(100.0)),
            rows: vec![String::new()].into(),
            tail_bounds: Default::default(),
            input_revision: 0,
            frame_revision: 0,
            pending_end_check: None,
            window_size: None,
            reading: false,
            reading_manually: false,
            manual_requested: false,
            last_refresh: None,
            #[cfg(test)]
            completed_reads: 0,
            #[cfg(test)]
            poll_ticks: 0,
            #[cfg(test)]
            delivery: None,
            close_subscription: Some(close_subscription),
            file_prompt_task: None,
            poll_task: None,
            revision: 0,
            task: None,
        }
    }

    fn start_polling(&mut self, cx: &mut Context<Self>) {
        self.refresh(true, cx);
        cx.notify();
        self.poll_task = Some(cx.spawn(async move |entity, cx| {
            loop {
                cx.background_executor()
                    .timer(std::time::Duration::from_secs(1))
                    .await;
                if entity
                    .update(cx, |this, cx| {
                        #[cfg(test)]
                        {
                            this.poll_ticks += 1;
                        }
                        this.refresh(false, cx);
                    })
                    .is_err()
                {
                    break;
                }
            }
        }));
    }
}

#[cfg(test)]
mod tests {
    use super::{GitMasterApp, LogsWindow, LogsWindowState, Phase, WindowHandle};
    use gpui::{AppContext, Empty, Entity, TestAppContext};

    fn hold(view: &mut LogsWindow) -> futures_channel::oneshot::Sender<()> {
        let (send, receive) = futures_channel::oneshot::channel();
        assert!(view.delivery.replace(receive).is_none());
        send
    }

    // Window handles are non-owning IDs. These tests exercise the handoff without a desktop.
    fn handle(id: u64) -> WindowHandle<LogsWindow> {
        WindowHandle::new(id.into())
    }

    fn begin(window: &mut LogsWindowState) -> u64 {
        window.request(|_| panic!("no live window")).unwrap()
    }

    #[test]
    fn requests_coalesce_while_opening() {
        let mut window = LogsWindowState::default();
        let opening = begin(&mut window);
        assert_eq!(window.request(|_| panic!("still opening")), None);
        assert!(window.complete(opening, &Ok(handle(1))));
    }

    #[test]
    fn repeated_open_activates_the_existing_window() {
        let mut window = LogsWindowState::default();
        let opening = begin(&mut window);
        assert!(window.complete(opening, &Ok(handle(1))));
        let mut activated = None;
        let next = window.request(|current| {
            activated = Some(current);
            true
        });
        assert_eq!(activated, Some(handle(1)));
        assert_eq!(next, None);
        assert!(window.owns(opening));
    }

    #[test]
    fn failed_open_allows_retry_and_rejects_late_results() {
        let mut window = LogsWindowState::default();
        let failed = begin(&mut window);
        assert!(window.complete(failed, &Err(anyhow::anyhow!("open failed"))));
        assert!(!window.owns(failed));
        let retry = begin(&mut window);
        assert!(!window.complete(failed, &Ok(handle(1))));
        assert!(!window.complete(failed, &Err(anyhow::anyhow!("old error"))));
        assert!(window.complete(retry, &Ok(handle(2))));
    }

    #[test]
    fn close_before_open_completion_prevents_resurrection() {
        let mut window = LogsWindowState::default();
        let opening = begin(&mut window);
        assert!(window.close(opening));
        assert!(!window.complete(opening, &Ok(handle(1))));
        assert!(!window.owns(opening));
        let reopened = begin(&mut window);
        assert!(window.complete(reopened, &Ok(handle(2))));
    }

    #[test]
    fn stale_handle_is_replaced_and_its_close_cannot_clear_the_new_owner() {
        let mut window = LogsWindowState::default();
        let old = begin(&mut window);
        assert!(window.complete(old, &Ok(handle(1))));
        let new = window.request(|_| false).unwrap();
        assert!(!window.close(old));
        assert!(window.complete(new, &Ok(handle(2))));
        assert!(!window.close(old));
        assert!(window.owns(new));
        assert!(window.close(new));
        assert!(!window.owns(new));
    }

    // Stop at the handoff, before the scheduler can dispatch any filesystem work.
    fn finish_open(parent: &Entity<GitMasterApp>, cx: &TestAppContext) -> WindowHandle<LogsWindow> {
        loop {
            if let Some(handle) = parent.read_with(cx, |app, _| match app.log_window.phase {
                Phase::Opening => None,
                Phase::Open(handle) => Some(handle),
                Phase::Closed => panic!("opening failed"),
            }) {
                return handle;
            }
            assert!(cx.executor().tick(), "pending open lost its task");
        }
    }

    #[gpui::test(iterations = 8)]
    fn repeated_requests_activate_the_same_gpui_window(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let other = cx.add_window(|_, _| Empty);
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        parent.update(cx, GitMasterApp::open_logs);
        let logs = finish_open(&parent, cx);
        other
            .update(cx, |_, window, _| window.activate_window())
            .unwrap();
        assert_eq!(cx.read(|app| app.active_window()), Some(other.into()));
        parent.update(cx, GitMasterApp::open_logs);
        assert_eq!(cx.read(|app| app.active_window()), Some(logs.into()));
        assert_eq!(cx.windows().len(), 2);
        logs.update(cx, |_, window, _| window.remove_window())
            .unwrap();
        cx.run_until_parked();
        assert_eq!(cx.windows(), vec![other.into()]);
    }

    #[gpui::test(iterations = 8)]
    fn closing_another_window_keeps_the_logs_session_alive(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let other = cx.add_window(|_, _| Empty);
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        let logs = finish_open(&parent, cx);
        other
            .update(cx, |_, window, _| window.remove_window())
            .unwrap();
        assert!(parent.read_with(cx, |app, _| {
            matches!(app.log_window.phase, Phase::Open(current) if current == logs)
        }));
        logs.update(cx, |view, window, _| {
            assert!(view.close_subscription.is_some());
            assert!(view.task.is_some());
            assert!(view.poll_task.is_some());
            window.remove_window();
        })
        .unwrap();
        cx.run_until_parked();
        assert!(cx.windows().is_empty());
    }

    #[gpui::test(iterations = 8)]
    fn closing_before_handoff_cannot_replace_a_reopened_gpui_window(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        while cx.windows().is_empty() {
            assert!(cx.executor().tick());
        }
        assert!(parent.read_with(cx, |app, _| matches!(app.log_window.phase, Phase::Opening)));
        let first = cx.windows()[0].downcast::<LogsWindow>().unwrap();
        first
            .update(cx, |_, window, _| window.remove_window())
            .unwrap();
        parent.update(cx, GitMasterApp::open_logs);
        let current = finish_open(&parent, cx);
        assert_ne!(first, current);
        assert_eq!(cx.windows(), vec![current.into()]);
        current
            .update(cx, |_, window, _| window.remove_window())
            .unwrap();
        cx.run_until_parked();
        assert!(cx.windows().is_empty());
    }

    #[gpui::test]
    fn follow_input(cx: &mut TestAppContext) {
        let parent = cx.new(|_| GitMasterApp::new());
        let (logs, cx) = cx.add_window_view(|window, cx| {
            LogsWindow::new(
                window.window_handle().window_id(),
                parent.downgrade(),
                1,
                cx,
            )
        });
        cx.simulate_accessibility_activation();
        let button = cx.debug_bounds("logs-follow").unwrap();
        cx.simulate_click(button.center(), Default::default());
        cx.run_until_parked();
        assert!(!logs.read_with(cx, |view, _| view.viewer.following));
        cx.simulate_keystrokes("tab");
        let dump = cx.update(|window, _| window.debug_a11y_tree_json().unwrap());
        let tree: serde_json::Value = serde_json::from_str(&dump).unwrap();
        assert!(dump.contains("继续跟随"));
        let focus = &tree["nodes"][tree["gpui_focus"].as_str().unwrap()]["aria"];
        assert_eq!(focus["label"], "今日日志");
        assert_eq!(focus["role"], "Button");
        cx.simulate_keystrokes("shift-tab");
        cx.simulate_keystrokes("enter");
        assert!(!logs.read_with(cx, |view, _| view.viewer.following));
        cx.simulate_event(gpui::KeyUpEvent {
            keystroke: gpui::Keystroke::parse("enter").unwrap(),
        });
        cx.run_until_parked();
        assert!(logs.read_with(cx, |view, _| view.viewer.following));
    }

    #[gpui::test]
    fn logs_accesskit_tree(cx: &mut TestAppContext) {
        let parent = cx.new(|_| GitMasterApp::new());
        let (logs, cx) = cx.add_window_view(|window, cx| {
            LogsWindow::new(
                window.window_handle().window_id(),
                parent.downgrade(),
                1,
                cx,
            )
        });
        cx.simulate_accessibility_activation();

        // Resolve each relationship from this frame. GPUI assigns fresh short ids
        // to the nodes in each dump, and provenance is debug-build only.
        use serde_json::Value;
        fn child<'a>(tree: &'a Value, parent: &Value, role: &str, name: &str) -> &'a Value {
            let mut matches = parent["children"]
                .as_array()
                .unwrap()
                .iter()
                .map(|id| &tree["nodes"][id.as_str().unwrap()])
                .filter(|node| node["aria"]["role"] == role && node["aria"]["label"] == name);
            let node = matches
                .next()
                .unwrap_or_else(|| panic!("missing {role} {name}"));
            assert!(matches.next().is_none(), "duplicate {role} {name}");
            node
        }

        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("sample.log");
        std::fs::write(&path, "first row").unwrap();
        for loaded in [false, true] {
            logs.update(cx, |view, cx| {
                if loaded {
                    view.selected_file = Some(path.clone());
                    view.refresh(true, cx);
                }
                cx.notify();
            });
            cx.run_until_parked();
            let dump = cx.update(|window, _| window.debug_a11y_tree_json().unwrap());
            let tree: Value = serde_json::from_str(&dump).unwrap();
            let root = &tree["nodes"][tree["root"].as_str().unwrap()];
            assert_eq!(root["aria"]["role"], "Window");
            let panel = child(&tree, root, "Group", "操作日志窗口");
            let status = child(&tree, panel, "Status", "正在跟随最新日志");
            let refresh = child(&tree, panel, "Button", "刷新");
            let copy = child(&tree, panel, "Button", "复制当前显示");
            let content = child(&tree, panel, "Group", "操作日志");
            let list = child(&tree, content, "ListBox", "日志行");
            let text = if loaded {
                "first row"
            } else {
                "Loading application logs…"
            };
            let row = child(&tree, list, "ListBoxOption", text);
            assert_eq!(list["aria"]["description"], "跟随中");
            assert_eq!(row["aria"]["selected"], false);
            assert_eq!(row["aria"]["position_in_set"], 1);
            assert_eq!(row["aria"]["on_action"], serde_json::json!(["Click"]));
            let actions = refresh["aria"]["on_action"].as_array().unwrap();
            for action in ["Click", "Focus"] {
                assert!(actions.iter().any(|a| a == action));
            }
            if loaded {
                let stamp = status["aria"]["description"].as_str().unwrap();
                assert!(stamp.starts_with("手动刷新 ") && stamp.ends_with("第 1 次"));
                assert_eq!(copy["aria"]["on_action"], refresh["aria"]["on_action"]);
            } else {
                assert_eq!(status["aria"]["description"], "等待刷新");
                assert_eq!(copy["aria"]["description"], "当前不可用");
                assert!(copy["aria"].get("on_action").is_none());
            }
        }
    }

    #[gpui::test(iterations = 4)]
    fn real_reads_coalesce_and_preserve_the_first_rotation_result(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        let logs = finish_open(&parent, cx);
        cx.run_until_parked();
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("daily.log");
        std::fs::write(&path, "original").unwrap();
        let start = logs
            .update(cx, |view, _, cx| {
                view.selected_file = Some(path.clone());
                view.refresh(false, cx);
                view.revision
            })
            .unwrap();
        cx.run_until_parked();
        logs.update(cx, |view, _, cx| {
            assert_eq!(view.viewer.state.display_text(), "original");
            view.viewer.following = false;
            std::fs::rename(&path, directory.path().join("archive")).unwrap();
            std::fs::write(&path, "rotated").unwrap();
            view.refresh(false, cx);
            view.refresh(false, cx);
            for _ in 0..3 {
                view.refresh(true, cx);
            }
            assert_eq!(view.revision, start + 1);
            assert!(view.manual_requested);
            assert!(view.reading && !view.reading_manually);
        })
        .unwrap();

        // Stop between the automatic completion and the queued manual result.
        // A later successful read must not hide an incorrect first result.
        let entity = logs.entity(cx).unwrap();
        while entity.read_with(cx, |view, _| view.completed_reads == start) {
            assert!(cx.executor().tick(), "lost automatic read");
        }
        entity.read_with(cx, |view, _| {
            assert_eq!(view.completed_reads, start + 1);
            assert_eq!(view.revision, start + 2);
            assert!(view.last_refresh.as_ref().unwrap().starts_with("自动读取 "));
            assert!(view.reading && view.reading_manually && !view.manual_requested);
            assert!(view.viewer.refresh_error.is_none());
            assert_eq!(view.viewer.pending.as_ref().unwrap().text, "rotated");
        });
        cx.run_until_parked();
        logs.update(cx, |view, _, cx| {
            assert_eq!(view.revision, start + 2);
            assert_eq!(view.completed_reads, start + 2);
            assert!(view.last_refresh.as_ref().unwrap().starts_with("手动刷新 "));
            assert!(!view.manual_requested && !view.reading);
            assert_eq!(view.viewer.pending.as_ref().unwrap().text, "rotated");
            std::fs::remove_file(&path).unwrap();
            std::fs::create_dir(&path).unwrap();
            view.refresh(false, cx);
        })
        .unwrap();
        cx.run_until_parked();
        logs.update(cx, |view, _, cx| {
            assert_eq!(view.revision, start + 3);
            assert_eq!(view.completed_reads, start + 3);
            assert!(view.last_refresh.as_ref().unwrap().starts_with("自动读取 "));
            assert!(
                view.viewer
                    .refresh_error
                    .as_ref()
                    .unwrap()
                    .contains("Cannot read")
            );
            assert_eq!(view.viewer.state.display_text(), "original");
            assert_eq!(view.viewer.pending.as_ref().unwrap().text, "rotated");
            std::fs::remove_dir(&path).unwrap();
            std::fs::write(&path, "recovered").unwrap();
            view.refresh(false, cx);
        })
        .unwrap();
        cx.run_until_parked();
        logs.update(cx, |view, window, _| {
            assert_eq!(view.completed_reads, start + 4);
            assert!(view.last_refresh.as_ref().unwrap().starts_with("自动读取 "));
            assert!(view.viewer.refresh_error.is_none());
            assert_eq!(view.viewer.state.display_text(), "original");
            view.viewer.resume();
            assert_eq!(view.viewer.state.display_text(), "recovered");
            window.remove_window();
        })
        .unwrap();
    }

    #[gpui::test(iterations = 8)]
    fn close_cancels_read_and_polling_even_if_a_frame_retains_the_view(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        let logs = finish_open(&parent, cx);
        let retained = logs.entity(cx).unwrap();
        retained.read_with(cx, |view, _| {
            assert!(view.close_subscription.is_some());
            assert!(view.task.is_some());
            assert!(view.poll_task.is_some());
        });
        logs.update(cx, |_, window, _| window.remove_window())
            .unwrap();
        retained.read_with(cx, |view, _| {
            assert!(view.close_subscription.is_none());
            assert!(view.task.is_none());
            assert!(view.poll_task.is_none());
        });
        cx.run_until_parked();
        assert_eq!(retained.read_with(cx, |view, _| view.completed_reads), 0);
        parent.update(cx, GitMasterApp::open_logs);
        let reopened = finish_open(&parent, cx);
        assert_ne!(logs, reopened);
        drop(retained);
        reopened
            .update(cx, |_, window, _| window.remove_window())
            .unwrap();
        cx.run_until_parked();
        assert!(cx.windows().is_empty());
    }

    #[gpui::test(iterations = 8)]
    fn releasing_parent_during_creation_leaves_no_orphan(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        drop(parent);
        cx.run_until_parked();
        assert!(cx.windows().is_empty());
    }

    fn second(cx: &mut TestAppContext) {
        cx.executor()
            .advance_clock(std::time::Duration::from_secs(1));
        cx.run_until_parked();
    }

    #[gpui::test]
    fn busy_timer_merges_three_requests_and_preserves_both_results(cx: &mut TestAppContext) {
        cx.skip_drawing();
        for fail in [false, true] {
            let parent = cx.new(|_| GitMasterApp::new());
            parent.update(cx, GitMasterApp::open_logs);
            let window = finish_open(&parent, cx);
            cx.run_until_parked();
            let logs = window.entity(cx).unwrap();
            let dir = tempfile::tempdir().unwrap();
            let path = dir.path().join("today");
            std::fs::write(&path, "baseline").unwrap();
            logs.update(cx, |v, cx| {
                v.selected_file = Some(path.clone());
                v.refresh(true, cx)
            });
            cx.run_until_parked();
            if fail {
                std::fs::remove_file(&path).unwrap();
                std::fs::create_dir(&path).unwrap();
            } else {
                std::fs::write(&path, "first").unwrap();
            }
            let (b, ticks, first) =
                logs.update(cx, |v, _| (v.completed_reads, v.poll_ticks, hold(v)));
            second(cx);
            let queued = logs.update(cx, |v, cx| {
                assert!(v.delivery.is_none());
                assert!(v.reading && !v.reading_manually && v.viewer.following);
                for _ in 0..3 {
                    v.refresh(true, cx);
                }
                hold(v)
            });
            for n in 2..=3 {
                second(cx);
                logs.read_with(cx, |v, _| {
                    assert_eq!(
                        (v.poll_ticks, v.revision, v.completed_reads),
                        (ticks + n, b + 1, b)
                    );
                    assert!(v.reading && !v.reading_manually && v.manual_requested);
                    assert!(v.delivery.is_some());
                });
            }
            if !fail {
                std::fs::write(&path, "second").unwrap();
            }
            first.send(()).unwrap();
            cx.run_until_parked();
            logs.update(cx, |v, _| {
                assert_eq!((v.revision, v.completed_reads), (b + 2, b + 1));
                assert!(
                    v.reading && v.reading_manually && !v.manual_requested && v.delivery.is_none()
                );
                assert!(v.last_refresh.as_ref().unwrap().starts_with("自动读取 "));
                assert_eq!(v.viewer.refresh_error.is_some(), fail);
                assert_eq!(
                    v.viewer.state.display_text(),
                    if fail { "baseline" } else { "first" }
                );
                v.viewer.following = false;
            });
            if fail {
                std::fs::remove_dir(&path).unwrap();
            }
            std::fs::write(&path, "recovery").unwrap();
            queued.send(()).unwrap();
            cx.run_until_parked();
            logs.read_with(cx, |v, _| {
                assert_eq!((v.revision, v.completed_reads), (b + 2, b + 2));
                assert!(!v.reading && !v.manual_requested);
                assert!(v.last_refresh.as_ref().unwrap().starts_with("手动刷新 "));
                assert_eq!(v.viewer.refresh_error.is_some(), fail);
                assert_eq!(
                    v.viewer.state.display_text(),
                    if fail { "baseline" } else { "first" }
                );
                assert_eq!(
                    v.viewer.pending.as_ref().map(|s| s.text.as_str()),
                    (!fail).then_some("second")
                );
            });
            second(cx);
            logs.read_with(cx, |v, _| {
                assert_eq!(v.completed_reads, b + 3);
                assert!(v.viewer.refresh_error.is_none());
                assert_eq!(v.viewer.pending.as_ref().unwrap().text, "recovery");
            });
            window.update(cx, |_, w, _| w.remove_window()).unwrap();
            cx.run_until_parked();
        }
    }

    #[gpui::test]
    fn close_discards_captured_result_after_reopen(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let parent = cx.new(|_| GitMasterApp::new());
        parent.update(cx, GitMasterApp::open_logs);
        let old = finish_open(&parent, cx);
        cx.run_until_parked();
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("today");
        std::fs::write(&path, "closed").unwrap();
        let retained = old.entity(cx).unwrap();
        let (b, send) = retained.update(cx, |v, cx| {
            let send = hold(v);
            v.selected_file = Some(path.clone());
            v.refresh(false, cx);
            (v.completed_reads, send)
        });
        cx.run_until_parked();
        assert!(!send.is_canceled());
        old.update(cx, |_, w, _| w.remove_window()).unwrap();
        cx.run_until_parked();
        parent.update(cx, GitMasterApp::open_logs);
        let new = finish_open(&parent, cx);
        assert_ne!(old, new);
        cx.run_until_parked();
        std::fs::write(&path, "new").unwrap();
        let current = new.entity(cx).unwrap();
        current.update(cx, |v, cx| {
            v.selected_file = Some(path);
            v.refresh(false, cx)
        });
        cx.run_until_parked();
        let start = current.update(cx, |v, _| {
            assert_eq!(v.viewer.state.display_text(), "new");
            v.viewer.following = false;
            v.completed_reads
        });
        assert!(send.send(()).is_err(), "closed receiver must be cancelled");
        for n in 1..=2 {
            second(cx);
            assert_eq!(retained.read_with(cx, |v, _| v.completed_reads), b);
            assert_eq!(finish_open(&parent, cx), new);
            current.read_with(cx, |v, _| {
                assert_eq!(v.completed_reads, start + n);
                assert_eq!(v.viewer.state.display_text(), "new");
                assert!(!v.viewer.following && v.viewer.pending.is_none());
            });
        }
        new.update(cx, |_, w, _| w.remove_window()).unwrap();
    }

    #[gpui::test]
    fn paused_frames_survive_polling_reflow_and_reversed_scroll(cx: &mut TestAppContext) {
        use gpui::{ScrollDelta, ScrollEvent, point, px, size};
        let parent = cx.new(|_| GitMasterApp::new());
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("today");
        let body = (0..100)
            .map(|i| format!("{i} {}", "word ".repeat(85)))
            .collect::<Vec<_>>()
            .join("\n");
        std::fs::write(&path, &body).unwrap();
        let (logs, w) = cx.add_window_view(|window, cx| {
            let mut v = LogsWindow::new(
                window.window_handle().window_id(),
                parent.downgrade(),
                1,
                cx,
            );
            v.selected_file = Some(path.clone());
            v.start_polling(cx);
            v.viewer.following = false;
            v
        });
        w.simulate_resize(size(px(600.), px(650.)));
        w.run_until_parked();
        let center = logs.read_with(w, |v, _| v.scroll.viewport_bounds().center());
        let wheel = |y| ScrollEvent {
            position: center,
            delta: ScrollDelta::Pixels(point(px(0.), px(y))),
            ..Default::default()
        };
        w.simulate_event(wheel(-72.));
        w.run_until_parked();
        let first = logs.update(w, |v, _| hold(v));
        for n in 1..=2 {
            second(w);
            logs.read_with(w, |v, _| {
                assert_eq!((v.poll_ticks, v.completed_reads), (n, 1));
                assert!(!v.viewer.following && v.scroll.logical_scroll_top().item_ix < 5);
            });
        }
        let position = |v: &LogsWindow| {
            let top = v.scroll.logical_scroll_top();
            let h = v.scroll.bounds_for_item(top.item_ix).unwrap().size.height;
            assert!(h > px(0.));
            (top.item_ix, top.offset_in_item / h, h)
        };
        let initial = logs.read_with(w, |v, _| position(v));
        assert!(initial.1 > 0.);
        for width in [1100., 600., 850.] {
            let frame = logs.read_with(w, |v, _| v.frame_revision);
            w.simulate_resize(size(px(width), px(650.)));
            w.run_until_parked();
            logs.read_with(w, |v, _| {
                assert!(v.frame_revision > frame && !v.viewer.following);
                assert_eq!(v.completed_reads, 1);
                let current = position(v);
                assert_eq!(current.0, initial.0);
                assert!((current.1 - initial.1).abs() <= px(19.2) / current.2 + 0.03);
                if width == 1100. {
                    assert!(current.2 < initial.2);
                }
            });
        }
        let inputs = logs.read_with(w, |v, _| v.input_revision);
        for delta in [-12., 80., -12., 80.] {
            w.simulate_event(wheel(delta));
        }
        w.run_until_parked();
        let anchor = logs.read_with(w, |v, _| {
            assert_eq!(v.input_revision, inputs + 4);
            assert!(!v.viewer.following && v.pending_end_check.is_none());
            position(v)
        });
        std::fs::write(&path, "second").unwrap();
        first.send(()).unwrap();
        w.run_until_parked();
        for n in 2..=3 {
            if n == 3 {
                second(w);
            }
            logs.read_with(w, |v, _| {
                assert_eq!(v.completed_reads, n);
                assert_eq!(position(v), anchor);
                assert!(!v.viewer.following);
                assert_eq!(v.viewer.state.display_text(), body);
                assert_eq!(
                    v.viewer.pending.as_ref().map(|s| s.text.as_str()),
                    (n == 3).then_some("second")
                );
            });
        }
        std::fs::write(&path, &body).unwrap();
        logs.update(w, |v, cx| {
            v.viewer.resume();
            v.refresh(false, cx);
        });
        w.run_until_parked();
        w.simulate_accessibility_activation();
        for (scale, width, height) in [
            (1., 650., 500.),
            (1., 1100., 650.),
            (1.5, 650., 500.),
            (1.5, 1100., 650.),
            (1.75, 650., 500.),
            (1.75, 1100., 650.),
            (1.75, 750., 500.),
            (1.75, 1000., 700.),
            (2., 600., 450.),
            (2., 1100., 450.),
            (2., 750., 450.),
            (1.25, 649.6, 500.),
            (1.25, 1100., 649.6),
            (1.25, 750.4, 500.),
            (1.25, 1000., 700.),
        ] {
            w.simulate_scale_factor_change(scale);
            let frame = logs.read_with(w, |v, _| v.frame_revision);
            w.simulate_resize(size(px(width), px(height)));
            w.run_until_parked();
            logs.read_with(w, |v, _| {
                assert!(v.frame_revision > frame && v.viewer.following);
                assert_eq!(v.completed_reads, 4);
                let viewport = v.scroll.viewport_bounds();
                let tail = v.tail_bounds.get().expect("last row painted");
                assert!(
                    tail.bottom() > viewport.top() && tail.bottom() <= viewport.bottom() + px(0.5)
                );
            });
        }
        w.update(|w, _| w.remove_window());
    }

    #[gpui::test]
    fn rotation_first_frame_and_resume(cx: &mut TestAppContext) {
        use crate::log_viewer::State;
        for mode in ["rename", "truncate", "replace", "next-day"] {
            for paused in [false, true] {
                let dir = tempfile::tempdir().unwrap();
                let path = dir.path().join("operations-2030-12-31.log");
                let lines = (0..3000)
                    .map(|i| format!("OLD_{i}: {}\n", "中".repeat(50)))
                    .collect::<Vec<_>>();
                let old = lines.concat();
                std::fs::write(&path, &old).unwrap();
                let mut expected = String::new();
                for line in lines.iter().rev().take(2000) {
                    if expected.len() + line.len() > 256 * 1024 {
                        break;
                    }
                    expected.insert_str(0, line);
                }
                let parent = cx.new(|_| GitMasterApp::new());
                let (logs, window) = cx.add_window_view(|window, cx| {
                    LogsWindow::new(
                        window.window_handle().window_id(),
                        parent.downgrade(),
                        1,
                        cx,
                    )
                });
                window.simulate_accessibility_activation();
                let release = logs.update(window, |view, cx| {
                    let release = hold(view);
                    view.selected_file = Some(path.clone());
                    view.refresh(false, cx);
                    release
                });
                window.run_until_parked();
                assert_eq!(logs.read_with(window, |v, _| v.completed_reads), 0);
                let next = "NEW\nFINAL";
                let mut destination = path.clone();
                match mode {
                    "rename" => std::fs::rename(&path, dir.path().join("archive")).unwrap(),
                    "replace" => {
                        let incoming = dir.path().join("incoming");
                        std::fs::write(&incoming, next).unwrap();
                        std::fs::rename(incoming, &path).unwrap();
                    }
                    "next-day" => destination = dir.path().join("operations-2031-01-01.log"),
                    _ => {}
                }
                if mode != "replace" {
                    std::fs::write(&destination, next).unwrap();
                }
                release.send(()).unwrap();
                window.run_until_parked();
                logs.read_with(window, |view, _| {
                    let State::Ready(snapshot) = &view.viewer.state else {
                        panic!("no initial snapshot")
                    };
                    assert_eq!(view.completed_reads, 1);
                    assert!(snapshot.truncated && snapshot.rows.len() >= 1000);
                    assert_eq!(snapshot.text, expected.trim_end());
                });
                let toggle = window.debug_bounds("logs-follow").unwrap().center();
                if paused {
                    window.simulate_click(toggle, Default::default());
                }
                logs.update(window, |view, cx| {
                    view.selected_file = Some(destination.clone());
                    view.refresh(false, cx);
                });
                window.run_until_parked();
                logs.read_with(window, |view, _| {
                    assert_eq!(view.revision, 2);
                    assert_eq!(view.completed_reads, 2);
                    assert!(!view.reading && view.viewer.refresh_error.is_none());
                    assert_eq!(view.viewer.following, !paused);
                    assert_eq!(view.viewer.pending.is_some(), paused);
                    if paused {
                        let State::Ready(snapshot) = &view.viewer.state else {
                            panic!("lost paused tail")
                        };
                        assert_eq!(snapshot.path, path);
                        assert_eq!(snapshot.text, expected.trim_end());
                        assert!(snapshot.truncated);
                        assert_eq!(view.viewer.pending.as_ref().unwrap().text, next);
                    }
                });
                if paused {
                    window.simulate_click(toggle, Default::default());
                }
                window.run_until_parked();
                logs.read_with(window, |view, _| {
                    let State::Ready(snapshot) = &view.viewer.state else {
                        panic!("no replacement")
                    };
                    assert_eq!(snapshot.path, destination);
                    assert_eq!(snapshot.text, next);
                    assert!(
                        !snapshot.truncated
                            && view.viewer.pending.is_none()
                            && view.viewer.following
                    );
                    assert_eq!(view.completed_reads, 2);
                });
                window.update(|w, _| w.remove_window());
            }
        }
    }

    #[gpui::test]
    fn interrupted_log_frames(cx: &mut TestAppContext) {
        for unicode in [false, true] {
            let dir = tempfile::tempdir().unwrap();
            let path = dir.path().join("large.log");
            std::fs::write(&path, "before").unwrap();
            let parent = cx.new(|_| GitMasterApp::new());
            let (logs, window) = cx.add_window_view(|window, cx| {
                let mut view = LogsWindow::new(
                    window.window_handle().window_id(),
                    parent.downgrade(),
                    1,
                    cx,
                );
                view.selected_file = Some(path.clone());
                view
            });
            window.simulate_accessibility_activation();
            let read = |window: &mut gpui::VisualTestContext| {
                logs.update(window, |view, cx| view.refresh(false, cx));
                window.run_until_parked();
            };
            read(window);
            let before = logs.read_with(window, |view, _| view.revision);
            let (data, expected) = if unicode {
                let data = format!("{}END\n", "中".repeat(100_000));
                let bytes = &data.as_bytes()[data.len() - 256 * 1024..];
                let suffix = (0..3)
                    .find_map(|i| std::str::from_utf8(&bytes[i..]).ok())
                    .unwrap()
                    .trim_end()
                    .to_string();
                (data, suffix)
            } else {
                let rows = (0..3000).map(|i| format!("OLD_{i}")).collect::<Vec<_>>();
                (rows.join("\n") + "\n", rows[1000..].join("\n"))
            };
            std::fs::write(path, data).unwrap();
            read(window);
            for _ in 0..3 {
                let frame = logs.update(window, |v, cx| {
                    cx.notify();
                    v.frame_revision
                });
                window.run_until_parked();
                logs.read_with(window, |v, _| {
                    assert!(v.frame_revision > frame);
                    assert_eq!(v.completed_reads, before + 1);
                    assert!(v.viewer.refresh_error.is_none() && !v.reading);
                });
                let dump = window.update(|w, _| w.debug_a11y_tree_json().unwrap());
                let tree: serde_json::Value = serde_json::from_str(&dump).unwrap();
                let nodes = tree["nodes"].as_object().unwrap();
                let panel = nodes
                    .values()
                    .find(|n| n["aria"]["label"] == "操作日志")
                    .unwrap();
                assert_eq!(
                    panel["aria"][if cfg!(target_os = "linux") {
                        "description"
                    } else {
                        "value"
                    }]
                    .as_str(),
                    Some(expected.as_str())
                );
                assert!(nodes.values().any(|n| {
                    n["aria"]["role"] == "Status"
                        && n["aria"]["label"]
                            .as_str()
                            .is_some_and(|s| s.contains("已显示有界尾部"))
                }));
            }
            window.update(|w, _| w.remove_window());
        }
    }

    fn click_log_button(window: &mut gpui::VisualTestContext, id: &'static str) {
        let center = window.debug_bounds(id).unwrap().center();
        window.simulate_click(center, Default::default());
        window.run_until_parked();
    }

    #[gpui::test]
    fn paused_queued_errors_preserve_anchor_until_resume(cx: &mut TestAppContext) {
        use gpui::{ScrollDelta, ScrollEvent, point, px, size};
        let parent = cx.new(|_| GitMasterApp::new());
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("today");
        let body = (0..100)
            .map(|i| format!("original {i}"))
            .collect::<Vec<_>>()
            .join("\n");
        std::fs::write(&path, &body).unwrap();
        let (logs, w) = cx.add_window_view(|window, cx| {
            let mut v = LogsWindow::new(
                window.window_handle().window_id(),
                parent.downgrade(),
                1,
                cx,
            );
            v.selected_file = Some(path.clone());
            v.start_polling(cx);
            v
        });
        w.simulate_resize(size(px(800.), px(650.)));
        w.run_until_parked();
        let center = logs.read_with(w, |v, _| v.scroll.viewport_bounds().center());
        w.simulate_event(ScrollEvent {
            position: center,
            delta: ScrollDelta::Pixels(point(px(0.), px(180.))),
            ..Default::default()
        });
        w.run_until_parked();
        let anchor = |v: &LogsWindow| {
            assert!(!v.viewer.following);
            assert_eq!(v.viewer.state.display_text(), body);
            let top = v.scroll.logical_scroll_top();
            assert!(top.item_ix > 0);
            (
                top.item_ix,
                top.offset_in_item,
                v.scroll.bounds_for_item(top.item_ix).unwrap(),
                v.rows[top.item_ix].clone(),
            )
        };
        let (b, original, auto) = logs.update(w, |v, _| (v.completed_reads, anchor(v), hold(v)));
        std::fs::remove_file(&path).unwrap();
        std::fs::create_dir(&path).unwrap();
        second(w);
        let manual = logs.update(w, |v, _| {
            assert!(v.reading && !v.reading_manually && !v.manual_requested);
            assert_eq!(v.completed_reads, b);
            hold(v)
        });
        click_log_button(w, "logs-refresh");
        logs.read_with(w, |v, _| {
            assert!(v.reading && !v.reading_manually && v.manual_requested);
            assert_eq!(anchor(v), original);
        });
        let recovery = "recovered first\nrecovered last";
        for (release, n, kind) in [(auto, b + 1, "自动读取 "), (manual, b + 2, "手动刷新 ")]
        {
            if n == b + 2 {
                // A later successful read must not mask either captured error.
                std::fs::remove_dir(&path).unwrap();
                std::fs::write(&path, recovery).unwrap();
            }
            release.send(()).unwrap();
            w.run_until_parked();
            logs.read_with(w, |v, _| {
                assert_eq!((v.completed_reads, v.revision), (n, b + 2));
                assert_eq!(v.reading, n == b + 1);
                assert!(!v.manual_requested && v.reading_manually && v.delivery.is_none());
                let stamp = v.last_refresh.as_ref().unwrap();
                assert!(stamp.starts_with(kind) && stamp.ends_with(&format!("第 {n} 次")));
                assert!(
                    v.viewer
                        .refresh_error
                        .as_ref()
                        .unwrap()
                        .contains("Cannot read")
                );
                assert!(v.viewer.pending.is_none());
                assert_eq!(anchor(v), original);
            });
        }
        second(w);
        logs.read_with(w, |v, _| {
            assert_eq!((v.completed_reads, v.revision), (b + 3, b + 3));
            assert!(v.last_refresh.as_ref().unwrap().starts_with("自动读取 "));
            assert!(v.viewer.refresh_error.is_none());
            assert_eq!(v.viewer.pending.as_ref().unwrap().text, recovery);
            assert_eq!(anchor(v), original);
        });
        click_log_button(w, "logs-follow");
        logs.read_with(w, |v, _| {
            assert_eq!((v.completed_reads, v.revision), (b + 3, b + 3));
            assert!(v.viewer.following && v.viewer.pending.is_none());
            assert_eq!(v.viewer.state.display_text(), recovery);
        });
    }

    #[gpui::test]
    fn paused_manual_error_cannot_be_replaced_by_auto(cx: &mut TestAppContext) {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("test.log");
        let parent = cx.new(|_| GitMasterApp::new());
        let (logs, window) = cx.add_window_view(|window, cx| {
            let mut v = LogsWindow::new(
                window.window_handle().window_id(),
                parent.downgrade(),
                1,
                cx,
            );
            v.selected_file = Some(path.clone());
            v
        });
        window.simulate_accessibility_activation();
        let auto = |window: &mut gpui::VisualTestContext| {
            logs.update(window, |v, cx| v.refresh(false, cx));
            window.run_until_parked();
        };
        std::fs::write(&path, "first").unwrap();
        auto(window);
        click_log_button(window, "logs-follow");
        std::fs::remove_file(&path).unwrap();
        std::fs::create_dir(&path).unwrap();
        for (n, kind) in [(2, "自动读取"), (3, "手动刷新"), (4, "自动读取")] {
            if n == 3 {
                click_log_button(window, "logs-refresh");
            } else {
                auto(window);
            }
            logs.read_with(window, |view, _| {
                assert_eq!(view.completed_reads, n);
                assert!(view.last_refresh.as_ref().unwrap().starts_with(kind));
                assert!(
                    view.viewer
                        .refresh_error
                        .as_ref()
                        .unwrap()
                        .contains("Cannot read")
                );
                assert!(!view.viewer.following && view.viewer.pending.is_none());
                assert_eq!(view.viewer.state.display_text(), "first");
            });
            let frame = window.update(|w, _| w.debug_a11y_tree_json().unwrap());
            assert!(frame.contains("Cannot read") && frame.contains(&format!("第 {n} 次")));
        }
        std::fs::remove_dir(&path).unwrap();
        std::fs::write(&path, "recovered").unwrap();
        auto(window);
        logs.read_with(window, |view, _| {
            assert_eq!(view.completed_reads, 5);
            assert!(view.viewer.refresh_error.is_none());
            assert_eq!(view.viewer.state.display_text(), "first");
            assert_eq!(view.viewer.pending.as_ref().unwrap().text, "recovered");
        });
        click_log_button(window, "logs-follow");
        logs.read_with(window, |view, _| {
            assert!(view.viewer.following && view.viewer.pending.is_none());
            assert_eq!(view.viewer.state.display_text(), "recovered");
        });
    }
}
