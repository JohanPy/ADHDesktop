import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const POLL_INTERVAL_SECONDS = 5;

function resolveCliPath() {
    const found = GLib.find_program_in_path('adhdesktop');
    if (found)
        return found;
    return GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'adhdesktop']);
}

function runCliAsync(args, onResult, cancellable = null) {
    try {
        const proc = Gio.Subprocess.new(
            [resolveCliPath(), ...args],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
        );
        proc.communicate_utf8_async(null, cancellable, (p, res) => {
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

function currentSubtask(active) {
    const list = Array.isArray(active?.subtasks) ? active.subtasks : [];
    if (list.length === 0)
        return null;
    for (let i = 0; i < list.length; i++) {
        if (!list[i]?.done && list[i]?.text)
            return {index: i + 1, total: list.length, text: String(list[i].text)};
    }
    return null;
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
        const tunnelOn = Boolean(status?.features?.subtasks_tunnel);
        const step = tunnelOn ? currentSubtask(active) : null;
        const rawTitle = step ? step.text : String(active.title ?? 'Task');
        const stepTag = step ? ` ${step.index}/${step.total}` : '';
        const title = rawTitle.slice(0, step ? 12 : 16);
        if (active.status === 'overtime') {
            const over = Math.max(1, Math.floor((active.overtime_seconds ?? 0) / 60));
            return `⏰ +${over}m · ${title}${stepTag}`;
        }
        if (active.ignition_active && !active.ignition_t0_notified) {
            const ignRem = Math.max(1, Math.ceil((active.ignition_remaining_seconds ?? 0) / 60));
            return `🚀 ${title}${stepTag} · ${ignRem}m`;
        }
        const rem = Math.max(1, Math.ceil((active.budget_remaining_seconds ?? 0) / 60));
        return `🎯 ${title}${stepTag} · ${rem}m`;
    }

    return cLabel || '';
}

const ADHDesktopIndicator = GObject.registerClass(
class ADHDesktopIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.0, 'ADHDesktop');
        this._destroyed = false;
        this._filmActive = false;
        this._cancellable = new Gio.Cancellable();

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
        this._filmItem = new PopupMenu.PopupMenuItem('Film Mode');
        this._filmItem.connect('activate', () => {
            const cmd = this._filmActive ? ['film', '--cancel'] : ['film'];
            runCliAsync(cmd, () => {
                if (!this._destroyed)
                    this._refresh();
            }, this._cancellable);
        });
        this.menu.addMenuItem(this._filmItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Preferences…', ['prefs']);

        this._refresh();
        this._timerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, POLL_INTERVAL_SECONDS, () => {
            if (this._destroyed)
                return GLib.SOURCE_REMOVE;
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _addAction(label, args) {
        const item = new PopupMenu.PopupMenuItem(label);
        item.connect('activate', () => runCliAsync(args, () => {
            if (!this._destroyed)
                this._refresh();
        }, this._cancellable));
        this.menu.addMenuItem(item);
    }

    _refresh() {
        runCliAsync(['status', '--json'], (ok, out) => {
            if (this._destroyed)
                return;
            if (!ok || !out) {
                this._filmActive = false;
                this._filmItem.label.set_text('Film Mode');
                this._label.set_text('ADHDesktop');
                this._statusItem.label.set_text('Daemon not running');
                return;
            }
            try {
                const status = JSON.parse(out);
                this._filmActive = Boolean(status.film_active);
                this._filmItem.label.set_text(this._filmActive ? 'Cancel Film Mode' : 'Film Mode');
                const pill = formatPillLabel(status);
                this._label.set_text(pill || 'ADHDesktop');
                this._statusItem.label.set_text(status.summary_line ?? 'ADHDesktop');
            } catch (_e) {
                this._statusItem.label.set_text('Status unavailable');
            }
        }, this._cancellable);
    }

    destroy() {
        this._destroyed = true;
        if (this._cancellable) {
            this._cancellable.cancel();
            this._cancellable = null;
        }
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
