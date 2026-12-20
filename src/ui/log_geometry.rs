use gpui::*;
use std::cell::Cell;
use std::rc::Rc;

pub(super) type RowBounds = Rc<Cell<Option<Bounds<Pixels>>>>;

pub(super) struct Observed {
    inner: AnyElement,
    bounds: Option<RowBounds>,
    painted: Option<Box<dyn FnOnce(&mut App)>>,
    painting: Option<Box<dyn FnOnce(&mut Window, &mut App)>>,
}

// GPUI lays out origin and size in device pixels, then divides each by
// scale. Adding them in logical f32 first can turn 331 + 378 into
// 708.99994 at 125% DPI. UIA exposes a shorter integer rectangle in
// that case. Convert the two quantities separately, without rounding
// fractional positions or changing the list's clip or scroll offset.
fn device_bounds(bounds: Bounds<Pixels>, scale: f32) -> accesskit::Rect {
    let device = |v: Pixels| f64::from(f32::from(v) * scale);
    let x0 = device(bounds.origin.x);
    let y0 = device(bounds.origin.y);
    accesskit::Rect {
        x0,
        y0,
        x1: x0 + device(bounds.size.width),
        y1: y0 + device(bounds.size.height),
    }
}

pub(super) fn list_bounds(element: Stateful<Div>, target: RowBounds, scale: f32) -> Observed {
    let measured = target.clone();
    // This hook runs after prepaint, while the original node is still
    // on the AccessKit stack. Keep its identity, actions and children.
    let element = element.a11y_synthetic_children(move |builder| {
        if let Some(rect) = measured.get() {
            builder.parent_node().set_bounds(device_bounds(rect, scale));
        }
    });
    row_bounds(element, target)
}

// The owner clears the cell each frame so virtualized, unpainted rows have no bounds.
pub(super) fn row_bounds(element: impl IntoElement, bounds: RowBounds) -> Observed {
    Observed {
        inner: element.into_any_element(),
        bounds: Some(bounds),
        painted: None,
        painting: None,
    }
}

pub(super) fn after_paint(
    element: impl IntoElement,
    painted: impl FnOnce(&mut App) + 'static,
) -> Observed {
    Observed {
        inner: element.into_any_element(),
        bounds: None,
        painted: Some(Box::new(painted)),
        painting: None,
    }
}

pub(super) fn paint_with(
    element: impl IntoElement,
    painting: impl FnOnce(&mut Window, &mut App) + 'static,
) -> Observed {
    Observed {
        inner: element.into_any_element(),
        bounds: None,
        painted: None,
        painting: Some(Box::new(painting)),
    }
}

impl Element for Observed {
    type RequestLayoutState = ();
    type PrepaintState = ();
    fn id(&self) -> Option<ElementId> {
        None
    }
    fn source_location(&self) -> Option<&'static std::panic::Location<'static>> {
        None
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
        bounds: Bounds<Pixels>,
        _: &mut (),
        window: &mut Window,
        cx: &mut App,
    ) {
        if let Some(target) = &self.bounds {
            target.set(Some(bounds));
        }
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
        if let Some(painting) = self.painting.take() {
            painting(window, cx);
        }
        self.inner.paint(window, cx);
        if let Some(painted) = self.painted.take() {
            cx.defer(painted);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::device_bounds;
    use gpui::{Bounds, point, px, size};

    #[test]
    fn list_projection_preserves_device_edges_and_fractional_positions() {
        for scale in [1.0, 1.25, 1.5, 2.0] {
            let rect = |top: f32, height: f32| {
                device_bounds(
                    Bounds::new(
                        point(px(0.), px(top / scale)),
                        size(px(16.), px(height / scale)),
                    ),
                    scale,
                )
            };
            let clip = rect(331., 378.);
            let tail = rect(549., 160.);
            assert_eq!(clip.y1, 709.);
            assert_eq!(tail.y1, clip.y1);
            assert_eq!(rect(549., 161.).y1, 710.);
            assert_eq!(rect(12.25, 27.5).y1, 39.75);
        }
    }
}
