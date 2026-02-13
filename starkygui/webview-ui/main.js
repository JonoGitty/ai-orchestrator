(function(){
  const vscode = acquireVsCodeApi();
  const runBtn = document.getElementById('runBtn');
  const cmdInput = document.getElementById('cmdInput');
  const consoleEl = document.getElementById('console');
  const pipelineEl = document.getElementById('pipeline');
  const outputsEl = document.getElementById('outputs');
  const runIdEl = document.getElementById('runId');

  runBtn.addEventListener('click', () => {
    vscode.postMessage({ type: 'runPrompt', prompt: cmdInput.value });
  });

  function appendConsole(line){
    consoleEl.textContent += line + "\n";
    consoleEl.scrollTop = consoleEl.scrollHeight;
  }

  function renderEvent(e){
    if(e.type === 'approval_request'){
      const chip = document.createElement('div'); chip.className = 'chip'; chip.textContent = 'Approval requested'; pipelineEl.appendChild(chip);
      return;
    }
    if(e.stage === 'log') appendConsole(e.message || '');
    if(['plan','generate','install','run','tests','finalize','start','end'].includes(e.stage)){
      const chip = document.createElement('div'); chip.className = 'chip'; chip.textContent = `${e.stage}`; pipelineEl.appendChild(chip);
    }
  }

  window.addEventListener('message', ev => {
    const msg = ev.data;
    if(msg?.type === 'events'){
      for(const e of msg.events) renderEvent(e);
    }
    if(msg?.type === 'focusRun'){
      runIdEl.textContent = msg.runId;
      consoleEl.textContent = '';
      pipelineEl.innerHTML = '';
    }
  });
})();