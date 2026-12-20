use gpui::*;
use std::cell::Cell;
use std::rc::Rc;

pub(super) type RowBounds = Rc<Cell<Option<Bounds<Pixels>>>>;

type Projection = Rc<Cell<Option<accesskit::Rect>>>;

pub(super) struct Observed {
    inner: AnyElement,
    bounds: Option<RowBounds>,
    projection: Option<Projection>,
    painted: Option<Box<dyn FnOnce(&mut App)>>,
    painting: Option<Box<dyn FnOnce(&mut Window, &mut App)>>,
}

// Only for GPUI's snapped layout and pixel_snap_point output. GPUI 0.3
// exposes each as an integer device component divided by scale in f32.
// Multiplication alone can shorten 454 to 453.99997 at 175%. Accept an
// integer inverse only if it uniquely reproduces the original component.
fn layout_component(value: Pixels, scale: f32) -> f64 {
    let logical = f32::from(value);
    let product = f64::from(logical) * f64::from(scale);
    let candidate = product.round();
    let matches = |n: f64| (n as f32 / scale).to_bits() == logical.to_bits();
    if candidate.abs() < f64::from(1 << f32::MANTISSA_DIGITS)
        && matches(candidate)
        && !matches(candidate - 1.)
        && !matches(candidate + 1.)
    {
        return candidate;
    }
    // Keep the original fractional projection when it round-trips. Otherwise
    // multiply in f64 so a near-integer fraction cannot collapse to an edge.
    let scaled = f64::from(logical * scale);
    if scaled.fract() != 0. && matches(scaled) {
        scaled
    } else {
        product
    }
}

fn device_bounds(bounds: Bounds<Pixels>, offset: Point<Pixels>, scale: f32) -> accesskit::Rect {
    let device = |v| layout_component(v, scale);
    let x0 = device(bounds.origin.x) + device(offset.x);
    let y0 = device(bounds.origin.y) + device(offset.y);
    accesskit::Rect {
        x0,
        y0,
        x1: x0 + device(bounds.size.width),
        y1: y0 + device(bounds.size.height),
    }
}

pub(super) fn list_bounds(element: Stateful<Div>, target: Option<RowBounds>) -> Observed {
    let projection = Rc::new(Cell::new(None));
    let measured = projection.clone();
    // This hook runs after prepaint, while the original node is still
    // on the AccessKit stack. Keep its identity, actions and children.
    let element = element.a11y_synthetic_children(move |builder| {
        if let Some(rect) = measured.get() {
            builder.parent_node().set_bounds(rect);
        }
    });
    Observed {
        inner: element.into_any_element(),
        bounds: target,
        projection: Some(projection),
        painted: None,
        painting: None,
    }
}

// The owner clears the cell each frame so virtualized, unpainted rows have no bounds.
pub(super) fn row_bounds(element: impl IntoElement, bounds: RowBounds) -> Observed {
    Observed {
        inner: element.into_any_element(),
        projection: None,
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
        projection: None,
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
        projection: None,
        bounds: None,
        painted: None,
        painting: Some(Box::new(painting)),
    }
}

impl Element for Observed {
    type RequestLayoutState = LayoutId;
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
    ) -> (LayoutId, LayoutId) {
        let id = self.inner.request_layout(window, cx);
        (id, id)
    }
    fn prepaint(
        &mut self,
        _: Option<&GlobalElementId>,
        _: Option<&InspectorElementId>,
        bounds: Bounds<Pixels>,
        id: &mut LayoutId,
        window: &mut Window,
        cx: &mut App,
    ) {
        if let Some(target) = &self.bounds {
            target.set(Some(bounds));
        }
        if let Some(projection) = &self.projection
            && window.is_a11y_active()
        {
            // Window::layout_bounds adds the snapped element offset in f32.
            // Read the cached layout without that addition for scrolling rows.
            let offset = window.pixel_snap_point(window.element_offset());
            let layout = if offset == Point::default() {
                bounds
            } else {
                window.with_absolute_element_offset(Point::default(), |w| w.layout_bounds(*id))
            };
            projection.set(Some(device_bounds(layout, offset, window.scale_factor())));
        }
        self.inner.prepaint(window, cx);
    }
    fn paint(
        &mut self,
        _: Option<&GlobalElementId>,
        _: Option<&InspectorElementId>,
        _: Bounds<Pixels>,
        _: &mut LayoutId,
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

    fn projected(top: f32, height: f32, scale: f32) -> accesskit::Rect {
        device_bounds(
            Bounds::new(
                point(px(0.), px(top / scale)),
                size(px(16.), px(height / scale)),
            ),
            Default::default(),
            scale,
        )
    }

    #[test]
    fn list_projection_equal_bottom() {
        let clip = projected(464., 454., 1.75);
        let tail = projected(873., 45., 1.75);
        assert_eq!((clip.y1, tail.y1), (918., 918.));
    }

    #[test]
    fn list_projection_exposes_overflow() {
        let clip = projected(464., 460., 1.75);
        let tail = projected(471., 454., 1.75);
        assert_eq!((clip.y1, tail.y1), (924., 925.));
    }

    #[test]
    fn list_projection_keeps_neighbours_of_snapped_values_fractional() {
        let scale = 1.75_f32;
        for device in [45., 454., 925.] {
            let exact = device / scale;
            for logical in [exact.next_down(), exact.next_up()] {
                let value = super::layout_component(px(logical), scale);
                assert_ne!(value.fract(), 0.);
                assert_eq!(value < f64::from(device), logical < exact);
                assert_eq!((value / f64::from(scale)) as f32, logical);
            }
        }
    }

    #[test]
    fn list_projection_does_not_guess_between_two_device_integers() {
        let scale = 1.75_f32;
        let logical = 14_680_065. / scale;
        assert_eq!(logical, 14_680_066. / scale);
        assert_eq!(super::layout_component(px(logical), scale), 14_680_065.75);
    }

    #[test]
    fn list_projection_separates_scroll_offset_and_layout() {
        for scale in [1., 1.25, 1.5, 1.75, 2., 2.25, 2.5] {
            let logical = |v: f32| px(v / scale);
            for height in 1..=4096 {
                let bounds = Bounds::new(
                    point(logical(873.), logical(464.)),
                    size(logical(45.), logical(height as f32)),
                );
                let rect = device_bounds(bounds, point(logical(-454.), logical(471.)), scale);
                assert_eq!(
                    (rect.x0, rect.y0, rect.x1, rect.y1),
                    (419., 935., 464., 935. + f64::from(height))
                );
            }
        }
    }

    #[gpui::test]
    fn list_projection_from_prepaint_at_fractional_scale(cx: &mut gpui::TestAppContext) {
        use gpui::{
            Context, InteractiveElement, IntoElement, ParentElement, Render,
            StatefulInteractiveElement, Styled, Window, div,
        };
        #[derive(Default)]
        struct Scene {
            projections: Vec<super::Projection>,
        }
        impl Render for Scene {
            fn render(&mut self, window: &mut Window, _: &mut Context<Self>) -> impl IntoElement {
                self.projections.clear();
                let scale = window.scale_factor();
                let mut root = div().size_full();
                for (id, top, height) in [
                    ("clip", 464., 454.),
                    ("equal", 873., 45.),
                    ("other", 464., 460.),
                    ("outside", 471., 454.),
                ] {
                    let row = super::list_bounds(
                        div()
                            .id(id)
                            .role(accesskit::Role::ListBox)
                            .absolute()
                            .top(px(top / scale))
                            .h(px(height / scale))
                            .w(px(100.)),
                        None,
                    );
                    self.projections.push(row.projection.clone().unwrap());
                    root = root.child(row);
                }
                root
            }
        }
        let (scene, w) = cx.add_window_view(|_, _| Scene::default());
        w.simulate_accessibility_activation();
        for scale in [1., 1.25, 1.5, 1.75, 2.] {
            w.simulate_scale_factor_change(scale);
            w.simulate_resize(size(px(800.), px(1000.)));
            w.run_until_parked();
            scene.read_with(w, |s, _| {
                let edges = s
                    .projections
                    .iter()
                    .map(|cell| cell.get().unwrap().y1)
                    .collect::<Vec<_>>();
                assert_eq!(edges, [918., 918., 924., 925.], "scale {scale}");
            });
        }
    }

    #[test]
    fn list_projection_preserves_device_edges_and_fractional_positions() {
        for scale in [1.0, 1.25, 1.5, 1.75, 2.0] {
            let rect = |top, height| projected(top, height, scale);
            let clip = rect(331., 378.);
            let tail = rect(549., 160.);
            assert_eq!(clip.y1, 709.);
            assert_eq!(tail.y1, clip.y1);
            assert_eq!(rect(549., 161.).y1, 710.);
            assert_eq!(rect(12.25, 27.5).y1, 39.75);
        }
    }
}
