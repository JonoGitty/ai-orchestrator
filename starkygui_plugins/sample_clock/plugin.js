(() => {
  function createClockPanel() {
    const root = document.createElement('div');
    root.className = 'starky-clock';

    const tabs = document.createElement('div');
    tabs.className = 'clock-tabs';
    const tabClock = document.createElement('button');
    tabClock.textContent = 'Clock';
    tabClock.className = 'active';
    const tabTimers = document.createElement('button');
    tabTimers.textContent = 'Timers';
    const tabAlarms = document.createElement('button');
    tabAlarms.textContent = 'Alarms';
    tabs.appendChild(tabClock);
    tabs.appendChild(tabTimers);
    tabs.appendChild(tabAlarms);

    const viewClock = document.createElement('div');
    viewClock.className = 'clock-view';
    const timeEl = document.createElement('div');
    timeEl.className = 'clock-time';
    const dateEl = document.createElement('div');
    dateEl.className = 'clock-date muted';
    viewClock.appendChild(timeEl);
    viewClock.appendChild(dateEl);

    const viewTimers = document.createElement('div');
    viewTimers.className = 'clock-view hidden';
    const timerForm = document.createElement('div');
    timerForm.className = 'clock-form';
    const tMin = document.createElement('input');
    tMin.type = 'number';
    tMin.min = '0';
    tMin.placeholder = 'Min';
    const tSec = document.createElement('input');
    tSec.type = 'number';
    tSec.min = '0';
    tSec.max = '59';
    tSec.placeholder = 'Sec';
    const tLabel = document.createElement('input');
    tLabel.type = 'text';
    tLabel.placeholder = 'Label';
    const tAdd = document.createElement('button');
    tAdd.textContent = 'Add timer';
    timerForm.appendChild(tMin);
    timerForm.appendChild(tSec);
    timerForm.appendChild(tLabel);
    timerForm.appendChild(tAdd);
    const timersList = document.createElement('div');
    timersList.className = 'list';
    viewTimers.appendChild(timerForm);
    viewTimers.appendChild(timersList);

    const viewAlarms = document.createElement('div');
    viewAlarms.className = 'clock-view hidden';
    const alarmForm = document.createElement('div');
    alarmForm.className = 'clock-form';
    const aTime = document.createElement('input');
    aTime.type = 'time';
    const aLabel = document.createElement('input');
    aLabel.type = 'text';
    aLabel.placeholder = 'Label';
    const aAdd = document.createElement('button');
    aAdd.textContent = 'Add alarm';
    alarmForm.appendChild(aTime);
    alarmForm.appendChild(aLabel);
    alarmForm.appendChild(aAdd);
    const alarmsList = document.createElement('div');
    alarmsList.className = 'list';
    viewAlarms.appendChild(alarmForm);
    viewAlarms.appendChild(alarmsList);

    root.appendChild(tabs);
    root.appendChild(viewClock);
    root.appendChild(viewTimers);
    root.appendChild(viewAlarms);

    let timers = [];
    let alarms = [];
    let alarmActive = null;
    const ALARM_STORAGE_KEY = 'starky.clock.alarms';
    let alarmSoundTimer = null;
    let alarmAudioCtx = null;

    function loadAlarms() {
      try {
        const raw = window.localStorage.getItem(ALARM_STORAGE_KEY);
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed : [];
      } catch {
        return [];
      }
    }

    function saveAlarms() {
      try { window.localStorage.setItem(ALARM_STORAGE_KEY, JSON.stringify(alarms)); } catch {}
    }

    function startAlarmSound() {
      if (alarmSoundTimer) return;
      try {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        alarmAudioCtx = new Ctx();
        const beep = () => {
          if (!alarmAudioCtx) return;
          const osc = alarmAudioCtx.createOscillator();
          const gain = alarmAudioCtx.createGain();
          osc.type = 'sine';
          osc.frequency.value = 880;
          gain.gain.value = 0.08;
          osc.connect(gain).connect(alarmAudioCtx.destination);
          osc.start();
          osc.stop(alarmAudioCtx.currentTime + 0.25);
        };
        alarmAudioCtx.resume?.().catch(() => {});
        beep();
        alarmSoundTimer = setInterval(beep, 900);
      } catch {}
    }

    function stopAlarmSound() {
      if (alarmSoundTimer) {
        clearInterval(alarmSoundTimer);
        alarmSoundTimer = null;
      }
      if (alarmAudioCtx) {
        alarmAudioCtx.close?.().catch(() => {});
        alarmAudioCtx = null;
      }
    }

    alarms = loadAlarms();

    function fmtDuration(ms) {
      const total = Math.max(0, Math.floor(ms / 1000));
      const hrs = Math.floor(total / 3600);
      const mins = Math.floor((total % 3600) / 60);
      const secs = total % 60;
      if (hrs > 0) return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
      return `${mins}:${String(secs).padStart(2, '0')}`;
    }

    function renderTimers() {
      timersList.innerHTML = '';
      if (!timers.length) {
        const empty = document.createElement('div');
        empty.className = 'muted';
        empty.textContent = 'No timers yet.';
        timersList.appendChild(empty);
        return;
      }
      for (const timer of timers) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const label = document.createElement('div');
        label.textContent = `${timer.label || 'Timer'} — ${fmtDuration(timer.remainingMs)}`;
        const actions = document.createElement('div');
        actions.className = 'list-actions';
        const start = document.createElement('button');
        start.textContent = timer.running ? 'Pause' : 'Start';
        start.addEventListener('click', () => {
          timer.running = !timer.running;
          timer.lastTick = Date.now();
          renderTimers();
        });
        const reset = document.createElement('button');
        reset.textContent = 'Reset';
        reset.addEventListener('click', () => {
          timer.remainingMs = timer.durationMs;
          timer.running = false;
          renderTimers();
        });
        const remove = document.createElement('button');
        remove.textContent = 'Delete';
        remove.addEventListener('click', () => {
          timers = timers.filter((t) => t.id !== timer.id);
          renderTimers();
        });
        actions.appendChild(start);
        actions.appendChild(reset);
        actions.appendChild(remove);
        row.appendChild(label);
        row.appendChild(actions);
        timersList.appendChild(row);
      }
    }

    function renderAlarms() {
      alarmsList.innerHTML = '';
      if (!alarms.length) {
        const empty = document.createElement('div');
        empty.className = 'muted';
        empty.textContent = 'No alarms yet.';
        alarmsList.appendChild(empty);
        return;
      }
      for (const alarm of alarms) {
        const row = document.createElement('div');
        row.className = 'list-item';
        const label = document.createElement('div');
        label.textContent = `${alarm.time} — ${alarm.label || 'Alarm'} ${alarm.enabled ? '' : '(off)'}`;
        const actions = document.createElement('div');
        actions.className = 'list-actions';
        const toggle = document.createElement('button');
        toggle.textContent = alarm.enabled ? 'Disable' : 'Enable';
        toggle.addEventListener('click', () => {
          alarm.enabled = !alarm.enabled;
          saveAlarms();
          renderAlarms();
        });
        const remove = document.createElement('button');
        remove.textContent = 'Delete';
        remove.addEventListener('click', () => {
          alarms = alarms.filter((a) => a.id !== alarm.id);
          saveAlarms();
          renderAlarms();
        });
        actions.appendChild(toggle);
        actions.appendChild(remove);
        row.appendChild(label);
        row.appendChild(actions);
        alarmsList.appendChild(row);
      }
    }

    function updateAdaptiveTimer() {
      if (!(window.Starky && window.Starky.adaptive && window.Starky.adaptive.setTimer)) return;
      if (alarmActive) {
        startAlarmSound();
        window.Starky.adaptive.setTimer({
          active: true,
          mode: 'alarm',
          label: alarmActive.label || 'Alarm',
          remainingMs: 0,
          onDismiss: () => {
            alarmActive = null;
            stopAlarmSound();
            window.Starky.adaptive.clearTimer();
            renderAlarms();
          }
        });
        return;
      }
      stopAlarmSound();
      const running = timers.find((t) => t.running);
      if (running) {
        window.Starky.adaptive.setTimer({
          active: true,
          mode: 'timer',
          label: running.label || 'Timer',
          remainingMs: running.remainingMs,
          onPause: () => { running.running = false; renderTimers(); },
          onResume: () => { running.running = true; running.lastTick = Date.now(); renderTimers(); },
          onStop: () => { running.running = false; running.remainingMs = running.durationMs; renderTimers(); }
        });
        return;
      }
      window.Starky.adaptive.clearTimer();
    }

    function tick() {
      const now = new Date();
      timeEl.textContent = now.toLocaleTimeString();
      dateEl.textContent = now.toLocaleDateString();

      const nowMs = Date.now();
      for (const timer of timers) {
        if (!timer.running) continue;
        const delta = nowMs - (timer.lastTick || nowMs);
        timer.lastTick = nowMs;
        timer.remainingMs = Math.max(0, timer.remainingMs - delta);
        if (timer.remainingMs === 0) {
          timer.running = false;
          alarmActive = { label: timer.label || 'Timer done' };
        }
      }

      if (!alarmActive) {
        const hh = String(now.getHours()).padStart(2, '0');
        const mm = String(now.getMinutes()).padStart(2, '0');
        const cur = `${hh}:${mm}`;
        for (const alarm of alarms) {
          if (alarm.enabled && alarm.time === cur) {
            alarmActive = { label: alarm.label || 'Alarm' };
            break;
          }
        }
      }
      updateAdaptiveTimer();
      renderTimers();
    }

    function switchTab(tab) {
      tabClock.classList.toggle('active', tab === 'clock');
      tabTimers.classList.toggle('active', tab === 'timers');
      tabAlarms.classList.toggle('active', tab === 'alarms');
      viewClock.classList.toggle('hidden', tab !== 'clock');
      viewTimers.classList.toggle('hidden', tab !== 'timers');
      viewAlarms.classList.toggle('hidden', tab !== 'alarms');
    }

    tabClock.addEventListener('click', () => switchTab('clock'));
    tabTimers.addEventListener('click', () => switchTab('timers'));
    tabAlarms.addEventListener('click', () => switchTab('alarms'));

    tAdd.addEventListener('click', () => {
      const mins = Number(tMin.value || 0);
      const secs = Number(tSec.value || 0);
      const durationMs = (mins * 60 + secs) * 1000;
      if (!durationMs) return;
      timers.push({
        id: `timer_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        label: tLabel.value.trim(),
        durationMs,
        remainingMs: durationMs,
        running: false,
        lastTick: null,
      });
      tMin.value = '';
      tSec.value = '';
      tLabel.value = '';
      renderTimers();
    });

    aAdd.addEventListener('click', () => {
      if (!aTime.value) return;
      alarms.push({
        id: `alarm_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        time: aTime.value,
        label: aLabel.value.trim(),
        enabled: true,
      });
      saveAlarms();
      aTime.value = '';
      aLabel.value = '';
      renderAlarms();
    });

    renderTimers();
    renderAlarms();
    tick();
    setInterval(tick, 1000);

    if (window.Starky && window.Starky.addPanel) {
      window.Starky.addPanel('Clock', root);
    }
  }

  if (window.Starky && window.Starky.registerPlugin) {
    window.Starky.registerPlugin({
      id: 'sample_clock',
      name: 'Sample Clock',
      onLoad: createClockPanel,
    });
  }
})();
