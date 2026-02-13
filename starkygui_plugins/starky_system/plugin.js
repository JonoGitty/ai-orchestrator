(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-system';
    const row1 = document.createElement('div');
    row1.className = 'row';
    const sysinfo = document.createElement('button');
    sysinfo.textContent = 'System info';
    const sysinfoFull = document.createElement('button');
    sysinfoFull.textContent = 'Full info';
    row1.appendChild(sysinfo);
    row1.appendChild(sysinfoFull);
    const row2 = document.createElement('div');
    row2.className = 'row';
    const dndOn = document.createElement('button');
    dndOn.textContent = 'DND on';
    const dndOff = document.createElement('button');
    dndOff.textContent = 'DND off';
    row2.appendChild(dndOn);
    row2.appendChild(dndOff);
    root.appendChild(row1);
    root.appendChild(row2);

    sysinfo.addEventListener('click', () => window.Starky?.runPrompt?.('/sysinfo', { controller: 'hummingbird' }));
    sysinfoFull.addEventListener('click', () => window.Starky?.runPrompt?.('/sysinfo full', { controller: 'hummingbird' }));
    dndOn.addEventListener('click', () => window.Starky?.runPrompt?.('/dnd on', { controller: 'hummingbird' }));
    dndOff.addEventListener('click', () => window.Starky?.runPrompt?.('/dnd off', { controller: 'hummingbird' }));
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_system',
      name: 'Starky System',
      onLoad: () => window.Starky.addPanel('System', panel()),
    });
  }
})();
