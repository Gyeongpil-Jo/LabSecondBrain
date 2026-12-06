// The sha256 values this tab wrote last, per path. The editor uses them to tell
// its own saves and property patches from changes made on disk by others, so
// "디스크에서 갱신됨" (06 5.4 step 5) is only shown for the latter.

const MAX_REMEMBERED = 50

const written = new Map<string, string>()

export function rememberOwnWrite(path: string, sha256: string): void {
  written.delete(path)
  written.set(path, sha256)
  if (written.size > MAX_REMEMBERED) {
    const oldest = written.keys().next().value
    if (oldest !== undefined) written.delete(oldest)
  }
}

export function isOwnWrite(path: string, sha256: string): boolean {
  return written.get(path) === sha256
}
