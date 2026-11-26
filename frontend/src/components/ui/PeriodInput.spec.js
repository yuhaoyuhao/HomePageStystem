import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../../test/nuxtUIStubs'

const messages = vi.hoisted(() => ({ warning: vi.fn(), success: vi.fn(), info: vi.fn(), error: vi.fn() }))
vi.mock('../../services/feedback', () => ({ notify: messages }))
vi.mock('../../utils/format', async (importOriginal) => ({ ...(await importOriginal()), periodStr: () => '2027-01' }))

const { default: PeriodInput } = await import('./PeriodInput.vue')

const typeInto = async (wrapper, text) => {
  const input = wrapper.findComponent({ name: 'Input' })
  input.vm.$emit('update:modelValue', text)
  input.vm.$emit('change')
  await flushPromises()
}

describe('PeriodInput 账期输入', () => {
  it('只写月份时年份由系统补：今年；比本月晚半年以上的是去年', async () => {
    const wrapper = mount(PeriodInput, { props: { modelValue: '2026-11' }, global: { stubs: nuxtUIStubs() } })
    await typeInto(wrapper, '2')
    expect(wrapper.emitted('change').at(-1)).toEqual(['2027-02'])
    await typeInto(wrapper, '12月')
    expect(wrapper.emitted('change').at(-1)).toEqual(['2026-12'])
    expect(messages.warning).not.toHaveBeenCalled()
  })

  it('认不出的写法提示怎么写，并留着原来的输入、标红，不清掉', async () => {
    const wrapper = mount(PeriodInput, { props: { modelValue: '2026-11' }, global: { stubs: nuxtUIStubs() } })
    await typeInto(wrapper, '下个月')
    expect(messages.warning).toHaveBeenCalledWith('请写年和月，例如 2026-09，或点右边的日历选')
    expect(wrapper.emitted('change')).toBeUndefined()
    const input = wrapper.findComponent({ name: 'Input' })
    expect(input.props('modelValue') ?? input.attributes('model-value')).toBe('下个月')
    expect(wrapper.vm.commit()).toBe(false)
  })
})
