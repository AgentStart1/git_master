#!/bin/sh
# Keep the desktop and accessibility settings local to this test session.
set -eu
export GSETTINGS_BACKEND=memory XDG_SESSION_TYPE=x11
unset AT_SPI_BUS_ADDRESS WAYLAND_DISPLAY
exec dbus-run-session -- xvfb-run -a -s "-screen 0 1600x1200x24" sh -ec '
    gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus \
        --method org.freedesktop.DBus.Properties.Set org.a11y.Status IsEnabled "<true>"
    case "${1-}" in
        tests/e2e/*.py::test_*) exec python -m pytest "$@" ;;
        *) exec python -m pytest tests/e2e "$@" ;;
    esac
' desktop-e2e "$@"
