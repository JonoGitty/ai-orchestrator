(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-about';
    const frame = document.createElement('iframe');
    frame.title = 'StarkyGUI About';
    frame.src = '/starkyplugins/starky_about/about.html';
    root.appendChild(frame);
    return root;
  }

  if (window.Starky?.registerPlugin) {
    const plugin = {
      id: 'starky_about',
      name: 'About',
      onLoad: () => {
        const existing = document.querySelector('[data-panel-key="plugin_about"]');
        if (existing) {
          existing.style.display = '';
          return;
        }
        window.Starky.addPanel('About', panel());
      },
    };
    window.Starky.registerPlugin(plugin);
  }
})();
