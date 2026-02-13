(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-browser';
    const input = document.createElement('input');
    input.placeholder = 'Search or paste URL';
    const btn = document.createElement('button');
    btn.textContent = 'Open in Starky browser';
    root.appendChild(input);
    root.appendChild(btn);
    btn.addEventListener('click', () => {
      const raw = input.value.trim();
      if (!raw) return;
      if (window.Starky?.openBrowser) window.Starky.openBrowser(raw);
    });
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_browser',
      name: 'Starky Browser',
      onLoad: () => window.Starky.addPanel('Browser', panel()),
    });
  }
})();
