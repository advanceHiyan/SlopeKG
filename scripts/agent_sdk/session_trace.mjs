import { createReadStream } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { pipeline } from 'node:stream/promises';
import { pathToFileURL } from 'node:url';
import { createZstdDecompress } from 'node:zlib';
import { visibleTraceEvent } from './trace_events.mjs';

const [modules, filename, sessionId] = process.argv.slice(2);
const requireRuntime = createRequire(path.join(modules, '..', 'package.json'));
const { decodeStorageRecord } = await import(pathToFileURL(requireRuntime.resolve('@deepseek-ai/dsh-session')));
const input = createReadStream(filename);
const stream = filename.endsWith('.zstd') ? createZstdDecompress() : input;
const decoding = stream === input ? Promise.resolve() : pipeline(input, stream);
// Attach a rejection handler immediately while readline consumes the stream.
decoding.catch(() => {});
let header = false;
let sequence = 0;
for await (const line of createInterface({ input: stream, crlfDelay: Infinity })) {
  const value = JSON.parse(line);
  if (!header) {
    if (value.type !== 'session' || value.id !== sessionId) throw Error('DSH session identity mismatch');
    header = true;
    continue;
  }
  for (const event of decodeStorageRecord(value)) {
    if (event.seq !== sequence++) throw Error('DSH session event sequence is incomplete');
    if (visibleTraceEvent(event)) process.stdout.write(JSON.stringify(event) + '\n');
  }
}
await decoding;
if (!header) throw Error('DSH session header is missing');
