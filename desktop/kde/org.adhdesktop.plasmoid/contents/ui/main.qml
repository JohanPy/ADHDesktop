import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid
import org.kde.plasma.components as PlasmaComponents3
import org.kde.plasma.plasma5support as P5Support

PlasmoidItem {
    id: root

    property string trayLabel: "ADHDesktop"
    property string summaryLine: "Connecting to ADHDesktop daemon…"
    property bool daemonOnline: false
    property bool filmActive: false
    readonly property string statusCommand: adhCmd("status --json")

    function adhCmd(args) {
        return 'PATH="$HOME/.local/bin:$PATH" adhdesktop ' + args
    }

    function runCmd(args) {
        execSource.connectSource(adhCmd(args))
    }

    function currentSubtask(active) {
        var list = (active && Array.isArray(active.subtasks)) ? active.subtasks : []
        for (var i = 0; i < list.length; i++) {
            if (list[i] && !list[i].done && list[i].text) {
                return {index: i + 1, total: list.length, text: String(list[i].text)}
            }
        }
        return null
    }

    function updateFromJson(raw) {
        try {
            var st = JSON.parse(raw)
            root.daemonOnline = true
            root.filmActive = Boolean(st.film_active)
            root.summaryLine = st.summary_line || "ADHDesktop"
            var dp = st.day_plan
            if (st.mode === "active" || st.mode === "film" || st.mode === "snoozed") {
                root.trayLabel = st.label || "ADHDesktop"
            } else if (dp && dp.buffer_active) {
                var rem = Math.max(0, Math.floor(dp.buffer_remaining_seconds || 0))
                var m = Math.floor(rem / 60)
                var s = String(rem % 60).padStart(2, "0")
                root.trayLabel = "☕ " + m + ":" + s
            } else if (dp && dp.active_task) {
                var active = dp.active_task
                var tunnelOn = Boolean(st.features && st.features.subtasks_tunnel)
                var step = tunnelOn ? root.currentSubtask(active) : null
                var rawTitle = step ? step.text : String(active.title || "Task")
                var stepTag = step ? (" " + step.index + "/" + step.total) : ""
                var t = rawTitle.slice(0, step ? 12 : 16)
                if (active.status === "overtime") {
                    var ov = Math.max(1, Math.floor((active.overtime_seconds || 0) / 60))
                    root.trayLabel = "⏰ +" + ov + "m · " + t + stepTag
                } else if (active.ignition_active && !active.ignition_t0_notified) {
                    var ignLeft = Math.max(1, Math.ceil((active.ignition_remaining_seconds || 0) / 60))
                    root.trayLabel = "🚀 " + t + stepTag + " · " + ignLeft + "m"
                } else {
                    var left = Math.max(1, Math.ceil((active.budget_remaining_seconds || 0) / 60))
                    root.trayLabel = "🎯 " + t + stepTag + " · " + left + "m"
                }
            } else {
                root.trayLabel = st.label || "ADHDesktop"
            }
        } catch (e) {
            root.daemonOnline = false
            root.filmActive = false
            root.summaryLine = "Daemon not running"
            root.trayLabel = "ADHDesktop"
        }
    }

    P5Support.DataSource {
        id: execSource
        engine: "executable"
        connectedSources: []
        onNewData: function(sourceName, data) {
            var out = data["stdout"] || ""
            if (sourceName === root.statusCommand) {
                root.updateFromJson(out)
            } else {
                refreshTimer.restart()
            }
            disconnectSource(sourceName)
        }
    }

    Timer {
        id: refreshTimer
        interval: 250
        repeat: false
        onTriggered: root.runCmd("status --json")
    }

    Timer {
        interval: 5000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.runCmd("status --json")
    }

    toolTipMainText: root.trayLabel
    toolTipSubText: root.summaryLine

    compactRepresentation: MouseArea {
        Layout.minimumWidth: row.implicitWidth + Kirigami.Units.smallSpacing * 2
        Layout.preferredWidth: row.implicitWidth + Kirigami.Units.smallSpacing * 2
        onClicked: root.expanded = !root.expanded

        RowLayout {
            id: row
            anchors.centerIn: parent
            spacing: Kirigami.Units.smallSpacing

            Kirigami.Icon {
                source: "preferences-system-time"
                Layout.preferredWidth: Kirigami.Units.iconSizes.smallMedium
                Layout.preferredHeight: Kirigami.Units.iconSizes.smallMedium
            }

            PlasmaComponents3.Label {
                text: root.trayLabel
                maximumLineCount: 1
            }
        }
    }

    fullRepresentation: ColumnLayout {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 16
        Layout.margins: Kirigami.Units.mediumSpacing
        spacing: Kirigami.Units.smallSpacing

        PlasmaComponents3.Label {
            Layout.fillWidth: true
            text: root.summaryLine
            wrapMode: Text.WordWrap
            font.bold: true
        }

        Kirigami.Separator { Layout.fillWidth: true }

        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "📋 Day Plan…"
            onClicked: root.runCmd("plan")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "🔀 Transition Sas…"
            onClicked: root.runCmd("sas")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "⚡ Quick Capture…"
            onClicked: root.runCmd("capture")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "✅ Step Done"
            onClicked: root.runCmd("step-done")
        }

        Kirigami.Separator { Layout.fillWidth: true }

        RowLayout {
            Layout.fillWidth: true
            PlasmaComponents3.Button {
                Layout.fillWidth: true
                text: "⏸ +15m"
                onClicked: root.runCmd("snooze 15")
            }
            PlasmaComponents3.Button {
                Layout.fillWidth: true
                text: root.filmActive ? "↩ Cancel Film" : "🎬 Film Mode"
                onClicked: root.runCmd(root.filmActive ? "film --cancel" : "film")
            }
        }

        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "⚙ Preferences…"
            onClicked: root.runCmd("prefs")
        }
    }
}
