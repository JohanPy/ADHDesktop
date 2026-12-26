import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const POLL_INTERVAL_SECONDS = 5;

function runCliAsync(args, onResult) {
    try {
        const proc = Gio.Subprocess.new(
            ['adhdesktop', ...args],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
        );
        proc.communicate_utf8_async(null, null, (p, res) => {
            try {
                const [, stdout] = p.communicate_utf8_finish(res);
                if (onResult)
                    onResult(p.get_successful(), stdout ? stdout.trim() : '');
            } catch (_e) {
                if (onResult)
                    onResult(false, '');
            }
        });
    } catch (_e) {
        if (onResult)
            onResult(false, '');
    }
}

function formatPillLabel(status) {
    const mode = status?.mode ?? 'idle';
    const cLabel = status?.label ?? '';
    if (mode === 'active' || mode === 'film' || mode === 'snoozed')
        return cLabel || 'ADHDesktop';

    const dp = status?.day_plan;
    if (dp?.buffer_active) {
        const rem = Math.max(0, Math.floor(dp.buffer_remaining_seconds ?? 0));
        const mins = Math.floor(rem / 60);
        const secs = String(rem % 60).padStart(2, '0');
        return `☕ ${mins}:${secs}`;
    }

    const active = dp?.active_task;
    if (active) {
        const title = String(active.title ?? 'Task').slice(0, 16);
        if (active.status === 'overtime') {
            const over = Math.max(1, Math.floor((active.overtime_seconds ?? 0) / 60));
            return `⏰ +${over}m · ${title}`;
        }
        const rem = Math.max(1, Math.ceil((active.budget_remaining_seconds ?? 0) / 60));
        const icon = active.ignition_active && !active.ignition_t0_notified ? '🚀' : '🎯';
        return `${icon} ${title} · ${rem}m`;
    }

    return cLabel || '';
}

const ADHDesktopIndicator = GObject.registerClass(
class ADHDesktopIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.0, 'ADHDesktop');

        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        this._icon = new St.Icon({
            icon_name: 'preferences-system-time-symbolic',
            style_class: 'system-status-icon',
        });
        this._label = new St.Label({
            text: 'ADHDesktop',
            y_align: 2, // Clutter.ActorAlign.CENTER
        });
        box.add_child(this._icon);
        box.add_child(this._label);
        this.add_child(box);

        this._statusItem = new PopupMenu.PopupMenuItem('ADHDesktop — connecting…', {reactive: false});
        this.menu.addMenuItem(this._statusItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        this._addAction('Day Plan…', ['plan']);
        this._addAction('Transition Sas…', ['sas']);
        this._addAction('Quick Capture…', ['capture']);
        this._addAction('Step Done', ['step-done']);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Snooze +15 min', ['snooze', '15']);
        this._addAction('Film Mode', ['film']);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Preferences…', ['prefs']);

        this._refresh();
        this._timerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, POLL_INTERVAL_SECONDS, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _addAction(label, args) {
        const item = new PopupMenu.PopupMenuItem(label);
        item.connect('activate', () => runCliAsync(args, () => this._refresh()));
        this.menu.addMenuItem(item);
    }

    _refresh() {
        runCliAsync(['status', '--json'], (ok, out) => {
            if (!ok || !out) {
                this._label.set_text('ADHDesktop');
                this._statusItem.label.set_text('Daemon not running');
                return;
            }
            try {
                const status = JSON.parse(out);
                const pill = formatPillLabel(status);
                this._label.set_text(pill || 'ADHDesktop');
                this._statusItem.label.set_text(status.summary_line ?? 'ADHDesktop');
            } catch (_e) {
                this._statusItem.label.set_text('Status unavailable');
            }
        });
    }

    destroy() {
        if (this._timerId) {
            GLib.source_remove(this._timerId);
            this._timerId = null;
        }
        super.destroy();
    }
});

export default class ADHDesktopExtension extends Extension {
    enable() {
        this._indicator = new ADHDesktopIndicator();
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    disable() {
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }
}
