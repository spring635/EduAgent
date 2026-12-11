const GENERATION_IDEMPOTENCY_STORAGE_PREFIX = 'eduagent.generation.idempotency.v1'

export function createGenerationIdempotencyKey() {
  if (typeof globalThis.crypto?.randomUUID === 'function') {
    return globalThis.crypto.randomUUID()
  }

  const bytes = new Uint8Array(16)
  globalThis.crypto?.getRandomValues?.(bytes)
  if (bytes.every((value) => value === 0)) {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256)
    }
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, '0')).join('')
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join('-')
}

export function getOrCreateGenerationIdempotencyKey(scope: string) {
  const storageKey = scopedStorageKey(scope)
  const stored = readStorageValue(storageKey)
  if (stored) return stored

  const idempotencyKey = createGenerationIdempotencyKey()
  writeStorageValue(storageKey, idempotencyKey)
  return idempotencyKey
}

export function clearGenerationIdempotencyKey(
  scope: string,
  idempotencyKey: string,
) {
  const storageKey = scopedStorageKey(scope)
  if (readStorageValue(storageKey) !== idempotencyKey) return
  try {
    sessionStorage.removeItem(storageKey)
  } catch {
    // A successful server response is authoritative even if storage is blocked.
  }
}

function scopedStorageKey(scope: string) {
  return `${GENERATION_IDEMPOTENCY_STORAGE_PREFIX}:${scope}`
}

function readStorageValue(storageKey: string) {
  if (typeof sessionStorage === 'undefined') return null
  try {
    const value = sessionStorage.getItem(storageKey)
    return value && value.length >= 16 ? value : null
  } catch {
    return null
  }
}

function writeStorageValue(storageKey: string, value: string) {
  if (typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.setItem(storageKey, value)
  } catch {
    // In-memory callers still use the generated key for this request.
  }
}
