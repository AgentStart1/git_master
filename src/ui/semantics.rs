//! GPUI 0.3 exposes these AccessKit flags through Element::write_a11y_info.
use gpui::*;

struct Inert {
    id: SharedString,
    inner: AnyElement,
    button: Option<(SharedString, &'static str)>,
}

pub(crate) fn background(id: &'static str, element: AnyElement, modal: bool) -> AnyElement {
    if !modal {
        return element;
    }
    // A separate element id also invalidates provider references acquired before opening.
    Inert {
        id: id.into(),
        inner: element,
        button: None,
    }
    .into_any_element()
}

pub(super) fn disabled(
    id: impl Into<SharedString>,
    label: impl Into<SharedString>,
    reason: &'static str,
    visual: impl IntoElement,
) -> AnyElement {
    Inert {
        id: id.into(),
        inner: visual.into_any_element(),
        button: Some((label.into(), reason)),
    }
    .into_any_element()
}

impl Element for Inert {
    type RequestLayoutState = ();
    type PrepaintState = ();
    fn id(&self) -> Option<ElementId> {
        Some(ElementId::Name(self.id.clone()))
    }
    fn source_location(&self) -> Option<&'static std::panic::Location<'static>> {
        None
    }
    fn a11y_role(&self) -> Option<Role> {
        Some(if self.button.is_some() {
            Role::Button
        } else {
            Role::Group
        })
    }
    fn write_a11y_info(&self, node: &mut accesskit::Node) {
        if let Some((label, reason)) = &self.button {
            node.set_author_id(self.id.to_string());
            node.set_label(label.to_string());
            node.set_description(*reason);
            node.set_disabled();
        } else {
            node.set_hidden();
        }
    }
    fn request_layout(
        &mut self,
        _: Option<&GlobalElementId>,
        _: Option<&InspectorElementId>,
        window: &mut Window,
        cx: &mut App,
    ) -> (LayoutId, ()) {
        (self.inner.request_layout(window, cx), ())
    }
    fn prepaint(
        &mut self,
        _: Option<&GlobalElementId>,
        _: Option<&InspectorElementId>,
        _: Bounds<Pixels>,
        _: &mut (),
        window: &mut Window,
        cx: &mut App,
    ) {
        self.inner.prepaint(window, cx);
    }
    fn paint(
        &mut self,
        _: Option<&GlobalElementId>,
        _: Option<&InspectorElementId>,
        _: Bounds<Pixels>,
        _: &mut (),
        _: &mut (),
        window: &mut Window,
        cx: &mut App,
    ) {
        self.inner.paint(window, cx);
    }
}
