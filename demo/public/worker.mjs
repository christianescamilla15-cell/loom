// The computer that dies: Python, the engine and its disk. The page ends it with terminate(), without a goodbye.
import { loadPyodide } from './python/pyodide.mjs';

const started = (async () => {
  const python = await loadPyodide({ indexURL: new URL('./python/', import.meta.url).href });
  python.unpackArchive(await (await fetch('./loom.zip')).arrayBuffer(), 'zip');
  return python;
})();

let stage = null;
onmessage = async ({ data }) => {
  if (data.answer) return void stage.answer(...data.answer);
  const python = await started;
  if (data.disk) python.FS.writeFile('loom.db', data.disk);
  const tell = (what, ...rest) => postMessage([what, ...(what === 'disk' ? [python.FS.readFile('loom.db')] : rest)]);
  stage = python.pyimport('stage').Stage(tell, data.start, data.pace);
  postMessage(['awake']);
  await stage.play(data.scriptToo);
};
started.then(() => postMessage(['ready']), (error) => postMessage(['broken', String(error)]));
