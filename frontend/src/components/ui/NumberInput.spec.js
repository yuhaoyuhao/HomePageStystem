import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import InputNumber from '@nuxt/ui/components/InputNumber.vue'

const mountNumber = (props, initial = null) => {
  const Harness = defineComponent({
    name: 'RealInputNumberHarness',
    setup() {
      const model = ref(initial)
      return { model }
    },
    render() {
      return h(InputNumber, {
        ...props,
        increment: false,
        decrement: false,
        modelValue: this.model,
        'onUpdate:modelValue': (value) => { this.model = value },
      })
    },
  })
  return mount(Harness, { attachTo: document.body })
}

const inputOf = (wrapper) => wrapper.find('input')

describe('Nuxt UI InputNumber 真实控件', () => {
  it('粗步长不吸附：手输 100 和 123.45，失焦后 model 与显示值保持原样', async () => {
    const wrapper = mountNumber({ min: 0.01, step: 100, stepSnapping: false, formatOptions: { minimumFractionDigits: 2, maximumFractionDigits: 2 } })
    const input = inputOf(wrapper)

    await input.setValue('100')
    await input.trigger('blur')
    await flushPromises()
    expect(wrapper.vm.model).toBe(100)
    expect(input.element.value).toBe('100.00')

    await input.setValue('123.45')
    await input.trigger('blur')
    await flushPromises()
    expect(wrapper.vm.model).toBe(123.45)
    expect(input.element.value).toBe('123.45')
    wrapper.unmount()
  })

  it('保留最小金额、两位读数和最大值约束', async () => {
    const payment = mountNumber({ min: 0.01, max: 99999999.99, step: 100, stepSnapping: false, formatOptions: { minimumFractionDigits: 2, maximumFractionDigits: 2 } })
    const paymentInput = inputOf(payment)
    await paymentInput.setValue('0')
    await paymentInput.trigger('blur')
    await flushPromises()
    expect(payment.vm.model).toBe(0.01)
    expect(paymentInput.element.value).toBe('0.01')
    payment.unmount()

    const meter = mountNumber({ min: 0, max: 9999999999.99, step: 0.01, stepSnapping: false, formatOptions: { minimumFractionDigits: 2, maximumFractionDigits: 2 } })
    const meterInput = inputOf(meter)
    await meterInput.setValue('123.45')
    await meterInput.trigger('blur')
    await flushPromises()
    expect(meter.vm.model).toBe(123.45)
    expect(meterInput.element.value).toBe('123.45')

    await meterInput.setValue('10000000000')
    await meterInput.trigger('blur')
    await flushPromises()
    expect(meter.vm.model).toBe(9999999999.99)
    expect(meterInput.element.value).toBe('9,999,999,999.99')
    meter.unmount()
  })
})
