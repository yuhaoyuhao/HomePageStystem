export function isImeKey(event) {
  return event.isComposing || event.keyCode === 229
}

export function onPlainEnter(event, action) {
  if (event.key === 'Enter' && !isImeKey(event)) action()
}
