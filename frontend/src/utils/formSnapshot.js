import { computed, ref } from 'vue'

/**
 * 表单「改过没有」：打开表单时拍一张快照，之后和快照比。
 *
 * 弹窗靠它决定点遮罩 / 按 Esc 时要不要先问一句（DialogPanel 的 dirty）：
 * 手机上手指碰到弹窗外面，填了一半的退租、报修、档案就整份没了，而且找不回来。
 * 没改过的表单照常一碰就关，不多问。
 */
export function useFormSnapshot(source) {
  const read = () => JSON.stringify(typeof source === 'function' ? source() : source)
  const base = ref(null)
  const take = () => { base.value = read() }
  const clear = () => { base.value = null }
  const dirty = computed(() => base.value !== null && read() !== base.value)
  return { take, clear, dirty }
}
