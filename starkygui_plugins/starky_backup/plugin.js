(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-backup';
    const row = document.createElement('div');
    row.className = 'row';
    const now = document.createElement('button');
    now.textContent = 'Backup now';
    const nightly = document.createElement('button');
    nightly.textContent = 'Install nightly backup';
    row.appendChild(now);
    row.appendChild(nightly);
    root.appendChild(row);
    now.addEventListener('click', () => window.Starky?.runPrompt?.('/backup', { controller: 'hummingbird' }));
    nightly.addEventListener('click', () => window.Starky?.runPrompt?.('/install-nightly-backup', { controller: 'hummingbird' }));
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_backup',
      name: 'Starky Backup',
      onLoad: () => window.Starky.addPanel('Backup', panel()),
    });
  }
})();
