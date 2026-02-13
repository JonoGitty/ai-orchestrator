export type Event = {
  timestamp: string;
  run_id: string;
  stage: string; // start | plan | generate | install | run | tests | finalize | end | log | error
  message: string;
  level?: 'info' | 'warn' | 'error';
  data?: any;
  command?: string;
  cwd?: string;
  exit_code?: number;
  type?: string; // for approval_request passthrough
  id?: string;   // approval id
  risk?: string;
};

export type RunInfo = {
  run_id: string;
  cmd: string[];
  cwd: string;
  started: string;
  ended?: string;
  status: 'running' | 'success' | 'failed';
  exit_code?: number;
};
