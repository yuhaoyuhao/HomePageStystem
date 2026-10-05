export const uiOptions = {
  dts: false,
  autoImport: false,
  colorMode: false,
  components: { dts: false },
  icon: { clientBundle: { scan: true, sizeLimitKb: 256 } },
  ui: {
    colors: { primary: 'petrol', neutral: 'slate' },
    button: { slots: { base: 'app-button' }, defaultVariants: { size: 'lg' } },
    input: { slots: { base: 'app-input', root: 'app-input-root' }, defaultVariants: { size: 'lg' } },
    textarea: { slots: { base: 'app-input app-textarea' }, defaultVariants: { size: 'lg' } },
    inputNumber: { slots: { base: 'app-input app-input-number', root: 'app-input-root app-input-number-root' }, defaultVariants: { size: 'lg' } },
    select: { slots: { base: 'app-select' }, defaultVariants: { size: 'lg' } },
    selectMenu: { slots: { base: 'app-select' }, defaultVariants: { size: 'lg' } },
    formField: { slots: { label: 'app-field-label', error: 'app-field-error', description: 'app-field-description' } },
  },
}
