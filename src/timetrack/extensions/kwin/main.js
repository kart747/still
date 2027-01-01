// Tells still which window is focused. KWin 6 names first, KWin 5 as the fallback.
let current = null;

function report() {
    callDBus("dev.timetrack.Focus", "/dev/timetrack/Focus", "dev.timetrack.Focus", "Changed",
             current ? String(current.desktopFileName || current.resourceClass || "") : "",
             current ? String(current.caption || "") : "");
}

function activated(window) {
    if (current) {
        try { current.captionChanged.disconnect(report); } catch (e) { /* it was closed */ }
    }
    // the desktop itself and panels are not an app someone is using
    current = window && !window.desktopWindow && !window.dock ? window : null;
    if (current)
        current.captionChanged.connect(report);
    report();
}

(workspace.windowActivated || workspace.clientActivated).connect(activated);
activated(workspace.activeWindow || workspace.activeClient || null);
