import type { Json } from '@/api/types'
import { settingsTableClass } from '@/components/settings/styles'

function isObject(value: Json | undefined): value is { [key: string]: Json } {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** A scalar or a short list as plain text; anything nested falls back to JSON text. */
export function jsonText(value: Json | undefined): string {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value) && value.every((item) => item === null || typeof item !== 'object')) {
    return value.map((item) => jsonText(item)).join(', ')
  }
  return JSON.stringify(value)
}

/**
 * Draws a JSON value of the read-only rules (05 3.14: `rules` is `object`) as
 * plain tables: an array of objects becomes a table with one column per key,
 * an object a key/value table, anything else text. Nothing is interpreted as markup.
 */
export function JsonView({ value }: { value: Json | undefined }) {
  if (Array.isArray(value) && value.length > 0 && value.every((item) => isObject(item))) {
    const columns = [...new Set(value.flatMap((item) => (isObject(item) ? Object.keys(item) : [])))]
    return (
      <div className="overflow-auto">
        <table className={`${settingsTableClass} w-full text-xs`}>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column} scope="col" className="font-mono">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {value.map((item, index) => (
              <tr key={index}>
                {columns.map((column) => (
                  <td key={column} className="align-top">
                    {isObject(item) && (isObject(item[column]) || Array.isArray(item[column])) ? (
                      <JsonView value={item[column]} />
                    ) : (
                      <span className="font-mono">{isObject(item) ? jsonText(item[column]) : ''}</span>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }
  if (isObject(value)) {
    return (
      <table className={`${settingsTableClass} w-full text-xs`}>
        <tbody>
          {Object.entries(value).map(([key, item]) => (
            <tr key={key}>
              <th scope="row" className="w-48 text-left font-mono font-normal text-muted">
                {key}
              </th>
              <td>
                {isObject(item) || Array.isArray(item) ? (
                  <JsonView value={item} />
                ) : (
                  <span className="font-mono">{jsonText(item)}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  return <span className="font-mono text-xs">{jsonText(value)}</span>
}
