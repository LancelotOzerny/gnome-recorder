#!/usr/bin/env bash
UUID=recorder-sources@lancy-dev.ru
gnome-shell --version
echo "Session: ${XDG_SESSION_TYPE:-unknown}"
gnome-extensions info "$UUID"
echo "Extensions disabled:"
gsettings get org.gnome.shell disable-user-extensions
echo "D-Bus window list:"
gdbus call --session --dest org.gnome.Shell --object-path /io/github/lancy/GnomeRecorder/Sources --method io.github.lancy.GnomeRecorder.Sources.ListWindows
echo "Recent extension logs:"
journalctl --user -b --no-pager | grep -E 'recorder-sources|RecorderSources|ListWindows' | tail -40
