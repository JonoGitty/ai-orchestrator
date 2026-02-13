(() => {
  function panel() {
    const root = document.createElement('div');
    root.className = 'starky-photo';

    const header = document.createElement('div');
    header.className = 'photo-header';
    header.textContent = 'Photo + PDF Viewer';

    const toolbar = document.createElement('div');
    toolbar.className = 'photo-toolbar';
    const addBtn = document.createElement('button');
    addBtn.textContent = 'Add files';
    const clearBtn = document.createElement('button');
    clearBtn.textContent = 'Clear';
    const prevBtn = document.createElement('button');
    prevBtn.textContent = 'Prev';
    const nextBtn = document.createElement('button');
    nextBtn.textContent = 'Next';
    const playBtn = document.createElement('button');
    playBtn.textContent = 'Slideshow';
    const pauseBtn = document.createElement('button');
    pauseBtn.textContent = 'Pause';
    const speed = document.createElement('input');
    speed.type = 'number';
    speed.min = '1';
    speed.max = '30';
    speed.value = '3';
    speed.className = 'photo-speed';
    const speedLabel = document.createElement('span');
    speedLabel.className = 'muted';
    speedLabel.textContent = 'sec';
    toolbar.appendChild(addBtn);
    toolbar.appendChild(clearBtn);
    toolbar.appendChild(prevBtn);
    toolbar.appendChild(nextBtn);
    toolbar.appendChild(playBtn);
    toolbar.appendChild(pauseBtn);
    toolbar.appendChild(speed);
    toolbar.appendChild(speedLabel);

    const fileInput = document.createElement('input');
    fileInput.type = 'file';
    fileInput.multiple = true;
    fileInput.accept = 'image/*,application/pdf';
    fileInput.className = 'hidden';

    const search = document.createElement('input');
    search.placeholder = 'Search files';
    search.className = 'photo-search';

    const body = document.createElement('div');
    body.className = 'photo-body';
    const list = document.createElement('div');
    list.className = 'photo-thumbs';
    const preview = document.createElement('div');
    preview.className = 'photo-preview';
    const empty = document.createElement('div');
    empty.className = 'muted';
    empty.textContent = 'Select a file to preview.';
    const image = document.createElement('img');
    image.className = 'hidden';
    image.alt = 'Photo preview';
    const pdf = document.createElement('embed');
    pdf.className = 'hidden';
    pdf.type = 'application/pdf';
    preview.appendChild(empty);
    preview.appendChild(image);
    preview.appendChild(pdf);
    body.appendChild(list);
    body.appendChild(preview);

    const status = document.createElement('div');
    status.className = 'muted';
    status.textContent = 'No files loaded.';

    root.appendChild(header);
    root.appendChild(toolbar);
    root.appendChild(fileInput);
    root.appendChild(search);
    root.appendChild(body);
    root.appendChild(status);

    let items = [];
    let currentId = null;
    let slideshowTimer = null;

    function classifyFile(file) {
      const type = (file.type || '').toLowerCase();
      if (type.startsWith('image/')) return 'image';
      if (type === 'application/pdf') return 'pdf';
      const name = (file.name || '').toLowerCase();
      if (name.endsWith('.pdf')) return 'pdf';
      return 'image';
    }

    function setPreview(item) {
      if (!item) {
        currentId = null;
        image.classList.add('hidden');
        pdf.classList.add('hidden');
        empty.classList.remove('hidden');
        status.textContent = 'No file selected.';
        return;
      }
      currentId = item.id;
      empty.classList.add('hidden');
      image.classList.add('hidden');
      pdf.classList.add('hidden');
      if (item.kind === 'image') {
        image.src = item.url;
        image.classList.remove('hidden');
      } else if (item.kind === 'pdf') {
        pdf.src = item.url;
        pdf.classList.remove('hidden');
      }
      status.textContent = `${item.name} loaded`;
      renderList();
    }

    function renderList() {
      list.innerHTML = '';
      const query = (search.value || '').trim().toLowerCase();
      const filtered = items.filter((item) => !query || item.name.toLowerCase().includes(query));
      if (!filtered.length) {
        const emptyRow = document.createElement('div');
        emptyRow.className = 'muted';
        emptyRow.textContent = 'No files yet.';
        list.appendChild(emptyRow);
        return;
      }
      for (const item of filtered) {
        const thumb = document.createElement('button');
        thumb.className = 'photo-thumb';
        if (item.id === currentId) thumb.classList.add('active');
        const img = document.createElement('img');
        img.alt = item.name;
        if (item.kind === 'image') {
          img.src = item.url;
        } else {
          img.src = '';
          img.className = 'pdf-thumb';
        }
        const label = document.createElement('div');
        label.className = 'photo-thumb-label';
        label.textContent = item.name;
        if (item.kind === 'pdf') {
          img.classList.add('hidden');
          const pdfLabel = document.createElement('div');
          pdfLabel.className = 'pdf-chip';
          pdfLabel.textContent = 'PDF';
          thumb.appendChild(pdfLabel);
        } else {
          thumb.appendChild(img);
        }
        thumb.appendChild(label);
        thumb.addEventListener('click', () => setPreview(item));
        list.appendChild(thumb);
      }
    }

    function addFiles(fileList) {
      const files = Array.from(fileList || []);
      for (const file of files) {
        const url = URL.createObjectURL(file);
        items.push({
          id: `photo_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
          name: file.name || 'Untitled',
          kind: classifyFile(file),
          url,
        });
      }
      if (!currentId && items.length) {
        setPreview(items[0]);
      }
      renderList();
      status.textContent = `${files.length} file(s) added`;
    }

    function clearAll() {
      for (const item of items) {
        try { URL.revokeObjectURL(item.url); } catch {}
      }
      items = [];
      currentId = null;
      renderList();
      setPreview(null);
      status.textContent = 'Library cleared';
    }

    function getCurrentIndex() {
      return items.findIndex((item) => item.id === currentId);
    }

    function goToIndex(idx) {
      if (idx < 0 || idx >= items.length) return;
      setPreview(items[idx]);
    }

    function next() {
      if (!items.length) return;
      const idx = getCurrentIndex();
      const nextIdx = idx === -1 ? 0 : (idx + 1) % items.length;
      goToIndex(nextIdx);
    }

    function prev() {
      if (!items.length) return;
      const idx = getCurrentIndex();
      const prevIdx = idx === -1 ? 0 : (idx - 1 + items.length) % items.length;
      goToIndex(prevIdx);
    }

    function startSlideshow() {
      const secs = Math.max(1, Number(speed.value) || 3);
      stopSlideshow();
      slideshowTimer = setInterval(() => next(), secs * 1000);
      status.textContent = `Slideshow running (${secs}s)`;
    }

    function stopSlideshow() {
      if (slideshowTimer) {
        clearInterval(slideshowTimer);
        slideshowTimer = null;
      }
    }

    addBtn.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', () => {
      if (fileInput.files && fileInput.files.length) {
        addFiles(fileInput.files);
        fileInput.value = '';
      }
    });
    clearBtn.addEventListener('click', clearAll);
    search.addEventListener('input', renderList);
    prevBtn.addEventListener('click', prev);
    nextBtn.addEventListener('click', next);
    playBtn.addEventListener('click', startSlideshow);
    pauseBtn.addEventListener('click', () => {
      stopSlideshow();
      status.textContent = 'Slideshow paused';
    });

    setPreview(null);
    renderList();
    return root;
  }

  if (window.Starky?.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'starky_photoviewer',
      name: 'Starky Photo Viewer',
      onLoad: () => window.Starky.addPanel('Photo Viewer', panel()),
    });
  }
})();
