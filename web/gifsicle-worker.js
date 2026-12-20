/**
 * Dedicated Web Worker for gifsicle GIF optimization.
 *
 * Runs in a separate execution context from the main pipeline (Apache 2.0)
 * to maintain clear boundary separation — communication is solely via
 * "arms length" CLI arguments / outputs passed via postMessage, analogous 
 * to agent-log-gif's CLI usage of gifsicle via Python's subprocess.run().
 *
 * Message protocol:
 *   In:  {type: "optimize", gif: ArrayBuffer, args: string[]}
 *   Out: {type: "done", gif: ArrayBuffer, inputSize: number, outputSize: number}
 *        {type: "error", message: string}
 *
 * gifsicle by Eddie Kohler, released under the GNU GPL v2.
 * WASM build from gifsicle-bin (https://github.com/ysamlan/gifsicle-bin),
 * approach based on simonw/tools (https://github.com/simonw/tools/tree/main/lib/gifsicle).
 */

let wasmBinaryCache = null;
let scriptLoaded = false;

async function init() {
  if (scriptLoaded) return;

  importScripts("lib/gifsicle/gifsicle.js");

  const resp = await fetch("lib/gifsicle/gifsicle.wasm");
  if (!resp.ok) throw new Error(`Could not load gifsicle (HTTP ${resp.status}).`);
  wasmBinaryCache = await resp.arrayBuffer();

  scriptLoaded = true;
}

async function optimize(gifBuffer, args) {
  await init();

  const mod = await createGifsicle({
    wasmBinary: wasmBinaryCache,
    print: () => {},
    printErr: () => {},
  });

  mod.FS.writeFile("/input.gif", new Uint8Array(gifBuffer));

  const fullArgs = ["gifsicle", ...args, "-o", "/output.gif", "/input.gif"];
  const argv = mod._malloc((fullArgs.length + 1) * 4);
  const ptrs = [];
  for (let i = 0; i < fullArgs.length; i++) {
    const p = mod.stringToNewUTF8(fullArgs[i]);
    ptrs.push(p);
    mod.setValue(argv + i * 4, p, "i32");
  }
  mod.setValue(argv + fullArgs.length * 4, 0, "i32");

  try {
    const code = mod._run_gifsicle(fullArgs.length, argv);
    if (code !== 0) throw new Error(`gifsicle exited with code ${code}`);
  } finally {
    ptrs.forEach((p) => mod._free(p));
    mod._free(argv);
  }

  const bytes = mod.FS.readFile("/output.gif");
  if (bytes.byteLength >= gifBuffer.byteLength) return gifBuffer;

  // Decoders may accept a truncated file, so check the GIF trailer too.
  const header = String.fromCharCode(...bytes.subarray(0, 6));
  if ((header !== "GIF89a" && header !== "GIF87a") || bytes.at(-1) !== 0x3b) {
    throw new Error("Incomplete GIF output");
  }
  const preview = await createImageBitmap(new Blob([bytes], { type: "image/gif" }));
  preview.close();
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
}

onmessage = async (e) => {
  const { type, gif, args } = e.data;
  if (type !== "optimize") return;

  try {
    const inputSize = gif.byteLength;
    const resultBuf = await optimize(gif, args);

    postMessage(
      { type: "done", gif: resultBuf, inputSize, outputSize: resultBuf.byteLength },
      [resultBuf]
    );
  } catch (e) {
    postMessage({ type: "error", message: e.message || String(e) });
  }
};
