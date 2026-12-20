import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

export const run = fileURLToPath(new URL('../../skills/yonder/scripts/run.py', import.meta.url));
export const python = execFileSync('python3', ['-I', '-c', 'import sys; print(sys.executable)'], {encoding: 'utf8'}).trim();

// Run the bundled client from outside the checkout, with only the trial member's state.
export function skillClient(root, who) {
  return (args, input = '') => execFileSync(python, ['-I', '-B', run, ...args], {
    cwd: root, input, encoding: 'utf8', timeout: 10000,
    env: {HOME: root, YONDER_HOME: `${root}/${who}`, YONDER_AUTO_INSTALL: '0'},
  });
}
