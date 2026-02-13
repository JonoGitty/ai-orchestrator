(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-dashboard';
    const btn = document.createElement('button');
    btn.textContent = 'Open Dashboard';
    root.appendChild(btn);
    btn.addEventListener('click', () => window.Starky?.runPrompt?.('/dashboard', { controller: 'hummingbird' }));
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_dashboard',
      name: 'Starky Dashboard',
      onLoad: () => window.Starky.addPanel('Dashboard', panel()),
    });
  }
})();
