import QtQuick
import Quickshell
import Quickshell.Bluetooth
import qs.Commons as Commons

// The plugin's service: one notice per charge when the earbuds run low. It
// follows the battery BlueZ reports, with no process and no polling.
Scope {
  id: root

  property var shell: null
  property var manifest: null
  readonly property int lowAt: 15

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // Percent, or -1 while they are away.
  property int level: {
    var list = Bluetooth.devices ? Bluetooth.devices.values : []
    for (var i = 0; i < list.length; i++)
      if (list[i].deviceName === "CMF Buds 2 Plus" && list[i].connected && list[i].batteryAvailable)
        return Math.round(list[i].battery * 100)
    return -1
  }
  property bool told: false

  onLevelChanged: check()
  Component.onCompleted: check()

  function check() {
    // 0 is what BlueZ may say before the first reading. Well above the mark
    // means they were charged, so the next time counts again.
    if (level <= 0) return
    if (level > lowAt + 10) told = false
    if (level > lowAt || told) return
    told = true
    Quickshell.execDetached(["omarchy-notification-send", "--app-name", "Earbuds", "-g", "󱡏", "-u", "normal",
                             strings.t("notice.lowTitle"),
                             strings.t("notice.lowBody").arg(Commons.I18n.formatNumber(level))])
  }
}
