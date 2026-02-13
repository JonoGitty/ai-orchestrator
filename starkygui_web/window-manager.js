/**
 * Window Manager - manage running native apps as movable/resizable windows in the workbench
 */

const windowManager = {
  windows: new Map(), // hwnd -> { app, title, x, y, width, height, element }
  
  registerWindow(hwnd, appId, title) {
    console.log(`[WM] Register window: ${title} (HWND: ${hwnd})`);
    
    if (this.windows.has(hwnd)) {
      console.log(`[WM] Window already registered`);
      return;
    }
    
    // Create a window card in the manager
    const card = document.createElement('div');
    card.className = 'window-card';
    card.dataset.hwnd = hwnd;
    card.innerHTML = `
      <div class="window-card-header">
        <span class="window-title">${title}</span>
        <button class="window-close" data-hwnd="${hwnd}">×</button>
      </div>
      <div class="window-card-info">
        <div class="window-status">Running</div>
        <div class="window-controls">
          <button class="window-bring-front" data-hwnd="${hwnd}">Bring to Front</button>
          <button class="window-close-app" data-hwnd="${hwnd}">Close App</button>
        </div>
      </div>
    `;
    
    // Find or create window manager panel
    let managerPanel = document.getElementById('windowManagerPanel');
    if (!managerPanel) {
      managerPanel = this.createManagerPanel();
    }
    
    const list = managerPanel.querySelector('.window-list');
    list.appendChild(card);
    
    this.windows.set(hwnd, {
      app: appId,
      title: title,
      element: card,
      x: 0,
      y: 0,
      width: 0,
      height: 0,
    });
    
    // Add event listeners
    const closeBtn = card.querySelector('.window-close');
    closeBtn.addEventListener('click', () => this.closeWindowCard(hwnd));
    
    const bringFrontBtn = card.querySelector('.window-bring-front');
    bringFrontBtn.addEventListener('click', () => this.bringToFront(hwnd));
    
    const closeAppBtn = card.querySelector('.window-close-app');
    closeAppBtn.addEventListener('click', () => this.closeApp(hwnd));
  },
  
  closeWindowCard(hwnd) {
    const winInfo = this.windows.get(hwnd);
    if (winInfo && winInfo.element) {
      winInfo.element.remove();
    }
    this.windows.delete(hwnd);
  },
  
  async bringToFront(hwnd) {
    // Call Python to bring window to front
    if (state && state.host && state.host.focus_native_app) {
      const winInfo = this.windows.get(hwnd);
      if (winInfo) {
        await hostCall('focus_native_app', winInfo.app);
      }
    }
  },
  
  async closeApp(hwnd) {
    const winInfo = this.windows.get(hwnd);
    if (winInfo) {
      await hostCall('close_native_app', winInfo.app);
      this.closeWindowCard(hwnd);
    }
  },
  
  createManagerPanel() {
    const panel = createPanel('Window Manager', '');
    panel.id = 'windowManagerPanel';
    panel.dataset.panelKey = 'windowManager';
    panel.classList.add('panel-window-manager');
    
    const content = panel.querySelector('.panel-inner');
    if (content) {
      content.innerHTML = `
        <div class="section-title">Active Windows</div>
        <div class="window-list"></div>
      `;
    }
    
    panel.style.left = '20px';
    panel.style.top = '400px';
    panel.style.width = '300px';
    panel.style.height = '400px';
    
    canvas.appendChild(panel);
    state.panels.set('windowManager', panel);
    
    return panel;
  },
};

// Export for use in main.js
window.windowManager = windowManager;
