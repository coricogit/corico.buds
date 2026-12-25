import QtQuick

// A pair of earbuds with their tips to the sides, as a dot matrix, and a red
// mark at the end of one stem while they are connected. In the bar the dots
// touch: with gaps, the shape is lost at that size.
Item {
  id: root

  property color color: "white"
  property color accent: "#d71921"
  property bool lit: true
  property bool solid: false
  // Whole pixels, or small dots blur into each other.
  property int pitch: 3
  readonly property int dotSize: solid ? pitch : Math.max(1, Math.round(pitch * 0.7))

  readonly property var rows: [
    "...###...###...",
    "..#####.#####..",
    "#.#####.#####.#",
    "#.#####.#####.#",
    "#.#####.#####.#",
    "..#####.#####..",
    "....###.###....",
    "....###.###....",
    "....###.###....",
    "....###.###....",
    "....###.###....",
    "....###.###....",
    "....ooo.###...."
  ]
  readonly property int columns: rows[0].length

  implicitWidth: (columns - 1) * pitch + dotSize
  implicitHeight: (rows.length - 1) * pitch + dotSize
  width: implicitWidth
  height: implicitHeight

  Repeater {
    model: root.rows.length * root.columns

    Rectangle {
      required property int index
      readonly property int row: Math.floor(index / root.columns)
      readonly property int column: index % root.columns
      readonly property string dot: root.rows[row].charAt(column)
      visible: dot !== "."
      x: column * root.pitch
      y: row * root.pitch
      width: root.dotSize
      height: root.dotSize
      // Rounding a dot of two pixels only dims it.
      radius: !root.solid && root.dotSize > 2 ? width / 2 : 0
      color: dot === "o" && root.lit ? root.accent : root.color
    }
  }
}
