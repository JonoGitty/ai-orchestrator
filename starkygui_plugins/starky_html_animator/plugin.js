(() => {
  const DEFAULT_PORT = 5178;
  const APP_SLUG = 'html-animator';

  function isWindows() {
    const ua = navigator.userAgent || '';
    return /Windows/i.test(ua);
  }

  function joinPath(base, parts) {
    const useBackslash = base.includes('\\');
    const sep = useBackslash ? '\\' : '/';
    const cleanBase = base.replace(/[\\/]+$/, '');
    const cleanParts = parts.map((p) => String(p || '').replace(/^[\\/]+|[\\/]+$/g, ''));
    return [cleanBase, ...cleanParts].filter(Boolean).join(sep);
  }

  function waitForBaseDir() {
    return new Promise((resolve) => {
      const tick = () => {
        const base = window.Starky?.getBaseDir?.() || '';
        if (base) return resolve(base);
        setTimeout(tick, 200);
      };
      tick();
    });
  }

  function buildRunCommand(port) {
    const installAndRun = `npm install && node server/index.js --port ${port}`;
    if (!isWindows()) return installAndRun;
    const nodePaths = [
      '%ProgramFiles%\\nodejs',
      '%ProgramFiles(x86)%\\nodejs',
      '%LocalAppData%\\Programs\\nodejs',
    ].join(';');
    return `set "PATH=${nodePaths};%PATH%"&& ${installAndRun}`;
  }

  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-html-animator';

    const header = document.createElement('div');
    header.className = 'sha-header';

    const titleWrap = document.createElement('div');
    titleWrap.innerHTML = `<div class="sha-title">HTML Animator</div><div class="sha-subtitle">Native Starky plugin</div>`;

    const actions = document.createElement('div');
    actions.className = 'sha-actions';
    actions.setAttribute('data-starky-help-section', 'HTML Animator controls');
    const startBtn = document.createElement('button');
    startBtn.textContent = 'Start';
    startBtn.setAttribute('data-starky-help', 'Install dependencies and start the animator server');
    const stopBtn = document.createElement('button');
    stopBtn.textContent = 'Stop';
    stopBtn.setAttribute('data-starky-help', 'Stop the animator server');
    const reloadBtn = document.createElement('button');
    reloadBtn.textContent = 'Reload';
    reloadBtn.setAttribute('data-starky-help', 'Reload the embedded animator UI');
    const helpBtn = document.createElement('button');
    helpBtn.textContent = 'Help';
    helpBtn.setAttribute('data-starky-help', 'Open Help for HTML Animator');
    actions.appendChild(startBtn);
    actions.appendChild(stopBtn);
    actions.appendChild(reloadBtn);
    actions.appendChild(helpBtn);

    header.appendChild(titleWrap);
    header.appendChild(actions);

    const status = document.createElement('div');
    status.className = 'sha-status';
    status.textContent = 'Idle';

    const frameWrap = document.createElement('div');
    frameWrap.className = 'sha-frame';
    const frame = document.createElement('iframe');
    frame.title = 'HTML Animator';
    frameWrap.appendChild(frame);

    root.appendChild(header);
    root.appendChild(status);
    root.appendChild(frameWrap);

    let current = {
      port: 0,
      running: false,
      baseDir: '',
      appDir: '',
    };

    function setStatus(text) {
      status.textContent = text || '';
      if (window.Starky?.notify) window.Starky.notify(text);
    }

    async function ensureAppDir() {
      if (current.appDir) return current.appDir;
      current.baseDir = await waitForBaseDir();
      current.appDir = joinPath(current.baseDir, ['starkygui_apps', 'SAVED', APP_SLUG]);
      return current.appDir;
    }

    async function waitForServer(url, timeoutMs = 30000) {
      const start = Date.now();
      while (Date.now() - start < timeoutMs) {
        try {
          await fetch(url, { mode: 'no-cors' });
          return true;
        } catch {}
        await new Promise((r) => setTimeout(r, 700));
      }
      return false;
    }

    async function start() {
      if (current.running) return;
      const appDir = await ensureAppDir();
      const port = (await window.Starky?.requestFreePort?.()) || DEFAULT_PORT;
      const runCmd = buildRunCommand(port);
      if (!window.Starky?.launchLocalServer) {
        setStatus('Host runner not available.');
        return;
      }
      current.port = port;
      current.running = true;
      setStatus('Installing/starting HTML Animator…');
      window.Starky.launchLocalServer({ path: appDir, runCmd, port });
      const url = `http://127.0.0.1:${port}`;
      const ready = await waitForServer(url, 45000);
      if (ready) {
        frame.src = url;
        setStatus('HTML Animator ready.');
      } else {
        setStatus('Failed to start. Ensure Node/npm are installed.');
      }
    }

    async function stop() {
      if (!current.running) return;
      const appDir = await ensureAppDir();
      if (window.Starky?.stopLocalServer) {
        window.Starky.stopLocalServer(appDir);
      }
      current.running = false;
      setStatus('Stopped.');
    }

    startBtn.addEventListener('click', start);
    stopBtn.addEventListener('click', stop);
    reloadBtn.addEventListener('click', () => {
      if (frame.src) frame.src = frame.src;
    });
    helpBtn.addEventListener('click', () => {
      window.Starky?.openHelp?.({
        targetKey: 'plugin_html_animator',
        question: 'Help me use HTML Animator inside StarkyGUI.',
        autoRun: false,
      });
    });

    setTimeout(() => start(), 0);
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_html_animator',
      name: 'Starky HTML Animator',
      onLoad: () => window.Starky.addPanel('HTML Animator', panel()),
    });
  }
})();
