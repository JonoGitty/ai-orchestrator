import * as vscode from 'vscode';
import path = require('path');

export class DashboardProvider implements vscode.WebviewViewProvider {
  private _view?: vscode.WebviewView;
  private currentRunId: string | null = null;
  private poller: NodeJS.Timeout | null = null;
  private sessionAllow: Set<string> = new Set();

  constructor(private readonly context: vscode.ExtensionContext, private getBridge: () => { url: string; token: string } | null) {}

  async reveal() {
    await vscode.commands.executeCommand('workbench.view.extension.starkygui');
  }

  focusRun(runId: string) {
    this.currentRunId = runId;
    this.postMessage({ type: 'focusRun', runId });
    this.startPolling();
  }

  postMessage(msg: any) {
    this._view?.webview.postMessage(msg);
  }

  resolveWebviewView(webviewView: vscode.WebviewView) {
    this._view = webviewView;
    const webview = webviewView.webview;
    webview.options = { enableScripts: true, localResourceRoots: [vscode.Uri.joinPath(this.context.extensionUri, 'webview-ui')] };
    const uiRoot = vscode.Uri.joinPath(this.context.extensionUri, 'webview-ui');
    const scriptUri = webview.asWebviewUri(vscode.Uri.joinPath(uiRoot, 'main.js'));
    const styleUri = webview.asWebviewUri(vscode.Uri.joinPath(uiRoot, 'styles.css'));

    webview.html = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="stylesheet" href="${styleUri}">
<title>StarkyGUI</title>
</head>
<body>
  <div id="app" class="jarvis">
    <aside class="dock">
      <div class="logo">Starky</div>
      <nav>
        <button data-view="dashboard" class="active">Dashboard</button>
        <button data-view="projects">Projects</button>
        <button data-view="runs">Runs</button>
        <button data-view="tasks">Tasks</button>
        <button data-view="logs">Logs</button>
        <button data-view="tools">Tools</button>
        <button data-view="settings">Settings</button>
      </nav>
    </aside>
    <main class="canvas">
      <div class="command">
        <input id="cmdInput" placeholder="What would you like me to do?"/>
        <button id="runBtn">Run</button>
      </div>
      <section id="runView" class="panel">
        <div class="pipeline" id="pipeline"></div>
        <div class="outputs" id="outputs"></div>
      </section>
    </main>
    <aside class="rail" id="telemetry">
      <div class="card"><h4>System</h4><div id="sysStatus">Ready</div></div>
      <div class="card"><h4>Run</h4><div id="runId">—</div></div>
    </aside>
    <footer class="console">
      <pre id="console"></pre>
    </footer>
  </div>
  <script src="${scriptUri}"></script>
</body>
</html>`;

    webview.onDidReceiveMessage(async (msg) => {
      if (msg?.type === 'runPrompt') {
        vscode.commands.executeCommand('starkygui.runPrompt');
      } else if (msg?.type === 'approveDecision') {
        const b = this.getBridge(); if (!b) return;
        await fetch(`${b.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${b.token}` }, body: JSON.stringify({ id: msg.id, allow: msg.allow }) });
      }
    });

    this.startPolling();
  }

  private startPolling() {
    if (!this._view) return;
    if (this.poller) clearInterval(this.poller);
    const b = this.getBridge(); if (!b) return;
    let next = 0; const runId = this.currentRunId;
    this.poller = setInterval(async () => {
      if (!runId) return;
      try {
        const res = await fetch(`${b.url}/v1/runs/${runId}/events?since=${next}`, { headers: { Authorization: `Bearer ${b.token}` } });
        if (!res.ok) return;
        const obj: any = await res.json();
        next = obj.next || next;
        const events = obj.events || [];
        if (events.length) {
          // Handle approvals
          for (const e of events) {
            if (e?.type === 'approval_request') {
              await this.handleApproval(e);
            }
          }
          this.postMessage({ type: 'events', runId, events });
        }
      } catch (e) {
        // ignore
      }
    }, 800);
  }

  private async handleApproval(e: any) {
    const bridge = this.getBridge(); if (!bridge) return;
    const key = `${e.cmd_str}|${e.cwd}`;
    // Always allowlist
    const always: string[] = this.context.workspaceState.get('starkygui.alwaysAllow', [] as string[]);
    if (always.includes(key)) {
      await fetch(`${bridge.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${bridge.token}` }, body: JSON.stringify({ id: e.id, allow: true }) });
      return;
    }
    // Session allowlist
    if (this.sessionAllow.has(key)) {
      await fetch(`${bridge.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${bridge.token}` }, body: JSON.stringify({ id: e.id, allow: true }) });
      return;
    }
    // Ask user
    const msg = `Approve action? ${e.cmd_str}\nCWD: ${e.cwd}\nRisk: ${e.risk || 'medium'}`;
    const pick = await vscode.window.showInformationMessage(msg, { modal: true }, 'Allow once', 'Allow for session', 'Always allow', 'Deny');
    if (pick === 'Always allow') {
      const updated = Array.from(new Set([...always, key]));
      await this.context.workspaceState.update('starkygui.alwaysAllow', updated);
      await fetch(`${bridge.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${bridge.token}` }, body: JSON.stringify({ id: e.id, allow: true }) });
    } else if (pick === 'Allow for session') {
      this.sessionAllow.add(key);
      await fetch(`${bridge.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${bridge.token}` }, body: JSON.stringify({ id: e.id, allow: true }) });
    } else if (pick === 'Allow once') {
      await fetch(`${bridge.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${bridge.token}` }, body: JSON.stringify({ id: e.id, allow: true }) });
    } else {
      await fetch(`${bridge.url}/v1/approve_decision`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${bridge.token}` }, body: JSON.stringify({ id: e.id, allow: false }) });
    }
  }
}
