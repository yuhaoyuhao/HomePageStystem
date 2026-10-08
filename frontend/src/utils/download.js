/**
 * 把 Blob 存成文件。账单导出、收入报表导出、导入模板三处以前各写一份，且都在
 * a.click() 之后**同步** revokeObjectURL：Chrome 没事，Safari 和部分 Firefox 拿不到 blob，
 * 下载失败或得到空文件（C-22）。现在挂到 DOM 上点击，延后一分钟再释放。
 */
export const REVOKE_DELAY_MS = 60_000

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.style.display = 'none'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL?.(url), REVOKE_DELAY_MS)
}
