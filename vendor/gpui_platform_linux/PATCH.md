# GPUI X11 accessibility bounds

Source [gpui_platform_linux 0.3.0](https://crates.io/crates/gpui_platform_linux/0.3.0)
from [GPUI](https://github.com/zed-industries/gpui/tree/531fd5df2f7fb9c6f8406f885c5254dfa5755ba9/crates/gpui_platform_linux).
Crate SHA-256 `661f1ddbc3dd778f083f4bdffc931dfc13ad02c6d4c1b6b434c4b85dbcf12f51`. Apache-2.0 license included.
Only the published manifest, license and src are retained.

Local changes in `src/linux/x11/window.rs` publish the X client rectangle at
adapter creation and on ConfigureNotify. The GPUI 0.3.0 core declares the
bounds callback but never calls it. AccessKit otherwise uses a zero origin
for AT-SPI screen extents and screen hit testing. Window coordinates stay local.
Remove this patch when the upstream backend supplies these bounds, then run
the X11 two-window move and log refresh tests before dropping the pin.
