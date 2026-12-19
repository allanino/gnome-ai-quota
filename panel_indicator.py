#!/usr/bin/env python3
"""GTK AppIndicator bridge. Reads status from stdin; emits menu actions to stdout."""
import json
import sys

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('AyatanaAppIndicator3', '0.1')
from gi.repository import Gtk, GLib, Gio, AyatanaAppIndicator3 as Indicator


def send(action):
    print(action, flush=True)


def main():
    if not Gtk.init_check()[0]:
        print('GTK display unavailable', file=sys.stderr)
        return 1
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def watcher_available():
        try:
            reply = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                  'org.freedesktop.DBus', 'NameHasOwner',
                                  GLib.Variant('(s)', ('org.kde.StatusNotifierWatcher',)),
                                  GLib.VariantType.new('(b)'), Gio.DBusCallFlags.NONE, 2000, None)
            return reply.unpack()[0]
        except GLib.Error as exc:
            print(f'StatusNotifierWatcher query failed: {exc}', file=sys.stderr)
            return False

    if not watcher_available():
        print('StatusNotifierWatcher not available yet', file=sys.stderr)
        return 1

    def check_watcher():
        if watcher_available():
            return True
        print('StatusNotifierWatcher disappeared; restarting indicator', file=sys.stderr)
        Gtk.main_quit()
        return False

    ind = Indicator.Indicator.new('gnome-ai-quota', 'utilities-system-monitor-symbolic',
                                  Indicator.IndicatorCategory.APPLICATION_STATUS)
    menu = Gtk.Menu()
    summary = Gtk.MenuItem(label='Waiting for quota data…')
    menu.append(summary)
    menu.append(Gtk.SeparatorMenuItem())
    for caption, action in [('Open dashboard', 'open'), ('Refresh now', 'refresh'), ('Quit', 'quit')]:
        item = Gtk.MenuItem(label=caption)
        item.connect('activate', lambda _item, a=action: send(a))
        menu.append(item)
    menu.show_all()
    ind.set_menu(menu)
    ind.set_label('AG …', '')
    ind.set_status(Indicator.IndicatorStatus.ACTIVE)
    summary_items = [summary]
    channel = GLib.IOChannel.unix_new(sys.stdin.fileno())

    def receive(source, condition):
        if condition & GLib.IOCondition.IN:
            try:
                status, line, *_ = source.read_line()
                if status == GLib.IOStatus.NORMAL and line:
                    data = json.loads(line)
                    ind.set_label(data['label'], '')
                    for item in summary_items:
                        menu.remove(item)
                    summary_items.clear()
                    for i, text in enumerate(data['lines'] or ['Waiting for quota data…']):
                        item = Gtk.MenuItem(label=text)
                        menu.insert(item, i)
                        item.show()
                        summary_items.append(item)
                    return True
            except (ValueError, KeyError, TypeError, GLib.Error):
                pass
        if condition & (GLib.IOCondition.HUP | GLib.IOCondition.ERR) or not condition & GLib.IOCondition.IN:
            Gtk.main_quit()
            return False
        return True

    GLib.io_add_watch(channel, GLib.PRIORITY_DEFAULT,
                      GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, receive)
    GLib.timeout_add_seconds(5, check_watcher)
    send('ready')
    Gtk.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
