/** Load report errors: code, file and the loader's text (profile errors have no message catalogue, 01 1.2). */
export function ProfileErrors({ errors }: { errors: readonly { code: string; path: string; message: string }[] }) {
  return (
    <ul className="flex flex-col gap-1 rounded-md border border-critical/40 bg-critical/5 px-3 py-2 text-xs">
      {errors.map((error, index) => (
        <li key={`${error.code}:${error.path}:${index}`}>
          <span className="font-mono text-critical">{error.code}</span>
          {error.path !== '' && <span className="ml-2 font-mono text-muted">{error.path}</span>}
          <span className="ml-2">{error.message}</span>
        </li>
      ))}
    </ul>
  )
}
