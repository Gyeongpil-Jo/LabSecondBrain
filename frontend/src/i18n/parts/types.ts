// Shared by every part file: the Korean object of a part is typed as its
// English object with the string literals widened, so a missing or extra key
// is a compile error (06 2.6).

/** The keys of T with any string values; nested objects are widened the same way. */
export type Widen<T> = { readonly [K in keyof T]: T[K] extends string ? string : Widen<T[K]> }
