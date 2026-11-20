// 电表读数格的状态判断。抄表页与它拆出去的格子组件（components/meter）共用。

/** 这一格的读数改过没有：填了值，且与载入时的原值不同（原来没读数、现在填了也算）。 */
export const isReadingChanged = (cell) =>
  cell.edit !== null && cell.edit !== undefined &&
  (cell.__original === null || cell.__original === undefined || +cell.edit !== +cell.__original)
