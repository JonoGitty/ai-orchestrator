const { app, BrowserWindow } = require('electron');
const path = require('path');
const { spawn } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const BRIDGE = path.join(ROOT, 'orchestrator_bridge', 'server.py');
const WEB = path.join(ROOT, 'starkygui_web', 'index.html');

let bridgeProc = null;
let bridgeUrl = '';
let bridgeToken = '';

function startBridge() {
  return new Promise((resolve, reject) => {
    const python = process.env.PYTHON_EXECUTABLE || 'python3';
    bridgeProc = spawn(python, [BRIDGE], { cwd: ROOT, env: process.env });
    let timer = setTimeout(() => reject(new Error('Bridge timeout')), 10000);
    bridgeProc.stdout.setEncoding('utf8');
    bridgeProc.stdout.on('data', (chunk) => {
      const line = chunk.toString().trim();
      const match = line.match(/BRIDGE_READY port=(\d+) token=(\S+)/);
      if (match) {
        clearTimeout(timer);
        bridgeUrl = `http://127.0.0.1:${match[1]}`;
        bridgeToken = match[2];
        resolve();
      }
    });
    bridgeProc.stderr.setEncoding('utf8');
    bridgeProc.stderr.on('data', (d) => console.error('[bridge]', d.toString()));
  });
}

async function createWindow() {
  await startBridge();
  const win = new BrowserWindow({
    width: 1400,
    height: 900,
    backgroundColor: '#0b0f17',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js')
    }
  });
  const url = new URL(`file://${WEB}`);
  url.searchParams.set('bridge_url', bridgeUrl);
  url.searchParams.set('token', bridgeToken);
  win.loadURL(url.toString());
}

app.whenReady().then(createWindow);
app.on('window-all-closed', () => {
  if (bridgeProc) bridgeProc.kill();
  if (process.platform !== 'darwin') app.quit();
});
