// Keep the synchronous cli(args, input, who) interface used by the journeys.
// The worker drains the Python process even for replies larger than a pipe buffer.
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {MessageChannel, Worker, isMainThread, receiveMessageOnPort, workerData} from 'node:worker_threads';

if (!isMainThread) {
  const {port, ready} = workerData;
  const child = spawn('python3', ['-m', 'tests.web.runner'], {stdio: ['pipe', 'pipe', 'inherit']});
  function reply(message) {
    port.postMessage(message);
    Atomics.store(ready, 0, 1);
    Atomics.notify(ready, 0);
  }
  createInterface({input: child.stdout}).on('line', line => reply(JSON.parse(line)));
  port.on('message', request => child.stdin.write(JSON.stringify(request) + '\n'));
  port.on('close', () => child.stdin.end());
  child.on('close', code => {
    reply({error: `Python runner exited (${code})`});
    port.close();
  });
}

export function commands() {
  const {port1, port2} = new MessageChannel();
  const ready = new Int32Array(new SharedArrayBuffer(4));
  const worker = new Worker(new URL(import.meta.url), {
    workerData: {port: port2, ready}, transferList: [port2],
  });
  function call(...request) {
    port1.postMessage(request);
    if (Atomics.wait(ready, 0, 0, 15000) === 'timed-out') throw Error('Python command timed out');
    Atomics.store(ready, 0, 0);
    const {error, result} = receiveMessageOnPort(port1).message;
    if (error) throw Error(error);
    return result;
  }
  const exited = new Promise(resolve => worker.once('exit', resolve));
  function close() {
    port1.close();
    return exited;
  }
  return {call, close};
}
