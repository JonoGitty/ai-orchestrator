(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-tools';
    const row = document.createElement('div');
    row.className = 'row';
    const btnList = document.createElement('button');
    btnList.textContent = 'Tools list';
    const btnScan = document.createElement('button');
    btnScan.textContent = 'Scan tools';
    const btnSetup = document.createElement('button');
    btnSetup.textContent = 'Setup tools';
    row.appendChild(btnList);
    row.appendChild(btnScan);
    row.appendChild(btnSetup);
    root.appendChild(row);
    btnList.addEventListener('click', () => window.Starky?.runPrompt?.('/tools list', { controller: 'hummingbird' }));
    btnScan.addEventListener('click', () => window.Starky?.runPrompt?.('/tools scan', { controller: 'hummingbird' }));
    btnSetup.addEventListener('click', () => window.Starky?.runPrompt?.('/tools setup', { controller: 'hummingbird' }));
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_tools',
      name: 'Starky Tools',
      onLoad: () => window.Starky.addPanel('Tools', panel()),
    });
  }
})();
