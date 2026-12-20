use super::log_geometry::{Observed, RowBounds, row_bounds};
use crate::app_state::GitMasterApp;
use gpui::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum WorkspaceOrigin {
    Top,
    Empty,
    Failure,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum PopupKind {
    Workspace,
    Remote,
    RemotePicker,
    Reference,
}
impl PopupKind {
    pub const ALL: [Self; 4] = [
        Self::Workspace,
        Self::Remote,
        Self::RemotePicker,
        Self::Reference,
    ];
    fn is_open(self, app: &GitMasterApp) -> bool {
        match self {
            Self::Workspace => app.workspace_origin.is_some(),
            Self::Remote => app.remote_menu.is_some(),
            Self::RemotePicker => app.remote_picker_open,
            Self::Reference => app.overview_ref_picker,
        }
    }
    fn close(self, app: &mut GitMasterApp) {
        match self {
            Self::Workspace => app.workspace_origin = None,
            Self::Remote => app.remote_menu = None,
            Self::RemotePicker => app.remote_picker_open = false,
            Self::Reference => app.overview_ref_picker = false,
        }
    }
}
pub struct PopupBoundary {
    bounds: RowBounds,
    kind: PopupKind,
    pub focus: FocusHandle,
}
impl PopupBoundary {
    pub fn new(app: &GitMasterApp, kind: PopupKind) -> Self {
        Self {
            bounds: Default::default(),
            kind,
            focus: app.popup_focus[&kind].clone(),
        }
    }
    pub(super) fn observe(&self, menu: impl IntoElement) -> Observed {
        row_bounds(menu, self.bounds.clone())
    }
    pub fn attach(&self, container: Div, cx: &mut Context<GitMasterApp>) -> Div {
        let kind = self.kind;
        let bounds = self.bounds.clone();
        container
            .on_mouse_down_out(
                cx.listener(move |this, event: &MouseDownEvent, window, cx| {
                    if kind.is_open(this)
                        && !bounds
                            .get()
                            .is_some_and(|bounds| bounds.contains(&event.position))
                    {
                        if kind == PopupKind::Workspace {
                            // Leave focus to the control receiving the pointer.
                            kind.close(this);
                        } else {
                            this.close_popup(kind, window, cx);
                        }
                        cx.notify();
                    }
                }),
            )
            .on_key_down(cx.listener(move |this, event: &KeyDownEvent, window, cx| {
                if kind.is_open(this) && event.keystroke.key == "escape" {
                    this.close_popup(kind, window, cx);
                    cx.stop_propagation();
                    cx.notify();
                }
            }))
    }
}
impl GitMasterApp {
    pub(super) fn workspace_trigger(&self) -> Option<&FocusHandle> {
        match self.workspace_origin? {
            WorkspaceOrigin::Top => self.popup_focus.get(&PopupKind::Workspace),
            source => self.workspace_triggers.get(&source),
        }
    }

    pub(super) fn open_workspace_menu(
        &mut self,
        origin: WorkspaceOrigin,
        window: &mut Window,
        cx: &mut App,
    ) {
        if self.workspace_origin.is_none() {
            self.workspace_origin = Some(origin);
            window.focus(&self.workspace_items[0], cx);
        }
    }

    pub(crate) fn dismiss_open_popup(&mut self, window: &mut Window, cx: &mut App) -> bool {
        let Some(kind) = PopupKind::ALL.into_iter().find(|kind| kind.is_open(self)) else {
            return false;
        };
        self.close_popup(kind, window, cx);
        true
    }
    pub(super) fn close_popup(&mut self, kind: PopupKind, window: &mut Window, cx: &mut App) {
        let origin = if kind == PopupKind::Workspace {
            self.workspace_trigger()
                .filter(|focus| focus.is_rendered(window))
        } else {
            None
        };
        if let Some(focus) = origin.or_else(|| self.popup_focus.get(&kind)) {
            window.focus(focus, cx);
        }
        kind.close(self);
    }
}

/// Expanded buttons expose ExpandCollapse instead of Invoke on Windows.
/// Keep pointer/keyboard toggles and explicit system actions on the same path.
pub(super) trait Disclosure {
    fn disclosure(
        self,
        expanded: bool,
        cx: &Context<GitMasterApp>,
        set: impl Fn(&mut GitMasterApp, bool, &mut Window, &mut Context<GitMasterApp>) + Clone + 'static,
    ) -> Self;
}

impl Disclosure for Stateful<Div> {
    fn disclosure(
        mut self,
        expanded: bool,
        cx: &Context<GitMasterApp>,
        set: impl Fn(&mut GitMasterApp, bool, &mut Window, &mut Context<GitMasterApp>) + Clone + 'static,
    ) -> Self {
        for (action, desired) in [
            (AccessibleAction::Expand, true),
            (AccessibleAction::Collapse, false),
        ] {
            let app = cx.weak_entity();
            let apply = set.clone();
            self = self.on_a11y_action(action, move |_, window, cx| {
                let _ = app.update(cx, |this, cx| {
                    if !window.has_active_prompt() && this.blocked_action.is_none() {
                        apply(this, desired, window, cx);
                    }
                });
            });
        }
        self.aria_expanded(expanded)
            .on_click(cx.listener(move |this, _, window, cx| set(this, !expanded, window, cx)))
    }
}
