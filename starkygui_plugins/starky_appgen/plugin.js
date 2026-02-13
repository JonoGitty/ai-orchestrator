(() => {
  function buildAppGenPrompt(text) {
    const guidance = [
      'Starky requirements:',
      '- Fit well inside a movable Starky panel (responsive layout).',
      '- Add help hints to key controls using data-starky-help and data-starky-help-section attributes.',
      '- Avoid new browser windows; support multiple panels instead when needed.',
      '- Prefer explicit button labels and predictable ids/classes.',
    ].join('\n');
    return `${text}\n\n${guidance}`;
  }

  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-appgen';
    const prompt = document.createElement('textarea');
    prompt.placeholder = 'Describe the app you want Starky to build...';
    prompt.setAttribute('data-starky-help', 'Describe the app you want Starky to generate');
    const row = document.createElement('div');
    row.className = 'row';
    const btn = document.createElement('button');
    btn.textContent = 'Generate in Starky';
    btn.setAttribute('data-starky-help', 'Submit the app generation request');
    const openApps = document.createElement('button');
    openApps.textContent = 'App Library';
    openApps.setAttribute('data-starky-help', 'Open the Starky app library');
    const helpBtn = document.createElement('button');
    helpBtn.textContent = 'Help';
    helpBtn.setAttribute('data-starky-help', 'Open Help for app generation');
    const status = document.createElement('div');
    status.className = 'status';
    status.textContent = 'Ready.';
    row.appendChild(btn);
    row.appendChild(openApps);
    row.appendChild(helpBtn);
    root.appendChild(prompt);
    root.appendChild(row);
    root.appendChild(status);
    btn.addEventListener('click', async () => {
      const text = prompt.value.trim();
      if (!text) return;
      status.textContent = 'Submitting StarkyAppGen...';
      if (window.Starky && window.Starky.runPrompt) {
        const fullPrompt = buildAppGenPrompt(text);
        await window.Starky.runPrompt(`/appgen --auto ${fullPrompt}`, { controller: 'classic', ui_target: 'starky' });
        status.textContent = 'Submitted. Check run panel.';
        if (window.Starky.notify) window.Starky.notify('StarkyAppGen submitted');
      } else {
        status.textContent = 'Starky runtime not ready.';
      }
    });
    openApps.addEventListener('click', () => {
      if (window.Starky && window.Starky.openApps) window.Starky.openApps();
    });
    helpBtn.addEventListener('click', () => {
      window.Starky?.openHelp?.({
        targetKey: 'plugin_starkyappgen',
        question: 'Help me write a good Starky app generation prompt and make it Help-compatible.',
        autoRun: false,
      });
    });
    return root;
  }

  if (window.Starky && window.Starky.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_appgen',
      name: 'StarkyAppGen',
      onLoad: () => window.Starky.addPanel('StarkyAppGen', panel()),
    });
  }
})();
