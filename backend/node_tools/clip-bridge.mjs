#!/usr/bin/env node
// clip-bridge.mjs: parse one fetched web page with defuddle + linkedom.
// Contract: docs 03 section 7.3. Requires Node 24 or later (package.json engines).
//
//   node clip-bridge.mjs --base-url=<final URL> --content-type=<Content-Type> \
//        --max-bytes=5242880  < page-bytes
//
// The Python side fetches the page (backend/core/safe_fetch.py); this script
// only parses. It makes no network request and writes no file.
//
// stdout: exactly one JSON object and a newline.
//   success: {"ok": true, url, title, author, published, description, site,
//             domain, language, wordCount, contentMarkdown,
//             metaTags: [{name, property, content}]}
//   failure: {"ok": false, "error": {code, message}}
// exit:    0 ok | 2 bad_input | 7 too_large | 9 no_content | 1 internal

import { parseArgs } from "node:util";
import { parseHTML } from "linkedom";
import { Defuddle } from "defuddle/node";

const EXIT_CODES = Object.freeze({
  internal: 1,
  bad_input: 2,
  too_large: 7,
  no_content: 9,
});
const DEFAULT_MAX_BYTES = 5 * 1024 * 1024;
const CHARSET_SNIFF_BYTES = 2048;
const FALLBACK_CHARSET = "utf-8";
const ALLOWED_PROTOCOLS = new Set(["http:", "https:"]);
const POSITIVE_INTEGER = /^[1-9][0-9]*$/;
const CHARSET_IN_CONTENT_TYPE = /charset\s*=\s*["']?([^\s;,"']+)/i;
const CHARSET_IN_META = /<meta[^>]+charset\s*=\s*["']?([^\s"';>/]+)/i;
// Images and formulas count as content even when the page has no words.
const MEDIA_ELEMENT = /<(img|picture|math)\b/i;
const BLOCKED_REQUEST_NOTICE = "clip-bridge: blocked network request";

class BridgeError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function blockNetwork() {
  const refuse = async () => {
    process.stderr.write(`${BLOCKED_REQUEST_NOTICE}\n`);
    throw new Error("network access is disabled in clip-bridge");
  };
  globalThis.fetch = refuse;
  return refuse;
}

function keepStdoutForResult() {
  // defuddle and its dependencies may log; stdout carries only the result.
  const toStderr = (...items) => console.error(...items);
  console.log = toStderr;
  console.info = toStderr;
  console.debug = toStderr;
}

function readOptions(argv) {
  let parsed;
  try {
    parsed = parseArgs({
      args: argv,
      options: {
        "base-url": { type: "string" },
        "content-type": { type: "string", default: "" },
        "max-bytes": { type: "string", default: String(DEFAULT_MAX_BYTES) },
      },
      strict: true,
      allowPositionals: false,
    });
  } catch (error) {
    throw new BridgeError("bad_input", error.message);
  }
  const values = parsed.values;
  return {
    baseUrl: checkBaseUrl(values["base-url"]),
    contentType: values["content-type"],
    maxBytes: checkMaxBytes(values["max-bytes"]),
  };
}

function checkBaseUrl(raw) {
  if (!raw) {
    throw new BridgeError("bad_input", "--base-url=<page URL> is required");
  }
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new BridgeError("bad_input", "--base-url is not a valid URL");
  }
  if (!ALLOWED_PROTOCOLS.has(url.protocol)) {
    throw new BridgeError("bad_input", `unsupported URL scheme ${url.protocol}`);
  }
  return url.href;
}

function checkMaxBytes(raw) {
  if (!POSITIVE_INTEGER.test(raw)) {
    throw new BridgeError("bad_input", "--max-bytes must be a positive integer");
  }
  return Number(raw);
}

async function readStdin(maxBytes) {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > maxBytes) {
      throw new BridgeError("too_large", `input larger than ${maxBytes} bytes`);
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function decoderFor(label) {
  if (!label) {
    return null;
  }
  try {
    return new TextDecoder(label.toLowerCase());
  } catch {
    return null; // unknown label: try the next source
  }
}

function decode(bytes, contentType) {
  // Charset order: Content-Type header, <meta charset>, then UTF-8.
  const head = new TextDecoder("latin1").decode(bytes.subarray(0, CHARSET_SNIFF_BYTES));
  const decoder =
    decoderFor(CHARSET_IN_CONTENT_TYPE.exec(contentType)?.[1]) ??
    decoderFor(CHARSET_IN_META.exec(head)?.[1]) ??
    new TextDecoder(FALLBACK_CHARSET);
  return decoder.decode(bytes);
}

function documentFrom(html) {
  const { document } = parseHTML(html);
  if (!document.documentElement) {
    throw new BridgeError("no_content", "input is not an HTML document");
  }
  // The same polyfills the defuddle CLI applies (dist/utils/linkedom-compat.js).
  if (!document.styleSheets) {
    document.styleSheets = [];
  }
  if (document.defaultView && !document.defaultView.getComputedStyle) {
    document.defaultView.getComputedStyle = () => ({ display: "" });
  }
  return document;
}

function text(value) {
  return typeof value === "string" ? value : "";
}

function metaTagsOf(tags) {
  if (!Array.isArray(tags)) {
    return [];
  }
  return tags.map((tag) => ({
    name: text(tag?.name),
    property: text(tag?.property),
    content: text(tag?.content),
  }));
}

function hasContent(result) {
  return result.wordCount > 0 || MEDIA_ELEMENT.test(text(result.content));
}

function successPayload(baseUrl, result) {
  // Cleaned HTML (content) and schemaOrgData are deliberately not returned.
  return {
    ok: true,
    url: baseUrl,
    title: text(result.title),
    author: text(result.author),
    published: text(result.published),
    description: text(result.description),
    site: text(result.site),
    domain: text(result.domain),
    language: text(result.language),
    wordCount: Number.isInteger(result.wordCount) ? result.wordCount : 0,
    contentMarkdown: text(result.contentMarkdown),
    metaTags: metaTagsOf(result.metaTags),
  };
}

async function parsePage(options, refuseFetch) {
  const html = decode(await readStdin(options.maxBytes), options.contentType);
  if (!html.trim()) {
    throw new BridgeError("no_content", "input is empty");
  }
  const result = await Defuddle(documentFrom(html), options.baseUrl, {
    separateMarkdown: true,
    useAsync: false, // no site extractor may call a third-party endpoint
    fetch: refuseFetch,
  });
  if (!hasContent(result)) {
    throw new BridgeError("no_content", "no content could be extracted");
  }
  return successPayload(options.baseUrl, result);
}

function failurePayload(error) {
  const code = error instanceof BridgeError ? error.code : "internal";
  const message = error instanceof Error ? error.message : String(error);
  return { payload: { ok: false, error: { code, message } }, exitCode: EXIT_CODES[code] };
}

async function main() {
  const refuseFetch = blockNetwork();
  keepStdoutForResult();
  let payload;
  let exitCode = 0;
  try {
    payload = await parsePage(readOptions(process.argv.slice(2)), refuseFetch);
  } catch (error) {
    ({ payload, exitCode } = failurePayload(error));
  }
  process.stdout.write(`${JSON.stringify(payload)}\n`);
  process.exitCode = exitCode;
}

await main();
