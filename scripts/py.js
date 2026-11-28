const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const projectRoot = path.resolve(__dirname, '..');

// Prefer an explicit interpreter override, then the conventional virtualenvs
// (both `venv` and `.venv`), and finally the interpreter on PATH.
const candidates = [
  process.env.PYTHON,
  path.join(projectRoot, '.venv', 'Scripts', 'python.exe'),
  path.join(projectRoot, 'venv', 'Scripts', 'python.exe'),
  path.join(projectRoot, '.venv', 'bin', 'python'),
  path.join(projectRoot, 'venv', 'bin', 'python'),
  process.platform === 'win32' ? 'python' : 'python3',
  'python',
].filter(Boolean);

const py = candidates.find((candidate) => {
  if (path.isAbsolute(candidate)) return fs.existsSync(candidate);
  return true; // bare command names are resolved by the shell/PATH
});

const args = process.argv.slice(2);
const child = spawn(py, args, { stdio: 'inherit' });
child.on('exit', (code) => process.exit(code ?? 0));
