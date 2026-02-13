(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-install';
    const input = document.createElement('input');
    input.placeholder = 'What do you want to install?';
    const btn = document.createElement('button');
    btn.textContent = 'Install via Starky';
    root.appendChild(input);
    root.appendChild(btn);
    btn.addEventListener('click', () => {
      const text = input.value.trim();
      if (!text) return;
      window.Starky?.runPrompt?.(`/installai ${text}`, { controller: 'hummingbird' });
    });
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_install',
      name: 'Starky Installer',
      onLoad: () => window.Starky.addPanel('Installer', panel()),
    });
  }
})();
