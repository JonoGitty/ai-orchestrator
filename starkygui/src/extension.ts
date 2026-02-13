import * as vscode from 'vscode';
import { DashboardProvider } from './panels/DashboardProvider';

let bridge: { url: string; token: string } | null = null;
let bridgeProc: import('child_process').ChildProcessWithoutNullStreams | null = null;

async function startBridge(context: vscode.ExtensionContext): Promise<{ url: string; token: string }> {
  if (bridge) return bridge;
  const pythonPath = vscode.workspace.getConfiguration().get<string>('starkygui.pythonPath', 'python3');
  const { spawn } = await import('child_process');
  const scriptPath = vscode.Uri.joinPath(context.extensionUri, '..', '..', 'orchestrator_bridge', 'server.py');
  const absScript = scriptPath.fsPath;
  const env = { ...process.env };
  bridgeProc = spawn(pythonPath, [absScript], { env });
  bridgeProc.on('exit', (code, signal) => {
    bridge = null;
    bridgeProc = null;
    console.log('Bridge exited', code, signal);
  });
  const ready = await new Promise<{ url: string; token: string }>((resolve, reject) => {
    const t = setTimeout(() => reject(new Error('Bridge timeout')), 8000);
    bridgeProc!.stdout.setEncoding('utf8');
    bridgeProc!.stdout.on('data', (chunk: string) => {
      const line = (chunk || '').toString().trim();
      const m = line.match(/BRIDGE_READY port=(\d+) token=(\S+)/);
      if (m) {
        clearTimeout(t);
        const port = Number(m[1]);
        const token = m[2];
        resolve({ url: `http://127.0.0.1:${port}`, token });
      }
    });
    bridgeProc!.stderr.setEncoding('utf8');
    bridgeProc!.stderr.on('data', (d: string) => console.error('[bridge]', d.toString()));
  });
  bridge = ready;
  return ready;
}

export async function activate(context: vscode.ExtensionContext) {
  const provider = new DashboardProvider(context, () => bridge);
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider('starkygui.dashboard', provider)
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('starkygui.openDashboard', async () => {
      await startBridge(context).catch(err => {
        vscode.window.showErrorMessage(`Bridge failed: ${err.message}`);
      });
      await provider.reveal();
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('starkygui.runPrompt', async () => {
      const prompt = await vscode.window.showInputBox({ prompt: 'What would you like me to do?' });
      if (!prompt) return;
      const b = await startBridge(context);
      const res = await fetch(`${b.url}/v1/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${b.token}` },
        body: JSON.stringify({ prompt })
      });
      if (!res.ok) {
        vscode.window.showErrorMessage(`Run failed: ${res.status}`);
        return;
      }
      const obj: any = await res.json();
      provider.focusRun(obj.run_id);
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('starkygui.exportRunReport', async () => {
      const b = await startBridge(context);
      const runsRes = await fetch(`${b.url}/v1/runs`, { headers: { Authorization: `Bearer ${b.token}` } });
      const runsObj: any = await runsRes.json();
      const choices = (runsObj.runs as any[]).map(r => ({ label: `${r.run_id} — ${r.status}`, run_id: r.run_id }));
      const pick = await vscode.window.showQuickPick(choices, { placeHolder: 'Select run to export' });
      if (!pick) return;
      // Collect events
      let next = 0; const evts: any[] = [];
      while (true) {
        const r = await fetch(`${b.url}/v1/runs/${pick.run_id}/events?since=${next}`, { headers: { Authorization: `Bearer ${b.token}` } });
        const o: any = await r.json(); evts.push(...o.events); next = o.next; if (o.events.length === 0) break;
      }
      // Build markdown
      const md: string[] = [];
      md.push(`# Run Report ${pick.run_id}`);
      const first = evts.find(e => e.stage === 'start');
      md.push(`Started: ${first?.timestamp || ''}`);
      md.push('');
      md.push('## Timeline');
      for (const e of evts) {
        md.push(`- [${e.timestamp}] ${e.stage}: ${e.message || e.type || ''}`);
      }
      md.push('');
      const wsFolder = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || process.cwd();
      const outPath = vscode.Uri.joinPath(vscode.Uri.file(wsFolder), 'runs', pick.run_id, 'report.md');
      await vscode.workspace.fs.createDirectory(vscode.Uri.joinPath(outPath, '..'));
      await vscode.workspace.fs.writeFile(outPath, Buffer.from(md.join('\n')));
      vscode.window.showInformationMessage(`Report saved: ${outPath.fsPath}`);
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('starkygui.attachRun', async () => {
      const b = await startBridge(context);
      const runsRes = await fetch(`${b.url}/v1/runs`, { headers: { Authorization: `Bearer ${b.token}` } });
      const runsObj: any = await runsRes.json();
      const choices = (runsObj.runs as any[]).map(r => ({ label: `${r.run_id} — ${r.status}`, run_id: r.run_id }));
      const pick = await vscode.window.showQuickPick(choices, { placeHolder: 'Select run to attach' });
      if (!pick) return;
      await provider.reveal();
      provider.focusRun(pick.run_id);
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('starkygui.toggleApprovalMode', async () => {
      const current = context.workspaceState.get<'Strict' | 'Standard' | 'Dev'>('approvalMode', 'Standard');
      const pick = await vscode.window.showQuickPick(['Strict', 'Standard', 'Dev'], { placeHolder: `Current: ${current}` });
      if (!pick) return;
      context.workspaceState.update('approvalMode', pick as any);
      vscode.window.showInformationMessage(`Approval mode set: ${pick}`);
      provider.postMessage({ type: 'approvalMode', value: pick });
    })
  );

  // Pre-start bridge so events are available
  startBridge(context).catch(() => { /* lazy start on demand */ });

  context.subscriptions.push(
    vscode.commands.registerCommand('starkygui.simulatedRun', async () => {
      const b = await startBridge(context);
      const res = await fetch(`${b.url}/v1/simulate_run`, { method: 'POST', headers: { Authorization: `Bearer ${b.token}` } });
      if (!res.ok) { vscode.window.showErrorMessage('Simulated run failed'); return; }
      const obj: any = await res.json(); provider.focusRun(obj.run_id); await provider.reveal();
    })
  );
}

export function deactivate() {
  bridgeProc?.kill();
  bridgeProc = null;
}
