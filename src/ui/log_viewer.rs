use super::focus_visibility::KeyboardFocusStyle;
use gpui::prelude::FluentBuilder;
use gpui::*;

use super::theme;
use crate::log_viewer::{LogViewerHost, State, Viewer};

mod lifecycle;
pub(crate) use lifecycle::LogsWindowState;

pub struct LogsWindow {
    viewer: Viewer,
    selected_row: Option<usize>,
    file_notice: Option<String>,
    buffer_banner_dismissed: bool,
    selected_file: Option<std::path::PathBuf>,
    scroll: ListState,
    rows: std::sync::Arc<[String]>,
    tail_bounds: super::log_geometry::RowBounds,
    input_revision: u64,
    frame_revision: u64,
    pending_end_check: Option<u64>,
    window_size: Option<Size<Pixels>>,
    reading: bool,
    reading_manually: bool,
    manual_requested: bool,
    last_refresh: Option<String>,
    #[cfg(test)]
    completed_reads: u64,
    #[cfg(test)]
    poll_ticks: u64,
    #[cfg(test)]
    delivery: Option<futures_channel::oneshot::Receiver<()>>,
    close_subscription: Option<Subscription>,
    file_prompt_task: Option<Task<()>>,
    poll_task: Option<Task<()>>,
    revision: u64,
    task: Option<Task<()>>,
}

impl LogsWindow {
    fn preserve_wrapped_anchor(&self, previous_width: Pixels, window: &mut Window, cx: &mut App) {
        let top = self.scroll.logical_scroll_top();
        let Some(bounds) = self
            .scroll
            .bounds_for_item(top.item_ix)
            .filter(|bounds| bounds.size.height > px(0.0))
        else {
            return;
        };
        let Some(row) = self.rows.get(top.item_ix) else {
            return;
        };
        // GPUI invalidates widths but retains a pixel offset. Preserve the
        // fraction of the wrapped row, otherwise widening can skip it.
        let fraction = (top.offset_in_item / bounds.size.height).clamp(0.0, 1.0);
        let width = (self.scroll.viewport_bounds().size.width + window.viewport_size().width
            - previous_width)
            .max(px(1.0));
        let height = log_row(row.clone())
            .into_any_element()
            .layout_as_root(
                size(AvailableSpace::Definite(width), AvailableSpace::MinContent),
                window,
                cx,
            )
            .height;
        self.scroll.scroll_to(ListOffset {
            item_ix: top.item_ix,
            offset_in_item: height * fraction,
        });
    }

    fn refresh(&mut self, manual: bool, cx: &mut Context<'_, Self>) {
        if self.reading {
            self.manual_requested |= manual;
            if manual {
                cx.notify();
            }
            return;
        }
        self.reading = true;
        self.reading_manually = manual;
        cx.notify();
        self.revision += 1;
        let revision = self.revision;

        #[cfg(test)]
        let delivery = self.delivery.take();
        let selected = self.selected_file.clone();
        self.task = Some(cx.spawn(async move |entity, cx| {
            let result = cx
                .background_executor()
                .spawn(async move {
                    if selected.is_none() {
                        LogViewerHost::load()
                    } else {
                        LogViewerHost::load_file(selected)
                    }
                })
                .await;
            // Tests can hold a real filesystem result before foreground delivery.
            #[cfg(test)]
            if let Some(delivery) = delivery {
                delivery.await.unwrap();
            }
            entity
                .update(cx, |this, cx| {
                    if this.revision != revision {
                        return;
                    }
                    this.reading = false;
                    this.last_refresh = Some(format!(
                        "{} {} · 第 {revision} 次",
                        if manual {
                            "手动刷新"
                        } else {
                            "自动读取"
                        },
                        chrono::Local::now().format("%H:%M:%S%.3f")
                    ));
                    #[cfg(test)]
                    {
                        this.completed_reads += 1;
                    }
                    if let (State::Ready(current), Ok(next)) = (&this.viewer.state, &result) {
                        if current.path != next.path {
                            this.file_notice = Some(if this.selected_file.is_none() {
                                "日期切换，已读取当前日志文件".into()
                            } else {
                                "已切换日志文件".into()
                            });
                        }
                    }
                    let previous = this.viewer.pending.clone();
                    this.viewer.accept(result);
                    if this.viewer.pending != previous {
                        this.buffer_banner_dismissed = false;
                    }
                    cx.notify();
                    if std::mem::take(&mut this.manual_requested) {
                        this.refresh(true, cx);
                    }
                })
                .ok();
        }));
    }

    fn choose_log_file(&mut self, cx: &mut Context<Self>) {
        if self.reading {
            return;
        }
        let receiver = cx.prompt_for_paths(PathPromptOptions {
            files: true,
            directories: false,
            multiple: false,
            prompt: Some("选择日志文件".into()),
        });
        self.file_prompt_task = Some(cx.spawn(async move |entity, cx| {
            if let Ok(Ok(Some(paths))) = receiver.await {
                if let Some(path) = paths.into_iter().next() {
                    entity
                        .update(cx, |this, cx| {
                            this.selected_file = Some(path);
                            this.viewer.resume();
                            this.refresh(true, cx);
                        })
                        .ok();
                }
            }
        }));
    }
    fn render_logs(&self, scale: f32, cx: &mut Context<'_, Self>) -> AnyElement {
        let state = &self.viewer.state;
        let refresh = if self.manual_requested {
            "手动刷新已排队"
        } else if self.reading {
            if self.reading_manually {
                "正在手动刷新"
            } else {
                "正在自动读取"
            }
        } else {
            self.last_refresh.as_deref().unwrap_or("等待刷新")
        };
        let copy = matches!(state, State::Ready(snapshot) if !snapshot.text.is_empty());
        let file = match state {
            State::Ready(s) => s
                .path
                .file_name()
                .unwrap_or(s.path.as_os_str())
                .to_string_lossy()
                .into_owned(),
            _ => "选择日志文件".into(),
        };
        let mut toolbar = div()
            .flex()
            .items_center()
            .flex_wrap()
            .gap(px(12.0))
            .flex_shrink_0()
            .child(div().text_size(px(18.0)).child("日志文件"))
            .child(
                div()
                    .id("logs-select")
                    .accessibility_id("logs-select")
                    .role(Role::Button)
                    .aria_label(file.clone())
                    .aria_description(match state {
                        State::Ready(snapshot) => snapshot.path.display().to_string(),
                        _ => String::new(),
                    })
                    .flex_1()
                    .min_w(px(280.0))
                    .px(px(12.0))
                    .py(px(9.0))
                    .border_1()
                    .border_color(rgb(theme::palette().border))
                    .rounded(px(4.0))
                    .flex()
                    .items_center()
                    .gap(px(12.0))
                    .child(super::icons::icon("file", 20.0))
                    .child(
                        div()
                            .flex_1()
                            .min_w_0()
                            .overflow_hidden()
                            .whitespace_nowrap()
                            .text_ellipsis()
                            .text_size(px(17.0))
                            .child(file),
                    )
                    .child(super::icons::icon("chevron-down", 18.0))
                    .focusable()
                    .tab_stop(true)
                    .cursor_pointer()
                    .on_click(cx.listener(|this, _, _, cx| this.choose_log_file(cx)))
                    .into_any_element(),
            );
        for (id, label, enabled) in [
            (
                "logs-follow",
                if self.viewer.following {
                    "暂停跟随"
                } else {
                    "继续跟随"
                },
                true,
            ),
            ("logs-today", "今日日志", !self.reading),
            ("logs-refresh", "刷新", true),
            ("logs-copy", "复制当前显示", copy),
        ] {
            let button = div()
                .flex_shrink_0()
                .px(px(12.0))
                .py(px(7.0))
                .rounded(px(3.0))
                .bg(rgb(theme::palette().bg_overlay))
                .text_sm()
                .text_color(rgb(if enabled {
                    theme::palette().text_primary
                } else {
                    theme::palette().text_muted
                }))
                .cursor(if enabled {
                    CursorStyle::PointingHand
                } else {
                    CursorStyle::Arrow
                })
                .child(label);
            if !enabled {
                toolbar =
                    toolbar.child(super::semantics::disabled(id, label, "当前不可用", button));
                continue;
            }
            toolbar = toolbar.child(
                button
                    .debug_selector(|| id.to_owned())
                    .id(id)
                    .accessibility_id(id)
                    .role(Role::Button)
                    .aria_label(label)
                    .focusable()
                    .tab_stop(true)
                    .focus(|s| s.border_1().border_color(rgb(theme::palette().accent)))
                    .on_click(cx.listener(move |this, _, window, cx| match id {
                        "logs-follow" => {
                            this.input_revision += 1;
                            this.pending_end_check = None;
                            if this.viewer.following {
                                this.viewer.following = false;
                            } else {
                                this.viewer.resume();
                            }
                            cx.notify();
                        }
                        "logs-today" if !this.reading => {
                            this.selected_file = None;
                            this.viewer.resume();
                            this.refresh(true, cx);
                        }
                        "logs-directory" => {
                            cx.background_executor()
                                .spawn(async {
                                    if let Some(path) = crate::operation_log::log_path().parent() {
                                        let _ = crate::desktop_actions::open(path, false);
                                    }
                                })
                                .detach();
                        }
                        "logs-refresh" => this.refresh(true, cx),
                        "logs-close" => window.remove_window(),
                        _ => {
                            if let State::Ready(snapshot) = &this.viewer.state {
                                if !snapshot.text.is_empty() {
                                    cx.write_to_clipboard(ClipboardItem::new_string(
                                        snapshot.text.clone(),
                                    ));
                                }
                            }
                        }
                    }))
                    .into_any_element(),
            );
        }
        let (notice, color) = match state {
            State::Loading => (None, theme::palette().text_subtle),
            State::Failed(_) => (None, theme::palette().red),
            State::Ready(snapshot) => (
                snapshot
                    .truncated
                    .then_some("已显示有界尾部：最近 2000 行 / 256 KiB · 完整文件保留在磁盘"),
                theme::palette().text_subtle,
            ),
        };
        let rows = self.rows.clone();
        let tail_bounds = self.tail_bounds.clone();
        let owner = cx.entity().downgrade();
        let selected = self.selected_row;
        let content = list(self.scroll.clone(), move |index, _, _| {
            let text = rows[index].clone();
            let copied = text.clone();
            let row_owner = owner.clone();
            let row = div()
                .id(ElementId::Name(format!("log-line-select-{index}").into()))
                .role(Role::ListBoxOption)
                .aria_label(text.to_string())
                .aria_position_in_set(index + 1)
                .aria_size_of_set(rows.len())
                .aria_description(if index + 1 == rows.len() {
                    "日志末尾"
                } else {
                    ""
                })
                .accessibility_id(format!("logs-row-{index}"))
                .aria_selected(selected == Some(index))
                .relative()
                .bg(rgb(if selected == Some(index) {
                    theme::palette().accent_soft
                } else {
                    theme::palette().bg_base
                }))
                .child(log_row(text))
                .on_click(move |_, _, cx| {
                    row_owner
                        .update(cx, |this, cx| {
                            this.selected_row = Some(index);
                            cx.notify();
                        })
                        .ok();
                })
                .children((selected == Some(index)).then(|| {
                    div()
                        .id(ElementId::Name(format!("log-line-copy-{index}").into()))
                        .role(Role::Button)
                        .aria_label("复制本行")
                        .absolute()
                        .right(px(4.0))
                        .top_0()
                        .px(px(5.0))
                        .cursor_pointer()
                        .child(super::icons::icon("copy", 18.0))
                        .on_click(move |_, _, cx| {
                            cx.write_to_clipboard(ClipboardItem::new_string(copied.clone()));
                            cx.stop_propagation();
                        })
                }));
            let measured = if index + 1 == rows.len() {
                tail_bounds.clone()
            } else {
                Default::default()
            };
            super::log_geometry::list_bounds(row, measured, scale).into_any_element()
        })
        .size_full();
        div()
            .flex()
            .flex_col()
            .flex_1()
            .min_w(px(0.0))
            .min_h(px(0.0))
            .p(px(16.0))
            .gap(px(12.0))
            .child(toolbar)
            .child(
                div()
                    .text_size(px(15.0))
                    .text_color(rgb(theme::palette().text_subtle))
                    .child(format!(
                        "当前显示 {} 行 · 最多保留最近 2000 行 / 256 KiB · 完整文件保留在磁盘",
                        match state {
                            State::Ready(s) => s.text.lines().count(),
                            _ => 0,
                        }
                    )),
            )
            .child({
                let buffered = !self.viewer.following
                    && self.viewer.pending.is_some()
                    && !self.buffer_banner_dismissed;
                let text = if let (State::Ready(current), Some(pending)) =
                    (state, self.viewer.pending.as_ref())
                {
                    pending
                        .text
                        .strip_prefix(&current.text)
                        .map(|tail| format!("有 {} 行新日志 · 继续跟随最新", tail.lines().count()))
                        .unwrap_or_else(|| "日志尾部已更新 · 继续跟随最新".into())
                } else if self.viewer.following {
                    self.file_notice
                        .clone()
                        .unwrap_or_else(|| "正在跟随最新日志".into())
                } else {
                    "跟随已暂停 · 新日志将继续缓冲".into()
                };
                div()
                    .id("logs-buffered-banner")
                    .role(Role::Button)
                    .aria_label(text.clone())
                    .accessibility_id("logs-buffered-banner")
                    .h(px(48.0))
                    .flex_shrink_0()
                    .flex()
                    .items_center()
                    .gap(px(12.0))
                    .px(px(12.0))
                    .border_1()
                    .border_color(rgb(if buffered {
                        theme::palette().yellow
                    } else {
                        theme::palette().border
                    }))
                    .bg(rgb(theme::palette().bg_elevated))
                    .text_size(px(16.0))
                    .text_color(rgb(if buffered {
                        theme::palette().yellow
                    } else {
                        theme::palette().text_subtle
                    }))
                    .child(super::icons::icon(
                        if self.viewer.following {
                            "player-play"
                        } else {
                            "player-pause"
                        },
                        20.0,
                    ))
                    .child(
                        div()
                            .flex_1()
                            .min_w_0()
                            .child(if self.buffer_banner_dismissed {
                                "跟随已暂停 · 新日志已缓冲".to_owned()
                            } else {
                                text
                            }),
                    )
                    .child(
                        div()
                            .id("logs-banner-dismiss")
                            .cursor_pointer()
                            .child(super::icons::icon("x", 18.0))
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.buffer_banner_dismissed = true;
                                cx.stop_propagation();
                                cx.notify();
                            }))
                            .into_any_element(),
                    )
                    .focusable()
                    .tab_stop(true)
                    .cursor_pointer()
                    .on_click(cx.listener(|this, _, _, cx| {
                        this.viewer.resume();
                        cx.notify();
                    }))
                    .into_any_element()
            })
            .child(
                div()
                    .h(px(20.0))
                    .id("logs-status")
                    .role(Role::Status)
                    .accessibility_id("logs-status")
                    .aria_description(refresh.to_owned())
                    .aria_label(self.viewer.refresh_error.clone().unwrap_or_else(|| {
                        if self.viewer.following {
                            "正在跟随最新日志".into()
                        } else {
                            "跟随已暂停".into()
                        }
                    }))
                    .flex_shrink_0()
                    .text_xs()
                    .text_ellipsis()
                    .text_color(rgb(if self.viewer.refresh_error.is_some() {
                        theme::palette().red
                    } else if self.viewer.following {
                        theme::palette().green
                    } else {
                        theme::palette().yellow
                    }))
                    .child(format!(
                        "{refresh} · {}",
                        if let Some(error) = &self.viewer.refresh_error {
                            format!(
                                "读取失败，正在自动重试 · {} · {error}",
                                if self.viewer.following {
                                    "正在跟随最新日志"
                                } else {
                                    "已暂停跟随"
                                }
                            )
                        } else if self.viewer.following {
                            "每秒自动读取 · 正在跟随最新日志".into()
                        } else if self.viewer.pending.is_some() {
                            "每秒自动读取 · 已暂停跟随 · 有新日志缓冲，点击继续跟随查看".into()
                        } else {
                            String::from("每秒自动读取 · 已暂停跟随")
                        }
                    ))
                    .into_any_element(),
            )
            .children(notice.map(|message| {
                div()
                    .id("logs-truncated")
                    .aria_label(message)
                    .role(Role::Status)
                    .accessibility_id("logs-truncated")
                    .text_xs()
                    .text_color(rgb(theme::palette().yellow))
                    .child(message)
            }))
            .child(
                div()
                    .id("logs-content")
                    .accessibility_id("logs-content")
                    .role(Role::Group)
                    .aria_label("操作日志")
                    // AT-SPI only exposes Text for nodes with text ranges.
                    // Keep the full bounded snapshot available beyond the virtual rows.
                    .when(cfg!(target_os = "linux"), |panel| {
                        panel.aria_description(state.display_text().to_owned())
                    })
                    .when(!cfg!(target_os = "linux"), |panel| {
                        panel.aria_value(state.display_text().to_owned())
                    })
                    .flex_1()
                    .min_h(px(0.0))
                    .overflow_hidden()
                    .on_scroll(cx.listener(|this, event: &ScrollEvent, _, cx| {
                        this.input_revision += 1;
                        let delta = event.delta.pixel_delta(px(16.0)).y;
                        if delta > px(0.0) {
                            this.pending_end_check = None;
                            this.viewer.following = false;
                            cx.notify();
                        } else if delta < px(0.0) {
                            // Validate the actual final row after this input is painted.
                            this.pending_end_check = Some(this.input_revision);
                            cx.notify();
                        }
                    }))
                    .flex()
                    .flex_col()
                    .p(px(14.0))
                    .rounded(px(3.0))
                    .border_1()
                    .border_color(rgb(theme::palette().border))
                    .bg(rgb(theme::palette().bg_base))
                    .text_color(rgb(color))
                    .child(super::log_geometry::list_bounds(
                        div()
                            .id("logs-viewport")
                            .role(Role::ListBox)
                            .aria_label("日志行")
                            .accessibility_id("logs-viewport")
                            .aria_description(if self.viewer.pending.is_some() {
                                "有待显示的更新"
                            } else if self.viewer.following {
                                "跟随中"
                            } else {
                                "已暂停"
                            })
                            .size_full()
                            .child(content),
                        Default::default(),
                        scale,
                    ))
                    .into_any_element(),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .h(px(40.0))
                    .border_t_1()
                    .border_color(rgb(theme::palette().border))
                    .child(
                        div()
                            .flex_1()
                            .text_size(px(15.0))
                            .child(if self.viewer.following {
                                "自动刷新每 1 秒 · 正在跟随最新日志"
                            } else {
                                "自动刷新每 1 秒 · 已暂停跟随，仍在缓冲新日志"
                            }),
                    )
                    .child(
                        div()
                            .id("logs-bottom")
                            .accessibility_id("logs-bottom")
                            .role(Role::Button)
                            .aria_label("回到底部")
                            .px(px(12.0))
                            .focusable()
                            .tab_stop(true)
                            .cursor_pointer()
                            .child("滚动到底部 / 继续跟随")
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.viewer.resume();
                                cx.notify();
                            }))
                            .into_any_element(),
                    )
                    .child(
                        div()
                            .id("logs-directory")
                            .accessibility_id("logs-directory")
                            .role(Role::Button)
                            .aria_label("打开日志目录")
                            .focusable()
                            .tab_stop(true)
                            .keyboard_focus(|s| {
                                s.border_1().border_color(rgb(theme::palette().accent))
                            })
                            .active(|s| s.bg(rgb(theme::palette().bg_overlay)))
                            .cursor_pointer()
                            .text_color(rgb(theme::palette().accent))
                            .child("打开日志目录")
                            .on_click(|_, _, cx| {
                                cx.background_executor()
                                    .spawn(async {
                                        if let Some(path) =
                                            crate::operation_log::log_path().parent()
                                        {
                                            let _ = crate::desktop_actions::open(path, false);
                                        }
                                    })
                                    .detach();
                            })
                            .into_any_element(),
                    ),
            )
            .into_any_element()
            .into_any_element()
    }
}

impl Render for LogsWindow {
    fn render(&mut self, window: &mut Window, cx: &mut Context<'_, Self>) -> impl IntoElement {
        let rows = match &self.viewer.state {
            State::Ready(snapshot) if !snapshot.text.is_empty() => snapshot.rows.clone(),
            state if self.rows.len() == 1 && self.rows[0] == state.display_text() => {
                self.rows.clone()
            }
            state => vec![state.display_text().to_owned()].into(),
        };
        if !std::sync::Arc::ptr_eq(&rows, &self.rows) {
            self.input_revision += 1;
            self.pending_end_check = None;
            self.scroll.reset(rows.len());
            self.rows = rows;
        } else if !self.viewer.following {
            if let Some(previous) = self
                .window_size
                .filter(|previous| previous.width != window.viewport_size().width)
            {
                self.preserve_wrapped_anchor(previous.width, window, cx);
            }
        }
        let window_size = window.viewport_size();
        if self
            .window_size
            .is_some_and(|previous| previous != window_size)
        {
            self.input_revision += 1;
            self.pending_end_check = None;
        }
        self.window_size = Some(window_size);
        if self.viewer.following {
            self.scroll.scroll_to(ListOffset {
                item_ix: self.rows.len(),
                offset_in_item: px(0.0),
            });
        }
        let panel = div()
            .id("logs-window")
            .role(Role::Group)
            .aria_label("操作日志窗口")
            .accessibility_id("logs-window")
            .on_key_down(|event: &KeyDownEvent, window, cx| {
                if event.keystroke.key == "tab" {
                    if event.keystroke.modifiers.shift {
                        window.focus_prev(cx);
                    } else {
                        window.focus_next(cx);
                    }
                    cx.stop_propagation();
                }
            })
            .size_full()
            .flex()
            .flex_col()
            .bg(rgb(theme::palette().bg_surface))
            .text_color(rgb(theme::palette().text_primary))
            .font_family("Segoe UI")
            .child(
                div()
                    .flex()
                    .items_center()
                    .h(px(48.0))
                    .px(px(20.0))
                    .gap(px(14.0))
                    .border_b_1()
                    .border_color(rgb(theme::palette().border))
                    .child(super::icons::icon("git-branch", 24.0))
                    .child(
                        div()
                            .flex_1()
                            .h_full()
                            .flex()
                            .items_center()
                            .window_control_area(WindowControlArea::Drag)
                            .text_size(px(21.0))
                            .child("Git Master · 操作日志"),
                    )
                    .children(
                        [
                            (theme::ThemeMode::Light, "浅色"),
                            (theme::ThemeMode::Dark, "深色"),
                        ]
                        .into_iter()
                        .map(|(mode, label)| {
                            let id = format!("logs-theme-{}", mode.name());
                            div()
                                .id(ElementId::Name(id.clone().into()))
                                .role(Role::Button)
                                .aria_label(label)
                                .accessibility_id(id.clone())
                                .aria_toggled(if theme::mode() == mode {
                                    Toggled::True
                                } else {
                                    Toggled::False
                                })
                                .p(px(8.0))
                                .focusable()
                                .tab_stop(true)
                                .keyboard_focus(|s| {
                                    s.border_1().border_color(rgb(theme::palette().accent))
                                })
                                .active(|s| s.bg(rgb(theme::palette().bg_overlay)))
                                .cursor_pointer()
                                .border_b_2()
                                .border_color(rgb(if theme::mode() == mode {
                                    theme::palette().accent
                                } else {
                                    theme::palette().bg_surface
                                }))
                                .child(label)
                                .on_click(cx.listener(move |_, _, _, cx| {
                                    theme::set_mode(mode);
                                    let _ = crate::preferences::save_current();
                                    cx.refresh_windows();
                                }))
                                .into_any_element()
                        }),
                    )
                    .children(
                        [
                            ("logs-minimize", "minus", WindowControlArea::Min),
                            ("logs-maximize", "square", WindowControlArea::Max),
                        ]
                        .into_iter()
                        .map(|(id, symbol, area)| {
                            div()
                                .id(id)
                                .w(px(44.0))
                                .h_full()
                                .flex()
                                .items_center()
                                .justify_center()
                                .hover(|s| s.bg(rgb(theme::palette().bg_overlay)))
                                .child(super::icons::icon(symbol, 20.0))
                                .window_control_area(area)
                        }),
                    )
                    .child(
                        div()
                            .id("logs-close")
                            .accessibility_id("logs-close")
                            .role(Role::Button)
                            .aria_label("关闭日志窗口")
                            .w(px(44.0))
                            .h_full()
                            .flex()
                            .items_center()
                            .justify_center()
                            .hover(|s| s.bg(rgb(theme::palette().red)))
                            .child(super::icons::icon("x", 22.0))
                            .on_click(|_, window, _| window.remove_window())
                            .into_any_element(),
                    ),
            )
            .child(self.render_logs(window.scale_factor(), cx));
        self.frame_revision += 1;
        let frame_revision = self.frame_revision;
        let input_revision = self.input_revision;
        self.tail_bounds.set(None);
        let entity = cx.entity();
        let panel = super::focus_visibility::track_input(panel).into_any_element();
        super::log_geometry::after_paint(panel, move |cx| {
            entity.update(cx, |this, cx| {
                if this.close_subscription.is_none() || this.frame_revision != frame_revision {
                    return;
                }
                if this.pending_end_check == Some(input_revision)
                    && this.input_revision == input_revision
                {
                    this.pending_end_check = None;
                    let viewport = this.scroll.viewport_bounds();
                    if this.tail_bounds.get().is_some_and(|tail| {
                        tail.bottom() >= viewport.top() + px(26.0)
                            && tail.bottom() <= viewport.bottom() + px(2.0)
                    }) {
                        this.viewer.resume();
                        cx.notify();
                    }
                }
            });
        })
        .into_any_element()
    }
}

fn log_row(text: String) -> Div {
    let mut highlights = Vec::new();
    if let Some((timestamp, _)) = text.split_once(' ')
        && chrono::DateTime::parse_from_rfc3339(timestamp).is_ok()
    {
        highlights.push((
            0..timestamp.len(),
            HighlightStyle {
                color: Some(rgb(theme::palette().accent).into()),
                ..Default::default()
            },
        ));
    }
    let error = text.contains("success=false")
        || text.contains("fatal:")
        || text.contains("ERROR")
        || text.contains("exit=exit code: 128");
    div()
        .text_color(rgb(if error {
            theme::palette().red
        } else {
            theme::palette().text_primary
        }))
        .min_h(px(26.0))
        .flex_shrink_0()
        .font_family(if cfg!(windows) {
            "Consolas"
        } else if cfg!(target_os = "macos") {
            "Menlo"
        } else {
            "monospace"
        })
        .text_size(px(16.0))
        .line_height(px(26.0))
        .child(StyledText::new(text).with_highlights(highlights))
}
