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
        #[cfg(feature = "test-rpc")]
        let provider = self.logs_tree_provider.clone();
        #[cfg(feature = "test-rpc")]
        if let Ok(mut tree) = provider.lock() {
            *tree = None;
        }
        let options =
            crate::ui::window_options("Git Master · 操作日志", size(px(1440.0), px(1024.0)), cx);
        let opening = cx.open_window(options, move |window, cx| {
            cx.new(|cx| {
                LogsWindow::new(
                    window.window_handle().window_id(),
                    parent,
                    generation,
                    #[cfg(feature = "test-rpc")]
                    provider,
                    cx,
                )
            })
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
        #[cfg(feature = "test-rpc")] provider: crate::test_rpc::server::ViewTreeProvider,
        cx: &mut Context<Self>,
    ) -> Self {
        #[cfg(feature = "test-rpc")]
        let publication_owner = (parent.clone(), generation);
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
                    #[cfg(feature = "test-rpc")]
                    if let Ok(mut tree) = app.logs_tree_provider.lock() {
                        *tree = None;
                    }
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
            manual_requested: false,
            completed_reads: 0,
            close_subscription: Some(close_subscription),
            file_prompt_task: None,
            poll_task: None,
            #[cfg(feature = "test-rpc")]
            poll_ticks: 0,
            #[cfg(feature = "test-rpc")]
            active_read_manual: false,
            revision: 0,
            task: None,
            #[cfg(feature = "test-rpc")]
            bounds_registry: Default::default(),
            #[cfg(feature = "test-rpc")]
            tree_provider: provider,
            #[cfg(feature = "test-rpc")]
            view_revision: 0,
            #[cfg(feature = "test-rpc")]
            publication_owner,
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
                        #[cfg(feature = "test-rpc")]
                        {
                            this.poll_ticks += 1;
                            cx.notify();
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
}
