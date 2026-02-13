(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-logview';

    const header = document.createElement('div');
    header.className = 'logview-header';

    const filter = document.createElement('input');
    filter.placeholder = 'Filter text...';
    filter.className = 'logview-filter';

    const runSelect = document.createElement('select');
    runSelect.className = 'logview-runs';

    const followWrap = document.createElement('label');
    followWrap.className = 'logview-follow';
    const follow = document.createElement('input');
    follow.type = 'checkbox';
    follow.checked = true;
    const followLabel = document.createElement('span');
    followLabel.textContent = 'Follow tail';
    followWrap.appendChild(follow);
    followWrap.appendChild(followLabel);

    const copyBtn = document.createElement('button');
    copyBtn.textContent = 'Copy';
    const clearBtn = document.createElement('button');
    clearBtn.textContent = 'Clear';

    header.appendChild(filter);
    header.appendChild(runSelect);
    header.appendChild(followWrap);
    header.appendChild(copyBtn);
    header.appendChild(clearBtn);

    const status = document.createElement('div');
    status.className = 'logview-status muted';
    status.textContent = 'Waiting for logs.';

    const list = document.createElement('div');
    list.className = 'logview-list';

    root.appendChild(header);
    root.appendChild(status);
    root.appendChild(list);

    const state = {
      entries: [],
      filter: '',
      run: 'all',
      follow: true,
    };

    function uniqueRuns(entries) {
      const out = new Set();
      for (const entry of entries) {
        if (entry.runId) out.add(entry.runId);
      }
      return Array.from(out).sort();
    }

    function updateRunOptions(entries) {
      const runs = uniqueRuns(entries);
      const current = runSelect.value || 'all';
      runSelect.innerHTML = '';
      const all = document.createElement('option');
      all.value = 'all';
      all.textContent = 'All runs';
      runSelect.appendChild(all);
      for (const runId of runs) {
        const opt = document.createElement('option');
        opt.value = runId;
        opt.textContent = runId;
        runSelect.appendChild(opt);
      }
      runSelect.value = runs.includes(current) ? current : 'all';
    }

    function applyFilters(entries) {
      const term = state.filter.toLowerCase();
      return entries.filter((entry) => {
        if (state.run !== 'all' && entry.runId !== state.run) return false;
        if (term && !entry.message.toLowerCase().includes(term)) return false;
        return true;
      });
    }

    function render() {
      const entries = applyFilters(state.entries);
      updateRunOptions(state.entries);
      list.innerHTML = '';
      if (!entries.length) {
        status.textContent = 'No matching logs.';
        return;
      }
      status.textContent = `${entries.length} log lines`;
      const frag = document.createDocumentFragment();
      const slice = entries.slice(-500);
      for (const entry of slice) {
        const row = document.createElement('div');
        row.className = `logview-row ${entry.level || 'info'}`;
        const time = document.createElement('div');
        time.className = 'logview-time';
        try {
          time.textContent = new Date(entry.ts).toLocaleTimeString();
        } catch {
          time.textContent = entry.ts || '';
        }
        const meta = document.createElement('div');
        meta.className = 'logview-meta';
        meta.textContent = `${entry.runId || '-'} ${entry.stage || ''}`.trim();
        const msg = document.createElement('div');
        msg.className = 'logview-message';
        msg.textContent = entry.message || '';
        row.appendChild(time);
        row.appendChild(meta);
        row.appendChild(msg);
        frag.appendChild(row);
      }
      list.appendChild(frag);
      if (state.follow) list.scrollTop = list.scrollHeight;
    }

    function loadInitial() {
      const api = window.Starky?.logs;
      if (!api || typeof api.getHistory !== 'function') {
        status.textContent = 'Log feed not available.';
        return;
      }
      state.entries = api.getHistory();
      render();
      if (typeof api.subscribe === 'function') {
        api.subscribe((entry) => {
          state.entries.push(entry);
          if (state.entries.length > 3000) state.entries.shift();
          render();
        });
      }
    }

    filter.addEventListener('input', () => {
      state.filter = filter.value.trim();
      render();
    });
    runSelect.addEventListener('change', () => {
      state.run = runSelect.value || 'all';
      render();
    });
    follow.addEventListener('change', () => {
      state.follow = follow.checked;
    });
    copyBtn.addEventListener('click', async () => {
      const entries = applyFilters(state.entries);
      const lines = entries.map((entry) => `${entry.ts} ${entry.level || 'info'} ${entry.runId || '-'} ${entry.stage || ''} ${entry.message || ''}`.trim());
      try {
        await navigator.clipboard.writeText(lines.join('\n'));
        if (window.Starky?.notify) window.Starky.notify('Log copied');
      } catch {
        if (window.Starky?.notify) window.Starky.notify('Copy failed');
      }
    });
    clearBtn.addEventListener('click', () => {
      if (window.Starky?.logs?.clear) {
        window.Starky.logs.clear();
        state.entries = window.Starky.logs.getHistory();
      } else {
        state.entries = [];
      }
      render();
    });

    loadInitial();
    return root;
  }

  if (window.Starky && window.Starky.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_logview',
      name: 'Starky Logview',
      onLoad: () => window.Starky.addPanel('Logview', panel()),
    });
  }
})();
