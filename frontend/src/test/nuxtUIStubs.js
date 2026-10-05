import { defineComponent, h } from 'vue'

export const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
export const slotStub = name => defineComponent({
  name, inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => h('div', attrs, Object.values(slots).flatMap(slot => slot?.() || [])) },
})
export const noopStub = (name = 'NoopStub') => defineComponent({ name, setup: () => () => null })
export const buttonStub = defineComponent({
  name: 'UButton', inheritAttrs: false, props: { loading: Boolean, disabled: Boolean },
  setup(props, { attrs, slots }) { return () => h('button', { ...attrs, disabled: props.loading || props.disabled }, slots.default?.() || attrs.label) },
})
function inputStub(name, numeric = false) {
  return defineComponent({
    name, inheritAttrs: false, props: { modelValue: { default: '' }, type: { default: numeric ? 'number' : 'text' }, disabled: Boolean, min: { default: undefined }, max: { default: undefined }, step: { default: undefined }, formatOptions: { default: undefined } },
    emits: ['update:modelValue', 'change', 'blur'],
    setup(props, { attrs, emit }) {
      return () => h(name === 'UTextarea' ? 'textarea' : 'input', {
        ...attrs, value: props.modelValue ?? '', type: props.type, disabled: props.disabled, min: props.min, max: props.max, step: props.step,
        onInput: event => emit('update:modelValue', numeric ? (event.target.value === '' ? null : Number(event.target.value)) : event.target.value),
        onChange: event => emit('change', event), onBlur: event => emit('blur', event),
      })
    },
  })
}
const selectStub = defineComponent({
  name: 'USelect', inheritAttrs: false, props: { modelValue: { default: null }, items: { default: () => [] }, disabled: Boolean },
  emits: ['update:modelValue', 'change'],
  setup(props, { attrs, emit }) {
    return () => h('select', { ...attrs, value: props.modelValue, disabled: props.disabled, onChange: event => {
      const item = props.items.flat().find(item => String(item?.value ?? item) === event.target.value)
      const value = item && typeof item === 'object' ? item.value : item
      emit('update:modelValue', value); emit('change', value)
    } }, props.items.flat().map(item => h('option', { value: item?.value ?? item }, item?.label ?? item)))
  },
})
const dialogStub = defineComponent({
  name: 'DialogPanel', inheritAttrs: false, props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots, attrs }) { return () => props.modelValue ? h('section', { ...attrs, role: 'dialog', 'aria-label': props.title }, [slots.default?.(), slots.footer?.()]) : null },
})
const tableStub = defineComponent({
  name: 'DataTable', props: { rows: { default: () => [] }, columns: { default: () => [] }, footerRow: { default: null } },
  setup(props, { slots, attrs }) {
    return () => h('table', attrs, [
      h('tbody', props.rows.map((row, index) => h('tr', { key: row.id ?? index },
        props.columns.map(column => h('td', slots[column.key]?.({ row, index }) || String(row[column.key] ?? '')))))),
      props.footerRow === null ? null : h('tfoot', [h('tr', props.columns.map(column => h('th', String(props.footerRow[column.key] ?? ''))))]),
    ])
  },
})
const checkboxStub = defineComponent({
  name: 'UCheckbox', props: { modelValue: Boolean, label: String, disabled: Boolean }, emits: ['update:modelValue'],
  setup(props, { emit }) { return () => h('label', [h('input', { type: 'checkbox', checked: props.modelValue, disabled: props.disabled, onChange: event => emit('update:modelValue', event.target.checked) }), props.label]) },
})
const aliases = {
  Button: buttonStub, Input: inputStub('Input'), Textarea: inputStub('Textarea'), InputNumber: inputStub('InputNumber', true),
  Select: selectStub, SelectMenu: selectStub, FormField: slotStub('FormField'), Checkbox: checkboxStub,
  Icon: noopStub('Icon'), Skeleton: noopStub('Skeleton'), Tooltip: slotStub('Tooltip'), Badge: slotStub('Badge'), Alert: slotStub('Alert'), Progress: noopStub('Progress'),
}
export const nuxtUIStubs = (overrides = {}) => ({
  ...aliases,
  UButton: buttonStub, UInput: inputStub('UInput'), UTextarea: inputStub('UTextarea'), UInputNumber: inputStub('UInputNumber', true),
  USelect: selectStub, USelectMenu: selectStub, UFormField: slotStub('UFormField'), UCheckbox: checkboxStub,
  UIcon: noopStub('UIcon'), USkeleton: noopStub('USkeleton'), UTooltip: slotStub('UTooltip'),
  UBadge: slotStub('UBadge'), UAlert: slotStub('UAlert'), UProgress: noopStub('UProgress'),
  DataTable: tableStub, DialogPanel: dialogStub,
  ...overrides,
})
