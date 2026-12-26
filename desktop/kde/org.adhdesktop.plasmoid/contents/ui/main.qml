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

    function runCmd(cmd) {
        execSource.connectSource(cmd)
    }

    function updateFromJson(raw) {
        try {
            var st = JSON.parse(raw)
            root.daemonOnline = true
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
                var t = String(dp.active_task.title || "Task").slice(0, 16)
                if (dp.active_task.status === "overtime") {
                    var ov = Math.max(1, Math.floor((dp.active_task.overtime_seconds || 0) / 60))
                    root.trayLabel = "⏰ +" + ov + "m · " + t
                } else {
                    var left = Math.max(1, Math.ceil((dp.active_task.budget_remaining_seconds || 0) / 60))
                    var icon = (dp.active_task.ignition_active && !dp.active_task.ignition_t0_notified) ? "🚀" : "🎯"
                    root.trayLabel = icon + " " + t + " · " + left + "m"
                }
            } else {
                root.trayLabel = st.label || "ADHDesktop"
            }
        } catch (e) {
            root.daemonOnline = false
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
            if (sourceName === "adhdesktop status --json") {
                root.updateFromJson(out)
            }
            disconnectSource(sourceName)
        }
    }

    Timer {
        interval: 5000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.runCmd("adhdesktop status --json")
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
            onClicked: root.runCmd("adhdesktop plan")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "🔀 Transition Sas…"
            onClicked: root.runCmd("adhdesktop sas")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "⚡ Quick Capture…"
            onClicked: root.runCmd("adhdesktop capture")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "✅ Step Done"
            onClicked: root.runCmd("adhdesktop step-done")
        }

        Kirigami.Separator { Layout.fillWidth: true }

        RowLayout {
            Layout.fillWidth: true
            PlasmaComponents3.Button {
                Layout.fillWidth: true
                text: "⏸ +15m"
                onClicked: root.runCmd("adhdesktop snooze 15")
            }
            PlasmaComponents3.Button {
                Layout.fillWidth: true
                text: "🎬 Film Mode"
                onClicked: root.runCmd("adhdesktop film")
            }
        }

        PlasmaComponents3.Button {
            Layout.fillWidth: true
            text: "⚙ Preferences…"
            onClicked: root.runCmd("adhdesktop prefs")
        }
    }
}
