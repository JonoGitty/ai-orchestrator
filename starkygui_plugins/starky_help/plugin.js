(() => {
  const SYSTEM_PANEL_KEYS = new Set([
    'runs',
    'approvals',
    'starky',
    'hummingbird',
    'plugins',
    'workspace',
    'help',
    'about',
  ]);
  const MAX_SNAPSHOT_CHARS = 120000;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function pickDefaultPanel(panels) {
    if (!Array.isArray(panels) || !panels.length) return '';
    const visible = panels.filter((p) => p && p.visible);
    const preferred = visible.find((p) => !SYSTEM_PANEL_KEYS.has(p.key));
    if (preferred) return preferred.key;
    return (visible[0] || panels[0]).key || '';
  }

  function describeContext(ctx) {
    if (!ctx) return 'No panel context available.';
    const parts = [];
    parts.push(`Panel: ${ctx.title || ctx.key}`);
    if (ctx.rect) {
      parts.push(
        `Rect: ${ctx.rect.left},${ctx.rect.top} ${ctx.rect.width}x${ctx.rect.height}`
      );
    }
    if (ctx.app) {
      parts.push(`App: ${ctx.app.name || ctx.app.id}`);
      if (ctx.app.last_url) parts.push(`URL: ${ctx.app.last_url}`);
    }
    if (ctx.native) {
      parts.push(`Native: ${ctx.native.name || ctx.native.id} (${ctx.native.status || 'unknown'})`);
    }
    if (ctx.hints && ctx.hints.length) {
      parts.push(`Hints: ${ctx.hints.slice(0, 8).join(' | ')}`);
    }
    return parts.join('\n');
  }

  function buildHelpPrompt({ ctx, question, hints, snapshotUrl }) {
    const hintLines = (hints || []).map((h) => `- ${h}`).join('\n') || '- (none)';
    let snapshotBlock = '';
    if (snapshotUrl) {
      const safe = snapshotUrl.length > MAX_SNAPSHOT_CHARS
        ? `${snapshotUrl.slice(0, MAX_SNAPSHOT_CHARS)}\n... (snapshot truncated)`
        : snapshotUrl;
      snapshotBlock = `\nWorkbench snapshot (data URL, may be truncated):\n${safe}\n`;
    }
    const panelInfo = ctx ? JSON.stringify(ctx, null, 2) : '{}';
    return [
      'You are Sparrow inside StarkyGUI. The user wants hands-on guidance for what they are doing right now.',
      'Respond with short, practical, step-by-step instructions tailored to the selected panel/app.',
      'Prefer numbered steps and include exact button/label names when possible.',
      'When useful, include 1-3 suggested /sparrow commands the user can run next.',
      'Avoid destructive actions unless the user explicitly asks for them.',
      '',
      `User question:\n${question || 'Help me understand what I can do here.'}`,
      '',
      'Selected panel context (JSON):',
      panelInfo,
      '',
      'Panel help hints:',
      hintLines,
      snapshotBlock,
    ].join('\n');
  }

  function panel() {
    const root = el('div', 'starky-help');

    const header = el('div', 'sh-header');
    const titleWrap = el('div', 'sh-titlewrap');
    titleWrap.appendChild(el('div', 'sh-title', 'Starky Help'));
    titleWrap.appendChild(el('div', 'sh-subtitle', 'Docs + in-context Sparrow guidance'));
    const headerActions = el('div', 'sh-actions');
    const refreshBtn = el('button', 'sh-btn', 'Refresh');
    const openPluginsBtn = el('button', 'sh-btn ghost', 'Plugins');
    headerActions.appendChild(refreshBtn);
    headerActions.appendChild(openPluginsBtn);
    header.appendChild(titleWrap);
    header.appendChild(headerActions);

    const grid = el('div', 'sh-grid');

    const docCard = el('section', 'sh-card sh-docs');
    docCard.appendChild(el('div', 'sh-card-title', 'What Sparrow can do'));
    const docList = el('div', 'sh-doc-list');
    [
      'Open panels: "/sparrow panel web", "/sparrow panel apps", "/sparrow panel help"',
      'Arrange panels: "/sparrow arrange grid|side|stack|auto"',
      'Control UI grid: "/sparrow ui grid on", "/sparrow ui click-grid B3"',
      'Open apps: "/sparrow apps open NAME"',
      'Generate apps: "/sparrow appgen PROMPT"',
      'Save/restore workspaces: "/sparrow workspace save NAME"',
      'Ask for help: "/sparrow help how do I use the media player?"',
    ].forEach((line) => {
      const item = el('div', 'sh-doc-item');
      item.textContent = line;
      docList.appendChild(item);
    });
    const docTips = el('div', 'sh-tips');
    docTips.innerHTML = [
      '<div class="sh-card-title">Prompt tips</div>',
      '<ul>',
      '<li>Say the goal first, then constraints. Example: "Open the media player and play my mp3."</li>',
      '<li>Use panel names when you can. Example: "In native apps, attach the Spotify window."</li>',
      '<li>Say "hummingbird:" for CLI-only tasks.</li>',
      '</ul>',
    ].join('');
    docCard.appendChild(docList);
    docCard.appendChild(docTips);

    const guideCard = el('section', 'sh-card sh-guide');
    guideCard.appendChild(el('div', 'sh-card-title', 'Guide me in this panel'));

    const row1 = el('div', 'sh-row');
    const panelLabel = el('label', 'sh-label', 'Target panel');
    const panelSelect = document.createElement('select');
    panelSelect.className = 'sh-select';
    panelLabel.appendChild(panelSelect);
    const snapToggle = el('label', 'sh-toggle');
    const snapCheckbox = document.createElement('input');
    snapCheckbox.type = 'checkbox';
    snapToggle.appendChild(snapCheckbox);
    snapToggle.appendChild(el('span', '', 'Include screen snapshot'));
    row1.appendChild(panelLabel);
    row1.appendChild(snapToggle);

    const row2 = el('div', 'sh-row');
    const hintsToggle = el('label', 'sh-toggle');
    const hintsCheckbox = document.createElement('input');
    hintsCheckbox.type = 'checkbox';
    hintsCheckbox.checked = true;
    hintsToggle.appendChild(hintsCheckbox);
    hintsToggle.appendChild(el('span', '', 'Include panel hints'));
    const guideBtn = el('button', 'sh-btn primary', 'Guide me');
    row2.appendChild(hintsToggle);
    row2.appendChild(guideBtn);

    const questionLabel = el('label', 'sh-label', 'What are you trying to do?');
    const questionInput = document.createElement('textarea');
    questionInput.className = 'sh-textarea';
    questionInput.placeholder = 'Example: Help me use the media player queue and shuffle.';
    questionLabel.appendChild(questionInput);

    const contextBox = el('pre', 'sh-context');
    contextBox.textContent = 'Panel context will appear here.';

    const snapWrap = el('div', 'sh-snap hidden');
    const snapImg = document.createElement('img');
    snapImg.alt = 'Workbench snapshot';
    snapWrap.appendChild(snapImg);

    const status = el('div', 'sh-status', 'Ready.');

    guideCard.appendChild(row1);
    guideCard.appendChild(questionLabel);
    guideCard.appendChild(row2);
    guideCard.appendChild(contextBox);
    guideCard.appendChild(snapWrap);
    guideCard.appendChild(status);

    const compatCard = el('section', 'sh-card sh-compat');
    compatCard.appendChild(el('div', 'sh-card-title', 'Make apps Help-aware'));
    const compatBody = el('div', 'sh-compat-body');
    compatBody.innerHTML = [
      '<p>Add help hints to buttons and sections so Sparrow can guide users better:</p>',
      '<pre><code>&lt;button data-starky-help="Play the current track"&gt;Play&lt;/button&gt;</code></pre>',
      '<pre><code>&lt;section data-starky-help-section="Queue controls"&gt;...&lt;/section&gt;</code></pre>',
      '<p>You can also register hints:</p>',
      '<pre><code>window.StarkyHelp?.register({ panelKey: "app_my_app", hints: ["Use Export to save."] });</code></pre>',
    ].join('');
    compatCard.appendChild(compatBody);

    grid.appendChild(docCard);
    grid.appendChild(guideCard);
    grid.appendChild(compatCard);

    root.appendChild(header);
    root.appendChild(grid);

    let panelsCache = [];

    function renderPanels(selectedKey) {
      panelsCache = window.Starky?.listPanels?.() || [];
      panelSelect.innerHTML = '';
      if (!panelsCache.length) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = 'No panels open';
        panelSelect.appendChild(opt);
        panelSelect.value = '';
        return '';
      }
      for (const p of panelsCache) {
        const opt = document.createElement('option');
        opt.value = p.key;
        const kind = p.kind === 'plugin' ? 'plugin' : p.kind === 'app' ? 'app' : '';
        opt.textContent = kind ? `${p.title} (${kind})` : p.title;
        panelSelect.appendChild(opt);
      }
      const chosen = selectedKey && panelsCache.some((p) => p.key === selectedKey)
        ? selectedKey
        : pickDefaultPanel(panelsCache);
      panelSelect.value = chosen;
      return chosen;
    }

    function updateContext() {
      const key = panelSelect.value;
      const ctx = window.Starky?.getPanelHelpContext?.(key);
      contextBox.textContent = describeContext(ctx);
      return ctx;
    }

    async function guide() {
      const key = panelSelect.value || renderPanels('');
      if (!key) {
        status.textContent = 'Open a panel first, then try again.';
        return;
      }
      const ctx = updateContext();
      const includeHints = hintsCheckbox.checked;
      const hints = includeHints ? (ctx?.hints || []) : [];
      status.textContent = 'Preparing help request...';
      let snapshotUrl = '';
      if (snapCheckbox.checked && window.Starky?.captureWorkbench) {
        status.textContent = 'Capturing workbench snapshot...';
        snapshotUrl = await window.Starky.captureWorkbench();
        if (snapshotUrl) {
          snapImg.src = snapshotUrl;
          snapWrap.classList.remove('hidden');
        } else {
          snapWrap.classList.add('hidden');
        }
      } else {
        snapWrap.classList.add('hidden');
      }
      const prompt = buildHelpPrompt({
        ctx,
        question: questionInput.value.trim(),
        hints,
        snapshotUrl,
      });
      status.textContent = 'Sending to Sparrow...';
      window.Starky?.runPrompt?.(prompt, {
        controller: 'sparrow',
        ui_target: 'starky',
        ui_panel: 'auto',
        skipLocal: true,
      });
      status.textContent = 'Help request sent. Check the Run view or panels.';
    }

    panelSelect.addEventListener('change', () => updateContext());
    refreshBtn.addEventListener('click', () => {
      const chosen = renderPanels(panelSelect.value);
      panelSelect.value = chosen;
      updateContext();
      status.textContent = 'Panels refreshed.';
    });
    openPluginsBtn.addEventListener('click', () => window.Starky?.openPanel?.('plugins'));
    guideBtn.addEventListener('click', () => guide());

    window.addEventListener('starky:help-request', (e) => {
      const detail = e?.detail || {};
      const target = String(detail.targetKey || '').trim();
      const chosen = renderPanels(target);
      if (detail.question) questionInput.value = String(detail.question);
      panelSelect.value = chosen;
      updateContext();
      if (detail.autoRun) guide();
    });

    const initial = renderPanels('');
    panelSelect.value = initial;
    updateContext();
    return root;
  }

  if (window.Starky?.registerPlugin) {
    const plugin = {
      id: 'starky_help',
      name: 'Help',
      onLoad: () => {
        const existing = document.querySelector('[data-panel-key="plugin_help"]');
        if (existing) {
          existing.style.display = '';
          return;
        }
        window.Starky.addPanel('Help', panel());
      },
    };
    window.Starky.registerPlugin(plugin);
  }
})();
