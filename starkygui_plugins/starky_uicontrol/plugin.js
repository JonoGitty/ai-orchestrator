(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-uicontrol';
    const status = document.createElement('div');
    status.className = 'status';
    status.textContent = 'UI control ready for Starky panels.';
    const row1 = document.createElement('div');
    row1.className = 'row';
    const btnStatus = document.createElement('button');
    btnStatus.textContent = 'Status';
    const btnSetup = document.createElement('button');
    btnSetup.textContent = 'Setup';
    row1.appendChild(btnStatus);
    row1.appendChild(btnSetup);
    const row2 = document.createElement('div');
    row2.className = 'row';
    const input = document.createElement('input');
    input.placeholder = 'Click text or type text';
    const btnClick = document.createElement('button');
    btnClick.textContent = 'Click text';
    const btnType = document.createElement('button');
    btnType.textContent = 'Type text';
    row2.appendChild(input);
    row2.appendChild(btnClick);
    row2.appendChild(btnType);
    const rowTarget = document.createElement('div');
    rowTarget.className = 'row';
    const targetSelect = document.createElement('select');
    const targetRefresh = document.createElement('button');
    targetRefresh.textContent = 'Targets';
    rowTarget.appendChild(targetSelect);
    rowTarget.appendChild(targetRefresh);
    const row3 = document.createElement('div');
    row3.className = 'row';
    const gridInput = document.createElement('input');
    gridInput.placeholder = 'Grid cell (e.g. B3)';
    const btnGridOn = document.createElement('button');
    btnGridOn.textContent = 'Grid On';
    const btnGridOff = document.createElement('button');
    btnGridOff.textContent = 'Grid Off';
    const btnGridClick = document.createElement('button');
    btnGridClick.textContent = 'Click Cell';
    const btnGridFine = document.createElement('button');
    btnGridFine.textContent = 'Fine';
    const btnGridMed = document.createElement('button');
    btnGridMed.textContent = 'Med';
    const btnGridCoarse = document.createElement('button');
    btnGridCoarse.textContent = 'Coarse';
    const btnGridZoom = document.createElement('button');
    btnGridZoom.textContent = 'Zoom Cell';
    const btnGridZoomOff = document.createElement('button');
    btnGridZoomOff.textContent = 'Zoom Off';
    row3.appendChild(gridInput);
    row3.appendChild(btnGridOn);
    row3.appendChild(btnGridOff);
    row3.appendChild(btnGridClick);
    row3.appendChild(btnGridFine);
    row3.appendChild(btnGridMed);
    row3.appendChild(btnGridCoarse);
    row3.appendChild(btnGridZoom);
    row3.appendChild(btnGridZoomOff);
    root.appendChild(status);
    root.appendChild(row1);
    root.appendChild(row2);
    root.appendChild(rowTarget);
    root.appendChild(row3);

    btnStatus.addEventListener('click', async () => {
      const info = window.Starky?.uiGrid?.status?.();
      if (!info) {
        status.textContent = 'UI grid status unavailable.';
        return;
      }
      const zoom = info.zoom ? `zoom ${info.zoom.cols}x${info.zoom.rows}` : 'no zoom';
      const target = info.targetLabel ? ` @ ${info.targetLabel}` : '';
      status.textContent = `Grid ${info.enabled ? 'on' : 'off'}${target} (${info.cols}x${info.rows}, target ${info.targetCell}px, ${zoom}).`;
    });
    btnSetup.addEventListener('click', async () => {
      if (window.Starky?.runPrompt) {
        await window.Starky.runPrompt('setup ui control', { controller: 'hummingbird' });
      }
    });
    btnClick.addEventListener('click', async () => {
      const text = input.value.trim();
      if (!text) return;
      if (window.Starky?.runPrompt) {
        await window.Starky.runPrompt(`/sparrow ui click-text ${text}`, { controller: 'sparrow' });
      }
    });
    btnType.addEventListener('click', async () => {
      const text = input.value.trim();
      if (!text) return;
      if (window.Starky?.runPrompt) {
        await window.Starky.runPrompt(`/sparrow ui type \"${text}\"`, { controller: 'sparrow' });
      }
    });
    btnGridOn.addEventListener('click', () => {
      window.Starky?.uiGrid?.enable?.();
      status.textContent = 'Grid on.';
    });
    btnGridOff.addEventListener('click', () => {
      window.Starky?.uiGrid?.disable?.();
      status.textContent = 'Grid off.';
    });
    btnGridClick.addEventListener('click', () => {
      const cell = gridInput.value.trim();
      if (!cell) return;
      const ok = window.Starky?.uiGrid?.click?.(cell, 0.5, 0.5);
      status.textContent = ok ? `Clicked ${cell}` : `Click failed: ${cell}`;
    });
    btnGridFine.addEventListener('click', () => {
      window.Starky?.uiGrid?.density?.(80);
      status.textContent = 'Grid: fine';
    });
    btnGridMed.addEventListener('click', () => {
      window.Starky?.uiGrid?.density?.(120);
      status.textContent = 'Grid: medium';
    });
    btnGridCoarse.addEventListener('click', () => {
      window.Starky?.uiGrid?.density?.(170);
      status.textContent = 'Grid: coarse';
    });
    btnGridZoom.addEventListener('click', () => {
      const cell = gridInput.value.trim();
      if (!cell) return;
      const ok = window.Starky?.uiGrid?.zoom?.(cell, 6, 6);
      status.textContent = ok ? `Zoomed ${cell}` : `Zoom failed: ${cell}`;
    });
    btnGridZoomOff.addEventListener('click', () => {
      window.Starky?.uiGrid?.zoomOff?.();
      status.textContent = 'Zoom off';
    });

    const refreshTargets = () => {
      const targets = window.Starky?.uiGrid?.targets?.() || [];
      const current = window.Starky?.uiGrid?.target?.() || 'canvas';
      targetSelect.innerHTML = '';
      for (const t of targets) {
        const opt = document.createElement('option');
        opt.value = t.id;
        opt.textContent = t.label || t.id;
        targetSelect.appendChild(opt);
      }
      targetSelect.value = current;
    };
    targetSelect.addEventListener('change', () => {
      const val = targetSelect.value;
      window.Starky?.uiGrid?.setTarget?.(val);
      status.textContent = `Grid target: ${targetSelect.options[targetSelect.selectedIndex]?.text || val}`;
    });
    targetRefresh.addEventListener('click', refreshTargets);
    refreshTargets();
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_uicontrol',
      name: 'Starky UI Control',
      onLoad: () => window.Starky.addPanel('UI Control', panel()),
    });
  }
})();
